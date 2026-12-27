import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.database import create_database_engine
from judge_api.legislation.fetcher import Original
from judge_api.legislation.service import get_runs, ingest, validate_corpus
from judge_api.legislation.sources import ActSource
from judge_api.main import create_app
from judge_api.settings import Settings

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "quills-example.xml"
SOURCE = ActSource(
    key="test-act",
    official_id="act-2000-999",
    title="JUDGE Test Act 2000",
    minimum_sections=2,
    required_section_schedules=("1",),
)


def test_versioned_ingestion_and_inspection(
    migrated_database: Settings, tmp_path: Path
) -> None:
    before = FIXTURE.read_bytes()
    after = (
        before.replace(b"2024-03-01", b"2024-10-01")
        .replace(b"2024-09-30", b"2025-02-28")
        .replace(b"test-reprint-a", b"test-reprint-b")
        .replace(b"Enclosing provision", b"Changed heading")
    )

    async def exercise() -> tuple[dict, dict]:
        engine = create_database_engine(migrated_database)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def run_ingestion(content: bytes) -> dict:
            async def retrieve() -> Original:
                return Original(
                    content,
                    SOURCE.xml_url(),
                    datetime.now(UTC),
                    date(2024, 10, 2),
                    "manual",
                )

            return await ingest(sessions, tmp_path, SOURCE, retrieve)

        try:
            first, repeat = await asyncio.gather(
                run_ingestion(before), run_ingestion(before)
            )
            assert {first["status"], repeat["status"]} == {"published", "unchanged"}
            assert first["version_id"] == repeat["version_id"]
            revised = await run_ingestion(after)
            assert revised["status"] == "published"
            assert revised["version_id"] != first["version_id"]
            conflict = await run_ingestion(
                before.replace(b"Enclosing provision", b"Different heading")
            )
            assert conflict["status"] == "failed"
            assert "conflicts" in conflict["errors"][0]
            invalid = await run_ingestion(b"<html/>")
            assert invalid["status"] == "failed"

            async with sessions() as session:
                report = await validate_corpus(session, tmp_path, {SOURCE.key: SOURCE})
                assert len(report["versions"]) == 2
                assert all(result["status"] == "valid" for result in report["versions"])
                runs = await get_runs(session)
                assert [run["status"] for run in runs[:3]] == [
                    "failed",
                    "failed",
                    "published",
                ]
            return first, revised
        finally:
            await engine.dispose()

    first, revised = asyncio.run(exercise())
    assert len(list(tmp_path.glob("*/*.xml"))) == 2
    with TestClient(create_app(migrated_database)) as client:
        base = "/api/v1/legislation"
        response = client.get(base)
        assert response.status_code == 200
        documents = response.json()["items"]
        assert len(documents) == 1
        official = documents[0]
        assert official["official_id"] == SOURCE.official_id
        url = f"{base}/{official['id']}/versions"
        page = client.get(url, params={"limit": 1}).json()
        assert page["items"][0]["id"] == revised["version_id"]
        assert page["next_offset"] == 1
        history = client.get(url, params={"offset": 1, "limit": 1}).json()
        assert history["items"][0]["id"] == first["version_id"]
        assert history["items"][0]["effective_from"] == "2024-03-01"
        assert history["next_offset"] is None
        provision_url = f"{url}/{first['version_id']}/provisions"
        first_page = client.get(provision_url, params={"limit": 1}).json()
        assert first_page["items"][0]["heading"] == "Enclosing provision"
        assert first_page["items"][0]["citation_url"].endswith("#sec.1")
        assert "2 October 2024" in first_page["provenance"]["attribution"]
        next_page = client.get(
            provision_url, params={"offset": first_page["next_offset"]}
        ).json()
        assert len(next_page["items"]) + 1 == first["provision_count"]
        assert client.get(f"{base}/{uuid4()}/versions").status_code == 404
        wrong_doc = f"{base}/{uuid4()}/versions/{first['version_id']}/provisions"
        assert client.get(wrong_doc).status_code == 404
        assert client.get(provision_url, params={"limit": 201}).status_code == 422
        assert client.post(base).status_code == 405


def test_failed_storage_rolls_back_document_publication(
    migrated_database: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_to_archive(*args: object) -> str:
        raise OSError("fixture storage error")

    monkeypatch.setattr(
        "judge_api.legislation.service.archive_original", fail_to_archive
    )

    async def exercise() -> None:
        engine = create_database_engine(migrated_database)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def retrieve() -> Original:
            return Original(
                FIXTURE.read_bytes(),
                SOURCE.xml_url(),
                datetime.now(UTC),
                date(2024, 10, 2),
                "manual",
            )

        try:
            result = await ingest(sessions, tmp_path, SOURCE, retrieve)
            assert result["status"] == "failed"
            async with sessions() as session:
                assert (await get_runs(session))[0]["errors"] == [
                    "fixture storage error"
                ]
        finally:
            await engine.dispose()

    asyncio.run(exercise())
    with TestClient(create_app(migrated_database)) as client:
        assert client.get("/api/v1/legislation").json()["items"] == []
