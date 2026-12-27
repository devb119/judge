from datetime import date
from typing import Annotated, Literal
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
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)
]
EvidenceID = Annotated[str, StringConstraints(pattern=r"^E-[A-Za-z0-9_-]{1,40}$")]
AuthorityID = Annotated[str, StringConstraints(pattern=r"^A-[a-f0-9]{32}$")]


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


class JudgeAssistance(Findings):
    agreed: list[Fact] = Field(max_length=10)
    disputed: list[Fact] = Field(max_length=10)
    comparison: list[Issue] = Field(max_length=10)


class JudgeResearch(JudgeAssistance):
    simulated_finding: Literal[
        "undetermined", "simulated-acquittal", "simulated-conviction"
    ]


class ReviewPoint(Contract):
    concern: Literal["claim_support", "missing_qualification", "reasoning", "balance"]
    question_for_review: Text


class AssistedReview(Contract):
    observations: list[ReviewPoint] = Field(max_length=12)


class AuthorityLocator(Contract):
    id: AuthorityID
    version_id: UUID
    provision_path: str = Field(min_length=1, max_length=750)


class Authority(Contract):
    id: AuthorityID
    citation: Citation
    excerpts: list[Text] = Field(max_length=12)
    partial: bool
    status: Literal["resolved", "candidate", "ambiguous"]


class Submission(Contract):
    case_id: Text
    role: Role
    facts: list[Fact] = Field(max_length=40)
    legal_claims: list[LegalClaim] = Field(max_length=14)
    authority_locators: list[AuthorityLocator] = Field(max_length=30)


class RunInput(Contract):
    dossier: Dossier
    submissions: list[Submission] = Field(default_factory=list, max_length=4)
    mode: Mode = "assistance"
    assisted_review: bool = False


class Check(Contract):
    target: str
    status: Literal["valid", "invalid", "unresolved"]
    detail: str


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
    role: Role
    case_id: str
    mode: Mode
    provider: str
    model: str | None
    prompt_version: str
    status: Literal["completed", "failed"]
    usage: Usage
    duration_ms: int
    output: SerializeAsAny[Findings] | VerificationOutput | None = None
    error: RunError | None = None
    authorities: list[Authority]
    coverage: list[CoverageNotice]
    warnings: list[str]
    tools: list[ToolRecord]
    checks: list[Check]
    submission: Submission | None = None
