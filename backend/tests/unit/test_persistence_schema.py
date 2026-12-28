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
WIDENING = importlib.import_module(
    "judge_api.migrations.versions.0006_run_status_width"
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


def as_of_0005(statements: list[str]) -> list[str]:
    """Undo later column widenings so the frozen 0005 DDL can be compared."""
    result = []
    for statement in statements:
        for table, column, old, new in WIDENING.WIDENED:
            if statement.startswith(f"CREATE TABLE {table} ("):
                statement = statement.replace(
                    f" {column} VARCHAR({new}) ", f" {column} VARCHAR({old}) ", 1
                )
        result.append(statement)
    return result


def test_migration_ddl_matches_models():
    assert [normalise(s) for s in MIGRATION.TABLES] == as_of_0005(compiled())


def test_widening_migration_matches_models():
    for table, column, old, new in WIDENING.WIDENED:
        assert LegalBase.metadata.tables[table].c[column].type.length == new
        assert new > old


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
    command.upgrade(config, "0004_chunk_provenance:head", sql=True)
    sql = buffer.getvalue()
    for name in TABLES:
        assert f"CREATE TABLE {name}" in sql
    assert "CREATE TRIGGER trg_workflow_runs_update" in sql
    assert "uq_workflow_run_idempotency" in sql
    assert "ALTER TABLE workflow_runs ALTER COLUMN status TYPE VARCHAR(32)" in sql
    buffer.truncate(0)
    command.downgrade(config, "head:0004_chunk_provenance", sql=True)
    assert "VARCHAR(24)" in buffer.getvalue()
    assert "DROP TABLE cases" in buffer.getvalue()


EVALUATION = importlib.import_module("judge_api.migrations.versions.0007_evaluation")


def test_evaluation_migration_ddl_matches_models():
    from judge_api.evaluation import models as evaluation_models

    dialect = postgresql.dialect()
    statements = []
    for name in evaluation_models.TABLES:
        table = LegalBase.metadata.tables[name]
        statements.append(str(CreateTable(table).compile(dialect=dialect)))
        for index in sorted(table.indexes, key=lambda i: i.name):
            statements.append(str(CreateIndex(index).compile(dialect=dialect)))
    assert [normalise(s) for s in EVALUATION.TABLES] == [
        normalise(s) for s in statements
    ]


def test_evaluation_records_cannot_be_deleted_or_rewritten():
    assert set(EVALUATION.UNDELETABLE) == set(
        __import__("judge_api.evaluation.models", fromlist=["TABLES"]).TABLES
    )
    assert {"evaluation_score_sets", "evaluation_annotations"} <= set(
        EVALUATION.IMMUTABLE
    )
    assert EVALUATION.down_revision == "0006_run_status_width"
