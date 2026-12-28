"""Persistence interface for cases, revisions and workflow runs.

Every method is one atomic unit of work: it opens a session, commits on
success and rolls back on failure. The PostgreSQL implementation is the only
production store; unit tests use an in-memory test double with the same
semantics.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from judge_api.agents.schemas import Dossier, Submission
from judge_api.cases.schemas import (
    CaseCreate,
    CaseDeletion,
    CaseDetail,
    CaseFilters,
    CasePage,
    CaseUpdate,
    EvidenceRecord,
    RevisionCreate,
    RevisionDetail,
    RevisionResult,
    RevisionSummary,
)
from judge_api.orchestration.schemas import (
    AgentExecution,
    BudgetState,
    FinalReport,
    WorkflowConfig,
    WorkflowEvent,
)
from judge_api.runs.schemas import (
    CancelOutcome,
    ExecutionDetail,
    ExecutionSummary,
    Overview,
    ReportEnvelope,
    RunDetail,
    RunFilters,
    RunPage,
    SubmissionPage,
)


class StoreError(Exception):
    pass


class NotFound(StoreError):
    pass


class Conflict(StoreError):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


class CapacityExceeded(StoreError):
    pass


class Unavailable(StoreError):
    """The database could not be reached."""


@dataclass
class NewRun:
    id: UUID
    case_id: UUID
    revision_id: UUID
    rerun_of: UUID | None
    config: WorkflowConfig
    config_version: str
    prompt_version: str
    manifest: dict
    request_digest: str
    idempotency_key: str | None
    max_queued: int
    # Case facts the permission check used; re-verified under the row lock.
    expected_classification: str | None = None
    expected_research_use: str | None = None


@dataclass
class ClaimedRun:
    id: UUID
    case_id: UUID
    revision_id: UUID
    dossier: Dossier
    config: WorkflowConfig
    last_sequence: int
    status: str


@dataclass
class Progress:
    """Records produced since the last flush. Inserts are idempotent."""

    events: list[WorkflowEvent] = field(default_factory=list)
    executions: list[tuple[int, AgentExecution]] = field(default_factory=list)
    submissions: list[tuple[int, Submission]] = field(default_factory=list)
    stage: str | None = None
    usage: BudgetState | None = None
    acknowledge_cancel: bool = False


@dataclass
class Control:
    owned: bool
    status: str | None


@dataclass
class Terminal:
    status: str
    termination_reason: str | None
    error_code: str | None
    error_message: str | None
    outcome: dict
    report: FinalReport | None = None
    markdown: str | None = None
    authorities: list[dict] = field(default_factory=list)


@dataclass
class RunParts:
    """Everything needed for an export bundle, loaded in one unit of work."""

    run: RunDetail
    revision: RevisionDetail
    executions: list[ExecutionDetail]
    submissions: list[Submission]
    report: ReportEnvelope | None
    authorities: list[dict]
    event_count: int


class Store(Protocol):
    # Cases
    async def create_case(self, data: CaseCreate) -> CaseDetail: ...
    async def list_cases(
        self, filters: CaseFilters, limit: int, offset: int
    ) -> CasePage: ...
    async def get_case(self, case_id: UUID) -> CaseDetail: ...
    async def update_case(self, case_id: UUID, data: CaseUpdate) -> CaseDetail: ...
    async def set_archived(self, case_id: UUID, archived: bool) -> CaseDetail: ...
    async def delete_case(self, case_id: UUID, delete_runs: bool) -> CaseDeletion: ...

    # Revisions and evidence
    async def create_revision(
        self, case_id: UUID, data: RevisionCreate, source: str
    ) -> RevisionResult: ...
    async def list_revisions(self, case_id: UUID) -> list[RevisionSummary]: ...
    async def get_revision(
        self, case_id: UUID, revision_id: UUID
    ) -> RevisionDetail: ...
    async def list_evidence(
        self, case_id: UUID, revision_id: UUID
    ) -> list[EvidenceRecord]: ...
    async def get_evidence(
        self, case_id: UUID, revision_id: UUID, evidence_id: str
    ) -> EvidenceRecord: ...

    async def overview(self) -> Overview: ...

    # Runs
    async def corpus_versions(self) -> list[dict]: ...
    async def create_run(self, new: NewRun) -> tuple[RunDetail, bool]: ...
    async def list_runs(
        self, filters: RunFilters, limit: int, offset: int
    ) -> RunPage: ...
    async def get_run(self, run_id: UUID) -> RunDetail: ...
    async def request_cancel(self, run_id: UUID) -> tuple[RunDetail, CancelOutcome]: ...

    # Worker
    async def claim_next(
        self, worker_id: str, lease_seconds: float
    ) -> ClaimedRun | None: ...
    async def save_progress(
        self, run_id: UUID, worker_id: str, progress: Progress, lease_seconds: float
    ) -> Control: ...
    async def finish_run(
        self, run_id: UUID, worker_id: str, progress: Progress, terminal: Terminal
    ) -> bool: ...
    async def recover_stale(self) -> list[UUID]: ...

    # Records
    async def list_executions(self, run_id: UUID) -> list[ExecutionSummary]: ...
    async def get_execution(
        self, run_id: UUID, execution_id: UUID
    ) -> ExecutionDetail: ...
    async def list_submissions(
        self,
        run_id: UUID,
        role: str | None,
        kind: str | None,
        limit: int,
        offset: int,
    ) -> SubmissionPage: ...
    async def list_events(
        self, run_id: UUID, after: int, limit: int
    ) -> tuple[list[WorkflowEvent], str]: ...
    async def event_sequence(self, run_id: UUID, event_id: UUID) -> int | None: ...
    async def get_report(self, run_id: UUID) -> tuple[ReportEnvelope, str]: ...
    async def run_parts(self, run_id: UUID) -> RunParts: ...
