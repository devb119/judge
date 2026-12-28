"""Capture Demo Mode fixtures from the real API.

Requires a migrated PostgreSQL database with the legislation corpus ingested
and chunks built (see README). Every fixture is a genuine response from the
FastAPI application running the deterministic mock provider against the
local corpus; nothing is written by hand. Run from the repository root:

    python backend/scripts/capture_demo_fixtures.py

The captured cases are deleted from the database afterwards, so Demo Mode
records and connected records stay separate. The output is written to
``frontend/src/mocks/fixtures/``.
"""

import asyncio
import json
import re
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from judge_api.agents.runner import run_agent  # noqa: E402
from judge_api.llm.base import ProviderError  # noqa: E402
from judge_api.main import create_app  # noqa: E402
from judge_api.settings import Settings  # noqa: E402

API = "/api/v1"
OUT = ROOT / "frontend" / "src" / "mocks" / "fixtures"
SAMPLES = ROOT / "data" / "case_samples"
TERMINAL = {
    "completed",
    "completed_with_limitations",
    "partial",
    "failed",
    "cancelled",
    "budget_exhausted",
    "interrupted",
}
SEARCHES = [
    ("stealing", None),
    ("common assault", None),
    ("competency of witnesses", None),
    ("summons", None),
]
LOOKUPS = [
    {"act": "Criminal Code Act 1899", "section": "391", "schedule": "1"},
    {"act": "Criminal Code Act 1899", "section": "335", "schedule": "1"},
    {"act": "Evidence Act 1977", "section": "9"},
    {"act": "Justices Act 1886", "section": "52"},
]


def settings(**overrides) -> Settings:
    return Settings(
        environment="test",
        llm_provider="mock",
        workflow_worker_id="demo-capture",
        workflow_poll_seconds=0.05,
        workflow_flush_seconds=0.02,
        cases_allow_deletion=True,
        app_commit=None,
        **overrides,
    )


class TimeoutProvider:
    """Fails the way a slow remote provider does, for the failure scenario."""

    name = "mock"

    async def generate(self, request, execute):
        raise ProviderError(
            "timeout", "Scripted provider timeout for the demo.", retryable=True
        )


def defence_times_out(role, kind, attempt):
    return TimeoutProvider() if role == "defence" and kind == "initial" else None


def slow_runner(delay: float):
    async def runner(role, args, settings, **options):
        await asyncio.sleep(delay)
        return await run_agent(role, args, settings, **options)

    return runner


def ok(response, *codes):
    if response.status_code not in (codes or (200,)):
        raise SystemExit(
            f"{response.request.url}: {response.status_code} {response.text}"
        )
    return response


def sample(name: str) -> dict:
    path = SAMPLES / name if name == "example.json" else SAMPLES / "scenarios" / name
    return json.loads(path.read_text("utf-8"))


def wait(api, run_id, statuses=TERMINAL, seconds=120) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = ok(api.get(f"{API}/runs/{run_id}")).json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise SystemExit(f"run {run_id} did not finish")


def create_case(api, title, description, dossier, summary):
    return ok(
        api.post(
            f"{API}/cases",
            json={
                "title": title,
                "description": description,
                "research_use": "public-research",
                "initial_revision": {"dossier": dossier, "summary": summary},
            },
        ),
        201,
    ).json()


def capture_run(api, run_id) -> dict:
    detail = ok(api.get(f"{API}/runs/{run_id}")).json()
    summaries = ok(api.get(f"{API}/runs/{run_id}/agents")).json()
    agents = [
        ok(api.get(f"{API}/runs/{run_id}/agents/{a['id']}")).json() for a in summaries
    ]
    submissions = ok(
        api.get(f"{API}/runs/{run_id}/submissions", params={"limit": 500})
    ).json()["items"]
    events = ok(api.get(f"{API}/runs/{run_id}/events", params={"limit": 500})).json()
    assert not events["has_more"]
    record = {
        "detail": detail,
        "agents": agents,
        "submissions": submissions,
        "events": events["items"],
        "report": None,
        "markdown": None,
        "markdown_sha256": None,
        "bundle": ok(api.get(f"{API}/runs/{run_id}/bundle")).json(),
    }
    if detail["report_available"]:
        record["report"] = ok(api.get(f"{API}/runs/{run_id}/report")).json()
        markdown = ok(api.get(f"{API}/runs/{run_id}/report.md"))
        record["markdown"] = markdown.text
        record["markdown_sha256"] = markdown.headers["X-Report-SHA256"]
    return record


def capture_case(api, case_id) -> dict:
    case = ok(api.get(f"{API}/cases/{case_id}")).json()
    summaries = ok(api.get(f"{API}/cases/{case_id}/revisions")).json()
    revisions, evidence = [], {}
    for summary in summaries:
        rid = summary["id"]
        revisions.append(ok(api.get(f"{API}/cases/{case_id}/revisions/{rid}")).json())
        evidence[rid] = ok(
            api.get(f"{API}/cases/{case_id}/revisions/{rid}/evidence")
        ).json()
    return {"case": case, "revisions": revisions, "evidence": evidence}


def scenario_runs(api) -> tuple[list[str], list[str]]:
    cases, runs = [], []

    # 1. The README example: run, edit through a new revision, rerun.
    example = sample("example.json")
    case = create_case(
        api,
        "Riverside exhibition model",
        "Fictional dispute about a display model taken from an exhibition.",
        example,
        "Imported from data/case_samples/example.json",
    )
    cases.append(case["id"])
    first = ok(
        api.post(
            f"{API}/cases/{case['id']}/runs",
            json={"config": {"profile": "judge-centric"}},
            headers={"Idempotency-Key": "demo-riverside-1"},
        ),
        202,
    ).json()
    wait(api, first["id"])
    runs.append(first["id"])
    edited = json.loads(json.dumps(example))
    edited["evidence"].append(
        {
            "id": "E-003",
            "kind": "document",
            "label": "Fictional loan note",
            "source": "Invented handwritten note found at the exhibition desk",
            "excerpt": "Borrowed the river model for photographs, back by five.",
        }
    )
    edited["disputed_claims"][0]["supporting"].append("E-003")
    ok(
        api.post(
            f"{API}/cases/{case['id']}/revisions",
            json={
                "dossier": edited,
                "base_revision_id": case["current_revision_id"],
                "summary": "Added the loan note found at the exhibition desk.",
                "evidence_metadata": {
                    "E-003": {
                        "source_date": "2026-11-02",
                        "provenance": {"collected_by": "Fictional organiser"},
                    }
                },
            },
        ),
        201,
    )
    rerun = ok(
        api.post(
            f"{API}/runs/{first['id']}/rerun", json={"use_current_revision": True}
        ),
        202,
    ).json()
    wait(api, rerun["id"])
    runs.append(rerun["id"])

    # 2. Contradictory witnesses, full judge-centric workflow.
    case = create_case(
        api,
        "Lantern festival witnesses",
        "Fictional scenario with contradictory witness accounts.",
        sample("contradictory-witnesses.json"),
        "Imported from the contradictory-witnesses scenario",
    )
    cases.append(case["id"])
    run = ok(api.post(f"{API}/cases/{case['id']}/runs", json={"config": {}}), 202)
    runs.append(wait(api, run.json()["id"])["id"])

    # 3. Straightforward scenario, independent profile.
    case = create_case(
        api,
        "Community garden tools",
        "Fictional straightforward scenario.",
        sample("straightforward.json"),
        "Imported from the straightforward scenario",
    )
    cases.append(case["id"])
    run = ok(
        api.post(
            f"{API}/cases/{case['id']}/runs",
            json={"config": {"profile": "independent"}},
        ),
        202,
    )
    runs.append(wait(api, run.json()["id"])["id"])

    # 4. Missing evidence, single-agent baseline.
    case = create_case(
        api,
        "Missing receipt",
        "Fictional scenario with missing evidence.",
        sample("missing-evidence.json"),
        "Imported from the missing-evidence scenario",
    )
    cases.append(case["id"])
    run = ok(
        api.post(
            f"{API}/cases/{case['id']}/runs",
            json={"config": {"profile": "single-agent"}},
        ),
        202,
    )
    runs.append(wait(api, run.json()["id"])["id"])

    # 7. Research mode on an eligible public fictional case.
    case_id = cases[2]
    run = ok(
        api.post(
            f"{API}/cases/{case_id}/runs",
            json={
                "config": {
                    "profile": "judge-centric",
                    "mode": "research",
                    "research_authorised": True,
                }
            },
        ),
        202,
    )
    runs.append(wait(api, run.json()["id"])["id"])
    return cases, runs


def failure_runs(api) -> tuple[list[str], list[str]]:
    case = create_case(
        api,
        "Borrowed bicycle exception",
        "Fictional scenario raising a possible legal exception. The Defence "
        "agent's provider times out in this recorded run.",
        sample("legal-exception.json"),
        "Imported from the legal-exception scenario",
    )
    run = ok(api.post(f"{API}/cases/{case['id']}/runs", json={"config": {}}), 202)
    return [case["id"]], [wait(api, run.json()["id"])["id"]]


def cancelled_runs(api) -> tuple[list[str], list[str]]:
    case = create_case(
        api,
        "Market stall offence outside the corpus",
        "Fictional scenario citing legislation outside the corpus. This recorded "
        "run was cancelled while running.",
        sample("outside-corpus.json"),
        "Imported from the outside-corpus scenario",
    )
    run = ok(api.post(f"{API}/cases/{case['id']}/runs", json={"config": {}}), 202)
    run_id = run.json()["id"]
    wait(api, run_id, {"running"})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        agents = ok(api.get(f"{API}/runs/{run_id}/agents")).json()
        if len(agents) >= 3:
            break
        time.sleep(0.05)
    ok(api.post(f"{API}/runs/{run_id}/cancel"), 202)
    return [case["id"]], [wait(api, run_id)["id"]]


def legislation(api) -> dict:
    documents = ok(api.get(f"{API}/legislation", params={"limit": 50})).json()
    versions, provisions = {}, {}
    for document in documents["items"]:
        page = ok(api.get(f"{API}/legislation/{document['id']}/versions")).json()
        versions[document["id"]] = page
        for version in page["items"]:
            provisions[version["id"]] = ok(
                api.get(
                    f"{API}/legislation/{document['id']}/versions/"
                    f"{version['id']}/provisions",
                    params={"limit": 60},
                )
            ).json()
    searches = []
    for query, as_of in SEARCHES:
        body = {"query": query, "mode": "lexical", "top_k": 5}
        if as_of:
            body["as_of_date"] = as_of
        searches.append(
            {
                "request": body,
                "response": ok(api.post(f"{API}/retrieval/search", json=body)).json(),
            }
        )
    lookups = []
    for body in LOOKUPS:
        lookups.append(
            {
                "request": body,
                "response": ok(api.post(f"{API}/retrieval/lookup", json=body)).json(),
            }
        )
    return {
        "documents": documents,
        "versions": versions,
        "provisions": provisions,
        "retrieval_status": ok(api.get(f"{API}/retrieval/status")).json(),
        "searches": searches,
        "lookups": lookups,
    }


def main() -> None:
    captured_cases, captured_runs = {}, {}
    created: list[tuple[TestClient, str]] = []

    def collect(api, case_ids, run_ids):
        for case_id in case_ids:
            captured_cases[case_id] = capture_case(api, case_id)
        for run_id in run_ids:
            captured_runs[run_id] = capture_run(api, run_id)

    with TestClient(create_app(settings())) as api:
        cases, runs = scenario_runs(api)
        collect(api, cases, runs)
        config = {
            "profiles": ok(api.get(f"{API}/config/workflow-profiles")).json(),
            "providers": ok(api.get(f"{API}/config/providers")).json(),
            "capabilities": ok(api.get(f"{API}/config/capabilities")).json(),
            "info": ok(api.get(f"{API}/info")).json(),
            "system_status": ok(api.get(f"{API}/system/status")).json(),
        }
        library = legislation(api)
        created += [(api, c) for c in cases]
    with TestClient(create_app(settings(), provider_factory=defence_times_out)) as api:
        cases, runs = failure_runs(api)
        collect(api, cases, runs)
    with TestClient(create_app(settings(), runner=slow_runner(0.3))) as api:
        cases, runs = cancelled_runs(api)
        collect(api, cases, runs)

    samples = {"example.json": sample("example.json")}
    for path in sorted((SAMPLES / "scenarios").glob("*.json")):
        samples[path.name] = json.loads(path.read_text("utf-8"))

    OUT.mkdir(parents=True, exist_ok=True)
    payloads = {
        "config.json": config,
        "cases.json": list(captured_cases.values()),
        "runs.json": list(captured_runs.values()),
        "legislation.json": library,
        "samples.json": samples,
    }
    for name, payload in payloads.items():
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        for pattern in (r"[A-Za-z]:\\\\", r"/home/", r"/Users/"):
            if re.search(pattern, text):
                raise SystemExit(f"{name} contains a local path ({pattern})")
        (OUT / name).write_text(text + "\n", "utf-8", newline="\n")
        print(f"{name}: {len(text):,} bytes")

    # Keep demo records out of the connected database.
    with TestClient(create_app(settings())) as api:
        for case_id in captured_cases:
            api.post(f"{API}/cases/{case_id}/archive")
            ok(api.delete(f"{API}/cases/{case_id}", params={"delete_runs": "true"}))
    print(f"captured {len(captured_cases)} cases and {len(captured_runs)} runs")


if __name__ == "__main__":
    main()
