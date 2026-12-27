import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from judge_api.legislation.models import LegalProvision, LegalVersion
from judge_api.rag.chunks import CHUNK_TOKENS, build_chunks
from judge_api.rag.embeddings import EmbeddingError, MockProvider, OpenAIProvider, Space
from judge_api.rag.retrieval import rrf
from judge_api.rag.schemas import LookupRequest, SearchRequest
from judge_api.rag.structure import provision_kind
from judge_api.rag.temporal import covers


def provision(path, parent, pos, kind, text, status="present"):
    return LegalProvision(
        path=path,
        parent_path=parent,
        position=pos,
        kind=kind,
        text=text,
        status=status,
        number=path.rsplit(":", 1)[-1],
        heading=None,
        references=[],
    )


def test_structure_aware_chunks_are_stable_and_bounded():
    identity = uuid4()
    rows = [
        provision("schedule:1", None, 1, "schedule", ""),
        provision(
            "schedule:1/section:1",
            "schedule:1",
            2,
            "section",
            "The following rule applies.",
        ),
        provision(
            "schedule:1/section:1/subsection:1",
            "schedule:1/section:1",
            3,
            "subsection",
            "qualification " * 770,
        ),
        provision(
            "schedule:1/section:1/subsection:1/paragraph:a",
            "schedule:1/section:1/subsection:1",
            4,
            "paragraph",
            "An exception applies.",
        ),
        provision(
            "schedule:1/section:1/example:1",
            "schedule:1/section:1",
            5,
            "example",
            "Illustration only.",
        ),
        provision(
            "schedule:1/section:1/definition:x",
            "schedule:1/section:1",
            6,
            "definition",
            "X means a recorded item.",
        ),
        provision("section:2", None, 7, "section", "Removed row", "repealed"),
        provision(
            "section:2/subsection:1", "section:2", 8, "subsection", "Removed child"
        ),
    ]
    chunks = build_chunks(identity, "Sample Act", rows)
    assert chunks == build_chunks(identity, "Sample Act", list(reversed(rows)))
    assert all(chunk.token_count <= CHUNK_TOKENS for chunk in chunks)
    assert len({chunk.id for chunk in chunks}) == len(chunks)
    operative = [
        chunk
        for chunk in chunks
        if chunk.kind == "section" and chunk.category == "operative"
    ]
    assert len(operative) > 2
    assert all("following rule" in chunk.passage for chunk in operative)
    assert any(
        "exception" in chunk.passage and rows[3].path in chunk.paths
        for chunk in operative
    )
    assert any(chunk.kind == "definition" for chunk in chunks)
    assert any(chunk.category == "example" for chunk in chunks)
    markers = [chunk for chunk in chunks if chunk.category == "non-operative"]
    assert [chunk.passage for chunk in markers] == ["Removed row"]


def test_temporal_coverage_uses_dates_from_source_only():
    version = LegalVersion(
        effective_from=date(2024, 1, 2),
        effective_to=None,
        source_url="https://www.legislation.qld.gov.au/view/whole/xml/inforce/2024-03-01/act-1899-009",
        downloaded_on=date(2024, 4, 1),
    )
    assert covers(version, date(2024, 1, 2)) and covers(version, date(2024, 3, 1))
    assert not covers(version, date(2024, 4, 1))
    assert not covers(version, date(2024, 2, 1))
    version.effective_to = date(2024, 3, 15)
    assert covers(version, date(2024, 2, 1))
    assert not covers(version, date(2024, 3, 16))


def test_mock_is_reproducible_and_rank_fusion_rewards_agreement():
    mock = MockProvider(Space("mock", "test", 32, "test"))
    a, b, c = uuid4(), uuid4(), uuid4()
    first = asyncio.run(mock.embed(["common assault"]))
    assert first == asyncio.run(mock.embed(["common assault"]))
    assert first.input_tokens is None and len(first.vectors[0]) == 32
    scores = rrf({a: (1, 0.5), b: (2, 0.1)}, {c: (1, 0.9), b: (2, 0.8)})
    assert scores[b] > scores[a] == scores[c]


def test_openai_sdk_adapter_validates_batch_and_records_usage(monkeypatch):
    # The SDK is stubbed, so this test does not use a key or make a billable request.
    create = AsyncMock(
        return_value=SimpleNamespace(
            model="text-embedding-3-small",
            data=[
                SimpleNamespace(index=1, embedding=[0.0, 1.0]),
                SimpleNamespace(index=0, embedding=[1.0, 0.0]),
            ],
            usage=SimpleNamespace(prompt_tokens=12),
        )
    )
    client = AsyncMock()
    client.__aenter__.return_value = SimpleNamespace(
        embeddings=SimpleNamespace(create=create)
    )
    monkeypatch.setattr("judge_api.rag.embeddings.AsyncOpenAI", lambda **kwargs: client)
    provider = OpenAIProvider(
        Space("openai", "text-embedding-3-small", 2, "float-v1"), "stub"
    )
    batch = asyncio.run(provider.embed(["assault", "evidence"]))
    assert batch.input_tokens == 12 and batch.vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert create.call_args.kwargs["dimensions"] == 2
    with pytest.raises(EmbeddingError, match="token bound"):
        asyncio.run(provider.embed(["x" * 9000]))
    create.return_value.data[0].embedding = [1.0]
    with pytest.raises(EmbeddingError, match="vector space"):
        asyncio.run(provider.embed(["assault", "evidence"]))


@pytest.mark.parametrize(
    "args",
    [
        {"query": "   "},
        {"query": "x", "context_budget": 4100},
        {"query": "x", "top_k": 20, "candidate_limit": 10},
    ],
)
def test_query_validation(args):
    with pytest.raises(ValueError):
        SearchRequest.model_validate(args)


def test_lookup_scope_validation():
    with pytest.raises(ValueError):
        LookupRequest(section="1", schedule="1", enclosing_act=True)


def test_special_punishment_clause_keeps_its_source_path():
    row = provision(
        "schedule:1/part:6/division:1/chapter:36/section:1",
        None,
        1,
        "section",
        "Synthetic punishment clause.",
    )
    row.source_anchor = "sch.1-sec.1-oc.2"
    assert provision_kind(row, "act-1899-009") == "clause"
    assert provision_kind(row, "act-2000-999") == "section"
    row.path = "schedule:1/part:9/chapter:111/section:763"
    assert provision_kind(row, "act-1899-009") == "section"
