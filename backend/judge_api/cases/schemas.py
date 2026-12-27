"""Typed API contracts for persistent cases, revisions and evidence."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from judge_api.agents.schemas import (
    AllegedCharge,
    Contract,
    Dispute,
    Dossier,
    EvidenceID,
    EvidenceItem,
)

CaseClassification = Literal["fictional", "offline-benchmark", "real"]
ResearchUse = Literal[
    "restricted", "local-research", "public-research", "authorised-benchmark"
]
CaseStatus = Literal["active", "archived"]
RevisionSource = Literal["import", "api", "evidence-edit"]
EvidenceChange = Literal["added", "modified", "unchanged"]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
ProvenanceKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
ProvenanceValue = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]

DOSSIER_SCHEMA_VERSION = "dossier-1.0"
JURISDICTION = "Queensland, Australia"
ALLOWED_RESEARCH_USE: dict[str, tuple[str, ...]] = {
    "fictional": ("local-research", "public-research"),
    "offline-benchmark": ("restricted", "authorised-benchmark"),
    "real": ("restricted",),
}
DEFAULT_RESEARCH_USE = {
    "fictional": "local-research",
    "offline-benchmark": "restricted",
    "real": "restricted",
}


def check_research_use(classification: str, research_use: str) -> None:
    if research_use not in ALLOWED_RESEARCH_USE[classification]:
        allowed = ", ".join(ALLOWED_RESEARCH_USE[classification])
        raise ValueError(
            f"Research use {research_use!r} is not permitted for {classification} "
            f"cases (allowed: {allowed})."
        )


class EvidenceMetadata(Contract):
    """Caller-supplied provenance. Stored as supplied, never interpreted."""

    source_date: date | None = None
    provenance: dict[ProvenanceKey, ProvenanceValue] = Field(
        default_factory=dict, max_length=20
    )


class RevisionCreate(Contract):
    """A complete dossier for a new immutable revision.

    ``base_revision_id`` must name the case's current revision (omit it for
    the first revision). Fingerprints are always computed by the server.
    """

    dossier: Dossier
    base_revision_id: UUID | None = None
    evidence_metadata: dict[EvidenceID, EvidenceMetadata] = Field(
        default_factory=dict, max_length=18
    )
    summary: Note = ""

    @model_validator(mode="after")
    def check_metadata(self):
        unknown = set(self.evidence_metadata) - {e.id for e in self.dossier.evidence}
        if unknown:
            raise ValueError(
                "Evidence metadata names unsupplied evidence: "
                + ", ".join(sorted(unknown))
            )
        return self


class CaseCreate(Contract):
    title: Title
    description: Description = ""
    classification: CaseClassification = "fictional"
    research_use: ResearchUse | None = None
    initial_revision: RevisionCreate | None = None

    @model_validator(mode="after")
    def check_use(self):
        if self.research_use is None:
            self.research_use = DEFAULT_RESEARCH_USE[self.classification]
        check_research_use(self.classification, self.research_use)
        if self.initial_revision and self.initial_revision.base_revision_id:
            raise ValueError("The first revision has no base revision.")
        return self


class CaseUpdate(Contract):
    """Metadata changes. ``version`` must match the case's current version."""

    version: int = Field(ge=1)
    title: Title | None = None
    description: Description | None = None
    classification: CaseClassification | None = None
    research_use: ResearchUse | None = None

    @model_validator(mode="after")
    def check_change(self):
        if not (self.model_fields_set - {"version"}):
            raise ValueError("No metadata change was supplied.")
        for name in ("title", "classification", "research_use"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null.")
        return self


class RevisionChanges(Contract):
    """Comparison metadata against the parent revision."""

    parent_revision_number: int | None = None
    evidence_added: list[str] = Field(default_factory=list)
    evidence_modified: list[str] = Field(default_factory=list)
    evidence_removed: list[str] = Field(default_factory=list)
    evidence_unchanged: list[str] = Field(default_factory=list)
    fields_changed: list[str] = Field(default_factory=list)


class RevisionSummary(Contract):
    id: UUID
    case_id: UUID
    number: int
    parent_revision_id: UUID | None
    schema_version: str
    dossier_fingerprint: str
    dossier_case_ref: str
    kind: CaseClassification
    public_research: bool
    benchmark_authorised: bool
    as_of_date: date | None
    evidence_count: int
    charge_count: int
    dispute_count: int
    question_count: int
    source: RevisionSource
    summary: str
    changes: RevisionChanges
    created_at: datetime


class RevisionDetail(RevisionSummary):
    dossier: Dossier
    charges: list[AllegedCharge]
    disputed_claims: list[Dispute]
    legal_questions: list[str]
    evidence_metadata: dict[str, EvidenceMetadata]


class RevisionResult(Contract):
    revision: RevisionDetail
    created: bool


class CaseSummary(Contract):
    id: UUID
    title: str
    classification: CaseClassification
    research_use: ResearchUse
    status: CaseStatus
    current_revision_id: UUID | None
    revision_count: int
    run_count: int
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class CaseDetail(CaseSummary):
    description: str
    jurisdiction: str
    current_revision: RevisionSummary | None


class CasePage(Contract):
    items: list[CaseSummary]
    total: int
    limit: int
    offset: int


class CaseFilters(Contract):
    status: CaseStatus | None = None
    classification: CaseClassification | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    query: Annotated[str, StringConstraints(max_length=100)] | None = None


class EvidenceRecord(Contract):
    """One supplied evidence item as it stood in one revision."""

    evidence_id: str
    case_id: UUID
    revision_id: UUID
    position: int
    kind: Literal["document", "testimony", "allegation", "physical_record"]
    label: str
    source: str
    excerpt: str
    content_sha256: str
    source_date: date | None
    provenance: dict[str, str]
    origin: Literal["supplied"] = "supplied"
    first_revision_number: int
    content_revision_number: int
    change: EvidenceChange


class EvidenceUpsert(Contract):
    """Add or replace one evidence item through a new immutable revision."""

    base_revision_id: UUID
    item: EvidenceItem
    metadata: EvidenceMetadata | None = None
    summary: Note = ""


class EvidenceRemoval(Contract):
    base_revision_id: UUID
    summary: Note = ""


class CaseDeletion(Contract):
    case_id: UUID
    deleted_revisions: int
    deleted_runs: int
