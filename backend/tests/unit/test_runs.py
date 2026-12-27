"""Phase 7 durable workflow runs, background execution and recovery (offline).

Workflows run on the unchanged Phase 6 orchestrator with the deterministic
mock provider. Persistence uses the in-memory store test double; the
PostgreSQL store is covered by the integration suite.
"""

import asyncio
import json
import time
from uuid import UUID, uuid4

import pytest
from agent_support import SampleCorpus
from memory_store import MemoryStore
from phase7_support import (
    VERSION,
    client,
    dossier_json,
    events,
    new_case,
    settings,
    slow_runner,
    start,
    wait,
)

from judge_api.agents.runner import run_agent
from judge_api.agents.schemas import Dossier
from judge_api.cases.schemas import CaseCreate, RevisionCreate
from judge_api.orchestration.report import render_markdown
from judge_api.orchestration.schemas import FinalReport, WorkflowConfig
from judge_api.persistence.store import NewRun, Progress, Terminal
from judge_api.runs.config import CONFIG_VERSION, request_digest
from judge_api.runs.lifecycle import InvalidRunTransition, check_transition
from judge_api.runs.manager import WorkflowManager
from judge_api.runs.schemas import TERMINAL_STATUSES

API = "/api/v1"
SECRET = "sk-test-not-a-real-key-000000000000"


def test_run_is_queued_executed_and_persisted():
    with client(llm_openai_api_key=SECRET) as api:
        case = new_case(api, dossier_json("contradictory-witnesses"))
        response = start(api, case["id"])
        assert response.status_code == 202
        queued = response.json()
        assert queued["status"] in {"queued", "running"}
        assert response.headers["location"] == f"/api/v1/runs/{queued['id']}"
        assert queued["revision_id"] == case["current_revision_id"]
        assert (
            queued["dossier_fingerprint"]
            == case["current_revision"]["dossier_fingerprint"]
        )

        run = wait(api, queued["id"])
        assert run["status"] in {"completed", "completed_with_limitations"}
        assert run["started_at"] and run["finished_at"]
        assert run["agent_executions"] >= 10
        assert run["estimated_input_tokens"] > 0
        assert run["cost_basis"] == "offline-no-charge"
        assert run["report_available"] is True
        assert run["outcome"]["actual_providers"] == ["deterministic", "mock"]
        assert run["config"]["run_id"] == run["id"]

        agents = api.get(f"{API}/runs/{run['id']}/agents").json()
        assert len(agents) == run["agent_executions"]
        assert [a["ordinal"] for a in agents] == list(range(len(agents)))
        detail = api.get(f"{API}/runs/{run['id']}/agents/{agents[0]['id']}").json()
        assert detail["record"]["execution_id"] == agents[0]["id"]
        assert "checks" in detail["record"]

        subs = api.get(
            f"{API}/runs/{run['id']}/submissions", params={"limit": 100}
        ).json()
        assert subs["total"] == sum(1 for a in agents if a["submission_id"])
        assert {s["submission"]["dossier_fingerprint"] for s in subs["items"]} == {
            run["dossier_fingerprint"]
        }
        assert {s["execution_id"] for s in subs["items"]} <= {a["id"] for a in agents}
        defence = api.get(
            f"{API}/runs/{run['id']}/submissions",
            params={"role": "defence", "kind": "initial"},
        ).json()
        assert [s["role"] for s in defence["items"]] == ["defence"]

        trace = events(api, run["id"])
        assert [e["sequence"] for e in trace] == list(range(1, len(trace) + 1))
        assert trace[0]["type"] == "workflow.queued"
        assert trace[1]["type"] == "workflow.started"
        assert trace[-1]["type"] == "workflow.completed"
        assert len({e["event_id"] for e in trace}) == len(trace)
        assert run["last_sequence"] == len(trace)

        envelope = api.get(f"{API}/runs/{run['id']}/report").json()
        assert envelope["revision_id"] == run["revision_id"]
        assert envelope["dossier_fingerprint"] == run["dossier_fingerprint"]
        report = FinalReport.model_validate(envelope["report"])
        assert (
            report.metadata.run_id == run["id"]
            or str(report.metadata.run_id) == run["id"]
        )
        markdown = api.get(f"{API}/runs/{run['id']}/report.md")
        assert markdown.headers["content-type"].startswith("text/markdown")
        assert markdown.text == render_markdown(report)
        assert markdown.headers["x-report-sha256"] == envelope["markdown_sha256"]

        exported = api.get(f"{API}/runs/{run['id']}/events.jsonl")
        lines = [json.loads(line) for line in exported.text.splitlines()]
        assert lines == trace

        bundle = api.get(f"{API}/runs/{run['id']}/bundle")
        data = bundle.json()
        assert (
            data["manifest"]["case"]["dossier_fingerprint"]
            == run["dossier_fingerprint"]
        )
        assert data["manifest"]["agents"]["prompt_version"] == "2.0"
        assert data["manifest"]["retrieval"]["chunk_strategy"]
        assert data["manifest"]["reproducibility"]["generated_output"].startswith(
            "deterministic"
        )
        assert data["case_revision"]["id"] == run["revision_id"]
        assert len(data["agent_executions"]) == len(agents)
        assert data["final_report"]["report_sha256"] == envelope["report_sha256"]
        assert data["legal_authorities"]["linked_corpus_versions"]
        assert data["events"] == trace
        # Secrets never appear in persisted or exported records.
        for text in (bundle.text, json.dumps(run), exported.text):
            assert SECRET not in text


def test_manifest_records_corpus_and_prompt_provenance():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        run = start(api, case["id"], {"retrieval_mode": "hybrid"}).json()
        manifest = run["manifest"]
        assert manifest["corpus"]["versions"] == [VERSION]
        assert manifest["retrieval"]["mode"] == "hybrid"
        assert manifest["retrieval"]["embedding"]["remote_embedding_permitted"] is False
        assert set(manifest["agents"]["limits"]) == {
            "evidence",
            "legal-research",
            "prosecution",
            "defence",
            "judge",
            "verification",
        }
        assert all(len(h) == 64 for h in manifest["agents"]["prompt_sha256"].values())
        assert manifest["application"]["name"] == "judge-api"
        assert run["config_version"] == CONFIG_VERSION


def test_start_request_returns_before_agents_finish():
    with client(runner=slow_runner(0.3)) as api:
        case = new_case(api)
        response = start(api, case["id"])
        assert response.status_code == 202
        assert response.json()["status"] in {"queued", "running"}
        assert response.json()["finished_at"] is None
        wait(api, response.json()["id"])


def test_idempotency_and_duplicate_starts():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        key = {"Idempotency-Key": "start-1"}
        first = start(api, case["id"], headers=key)
        again = start(api, case["id"], headers=key)
        assert first.status_code == again.status_code == 202
        assert again.headers["idempotent-replayed"] == "true"
        assert again.json()["id"] == first.json()["id"]

        conflict = start(api, case["id"], {"profile": "independent"}, headers=key)
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"

        duplicate = start(api, case["id"])
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "duplicate_active_run"
        assert duplicate.json()["context"]["run_id"] == first.json()["id"]

        bad_key = start(api, case["id"], headers={"Idempotency-Key": "bad key!"})
        assert bad_key.status_code == 422
        assert api.get(f"{API}/runs").json()["total"] == 1


def test_queue_limit_is_enforced():
    with client(workflow_worker_enabled=False, workflow_max_queued_runs=1) as api:
        case = new_case(api)
        assert start(api, case["id"]).status_code == 202
        full = start(api, case["id"], {"profile": "independent"})
        assert full.status_code == 429
        assert full.headers["retry-after"]


def test_queued_run_cancellation_is_idempotent():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        run = start(api, case["id"]).json()
        cancelled = api.post(f"{API}/runs/{run['id']}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["outcome"] == "cancelled"
        detail = cancelled.json()["run"]
        assert detail["status"] == "cancelled"
        assert detail["cancel_requested_at"] and detail["finished_at"]
        assert detail["started_at"] is None

        repeat = api.post(f"{API}/runs/{run['id']}/cancel")
        assert repeat.json()["outcome"] == "terminal"
        assert repeat.json()["run"]["status"] == "cancelled"
        assert [e["type"] for e in events(api, run["id"])] == [
            "workflow.queued",
            "workflow.cancelled",
        ]
        assert api.get(f"{API}/runs/{run['id']}/report").status_code == 404


def test_running_run_cancellation_preserves_partial_records():
    with client(runner=slow_runner(0.15)) as api:
        case = new_case(api)
        run = start(api, case["id"]).json()
        wait(api, run["id"], {"running"})
        # Let at least one agent finish so partial records exist.
        for _ in range(200):
            if api.get(f"{API}/runs/{run['id']}/agents").json():
                break
            time.sleep(0.02)
        response = api.post(f"{API}/runs/{run['id']}/cancel")
        assert response.status_code == 202
        assert response.json()["outcome"] in {"requested", "already_requested"}
        assert "charges" in response.json()["note"]
        again = api.post(f"{API}/runs/{run['id']}/cancel")
        assert again.json()["outcome"] in {"already_requested", "terminal"}

        final = wait(api, run["id"])
        assert final["status"] == "cancelled"
        assert final["cancel_acknowledged_at"] is not None
        assert final["outcome"]["cancellation"] == "cancelled"
        assert final["agent_executions"] >= 1
        types = [e["type"] for e in events(api, run["id"])]
        assert "workflow.cancellation_requested" in types
        assert types[-1] == "workflow.cancelled"
        assert api.get(f"{API}/runs/{run['id']}/agents").json()
        # A partial report is preserved for inspection.
        assert api.get(f"{API}/runs/{run['id']}/report").status_code == 200


def test_failed_agent_run_is_partial_and_visible():
    async def runner(role, args, settings, **options):
        if role == "defence":
            raise RuntimeError("scripted provider defect")
        return await run_agent(role, args, settings, **options)

    with client(runner=runner) as api:
        case = new_case(api)
        run = wait(api, start(api, case["id"]).json()["id"])
        assert run["status"] == "partial"
        assert run["error_code"]
        agents = api.get(f"{API}/runs/{run['id']}/agents").json()
        defence = [a for a in agents if a["role"] == "defence"]
        assert defence and defence[0]["status"] == "failed"
        assert defence[0]["usage_basis"] == "unknown"


def test_budget_exhaustion_is_persisted():
    with client() as api:
        case = new_case(api)
        config = {"budgets": {"max_agent_executions": 1}}
        run = wait(api, start(api, case["id"], config).json()["id"])
        assert run["status"] == "budget_exhausted"
        assert run["termination_reason"] == "max_agent_executions"


def test_server_budget_caps():
    with client(workflow_worker_enabled=False, workflow_max_agent_executions=10) as api:
        case = new_case(api)
        over = start(api, case["id"], {"budgets": {"max_agent_executions": 30}})
        assert over.status_code == 422
        defaults = start(api, case["id"]).json()
        assert defaults["config"]["budgets"]["max_agent_executions"] == 10


@pytest.mark.parametrize(
    ("overrides", "config", "status"),
    [
        ({}, {"provider": "openai", "consent_remote_generation": True}, 403),
        (
            {"workflow_allow_remote_generation": True, "llm_openai_api_key": SECRET},
            {"provider": "openai", "consent_remote_generation": True},
            401,
        ),
        (
            {
                "workflow_allow_remote_generation": True,
                "llm_openai_api_key": SECRET,
                "execution_token": "x" * 30,
            },
            {"provider": "openai"},
            403,
        ),
        ({}, {"consent_remote_embedding": True}, 403),
        (
            {"workflow_allow_research_mode": False},
            {"mode": "research", "research_authorised": True},
            403,
        ),
        ({}, {"mode": "research"}, 422),
    ],
)
def test_execution_permissions(overrides, config, status):
    with client(workflow_worker_enabled=False, **overrides) as api:
        case = new_case(api)
        response = start(api, case["id"], config)
        assert response.status_code == status, response.text
        assert api.get(f"{API}/runs").json()["total"] == 0


def test_remote_generation_needs_every_safeguard_and_makes_no_request():
    token = "x" * 30
    with client(
        workflow_worker_enabled=False,
        workflow_allow_remote_generation=True,
        llm_openai_api_key=SECRET,
        execution_token=token,
    ) as api:
        case = new_case(api)
        response = start(
            api,
            case["id"],
            {"provider": "openai", "consent_remote_generation": True},
            headers={"X-Judge-Execution-Token": token},
        )
        # Queued only: the worker is disabled, so no paid request is made.
        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        assert SECRET not in response.text
        api.post(f"{API}/runs/{response.json()['id']}/cancel")


def test_real_cases_are_limited_to_local_single_agent_assistance():
    with client() as api:
        dossier = dossier_json() | {"kind": "real", "public_research": False}
        case = new_case(api, dossier, research_use="restricted")
        adversarial = start(api, case["id"])
        assert adversarial.status_code == 403
        research = start(
            api,
            case["id"],
            {
                "profile": "single-agent",
                "mode": "research",
                "research_authorised": True,
            },
        )
        assert research.status_code == 403
        remote = start(
            api,
            case["id"],
            {
                "profile": "single-agent",
                "provider": "openai",
                "consent_remote_generation": True,
            },
        )
        assert remote.status_code == 403
        run = wait(
            api, start(api, case["id"], {"profile": "single-agent"}).json()["id"]
        )
        report = api.get(f"{API}/runs/{run['id']}/report").json()["report"]
        assert report["simulated_finding"] is None
        assert report["metadata"]["mode"] == "assistance"


def test_benchmark_research_needs_server_authorisation():
    dossier = dossier_json() | {
        "kind": "offline-benchmark",
        "public_research": False,
        "benchmark_authorised": True,
    }
    research = {"mode": "research", "research_authorised": True}
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api, dossier, research_use="authorised-benchmark")
        assert start(api, case["id"], research).status_code == 403
    with client(
        workflow_worker_enabled=False, workflow_allow_benchmark_research=True
    ) as api:
        case = new_case(api, dossier, research_use="authorised-benchmark")
        assert start(api, case["id"], research).status_code == 202


def test_archived_cases_and_active_runs():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        run = start(api, case["id"]).json()
        blocked = api.post(f"{API}/cases/{case['id']}/archive")
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "active_runs"
        api.post(f"{API}/runs/{run['id']}/cancel")
        assert api.post(f"{API}/cases/{case['id']}/archive").status_code == 200
        assert start(api, case["id"]).status_code == 409


def test_rerun_isolation_after_case_edit():
    with client() as api:
        case = new_case(api)
        first = wait(api, start(api, case["id"]).json()["id"])
        report = api.get(f"{API}/runs/{first['id']}/report").json()
        before = api.get(f"{API}/runs/{first['id']}").json()

        dossier = dossier_json() | {"legal_questions": ["What must be proved?"]}
        revision = api.post(
            f"{API}/cases/{case['id']}/revisions",
            json={"dossier": dossier, "base_revision_id": case["current_revision_id"]},
        ).json()["revision"]

        same = wait(
            api, api.post(f"{API}/runs/{first['id']}/rerun", json={}).json()["id"]
        )
        assert same["id"] != first["id"]
        assert same["rerun_of"] == first["id"]
        assert same["revision_id"] == first["revision_id"]

        current = api.post(
            f"{API}/runs/{first['id']}/rerun", json={"use_current_revision": True}
        ).json()
        current = wait(api, current["id"])
        assert current["revision_id"] == revision["id"]
        assert current["dossier_fingerprint"] == revision["dossier_fingerprint"]

        # The historical run and its exact report are unchanged.
        assert api.get(f"{API}/runs/{first['id']}").json() == before
        assert api.get(f"{API}/runs/{first['id']}/report").json() == report
        listed = api.get(f"{API}/cases/{case['id']}/runs").json()
        assert listed["total"] == 3


def test_rerun_requires_a_finished_run():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        run = start(api, case["id"]).json()
        assert api.post(f"{API}/runs/{run['id']}/rerun", json={}).status_code == 409


def test_run_filters_and_cross_run_identifiers():
    with client() as api:
        first_case = new_case(api)
        second_case = new_case(api, title="Second")
        one = wait(api, start(api, first_case["id"]).json()["id"])
        two = wait(
            api, start(api, second_case["id"], {"profile": "independent"}).json()["id"]
        )

        by_case = api.get(f"{API}/runs", params={"case_id": first_case["id"]}).json()
        assert [r["id"] for r in by_case["items"]] == [one["id"]]
        by_profile = api.get(f"{API}/runs", params={"profile": "independent"}).json()
        assert [r["id"] for r in by_profile["items"]] == [two["id"]]
        assert "config" not in by_profile["items"][0]
        assert api.get(f"{API}/runs", params={"status": "bogus"}).status_code == 422

        agent = api.get(f"{API}/runs/{one['id']}/agents").json()[0]
        assert (
            api.get(f"{API}/runs/{two['id']}/agents/{agent['id']}").status_code == 404
        )
        other_revision = second_case["current_revision_id"]
        response = api.post(
            f"{API}/cases/{first_case['id']}/runs",
            json={"revision_id": other_revision},
        )
        assert response.status_code == 404


def test_capability_endpoints_expose_no_secrets():
    with client(
        workflow_worker_enabled=False,
        llm_openai_api_key=SECRET,
        execution_token="y" * 30,
    ) as api:
        profiles = api.get(f"{API}/config/workflow-profiles").json()
        assert {p["name"] for p in profiles} == {
            "single-agent",
            "independent",
            "judge-centric",
        }
        providers = api.get(f"{API}/config/providers").json()
        openai = next(p for p in providers if p["name"] == "openai")
        assert openai["configured"] is True and openai["enabled"] is False
        capabilities = api.get(f"{API}/config/capabilities")
        assert capabilities.json()["access"]["execution_token_configured"] is True
        assert "three Queensland Acts" in capabilities.json()["corpus_note"]
        for response in (capabilities,):
            assert SECRET not in response.text and "y" * 30 not in response.text


def test_lifecycle_transitions():
    check_transition("queued", "running")
    check_transition("running", "cancellation_requested")
    check_transition("cancellation_requested", "completed")
    for terminal in TERMINAL_STATUSES:
        with pytest.raises(InvalidRunTransition):
            check_transition(terminal, "running")
    with pytest.raises(InvalidRunTransition):
        check_transition("queued", "completed")


# Worker-level tests against the store directly


async def seeded(store: MemoryStore, *, config: WorkflowConfig | None = None):
    dossier = Dossier.model_validate(dossier_json())
    case = await store.create_case(
        CaseCreate(
            title="Worker",
            research_use="public-research",
            initial_revision=RevisionCreate(dossier=dossier),
        )
    )
    return case


async def queue(store: MemoryStore, case, config: WorkflowConfig | None = None):
    config = config or WorkflowConfig()
    run, _ = await store.create_run(
        NewRun(
            id=uuid4(),
            case_id=case.id,
            revision_id=case.current_revision_id,
            rerun_of=None,
            config=config,
            config_version=CONFIG_VERSION,
            prompt_version="2.0",
            manifest={"retrieval": {"mode": "lexical"}},
            request_digest=request_digest(case.current_revision_id, config),
            idempotency_key=None,
            max_queued=20,
        )
    )
    return run


async def until(predicate, timeout=20.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if await predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not reached")


def test_concurrent_claims_never_share_a_run():
    store = MemoryStore()

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        claims = await asyncio.gather(
            store.claim_next("worker-a", 5), store.claim_next("worker-b", 5)
        )
        return run, claims

    run, claims = asyncio.run(scenario())
    owners = [c for c in claims if c is not None]
    assert len(owners) == 1 and owners[0].id == run.id


def test_restart_recovery_marks_stale_runs_interrupted_without_repeating():
    store = MemoryStore()
    calls = []

    async def counting(role, args, settings, **options):
        calls.append(role)
        return await run_agent(role, args, settings, **options)

    async def scenario():
        case = await seeded(store)
        stale = await queue(store, case)
        # A previous process claimed the run, saved partial work and died.
        claim = await store.claim_next("dead-worker", 0.2)
        await store.save_progress(
            claim.id,
            "dead-worker",
            Progress(stage="independent_research"),
            0.2,
        )
        waiting = await queue(store, case, WorkflowConfig(profile="independent"))
        store.expire_lease(stale.id)
        manager = WorkflowManager(
            store, settings(), corpus_factory=SampleCorpus, runner=counting
        )
        await manager.start()
        try:
            await until(lambda: _status(store, waiting.id, TERMINAL_STATUSES))
            await until(lambda: _status(store, stale.id, {"interrupted"}))
        finally:
            await manager.stop()
        return stale, waiting

    stale, waiting = asyncio.run(scenario())
    interrupted = store.t.runs[stale.id]
    assert interrupted["status"] == "interrupted"
    assert interrupted["termination_reason"] == "worker_lost"
    assert interrupted["claims"] == 1  # never claimed again
    assert interrupted["stage"] == "independent_research"
    last = store.t.events[stale.id][interrupted["last_sequence"]]
    assert last.type == "workflow.interrupted"
    assert last.data["repeated"] is False
    # The queued run survived the restart and executed exactly once.
    assert store.t.runs[waiting.id]["status"] in TERMINAL_STATUSES
    assert calls.count("judge") >= 1


async def _status(store, run_id, statuses):
    return store.t.runs[run_id]["status"] in statuses


def test_shutdown_interrupts_active_runs_and_keeps_partial_state():
    store = MemoryStore()
    with client(store, runner=slow_runner(0.2)) as api:
        case = new_case(api)
        run = start(api, case["id"]).json()
        wait(api, run["id"], {"running"})
        for _ in range(200):
            if store.t.executions[UUID(run["id"])]:
                break
            time.sleep(0.02)
    # Leaving the client context ran the shutdown policy.
    row = store.t.runs[UUID(run["id"])]
    assert row["status"] == "interrupted"
    assert row["termination_reason"] == "application_shutdown"
    assert row["outcome"]["interruption"] == "application_shutdown"
    trace = sorted(store.t.events[row["id"]].values(), key=lambda e: e.sequence)
    assert trace[-1].type == "workflow.interrupted"
    assert store.t.executions[row["id"]]


def test_lost_lease_stops_the_worker_without_overwriting():
    store = MemoryStore()

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        manager = WorkflowManager(
            store,
            settings(workflow_lease_seconds=0.6),
            corpus_factory=SampleCorpus,
            runner=slow_runner(0.1),
        )
        await manager.start()
        try:
            await until(lambda: _status(store, run.id, {"running"}))
            await asyncio.sleep(0.15)
            # Another process decides this worker is gone.
            store.expire_lease(run.id)
            await store.recover_stale()
            await until(lambda: _idle(manager))
        finally:
            await manager.stop()
        return run

    run = asyncio.run(scenario())
    row = store.t.runs[run.id]
    assert row["status"] == "interrupted"
    assert row["termination_reason"] == "worker_lost"
    assert run.id not in store.t.reports


async def _idle(manager):
    return not manager.active


def test_event_and_record_writes_are_idempotent():
    store = MemoryStore()

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        claim = await store.claim_next("w", 5)
        from judge_api.runs.lifecycle import control_event

        event = control_event(run.id, 2, "workflow.started", "pending", {})
        for _ in range(2):
            control = await store.save_progress(
                claim.id, "w", Progress(events=[event]), 5
            )
            assert control.owned
        events, _ = await store.list_events(run.id, 0, 100)
        foreign = await store.save_progress(claim.id, "intruder", Progress(), 5)
        return events, foreign

    events, foreign = asyncio.run(scenario())
    assert [e.sequence for e in events] == [1, 2]
    assert foreign.owned is False


def test_persistence_errors_stop_the_run_and_close_it():
    store = MemoryStore()
    original = store.save_progress
    calls = {"n": 0}

    async def failing(run_id, worker_id, progress, lease_seconds):
        calls["n"] += 1
        if calls["n"] >= 3:
            raise ValueError("unexpected write defect")
        return await original(run_id, worker_id, progress, lease_seconds)

    store.save_progress = failing

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        manager = WorkflowManager(
            store, settings(), corpus_factory=SampleCorpus, runner=slow_runner(0.05)
        )
        await manager.start()
        try:
            await until(lambda: _status(store, run.id, TERMINAL_STATUSES))
        finally:
            await manager.stop()
        return run

    run = asyncio.run(scenario())
    row = store.t.runs[run.id]
    assert row["status"] == "failed"
    assert row["error_code"] == "persistence_error"
    sequences = sorted(store.t.events[run.id])
    assert sequences == list(range(1, len(sequences) + 1))
    assert store.t.events[run.id][sequences[-1]].type == "workflow.failed"


def test_case_changes_during_start_are_detected():
    store = MemoryStore()

    async def scenario():
        case = await seeded(store)
        new = NewRun(
            id=uuid4(),
            case_id=case.id,
            revision_id=case.current_revision_id,
            rerun_of=None,
            config=WorkflowConfig(),
            config_version=CONFIG_VERSION,
            prompt_version="2.0",
            manifest={"retrieval": {"mode": "lexical"}},
            request_digest="a" * 64,
            idempotency_key=None,
            max_queued=5,
            expected_classification="fictional",
            expected_research_use="local-research",
        )
        await store.create_run(new)

    with pytest.raises(Exception, match="changed"):
        asyncio.run(scenario())


def test_completion_racing_a_cancellation_request_keeps_its_status():
    store = MemoryStore()

    async def scenario():
        case = await seeded(store)
        run = await queue(store, case)
        claim = await store.claim_next("w", 5)
        _, outcome = await store.request_cancel(run.id)
        saved = await store.finish_run(
            claim.id,
            "w",
            Progress(),
            Terminal("completed", "no_further_clarification", None, None, {}),
        )
        _, repeat = await store.request_cancel(run.id)
        return run, outcome, saved, repeat

    run, outcome, saved, repeat = asyncio.run(scenario())
    row = store.t.runs[run.id]
    assert outcome == "requested" and saved and repeat == "terminal"
    assert row["status"] == "completed"
    assert row["outcome"]["cancellation"] == "completed_before_acknowledgement"
