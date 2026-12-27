"""Offline checks that the Phase 7 schema, migration and lifecycle agree.

These do not replace the PostgreSQL integration suite; they catch drift
between the SQLAlchemy models and the frozen migration DDL without a server.
"""

import importlib
import io
import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable

from judge_api.legislation.models import LegalBase
from judge_api.persistence import models
from judge_api.runs.lifecycle import TRANSITIONS
from judge_api.settings import Settings

MIGRATION = importlib.import_module(
    "judge_api.migrations.versions.0005_case_management"
)
TABLES = (
    "cases",
    "case_revisions",
    "revision_evidence",
    "workflow_runs",
    "agent_executions",
    "submissions",
    "workflow_events",
    "workflow_reports",
    "workflow_run_authorities",
)


def normalise(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def compiled() -> list[str]:
    dialect = postgresql.dialect()
    statements = []
    for name in TABLES:
        table = LegalBase.metadata.tables[name]
        statements.append(str(CreateTable(table).compile(dialect=dialect)))
        for index in sorted(table.indexes, key=lambda i: i.name):
            statements.append(str(CreateIndex(index).compile(dialect=dialect)))
    for fk in LegalBase.metadata.tables["cases"].foreign_key_constraints:
        statements.append(str(AddConstraint(fk).compile(dialect=dialect)))
    return [normalise(s) for s in statements]


def test_migration_ddl_matches_models():
    assert [normalise(s) for s in MIGRATION.TABLES] == compiled()


def test_historical_tables_have_immutability_triggers():
    assert set(MIGRATION.IMMUTABLE) == {
        "case_revisions",
        "revision_evidence",
        "agent_executions",
        "submissions",
        "workflow_events",
        "workflow_reports",
        "workflow_run_authorities",
    }


def test_trigger_transitions_match_application_lifecycle():
    trigger = next(f for f in MIGRATION.FUNCTIONS if "judge_check_run_update" in f)
    allowed = {}
    for old, targets in re.findall(
        r"OLD\.status = '(\w+)' AND NEW\.status IN \(([^)]*)\)", trigger
    ):
        allowed[old] = set(re.findall(r"'(\w+)'", targets))
    for status, targets in TRANSITIONS.items():
        assert allowed.get(status, set()) == set(targets), status
    assert set(models.RUN_STATUSES) == set(TRANSITIONS)


def test_offline_migration_sql_compiles():
    buffer = io.StringIO()
    config = Config(
        str(Path(__file__).resolve().parents[2] / "alembic.ini"),
        output_buffer=buffer,
        attributes={"settings": Settings(environment="test")},
    )
    command.upgrade(config, "0004_chunk_provenance:0005_case_management", sql=True)
    sql = buffer.getvalue()
    for name in TABLES:
        assert f"CREATE TABLE {name}" in sql
    assert "CREATE TRIGGER trg_workflow_runs_update" in sql
    assert "uq_workflow_run_idempotency" in sql
    buffer.truncate(0)
    command.downgrade(config, "0005_case_management:0004_chunk_provenance", sql=True)
    assert "DROP TABLE cases" in buffer.getvalue()
