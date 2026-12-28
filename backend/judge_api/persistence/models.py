"""Relational schema for persistent cases, revisions and workflow runs.

The tables share the legislation metadata so Alembic sees one schema. Deeply
nested agent outputs stay in JSONB; fields used for filtering, lifecycle
management, integrity and relationships are normalised columns. Historical
records are protected against UPDATE by database triggers (migration 0005).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from judge_api.legislation.models import LegalBase

CASE_CLASSIFICATIONS = ("fictional", "offline-benchmark", "real")
RESEARCH_USES = (
    "restricted",
    "local-research",
    "public-research",
    "authorised-benchmark",
)
CASE_STATUSES = ("active", "archived")
RUN_STATUSES = (
    "queued",
    "running",
    "cancellation_requested",
    "completed",
    "completed_with_limitations",
    "partial",
    "failed",
    "cancelled",
    "budget_exhausted",
    "interrupted",
)
TERMINAL_RUN_STATUSES = RUN_STATUSES[3:]
EXECUTION_STATUSES = ("completed", "failed", "skipped", "cancelled")
EVIDENCE_KINDS = ("document", "testimony", "allegation", "physical_record")
SHA256 = "'^[a-f0-9]{64}$'"


def values(column: str, options: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{option}'" for option in options)
    return f"{column} IN ({quoted})"


def now() -> Any:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Case(LegalBase):
    __tablename__ = "cases"
    __table_args__ = (
        CheckConstraint(
            values("classification", CASE_CLASSIFICATIONS),
            name="ck_case_classification",
        ),
        CheckConstraint(
            values("research_use", RESEARCH_USES), name="ck_case_research_use"
        ),
        # Real material is never research material; benchmarks are never public.
        CheckConstraint(
            "(classification = 'real' AND research_use = 'restricted') OR "
            "(classification = 'fictional' AND research_use IN "
            "('local-research', 'public-research')) OR "
            "(classification = 'offline-benchmark' AND research_use IN "
            "('restricted', 'authorised-benchmark'))",
            name="ck_case_research_use_classification",
        ),
        CheckConstraint(values("status", CASE_STATUSES), name="ck_case_status"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="ck_case_archived_at",
        ),
        CheckConstraint("revision_count >= 0", name="ck_case_revision_count"),
        CheckConstraint("version > 0", name="ck_case_version"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_case_title"),
        ForeignKeyConstraint(
            ("id", "current_revision_id"),
            ("case_revisions.case_id", "case_revisions.id"),
            name="fk_case_current_revision",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_cases_status_created", "status", "created_at", "id"),
        Index("ix_cases_classification_created", "classification", "created_at", "id"),
        Index("ix_cases_created", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, server_default="")
    jurisdiction: Mapped[str] = mapped_column(String(64))
    classification: Mapped[str] = mapped_column(String(20))
    research_use: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12), server_default="active")
    current_revision_id: Mapped[UUID | None]
    revision_count: Mapped[int] = mapped_column(Integer, server_default="0")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = now()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaseRevision(LegalBase):
    __tablename__ = "case_revisions"
    __table_args__ = (
        UniqueConstraint("case_id", "number", name="uq_case_revision_number"),
        UniqueConstraint("case_id", "id", name="uq_case_revision_identity"),
        ForeignKeyConstraint(
            ("case_id", "parent_revision_id"),
            ("case_revisions.case_id", "case_revisions.id"),
            name="fk_case_revision_parent",
        ),
        CheckConstraint("number > 0", name="ck_case_revision_number"),
        CheckConstraint(
            f"dossier_fingerprint ~ {SHA256}", name="ck_case_revision_fingerprint"
        ),
        CheckConstraint(f"revision_digest ~ {SHA256}", name="ck_case_revision_digest"),
        CheckConstraint(
            values("kind", CASE_CLASSIFICATIONS), name="ck_case_revision_kind"
        ),
        CheckConstraint(
            values("source", ("import", "api", "evidence-edit")),
            name="ck_case_revision_source",
        ),
        CheckConstraint(
            "(number = 1) = (parent_revision_id IS NULL)",
            name="ck_case_revision_parent",
        ),
        CheckConstraint(
            "evidence_count >= 0 AND charge_count >= 0 AND dispute_count >= 0 "
            "AND question_count >= 0",
            name="ck_case_revision_counts",
        ),
        Index("ix_case_revisions_fingerprint", "dossier_fingerprint"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    number: Mapped[int]
    parent_revision_id: Mapped[UUID | None]
    schema_version: Mapped[str] = mapped_column(String(16))
    dossier: Mapped[dict] = mapped_column(JSONB)
    dossier_fingerprint: Mapped[str] = mapped_column(String(64))
    revision_digest: Mapped[str] = mapped_column(String(64))
    dossier_case_ref: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))
    public_research: Mapped[bool] = mapped_column(Boolean)
    benchmark_authorised: Mapped[bool] = mapped_column(Boolean)
    as_of_date: Mapped[date | None] = mapped_column(Date)
    evidence_count: Mapped[int]
    charge_count: Mapped[int]
    dispute_count: Mapped[int]
    question_count: Mapped[int]
    evidence_metadata: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    changes: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    summary: Mapped[str] = mapped_column(Text, server_default="")
    source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = now()


class RevisionEvidence(LegalBase):
    """Supplied evidence as it stood in one revision. Never generated text."""

    __tablename__ = "revision_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ("case_id", "revision_id"),
            ("case_revisions.case_id", "case_revisions.id"),
            ondelete="CASCADE",
            name="fk_revision_evidence_revision",
        ),
        UniqueConstraint(
            "revision_id", "position", name="uq_revision_evidence_position"
        ),
        CheckConstraint(
            values("kind", EVIDENCE_KINDS), name="ck_revision_evidence_kind"
        ),
        CheckConstraint("origin = 'supplied'", name="ck_revision_evidence_origin"),
        CheckConstraint(
            values("change", ("added", "modified", "unchanged")),
            name="ck_revision_evidence_change",
        ),
        CheckConstraint(f"content_sha256 ~ {SHA256}", name="ck_revision_evidence_hash"),
        CheckConstraint(
            "position >= 0 AND first_revision_number > 0 "
            "AND content_revision_number >= first_revision_number",
            name="ck_revision_evidence_numbers",
        ),
        Index("ix_revision_evidence_identity", "case_id", "evidence_id"),
    )

    revision_id: Mapped[UUID] = mapped_column(primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(43), primary_key=True)
    case_id: Mapped[UUID]
    position: Mapped[int]
    kind: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    excerpt: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    source_date: Mapped[date | None] = mapped_column(Date)
    provenance: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    origin: Mapped[str] = mapped_column(String(12), server_default="supplied")
    first_revision_number: Mapped[int]
    content_revision_number: Mapped[int]
    change: Mapped[str] = mapped_column(String(10))


class WorkflowRun(LegalBase):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ("case_id", "revision_id"),
            ("case_revisions.case_id", "case_revisions.id"),
            name="fk_workflow_run_revision",
        ),
        CheckConstraint(values("status", RUN_STATUSES), name="ck_workflow_run_status"),
        CheckConstraint(
            values("profile", ("single-agent", "independent", "judge-centric")),
            name="ck_workflow_run_profile",
        ),
        CheckConstraint(
            values("mode", ("assistance", "research")), name="ck_workflow_run_mode"
        ),
        CheckConstraint(
            values("provider", ("mock", "openai")), name="ck_workflow_run_provider"
        ),
        CheckConstraint(
            f"dossier_fingerprint ~ {SHA256}", name="ck_workflow_run_fingerprint"
        ),
        CheckConstraint(f"request_digest ~ {SHA256}", name="ck_workflow_run_digest"),
        # A run is claimed at most once. Recovery never re-executes it.
        CheckConstraint("claims IN (0, 1)", name="ck_workflow_run_claims"),
        CheckConstraint(
            "(status = 'queued') = (started_at IS NULL AND claims = 0) "
            "OR status = 'cancelled'",
            name="ck_workflow_run_queued",
        ),
        CheckConstraint(
            "status NOT IN ('running', 'cancellation_requested') OR "
            "(worker_id IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_workflow_run_owner",
        ),
        CheckConstraint(
            f"({values('status', TERMINAL_RUN_STATUSES)}) = (finished_at IS NOT NULL)",
            name="ck_workflow_run_finished",
        ),
        CheckConstraint("last_sequence >= 0", name="ck_workflow_run_sequence"),
        CheckConstraint(
            "agent_executions >= 0 AND tool_calls >= 0", name="ck_workflow_run_counts"
        ),
        Index(
            "uq_workflow_run_idempotency",
            "case_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_workflow_runs_queue",
            "created_at",
            "id",
            postgresql_where=text("status = 'queued'"),
        ),
        Index(
            "ix_workflow_runs_leases",
            "lease_expires_at",
            postgresql_where=text("status IN ('running', 'cancellation_requested')"),
        ),
        Index("ix_workflow_runs_case_created", "case_id", "created_at", "id"),
        Index("ix_workflow_runs_status_created", "status", "created_at", "id"),
        Index("ix_workflow_runs_created", "created_at", "id"),
        Index("ix_workflow_runs_active_digest", "case_id", "request_digest"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    revision_id: Mapped[UUID]
    rerun_of: Mapped[UUID | None] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="SET NULL")
    )
    dossier_fingerprint: Mapped[str] = mapped_column(String(64))
    profile: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(12))
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(120))
    retrieval_mode: Mapped[str] = mapped_column(String(10))
    config: Mapped[dict] = mapped_column(JSONB)
    config_version: Mapped[str] = mapped_column(String(24))
    prompt_version: Mapped[str] = mapped_column(String(20))
    manifest: Mapped[dict] = mapped_column(JSONB)
    outcome: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    status: Mapped[str] = mapped_column(String(32))
    stage: Mapped[str] = mapped_column(String(32))
    termination_reason: Mapped[str | None] = mapped_column(String(40))
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    worker_id: Mapped[str | None] = mapped_column(String(120))
    claims: Mapped[int] = mapped_column(Integer, server_default="0")
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = now()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    cancel_acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    last_sequence: Mapped[int] = mapped_column(Integer, server_default="0")
    agent_executions: Mapped[int] = mapped_column(Integer, server_default="0")
    tool_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    estimated_input_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    estimated_output_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    cost_basis: Mapped[str | None] = mapped_column(String(32))
    usage: Mapped[dict] = mapped_column(JSONB, server_default="{}")


class AgentExecutionRecord(LegalBase):
    __tablename__ = "agent_executions"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_agent_execution_ordinal"),
        CheckConstraint(
            values("status", EXECUTION_STATUSES), name="ck_agent_execution_status"
        ),
        CheckConstraint(
            "ordinal >= 0 AND round >= 0 AND attempt > 0",
            name="ck_agent_execution_numbers",
        ),
        Index("ix_agent_executions_run_role", "run_id", "role"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE")
    )
    ordinal: Mapped[int]
    role: Mapped[str] = mapped_column(String(20))
    stage: Mapped[str] = mapped_column(String(32))
    task: Mapped[str] = mapped_column(String(24))
    round: Mapped[int]
    attempt: Mapped[int]
    status: Mapped[str] = mapped_column(String(12))
    critical: Mapped[bool]
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    submission_id: Mapped[UUID | None]
    question_id: Mapped[str | None] = mapped_column(String(8))
    error_code: Mapped[str | None] = mapped_column(String(40))
    usage_basis: Mapped[str] = mapped_column(String(12))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    duration_ms: Mapped[int]
    record: Mapped[dict] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SubmissionRecord(LegalBase):
    __tablename__ = "submissions"
    __table_args__ = (
        CheckConstraint(f"digest ~ {SHA256}", name="ck_submission_digest"),
        CheckConstraint(
            f"dossier_fingerprint ~ {SHA256}", name="ck_submission_fingerprint"
        ),
        Index("ix_submissions_run_role_kind", "run_id", "role", "kind"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE")
    )
    execution_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="CASCADE"), unique=True
    )
    ordinal: Mapped[int]
    role: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(24))
    stage: Mapped[str] = mapped_column(String(40))
    round: Mapped[int]
    disposition: Mapped[str] = mapped_column(String(12))
    question_id: Mapped[str | None] = mapped_column(String(8))
    contract_version: Mapped[str] = mapped_column(String(8))
    digest: Mapped[str] = mapped_column(String(64))
    dossier_fingerprint: Mapped[str] = mapped_column(String(64))
    claim_ids: Mapped[list] = mapped_column(JSONB)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = now()


class WorkflowEventRecord(LegalBase):
    __tablename__ = "workflow_events"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_workflow_event_sequence"),
    )

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True
    )
    sequence: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[UUID] = mapped_column(unique=True)
    type: Mapped[str] = mapped_column(String(48))
    stage: Mapped[str] = mapped_column(String(32))
    role: Mapped[str | None] = mapped_column(String(20))
    round: Mapped[int | None]
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    record_ids: Mapped[list] = mapped_column(JSONB)
    data: Mapped[dict] = mapped_column(JSONB)


class WorkflowReportRecord(LegalBase):
    __tablename__ = "workflow_reports"
    __table_args__ = (
        ForeignKeyConstraint(
            ("case_id", "revision_id"),
            ("case_revisions.case_id", "case_revisions.id"),
            name="fk_workflow_report_revision",
        ),
        CheckConstraint(
            f"dossier_fingerprint ~ {SHA256}", name="ck_workflow_report_fingerprint"
        ),
        CheckConstraint(f"report_sha256 ~ {SHA256}", name="ck_workflow_report_hash"),
        CheckConstraint(
            f"markdown_sha256 ~ {SHA256}", name="ck_workflow_report_markdown_hash"
        ),
    )

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[UUID]
    revision_id: Mapped[UUID]
    dossier_fingerprint: Mapped[str] = mapped_column(String(64))
    report_version: Mapped[str] = mapped_column(String(8))
    report: Mapped[dict] = mapped_column(JSONB)
    markdown: Mapped[str] = mapped_column(Text)
    report_sha256: Mapped[str] = mapped_column(String(64))
    markdown_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = now()


class RunAuthority(LegalBase):
    """Versioned legal authorities a run cited, linked to the existing corpus."""

    __tablename__ = "workflow_run_authorities"
    __table_args__ = (Index("ix_workflow_run_authorities_version", "version_id"),)

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True
    )
    authority_id: Mapped[str] = mapped_column(String(34), primary_key=True)
    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("legal_document_versions.id", ondelete="RESTRICT")
    )
    provision_path: Mapped[str] = mapped_column(String(750))
    status: Mapped[str] = mapped_column(String(16))
    cited_by: Mapped[list] = mapped_column(JSONB)
