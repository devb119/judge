import argparse
import asyncio
import json
import logging
from datetime import date
from functools import partial
from pathlib import Path

import httpx2
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.database import create_database_engine
from judge_api.legislation.fetcher import Fetcher, read_local
from judge_api.legislation.service import get_runs, ingest, validate_corpus
from judge_api.legislation.sources import load_sources
from judge_api.settings import Settings

logger = logging.getLogger(__name__)


def print_json(data: object) -> None:
    print(json.dumps(data, indent=2, default=str))


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Manage the Queensland legislation corpus"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "list-sources", help="List configured Acts and official source URLs"
    )
    load = commands.add_parser("ingest", help="Fetch or import whole-Act XML")
    selection = load.add_mutually_exclusive_group(required=True)
    selection.add_argument("--act", metavar="KEY")
    selection.add_argument("--all", action="store_true")
    load.add_argument(
        "--date",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="Fetch a point-in-time reprint",
    )
    load.add_argument("--file", type=Path, help="Official XML saved manually")
    load.add_argument(
        "--source-url", help="Official whole-Act XML URL for the saved file"
    )
    load.add_argument("--downloaded-on", type=date.fromisoformat, metavar="YYYY-MM-DD")
    commands.add_parser("status", help="Show the 50 most recent ingestion attempts")
    commands.add_parser(
        "validate", help="Revalidate stored versions against their archived originals"
    )
    args = parser.parse_args(argv)
    if args.command == "ingest":
        if args.file and (
            args.all or args.date or not args.source_url or not args.downloaded_on
        ):
            parser.error(
                "--file requires --act, --source-url and --downloaded-on. Omit --date."
            )
        if not args.file and (args.source_url or args.downloaded_on):
            parser.error("--source-url and --downloaded-on require --file")
    return args


async def run(args: argparse.Namespace, settings: Settings) -> int:
    sources = load_sources(settings.legislation_sources_file)
    if args.command == "list-sources":
        print_json(
            [
                {
                    **source.model_dump(),
                    "xml_url": source.xml_url(),
                    "official_source": source.html_url(),
                }
                for source in sources.values()
            ]
        )
        return 0
    if args.command == "ingest" and args.act and args.act not in sources:
        logger.error(
            "Unknown Act key %s. Use list-sources to see available keys.", args.act
        )
        return 1

    engine = create_database_engine(settings)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        if args.command == "status":
            async with sessions() as session:
                print_json(await get_runs(session))
            return 0
        if args.command == "validate":
            async with sessions() as session:
                report = await validate_corpus(
                    session, settings.legislation_storage, sources
                )
            print_json(report)
            return int(
                bool(report["errors"])
                or any(row["errors"] for row in report["versions"])
            )

        targets = sources.values() if args.all else (sources[args.act],)
        results = []
        async with httpx2.AsyncClient(timeout=8, follow_redirects=False) as client:
            fetcher = Fetcher(client)
            for source in targets:
                url = args.source_url or source.xml_url(args.date)
                if args.file:
                    retrieve = partial(
                        asyncio.to_thread,
                        read_local,
                        source,
                        args.file,
                        url,
                        args.downloaded_on,
                    )
                else:
                    retrieve = partial(fetcher.fetch, source, url)
                results.append(
                    await ingest(
                        sessions,
                        settings.legislation_storage,
                        source,
                        retrieve,
                        requested_url=url,
                    )
                )
        print_json(results)
        return int(any(row["status"] == "failed" for row in results))
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        return asyncio.run(run(args, Settings()))
    except SQLAlchemyError:
        logger.error(
            "Database unavailable or corpus schema missing. "
            "Check settings and run Alembic upgrade head."
        )
    except (OSError, ValueError) as exc:
        logger.error("%s", exc)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
