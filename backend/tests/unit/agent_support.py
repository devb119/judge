"""Shared offline fixtures for agent and orchestration tests."""

from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

from judge_api.rag.schemas import (
    Citation,
    Context,
    CoverageNotice,
    RankedPassage,
    SearchResponse,
    SourceSegment,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "data/case_samples/example.json"
SCENARIOS = ROOT / "data/case_samples/scenarios"


class SampleCorpus:
    """Deterministic stand-in for the PostgreSQL corpus.

    ``text`` and ``partial`` shape the returned segment. ``missing`` makes every
    request return no hits with the given coverage notice code.
    """

    def __init__(
        self,
        *,
        text: str = "Synthetic statutory excerpt.",
        partial: bool = False,
        missing: str | None = None,
        as_of: date | None = date(2026, 12, 14),
        semantic: bool = False,
    ):
        self.text = text
        self.partial = partial
        self.missing = missing
        self.as_of = as_of
        self.semantic = semantic
        self.searches = []
        self.citation = Citation(
            document_id=UUID(int=1),
            act_title="Criminal Code Act 1899",
            official_id="sample",
            jurisdiction="Queensland",
            version_id=UUID(int=2),
            official_version_id="fictional-test",
            provision_path="schedule:1/section:391",
            provision_type="section",
            provision_number="391",
            provision_status="operative",
            section_number="391",
            section_heading=None,
            heading=None,
            source_anchor="sec.391",
            citation_url="https://example.test/sample#sec.391",
            source_url="https://example.test/sample",
            effective_from=date(2026, 1, 1),
            effective_to=None,
            source_selection_date=None,
            downloaded_on=date(2026, 12, 14),
            retrieved_at=datetime(2026, 12, 14, tzinfo=UTC),
            attribution="Test source",
            copyright="Test",
            licence_url="https://example.test/licence",
            warnings=[],
        )

    def result(self, mode, actual=None):
        if self.missing:
            return SearchResponse(
                requested_mode=mode,
                actual_mode=actual or mode,
                context=Context(budget=0),
                coverage=[CoverageNotice(code=self.missing, message="Not covered")],
                warnings=["Not covered"],
            )
        segment = SourceSegment(
            text=self.text, citation=self.citation, partial=self.partial
        )
        return SearchResponse(
            requested_mode=mode,
            actual_mode=actual or mode,
            context=Context(budget=0),
            hits=[
                RankedPassage(
                    passage=segment.text,
                    category="section",
                    citation=self.citation,
                    source_paths=[self.citation.provision_path],
                    segments=[segment],
                    rank=1,
                    strategy=actual or mode,
                )
            ],
            coverage=[
                CoverageNotice(
                    code="relevance_unconfirmed", message="Unconfirmed candidate"
                )
            ]
            if (actual or mode) != "exact"
            else [],
        )

    async def lookup(self, args):
        assert args.as_of_date == self.as_of
        if args.version_id:
            assert args.version_id == self.citation.version_id
            assert args.path == self.citation.provision_path
        return self.result("exact")

    async def search(self, args):
        self.searches.append(args)
        if args.mode != "lexical" and not self.semantic:
            return self.result(args.mode, "lexical")
        return self.result(args.mode)

    async def hierarchy(self, args):
        return None
