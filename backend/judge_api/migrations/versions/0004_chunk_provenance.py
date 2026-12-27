"""Preserve source boundaries within indexed retrieval passages."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004_chunk_provenance"
down_revision = "0003_legal_retrieval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "legal_chunks",
        sa.Column("segments", JSONB(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("legal_chunks", "segments")
