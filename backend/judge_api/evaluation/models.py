"""Relational schema for evaluation experiments (migration 0007).

Experiments reference genuine workflow runs; they never copy run outputs or
corpus text. Specifications, manifests, score sets, annotations and
exclusions are immutable. Experiments and observations cannot be deleted, so
no observation can silently disappear from an analysis; an observation is
removed from an analysis only by an explicit, reasoned exclusion record.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from judge_api.legislation.models import LegalBase
from judge_api.persistence.models import SHA256, values

EXPERIMENT_STATUSES = (
    "planned",
    "running",
    "cancel_requested",
    "cancelled",
    "completed",
    "budget_exhausted",
    "halted",
)
OBSERVATION_STATUSES = (
    "planned",
    "queued",
    "running",
    "completed",
    "completed_with_limitations",
    "partial",
    "failed",
    "cancelled",
    "budget_exhausted",
    "interrupted",
    "not_run",
)
ANNOTATION_UNITS = ("report", "claim", "citation", "issue")


def created() -> Any:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Experiment(LegalBase):
    __tablename__ = "evaluation_experiments"
    __table_args__ = (
        CheckConstraint(
            values("status", EXPERIMENT_STATUSES), name="ck_experiment_status"
        ),
        CheckConstraint(
            values("provider", ("mock", "openai")), name="ck_experiment_provider"
        ),
        CheckConstraint(f"spec_sha256 ~ {SHA256}", name="ck_experiment_spec_sha"),
        CheckConstraint(
            f"dataset_fingerprint ~ {SHA256}", name="ck_experiment_dataset_fp"
        ),
        CheckConstraint(
            f"corpus_fingerprint ~ {SHA256}", name="ck_experiment_corpus_fp"
        ),
        CheckConstraint(
            "NOT paid OR provider <> 'mock'", name="ck_experiment_paid_provider"
        ),
        CheckConstraint(
            "paid_confirmed_at IS NULL OR paid", name="ck_experiment_paid_confirmation"
        ),
        UniqueConstraint("experiment_key", name="uq_experiment_key"),
        Index("ix_evaluation_experiments_created", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160))
    stage: Mapped[str] = mapped_column(String(24))
    spec: Mapped[dict] = mapped_column(JSONB)
    spec_sha256: Mapped[str] = mapped_column(String(64))
    dataset_id: Mapped[str] = mapped_column(String(64))
    dataset_version: Mapped[str] = mapped_column(String(24))
    dataset_fingerprint: Mapped[str] = mapped_column(String(64))
    corpus_fingerprint: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(String(16))
    paid: Mapped[bool] = mapped_column(Boolean)
    paid_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24))
    status_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class BenchmarkCaseRecord(LegalBase):
    """The persistent case created for one benchmark input version."""

    __tablename__ = "evaluation_benchmark_cases"
    __table_args__ = (
        CheckConstraint(f"case_fingerprint ~ {SHA256}", name="ck_benchmark_case_fp"),
        UniqueConstraint(
            "dataset_id",
            "dataset_version",
            "benchmark_case_id",
            "case_fingerprint",
            name="uq_benchmark_case_input",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(64))
    dataset_version: Mapped[str] = mapped_column(String(24))
    benchmark_case_id: Mapped[str] = mapped_column(String(64))
    case_fingerprint: Mapped[str] = mapped_column(String(64))
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="RESTRICT"))
    revision_id: Mapped[UUID] = mapped_column(
        ForeignKey("case_revisions.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = created()


class Observation(LegalBase):
    __tablename__ = "evaluation_observations"
    __table_args__ = (
        CheckConstraint(
            values("status", OBSERVATION_STATUSES), name="ck_observation_status"
        ),
        CheckConstraint(f"case_fingerprint ~ {SHA256}", name="ck_observation_case_fp"),
        CheckConstraint("attempt IN (1, 2)", name="ck_observation_attempt"),
        CheckConstraint(
            "repetition >= 1 AND position >= 1", name="ck_observation_counts"
        ),
        CheckConstraint(
            "(status IN ('planned', 'not_run')) = (run_id IS NULL)",
            name="ck_observation_run",
        ),
        UniqueConstraint(
            "experiment_id",
            "observation_key",
            "attempt",
            name="uq_observation_attempt",
        ),
        UniqueConstraint("run_id", name="uq_observation_run"),
        Index("ix_evaluation_observations_order", "experiment_id", "position"),
        Index("ix_evaluation_observations_status", "experiment_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_experiments.id", ondelete="RESTRICT")
    )
    observation_key: Mapped[str] = mapped_column(String(160))
    attempt: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer)
    benchmark_case_id: Mapped[str] = mapped_column(String(64))
    family: Mapped[str] = mapped_column(String(64))
    case_fingerprint: Mapped[str] = mapped_column(String(64))
    condition: Mapped[str] = mapped_column(String(50))
    repetition: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    config: Mapped[dict] = mapped_column(JSONB)
    run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(32))
    status_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Exclusion(LegalBase):
    """An explicit, reasoned exclusion of one observation from analysis."""

    __tablename__ = "evaluation_exclusions"
    __table_args__ = (
        CheckConstraint("length(reason) >= 10", name="ck_exclusion_reason"),
        UniqueConstraint("observation_id", name="uq_exclusion_observation"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    observation_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_observations.id", ondelete="RESTRICT")
    )
    reason: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = created()


class ScoreSet(LegalBase):
    """One immutable scoring pass over an experiment's observations."""

    __tablename__ = "evaluation_score_sets"
    __table_args__ = (
        CheckConstraint(f"label_fingerprint ~ {SHA256}", name="ck_score_set_labels"),
        CheckConstraint(f"content_sha256 ~ {SHA256}", name="ck_score_set_sha"),
        Index("ix_evaluation_score_sets_experiment", "experiment_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_experiments.id", ondelete="RESTRICT")
    )
    metrics_version: Mapped[str] = mapped_column(String(32))
    label_fingerprint: Mapped[str] = mapped_column(String(64))
    rows: Mapped[list] = mapped_column(JSONB)
    content_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = created()


class AnnotationRecord(LegalBase):
    """An imported human (or explicitly synthetic) rubric annotation."""

    __tablename__ = "evaluation_annotations"
    __table_args__ = (
        CheckConstraint(values("unit", ANNOTATION_UNITS), name="ck_annotation_unit"),
        UniqueConstraint(
            "experiment_id",
            "batch_id",
            "reviewer_id",
            "item_key",
            name="uq_annotation_item",
        ),
        Index("ix_evaluation_annotations_experiment", "experiment_id", "reviewer_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_experiments.id", ondelete="RESTRICT")
    )
    batch_id: Mapped[str] = mapped_column(String(64))
    rubric_version: Mapped[str] = mapped_column(String(32))
    reviewer_id: Mapped[str] = mapped_column(String(40))
    synthetic: Mapped[bool] = mapped_column(Boolean)
    unit: Mapped[str] = mapped_column(String(10))
    item_key: Mapped[str] = mapped_column(String(200))
    observation_key: Mapped[str | None] = mapped_column(String(160))
    scores: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


TABLES = (
    "evaluation_experiments",
    "evaluation_benchmark_cases",
    "evaluation_observations",
    "evaluation_exclusions",
    "evaluation_score_sets",
    "evaluation_annotations",
)
