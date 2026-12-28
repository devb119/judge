"""Capture read-only Demo Mode evaluation fixtures from the real API.

Requires a migrated PostgreSQL database in which the offline pilot experiment
(``data/benchmarks/experiments/pilot.json``) has been run and scored with the
evaluation CLI. Nothing is written to the database: every fixture is a GET
response (plus one comparability check, which only reads runs) from the
FastAPI application. Run from the repository root:

    python backend/scripts/capture_evaluation_fixtures.py [experiment_key]

The output is ``frontend/src/mocks/fixtures/evaluation.json``. Demo Mode
serves it read-only and labels it as a recording; it never schedules runs.
"""

import json
import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from judge_api.main import create_app  # noqa: E402
from judge_api.settings import Settings  # noqa: E402

API = "/api/v1/evaluation"
OUT = ROOT / "frontend" / "src" / "mocks" / "fixtures" / "evaluation.json"


def ok(response, *codes):
    if response.status_code not in (codes or (200,)):
        raise SystemExit(
            f"{response.request.url}: {response.status_code} {response.text}"
        )
    return response.json()


def main() -> None:
    key = sys.argv[1] if len(sys.argv) > 1 else "pilot-offline"
    settings = Settings(
        environment="test",
        llm_provider="mock",
        workflow_worker_id="evaluation-capture",
        evaluation_scheduler_enabled=False,
        app_commit=None,
    )
    with TestClient(create_app(settings)) as api:
        datasets = ok(api.get(f"{API}/datasets"))
        details = [
            ok(api.get(f"{API}/datasets/{d['dataset_id']}/{d['version']}"))
            for d in datasets
        ]
        conditions = ok(api.get(f"{API}/conditions"))
        page = ok(api.get(f"{API}/experiments", params={"limit": 200}))
        matches = [e for e in page["items"] if e["experiment_key"] == key]
        if not matches:
            raise SystemExit(f"experiment {key!r} not found; run the pilot first")
        summary = matches[0]
        eid = summary["id"]
        view = ok(api.get(f"{API}/experiments/{eid}"))
        observations = ok(api.get(f"{API}/experiments/{eid}/observations"))
        results = ok(api.get(f"{API}/experiments/{eid}/results"))
        agreement = ok(api.get(f"{API}/experiments/{eid}/annotations/agreement"))
        if results["score_set_id"] is None:
            raise SystemExit("the experiment has not been scored")
        run_ids = [o["run_id"] for o in observations if o["run_id"]]
        by_case: dict[str, list[dict]] = {}
        for o in observations:
            if o["run_id"]:
                by_case.setdefault(o["benchmark_case_id"], []).append(o)
        first = sorted(by_case)[0]
        pair = [o["run_id"] for o in by_case[first]][:2]
        comparability = ok(
            api.post(
                "/api/v1/evaluation/comparability",
                json={"run_ids": pair, "intended": ["profile"]},
            )
        )

    payload = {
        "captured_from": "connected backend (PostgreSQL), mock provider",
        "datasets": datasets,
        "dataset_details": details,
        "conditions": conditions,
        "experiments": [summary],
        "views": {eid: view},
        "observations": {eid: observations},
        "results": {eid: results},
        "agreement": {eid: agreement},
        "run_ids": run_ids,
        "comparability_example": comparability,
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    for pattern in (r"[A-Za-z]:\\\\", r"/home/", r"/Users/", r"(?i)api[_-]?key"):
        if re.search(pattern, text):
            raise SystemExit(f"capture contains a forbidden pattern ({pattern})")
    OUT.write_text(text + "\n", "utf-8", newline="\n")
    print(f"{OUT.name}: {len(text):,} bytes, experiment {key}")


if __name__ == "__main__":
    main()
