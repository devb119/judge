import argparse
import asyncio
import json
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.handoff import upgrade_legacy
from judge_api.agents.limits import resolve_limits
from judge_api.agents.registry import PROFILES, PROMPT_VERSION
from judge_api.agents.runner import run_agent
from judge_api.agents.schemas import Dossier, RunInput, Submission
from judge_api.agents.tools import DatabaseCorpus
from judge_api.database import create_database_engine
from judge_api.settings import Settings


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a single JUDGE research agent.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    run = commands.add_parser("run")
    run.add_argument("--agent", choices=PROFILES, required=True)
    run.add_argument("--case-file", required=True, type=Path)
    run.add_argument("--submission-file", action="append", default=[], type=Path)
    run.add_argument("--provider", choices=("mock", "openai"))
    run.add_argument("--model")
    run.add_argument("--mode", choices=("assistance", "research"), default="assistance")
    run.add_argument("--assisted-review", action="store_true")
    run.add_argument("--confirm-remote", action="store_true")
    run.add_argument(
        "--confirm-remote-embedding",
        action="store_true",
        help="Separately allow public legal search queries to use remote embeddings.",
    )
    run.add_argument("--retrieval-mode", choices=("lexical", "semantic", "hybrid"))
    run.add_argument(
        "--no-lexical-fallback",
        action="store_true",
        help="Report semantic retrieval gaps instead of falling back to lexical.",
    )
    run.add_argument("--no-corpus", action="store_true")
    return parser.parse_args(argv)


def read_json(path: Path) -> object:
    with path.open("rb") as source:
        data = source.read(180_001)
    if len(data) > 180_000:
        raise ValueError("Input file exceeds 180 KB.")
    return json.loads(data)


async def run(args: argparse.Namespace) -> int:
    if len(args.submission_file) > 4:
        raise ValueError("At most four submissions are allowed.")
    dossier = Dossier.model_validate(read_json(args.case_file))
    submissions = []
    for path in args.submission_file:
        data = read_json(path)
        if isinstance(data, dict) and "submission" in data:
            data = data["submission"]
        if isinstance(data, dict) and "contract_version" not in data:
            submissions.append(upgrade_legacy(data, dossier))
        else:
            submissions.append(Submission.model_validate(data))
    request = RunInput(
        dossier=dossier,
        submissions=submissions,
        mode=args.mode,
        assisted_review=args.assisted_review,
    )
    settings = Settings()
    overrides = {}
    if args.retrieval_mode:
        overrides["retrieval_mode"] = args.retrieval_mode
    if args.no_lexical_fallback:
        overrides["lexical_fallback"] = False
    limits = resolve_limits(settings, args.agent, overrides)
    engine = None if args.no_corpus else create_database_engine(settings)
    corpus = (
        DatabaseCorpus(async_sessionmaker(engine), settings)
        if engine is not None
        else None
    )
    try:
        result = await run_agent(
            args.agent,
            request,
            settings,
            corpus=corpus,
            provider_name=args.provider,
            model=args.model,
            consent=args.confirm_remote,
            limits=limits,
            remote_embedding=args.confirm_remote_embedding,
        )
    finally:
        if engine is not None:
            await engine.dispose()
    print(result.model_dump_json(indent=2))
    return int(result.status == "failed")


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    if args.command == "list":
        print(
            json.dumps(
                [
                    {
                        "role": role,
                        "prompt_version": PROMPT_VERSION,
                        "tools": profile.tools,
                    }
                    for role, profile in PROFILES.items()
                ],
                indent=2,
            )
        )
        return 0
    try:
        return asyncio.run(run(args))
    except (OSError, ValueError, ValidationError):
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error": {
                        "code": "invalid_input",
                        "message": (
                            "Could not read or validate the case, "
                            "submissions or settings."
                        ),
                    },
                }
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
