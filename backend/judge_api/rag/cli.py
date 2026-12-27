import argparse
import asyncio
import json
import sys
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.database import create_database_engine
from judge_api.legislation.models import LegalVersion
from judge_api.rag.embeddings import configured_space, make_provider
from judge_api.rag.evaluation import evaluate
from judge_api.rag.indexing import build_index, embed_index, index_status, workload
from judge_api.rag.retrieval import search
from judge_api.rag.schemas import SearchRequest
from judge_api.settings import Settings


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Index and retrieve published Queensland legislation"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build-chunks")
    index = commands.add_parser("index")
    status = commands.add_parser("status")
    query = commands.add_parser("search")
    benchmark = commands.add_parser("evaluate")
    for command in (build, index):
        command.add_argument("--version", type=UUID, action="append", default=[])
        command.add_argument("--dry-run", action="store_true")
    index.add_argument("--provider", choices=("openai", "mock"), required=True)
    index.add_argument("--batch-limit", type=int)
    index.add_argument("--batch-size", type=int)
    query.add_argument("--query", required=True)
    query.add_argument(
        "--mode", choices=("lexical", "semantic", "hybrid"), default="hybrid"
    )
    query.add_argument("--as-of", type=date.fromisoformat)
    query.add_argument("--act-id", action="append", default=[])
    query.add_argument("--version", type=UUID, action="append", default=[])
    query.add_argument("--top-k", type=int, default=10)
    query.add_argument("--context-budget", type=int, default=1250)
    for command in (query, benchmark, status):
        command.add_argument("--provider", choices=("none", "mock", "openai"))
    for command in (index, query, benchmark):
        command.add_argument(
            "--confirm-paid",
            action="store_true",
            help="Permit OpenAI API requests for this command",
        )
    args = parser.parse_args(argv)
    if args.command == "index":
        if args.batch_size is not None and not 1 <= args.batch_size <= 64:
            parser.error("--batch-size must be between 1 and 64")
        if args.batch_limit is not None and args.batch_limit < 1:
            parser.error("--batch-limit must be positive")
    return args


def emit(data: object, stream=None) -> None:
    print(json.dumps(data, default=str, indent=2), file=stream, flush=True)


async def run(args: argparse.Namespace, settings: Settings) -> int:
    engine = create_database_engine(settings)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    chosen = getattr(args, "provider", None) or settings.rag_provider
    space = configured_space(settings, chosen)
    settings = settings.model_copy(update={"rag_provider": chosen})
    try:
        if args.command == "build-chunks":
            emit(await build_index(sessions, args.version, args.dry_run))
            return 0
        async with sessions() as session:
            if args.command == "status":
                emit(await index_status(session, space))
                return 0
            if args.command == "search":
                result = await search(
                    session,
                    SearchRequest(
                        query=args.query,
                        mode=args.mode,
                        act_ids=args.act_id,
                        version_ids=args.version,
                        as_of_date=args.as_of,
                        top_k=args.top_k,
                        context_budget=args.context_budget,
                        allow_remote=args.confirm_paid,
                    ),
                    settings,
                )
                emit(result.model_dump(mode="json"))
                return 0
            if args.command == "evaluate":
                if chosen == "openai" and not args.confirm_paid:
                    raise ValueError("OpenAI evaluation requires --confirm-paid")
                emit(await evaluate(session, settings, args.confirm_paid))
                return 0
            if args.version:
                present = set(
                    await session.scalars(
                        select(LegalVersion.id).where(LegalVersion.id.in_(args.version))
                    )
                )
                if set(args.version) != present:
                    raise ValueError("Some requested corpus version IDs do not exist")
            planned = await workload(session, space, args.version)
        if args.dry_run:
            emit(planned)
            return 0
        emit(planned, sys.stderr)
        if chosen == "openai" and not args.confirm_paid:
            raise ValueError(
                "Review the workload, then pass --confirm-paid to call OpenAI"
            )
        provider = make_provider(settings, space)
        emit(
            await embed_index(
                sessions,
                provider,
                args.version,
                args.batch_size or settings.rag_embedding_batch_size,
                args.batch_limit,
            )
        )
        return 0
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    try:
        return asyncio.run(run(arguments(argv), Settings()))
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
    except SQLAlchemyError as exc:
        print(
            f"Retrieval database operation failed ({type(exc).__name__}). "
            "Check migrations and settings.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
