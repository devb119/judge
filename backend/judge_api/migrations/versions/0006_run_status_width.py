"""Widen workflow_runs.status to fit every run status

Revision ID: 0006_run_status_width
Revises: 0005_case_management

``completed_with_limitations`` (26 characters) did not fit VARCHAR(24), so a
run finishing with limitations could not record its terminal state. The
PostgreSQL integration suite found this; the in-memory test store cannot.
Widening a VARCHAR is a catalogue-only change in PostgreSQL.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_run_status_width"
down_revision: str | Sequence[str] | None = "0005_case_management"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, previous length, new length); used by the offline schema test.
WIDENED = (("workflow_runs", "status", 24, 32),)


def upgrade() -> None:
    for table, column, old, new in WIDENED:
        op.alter_column(
            table,
            column,
            existing_type=sa.String(old),
            type_=sa.String(new),
            existing_nullable=False,
        )


def downgrade() -> None:
    # Any row holding a status longer than the old width would block the
    # downgrade; fail clearly rather than truncate lifecycle data.
    for table, column, old, new in WIDENED:
        op.alter_column(
            table,
            column,
            existing_type=sa.String(new),
            type_=sa.String(old),
            existing_nullable=False,
        )
