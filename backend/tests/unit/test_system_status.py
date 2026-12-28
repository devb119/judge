"""Component status and dashboard counts without a database."""

import time

import pytest
from phase7_support import client, new_case, start, wait

from judge_api import system

API = "/api/v1"


def components(body: dict) -> dict[str, dict]:
    return {c["name"]: c for c in body["components"]}


def test_status_reports_each_component_when_the_database_is_down():
    password = "super-secret-db-password-123"
    with client(
        workflow_worker_enabled=False,
        db_port=9,
        db_password=password,
        llm_openai_api_key="sk-test-not-a-real-key-000000",
    ) as api:
        response = api.get(f"{API}/system/status")
        assert response.status_code == 200
        body = response.json()
        parts = components(body)
        assert body["status"] == "unavailable"
        assert parts["api"]["status"] == "ok"
        assert parts["database"]["status"] == "unavailable"
        for name in ("migrations", "pgvector", "corpus", "retrieval"):
            assert parts[name]["status"] == "unknown"
        assert parts["worker"]["status"] == "disabled"
        assert parts["generation"]["details"]["openai_configured"] is True
        assert parts["generation"]["details"]["openai_enabled"] is False
        assert parts["embedding"]["status"] == "disabled"
        for secret in (password, "sk-test", "127.0.0.1", ":9"):
            assert secret not in response.text


def test_worker_status_distinguishes_disabled_execution():
    with client(workflow_execution_enabled=False, db_port=9) as api:
        worker = components(api.get(f"{API}/system/status").json())["worker"]
        assert worker["status"] == "disabled"
        assert "execution is disabled" in worker["summary"]


def test_running_worker_reports_polling_state():
    with client(db_port=9) as api:
        wait_until = 50
        for _ in range(wait_until):
            worker = components(api.get(f"{API}/system/status").json())["worker"]
            if worker["status"] == "ok":
                break
            time.sleep(0.05)
        assert worker["status"] == "ok"
        assert worker["details"]["active_runs"] == 0
        assert worker["details"]["last_poll_at"]


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ({}, "operational"),
        ({"worker": "disabled"}, "degraded"),
        ({"corpus": "unavailable"}, "degraded"),
        ({"retrieval": "degraded"}, "degraded"),
        ({"migrations": "unavailable"}, "unavailable"),
        ({"database": "unavailable"}, "unavailable"),
        ({"generation": "disabled", "embedding": "disabled"}, "operational"),
    ],
)
def test_overall_status_never_claims_operational_with_missing_parts(states, expected):
    names = (
        "api database migrations pgvector worker corpus retrieval generation embedding"
    ).split()
    parts = [
        system.component(name, states.get(name, "ok"), "summary") for name in names
    ]
    assert system.overall(parts) == expected


def test_overview_counts_cover_all_records_not_one_page():
    with client() as api:
        cases = [new_case(api, title=f"Matter {n}") for n in range(3)]
        api.post(f"{API}/cases/{cases[0]['id']}/archive")
        run = start(api, cases[1]["id"]).json()
        wait(api, run["id"])
        body = api.get(f"{API}/overview").json()
        assert body["cases_by_status"] == {"active": 2, "archived": 1}
        assert body["cases_by_classification"]["fictional"] == 3
        finished = sum(
            body["runs_by_status"][s]
            for s in ("completed", "completed_with_limitations", "partial")
        )
        assert finished == 1
        assert body["reports"] == 1
        assert set(body["runs_by_status"]) >= {"queued", "running", "interrupted"}


def test_provider_status_separates_configuration_permission_and_verification(
    monkeypatch,
):
    # Any provider request from the status endpoint would be a defect.
    def forbidden(*args, **kwargs):
        raise AssertionError("status checks must not call providers")

    monkeypatch.setattr("openai.AsyncOpenAI", forbidden, raising=False)
    with client(
        db_port=9,
        llm_openai_api_key="sk-test-not-a-real-key-000000",
        workflow_allow_remote_generation=True,
        rag_provider="openai",
        rag_openai_api_key="sk-test-not-a-real-key-111111",
    ) as api:
        parts = components(api.get(f"{API}/system/status").json())
        generation = parts["generation"]["details"]
        assert generation["credentials_available"] is True
        assert generation["remote_permitted"] is True
        assert generation["execution_token_configured"] is False
        assert generation["remote_ready"] is False  # no token, no model
        assert generation["live_verified"] is False
        assert "execution token" in parts["generation"]["summary"]
        embedding = parts["embedding"]
        assert embedding["status"] == "unknown"  # database down: index unknown
        assert embedding["details"]["credentials_available"] is True
        assert embedding["details"]["remote_permitted"] is False
        assert embedding["details"]["compatible_index"] is None
        assert embedding["details"]["index_coverage_complete"] is False
        assert embedding["details"]["live_verified"] is False


def test_embedding_status_uses_index_coverage():
    request = type("R", (), {})()
    request.app = type("A", (), {})()
    request.app.state = type("S", (), {})()
    request.app.state.settings = system_settings(rag_provider="mock")
    full = system.component(
        "retrieval",
        "ok",
        "",
        chunks=10,
        pending_embeddings=0,
        built_versions=3,
        corpus_versions=3,
    )
    partial = system.component(
        "retrieval",
        "ok",
        "",
        chunks=10,
        pending_embeddings=4,
        built_versions=3,
        corpus_versions=3,
    )
    ok = system.provider_status(request, full)[1]
    assert ok.status == "ok" and ok.details["index_coverage_complete"] is True
    assert "not evidence of semantic relevance" in ok.summary
    gap = system.provider_status(request, partial)[1]
    assert gap.status == "degraded" and gap.details["compatible_index"] is False


def system_settings(**overrides):
    from phase7_support import settings

    return settings(**overrides)
