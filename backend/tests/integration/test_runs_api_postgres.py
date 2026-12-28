"""Phase 8 verification of run control and SSE replay against real PostgreSQL.

These complement ``test_case_store_postgres.py``: cancellation of queued and
running runs, Last-Event-ID replay, reruns and deletion of a case whose runs
reference each other, all through the HTTP API and the PostgreSQL store.
"""

import asyncio
import json
import time

from fastapi.testclient import TestClient
from test_case_store_postgres import TERMINAL, dossier

from judge_api.agents.runner import run_agent
from judge_api.main import create_app

API = "/api/v1"


def slow_runner(delay: float):
    async def runner(role, args, settings, **options):
        await asyncio.sleep(delay)
        return await run_agent(role, args, settings, **options)

    return runner


def app_settings(migrated, **overrides):
    return migrated.model_copy(
        update={
            "llm_provider": "mock",
            "workflow_use_corpus": False,
            "workflow_poll_seconds": 0.05,
            "workflow_flush_seconds": 0.02,
            "cases_allow_deletion": True,
            **overrides,
        }
    )


def create_case(api: TestClient) -> dict:
    response = api.post(
        f"{API}/cases",
        json={
            "title": "Integration run control",
            "research_use": "public-research",
            "initial_revision": {"dossier": dossier(question="What must be proved?")},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def wait_for(api: TestClient, run_id: str, statuses: set[str], seconds=60) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = api.get(f"{API}/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} stayed {run['status']}")


def test_queued_cancellation_is_durable(migrated_database):
    settings = app_settings(migrated_database, workflow_worker_enabled=False)
    with TestClient(create_app(settings)) as api:
        case = create_case(api)
        run = api.post(f"{API}/cases/{case['id']}/runs", json={"config": {}}).json()
        assert run["status"] == "queued"
        first = api.post(f"{API}/runs/{run['id']}/cancel")
        again = api.post(f"{API}/runs/{run['id']}/cancel")
        assert first.status_code == 200 and first.json()["outcome"] == "cancelled"
        assert again.json()["outcome"] == "terminal"
        detail = api.get(f"{API}/runs/{run['id']}").json()
        assert detail["status"] == "cancelled"
        events = api.get(f"{API}/runs/{run['id']}/events").json()["items"]
        assert [e["type"] for e in events] == ["workflow.queued", "workflow.cancelled"]


def test_running_cancellation_and_sse_replay(migrated_database):
    settings = app_settings(migrated_database)
    app = create_app(settings, runner=slow_runner(0.4))
    with TestClient(app) as api:
        case = create_case(api)
        run = api.post(f"{API}/cases/{case['id']}/runs", json={"config": {}}).json()
        wait_for(api, run["id"], {"running"})
        time.sleep(0.3)
        cancel = api.post(f"{API}/runs/{run['id']}/cancel")
        assert cancel.status_code == 202
        assert cancel.json()["outcome"] in {"requested", "already_requested"}
        final = wait_for(api, run["id"], TERMINAL)
        assert final["status"] == "cancelled"
        events = api.get(
            f"{API}/runs/{run['id']}/events", params={"limit": 500}
        ).json()["items"]
        types = [e["type"] for e in events]
        assert "workflow.cancellation_requested" in types
        assert types[-1] == "workflow.cancelled"
        assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))

        # Replay from a sequence and from an event UUID; both resume after it.
        middle = events[len(events) // 2]
        for marker in (str(middle["sequence"]), middle["event_id"]):
            text = api.get(
                f"{API}/runs/{run['id']}/stream", headers={"Last-Event-ID": marker}
            ).text
            ids = [
                int(line[4:]) for line in text.splitlines() if line.startswith("id: ")
            ]
            assert ids == list(range(middle["sequence"] + 1, len(events) + 1))
            assert "event: end" in text


def test_rerun_then_delete_case_with_linked_runs(migrated_database):
    settings = app_settings(migrated_database)
    with TestClient(create_app(settings)) as api:
        case = create_case(api)
        first = api.post(f"{API}/cases/{case['id']}/runs", json={"config": {}}).json()
        wait_for(api, first["id"], TERMINAL)
        rerun = api.post(f"{API}/runs/{first['id']}/rerun", json={})
        assert rerun.status_code == 202
        assert rerun.json()["rerun_of"] == first["id"]
        wait_for(api, rerun.json()["id"], TERMINAL)

        assert api.post(f"{API}/cases/{case['id']}/archive").status_code == 200
        deleted = api.delete(
            f"{API}/cases/{case['id']}", params={"delete_runs": "true"}
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["deleted_runs"] == 2
        assert api.get(f"{API}/runs/{first['id']}").status_code == 404


def test_system_status_and_overview_against_postgres(migrated_database):
    settings = app_settings(migrated_database)
    with TestClient(create_app(settings)) as api:
        create_case(api)
        body = api.get(f"{API}/system/status").json()
        parts = {c["name"]: c for c in body["components"]}
        assert parts["database"]["status"] == "ok"
        assert parts["migrations"]["status"] == "ok"
        assert (
            parts["migrations"]["details"]["current"]
            == (parts["migrations"]["details"]["expected"])
        )
        assert parts["pgvector"]["status"] == "ok"
        # A fresh test database has no legislation: never "operational".
        assert parts["corpus"]["status"] == "unavailable"
        assert body["status"] == "degraded"
        overview = api.get(f"{API}/overview").json()
        assert overview["cases_by_status"]["active"] == 1
        assert settings.db_password.get_secret_value() not in json.dumps(body)
