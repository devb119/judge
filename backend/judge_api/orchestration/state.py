"""Explicit workflow state machine and in-memory workflow records."""

from uuid import UUID

from judge_api.agents.handoff import canonical, dossier_fingerprint
from judge_api.agents.schemas import (
    Dossier,
    Submission,
    VerificationFinding,
)
from judge_api.orchestration.schemas import (
    AgentExecution,
    ClarificationRecord,
    ClarificationResponse,
    Limitation,
    RebuttalRecord,
    TerminationReason,
    WorkflowStage,
    WorkflowStatus,
)

# Forward transitions. Profiles skip stages by taking a permitted shortcut.
# Any running stage may move to "report" so a partial result can be assembled.
TRANSITIONS: dict[WorkflowStage, set[WorkflowStage]] = {
    "pending": {"case_preparation"},
    "case_preparation": {"independent_research", "final_synthesis"},
    "independent_research": {"party_submissions"},
    "party_submissions": {"preliminary_analysis", "verification"},
    "preliminary_analysis": {"clarification", "rebuttal", "verification"},
    "clarification": {"rebuttal", "verification"},
    "rebuttal": {"verification"},
    "verification": {"final_synthesis"},
    "final_synthesis": {"final_verification"},
    "final_verification": {"report"},
    "report": {"finished"},
    "finished": set(),
}
TERMINAL_STATUSES: set[WorkflowStatus] = {
    "completed",
    "completed_with_limitations",
    "partial",
    "failed",
    "cancelled",
    "budget_exhausted",
}


class InvalidTransition(RuntimeError):
    pass


class DossierSnapshot:
    """Frozen dossier bytes. Every reader receives an independent copy."""

    def __init__(self, dossier: Dossier) -> None:
        self._bytes = canonical(dossier.model_dump(mode="json"))
        self.fingerprint = dossier_fingerprint(dossier)

    def dossier(self) -> Dossier:
        return Dossier.model_validate_json(self._bytes)

    def verify(self) -> bool:
        return dossier_fingerprint(self.dossier()) == self.fingerprint


class WorkflowState:
    def __init__(self, run_id: UUID, dossier: Dossier) -> None:
        self.run_id = run_id
        self.snapshot = DossierSnapshot(dossier)
        self.stage: WorkflowStage = "pending"
        self.status: WorkflowStatus = "pending"
        self.history: list[WorkflowStage] = ["pending"]
        self.termination: TerminationReason = "not_started"
        self.executions: list[AgentExecution] = []
        self.submissions: dict[UUID, Submission] = {}
        self.clarifications: list[ClarificationRecord] = []
        self.responses: list[ClarificationResponse] = []
        self.rebuttals: list[RebuttalRecord] = []
        self.findings: list[VerificationFinding] = []
        self.final_findings: list[VerificationFinding] = []
        self.limitations: list[Limitation] = []
        self.final_submission: Submission | None = None
        self.final_attempts = 0
        self.final_status = "absent"
        self.simulation_gates: list[str] = []
        self.simulation_permitted = False

    def advance(self, stage: WorkflowStage) -> None:
        if self.status in TERMINAL_STATUSES and stage not in {"report", "finished"}:
            raise InvalidTransition("The workflow has already terminated.")
        allowed = TRANSITIONS[self.stage] | (
            {"report"} if self.stage not in {"report", "finished"} else set()
        )
        if stage not in allowed:
            raise InvalidTransition(f"Cannot move from {self.stage} to {stage}.")
        self.stage = stage
        self.history.append(stage)

    def add_submission(self, submission: Submission) -> None:
        # Submissions are immutable records. Amendments are new submissions.
        if submission.submission_id in self.submissions:
            raise ValueError("A submission ID was recorded twice.")
        if submission.dossier_fingerprint != self.snapshot.fingerprint:
            raise ValueError("A submission is bound to a different dossier.")
        self.submissions[submission.submission_id] = submission.model_copy(deep=True)

    def limit(self, code, severity, detail, stage=None, role=None) -> None:
        entry = Limitation(
            code=code, severity=severity, detail=detail, stage=stage, role=role
        )
        if entry not in self.limitations:
            self.limitations.append(entry)

    def latest(self, role: str, kind: str = "initial") -> Submission | None:
        rows = [
            sub
            for sub in self.submissions.values()
            if sub.role == role and sub.kind == kind
        ]
        return rows[-1] if rows else None

    def by_kind(self, kind: str) -> list[Submission]:
        return [sub for sub in self.submissions.values() if sub.kind == kind]

    def execution(self, role: str, kind: str = "initial") -> AgentExecution | None:
        rows = [e for e in self.executions if e.role == role and e.task == kind]
        return rows[-1] if rows else None

    def failed(self, role: str, kind: str = "initial") -> bool:
        row = self.execution(role, kind)
        return row is not None and row.status != "completed"
