"""Developer CLI for courtroom workflows.

Examples:
    python -m judge_api.orchestration.cli run --case-file data/case_samples/example.json
    python -m judge_api.orchestration.cli run --case-file ... --dry-run
    python -m judge_api.orchestration.cli research --authorised-research --case-file ...
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.schemas import Dossier
from judge_api.agents.tools import DatabaseCorpus
from judge_api.database import create_database_engine
from judge_api.orchestration.policies import PROFILE_STAGES
from judge_api.orchestration.report import render_markdown
from judge_api.orchestration.schemas import (
    DeliberationPolicy,
    Pricing,
    WorkflowBudgets,
    WorkflowConfig,
    WorkflowInput,
)
from judge_api.orchestration.workflow import CourtroomWorkflow
from judge_api.settings import REPOSITORY_ROOT, Settings


def common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--case-file", required=True, type=Path)
    parser.add_argument(
        "--profile",
        choices=("single-agent", "independent", "judge-centric"),
        default="judge-centric",
    )
    parser.add_argument("--provider", choices=("mock", "openai"))
    parser.add_argument("--model")
    parser.add_argument("--retrieval-mode", choices=("lexical", "semantic", "hybrid"))
    parser.add_argument("--no-lexical-fallback", action="store_true")
    parser.add_argument("--max-rounds", type=int, help="Clarification rounds.")
    parser.add_argument("--max-questions", type=int, help="Questions per round.")
    parser.add_argument("--rebuttal-rounds", type=int)
    parser.add_argument("--no-repair", action="store_true")
    parser.add_argument("--max-agent-runs", type=int)
    parser.add_argument("--max-concurrency", type=int)
    parser.add_argument("--max-tool-calls", type=int)
    parser.add_argument("--max-input-tokens", type=int)
    parser.add_argument("--max-output-tokens", type=int)
    parser.add_argument("--max-seconds", type=float)
    parser.add_argument("--agent-timeout", type=float)
    parser.add_argument("--max-cost-usd", type=float)
    parser.add_argument("--price-input-per-million", type=float)
    parser.add_argument("--price-output-per-million", type=float)
    parser.add_argument("--context-budget", type=int)
    parser.add_argument("--assisted-verification", action="store_true")
    parser.add_argument(
        "--confirm-remote",
        action="store_true",
        help="Explicitly consent to remote generation for a public fictional dossier.",
    )
    parser.add_argument(
        "--confirm-remote-embedding",
        action="store_true",
        help="Separately consent to remote embeddings for public legal queries.",
    )
    parser.add_argument("--no-corpus", action="store_true")
    parser.add_argument("--run-id", type=UUID, help="Fix identifiers for replay.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Directory for result.json, events.jsonl and report.md. "
        "Defaults to data/runs/<run-id>.",
    )
    parser.add_argument("--no-markdown", action="store_true")
    parser.add_argument(
        "--events",
        choices=("file", "stderr", "none"),
        default="file",
        help="Write the event trace to events.jsonl, stream it to stderr, or skip.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the planned stages and limits without running agents.",
    )


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a JUDGE courtroom workflow.")
    commands = parser.add_subparsers(dest="command", required=True)
    common(commands.add_parser("run", help="Neutral assistance-mode workflow."))
    research = commands.add_parser(
        "research", help="Explicitly authorised research-mode simulation."
    )
    common(research)
    research.add_argument(
        "--authorised-research",
        action="store_true",
        required=True,
        help="Confirm the dossier is fictional or an authorised offline benchmark.",
    )
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace, settings: Settings) -> WorkflowConfig:
    policy = DeliberationPolicy()
    budgets = WorkflowBudgets(
        max_agent_executions=settings.workflow_max_agent_executions,
        max_concurrency=settings.workflow_max_concurrency,
        max_wall_seconds=settings.workflow_max_seconds,
    )
    policy_updates = {
        "max_clarification_rounds": args.max_rounds,
        "max_questions_per_round": args.max_questions,
        "rebuttal_rounds": args.rebuttal_rounds,
        "max_repair_attempts": 0 if args.no_repair else None,
    }
    budget_updates = {
        "max_agent_executions": args.max_agent_runs,
        "max_concurrency": args.max_concurrency,
        "max_tool_calls": args.max_tool_calls,
        "max_input_tokens": args.max_input_tokens,
        "max_output_tokens": args.max_output_tokens,
        "max_wall_seconds": args.max_seconds,
        "agent_timeout_seconds": args.agent_timeout,
        "max_estimated_cost_usd": args.max_cost_usd,
    }
    policy = DeliberationPolicy.model_validate(
        policy.model_dump() | {k: v for k, v in policy_updates.items() if v is not None}
    )
    budgets = WorkflowBudgets.model_validate(
        budgets.model_dump()
        | {k: v for k, v in budget_updates.items() if v is not None}
    )
    pricing = None
    if (
        args.price_input_per_million is not None
        or args.price_output_per_million is not None
    ):
        pricing = Pricing(
            input_usd_per_million=args.price_input_per_million or 0,
            output_usd_per_million=args.price_output_per_million or 0,
        )
    data = {
        "profile": args.profile,
        "mode": "research" if args.command == "research" else "assistance",
        "research_authorised": getattr(args, "authorised_research", False),
        "policy": policy,
        "budgets": budgets,
        "provider": args.provider or settings.llm_provider,
        "model": args.model
        or (settings.llm_model if args.provider == "openai" else None),
        "consent_remote_generation": args.confirm_remote,
        "consent_remote_embedding": args.confirm_remote_embedding,
        "assisted_verification": args.assisted_verification,
        "retrieval_mode": args.retrieval_mode,
        "lexical_fallback": not args.no_lexical_fallback,
        "pricing": pricing,
        "run_id": args.run_id,
    }
    if args.context_budget:
        data["context_budget_tokens"] = args.context_budget
    return WorkflowConfig.model_validate(data)


def read_dossier(path: Path) -> Dossier:
    with path.open("rb") as source:
        data = source.read(180_001)
    if len(data) > 180_000:
        raise ValueError("Case file exceeds 180 KB.")
    return Dossier.model_validate_json(data)


def plan(config: WorkflowConfig, dossier: Dossier) -> dict:
    stages = PROFILE_STAGES[config.profile]
    counts = {"independent_research": 2, "party_submissions": 2, "verification": 1}
    counts["preliminary_analysis"] = 1
    counts["clarification"] = config.policy.max_clarification_rounds * (
        config.policy.max_questions_per_round + 1
    )
    counts["rebuttal"] = 2 * config.policy.rebuttal_rounds
    counts["final_synthesis"] = 1 + config.policy.max_repair_attempts
    worst = sum(counts.get(stage, 0) for stage in stages)
    return {
        "dry_run": True,
        "paid_requests": 0,
        "case_id": dossier.case_id,
        "dossier_kind": dossier.kind,
        "profile": config.profile,
        "mode": config.mode,
        "provider": config.provider,
        "model": config.model,
        "remote_generation_consent": config.consent_remote_generation,
        "remote_embedding_consent": config.consent_remote_embedding,
        "stages": stages,
        "policy": config.policy.model_dump(),
        "budgets": config.budgets.model_dump(),
        "worst_case_agent_executions": min(worst, config.budgets.max_agent_executions),
        "unbounded_worst_case": worst,
        "role_limits": config.role_limits,
        "context_budget_tokens": config.context_budget_tokens,
    }


async def execute(args: argparse.Namespace) -> int:
    settings = Settings()
    dossier = read_dossier(args.case_file)
    config = build_config(args, settings)
    if args.dry_run:
        print(json.dumps(plan(config, dossier), indent=2, default=str))
        return 0
    engine = None if args.no_corpus else create_database_engine(settings)
    corpus = DatabaseCorpus(async_sessionmaker(engine), settings) if engine else None
    workflow = CourtroomWorkflow(
        WorkflowInput(dossier=dossier, config=config), settings, corpus=corpus
    )
    if args.events == "stderr":
        workflow.events.add_callback(
            lambda event: print(event.model_dump_json(), file=sys.stderr)
        )
    try:
        result = await workflow.run()
    finally:
        if engine is not None:
            await engine.dispose()
    output = args.output_dir or REPOSITORY_ROOT / "data" / "runs" / str(result.run_id)
    output.mkdir(parents=True, exist_ok=True)
    (output / "result.json").write_text(
        result.model_dump_json(indent=2), encoding="utf-8"
    )
    if args.events == "file":
        workflow.events.write_jsonl(output / "events.jsonl")
    if result.report and not args.no_markdown:
        (output / "report.md").write_text(
            render_markdown(result.report), encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "run_id": str(result.run_id),
                "status": result.status,
                "termination_reason": result.termination_reason,
                "final_analysis": result.report.final_analysis.status
                if result.report
                else None,
                "agent_executions": result.budget.agent_executions,
                "output_dir": str(output),
            },
            indent=2,
        )
    )
    return 0 if result.status in {"completed", "completed_with_limitations"} else 1


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    try:
        return asyncio.run(execute(args))
    except (OSError, ValueError, ValidationError) as exc:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error": {
                        "code": "invalid_input",
                        "message": "Could not read or validate the case, settings "
                        "or workflow options.",
                        "detail": type(exc).__name__,
                    },
                }
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
