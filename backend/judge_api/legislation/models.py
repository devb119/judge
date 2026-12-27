from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class LegalBase(DeclarativeBase):
    pass


class LegalDocument(LegalBase):
    __tablename__ = "legal_documents"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    official_id: Mapped[str] = mapped_column(String(24), unique=True)
    title: Mapped[str] = mapped_column(String(250))
    jurisdiction: Mapped[str] = mapped_column(String(32))
    document_type: Mapped[str] = mapped_column(String(32))
    official_source: Mapped[str] = mapped_column(Text)


class LegalVersion(LegalBase):
    __tablename__ = "legal_document_versions"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "version_key", name="uq_legal_document_version_key"
        ),
        CheckConstraint(
            "effective_to >= effective_from", name="ck_legal_version_dates"
        ),
        CheckConstraint(
            "method IN ('download', 'manual')", name="ck_legal_version_method"
        ),
        CheckConstraint(
            "status IN ('validated', 'validated_with_warnings')",
            name="ck_legal_version_status",
        ),
        Index("ix_legal_version_document_date", "document_id", "effective_from"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_documents.id", ondelete="CASCADE")
    )
    version_key: Mapped[str] = mapped_column(String(150))
    official_version_id: Mapped[str | None] = mapped_column(String(120))
    effective_from: Mapped[date | None]
    effective_to: Mapped[date | None]
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    downloaded_on: Mapped[date]
    source_url: Mapped[str] = mapped_column(Text)
    citation_url: Mapped[str] = mapped_column(Text)
    original_sha256: Mapped[str] = mapped_column(String(64))
    parsed_sha256: Mapped[str] = mapped_column(String(64))
    storage_ref: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(32))
    warnings: Mapped[list[str]] = mapped_column(JSONB)


class LegalProvision(LegalBase):
    __tablename__ = "legal_provisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ("version_id", "parent_path"),
            ("legal_provisions.version_id", "legal_provisions.path"),
            name="fk_legal_provision_parent",
            deferrable=True,
            initially="DEFERRED",
        ),
        UniqueConstraint("version_id", "position", name="uq_legal_provision_position"),
        CheckConstraint("position > 0", name="ck_legal_provision_position"),
        CheckConstraint(
            "status IN ('present', 'repealed', 'omitted', 'expired')",
            name="ck_legal_provision_status",
        ),
    )

    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_document_versions.id", ondelete="CASCADE"), primary_key=True
    )
    path: Mapped[str] = mapped_column(String(750), primary_key=True)
    parent_path: Mapped[str | None] = mapped_column(String(750))
    kind: Mapped[str] = mapped_column(String(32))
    number: Mapped[str | None] = mapped_column(Text)
    heading: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    source_anchor: Mapped[str | None] = mapped_column(String(300))
    position: Mapped[int]
    status: Mapped[str] = mapped_column(String(12))
    references: Mapped[list[dict[str, str]]] = mapped_column(JSONB)


class IngestionRun(LegalBase):
    __tablename__ = "legislation_ingestion_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'published', 'unchanged', 'failed')",
            name="ck_ingestion_run_status",
        ),
        CheckConstraint(
            "provision_count >= 0", name="ck_ingestion_run_provision_count"
        ),
        Index("ix_ingestion_run_started_at", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    target: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("legal_document_versions.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(12))
    provision_count: Mapped[int]
    warnings: Mapped[list[str]] = mapped_column(JSONB)
    errors: Mapped[list[str]] = mapped_column(JSONB)
