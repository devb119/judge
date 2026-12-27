from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Mode = Literal["exact", "lexical", "semantic", "hybrid"]
Status = Literal["present", "repealed", "omitted", "expired"]
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: ShortText = "Queensland"
    act_ids: list[ShortText] = Field(default_factory=list, max_length=25)
    document_ids: list[UUID] = Field(default_factory=list, max_length=25)
    version_ids: list[UUID] = Field(default_factory=list, max_length=25)
    as_of_date: date | None = None
    provision_types: list[ShortText] = Field(default_factory=list, max_length=16)
    statuses: list[Status] = Field(
        default_factory=lambda: ["present"], min_length=1, max_length=4
    )
    compare_versions: bool = False


class SearchRequest(Filters):
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)
    ]
    mode: Literal["lexical", "semantic", "hybrid"] = "hybrid"
    top_k: int = Field(default=10, ge=1, le=30)
    candidate_limit: int = Field(default=60, ge=1, le=200)
    context_budget: int = Field(default=1250, ge=0, le=4000)
    allow_remote: bool = False

    @model_validator(mode="after")
    def check_candidate_limit(self):
        if self.candidate_limit < self.top_k:
            raise ValueError("candidate_limit must be at least top_k")
        return self


class LookupRequest(Filters):
    act: ShortText | None = None
    section: (
        Annotated[str, StringConstraints(pattern=r"^[0-9]+[A-Za-z]*$", max_length=24)]
        | None
    ) = None
    clause: (
        Annotated[str, StringConstraints(pattern=r"^[0-9]+[A-Za-z]*$", max_length=24)]
        | None
    ) = None
    anchor: ShortText | None = None
    path: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=750)
        ]
        | None
    ) = None
    schedule: ShortText | None = None
    enclosing_act: bool = False
    version_id: UUID | None = None
    top_k: int = Field(default=20, ge=1, le=30)
    context_budget: int = Field(default=1250, ge=0, le=4000)

    @model_validator(mode="after")
    def check_locator(self):
        if not any([self.section, self.clause, self.anchor, self.path]):
            raise ValueError(
                "A section, clause, source anchor, or provision path is required"
            )
        if self.section and self.clause:
            raise ValueError("Specify a section or a clause")
        if self.schedule and self.enclosing_act:
            raise ValueError("Choose a schedule or the enclosing Act")
        if (
            self.version_id
            and self.version_ids
            and self.version_ids != [self.version_id]
        ):
            raise ValueError("Use either version_id or version_ids")
        return self


class Citation(BaseModel):
    document_id: UUID
    act_title: str
    official_id: str
    jurisdiction: str
    version_id: UUID
    official_version_id: str | None
    provision_path: str
    provision_type: str
    provision_number: str | None
    provision_status: str
    section_number: str | None
    section_heading: str | None
    heading: str | None
    source_anchor: str | None
    citation_url: str
    source_url: str
    effective_from: date | None
    effective_to: date | None
    source_selection_date: date | None
    downloaded_on: date
    retrieved_at: datetime
    attribution: str
    copyright: str
    licence_url: str
    warnings: list[str]


class SourceSegment(BaseModel):
    text: str
    citation: Citation
    partial: bool = False


class RankedPassage(BaseModel):
    chunk_id: UUID | None = None
    passage: str
    hierarchy: str | None = None
    category: str
    citation: Citation
    source_paths: list[str]
    segments: list[SourceSegment] = Field(default_factory=list)
    assembled: bool = False
    truncated: bool = False
    rank: int
    strategy: Mode
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    lexical_score: float | None = None
    cosine_similarity: float | None = None
    rrf_score: float | None = None


class ContextExcerpt(BaseModel):
    passage: str
    citation: Citation
    relationship: Literal["match", "cross-reference", "definition", "neighbour"]
    category: str
    truncated: bool
    assembled: bool = False
    segments: list[SourceSegment] = Field(default_factory=list)


class Context(BaseModel):
    budget: int
    estimated_tokens: int = 0
    excerpts: list[ContextExcerpt] = Field(default_factory=list)


class CoverageNotice(BaseModel):
    code: Literal[
        "legislation_unavailable",
        "historical_version_unavailable",
        "version_unavailable",
        "ambiguous_version",
        "ambiguous_reference",
        "reference_unavailable",
        "relevance_unconfirmed",
        "currency_unverified",
        "index_unavailable",
    ]
    message: str


class SearchResponse(BaseModel):
    requested_mode: Mode
    actual_mode: Mode
    hits: list[RankedPassage] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    ambiguous: bool = False
    coverage: list[CoverageNotice] = Field(default_factory=list)
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimension: int | None = None
    embedding_configuration: str | None = None
    api_input_tokens: int | None = None
    context: Context


class HierarchyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: UUID
    path: str = Field(min_length=1, max_length=750)
    after_position: int = Field(default=0, ge=0, le=2_147_483_647)
    token_offset: int = Field(default=0, ge=0, le=10_000_000)
    token_budget: int = Field(default=600, ge=20, le=2000)
    limit: int = Field(default=20, ge=1, le=50)


class HierarchyPage(BaseModel):
    excerpts: list[SourceSegment] = Field(default_factory=list)
    estimated_tokens: int = 0
    next_position: int | None = None
    next_token_offset: int = 0


class SpaceStatus(BaseModel):
    provider: str
    model: str
    dimension: int
    configuration: str
    count: int


class WorkloadStatus(BaseModel):
    provider: str
    model: str
    dimension: int
    configuration: str
    pending_chunks: int
    estimated_input_tokens: int


class RetrievalStatus(BaseModel):
    strategy: str
    documents: int
    indexed_versions: int
    built_versions: int
    corpus_versions: int
    chunks: int
    embeddable_chunks: int
    embedding_spaces: list[SpaceStatus]
    configured: WorkloadStatus | None
