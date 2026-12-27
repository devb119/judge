import asyncio
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.database import create_database_engine
from judge_api.legislation.fetcher import Original
from judge_api.legislation.service import ingest
from judge_api.legislation.sources import ActSource
from judge_api.main import create_app
from judge_api.rag.embeddings import EmbeddingError, MockProvider, configured_space
from judge_api.rag.indexing import build_index, embed_index, workload
from judge_api.rag.models import ChunkEmbedding

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "quills-example.xml"
SOURCE = ActSource(
    key="test-act",
    official_id="act-2000-999",
    title="JUDGE Test Act 2000",
    minimum_sections=2,
    required_section_schedules=("1",),
)


def test_retrieval_workflow(migrated_database, tmp_path):
    settings = migrated_database.model_copy(update={"rag_provider": "mock"})
    space = configured_space(settings, "mock")

    class FailingMock(MockProvider):
        attempts = 0

        async def embed(self, inputs):
            self.attempts += 1
            if self.attempts > 1:
                raise EmbeddingError("fixture provider error")
            return await super().embed(inputs)

    async def seed_and_index():
        engine = create_database_engine(settings)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        source = FIXTURE.read_bytes().replace(b' last.valid.date="2024-09-30"', b"")

        async def seed(content, on):
            async def retrieve():
                return Original(
                    content,
                    SOURCE.xml_url(on),
                    datetime.now(UTC),
                    date(2025, 1, 1),
                    "manual",
                )

            return await ingest(sessions, tmp_path, SOURCE, retrieve)

        try:
            old = await seed(source, date(2024, 6, 1))
            new = await seed(
                source.replace(b"2024-03-01", b"2024-10-01").replace(
                    b"reprint-a", b"reprint-b"
                ),
                None,
            )
            assert new["status"] == old["status"] == "published"
            build = await build_index(sessions, [], False)
            repeat = await build_index(sessions, [], False)
            assert build["rebuilt"] == repeat["unchanged"] == 2
            assert build["chunks"] == repeat["chunks"]
            async with sessions() as session:
                embeddable = (await workload(session, space, []))["pending_chunks"]
            assert embeddable < build["chunks"]
            with pytest.raises(EmbeddingError, match="fixture"):
                await embed_index(sessions, FailingMock(space), [], 1, None)
            async with sessions() as session:
                assert (await workload(session, space, []))[
                    "pending_chunks"
                ] == embeddable - 1
            run = await embed_index(sessions, MockProvider(space), [], 3, None)
            assert run["status"] == "complete" and run["embedded"] == embeddable - 1
            assert (await embed_index(sessions, MockProvider(space), [], 3, None))[
                "embedded"
            ] == 0
            async with sessions.begin() as session:
                await session.execute(
                    update(ChunkEmbedding).values(content_sha256="0" * 64)
                )
            async with sessions() as session:
                assert (await workload(session, space, []))[
                    "pending_chunks"
                ] == embeddable
            assert (await embed_index(sessions, MockProvider(space), [], 3, None))[
                "embedded"
            ] == embeddable
            return build["chunks"], old["version_id"], new["version_id"]
        finally:
            await engine.dispose()

    count, old_id, new_id = asyncio.run(seed_and_index())
    prefix = "/api/v1/retrieval"
    with TestClient(create_app(settings)) as client:
        for mode in ("lexical", "semantic", "hybrid"):
            response = client.post(
                f"{prefix}/search",
                json={"query": "first condition", "mode": mode, "context_budget": 70},
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["actual_mode"] == mode
            assert all(hit["citation"]["version_id"] == new_id for hit in body["hits"])
            assert body["hits"][0]["citation"]["source_anchor"] == "sch.1-sec.1"
            assert body["hits"][0]["citation"]["citation_url"].endswith("#sch.1-sec.1")
            assert body["context"]["estimated_tokens"] <= 70
            assert body["embedding_provider"] == ("mock" if mode != "lexical" else None)
        ref = {"act": SOURCE.title, "section": "1"}
        matches = client.post(f"{prefix}/lookup", json=ref).json()
        assert matches["ambiguous"] and len(matches["hits"]) == 2
        enclosing = client.post(
            f"{prefix}/search",
            json={
                "query": "Section 1 of the enclosing JUDGE Test Act 2000",
            },
        ).json()
        assert not enclosing["ambiguous"]
        assert [hit["citation"]["source_anchor"] for hit in enclosing["hits"]] == [
            "sec.1"
        ]
        selected = client.post(
            f"{prefix}/lookup", json=ref | {"schedule": "1", "as_of_date": "2024-06-01"}
        ).json()
        assert selected["hits"][0]["citation"]["version_id"] == old_id
        assert selected["hits"][0]["citation"]["source_selection_date"] == "2024-06-01"
        absent = client.post(
            f"{prefix}/lookup", json=ref | {"as_of_date": "2024-07-01"}
        ).json()
        assert absent["hits"] == [] and "no verified" in absent["warnings"][0]
        repealed = client.post(
            f"{prefix}/lookup", json={"anchor": "sec.2", "statuses": ["repealed"]}
        ).json()
        assert repealed["hits"][0]["citation"]["provision_status"] == "repealed"
        inoperative = client.post(
            f"{prefix}/search", json={"query": "repealed", "statuses": ["repealed"]}
        ).json()
        assert inoperative["actual_mode"] == "lexical"
        assert inoperative["hits"][0]["citation"]["source_anchor"] == "sec.2"
        nested = client.post(
            f"{prefix}/lookup", json={"clause": "1", "schedule": "1"}
        ).json()
        assert nested["hits"][0]["citation"]["provision_type"] == "clause"
        status = client.get(f"{prefix}/status").json()
        assert status["chunks"] == count
        assert (
            status["embeddable_chunks"]
            == status["embedding_spaces"][0]["count"]
            < count
        )

    mismatch = settings.model_copy(update={"rag_mock_dimensions": 32})
    with TestClient(create_app(mismatch)) as client:
        result = client.post(
            f"{prefix}/search", json={"query": "first condition", "mode": "semantic"}
        ).json()
        assert (
            result["actual_mode"] == "lexical"
            and "compatible" in result["warnings"][-1]
        )
