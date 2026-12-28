"""Typed API contracts for durable workflow runs and their records."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from judge_api.agents.schemas import Contract, Role, Submission, TaskKind
from judge_api.orchestration.schemas import (
    AgentExecution,
    BudgetState,
    FinalReport,
    ProfileName,
    WorkflowConfig,
    WorkflowEvent,
)

RunStatus = Literal[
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
]
ACTIVE_STATUSES: frozenset[str] = frozenset(
    {"queued", "running", "cancellation_requested"}
)
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        "completed",
        "completed_with_limitations",
        "partial",
        "failed",
        "cancelled",
        "budget_exhausted",
        "interrupted",
    }
)
CancelOutcome = Literal["cancelled", "requested", "already_requested", "terminal"]


class RunCreate(Contract):
    """Start a workflow on one immutable case revision (default: current)."""

    revision_id: UUID | None = None
    config: WorkflowConfig = Field(default_factory=WorkflowConfig)

    @model_validator(mode="after")
    def check_identifier(self):
        if self.config.run_id is not None:
            raise ValueError("Run identifiers are assigned by the server.")
        return self


class RunRerun(Contract):
    """Create a new run from an earlier run's revision and configuration."""

    use_current_revision: bool = False
    config: WorkflowConfig | None = None

    @model_validator(mode="after")
    def check_identifier(self):
        if self.config is not None and self.config.run_id is not None:
            raise ValueError("Run identifiers are assigned by the server.")
        return self


class RunSummary(Contract):
    id: UUID
    case_id: UUID
    revision_id: UUID
    revision_number: int
    rerun_of: UUID | None
    status: RunStatus
    stage: str
    profile: ProfileName
    mode: Literal["assistance", "research"]
    provider: Literal["mock", "openai"]
    model: str | None
    retrieval_mode: str
    termination_reason: str | None
    agent_executions: int
    tool_calls: int
    input_tokens: int | None
    output_tokens: int | None
    estimated_input_tokens: int
    estimated_output_tokens: int
    estimated_cost_usd: float | None
    cost_basis: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunDetail(RunSummary):
    dossier_fingerprint: str
    config_version: str
    prompt_version: str
    config: WorkflowConfig
    manifest: dict[str, Any]
    outcome: dict[str, Any]
    usage: BudgetState | None
    error_code: str | None
    error_message: str | None
    cancel_requested_at: datetime | None
    cancel_acknowledged_at: datetime | None
    heartbeat_at: datetime | None
    last_sequence: int
    report_available: bool


class RunPage(Contract):
    items: list[RunSummary]
    total: int
    limit: int
    offset: int


class Overview(Contract):
    """Exact counts across all cases and runs, for the research dashboard."""

    cases_by_status: dict[str, int]
    cases_by_classification: dict[str, int]
    runs_by_status: dict[str, int]
    reports: int


class RunFilters(Contract):
    case_id: UUID | None = None
    status: RunStatus | None = None
    profile: ProfileName | None = None
    mode: Literal["assistance", "research"] | None = None
    provider: Literal["mock", "openai"] | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None


class CancelResult(Contract):
    outcome: CancelOutcome
    note: str
    run: RunDetail


class ExecutionSummary(Contract):
    id: UUID
    run_id: UUID
    ordinal: int
    role: Role
    stage: str
    task: TaskKind
    round: int
    attempt: int
    status: Literal["completed", "failed", "skipped", "cancelled"]
    critical: bool
    provider: str | None
    model: str | None
    prompt_version: str | None
    submission_id: UUID | None
    question_id: str | None
    error_code: str | None
    usage_basis: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int
    started_at: datetime | None
    finished_at: datetime | None


class ExecutionDetail(ExecutionSummary):
    """The complete observable execution record. No prompts or reasoning."""

    record: AgentExecution


class SubmissionEntry(Contract):
    id: UUID
    run_id: UUID
    execution_id: UUID
    ordinal: int
    role: Role
    kind: TaskKind
    stage: str
    round: int
    disposition: str
    question_id: str | None
    claim_ids: list[str]
    created_at: datetime
    submission: Submission


class SubmissionPage(Contract):
    items: list[SubmissionEntry]
    total: int
    limit: int
    offset: int


class EventPage(Contract):
    run_id: UUID
    items: list[WorkflowEvent]
    next_after: int
    has_more: bool
    run_status: RunStatus
    terminal: bool


class ReportEnvelope(Contract):
    run_id: UUID
    case_id: UUID
    revision_id: UUID
    dossier_fingerprint: str
    report_version: str
    report_sha256: str
    markdown_sha256: str
    created_at: datetime
    report: FinalReport
