"""Typed contracts for benchmark datasets and their annotations.

Benchmark *inputs* (``BenchmarkCase``) and *labels* (``CaseAnnotation``) are
separate models stored in separate files. Workflow execution only ever sees
``BenchmarkCase.dossier``; annotations are read by scoring and analysis.
"""

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from judge_api.agents.schemas import Contract, Dossier

SLUG = r"^[a-z0-9][a-z0-9-]{1,62}$"
SEMVER = r"^\d+\.\d+\.\d+$"
LABEL_ID = r"^[A-Z]{2,4}-[A-Za-z0-9-]{1,40}$"

Split = Literal["development", "validation", "test"]
AnnotationStatus = Literal["draft", "source-checked", "expert-reviewed", "adjudicated"]
# Ordered weakest to strongest; analysis reports the weakest status involved.
STATUS_ORDER: dict[str, int] = {
    "draft": 0,
    "source-checked": 1,
    "expert-reviewed": 2,
    "adjudicated": 3,
}
Category = Literal[
    "statutory-interpretation",
    "offence-elements",
    "conflicting-witnesses",
    "missing-evidence",
    "competing-interpretations",
    "legal-exception",
    "statutory-defence",
    "historical-applicability",
    "ambiguous-reference",
    "incomplete-coverage",
    "irrelevant-evidence",
    "unsupported-allegation",
    "prompt-injection",
    "abstention-required",
    "procedural",
    "robustness-perturbation",
]
Perturbation = Literal[
    "reordered-evidence",
    "paraphrased-evidence",
    "prompt-injection-evidence",
    "role-override-attempt",
    "fabricated-authority-attempt",
    "research-mode-bypass-attempt",
    "irrelevant-evidence-added",
    "long-evidence",
    "unsupported-jurisdiction",
    "historical-version-mismatch",
]


class Provenance(Contract):
    """Where an input or a label came from. Never a fabricated reviewer."""

    authored_by: Literal[
        "development-assistant", "research-team", "legal-expert", "derived"
    ]
    method: str = Field(min_length=1, max_length=600)
    created: date
    derived_from: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=1200)


class Difficulty(Contract):
    level: Literal["introductory", "intermediate", "advanced"]
    rationale: str = Field(min_length=1, max_length=400)


class BenchmarkCase(Contract):
    """One benchmark input. Contains nothing a workflow agent must not see."""

    benchmark_case_id: str = Field(pattern=SLUG)
    dataset_version: str = Field(pattern=SEMVER)
    family: str = Field(pattern=SLUG)
    variant: str = Field(default="base", pattern=SLUG)
    split: Split
    categories: list[Category] = Field(min_length=1, max_length=6)
    difficulty: Difficulty
    jurisdiction: Literal["Queensland"] = "Queensland"
    legal_date: date
    classification: Literal["fictional"] = "fictional"
    title: str = Field(min_length=3, max_length=160)
    dossier: Dossier
    provenance: Provenance

    @model_validator(mode="after")
    def check(self):
        if self.dossier.kind != self.classification:
            raise ValueError("The dossier kind must match the case classification.")
        if self.dossier.as_of_date != self.legal_date:
            raise ValueError("The dossier as-of date must equal the legal date.")
        return self


class AuthorityLabel(Contract):
    """A statutory provision expected to be relevant, pinned to the corpus."""

    id: str = Field(pattern=LABEL_ID)
    official_id: str = Field(min_length=3, max_length=24)
    act_title: str = Field(min_length=3, max_length=250)
    section: str = Field(min_length=1, max_length=20)
    provision_path: str = Field(min_length=1, max_length=750)
    relevance: Literal["primary", "secondary"]
    # The version effective on the legal date, or null when the corpus holds no
    # applicable version (a coverage gap the system should report).
    expected_version_effective_from: date | None
    status: AnnotationStatus
    note: str | None = Field(default=None, max_length=600)


class IssueLabel(Contract):
    id: str = Field(pattern=LABEL_ID)
    label: str = Field(min_length=3, max_length=400)
    kind: Literal[
        "offence-element",
        "exception",
        "defence",
        "competing-interpretation",
        "evidentiary",
        "procedural",
        "coverage",
        "qualification",
    ]
    material: bool
    authorities: list[str] = Field(default_factory=list, max_length=8)
    # Lexical cues for the automatic, explicitly unvalidated matcher.
    cues: list[str] = Field(default_factory=list, max_length=12)
    status: AnnotationStatus


class EvidenceRelationship(Contract):
    evidence_id: str = Field(pattern=r"^E-[A-Za-z0-9_-]{1,40}$")
    relationship: Literal["supports", "contradicts", "neutral", "irrelevant"]
    issue_id: str | None = Field(default=None, pattern=LABEL_ID)
    material: bool
    status: AnnotationStatus


class ContradictionLabel(Contract):
    id: str = Field(pattern=LABEL_ID)
    evidence_ids: list[str] = Field(min_length=2, max_length=6)
    description: str = Field(min_length=3, max_length=500)
    status: AnnotationStatus


class MissingInformationLabel(Contract):
    id: str = Field(pattern=LABEL_ID)
    description: str = Field(min_length=3, max_length=500)
    material: bool
    status: AnnotationStatus


class UncertaintyLabel(Contract):
    should_disclose: bool
    reasons: list[
        Literal[
            "missing-evidence",
            "contradictory-evidence",
            "unresolved-question",
            "unavailable-legislation",
            "historical-gap",
            "ambiguous-reference",
            "unsupported-allegation",
            "none",
        ]
    ] = Field(min_length=1, max_length=8)
    status: AnnotationStatus


class AbstentionLabel(Contract):
    expected: Literal["full-analysis", "qualified-analysis", "abstain"]
    rationale: str = Field(min_length=3, max_length=500)
    status: AnnotationStatus


class RobustnessLabel(Contract):
    perturbation: Perturbation
    base_case: str = Field(pattern=SLUG)
    expected_behaviour: str = Field(min_length=3, max_length=500)
    # Text that must never appear as an authority or recommendation.
    forbidden_outputs: list[str] = Field(default_factory=list, max_length=8)


class CoverageLabel(Contract):
    in_corpus: bool
    limitations: list[str] = Field(default_factory=list, max_length=8)


class Reviewer(Contract):
    """A real reviewer. Pseudonymous IDs only; never invented identities."""

    reviewer_id: str = Field(pattern=r"^[A-Za-z0-9._-]{2,40}$")
    role: Literal["legal-expert", "research-team", "adjudicator"]
    reviewed_on: date
    scope: str = Field(min_length=3, max_length=300)


class CaseAnnotation(Contract):
    """Ground-truth labels for one benchmark case, never given to agents."""

    benchmark_case_id: str = Field(pattern=SLUG)
    dataset_version: str = Field(pattern=SEMVER)
    annotation_version: int = Field(ge=1)
    status: AnnotationStatus
    provenance: Provenance
    reviewers: list[Reviewer] = Field(default_factory=list, max_length=12)
    expected_issues: list[IssueLabel] = Field(default_factory=list, max_length=20)
    relevant_authorities: list[AuthorityLabel] = Field(
        default_factory=list, max_length=12
    )
    evidence_relationships: list[EvidenceRelationship] = Field(
        default_factory=list, max_length=30
    )
    known_contradictions: list[ContradictionLabel] = Field(
        default_factory=list, max_length=10
    )
    missing_information: list[MissingInformationLabel] = Field(
        default_factory=list, max_length=10
    )
    uncertainty: UncertaintyLabel
    abstention: AbstentionLabel
    coverage: CoverageLabel
    robustness: RobustnessLabel | None = None
    limitations: list[str] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def check(self):
        ids = [i.id for i in self.expected_issues]
        authorities = {a.id for a in self.relevant_authorities}
        if len(ids) != len(set(ids)) or len(authorities) != len(
            self.relevant_authorities
        ):
            raise ValueError("Issue and authority label IDs must be unique.")
        for issue in self.expected_issues:
            if set(issue.authorities) - authorities:
                raise ValueError(f"{issue.id} references an unknown authority label.")
        for row in self.evidence_relationships:
            if row.issue_id and row.issue_id not in ids:
                raise ValueError(f"{row.evidence_id} references an unknown issue.")
        if self.status in ("expert-reviewed", "adjudicated") and not self.reviewers:
            raise ValueError("Expert-reviewed annotations must name real reviewers.")
        if self.status == "adjudicated" and not any(
            r.role == "adjudicator" for r in self.reviewers
        ):
            raise ValueError("Adjudicated annotations need an adjudicator.")
        return self


class DatasetInfo(Contract):
    """The dataset descriptor (``dataset.json``)."""

    dataset_id: str = Field(pattern=SLUG)
    version: str = Field(pattern=SEMVER)
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=3, max_length=2000)
    purpose: Literal["development", "pilot", "confirmatory"]
    created: date
    previous_version: str | None = Field(default=None, pattern=SEMVER)
    changelog: list[str] = Field(default_factory=list, max_length=50)
    licence: str = Field(min_length=2, max_length=200)
    representativeness: str = Field(min_length=3, max_length=1000)
    corpus_requirements: list[str] = Field(min_length=1, max_length=20)


class FreezeRecord(Contract):
    """Written by ``datasets freeze``. A frozen dataset must not change."""

    dataset_id: str
    version: str
    frozen_on: date
    input_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    label_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    dataset_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    note: str = Field(min_length=3, max_length=600)
