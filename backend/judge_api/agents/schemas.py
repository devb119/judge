from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializeAsAny,
    StringConstraints,
    model_validator,
)

from judge_api.llm.base import ErrorCode, Usage
from judge_api.rag.schemas import Citation, CoverageNotice

Role = Literal[
    "evidence", "legal-research", "prosecution", "defence", "judge", "verification"
]
Mode = Literal["assistance", "research"]
TaskKind = Literal[
    "initial",
    "clarification",
    "rebuttal",
    "preliminary",
    "clarification-review",
    "final",
]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)
]
EvidenceID = Annotated[str, StringConstraints(pattern=r"^E-[A-Za-z0-9_-]{1,40}$")]
AuthorityID = Annotated[str, StringConstraints(pattern=r"^A-[a-f0-9]{32}$")]
ClaimID = Annotated[str, StringConstraints(pattern=r"^K-[a-f0-9]{16}$")]
IssueID = Annotated[str, StringConstraints(pattern=r"^I-[a-f0-9]{16}$")]
QuestionID = Annotated[str, StringConstraints(pattern=r"^Q-[0-9]{1,2}-[0-9]{1,2}$")]
FindingID = Annotated[str, StringConstraints(pattern=r"^VF-[a-f0-9]{16}$")]
Fingerprint = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Stage = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_-]{0,39}$")]
PartyRole = Literal["prosecution", "defence"]
AnsweringRole = Literal["evidence", "legal-research", "prosecution", "defence"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceItem(Contract):
    id: EvidenceID
    kind: Literal["document", "testimony", "allegation", "physical_record"]
    label: Text
    source: Text
    excerpt: Text


class AllegedCharge(Contract):
    id: Text
    allegation: Text
    act: Text | None = None
    section: (
        Annotated[str, StringConstraints(pattern=r"^[0-9]+[A-Za-z]*$", max_length=24)]
        | None
    ) = None
    schedule: Text | None = None

    @model_validator(mode="after")
    def check_reference(self):
        if (self.section and not self.act) or (self.schedule and not self.section):
            raise ValueError(
                "A charge section needs an Act, and a schedule needs a section."
            )
        return self


class Dispute(Contract):
    issue: Text
    supporting: list[EvidenceID] = Field(max_length=10)
    contradicting: list[EvidenceID] = Field(max_length=10)


class Dossier(Contract):
    case_id: Text
    kind: Literal["fictional", "offline-benchmark", "real"]
    public_research: bool = False
    benchmark_authorised: bool = False
    as_of_date: date | None = None
    charges: list[AllegedCharge] = Field(default_factory=list, max_length=6)
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=18)
    disputed_claims: list[Dispute] = Field(default_factory=list, max_length=12)
    legal_questions: list[Text] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def check_references(self):
        ids = {row.id for row in self.evidence}
        if len(ids) != len(self.evidence) or len({c.id for c in self.charges}) != len(
            self.charges
        ):
            raise ValueError("Evidence and charge IDs must be unique.")
        if {
            item
            for dispute in self.disputed_claims
            for item in dispute.supporting + dispute.contradicting
        } - ids:
            raise ValueError("A disputed claim references unsupplied evidence.")
        return self


# Generated output contracts. Output schemas keep every field required so that
# strict structured-output providers accept them.


class Quote(Contract):
    source_id: EvidenceID | AuthorityID
    text: Text


class Fact(Contract):
    statement: Text
    classification: Literal[
        "documented", "testimony", "allegation", "inference", "assumption", "unresolved"
    ]
    evidence_ids: list[EvidenceID] = Field(max_length=12)
    contradicted_by: list[EvidenceID] = Field(max_length=12)
    quote: Quote | None = None


class LegalClaim(Contract):
    statement: Text
    basis: Literal["source-linked", "unsupported"]
    authority_ids: list[AuthorityID] = Field(max_length=12)
    evidence_ids: list[EvidenceID] = Field(max_length=12)
    contradicted_by: list[EvidenceID] = Field(max_length=12)
    quote: Quote | None = None


class Issue(Contract):
    topic: Text
    question_for_review: Text


class Findings(Contract):
    disposition: Literal["review", "abstained"]
    facts: list[Fact] = Field(max_length=14)
    legal_claims: list[LegalClaim] = Field(max_length=14)
    unresolved: list[Issue] = Field(max_length=14)


class EvidenceOutput(Findings):
    inconsistencies: list[Issue] = Field(max_length=10)


class ResearchOutput(Findings):
    corpus_questions: list[Issue] = Field(max_length=10)


class ProsecutionOutput(Findings):
    elements_to_assess: list[Issue] = Field(max_length=10)


class DefenceOutput(Findings):
    alternative_interpretations: list[Fact] = Field(max_length=10)


class Observation(Contract):
    """A judicial analysis statement with an explicit register.

    legal-concept: a neutral description of law. party-position: a summary of a
    named party's submission. review-question: a question for human review.
    """

    kind: Literal["legal-concept", "party-position", "review-question"]
    attributed_to: AnsweringRole | None
    text: Text
    claim_ids: list[ClaimID] = Field(max_length=8)
    authority_ids: list[AuthorityID] = Field(max_length=8)


class Interpretation(Contract):
    issue: Text
    claim_ids: list[ClaimID] = Field(max_length=8)


class JudgeAssistance(Findings):
    agreed: list[Fact] = Field(max_length=10)
    disputed: list[Fact] = Field(max_length=10)
    comparison: list[Issue] = Field(max_length=10)
    analysis: list[Observation] = Field(max_length=12)


class JudgeResearch(JudgeAssistance):
    simulated_finding: Literal[
        "undetermined", "simulated-acquittal", "simulated-conviction"
    ]


class ProposedClarification(Contract):
    target_role: Role
    question: Text
    reason: Text
    claim_ids: list[ClaimID] = Field(max_length=8)
    submission_ids: list[UUID] = Field(max_length=6)
    evidence_ids: list[EvidenceID] = Field(max_length=8)
    authority_ids: list[AuthorityID] = Field(max_length=8)
    requested_tools: list[str] = Field(max_length=5)
    priority: Literal["high", "medium", "low"]
    justification_if_repeated: Text | None


class PreliminaryJudgment(Findings):
    agreed: list[Fact] = Field(max_length=10)
    disputed: list[Fact] = Field(max_length=10)
    competing_interpretations: list[Interpretation] = Field(max_length=10)
    unsupported_claim_ids: list[ClaimID] = Field(max_length=20)
    missing_authorities: list[Issue] = Field(max_length=10)
    missing_qualifications: list[Issue] = Field(max_length=10)
    evidentiary_inconsistencies: list[Issue] = Field(max_length=10)
    clarification_requests: list[ProposedClarification] = Field(max_length=8)
    analysis: list[Observation] = Field(max_length=12)


class ClarificationAnswer(Findings):
    question_id: QuestionID
    answer: Text
    resolution: Literal["resolved", "partially-resolved", "unresolved"]
    revised_interpretation: Text | None
    remaining_uncertainty: list[Issue] = Field(max_length=8)


class Challenge(Contract):
    target_claim_id: ClaimID
    kind: Literal[
        "unsupported-assertion",
        "interpretation",
        "contradictory-evidence",
        "concession",
    ]
    explanation: Text
    authority_ids: list[AuthorityID] = Field(max_length=6)
    evidence_ids: list[EvidenceID] = Field(max_length=6)


class RebuttalOutput(Findings):
    challenges: list[Challenge] = Field(max_length=14)
    disagreements: list[Issue] = Field(max_length=10)


class FindingResponse(Contract):
    finding_id: FindingID
    effect: Literal[
        "claim-treated-as-unsupported",
        "issue-remains-unresolved",
        "reference-unavailable",
        "noted-not-material",
    ]
    response: Text


class JudgeFinal(Findings):
    agreed: list[Fact] = Field(max_length=10)
    disputed: list[Fact] = Field(max_length=10)
    comparison: list[Issue] = Field(max_length=10)
    competing_interpretations: list[Interpretation] = Field(max_length=10)
    analysis: list[Observation] = Field(max_length=14)
    verification_responses: list[FindingResponse] = Field(max_length=40)
    unresolved_factual: list[Issue] = Field(max_length=10)
    unresolved_legal: list[Issue] = Field(max_length=10)
    limitations: list[Issue] = Field(max_length=10)


class JudgeFinalResearch(JudgeFinal):
    simulated_finding: Literal[
        "undetermined", "simulated-acquittal", "simulated-conviction"
    ]


class ReviewPoint(Contract):
    concern: Literal["claim_support", "missing_qualification", "reasoning", "balance"]
    question_for_review: Text
    claim_ids: list[ClaimID] = Field(max_length=8)


class AssistedReview(Contract):
    observations: list[ReviewPoint] = Field(max_length=12)


# Handoff and execution contracts.


class AuthorityLocator(Contract):
    id: AuthorityID
    version_id: UUID
    provision_path: str = Field(min_length=1, max_length=750)
    status: Literal["resolved", "candidate", "ambiguous", "unavailable"] = "resolved"
    citation: Citation | None = None


class Authority(Contract):
    id: AuthorityID
    citation: Citation
    excerpts: list[Text] = Field(max_length=12)
    partial: bool
    status: Literal["resolved", "candidate", "ambiguous"]


CheckAspect = Literal[
    "identity", "quotation", "support", "integrity", "structure", "safeguard"
]


class Check(Contract):
    target: str
    status: Literal["valid", "invalid", "unresolved"]
    detail: str
    aspect: CheckAspect = "identity"
    claim_id: ClaimID | None = None
    submission_id: UUID | None = None


ReferenceStatus = Literal["valid", "unresolved", "invalid"]


class IdentifiedFact(Fact):
    id: ClaimID
    origin: str = Field(min_length=1, max_length=80)
    reference_status: ReferenceStatus = "valid"


class IdentifiedLegalClaim(LegalClaim):
    id: ClaimID
    origin: str = Field(min_length=1, max_length=80)
    reference_status: ReferenceStatus = "valid"
    # Reference identity never establishes substantive support. Only human
    # review can move a claim beyond this state; advisory review may question it.
    support_status: Literal["unassessed", "questioned"] = "unassessed"


class IdentifiedIssue(Issue):
    id: IssueID
    origin: str = Field(min_length=1, max_length=80)


class VerificationFinding(Contract):
    id: FindingID
    basis: Literal["deterministic", "advisory"]
    category: Literal[
        "evidence-reference",
        "authority-reference",
        "source-version",
        "provision-path",
        "quotation",
        "claim-identity",
        "claim-label",
        "handoff-integrity",
        "dossier-fingerprint",
        "contradictory-evidence",
        "missing-qualification",
        "claim-support",
        "reasoning",
        "balance",
        "final-structure",
        "outcome-restriction",
    ]
    severity: Literal["critical", "material", "advisory"]
    status: Literal["invalid", "unresolved", "advisory"]
    target: str = Field(max_length=200)
    detail: str = Field(max_length=1600)
    claim_ids: list[ClaimID] = Field(default_factory=list, max_length=20)
    submission_ids: list[UUID] = Field(default_factory=list, max_length=10)


class ClarificationRequest(ProposedClarification):
    id: QuestionID
    round: int = Field(ge=1, le=10)
    requested_by: UUID


class Task(Contract):
    kind: TaskKind = "initial"
    stage: Stage = "standalone"
    round: int = Field(default=0, ge=0, le=20)
    question: ClarificationRequest | None = None
    rebut_submission_ids: list[UUID] = Field(default_factory=list, max_length=4)
    findings: list[VerificationFinding] = Field(default_factory=list, max_length=60)
    simulated_finding_permitted: bool = False
    repair_notes: list[str] = Field(default_factory=list, max_length=20)
    context_notes: list[str] = Field(default_factory=list, max_length=40)


class Submission(Contract):
    """Versioned, lossless handoff record bound to one exact dossier."""

    contract_version: Literal["2.0"] = "2.0"
    submission_id: UUID
    run_id: UUID
    case_id: Text
    dossier_fingerprint: Fingerprint
    role: Role
    kind: TaskKind = "initial"
    stage: Stage = "standalone"
    round: int = Field(default=0, ge=0, le=20)
    status: Literal["completed"] = "completed"
    legacy_unbound: bool = False
    disposition: Literal["review", "abstained"]
    output_schema: str = Field(min_length=1, max_length=60)
    output: dict[str, Any]
    facts: list[IdentifiedFact] = Field(max_length=60)
    legal_claims: list[IdentifiedLegalClaim] = Field(max_length=40)
    issues: list[IdentifiedIssue] = Field(default_factory=list, max_length=100)
    evidence_ids: list[EvidenceID] = Field(default_factory=list, max_length=40)
    authority_locators: list[AuthorityLocator] = Field(max_length=30)
    coverage: list[CoverageNotice] = Field(default_factory=list, max_length=40)
    warnings: list[str] = Field(default_factory=list, max_length=60)
    checks: list[Check] = Field(default_factory=list, max_length=300)
    provider: str = Field(max_length=40)
    model: str | None = Field(default=None, max_length=120)
    prompt_version: str = Field(max_length=20)
    reviewed_submission_ids: list[UUID] = Field(default_factory=list, max_length=24)
    question_id: QuestionID | None = None
    digest: Fingerprint


class RunInput(Contract):
    dossier: Dossier
    submissions: list[Submission] = Field(default_factory=list, max_length=24)
    mode: Mode = "assistance"
    assisted_review: bool = False
    task: Task = Field(default_factory=Task)
    run_id: UUID | None = None


class VerificationOutput(Contract):
    reference_checks: list[Check]
    substantive_review: AssistedReview | None
    substantive_status: Literal["unassessed", "advisory"]


class ToolRecord(Contract):
    name: str
    status: Literal["ok", "error"]
    detail: str | None = None


class RunError(Contract):
    code: ErrorCode
    message: str
    retryable: bool = False


class RunResult(Contract):
    run_id: UUID
    role: Role
    case_id: str
    dossier_fingerprint: Fingerprint
    mode: Mode
    task: TaskKind = "initial"
    stage: str = "standalone"
    round: int = 0
    provider: str
    model: str | None
    prompt_version: str
    status: Literal["completed", "failed"]
    usage: Usage
    estimated_usage: Usage = Field(default_factory=Usage)
    embedding_usage: Usage = Field(default_factory=Usage)
    duration_ms: int
    output: SerializeAsAny[Findings] | VerificationOutput | None = None
    error: RunError | None = None
    authorities: list[Authority]
    coverage: list[CoverageNotice]
    warnings: list[str]
    tools: list[ToolRecord]
    checks: list[Check]
    submission: Submission | None = None
