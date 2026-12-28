"""PostgreSQL implementation of the persistence interface.

Each public method is one transaction. Row locks (``FOR UPDATE``) serialise
revision numbering, idempotency checks, cancellation and worker writes;
``FOR UPDATE SKIP LOCKED`` lets workers claim queued runs without blocking
each other. Worker writes are accepted only from the run's current lease
owner.
"""

import functools
import hashlib
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import Select, delete, exists, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from judge_api.agents.schemas import Dossier, Submission
from judge_api.cases.revisions import (
    EvidenceState,
    ParentRevision,
    RevisionRejected,
    check_case_compatibility,
    prepare_revision,
)
from judge_api.cases.schemas import (
    DEFAULT_RESEARCH_USE,
    JURISDICTION,
    CaseCreate,
    CaseDeletion,
    CaseDetail,
    CaseFilters,
    CasePage,
    CaseSummary,
    CaseUpdate,
    EvidenceMetadata,
    EvidenceRecord,
    RevisionChanges,
    RevisionCreate,
    RevisionDetail,
    RevisionResult,
    RevisionSummary,
    check_research_use,
)
from judge_api.legislation.models import LegalDocument, LegalVersion
from judge_api.orchestration.schemas import (
    AgentExecution,
    BudgetState,
    FinalReport,
    WorkflowConfig,
    WorkflowEvent,
)
from judge_api.persistence.models import (
    CASE_CLASSIFICATIONS,
    CASE_STATUSES,
    RUN_STATUSES,
    AgentExecutionRecord,
    Case,
    CaseRevision,
    RevisionEvidence,
    RunAuthority,
    SubmissionRecord,
    WorkflowEventRecord,
    WorkflowReportRecord,
    WorkflowRun,
)
from judge_api.persistence.store import (
    CapacityExceeded,
    ClaimedRun,
    Conflict,
    Control,
    NewRun,
    NotFound,
    Progress,
    RunParts,
    Terminal,
    Unavailable,
)
from judge_api.runs.lifecycle import (
    INTERRUPTED_MESSAGE,
    check_transition,
    control_event,
    queued_data,
)
from judge_api.runs.schemas import (
    ACTIVE_STATUSES,
    CancelOutcome,
    ExecutionDetail,
    ExecutionSummary,
    Overview,
    ReportEnvelope,
    RunDetail,
    RunFilters,
    RunPage,
    RunSummary,
    SubmissionEntry,
    SubmissionPage,
)

QUEUE_LOCK = 7_342_001  # pg_advisory_xact_lock key serialising run admission
OWNED = ("running", "cancellation_requested")


def unit(method):
    """Translate database failures into store errors."""

    @functools.wraps(method)
    async def wrapper(*args, **kwargs):
        try:
            return await method(*args, **kwargs)
        except IntegrityError as exc:
            raise Conflict(
                "constraint_violation",
                "The change conflicts with existing records or database rules.",
            ) from exc
        except (OperationalError, OSError, TimeoutError) as exc:
            raise Unavailable("The database is unavailable.") from exc
        except DBAPIError as exc:
            if exc.connection_invalidated:
                raise Unavailable("The database is unavailable.") from exc
            raise

    return wrapper


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Row conversion


def case_summary(row: Case, run_count: int) -> CaseSummary:
    return CaseSummary(
        id=row.id,
        title=row.title,
        classification=row.classification,
        research_use=row.research_use,
        status=row.status,
        current_revision_id=row.current_revision_id,
        revision_count=row.revision_count,
        run_count=run_count,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        archived_at=row.archived_at,
    )


def revision_summary(row: CaseRevision) -> RevisionSummary:
    return RevisionSummary(
        id=row.id,
        case_id=row.case_id,
        number=row.number,
        parent_revision_id=row.parent_revision_id,
        schema_version=row.schema_version,
        dossier_fingerprint=row.dossier_fingerprint,
        dossier_case_ref=row.dossier_case_ref,
        kind=row.kind,
        public_research=row.public_research,
        benchmark_authorised=row.benchmark_authorised,
        as_of_date=row.as_of_date,
        evidence_count=row.evidence_count,
        charge_count=row.charge_count,
        dispute_count=row.dispute_count,
        question_count=row.question_count,
        source=row.source,
        summary=row.summary,
        changes=RevisionChanges.model_validate(row.changes),
        created_at=row.created_at,
    )


def revision_detail(row: CaseRevision) -> RevisionDetail:
    dossier = Dossier.model_validate(row.dossier)
    return RevisionDetail(
        **revision_summary(row).model_dump(),
        dossier=dossier,
        charges=dossier.charges,
        disputed_claims=dossier.disputed_claims,
        legal_questions=dossier.legal_questions,
        evidence_metadata={
            key: EvidenceMetadata.model_validate(value)
            for key, value in row.evidence_metadata.items()
        },
    )


def evidence_record(row: RevisionEvidence) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=row.evidence_id,
        case_id=row.case_id,
        revision_id=row.revision_id,
        position=row.position,
        kind=row.kind,
        label=row.label,
        source=row.source,
        excerpt=row.excerpt,
        content_sha256=row.content_sha256,
        source_date=row.source_date,
        provenance=row.provenance,
        origin=row.origin,
        first_revision_number=row.first_revision_number,
        content_revision_number=row.content_revision_number,
        change=row.change,
    )


SUMMARY_FIELDS = tuple(RunSummary.model_fields)


def run_summary(row: WorkflowRun, revision_number: int) -> RunSummary:
    data = {
        name: getattr(row, name)
        for name in SUMMARY_FIELDS
        if name not in {"revision_number", "estimated_cost_usd"}
    }
    cost = row.estimated_cost_usd
    return RunSummary(
        **data,
        revision_number=revision_number,
        estimated_cost_usd=float(cost) if cost is not None else None,
    )


def run_detail(row: WorkflowRun, revision_number: int, report: bool) -> RunDetail:
    return RunDetail(
        **run_summary(row, revision_number).model_dump(),
        dossier_fingerprint=row.dossier_fingerprint,
        config_version=row.config_version,
        prompt_version=row.prompt_version,
        config=WorkflowConfig.model_validate(row.config),
        manifest=row.manifest,
        outcome=row.outcome,
        usage=BudgetState.model_validate(row.usage) if row.usage else None,
        error_code=row.error_code,
        error_message=row.error_message,
        cancel_requested_at=row.cancel_requested_at,
        cancel_acknowledged_at=row.cancel_acknowledged_at,
        heartbeat_at=row.heartbeat_at,
        last_sequence=row.last_sequence,
        report_available=report,
    )


def execution_summary(row: AgentExecutionRecord) -> ExecutionSummary:
    return ExecutionSummary(
        **{
            name: getattr(row, name)
            for name in ExecutionSummary.model_fields
            if name != "record"
        }
    )


def event_model(row: WorkflowEventRecord) -> WorkflowEvent:
    return WorkflowEvent(
        event_id=row.event_id,
        run_id=row.run_id,
        sequence=row.sequence,
        timestamp=row.timestamp,
        type=row.type,
        stage=row.stage,
        role=row.role,
        round=row.round,
        record_ids=row.record_ids,
        data=row.data,
    )


def submission_entry(row: SubmissionRecord) -> SubmissionEntry:
    return SubmissionEntry(
        id=row.id,
        run_id=row.run_id,
        execution_id=row.execution_id,
        ordinal=row.ordinal,
        role=row.role,
        kind=row.kind,
        stage=row.stage,
        round=row.round,
        disposition=row.disposition,
        question_id=row.question_id,
        claim_ids=row.claim_ids,
        created_at=row.created_at,
        submission=Submission.model_validate(row.payload),
    )


def usage_columns(usage: BudgetState) -> dict:
    reported = bool(usage.reported_input_tokens or usage.reported_output_tokens)
    return {
        "agent_executions": usage.agent_executions,
        "tool_calls": usage.tool_calls,
        "input_tokens": usage.reported_input_tokens if reported else None,
        "output_tokens": usage.reported_output_tokens if reported else None,
        "estimated_input_tokens": usage.estimated_input_tokens,
        "estimated_output_tokens": usage.estimated_output_tokens,
        "estimated_cost_usd": usage.estimated_cost_usd,
        "cost_basis": usage.cost_basis,
        "usage": usage.model_dump(mode="json"),
    }


def event_row(run_id: UUID, event: WorkflowEvent) -> dict:
    if event.run_id != run_id:
        raise ValueError("An event belongs to a different run.")
    data = event.model_dump(mode="json")
    return {
        "run_id": run_id,
        "sequence": event.sequence,
        "event_id": event.event_id,
        "type": event.type,
        "stage": event.stage,
        "role": event.role,
        "round": event.round,
        "timestamp": event.timestamp,
        "record_ids": data["record_ids"],
        "data": data["data"],
    }


def execution_row(run_id: UUID, ordinal: int, e: AgentExecution) -> dict:
    return {
        "id": e.execution_id,
        "run_id": run_id,
        "ordinal": ordinal,
        "role": e.role,
        "stage": e.stage,
        "task": e.task,
        "round": e.round,
        "attempt": e.attempt,
        "status": e.status,
        "critical": e.critical,
        "provider": e.provider,
        "model": e.model,
        "prompt_version": e.prompt_version,
        "submission_id": e.submission_id,
        "question_id": e.question_id,
        "error_code": e.error_code,
        "usage_basis": e.usage_basis,
        "input_tokens": e.usage.input_tokens,
        "output_tokens": e.usage.output_tokens,
        "duration_ms": e.duration_ms,
        "record": e.model_dump(mode="json"),
        "started_at": e.started_at,
        "finished_at": e.finished_at,
    }


def submission_row(run_id: UUID, ordinal: int, s: Submission) -> dict:
    return {
        "id": s.submission_id,
        "run_id": run_id,
        "execution_id": s.run_id,
        "ordinal": ordinal,
        "role": s.role,
        "kind": s.kind,
        "stage": s.stage,
        "round": s.round,
        "disposition": s.disposition,
        "question_id": s.question_id,
        "contract_version": s.contract_version,
        "digest": s.digest,
        "dossier_fingerprint": s.dossier_fingerprint,
        "claim_ids": [c.id for c in [*s.facts, *s.legal_claims]],
        "payload": s.model_dump(mode="json"),
    }


class PostgresStore:
    def __init__(self, sessions: async_sessionmaker) -> None:
        self.sessions = sessions

    # Internal helpers

    @staticmethod
    async def lock_case(session: AsyncSession, case_id: UUID) -> Case:
        row = await session.scalar(
            select(Case).where(Case.id == case_id).with_for_update()
        )
        if row is None:
            raise NotFound("Case not found.")
        return row

    @staticmethod
    async def run_count(session: AsyncSession, case_id: UUID) -> int:
        return await session.scalar(
            select(func.count()).where(WorkflowRun.case_id == case_id)
        )

    async def case_detail(self, session: AsyncSession, case_id: UUID) -> CaseDetail:
        row = await session.get(Case, case_id, populate_existing=True)
        if row is None:
            raise NotFound("Case not found.")
        current = None
        if row.current_revision_id:
            revision = await session.get(CaseRevision, row.current_revision_id)
            current = revision_summary(revision)
        return CaseDetail(
            **case_summary(row, await self.run_count(session, case_id)).model_dump(),
            description=row.description,
            jurisdiction=row.jurisdiction,
            current_revision=current,
        )

    @staticmethod
    async def parent(session: AsyncSession, revision_id: UUID) -> ParentRevision:
        row = await session.get(CaseRevision, revision_id)
        evidence = (
            await session.scalars(
                select(RevisionEvidence).where(
                    RevisionEvidence.revision_id == revision_id
                )
            )
        ).all()
        return ParentRevision(
            id=row.id,
            number=row.number,
            dossier=Dossier.model_validate(row.dossier),
            revision_digest=row.revision_digest,
            evidence={
                e.evidence_id: EvidenceState(
                    e.content_sha256, e.first_revision_number, e.content_revision_number
                )
                for e in evidence
            },
            evidence_metadata={
                key: EvidenceMetadata.model_validate(value)
                for key, value in row.evidence_metadata.items()
            },
        )

    async def add_revision(
        self, session: AsyncSession, case: Case, data: RevisionCreate, source: str
    ) -> tuple[UUID, bool]:
        if case.status != "active":
            raise Conflict("case_archived", "Archived cases cannot be revised.")
        parent = (
            await self.parent(session, case.current_revision_id)
            if case.current_revision_id
            else None
        )
        prepared = prepare_revision(
            classification=case.classification,
            research_use=case.research_use,
            request=data,
            parent=parent,
            source=source,
        )
        if prepared is None:
            # Identical to the current revision: deterministic, no new record.
            return parent.id, False
        if data.base_revision_id != case.current_revision_id:
            raise Conflict(
                "stale_revision",
                "The base revision is not the case's current revision.",
                current_revision_id=str(case.current_revision_id)
                if case.current_revision_id
                else None,
            )
        if prepared.number != case.revision_count + 1:
            raise Conflict("revision_sequence", "Revision numbering is inconsistent.")
        session.add(CaseRevision(**prepared.columns(case.id)))
        await session.flush()
        if prepared.evidence_rows:
            await session.execute(
                insert(RevisionEvidence),
                [
                    {**row, "revision_id": prepared.id, "case_id": case.id}
                    for row in prepared.evidence_rows
                ],
            )
        case.current_revision_id = prepared.id
        case.revision_count = prepared.number
        case.updated_at = func.now()
        await session.flush()
        return prepared.id, True

    # Cases

    @unit
    async def create_case(self, data: CaseCreate) -> CaseDetail:
        async with self.sessions.begin() as session:
            case = Case(
                id=uuid4(),
                title=data.title,
                description=data.description,
                jurisdiction=JURISDICTION,
                classification=data.classification,
                research_use=data.research_use,
                status="active",
                revision_count=0,
                version=1,
            )
            session.add(case)
            await session.flush()
            if data.initial_revision is not None:
                await self.add_revision(session, case, data.initial_revision, "import")
            return await self.case_detail(session, case.id)

    @staticmethod
    def case_filters(query: Select, filters: CaseFilters) -> Select:
        if filters.status:
            query = query.where(Case.status == filters.status)
        if filters.classification:
            query = query.where(Case.classification == filters.classification)
        if filters.created_from:
            query = query.where(Case.created_at >= filters.created_from)
        if filters.created_to:
            query = query.where(Case.created_at < filters.created_to)
        if filters.query:
            pattern = (
                filters.query.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            query = query.where(Case.title.ilike(f"%{pattern}%", escape="\\"))
        return query

    @unit
    async def list_cases(
        self, filters: CaseFilters, limit: int, offset: int
    ) -> CasePage:
        async with self.sessions() as session:
            total = await session.scalar(
                self.case_filters(select(func.count()).select_from(Case), filters)
            )
            counts = (
                select(WorkflowRun.case_id, func.count().label("runs"))
                .group_by(WorkflowRun.case_id)
                .subquery()
            )
            query = self.case_filters(
                select(Case, func.coalesce(counts.c.runs, 0)).outerjoin(
                    counts, counts.c.case_id == Case.id
                ),
                filters,
            )
            rows = (
                await session.execute(
                    query.order_by(Case.created_at.desc(), Case.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return CasePage(
                items=[case_summary(case, runs) for case, runs in rows],
                total=total,
                limit=limit,
                offset=offset,
            )

    @unit
    async def get_case(self, case_id: UUID) -> CaseDetail:
        async with self.sessions() as session:
            return await self.case_detail(session, case_id)

    @unit
    async def update_case(self, case_id: UUID, data: CaseUpdate) -> CaseDetail:
        async with self.sessions.begin() as session:
            case = await self.lock_case(session, case_id)
            if case.version != data.version:
                raise Conflict(
                    "version_conflict",
                    "The case changed since it was read.",
                    current_version=case.version,
                )
            if case.status != "active":
                raise Conflict("case_archived", "Restore the case before editing it.")
            changes = data.model_dump(exclude_unset=True, exclude={"version"})
            classification = changes.get("classification", case.classification)
            research_use = changes.get("research_use", case.research_use)
            if classification != case.classification and case.revision_count:
                raise Conflict(
                    "classification_fixed",
                    "The classification is fixed once revisions exist.",
                )
            if "classification" in changes and "research_use" not in changes:
                research_use = DEFAULT_RESEARCH_USE[classification]
            check_research_use(classification, research_use)
            if case.current_revision_id:
                current = await session.get(CaseRevision, case.current_revision_id)
                try:
                    check_case_compatibility(
                        classification,
                        research_use,
                        Dossier.model_validate(current.dossier),
                    )
                except RevisionRejected as exc:
                    raise Conflict("research_use_conflict", str(exc)) from exc
            for name in ("title", "description"):
                if name in changes:
                    setattr(case, name, changes[name])
            case.classification = classification
            case.research_use = research_use
            case.version += 1
            case.updated_at = func.now()
            await session.flush()
            return await self.case_detail(session, case_id)

    @unit
    async def set_archived(self, case_id: UUID, archived: bool) -> CaseDetail:
        async with self.sessions.begin() as session:
            case = await self.lock_case(session, case_id)
            if archived and case.status == "active":
                active = await session.scalar(
                    select(func.count()).where(
                        WorkflowRun.case_id == case_id,
                        WorkflowRun.status.in_(ACTIVE_STATUSES),
                    )
                )
                if active:
                    raise Conflict(
                        "active_runs",
                        "Cancel or finish active runs before archiving the case.",
                        active_runs=active,
                    )
                case.status, case.archived_at = "archived", func.now()
                case.version += 1
                case.updated_at = func.now()
            elif not archived and case.status == "archived":
                case.status, case.archived_at = "active", None
                case.version += 1
                case.updated_at = func.now()
            await session.flush()
            return await self.case_detail(session, case_id)

    @unit
    async def delete_case(self, case_id: UUID, delete_runs: bool) -> CaseDeletion:
        async with self.sessions.begin() as session:
            case = await self.lock_case(session, case_id)
            if case.status != "archived":
                raise Conflict("not_archived", "Archive the case before deleting it.")
            if case.classification != "fictional":
                raise Conflict(
                    "not_eligible",
                    "Only fictional development cases can be deleted.",
                )
            runs = await self.run_count(session, case_id)
            if runs and not delete_runs:
                raise Conflict(
                    "runs_exist",
                    "The case has workflow runs. Deleting it would delete their "
                    "research results; confirm with delete_runs=true.",
                    runs=runs,
                )
            active = await session.scalar(
                select(func.count()).where(
                    WorkflowRun.case_id == case_id,
                    WorkflowRun.status.in_(ACTIVE_STATUSES),
                )
            )
            if active:
                raise Conflict("active_runs", "The case has active runs.")
            # Evaluation records are permanent; a case or run they reference
            # stays (the foreign keys restrict deletion as the final guard).
            referenced = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM evaluation_benchmark_cases "
                    "WHERE case_id = :case) OR EXISTS (SELECT 1 FROM "
                    "evaluation_observations o JOIN workflow_runs r ON r.id = "
                    "o.run_id WHERE r.case_id = :case)"
                ),
                {"case": case_id},
            )
            if referenced:
                raise Conflict(
                    "evaluation_record",
                    "The case or one of its runs belongs to a recorded experiment. "
                    "Evaluation records are permanent, so it cannot be deleted.",
                )
            revisions = case.revision_count
            # Delete runs (and, by cascade, their records and reports) before the
            # case. A single cascading DELETE on cases can check the NO ACTION
            # report -> revision key before the run cascade removes the reports.
            await session.execute(
                delete(WorkflowRun).where(WorkflowRun.case_id == case_id)
            )
            await session.execute(delete(Case).where(Case.id == case_id))
            return CaseDeletion(
                case_id=case_id, deleted_revisions=revisions, deleted_runs=runs
            )

    # Revisions and evidence

    @unit
    async def create_revision(
        self, case_id: UUID, data: RevisionCreate, source: str
    ) -> RevisionResult:
        async with self.sessions.begin() as session:
            case = await self.lock_case(session, case_id)
            revision_id, created = await self.add_revision(session, case, data, source)
            row = await session.get(CaseRevision, revision_id)
            return RevisionResult(revision=revision_detail(row), created=created)

    @unit
    async def list_revisions(self, case_id: UUID) -> list[RevisionSummary]:
        async with self.sessions() as session:
            if await session.get(Case, case_id) is None:
                raise NotFound("Case not found.")
            rows = await session.scalars(
                select(CaseRevision)
                .where(CaseRevision.case_id == case_id)
                .order_by(CaseRevision.number.desc())
            )
            return [revision_summary(row) for row in rows]

    @staticmethod
    async def revision_row(
        session: AsyncSession, case_id: UUID, revision_id: UUID
    ) -> CaseRevision:
        row = await session.scalar(
            select(CaseRevision).where(
                CaseRevision.id == revision_id, CaseRevision.case_id == case_id
            )
        )
        if row is None:
            raise NotFound("Revision not found for this case.")
        return row

    @unit
    async def get_revision(self, case_id: UUID, revision_id: UUID) -> RevisionDetail:
        async with self.sessions() as session:
            return revision_detail(
                await self.revision_row(session, case_id, revision_id)
            )

    @unit
    async def list_evidence(
        self, case_id: UUID, revision_id: UUID
    ) -> list[EvidenceRecord]:
        async with self.sessions() as session:
            await self.revision_row(session, case_id, revision_id)
            rows = await session.scalars(
                select(RevisionEvidence)
                .where(RevisionEvidence.revision_id == revision_id)
                .order_by(RevisionEvidence.position)
            )
            return [evidence_record(row) for row in rows]

    @unit
    async def get_evidence(
        self, case_id: UUID, revision_id: UUID, evidence_id: str
    ) -> EvidenceRecord:
        async with self.sessions() as session:
            row = await session.scalar(
                select(RevisionEvidence).where(
                    RevisionEvidence.revision_id == revision_id,
                    RevisionEvidence.case_id == case_id,
                    RevisionEvidence.evidence_id == evidence_id,
                )
            )
            if row is None:
                raise NotFound("Evidence not found in this revision.")
            return evidence_record(row)

    # Runs

    @unit
    async def corpus_versions(self) -> list[dict]:
        async with self.sessions() as session:
            rows = (
                await session.execute(
                    select(LegalVersion, LegalDocument.official_id, LegalDocument.title)
                    .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
                    .order_by(LegalDocument.official_id, LegalVersion.effective_from)
                    .limit(500)
                )
            ).all()
            return [
                {
                    "version_id": str(version.id),
                    "official_id": official_id,
                    "title": title,
                    "version_key": version.version_key,
                    "official_version_id": version.official_version_id,
                    "effective_from": str(version.effective_from)
                    if version.effective_from
                    else None,
                    "effective_to": str(version.effective_to)
                    if version.effective_to
                    else None,
                    "parsed_sha256": version.parsed_sha256,
                    "status": version.status,
                }
                for version, official_id, title in rows
            ]

    async def run_view(self, session: AsyncSession, run_id: UUID) -> RunDetail:
        row = await session.get(WorkflowRun, run_id, populate_existing=True)
        if row is None:
            raise NotFound("Run not found.")
        number = await session.scalar(
            select(CaseRevision.number).where(CaseRevision.id == row.revision_id)
        )
        report = await session.scalar(
            select(exists().where(WorkflowReportRecord.run_id == run_id))
        )
        return run_detail(row, number, bool(report))

    @unit
    async def create_run(self, new: NewRun) -> tuple[RunDetail, bool]:
        async with self.sessions.begin() as session:
            await session.execute(select(func.pg_advisory_xact_lock(QUEUE_LOCK)))
            case = await self.lock_case(session, new.case_id)
            revision = await self.revision_row(session, new.case_id, new.revision_id)
            if new.idempotency_key:
                existing = await session.scalar(
                    select(WorkflowRun).where(
                        WorkflowRun.case_id == new.case_id,
                        WorkflowRun.idempotency_key == new.idempotency_key,
                    )
                )
                if existing is not None:
                    if existing.request_digest != new.request_digest:
                        raise Conflict(
                            "idempotency_conflict",
                            "The idempotency key was used for a different request.",
                            run_id=str(existing.id),
                        )
                    return await self.run_view(session, existing.id), False
            else:
                duplicate = await session.scalar(
                    select(WorkflowRun.id).where(
                        WorkflowRun.case_id == new.case_id,
                        WorkflowRun.request_digest == new.request_digest,
                        WorkflowRun.status.in_(ACTIVE_STATUSES),
                    )
                )
                if duplicate is not None:
                    raise Conflict(
                        "duplicate_active_run",
                        "An identical run is already queued or running.",
                        run_id=str(duplicate),
                    )
            if case.status != "active":
                raise Conflict("case_archived", "Archived cases cannot start runs.")
            if (
                new.expected_classification
                and new.expected_classification != case.classification
            ) or (
                new.expected_research_use
                and new.expected_research_use != case.research_use
            ):
                raise Conflict(
                    "case_changed", "The case changed while the run was being started."
                )
            queued = await session.scalar(
                select(func.count()).where(WorkflowRun.status == "queued")
            )
            if queued >= new.max_queued:
                raise CapacityExceeded("The workflow queue is full.")
            config = new.config.model_copy(update={"run_id": new.id})
            session.add(
                WorkflowRun(
                    id=new.id,
                    case_id=new.case_id,
                    revision_id=new.revision_id,
                    rerun_of=new.rerun_of,
                    dossier_fingerprint=revision.dossier_fingerprint,
                    profile=config.profile,
                    mode=config.mode,
                    provider=config.provider,
                    model=config.model,
                    retrieval_mode=new.manifest["retrieval"]["mode"],
                    config=config.model_dump(mode="json"),
                    config_version=new.config_version,
                    prompt_version=new.prompt_version,
                    manifest=new.manifest,
                    outcome={},
                    status="queued",
                    stage="pending",
                    idempotency_key=new.idempotency_key,
                    request_digest=new.request_digest,
                    claims=0,
                    last_sequence=1,
                    agent_executions=0,
                    tool_calls=0,
                    estimated_input_tokens=0,
                    estimated_output_tokens=0,
                    usage={},
                )
            )
            await session.flush()
            await session.execute(
                insert(WorkflowEventRecord).values(
                    event_row(
                        new.id,
                        control_event(
                            new.id,
                            1,
                            "workflow.queued",
                            "pending",
                            queued_data(
                                config,
                                revision.number,
                                revision.dossier_fingerprint,
                                new.rerun_of,
                            ),
                        ),
                    )
                )
            )
            return await self.run_view(session, new.id), True

    @staticmethod
    def run_filters(query: Select, filters: RunFilters) -> Select:
        for name in ("case_id", "status", "profile", "mode", "provider"):
            value = getattr(filters, name)
            if value is not None:
                query = query.where(getattr(WorkflowRun, name) == value)
        if filters.created_from:
            query = query.where(WorkflowRun.created_at >= filters.created_from)
        if filters.created_to:
            query = query.where(WorkflowRun.created_at < filters.created_to)
        return query

    @unit
    async def list_runs(self, filters: RunFilters, limit: int, offset: int) -> RunPage:
        columns = [
            getattr(WorkflowRun, name)
            for name in SUMMARY_FIELDS
            if name != "revision_number"
        ]
        async with self.sessions() as session:
            total = await session.scalar(
                self.run_filters(select(func.count()).select_from(WorkflowRun), filters)
            )
            query = self.run_filters(
                select(*columns, CaseRevision.number).join(
                    CaseRevision, CaseRevision.id == WorkflowRun.revision_id
                ),
                filters,
            ).order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
            rows = (await session.execute(query.limit(limit).offset(offset))).all()
            items = []
            for row in rows:
                data = dict(row._mapping)
                data["revision_number"] = data.pop("number")
                cost = data["estimated_cost_usd"]
                data["estimated_cost_usd"] = float(cost) if cost is not None else None
                items.append(RunSummary(**data))
            return RunPage(items=items, total=total, limit=limit, offset=offset)

    @unit
    async def overview(self) -> Overview:
        async with self.sessions() as session:

            async def counts(column) -> dict[str, int]:
                rows = await session.execute(
                    select(column, func.count()).group_by(column)
                )
                return {key: count for key, count in rows.all()}

            cases = await counts(Case.status)
            classes = await counts(Case.classification)
            runs = await counts(WorkflowRun.status)
            reports = await session.scalar(
                select(func.count()).select_from(WorkflowReportRecord)
            )
        return Overview(
            cases_by_status={s: cases.get(s, 0) for s in CASE_STATUSES},
            cases_by_classification={
                c: classes.get(c, 0) for c in CASE_CLASSIFICATIONS
            },
            runs_by_status={s: runs.get(s, 0) for s in RUN_STATUSES},
            reports=reports or 0,
        )

    @unit
    async def get_run(self, run_id: UUID) -> RunDetail:
        async with self.sessions() as session:
            return await self.run_view(session, run_id)

    @unit
    async def request_cancel(self, run_id: UUID) -> tuple[RunDetail, CancelOutcome]:
        async with self.sessions.begin() as session:
            row = await session.scalar(
                select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update()
            )
            if row is None:
                raise NotFound("Run not found.")
            outcome: CancelOutcome
            if row.status == "queued":
                check_transition(row.status, "cancelled")
                sequence = row.last_sequence + 1
                row.status = "cancelled"
                row.termination_reason = "cancelled"
                row.cancel_requested_at = func.now()
                row.cancel_acknowledged_at = func.now()
                row.finished_at = func.now()
                row.last_sequence = sequence
                await session.flush()
                await session.refresh(row)
                await session.execute(
                    insert(WorkflowEventRecord).values(
                        event_row(
                            run_id,
                            control_event(
                                run_id,
                                sequence,
                                "workflow.cancelled",
                                row.stage,
                                {"status": "cancelled", "before_start": True},
                                row.finished_at,
                            ),
                        )
                    )
                )
                outcome = "cancelled"
            elif row.status == "running":
                check_transition(row.status, "cancellation_requested")
                row.status = "cancellation_requested"
                row.cancel_requested_at = func.now()
                outcome = "requested"
            elif row.status == "cancellation_requested":
                outcome = "already_requested"
            else:
                outcome = "terminal"
            await session.flush()
            return await self.run_view(session, run_id), outcome

    # Worker

    @unit
    async def claim_next(
        self, worker_id: str, lease_seconds: float
    ) -> ClaimedRun | None:
        async with self.sessions.begin() as session:
            row = await session.scalar(
                select(WorkflowRun)
                .where(WorkflowRun.status == "queued")
                .order_by(WorkflowRun.created_at, WorkflowRun.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return None
            check_transition(row.status, "running")
            row.status = "running"
            row.worker_id = worker_id
            row.claims = 1
            row.started_at = func.now()
            row.heartbeat_at = func.now()
            row.lease_expires_at = func.now() + timedelta(seconds=lease_seconds)
            await session.flush()
            revision = await session.get(CaseRevision, row.revision_id)
            return ClaimedRun(
                id=row.id,
                case_id=row.case_id,
                revision_id=row.revision_id,
                dossier=Dossier.model_validate(revision.dossier),
                config=WorkflowConfig.model_validate(row.config),
                last_sequence=row.last_sequence,
                status="running",
            )

    async def owned_row(
        self, session: AsyncSession, run_id: UUID, worker_id: str
    ) -> WorkflowRun | None:
        row = await session.scalar(
            select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update()
        )
        if row is None or row.worker_id != worker_id or row.status not in OWNED:
            return None
        return row

    @staticmethod
    async def write_progress(
        session: AsyncSession, row: WorkflowRun, progress: Progress
    ) -> None:
        run_id = row.id
        if progress.executions:
            await session.execute(
                insert(AgentExecutionRecord)
                .values([execution_row(run_id, i, e) for i, e in progress.executions])
                .on_conflict_do_nothing(index_elements=["id"])
            )
        if progress.submissions:
            await session.execute(
                insert(SubmissionRecord)
                .values([submission_row(run_id, i, s) for i, s in progress.submissions])
                .on_conflict_do_nothing(index_elements=["id"])
            )
        if progress.events:
            await session.execute(
                insert(WorkflowEventRecord)
                .values([event_row(run_id, e) for e in progress.events])
                .on_conflict_do_nothing(index_elements=["run_id", "sequence"])
            )
            row.last_sequence = max(
                row.last_sequence, max(e.sequence for e in progress.events)
            )
        if progress.stage:
            row.stage = progress.stage
        if progress.usage is not None:
            for name, value in usage_columns(progress.usage).items():
                setattr(row, name, value)
        if progress.acknowledge_cancel and row.cancel_acknowledged_at is None:
            row.cancel_acknowledged_at = func.now()

    @unit
    async def save_progress(
        self, run_id: UUID, worker_id: str, progress: Progress, lease_seconds: float
    ) -> Control:
        async with self.sessions.begin() as session:
            row = await self.owned_row(session, run_id, worker_id)
            if row is None:
                status = await session.scalar(
                    select(WorkflowRun.status).where(WorkflowRun.id == run_id)
                )
                return Control(owned=False, status=status)
            await self.write_progress(session, row, progress)
            row.heartbeat_at = func.now()
            row.lease_expires_at = func.now() + timedelta(seconds=lease_seconds)
            await session.flush()
            return Control(owned=True, status=row.status)

    @unit
    async def finish_run(
        self, run_id: UUID, worker_id: str, progress: Progress, terminal: Terminal
    ) -> bool:
        async with self.sessions.begin() as session:
            row = await self.owned_row(session, run_id, worker_id)
            if row is None:
                return False
            check_transition(row.status, terminal.status)
            await self.write_progress(session, row, progress)
            if terminal.report is not None:
                report_json = terminal.report.model_dump_json()
                markdown = terminal.markdown or ""
                session.add(
                    WorkflowReportRecord(
                        run_id=run_id,
                        case_id=row.case_id,
                        revision_id=row.revision_id,
                        dossier_fingerprint=row.dossier_fingerprint,
                        report_version=terminal.report.report_version,
                        report=terminal.report.model_dump(mode="json"),
                        markdown=markdown,
                        report_sha256=sha256(report_json),
                        markdown_sha256=sha256(markdown),
                    )
                )
            if terminal.authorities:
                ids = {UUID(str(a["version_id"])) for a in terminal.authorities}
                present = set(
                    await session.scalars(
                        select(LegalVersion.id).where(LegalVersion.id.in_(ids))
                    )
                )
                rows = [
                    {
                        "run_id": run_id,
                        "authority_id": a["id"],
                        "version_id": UUID(str(a["version_id"])),
                        "provision_path": a["provision_path"],
                        "status": a["status"],
                        "cited_by": a["cited_by"],
                    }
                    for a in terminal.authorities
                    if UUID(str(a["version_id"])) in present
                ]
                if rows:
                    await session.execute(
                        insert(RunAuthority).values(rows).on_conflict_do_nothing()
                    )
            outcome = dict(terminal.outcome)
            if (
                row.status == "cancellation_requested"
                and terminal.status != "cancelled"
            ):
                # The run finished before it acknowledged the request.
                outcome["cancellation"] = "completed_before_acknowledgement"
            row.status = terminal.status
            row.termination_reason = terminal.termination_reason
            row.error_code = terminal.error_code
            row.error_message = terminal.error_message
            row.outcome = outcome
            row.finished_at = func.now()
            row.heartbeat_at = func.now()
            row.lease_expires_at = None
            await session.flush()
            return True

    @unit
    async def recover_stale(self) -> list[UUID]:
        async with self.sessions.begin() as session:
            rows = (
                await session.scalars(
                    select(WorkflowRun)
                    .where(
                        WorkflowRun.status.in_(OWNED),
                        WorkflowRun.lease_expires_at < func.now(),
                    )
                    .order_by(WorkflowRun.lease_expires_at)
                    .limit(50)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            recovered = []
            for row in rows:
                previous = row.status
                sequence = row.last_sequence + 1
                check_transition(previous, "interrupted")
                row.status = "interrupted"
                row.termination_reason = "worker_lost"
                row.error_code = "interrupted"
                row.error_message = INTERRUPTED_MESSAGE
                row.finished_at = func.now()
                row.lease_expires_at = None
                row.last_sequence = sequence
                row.outcome = {**(row.outcome or {}), "interruption": "lease_expired"}
                await session.flush()
                await session.refresh(row)
                await session.execute(
                    insert(WorkflowEventRecord).values(
                        event_row(
                            row.id,
                            control_event(
                                row.id,
                                sequence,
                                "workflow.interrupted",
                                row.stage,
                                {
                                    "status": "interrupted",
                                    "previous_status": previous,
                                    "reason": "lease_expired",
                                    "repeated": False,
                                },
                                row.finished_at,
                            ),
                        )
                    )
                )
                recovered.append(row.id)
            return recovered

    # Records

    async def require_run(self, session: AsyncSession, run_id: UUID) -> WorkflowRun:
        row = await session.get(WorkflowRun, run_id)
        if row is None:
            raise NotFound("Run not found.")
        return row

    @unit
    async def list_executions(self, run_id: UUID) -> list[ExecutionSummary]:
        async with self.sessions() as session:
            await self.require_run(session, run_id)
            rows = await session.scalars(
                select(AgentExecutionRecord)
                .where(AgentExecutionRecord.run_id == run_id)
                .order_by(AgentExecutionRecord.ordinal)
            )
            return [execution_summary(row) for row in rows]

    @unit
    async def get_execution(self, run_id: UUID, execution_id: UUID) -> ExecutionDetail:
        async with self.sessions() as session:
            row = await session.scalar(
                select(AgentExecutionRecord).where(
                    AgentExecutionRecord.id == execution_id,
                    AgentExecutionRecord.run_id == run_id,
                )
            )
            if row is None:
                raise NotFound("Agent execution not found for this run.")
            return ExecutionDetail(
                **execution_summary(row).model_dump(),
                record=AgentExecution.model_validate(row.record),
            )

    @unit
    async def list_submissions(
        self, run_id: UUID, role: str | None, kind: str | None, limit: int, offset: int
    ) -> SubmissionPage:
        async with self.sessions() as session:
            await self.require_run(session, run_id)
            conditions = [SubmissionRecord.run_id == run_id]
            if role:
                conditions.append(SubmissionRecord.role == role)
            if kind:
                conditions.append(SubmissionRecord.kind == kind)
            total = await session.scalar(select(func.count()).where(*conditions))
            rows = await session.scalars(
                select(SubmissionRecord)
                .where(*conditions)
                .order_by(SubmissionRecord.ordinal)
                .limit(limit)
                .offset(offset)
            )
            return SubmissionPage(
                items=[submission_entry(row) for row in rows],
                total=total,
                limit=limit,
                offset=offset,
            )

    @unit
    async def list_events(
        self, run_id: UUID, after: int, limit: int
    ) -> tuple[list[WorkflowEvent], str]:
        async with self.sessions() as session:
            status = await session.scalar(
                select(WorkflowRun.status).where(WorkflowRun.id == run_id)
            )
            if status is None:
                raise NotFound("Run not found.")
            rows = await session.scalars(
                select(WorkflowEventRecord)
                .where(
                    WorkflowEventRecord.run_id == run_id,
                    WorkflowEventRecord.sequence > after,
                )
                .order_by(WorkflowEventRecord.sequence)
                .limit(limit)
            )
            return [event_model(row) for row in rows], status

    @unit
    async def event_sequence(self, run_id: UUID, event_id: UUID) -> int | None:
        async with self.sessions() as session:
            return await session.scalar(
                select(WorkflowEventRecord.sequence).where(
                    WorkflowEventRecord.run_id == run_id,
                    WorkflowEventRecord.event_id == event_id,
                )
            )

    @staticmethod
    def envelope(row: WorkflowReportRecord) -> ReportEnvelope:
        return ReportEnvelope(
            run_id=row.run_id,
            case_id=row.case_id,
            revision_id=row.revision_id,
            dossier_fingerprint=row.dossier_fingerprint,
            report_version=row.report_version,
            report_sha256=row.report_sha256,
            markdown_sha256=row.markdown_sha256,
            created_at=row.created_at,
            report=FinalReport.model_validate(row.report),
        )

    @unit
    async def get_report(self, run_id: UUID) -> tuple[ReportEnvelope, str]:
        async with self.sessions() as session:
            await self.require_run(session, run_id)
            row = await session.get(WorkflowReportRecord, run_id)
            if row is None:
                raise NotFound("No report was produced for this run.")
            return self.envelope(row), row.markdown

    @unit
    async def run_parts(self, run_id: UUID) -> RunParts:
        async with self.sessions() as session:
            run = await self.run_view(session, run_id)
            revision = revision_detail(
                await self.revision_row(session, run.case_id, run.revision_id)
            )
            executions = [
                ExecutionDetail(
                    **execution_summary(row).model_dump(),
                    record=AgentExecution.model_validate(row.record),
                )
                for row in await session.scalars(
                    select(AgentExecutionRecord)
                    .where(AgentExecutionRecord.run_id == run_id)
                    .order_by(AgentExecutionRecord.ordinal)
                )
            ]
            submissions = [
                Submission.model_validate(row.payload)
                for row in await session.scalars(
                    select(SubmissionRecord)
                    .where(SubmissionRecord.run_id == run_id)
                    .order_by(SubmissionRecord.ordinal)
                )
            ]
            report_row = await session.get(WorkflowReportRecord, run_id)
            authorities = [
                {
                    "authority_id": row.authority_id,
                    "version_id": str(row.version_id),
                    "provision_path": row.provision_path,
                    "status": row.status,
                    "cited_by": row.cited_by,
                }
                for row in await session.scalars(
                    select(RunAuthority)
                    .where(RunAuthority.run_id == run_id)
                    .order_by(RunAuthority.authority_id)
                )
            ]
            count = await session.scalar(
                select(func.count()).where(WorkflowEventRecord.run_id == run_id)
            )
            return RunParts(
                run=run,
                revision=revision,
                executions=executions,
                submissions=submissions,
                report=self.envelope(report_row) if report_row else None,
                authorities=authorities,
                event_count=count,
            )
