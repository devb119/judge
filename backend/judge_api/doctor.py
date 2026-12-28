"""Environment doctor: check a local JUDGE installation without changing it.

    python -m judge_api.doctor          # readable summary
    python -m judge_api.doctor --json   # machine-readable report

Every check is read-only. Nothing is written to the database or the
filesystem, no provider is called and no secret value is printed: settings
that hold credentials are reported only as set or not set. Exit status is 1
when any check fails, otherwise 0 (warnings do not fail).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.settings import REPOSITORY_ROOT, Settings

Status = Literal["ok", "warn", "fail", "skip"]
DOCTOR_VERSION = "doctor-1"
PACKAGES = ("fastapi", "pydantic", "sqlalchemy", "asyncpg", "alembic", "openai")
SECRET_SETTINGS = (
    "db_password",
    "llm_openai_api_key",
    "rag_openai_api_key",
    "execution_token",
)


@dataclass
class Check:
    name: str
    status: Status
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


def python_check() -> Check:
    version = sys.version_info
    ok = (version.major, version.minor) >= (3, 13)
    return Check(
        "python",
        "ok" if ok else "fail",
        f"Python {platform.python_version()}"
        + ("" if ok else "; Python 3.13 or newer is required."),
        {"executable_in_virtualenv": sys.prefix != sys.base_prefix},
    )


def packages_check() -> Check:
    versions, missing = {}, []
    for name in PACKAGES:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            missing.append(name)
    return Check(
        "python-packages",
        "fail" if missing else "ok",
        "Missing: " + ", ".join(missing)
        if missing
        else "Backend runtime packages are installed.",
        {"versions": versions},
    )


def settings_check(settings: Settings) -> Check:
    secrets = {
        name: getattr(settings, name, None) is not None for name in SECRET_SETTINGS
    }
    env_file = (REPOSITORY_ROOT / ".env").exists()
    remote = {
        "llm_provider": settings.llm_provider,
        "rag_provider": settings.rag_provider,
        "remote_generation_allowed": settings.workflow_allow_remote_generation,
        "remote_embedding_allowed": settings.workflow_allow_remote_embedding,
    }
    problems = []
    if not secrets["db_password"]:
        problems.append("JUDGE_DB_PASSWORD is not set.")
    return Check(
        "settings",
        "warn" if problems else "ok",
        " ".join(problems) or "Settings load; credentials are reported as set only.",
        {"env_file_present": env_file, "set": secrets, **remote},
    )


async def database_checks(settings: Settings) -> list[Check]:
    from judge_api.database import create_database_engine
    from judge_api.system import corpus_status, retrieval_status

    if settings.db_password is None:
        return [Check("database", "skip", "No database password configured.")]
    expected = sorted(
        ScriptDirectory(str(Path(__file__).with_name("migrations"))).get_heads()
    )
    engine = create_database_engine(settings)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    checks: list[Check] = []
    try:
        async with asyncio.timeout(10), sessions() as session:
            connection = await session.connection()
            server = await connection.scalar(text("SHOW server_version"))
            vector = await connection.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            heads = sorted(
                await connection.run_sync(
                    lambda sync: MigrationContext.configure(sync).get_current_heads()
                )
            )
            major = int(str(server).split(".")[0])
            checks.append(
                Check(
                    "database",
                    "ok" if major >= 17 else "warn",
                    f"PostgreSQL {server} is reachable."
                    + (
                        ""
                        if major >= 17
                        else " Compose and CI use PostgreSQL 17; results on "
                        "older servers are untested there."
                    ),
                    {"server_version": server, "database": settings.db_name},
                )
            )
            checks.append(
                Check(
                    "pgvector",
                    "ok" if vector else "fail",
                    f"pgvector {vector} is installed."
                    if vector
                    else "The vector extension is missing.",
                )
            )
            migrated = heads == expected
            checks.append(
                Check(
                    "migrations",
                    "ok" if migrated else "fail",
                    "The schema is at the migration head."
                    if migrated
                    else "Run python -m alembic -c backend/alembic.ini upgrade head.",
                    {"current": heads, "expected": expected},
                )
            )
            if not migrated:
                return checks
            for status in (
                await corpus_status(session),
                await retrieval_status(session, settings),
            ):
                checks.append(
                    Check(
                        status.name,
                        {"ok": "ok", "degraded": "warn"}.get(status.status, "warn"),
                        status.summary,
                        status.details,
                    )
                )
            counts = {}
            for table in (
                "cases",
                "workflow_runs",
                "evaluation_experiments",
                "evaluation_observations",
            ):
                counts[table] = await connection.scalar(
                    text(f"SELECT count(*) FROM {table}")  # noqa: S608 (fixed names)
                )
            checks.append(Check("records", "ok", "Record counts (read-only).", counts))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        checks.append(
            Check(
                "database",
                "fail",
                f"PostgreSQL is not reachable ({type(exc).__name__}). Check the "
                "JUDGE_DB_* settings and that the server is running.",
                {"host": settings.db_host, "port": settings.db_port},
            )
        )
    finally:
        await engine.dispose()
    return checks


def storage_check(settings: Settings) -> Check:
    path = Path(settings.legislation_storage)
    files = list(path.rglob("*.xml")) if path.exists() else []
    return Check(
        "legislation-archive",
        "ok" if files else "warn",
        f"{len(files)} archived official XML files."
        if files
        else "No archived legislation files. Ingest the corpus with the "
        "legislation CLI.",
        {"path_exists": path.exists()},
    )


def benchmark_check() -> Check:
    from judge_api.evaluation.datasets import DatasetError, list_datasets, load_dataset
    from judge_api.evaluation.datasets import validate as validate_dataset

    results = {}
    failed = False
    for dataset_id, version in list_datasets():
        try:
            problems = validate_dataset(load_dataset(dataset_id, version))
        except DatasetError as error:
            results[f"{dataset_id}@{version}"] = {"error": str(error)}
            failed = True
            continue
        errors = [p for p in problems if p.level == "error"]
        failed = failed or bool(errors)
        results[f"{dataset_id}@{version}"] = {"errors": len(errors)}
    return Check(
        "benchmarks",
        "fail" if failed else ("ok" if results else "warn"),
        "Benchmark datasets pass structural validation."
        if results and not failed
        else "No benchmark datasets found."
        if not results
        else "A benchmark dataset has validation errors.",
        results,
    )


def openapi_check() -> Check:
    from judge_api.openapi import contract

    path = REPOSITORY_ROOT / "frontend/src/api/generated/openapi.json"
    if not path.exists():
        return Check("openapi", "warn", "The generated OpenAPI file is missing.")
    current = path.read_text("utf-8") == contract()
    return Check(
        "openapi",
        "ok" if current else "warn",
        "The frontend OpenAPI contract matches the backend."
        if current
        else "The frontend contract is stale: run python -m judge_api.openapi "
        "--output frontend/src/api/generated/openapi.json, then npm run api:types.",
    )


def frontend_check() -> Check:
    node = shutil.which("node")
    details: dict[str, Any] = {
        "node_modules": (REPOSITORY_ROOT / "frontend/node_modules").exists()
    }
    if node is None:
        return Check("frontend", "warn", "Node.js is not on PATH.", details)
    try:
        version = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        version = "unknown"
    details["node"] = version
    major = int(version.lstrip("v").split(".")[0]) if version[1:2].isdigit() else 0
    problems = []
    if major and major < 24:
        problems.append("Node.js 24 LTS is required.")
    if not details["node_modules"]:
        problems.append("Run npm --prefix frontend ci.")
    return Check(
        "frontend",
        "warn" if problems else "ok",
        " ".join(problems) or f"Node.js {version} and dependencies are present.",
        details,
    )


def git_check() -> Check:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return Check("git", "skip", "Git is not available.")
    if commit.returncode:
        return Check("git", "skip", "Not a Git checkout.")
    changed = len([line for line in dirty.stdout.splitlines() if line.strip()])
    return Check(
        "git",
        "ok",
        f"Commit {commit.stdout.strip()}"
        + (f" with {changed} uncommitted changes." if changed else ", clean."),
        {"commit": commit.stdout.strip(), "uncommitted_paths": changed},
    )


def load_settings() -> tuple[Settings | None, Check | None]:
    """Settings, or a failed check naming the invalid fields. Pydantic error
    messages can include the rejected value, so only field names and error
    types are reported."""
    try:
        return Settings(), None
    except ValidationError as error:
        fields = [
            {"field": ".".join(str(p) for p in e["loc"]), "error": e["type"]}
            for e in error.errors()
        ]
        return None, Check(
            "settings",
            "fail",
            "Settings are invalid: "
            + ", ".join(f["field"] for f in fields)
            + ". Values are not shown.",
            {"invalid": fields},
        )


async def run_checks(
    settings: Settings | None, failure: Check | None = None
) -> list[Check]:
    if settings is None:
        return [
            python_check(),
            packages_check(),
            failure or Check("settings", "fail", "Settings could not be loaded."),
            git_check(),
            benchmark_check(),
        ]
    checks = [
        python_check(),
        packages_check(),
        settings_check(settings),
        git_check(),
        storage_check(settings),
        benchmark_check(),
        openapi_check(),
        frontend_check(),
    ]
    checks += await database_checks(settings)
    return checks


def report(checks: list[Check]) -> dict[str, Any]:
    order = {"fail": 0, "warn": 1, "ok": 2, "skip": 3}
    worst = min((c.status for c in checks), key=order.get, default="ok")
    return {
        "doctor_version": DOCTOR_VERSION,
        "overall": {"fail": "fail", "warn": "warn"}.get(worst, "ok"),
        "checks": [asdict(c) for c in checks],
        "note": "Read-only checks. No provider was called and no secret is shown.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a local JUDGE installation.")
    parser.add_argument("--json", action="store_true", help="Machine-readable output.")
    args = parser.parse_args(argv)
    settings, failure = load_settings()
    result = report(asyncio.run(run_checks(settings, failure)))
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        marks = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
        for check in result["checks"]:
            print(f"[{marks[check['status']]}] {check['name']}: {check['summary']}")
        print(f"Overall: {result['overall']}")
    return 1 if result["overall"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
