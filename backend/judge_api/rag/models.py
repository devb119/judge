from datetime import datetime
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from judge_api.legislation.models import LegalBase

SEARCH_VECTOR = (
    "setweight(to_tsvector('english', heading), 'A') || "
    "setweight(to_tsvector('english', passage), 'B') || "
    "setweight(to_tsvector('english', act_title), 'C')"
)


class ChunkBuild(LegalBase):
    __tablename__ = "legal_chunk_builds"

    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_document_versions.id", ondelete="CASCADE"), primary_key=True
    )
    strategy: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_sha256: Mapped[str] = mapped_column(String(64))
    chunk_count: Mapped[int]


class LegalChunk(LegalBase):
    __tablename__ = "legal_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ("version_id", "strategy"),
            ("legal_chunk_builds.version_id", "legal_chunk_builds.strategy"),
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ("version_id", "path"),
            ("legal_provisions.version_id", "legal_provisions.path"),
            ondelete="CASCADE",
        ),
        Index("ix_legal_chunks_version_strategy", "version_id", "strategy"),
        Index("ix_legal_chunks_search", "search_vector", postgresql_using="gin"),
        CheckConstraint("token_count > 0", name="ck_legal_chunk_tokens"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    version_id: Mapped[UUID]
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_documents.id", ondelete="CASCADE")
    )
    strategy: Mapped[str] = mapped_column(String(32))
    path: Mapped[str] = mapped_column(String(750))
    kind: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(20))
    act_title: Mapped[str] = mapped_column(String(250))
    heading: Mapped[str] = mapped_column(Text)
    passage: Mapped[str] = mapped_column(Text)
    segments: Mapped[list[dict]] = mapped_column(JSONB, server_default="[]")
    content_sha256: Mapped[str] = mapped_column(String(64))
    token_count: Mapped[int]
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed(SEARCH_VECTOR, persisted=True)
    )


class ChunkProvision(LegalBase):
    __tablename__ = "legal_chunk_provisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ("version_id", "path"),
            ("legal_provisions.version_id", "legal_provisions.path"),
            ondelete="CASCADE",
        ),
        Index("ix_legal_chunk_provisions_version_path", "version_id", "path"),
    )

    chunk_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    version_id: Mapped[UUID]
    path: Mapped[str] = mapped_column(String(750), primary_key=True)
    ordinal: Mapped[int]


class ChunkEmbedding(LegalBase):
    __tablename__ = "legal_chunk_embeddings"
    __table_args__ = (
        CheckConstraint(
            "vector_dims(vector) = dimension", name="ck_legal_embedding_dimension"
        ),
        Index(
            "ix_legal_embedding_space",
            "provider",
            "model",
            "dimension",
            "configuration",
        ),
    )

    chunk_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    provider: Mapped[str] = mapped_column(String(16), primary_key=True)
    model: Mapped[str] = mapped_column(String(100), primary_key=True)
    dimension: Mapped[int] = mapped_column(primary_key=True)
    configuration: Mapped[str] = mapped_column(String(80), primary_key=True)
    content_sha256: Mapped[str] = mapped_column(String(64))
    vector: Mapped[list[float]] = mapped_column(Vector())


class IndexRun(LegalBase):
    __tablename__ = "legal_index_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(100))
    dimension: Mapped[int]
    configuration: Mapped[str] = mapped_column(String(80))
    strategy: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    embedded_count: Mapped[int]
    input_tokens: Mapped[int | None]
