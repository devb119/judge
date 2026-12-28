"""Phase 7 persistence against a real migrated PostgreSQL database.

Run with a PostgreSQL server reachable through the JUDGE_DB_* settings:

    python -m pytest tests/integration/test_case_store_postgres.py

Every test creates and drops its own database.
"""

import asyncio
import json
import time
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.schemas import Dossier
from judge_api.cases.schemas import CaseCreate, RevisionCreate
from judge_api.database import create_database_engine
from judge_api.legislation.fetcher import Original
from judge_api.legislation.service import ingest
from judge_api.legislation.sources import ActSource
from judge_api.main import create_app
from judge_api.orchestration.schemas import WorkflowConfig
from judge_api.persistence.postgres import PostgresStore
from judge_api.persistence.store import (
    CapacityExceeded,
    Conflict,
    NewRun,
    Progress,
    Terminal,
)
from judge_api.rag.indexing import build_index
from judge_api.runs.config import CONFIG_VERSION, request_digest
from judge_api.runs.lifecycle import control_event

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "quills-example.xml"
SOURCE = ActSource(
    key="test-act",
    official_id="act-2000-999",
    title="JUDGE Test Act 2000",
    minimum_sections=2,
    required_section_schedules=("1",),
)
TERMINAL = {
    "completed",
    "completed_with_limitations",
    "partial",
    "failed",
    "cancelled",
    "budget_exhausted",
    "interrupted",
}


def dossier(act: str = "JUDGE Test Act 2000", question: str | None = None) -> dict:
    return {
        "case_id": "fictional-phase7-postgres",
        "kind": "fictional",
        "public_research": True,
        "charges": [
            {
                "id": "C-1",
                "allegation": "An invented allegation for integration testing.",
                "act": act,
                "section": "1",
                "schedule": "1",
            }
        ],
        "evidence": [
            {
                "id": "E-1",
                "kind": "document",
                "label": "Invented record",
                "source": "Synthetic fixture",
                "excerpt": "The invented record lists one entry.",
            },
            {
                "id": "E-2",
                "kind": "testimony",
                "label": "Invented account",
                "source": "Synthetic fixture",
                "excerpt": "I did not see any entry being made.",
            },
        ],
        "disputed_claims": [
            {
                "issue": "Whether the entry was made.",
                "supporting": ["E-1"],
                "contradicting": ["E-2"],
            }
        ],
        "legal_questions": [question] if question else [],
    }


async def open_store(settings):
    engine = create_database_engine(settings)
    return engine, PostgresStore(async_sessionmaker(engine, expire_on_commit=False))


async def make_case(store) -> object:
    return await store.create_case(
        CaseCreate(
            title="Integration matter",
            research_use="public-research",
            initial_revision=RevisionCreate(dossier=Dossier.model_validate(dossier())),
        )
    )


def new_run(case, config=None, key=None, max_queued=20) -> NewRun:
    config = config or WorkflowConfig()
    return NewRun(
        id=uuid4(),
        case_id=case.id,
        revision_id=case.current_revision_id,
        rerun_of=None,
        config=config,
        config_version=CONFIG_VERSION,
        prompt_version="2.0",
        manifest={"retrieval": {"mode": "lexical"}},
        request_digest=request_digest(case.current_revision_id, config),
        idempotency_key=key,
        max_queued=max_queued,
    )


def test_migration_round_trip(fresh_database, alembic_config):
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "0004_chunk_provenance")
    command.upgrade(alembic_config, "head")

    async def status_width():
        engine = create_database_engine(fresh_database)
        try:
            async with engine.connect() as connection:
                return await connection.scalar(
                    text(
                        "SELECT character_maximum_length "
                        "FROM information_schema.columns "
                        "WHERE table_name = 'workflow_runs' "
                        "AND column_name = 'status'"
                    )
                )
        finally:
            await engine.dispose()

    # 0006: every run status, including completed_with_limitations, must fit.
    assert asyncio.run(status_width()) >= len("completed_with_limitations")


def test_revisions_are_serialised_and_immutable(migrated_database):
    async def scenario():
        engine, store = await open_store(migrated_database)
        try:
            case = await make_case(store)
            base = case.current_revision_id

            async def revise(question):
                return await store.create_revision(
                    case.id,
                    RevisionCreate(
                        dossier=Dossier.model_validate(dossier(question=question)),
                        base_revision_id=base,
                    ),
                    "api",
                )

            results = await asyncio.gather(
                revise("First?"), revise("Second?"), return_exceptions=True
            )
            try:
                same = await store.create_revision(
                    case.id,
                    RevisionCreate(
                        dossier=Dossier.model_validate(dossier()), base_revision_id=base
                    ),
                    "api",
                )
            except Conflict as exc:
                same = exc
            async with engine.connect() as connection:
                for statement in (
                    "UPDATE case_revisions SET summary = 'tampered'",
                    "UPDATE revision_evidence SET excerpt = 'tampered'",
                ):
                    with pytest.raises(DBAPIError):
                        async with connection.begin():
                            await connection.execute(text(statement))
                with pytest.raises(DBAPIError):
                    async with connection.begin():
                        await connection.execute(
                            text(
                                "UPDATE cases SET classification = 'real', "
                                "research_use = 'restricted'"
                            )
                        )
            revisions = await store.list_revisions(case.id)
            evidence = await store.list_evidence(case.id, base)
            return results, same, revisions, evidence
        finally:
            await engine.dispose()

    results, same, revisions, evidence = asyncio.run(scenario())
    assert sum(isinstance(r, Conflict) for r in results) == 1
    assert sum(not isinstance(r, BaseException) for r in results) == 1
    assert [r.number for r in revisions] == [2, 1]
    # Content equal to revision 1 differs from the current revision 2, so a
    # request based on the stale revision 1 is a conflict, not a silent revert.
    assert isinstance(same, Conflict)
    assert [e.evidence_id for e in evidence] == ["E-1", "E-2"]


def test_run_claiming_ownership_and_lifecycle_triggers(migrated_database):
    workers = ("worker-a", "worker-b", "worker-c")

    async def scenario():
        engine, store = await open_store(migrated_database)
        try:
            case = await make_case(store)
            first, created = await store.create_run(new_run(case, key="k-1"))
            replay, replay_created = await store.create_run(new_run(case, key="k-1"))
            conflicts = []
            for attempt in (
                new_run(case, WorkflowConfig(profile="independent"), key="k-1"),
                new_run(case),  # identical active run without a key
            ):
                try:
                    await store.create_run(attempt)
                except Conflict as exc:
                    conflicts.append(exc.code)
            await store.create_run(
                new_run(case, WorkflowConfig(profile="single-agent"))
            )
            with pytest.raises(CapacityExceeded):
                await store.create_run(
                    new_run(case, WorkflowConfig(profile="independent"), max_queued=2)
                )
            claims = await asyncio.gather(
                *(store.claim_next(worker, 30) for worker in workers)
            )
            owned = [(w, c) for w, c in zip(workers, claims, strict=True) if c]
            owner, claim = owned[0]
            event = control_event(claim.id, 2, "workflow.started", "pending", {})
            saved = await store.save_progress(
                claim.id, owner, Progress(events=[event]), 30
            )
            again = await store.save_progress(
                claim.id, owner, Progress(events=[event]), 30
            )
            foreign = await store.save_progress(claim.id, "intruder", Progress(), 30)
            done = await store.finish_run(
                claim.id,
                owner,
                Progress(
                    events=[
                        control_event(claim.id, 3, "workflow.completed", "report", {})
                    ]
                ),
                Terminal("completed", "no_further_clarification", None, None, {}),
            )
            rejected = 0
            async with engine.connect() as connection:
                for statement in (
                    "UPDATE workflow_runs SET status = 'running' WHERE id = :id",
                    "UPDATE workflow_runs SET config = '{}' WHERE id = :id",
                    "UPDATE workflow_events SET data = '{}' WHERE run_id = :id",
                ):
                    try:
                        async with connection.begin():
                            await connection.execute(text(statement), {"id": claim.id})
                    except DBAPIError:
                        rejected += 1
            events, status = await store.list_events(claim.id, 0, 100)
            return {
                "first": first,
                "created": created,
                "replay": replay,
                "replay_created": replay_created,
                "conflicts": conflicts,
                "owned": owned,
                "writes": (saved.owned, again.owned, foreign.owned, done),
                "rejected": rejected,
                "events": events,
                "status": status,
            }
        finally:
            await engine.dispose()

    r = asyncio.run(scenario())
    assert r["created"] and not r["replay_created"]
    assert r["replay"].id == r["first"].id
    assert r["conflicts"] == ["idempotency_conflict", "duplicate_active_run"]
    assert len(r["owned"]) == 2 and len({c.id for _, c in r["owned"]}) == 2
    assert r["writes"] == (True, True, False, True)
    assert r["rejected"] == 3
    assert r["status"] == "completed"
    assert [e.sequence for e in r["events"]] == [1, 2, 3]


def test_stale_leases_are_interrupted_not_repeated(migrated_database):
    async def scenario():
        engine, store = await open_store(migrated_database)
        try:
            case = await make_case(store)
            run, _ = await store.create_run(new_run(case))
            claim = await store.claim_next("dead-worker", 0.2)
            await asyncio.sleep(0.5)
            recovered = await store.recover_stale()
            again = await store.claim_next("new-worker", 30)
            detail = await store.get_run(run.id)
            events, _ = await store.list_events(run.id, 0, 10)
            late = await store.save_progress(claim.id, "dead-worker", Progress(), 30)
            return run, recovered, again, detail, events, late
        finally:
            await engine.dispose()

    run, recovered, again, detail, events, late = asyncio.run(scenario())
    assert recovered == [run.id]
    assert again is None
    assert detail.status == "interrupted"
    assert detail.termination_reason == "worker_lost"
    assert events[-1].type == "workflow.interrupted"
    assert late.owned is False


def test_api_workflow_end_to_end(migrated_database, tmp_path):
    settings = migrated_database.model_copy(
        update={
            "llm_provider": "mock",
            "workflow_poll_seconds": 0.05,
            "workflow_flush_seconds": 0.02,
            "cases_allow_deletion": True,
        }
    )

    async def seed():
        engine = create_database_engine(settings)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def retrieve():
            return Original(
                FIXTURE.read_bytes(),
                SOURCE.xml_url(),
                datetime.now(UTC),
                date(2025, 1, 1),
                "manual",
            )

        try:
            imported = await ingest(sessions, tmp_path, SOURCE, retrieve)
            await build_index(sessions, [], False)
            return imported["version_id"]
        finally:
            await engine.dispose()

    version_id = asyncio.run(seed())
    api_root = "/api/v1"
    with TestClient(create_app(settings)) as api:
        case = api.post(
            f"{api_root}/cases",
            json={
                "title": "Integration matter",
                "research_use": "public-research",
                "initial_revision": {"dossier": dossier()},
            },
        ).json()
        response = api.post(
            f"{api_root}/cases/{case['id']}/runs",
            json={"config": {}},
            headers={"Idempotency-Key": "integration-1"},
        )
        assert response.status_code == 202
        run_id = response.json()["id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            run = api.get(f"{api_root}/runs/{run_id}").json()
            if run["status"] in TERMINAL:
                break
            time.sleep(0.1)
        assert run["status"] in {"completed", "completed_with_limitations"}
        assert version_id in json.dumps(run["manifest"]["corpus"]["versions"])

        report = api.get(f"{api_root}/runs/{run_id}/report").json()
        assert report["report"]["authorities"]
        bundle = api.get(f"{api_root}/runs/{run_id}/bundle").json()
        linked = bundle["legal_authorities"]["linked_corpus_versions"]
        assert linked and {a["version_id"] for a in linked} == {str(version_id)}
        stream = api.get(f"{api_root}/runs/{run_id}/stream").text
        assert "event: end" in stream
        events = api.get(
            f"{api_root}/runs/{run_id}/events", params={"limit": 5000}
        ).json()
        assert [e["sequence"] for e in events["items"]] == list(
            range(1, run["last_sequence"] + 1)
        )

        # Corpus versions cited by a run cannot be deleted underneath it.
        async def delete_version():
            engine = create_database_engine(settings)
            try:
                async with engine.begin() as connection:
                    await connection.execute(
                        text("DELETE FROM legal_document_versions WHERE id = :id"),
                        {"id": version_id},
                    )
            finally:
                await engine.dispose()

        with pytest.raises(DBAPIError):
            asyncio.run(delete_version())

        revised = api.post(
            f"{api_root}/cases/{case['id']}/revisions",
            json={
                "dossier": dossier(question="What must be proved?"),
                "base_revision_id": case["current_revision_id"],
            },
        )
        assert revised.status_code == 201
        assert api.get(f"{api_root}/runs/{run_id}/report").json() == report

        api.post(f"{api_root}/cases/{case['id']}/archive")
        assert api.delete(f"{api_root}/cases/{case['id']}").status_code == 409
        deleted = api.delete(
            f"{api_root}/cases/{case['id']}", params={"delete_runs": "true"}
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["deleted_runs"] == 1
        assert api.get(f"{api_root}/runs/{run_id}").status_code == 404
