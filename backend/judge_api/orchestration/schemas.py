"""Typed workflow contracts for the Phase 6 courtroom orchestrator."""

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from judge_api.agents.schemas import (
    AllegedCharge,
    Challenge,
    Check,
    ClarificationRequest,
    Contract,
    Dossier,
    Fingerprint,
    Issue,
    QuestionID,
    Role,
    Submission,
    TaskKind,
    VerificationFinding,
)
from judge_api.llm.base import Usage

WorkflowStage = Literal[
    "pending",
    "case_preparation",
    "independent_research",
    "party_submissions",
    "preliminary_analysis",
    "clarification",
    "rebuttal",
    "verification",
    "final_synthesis",
    "final_verification",
    "report",
    "finished",
]
WorkflowStatus = Literal[
    "pending",
    "running",
    "completed",
    "completed_with_limitations",
    "partial",
    "failed",
    "cancelled",
    "budget_exhausted",
]
ProfileName = Literal["single-agent", "independent", "judge-centric"]
TerminationReason = Literal[
    "not_started",
    "not_applicable",
    "no_further_clarification",
    "all_requests_rejected",
    "repeated_question",
    "max_rounds",
    "max_agent_executions",
    "token_budget",
    "tool_budget",
    "cost_budget",
    "time_budget",
    "cancelled",
    "critical_failure",
    "preliminary_unavailable",
]


class DeliberationPolicy(Contract):
    """Engineering defaults, not scientifically validated optimal settings."""

    max_clarification_rounds: int = Field(default=2, ge=0, le=5)
    max_questions_per_round: int = Field(default=4, ge=1, le=8)
    rebuttal_rounds: int = Field(default=1, ge=0, le=2)
    max_repair_attempts: int = Field(default=1, ge=0, le=1)


class WorkflowBudgets(Contract):
    max_agent_executions: int = Field(default=24, ge=1, le=60)
    max_concurrency: int = Field(default=2, ge=1, le=6)
    max_tool_calls: int = Field(default=150, ge=0, le=500)
    max_input_tokens: int = Field(default=400_000, ge=1000, le=5_000_000)
    max_output_tokens: int = Field(default=80_000, ge=500, le=1_000_000)
    max_wall_seconds: float = Field(default=900, ge=0.05, le=7200)
    agent_timeout_seconds: float = Field(default=60, ge=0.01, le=600)
    max_estimated_cost_usd: float | None = Field(default=None, ge=0, le=1000)


class Pricing(Contract):
    """Optional caller-supplied prices. JUDGE does not ship provider prices."""

    input_usd_per_million: float = Field(ge=0, le=1000)
    output_usd_per_million: float = Field(ge=0, le=1000)


class WorkflowConfig(Contract):
    profile: ProfileName = "judge-centric"
    mode: Literal["assistance", "research"] = "assistance"
    research_authorised: bool = False
    policy: DeliberationPolicy = Field(default_factory=DeliberationPolicy)
    budgets: WorkflowBudgets = Field(default_factory=WorkflowBudgets)
    provider: Literal["mock", "openai"] = "mock"
    model: str | None = Field(default=None, max_length=120)
    consent_remote_generation: bool = False
    consent_remote_embedding: bool = False
    assisted_verification: bool = False
    retrieval_mode: Literal["lexical", "semantic", "hybrid"] | None = None
    lexical_fallback: bool = True
    role_limits: dict[Role, dict[str, int | str | bool]] = Field(
        default_factory=lambda: {"judge": {"max_output_tokens": 4000}}
    )
    context_budget_tokens: int = Field(default=10_000, ge=500, le=90_000)
    pricing: Pricing | None = None
    run_id: UUID | None = None

    @model_validator(mode="after")
    def check_mode(self):
        if self.mode == "research" and not self.research_authorised:
            raise ValueError("Research mode requires explicit research authorisation.")
        return self


class WorkflowInput(Contract):
    dossier: Dossier
    config: WorkflowConfig = Field(default_factory=WorkflowConfig)


class Omission(Contract):
    record_id: str
    reason: str


class ContextManifest(Contract):
    included_submission_ids: list[UUID] = Field(default_factory=list)
    included_finding_ids: list[str] = Field(default_factory=list)
    estimated_tokens: int = 0
    budget_tokens: int = 0
    omitted: list[Omission] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ToolSummary(Contract):
    name: str
    ok: int = 0
    error: int = 0


UsageBasis = Literal["reported", "estimated", "none", "unknown"]


class AgentExecution(Contract):
    execution_id: UUID
    role: Role
    stage: WorkflowStage
    round: int
    task: TaskKind
    attempt: int = 1
    status: Literal["completed", "failed", "skipped", "cancelled"]
    critical: bool
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    submission_id: UUID | None = None
    question_id: QuestionID | None = None
    error_code: str | None = None
    error_message: str | None = None
    usage: Usage = Field(default_factory=Usage)
    estimated_usage: Usage = Field(default_factory=Usage)
    embedding_usage: Usage = Field(default_factory=Usage)
    usage_basis: UsageBasis = "none"
    duration_ms: int = 0
    tools: list[ToolSummary] = Field(default_factory=list)
    coverage_codes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list, max_length=300)
    context: ContextManifest = Field(default_factory=ContextManifest)
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ClarificationRecord(Contract):
    request: ClarificationRequest
    status: Literal["accepted", "rejected"]
    rejection_reasons: list[str] = Field(default_factory=list)


class ClarificationResponse(Contract):
    question_id: QuestionID
    role: Role
    round: int
    execution_id: UUID | None
    submission_id: UUID | None
    status: Literal["completed", "failed", "skipped", "cancelled"]
    resolution: Literal["resolved", "partially-resolved", "unresolved"] | None = None
    answer: str | None = None
    revised_interpretation: str | None = None
    remaining_uncertainty: list[Issue] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    authority_ids: list[str] = Field(default_factory=list)


class RebuttalRecord(Contract):
    role: Role
    round: int
    execution_id: UUID | None
    submission_id: UUID | None
    target_submission_id: UUID
    status: Literal["completed", "failed", "skipped", "cancelled"]
    challenges: list[Challenge] = Field(default_factory=list)
    disagreements: list[Issue] = Field(default_factory=list)


class BudgetState(Contract):
    max_agent_executions: int
    agent_executions: int = 0
    reserved_executions: int = 0
    max_tool_calls: int
    tool_calls: int = 0
    max_input_tokens: int
    max_output_tokens: int
    reported_input_tokens: int = 0
    reported_output_tokens: int = 0
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0
    unknown_usage_executions: int = 0
    generative_requests: int = 0
    embedding_requests: int = 0
    embedding_input_tokens: int = 0
    embedding_unknown_requests: int = 0
    elapsed_seconds: float = 0
    max_wall_seconds: float
    estimated_cost_usd: float | None = None
    cost_basis: Literal["offline-no-charge", "estimated-from-pricing", "unknown"] = (
        "unknown"
    )
    exhausted: list[str] = Field(default_factory=list)


class WorkflowEvent(Contract):
    event_id: UUID
    run_id: UUID
    sequence: int
    timestamp: datetime
    type: str = Field(pattern=r"^[a-z]+\.[a-z_]+$")
    stage: WorkflowStage
    role: Role | None = None
    round: int | None = None
    record_ids: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


class Limitation(Contract):
    code: str
    severity: Literal["critical", "material", "advisory"]
    detail: str
    stage: WorkflowStage | None = None
    role: Role | None = None


class WorkflowMetadata(Contract):
    run_id: UUID
    case_id: str
    dossier_fingerprint: Fingerprint
    dossier_kind: str
    jurisdiction: str
    as_of_date: date | None
    profile: ProfileName
    mode: Literal["assistance", "research"]
    status: WorkflowStatus
    termination_reason: TerminationReason
    analysis_status: Literal[
        "unresolved-issues-remain", "no-unresolved-issues-recorded", "not-produced"
    ]
    provider: str
    model: str | None
    prompt_version: str
    started_at: datetime
    finished_at: datetime | None


class SubmissionDigest(Contract):
    submission_id: UUID
    role: Role
    kind: TaskKind
    round: int
    disposition: str
    facts: list[dict] = Field(default_factory=list)
    legal_claims: list[dict] = Field(default_factory=list)
    issues: list[dict] = Field(default_factory=list)
    role_specific: dict[str, Any] = Field(default_factory=dict)
    coverage_codes: list[str] = Field(default_factory=list)


class AuthorityEntry(Contract):
    id: str
    act_title: str | None
    provision_path: str
    section_number: str | None
    version_id: UUID
    official_version_id: str | None
    effective_from: date | None
    effective_to: date | None
    citation_url: str | None
    status: str
    cited_by: list[str]


class CitationEntry(Contract):
    claim_id: str
    submission_id: UUID
    role: Role
    kind: Literal["fact", "legal"]
    reference_status: str
    support_status: str | None
    evidence_ids: list[str]
    contradicted_by: list[str]
    authority_ids: list[str]


class FinalAnalysis(Contract):
    status: Literal["verified-structure", "rejected", "absent"]
    submission_id: UUID | None = None
    attempts: int = 0
    output: dict[str, Any] | None = None
    findings: list[VerificationFinding] = Field(default_factory=list)


class SimulatedFinding(Contract):
    value: Literal["undetermined", "simulated-acquittal", "simulated-conviction"]
    permitted: bool
    label: str = (
        "SIMULATED RESEARCH ARTEFACT. Not a judicial finding, legal conclusion or "
        "recommendation for any real case."
    )
    gating_reasons: list[str] = Field(default_factory=list)


class ProfileSummary(Contract):
    profile: ProfileName
    stages: list[WorkflowStage]
    executions_by_role: dict[str, int]
    tool_calls: int
    estimated_input_tokens: int
    reported_input_tokens: int
    context_submissions_by_role: dict[str, int]
    note: str = (
        "Profiles differ in executions, context and tool access. Comparisons are "
        "not controlled experiments unless these differences are accounted for."
    )


class FinalReport(Contract):
    report_version: Literal["1.0"] = "1.0"
    metadata: WorkflowMetadata
    use_limitations: list[str]
    charges: list[AllegedCharge]
    evidence_summary: list[dict]
    authorities: list[AuthorityEntry]
    prosecution: SubmissionDigest | None
    defence: SubmissionDigest | None
    agreements: list[dict]
    disagreements: list[dict]
    clarifications: list[dict]
    rebuttals: list[RebuttalRecord]
    verification_findings: list[VerificationFinding]
    unresolved_issues: list[dict]
    final_analysis: FinalAnalysis
    simulated_finding: SimulatedFinding | None
    limitations: list[Limitation]
    executions: list[dict]
    budget: BudgetState
    profile_summary: ProfileSummary
    citation_index: list[CitationEntry]


class WorkflowResult(Contract):
    run_id: UUID
    status: WorkflowStatus
    termination_reason: TerminationReason
    stages: list[WorkflowStage]
    executions: list[AgentExecution]
    submissions: list[Submission]
    clarifications: list[ClarificationRecord]
    responses: list[ClarificationResponse]
    rebuttals: list[RebuttalRecord]
    findings: list[VerificationFinding]
    limitations: list[Limitation]
    budget: BudgetState
    report: FinalReport | None
    event_count: int
    dropped_events: int = 0
