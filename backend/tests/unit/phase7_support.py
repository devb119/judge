"""Shared helpers for Phase 7 API, worker and stream tests."""

import asyncio
import json
import time
from contextlib import contextmanager
from uuid import UUID

from agent_support import FIXTURE, SCENARIOS, SampleCorpus
from evaluation_memory import MemoryEvaluationStore
from fastapi.testclient import TestClient
from memory_store import MemoryStore

from judge_api.agents.runner import run_agent
from judge_api.main import create_app
from judge_api.runs.schemas import TERMINAL_STATUSES
from judge_api.settings import Settings

VERSION = {"version_id": str(UUID(int=2)), "official_id": "fictional-act"}
FAST = {
    "environment": "test",
    "llm_provider": "mock",
    "workflow_poll_seconds": 0.02,
    "workflow_flush_seconds": 0.01,
    "workflow_recovery_seconds": 0.05,
    "workflow_shutdown_grace_seconds": 0,
    "sse_poll_seconds": 0.02,
    "sse_heartbeat_seconds": 0.2,
}


def dossier_json(name: str | None = None) -> dict:
    path = FIXTURE if name is None else SCENARIOS / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def settings(**overrides) -> Settings:
    return Settings(**(FAST | overrides))


def slow_runner(delay: float):
    async def runner(role, args, settings, **options):
        await asyncio.sleep(delay)
        return await run_agent(role, args, settings, **options)

    return runner


@contextmanager
def client(
    store: MemoryStore | None = None, *, runner=run_agent, corpus=True, **overrides
):
    store = store or MemoryStore(corpus_versions=[VERSION])
    app = create_app(
        settings(**overrides),
        store=store,
        evaluation_store=MemoryEvaluationStore(store),
        corpus_factory=(lambda: SampleCorpus()) if corpus else (lambda: None),
        runner=runner,
    )
    with TestClient(app) as test_client:
        test_client.store = store
        test_client.evaluation = app.state.evaluation
        test_client.app_ref = app
        yield test_client


def new_case(api: TestClient, dossier: dict | None = None, **fields) -> dict:
    dossier = dossier or dossier_json()
    body = {
        "title": "Fictional lantern matter",
        "classification": dossier["kind"],
        "research_use": "public-research" if dossier.get("public_research") else None,
        "initial_revision": {"dossier": dossier},
        **fields,
    }
    response = api.post("/api/v1/cases", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def start(api: TestClient, case_id, config: dict | None = None, **kwargs):
    return api.post(
        f"/api/v1/cases/{case_id}/runs", json={"config": config or {}}, **kwargs
    )


def wait(api: TestClient, run_id, statuses=TERMINAL_STATUSES, timeout=30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = api.get(f"/api/v1/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach {statuses}: {run['status']}")


def events(api: TestClient, run_id) -> list[dict]:
    return api.get(f"/api/v1/runs/{run_id}/events", params={"limit": 5000}).json()[
        "items"
    ]
