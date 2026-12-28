"""Persistence for evaluation experiments.

``EvaluationStore`` is the interface; ``PostgresEvaluationStore`` is the only
runtime implementation, sharing the application's database and sessions.
Each method is one transaction. Unit tests use an in-memory double with the
same semantics (``tests/unit/evaluation_memory.py``).
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from judge_api.agents.handoff import canonical
from judge_api.agents.schemas import Contract
from judge_api.evaluation.models import (
    AnnotationRecord,
    BenchmarkCaseRecord,
    Exclusion,
    Experiment,
    Observation,
    ScoreSet,
)
from judge_api.persistence.models import WorkflowRun
from judge_api.persistence.postgres import unit
from judge_api.persistence.store import Conflict, NotFound

ExperimentStatus = Literal[
    "planned",
    "running",
    "cancel_requested",
    "cancelled",
    "completed",
    "budget_exhausted",
    "halted",
]
TERMINAL_EXPERIMENT = {
    "cancelled",
    "completed",
    "budget_exhausted",
    "halted",
}
ACTIVE_OBSERVATION = {"queued", "running"}
# Run statuses map one-to-one onto observation statuses, except that a run
# waiting for cooperative cancellation is still running.
RUN_TO_OBSERVATION = {
    "queued": "queued",
    "running": "running",
    "cancellation_requested": "running",
    "completed": "completed",
    "completed_with_limitations": "completed_with_limitations",
    "partial": "partial",
    "failed": "failed",
    "cancelled": "cancelled",
    "budget_exhausted": "budget_exhausted",
    "interrupted": "interrupted",
}


def now() -> datetime:
    return datetime.now(UTC)


class ExperimentSummary(Contract):
    id: UUID
    experiment_key: str
    name: str
    stage: str
    provider: Literal["mock", "openai"]
    paid: bool
    status: ExperimentStatus
    status_note: str | None
    dataset_id: str
    dataset_version: str
    observations: int
    by_status: dict[str, int]
    excluded: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ExperimentDetail(ExperimentSummary):
    spec: dict[str, Any]
    spec_sha256: str
    dataset_fingerprint: str
    corpus_fingerprint: str
    manifest: dict[str, Any]
    paid_confirmed_at: datetime | None
    cancel_requested_at: datetime | None


class ExperimentPage(Contract):
    items: list[ExperimentSummary]
    total: int
    limit: int
    offset: int


class ObservationRecord(Contract):
    id: UUID
    experiment_id: UUID
    observation_key: str
    attempt: int
    position: int
    benchmark_case_id: str
    family: str
    case_fingerprint: str
    condition: str
    repetition: int
    idempotency_key: str
    config: dict[str, Any]
    run_id: UUID | None
    status: str
    status_note: str | None
    queued_at: datetime | None
    finished_at: datetime | None
    excluded: bool = False
    exclusion_reason: str | None = None


class ScoreSetRecord(Contract):
    id: UUID
    experiment_id: UUID
    metrics_version: str
    label_fingerprint: str
    rows: list[dict[str, Any]]
    content_sha256: str
    created_at: datetime


class AnnotationRow(Contract):
    batch_id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")
    rubric_version: str = Field(min_length=1, max_length=32)
    reviewer_id: str = Field(pattern=r"^[A-Za-z0-9._-]{2,40}$")
    synthetic: bool
    unit: Literal["report", "claim", "citation", "issue"]
    item_key: str = Field(min_length=1, max_length=200)
    observation_key: str | None = Field(default=None, max_length=160)
    scores: dict[str, Any]


class ExperimentUsage(Contract):
    """Usage across an experiment's linked runs, accounted conservatively:
    runs still queued or running count at their per-run caps."""

    runs: int
    finished_runs: int
    in_flight_runs: int
    reported_input_tokens: int
    reported_output_tokens: int
    estimated_input_tokens: int
    estimated_output_tokens: int
    unknown_usage_runs: int
    in_flight_input_cap: int
    in_flight_output_cap: int
    # Estimated cost of finished runs only (None when any is unknown).
    estimated_cost_usd: float | None

    @property
    def committed_input(self) -> int:
        return (
            self.reported_input_tokens
            + self.estimated_input_tokens
            + self.in_flight_input_cap
        )

    @property
    def committed_output(self) -> int:
        return (
            self.reported_output_tokens
            + self.estimated_output_tokens
            + self.in_flight_output_cap
        )


@dataclass
class NewObservation:
    observation_key: str
    position: int
    benchmark_case_id: str
    family: str
    case_fingerprint: str
    condition: str
    repetition: int
    idempotency_key: str
    config: dict


@dataclass
class NewExperiment:
    experiment_key: str
    name: str
    stage: str
    spec: dict
    spec_sha256: str
    dataset_id: str
    dataset_version: str
    dataset_fingerprint: str
    corpus_fingerprint: str
    manifest: dict
    provider: str
    paid: bool
    observations: list[NewObservation]


def score_digest(rows: list[dict]) -> str:
    return hashlib.sha256(canonical(rows)).hexdigest()


class EvaluationStore(Protocol):
    async def create_experiment(
        self, new: NewExperiment
    ) -> tuple[ExperimentDetail, bool]: ...
    async def list_experiments(self, limit: int, offset: int) -> ExperimentPage: ...
    async def get_experiment(self, experiment_id: UUID) -> ExperimentDetail: ...
    async def find_experiment(self, key: str) -> ExperimentDetail | None: ...
    async def list_observations(
        self, experiment_id: UUID
    ) -> list[ObservationRecord]: ...
    async def benchmark_case(
        self, dataset_id: str, version: str, case_id: str, fingerprint: str
    ) -> tuple[UUID, UUID] | None: ...
    async def record_benchmark_case(
        self,
        dataset_id: str,
        version: str,
        case_id: str,
        fingerprint: str,
        persistent_case_id: UUID,
        revision_id: UUID,
    ) -> tuple[UUID, UUID]: ...
    async def attach_run(self, observation_id: UUID, run_id: UUID) -> None: ...
    async def mark_not_run(self, observation_id: UUID, note: str) -> None: ...
    async def sync_observations(self, experiment_id: UUID) -> int: ...
    async def set_status(
        self, experiment_id: UUID, status: str, note: str | None = None
    ) -> ExperimentDetail: ...
    async def confirm_paid(self, experiment_id: UUID) -> ExperimentDetail: ...
    async def request_cancel(self, experiment_id: UUID) -> ExperimentDetail: ...
    async def exclude(
        self, observation_id: UUID, reason: str, decided_by: str
    ) -> None: ...
    async def add_score_set(
        self,
        experiment_id: UUID,
        metrics_version: str,
        label_fingerprint: str,
        rows: list[dict],
    ) -> ScoreSetRecord: ...
    async def latest_score_set(self, experiment_id: UUID) -> ScoreSetRecord | None: ...
    async def add_annotations(
        self, experiment_id: UUID, rows: list[AnnotationRow]
    ) -> int: ...
    async def list_annotations(self, experiment_id: UUID) -> list[AnnotationRow]: ...
    async def usage(self, experiment_id: UUID) -> ExperimentUsage: ...
    async def active_experiments(self) -> list[UUID]: ...


def detail_of(
    row: Experiment, counts: dict[str, int], excluded: int
) -> ExperimentDetail:
    return ExperimentDetail(
        id=row.id,
        experiment_key=row.experiment_key,
        name=row.name,
        stage=row.stage,
        provider=row.provider,
        paid=row.paid,
        status=row.status,
        status_note=row.status_note,
        dataset_id=row.dataset_id,
        dataset_version=row.dataset_version,
        observations=sum(counts.values()),
        by_status=counts,
        excluded=excluded,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        spec=row.spec,
        spec_sha256=row.spec_sha256,
        dataset_fingerprint=row.dataset_fingerprint,
        corpus_fingerprint=row.corpus_fingerprint,
        manifest=row.manifest,
        paid_confirmed_at=row.paid_confirmed_at,
        cancel_requested_at=row.cancel_requested_at,
    )


def observation_of(row: Observation, reason: str | None) -> ObservationRecord:
    return ObservationRecord(
        id=row.id,
        experiment_id=row.experiment_id,
        observation_key=row.observation_key,
        attempt=row.attempt,
        position=row.position,
        benchmark_case_id=row.benchmark_case_id,
        family=row.family,
        case_fingerprint=row.case_fingerprint,
        condition=row.condition,
        repetition=row.repetition,
        idempotency_key=row.idempotency_key,
        config=row.config,
        run_id=row.run_id,
        status=row.status,
        status_note=row.status_note,
        queued_at=row.queued_at,
        finished_at=row.finished_at,
        excluded=reason is not None,
        exclusion_reason=reason,
    )


class PostgresEvaluationStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def _counts(self, session: AsyncSession, experiment_id: UUID):
        rows = (
            await session.execute(
                select(Observation.status, func.count())
                .where(Observation.experiment_id == experiment_id)
                .group_by(Observation.status)
            )
        ).all()
        excluded = await session.scalar(
            select(func.count())
            .select_from(Exclusion)
            .join(Observation, Observation.id == Exclusion.observation_id)
            .where(Observation.experiment_id == experiment_id)
        )
        return dict(sorted((s, n) for s, n in rows)), excluded or 0

    async def _detail(self, session: AsyncSession, row: Experiment):
        counts, excluded = await self._counts(session, row.id)
        return detail_of(row, counts, excluded)

    async def _experiment(self, session: AsyncSession, experiment_id: UUID, lock=False):
        query = select(Experiment).where(Experiment.id == experiment_id)
        if lock:
            query = query.with_for_update()
        row = (
            await session.scalars(query.execution_options(populate_existing=True))
        ).first()
        if row is None:
            raise NotFound("Experiment not found.")
        return row

    @unit
    async def create_experiment(self, new: NewExperiment):
        async with self.sessions.begin() as session:
            existing = await session.scalar(
                select(Experiment)
                .where(Experiment.experiment_key == new.experiment_key)
                .with_for_update()
            )
            if existing is not None:
                if existing.spec_sha256 != new.spec_sha256:
                    raise Conflict(
                        "experiment_exists",
                        "An experiment with this ID exists with a different "
                        "specification. Use a new experiment ID.",
                        experiment_id=str(existing.id),
                    )
                return await self._detail(session, existing), False
            row = Experiment(
                id=uuid4(),
                experiment_key=new.experiment_key,
                name=new.name,
                stage=new.stage,
                spec=new.spec,
                spec_sha256=new.spec_sha256,
                dataset_id=new.dataset_id,
                dataset_version=new.dataset_version,
                dataset_fingerprint=new.dataset_fingerprint,
                corpus_fingerprint=new.corpus_fingerprint,
                manifest=new.manifest,
                provider=new.provider,
                paid=new.paid,
                status="planned",
            )
            session.add(row)
            await session.flush()
            session.add_all(
                Observation(
                    id=uuid4(),
                    experiment_id=row.id,
                    attempt=1,
                    status="planned",
                    **o.__dict__,
                )
                for o in new.observations
            )
            await session.flush()
            await session.refresh(row)
            return await self._detail(session, row), True

    @unit
    async def list_experiments(self, limit: int, offset: int) -> ExperimentPage:
        async with self.sessions() as session:
            total = await session.scalar(select(func.count()).select_from(Experiment))
            rows = (
                await session.scalars(
                    select(Experiment)
                    .order_by(Experiment.created_at.desc(), Experiment.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            ids = [r.id for r in rows]
            counts: dict[UUID, dict[str, int]] = {i: {} for i in ids}
            excluded: dict[UUID, int] = dict.fromkeys(ids, 0)
            if ids:
                for eid, status, n in (
                    await session.execute(
                        select(
                            Observation.experiment_id, Observation.status, func.count()
                        )
                        .where(Observation.experiment_id.in_(ids))
                        .group_by(Observation.experiment_id, Observation.status)
                    )
                ).all():
                    counts[eid][status] = n
                for eid, n in (
                    await session.execute(
                        select(Observation.experiment_id, func.count())
                        .join(Exclusion, Exclusion.observation_id == Observation.id)
                        .where(Observation.experiment_id.in_(ids))
                        .group_by(Observation.experiment_id)
                    )
                ).all():
                    excluded[eid] = n
            items = [
                ExperimentSummary(
                    **{
                        k: v
                        for k, v in detail_of(
                            r, dict(sorted(counts[r.id].items())), excluded[r.id]
                        )
                        .model_dump()
                        .items()
                        if k in ExperimentSummary.model_fields
                    }
                )
                for r in rows
            ]
            return ExperimentPage(
                items=items, total=total or 0, limit=limit, offset=offset
            )

    @unit
    async def get_experiment(self, experiment_id: UUID) -> ExperimentDetail:
        async with self.sessions() as session:
            return await self._detail(
                session, await self._experiment(session, experiment_id)
            )

    @unit
    async def find_experiment(self, key: str) -> ExperimentDetail | None:
        async with self.sessions() as session:
            row = await session.scalar(
                select(Experiment).where(Experiment.experiment_key == key)
            )
            return await self._detail(session, row) if row else None

    @unit
    async def list_observations(self, experiment_id: UUID) -> list[ObservationRecord]:
        async with self.sessions() as session:
            await self._experiment(session, experiment_id)
            rows = (
                await session.execute(
                    select(Observation, Exclusion.reason)
                    .outerjoin(Exclusion, Exclusion.observation_id == Observation.id)
                    .where(Observation.experiment_id == experiment_id)
                    .order_by(Observation.position, Observation.attempt)
                )
            ).all()
            return [observation_of(o, reason) for o, reason in rows]

    @unit
    async def benchmark_case(self, dataset_id, version, case_id, fingerprint):
        async with self.sessions() as session:
            row = await session.scalar(
                select(BenchmarkCaseRecord).where(
                    BenchmarkCaseRecord.dataset_id == dataset_id,
                    BenchmarkCaseRecord.dataset_version == version,
                    BenchmarkCaseRecord.benchmark_case_id == case_id,
                    BenchmarkCaseRecord.case_fingerprint == fingerprint,
                )
            )
            return (row.case_id, row.revision_id) if row else None

    @unit
    async def record_benchmark_case(
        self, dataset_id, version, case_id, fingerprint, persistent_case_id, revision_id
    ):
        async with self.sessions.begin() as session:
            row = await session.scalar(
                select(BenchmarkCaseRecord).where(
                    BenchmarkCaseRecord.dataset_id == dataset_id,
                    BenchmarkCaseRecord.dataset_version == version,
                    BenchmarkCaseRecord.benchmark_case_id == case_id,
                    BenchmarkCaseRecord.case_fingerprint == fingerprint,
                )
            )
            if row is not None:
                return row.case_id, row.revision_id
            session.add(
                BenchmarkCaseRecord(
                    id=uuid4(),
                    dataset_id=dataset_id,
                    dataset_version=version,
                    benchmark_case_id=case_id,
                    case_fingerprint=fingerprint,
                    case_id=persistent_case_id,
                    revision_id=revision_id,
                )
            )
            return persistent_case_id, revision_id

    @unit
    async def attach_run(self, observation_id: UUID, run_id: UUID) -> None:
        async with self.sessions.begin() as session:
            row = await session.get(Observation, observation_id, with_for_update=True)
            if row is None:
                raise NotFound("Observation not found.")
            if row.run_id is not None:
                if row.run_id != run_id:
                    raise Conflict(
                        "observation_has_run",
                        "The observation is already linked to another run.",
                    )
                return
            row.run_id = run_id
            row.status = "queued"
            row.queued_at = now()

    @unit
    async def mark_not_run(self, observation_id: UUID, note: str) -> None:
        async with self.sessions.begin() as session:
            row = await session.get(Observation, observation_id, with_for_update=True)
            if row is None:
                raise NotFound("Observation not found.")
            if row.status == "planned":
                row.status = "not_run"
                row.status_note = note[:2000]
                row.finished_at = now()

    @unit
    async def sync_observations(self, experiment_id: UUID) -> int:
        """Copy linked run statuses onto observations; returns changed rows."""
        async with self.sessions.begin() as session:
            rows = (
                await session.execute(
                    select(Observation, WorkflowRun.status, WorkflowRun.finished_at)
                    .join(WorkflowRun, WorkflowRun.id == Observation.run_id)
                    .where(
                        Observation.experiment_id == experiment_id,
                        Observation.status.in_(ACTIVE_OBSERVATION),
                    )
                    .with_for_update(of=Observation)
                )
            ).all()
            changed = 0
            for observation, run_status, finished in rows:
                status = RUN_TO_OBSERVATION[run_status]
                if status != observation.status:
                    observation.status = status
                    observation.finished_at = finished
                    changed += 1
            return changed

    @unit
    async def set_status(self, experiment_id, status, note=None):
        async with self.sessions.begin() as session:
            row = await self._experiment(session, experiment_id, lock=True)
            if row.status in TERMINAL_EXPERIMENT and status != row.status:
                raise Conflict("experiment_finished", "The experiment has finished.")
            if status == "running" and row.started_at is None:
                row.started_at = now()
            if status in TERMINAL_EXPERIMENT and row.finished_at is None:
                row.finished_at = now()
            row.status = status
            if note is not None:
                row.status_note = note[:2000]
            await session.flush()
            return await self._detail(session, row)

    @unit
    async def confirm_paid(self, experiment_id: UUID) -> ExperimentDetail:
        async with self.sessions.begin() as session:
            row = await self._experiment(session, experiment_id, lock=True)
            if not row.paid:
                raise Conflict("not_paid", "The experiment makes no paid requests.")
            if row.paid_confirmed_at is None:
                row.paid_confirmed_at = now()
            await session.flush()
            return await self._detail(session, row)

    @unit
    async def request_cancel(self, experiment_id: UUID) -> ExperimentDetail:
        async with self.sessions.begin() as session:
            row = await self._experiment(session, experiment_id, lock=True)
            if row.status not in TERMINAL_EXPERIMENT:
                if row.status == "planned":
                    row.status = "cancelled"
                    row.finished_at = now()
                else:
                    row.status = "cancel_requested"
                if row.cancel_requested_at is None:
                    row.cancel_requested_at = now()
            await session.flush()
            return await self._detail(session, row)

    @unit
    async def exclude(self, observation_id: UUID, reason: str, decided_by: str) -> None:
        if len(reason.strip()) < 10:
            raise Conflict("reason_required", "An exclusion needs a stated reason.")
        async with self.sessions.begin() as session:
            if await session.get(Observation, observation_id) is None:
                raise NotFound("Observation not found.")
            existing = await session.scalar(
                select(Exclusion).where(Exclusion.observation_id == observation_id)
            )
            if existing is not None:
                raise Conflict(
                    "already_excluded", "The observation is already excluded."
                )
            session.add(
                Exclusion(
                    id=uuid4(),
                    observation_id=observation_id,
                    reason=reason.strip(),
                    decided_by=decided_by[:80],
                )
            )

    @unit
    async def add_score_set(
        self, experiment_id, metrics_version, label_fingerprint, rows
    ):
        async with self.sessions.begin() as session:
            await self._experiment(session, experiment_id)
            row = ScoreSet(
                id=uuid4(),
                experiment_id=experiment_id,
                metrics_version=metrics_version,
                label_fingerprint=label_fingerprint,
                rows=rows,
                content_sha256=score_digest(rows),
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return ScoreSetRecord.model_validate(row, from_attributes=True)

    @unit
    async def latest_score_set(self, experiment_id: UUID) -> ScoreSetRecord | None:
        async with self.sessions() as session:
            row = await session.scalar(
                select(ScoreSet)
                .where(ScoreSet.experiment_id == experiment_id)
                .order_by(ScoreSet.created_at.desc(), ScoreSet.id)
                .limit(1)
            )
            return (
                ScoreSetRecord.model_validate(row, from_attributes=True)
                if row
                else None
            )

    @unit
    async def add_annotations(
        self, experiment_id: UUID, rows: list[AnnotationRow]
    ) -> int:
        async with self.sessions.begin() as session:
            await self._experiment(session, experiment_id)
            session.add_all(
                AnnotationRecord(
                    id=uuid4(), experiment_id=experiment_id, **r.model_dump()
                )
                for r in rows
            )
            return len(rows)

    @unit
    async def list_annotations(self, experiment_id: UUID) -> list[AnnotationRow]:
        async with self.sessions() as session:
            rows = (
                await session.scalars(
                    select(AnnotationRecord)
                    .where(AnnotationRecord.experiment_id == experiment_id)
                    .order_by(AnnotationRecord.batch_id, AnnotationRecord.item_key)
                )
            ).all()
            return [
                AnnotationRow(**{k: getattr(r, k) for k in AnnotationRow.model_fields})
                for r in rows
            ]

    @unit
    async def active_experiments(self) -> list[UUID]:
        async with self.sessions() as session:
            return list(
                (
                    await session.scalars(
                        select(Experiment.id)
                        .where(Experiment.status.in_(("running", "cancel_requested")))
                        .order_by(Experiment.created_at)
                    )
                ).all()
            )

    @unit
    async def usage(self, experiment_id: UUID) -> ExperimentUsage:
        async with self.sessions() as session:
            runs = (
                await session.scalars(
                    select(WorkflowRun)
                    .join(Observation, Observation.run_id == WorkflowRun.id)
                    .where(Observation.experiment_id == experiment_id)
                )
            ).all()
            return usage_of(
                [
                    {
                        "status": r.status,
                        "input_tokens": r.input_tokens,
                        "output_tokens": r.output_tokens,
                        "estimated_input_tokens": r.estimated_input_tokens,
                        "estimated_output_tokens": r.estimated_output_tokens,
                        "estimated_cost_usd": None
                        if r.estimated_cost_usd is None
                        else float(r.estimated_cost_usd),
                        "cost_basis": r.cost_basis,
                        "provider": r.provider,
                        "unknown_usage_executions": (r.usage or {}).get(
                            "unknown_usage_executions", 0
                        ),
                        "max_input_tokens": r.config["budgets"]["max_input_tokens"],
                        "max_output_tokens": r.config["budgets"]["max_output_tokens"],
                    }
                    for r in runs
                ]
            )


IN_FLIGHT = {"queued", "running", "cancellation_requested"}


def usage_of(runs: list[dict]) -> ExperimentUsage:
    """Aggregate run usage. Shared by the PostgreSQL store and its test double."""
    fields = {
        "reported_input_tokens": 0,
        "reported_output_tokens": 0,
        "estimated_input_tokens": 0,
        "estimated_output_tokens": 0,
        "in_flight_input_cap": 0,
        "in_flight_output_cap": 0,
    }
    unknown = finished = in_flight = 0
    cost: float | None = 0.0
    for run in runs:
        if run["status"] in IN_FLIGHT:
            in_flight += 1
            fields["in_flight_input_cap"] += run["max_input_tokens"]
            fields["in_flight_output_cap"] += run["max_output_tokens"]
            continue
        finished += 1
        fields["reported_input_tokens"] += run["input_tokens"] or 0
        fields["reported_output_tokens"] += run["output_tokens"] or 0
        fields["estimated_input_tokens"] += run["estimated_input_tokens"] or 0
        fields["estimated_output_tokens"] += run["estimated_output_tokens"] or 0
        if run["unknown_usage_executions"]:
            unknown += 1
        if run["provider"] != "mock":
            if run["estimated_cost_usd"] is None or run["unknown_usage_executions"]:
                cost = None
            elif cost is not None:
                cost += run["estimated_cost_usd"]
    return ExperimentUsage(
        runs=len(runs),
        finished_runs=finished,
        in_flight_runs=in_flight,
        unknown_usage_runs=unknown,
        estimated_cost_usd=cost,
        **fields,
    )
