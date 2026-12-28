"""Experiment scheduling, scoring, exports, annotation and API behaviour.

These tests execute genuine workflow runs with the mock provider through the
in-memory test doubles (``MemoryStore`` and ``MemoryEvaluationStore``). They
are not database tests; the PostgreSQL suite covers the real store.
"""

import csv
import hashlib
import io
import json
import time
import zipfile

import pytest
from phase7_support import client, settings, slow_runner

from judge_api.evaluation.analysis import analyse
from judge_api.evaluation.annotation import (
    RUBRIC,
    AnnotationError,
    agreement,
    blinded_package,
    parse_ratings,
)
from judge_api.evaluation.datasets import load_dataset
from judge_api.evaluation.exports import write_bundle
from judge_api.evaluation.plan import plan
from judge_api.evaluation.scheduler import ExperimentRefused, ExperimentScheduler
from judge_api.evaluation.scoring import score_experiment
from judge_api.evaluation.service import Prepared, create
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.evaluation.store import AnnotationRow
from judge_api.runs.queue import queue_run

CORPUS = "c" * 64
TERMINAL = {"completed", "cancelled", "budget_exhausted", "halted"}


def make_spec(**overrides) -> ExperimentSpec:
    data = {
        "experiment_id": "unit-experiment",
        "name": "Unit experiment",
        "research_question": "Engineering only.",
        "stage": "engineering-pilot",
        "dataset": {
            "dataset_id": "judge-dev",
            "version": "1.0.0",
            "split": "development",
            "cases": ["jb-001", "jb-006"],
        },
        "conditions": ["single-agent", "judge-centric"],
        "concurrency": 2,
        "total_budget": {"max_runs": 10},
    }
    data.update(overrides)
    return ExperimentSpec.model_validate(data)


def setup(api, spec: ExperimentSpec, corpus=CORPUS):
    dataset = load_dataset("judge-dev", "1.0.0")
    result = plan(spec, dataset)
    assert result.problems == []
    prepared = Prepared(spec, dataset, result, {"limitations": ["test"]}, CORPUS, [])
    experiment, created = api.portal.call(create, prepared, api.evaluation)
    assert created

    async def fingerprint():
        return corpus

    scheduler = ExperimentScheduler(
        api.store,
        api.evaluation,
        api.app_ref.state.settings,
        corpus_fingerprint=fingerprint,
        wake=api.app_ref.state.manager.wake,
    )
    return experiment, scheduler, dataset


def drive(api, scheduler, experiment_id, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = api.portal.call(scheduler.tick, experiment_id)
        if result.status in TERMINAL:
            return result
        time.sleep(0.05)
    raise AssertionError("The experiment did not finish.")


def observations(api, experiment_id):
    return api.portal.call(api.evaluation.list_observations, experiment_id)


def unit_settings(**overrides):
    return {"evaluation_scheduler_enabled": False, **overrides}


def test_full_lifecycle_links_every_observation_to_one_run(tmp_path):
    with client(**unit_settings()) as api:
        experiment, scheduler, dataset = setup(api, make_spec())
        api.portal.call(scheduler.start, experiment.id)
        assert drive(api, scheduler, experiment.id).status == "completed"
        rows = observations(api, experiment.id)
        assert len(rows) == 4
        run_ids = [o.run_id for o in rows]
        assert None not in run_ids and len(set(run_ids)) == 4
        assert len(api.store.t.runs) == 4
        assert {o.status for o in rows} <= {"completed", "completed_with_limitations"}
        # Resuming a finished experiment queues nothing.
        api.portal.call(scheduler.tick, experiment.id)
        assert len(api.store.t.runs) == 4
        # Runs keep the planned configuration and the server's permission path.
        for o in rows:
            run = api.store.t.runs[o.run_id]
            assert run["config"]["profile"] == o.config["profile"]
            assert run["mode"] == "research"
            assert run["idempotency_key"] == o.idempotency_key

        record = api.portal.call(
            score_experiment, api.store, api.evaluation, experiment.id, dataset
        )
        assert len(record.rows) == 4
        spec = make_spec()
        result = analyse(spec, record.rows)
        assert result["evidence_label"] == "engineering-validation"
        assert result["accounting"]["planned"] == 4
        detail = api.portal.call(api.evaluation.get_experiment, experiment.id)
        digests = write_bundle(
            tmp_path,
            experiment=detail.model_dump(mode="json"),
            observations=[o.model_dump(mode="json") for o in rows],
            score_set=record.model_dump(mode="json"),
            analysis=result,
            annotations=[],
        )
        for name, digest in digests.items():
            assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == digest
        lines = list(
            csv.DictReader(io.StringIO((tmp_path / "observations.csv").read_text()))
        )
        assert len(lines) == 4
        assert "ENGINEERING VALIDATION ONLY" in (tmp_path / "summary.md").read_text()
        manifest = json.loads((tmp_path / "manifest.json").read_text())
        assert manifest["specification"]["experiment_id"] == "unit-experiment"
        text = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.*"))
        assert "api_key" not in text.lower()


def test_resume_after_crash_reuses_the_queued_run():
    with client(**unit_settings()) as api:
        experiment, scheduler, dataset = setup(api, make_spec())
        api.portal.call(scheduler.start, experiment.id)
        first = observations(api, experiment.id)[0]
        case_id, revision_id = api.portal.call(
            scheduler.benchmark_case, dataset, first.benchmark_case_id
        )
        from judge_api.orchestration.schemas import WorkflowConfig

        # The process "crashed" after queueing but before linking the run.
        orphan, created = api.portal.call(
            lambda: queue_run(
                api.store,
                api.app_ref.state.settings,
                case_id=case_id,
                revision_id=revision_id,
                config=WorkflowConfig.model_validate(first.config),
                idempotency_key=first.idempotency_key,
                token_verified=False,
            )
        )
        assert created
        drive(api, scheduler, experiment.id)
        rows = observations(api, experiment.id)
        assert rows[0].run_id == orphan.id
        assert len(api.store.t.runs) == len(rows) == 4


def test_cancellation_keeps_every_observation():
    with client(runner=slow_runner(0.3), **unit_settings()) as api:
        experiment, scheduler, _ = setup(api, make_spec(concurrency=1))
        api.portal.call(scheduler.start, experiment.id)
        api.portal.call(scheduler.tick, experiment.id)
        api.portal.call(api.evaluation.request_cancel, experiment.id)
        result = drive(api, scheduler, experiment.id)
        assert result.status == "cancelled"
        rows = observations(api, experiment.id)
        assert len(rows) == 4
        assert sum(o.status == "not_run" for o in rows) == 3
        assert all("cancelled" in o.status_note for o in rows if o.status == "not_run")
        assert len(api.store.t.runs) == 1


def test_global_token_budget_stops_scheduling_conservatively():
    # Each run may use up to its 400,000-token cap. With concurrency 2 the
    # second run would not fit beside the first (in flight, counted at its
    # cap), so it waits. After the first finishes, its actual usage plus
    # another cap exceeds 400,001, so scheduling stops.
    spec = make_spec(
        concurrency=2,
        total_budget={"max_runs": 10, "max_input_tokens": 400_001},
    )
    with client(runner=slow_runner(0.2), **unit_settings()) as api:
        experiment, scheduler, _ = setup(api, spec)
        api.portal.call(scheduler.start, experiment.id)
        first = api.portal.call(scheduler.tick, experiment.id)
        assert len(first.queued) == 1
        assert "Waiting for runs in flight" in first.note
        result = drive(api, scheduler, experiment.id)
        assert result.status == "budget_exhausted"
        rows = observations(api, experiment.id)
        assert len([o for o in rows if o.run_id]) == 1
        assert len(rows) == 4
        assert all("input-token budget" in o.status_note for o in rows if not o.run_id)


def test_corpus_or_dataset_change_halts_the_experiment():
    with client(**unit_settings()) as api:
        experiment, scheduler, dataset = setup(api, make_spec(), corpus="d" * 64)
        api.portal.call(scheduler.start, experiment.id)
        result = drive(api, scheduler, experiment.id)
        assert result.status == "halted" and "corpus changed" in result.note
        assert all(o.status == "not_run" for o in observations(api, experiment.id))
        assert api.store.t.runs == {}
    with client(**unit_settings()) as api:
        experiment, scheduler, dataset = setup(api, make_spec())
        changed = load_dataset("judge-dev", "1.0.0")
        changed.cases["jb-001"] = changed.cases["jb-001"].model_copy(
            update={"title": "Edited after creation"}
        )
        scheduler.datasets["judge-dev@1.0.0"] = changed
        api.portal.call(scheduler.start, experiment.id)
        assert "dataset changed" in drive(api, scheduler, experiment.id).note


def test_failed_runs_are_retained_and_scored():
    async def broken(role, args, settings, **options):
        raise RuntimeError("simulated provider failure")

    with client(runner=broken, **unit_settings()) as api:
        experiment, scheduler, dataset = setup(
            api, make_spec(conditions=["single-agent"])
        )
        api.portal.call(scheduler.start, experiment.id)
        drive(api, scheduler, experiment.id)
        rows = observations(api, experiment.id)
        assert all(o.run_id for o in rows)
        assert all(o.status not in {"completed"} for o in rows)
        record = api.portal.call(
            score_experiment, api.store, api.evaluation, experiment.id, dataset
        )
        assert len(record.rows) == len(rows)
        assert all(r["metrics"]["completed"] is False for r in record.rows)


def test_paid_experiment_requires_confirmation():
    spec = make_spec(
        base={
            "provider": "openai",
            "model": "authorised-model",
            "consent_remote_generation": True,
        }
    )
    with client(**unit_settings()) as api:
        experiment, scheduler, _ = setup(api, spec)
        assert experiment.paid
        with pytest.raises(ExperimentRefused, match="Confirm"):
            api.portal.call(scheduler.start, experiment.id)
        response = api.post(
            f"/api/v1/evaluation/experiments/{experiment.id}/start", json={}
        )
        assert response.status_code == 403
        assert api.store.t.runs == {}


def test_exclusions_need_reasons_and_are_reported():
    with client(**unit_settings()) as api:
        experiment, scheduler, dataset = setup(api, make_spec())
        api.portal.call(scheduler.start, experiment.id)
        drive(api, scheduler, experiment.id)
        target = observations(api, experiment.id)[0]
        url = (
            f"/api/v1/evaluation/experiments/{experiment.id}/observations/"
            f"{target.id}/exclusion"
        )
        assert (
            api.post(url, json={"reason": "short", "decided_by": "rt"}).status_code
            == 422
        )
        body = {
            "reason": "Run used a superseded fixture.",
            "decided_by": "research-team",
        }
        assert api.post(url, json=body).status_code == 200
        assert api.post(url, json=body).status_code == 409
        record = api.portal.call(
            score_experiment, api.store, api.evaluation, experiment.id, dataset
        )
        result = analyse(make_spec(), record.rows)
        assert result["accounting"]["planned"] == 4
        assert result["accounting"]["excluded"][0]["reason"] == body["reason"]
        included = sum(s["observations"] for s in result["conditions"].values())
        assert included == 3


def test_api_lists_datasets_without_labels_and_checks_comparability():
    with client(**unit_settings()) as api:
        datasets = api.get("/api/v1/evaluation/datasets").json()
        assert datasets[0]["dataset_id"] == "judge-dev"
        detail = api.get("/api/v1/evaluation/datasets/judge-dev/1.0.0")
        assert detail.status_code == 200
        text = detail.text
        assert "expected_issues" not in text and "provision_path" not in text
        assert len(detail.json()["case_list"]) == 30
        assert api.get("/api/v1/evaluation/datasets/nope/1.0.0").status_code == 404
        catalogue = api.get("/api/v1/evaluation/conditions").json()
        assert "no-adversarial-parties" in catalogue["not_implemented"]
        experiment, scheduler, _ = setup(api, make_spec())
        api.portal.call(scheduler.start, experiment.id)
        drive(api, scheduler, experiment.id)
        rows = observations(api, experiment.id)
        same_case = [o.run_id for o in rows if o.benchmark_case_id == "jb-001"]
        response = api.post(
            "/api/v1/evaluation/comparability",
            json={"run_ids": [str(r) for r in same_case], "intended": ["profile"]},
        )
        assert response.status_code == 200
        verdict = response.json()
        # Different profiles also change budgets: confounded unless intended.
        assert verdict["verdict"] in {"differs-only-in-intended", "confounded"}
        assert any(d["dimension"] == "profile" for d in verdict["differences"])
        bad = api.post(
            "/api/v1/evaluation/comparability",
            json={"run_ids": [str(r) for r in same_case], "intended": ["winner"]},
        )
        assert bad.status_code == 422
        page = api.get("/api/v1/evaluation/experiments").json()
        assert page["total"] == 1
        view = api.get(f"/api/v1/evaluation/experiments/{experiment.id}").json()
        assert view["usage"]["runs"] == 4
        results = api.get(f"/api/v1/evaluation/experiments/{experiment.id}/results")
        assert results.json()["analysis"] is None
        scored = api.post(f"/api/v1/evaluation/experiments/{experiment.id}/score")
        assert scored.status_code == 201
        assert scored.json()["analysis"]["accounting"]["planned"] == 4
        export = api.get(f"/api/v1/evaluation/experiments/{experiment.id}/export")
        assert export.headers["content-type"] == "application/zip"
        names = zipfile.ZipFile(io.BytesIO(export.content)).namelist()
        assert {"manifest.json", "observations.csv", "SHA256SUMS"} <= set(names)


def test_blinded_annotation_package_and_agreement(tmp_path):
    items = [
        {
            "observation_key": f"c{i}:judge-centric:r1",
            "condition": "judge-centric",
            "markdown": f"Report {i}",
        }
        for i in range(3)
    ]
    key = blinded_package(
        "exp", items, reviewers=["rev-a", "rev-b"], seed=1, directory=tmp_path
    )
    sheet = (tmp_path / "ratings_rev-a.csv").read_text()
    assert "judge-centric" not in sheet
    assert "judge-centric" not in "".join(
        p.read_text() for p in (tmp_path / "reports").iterdir()
    )
    header = "item_key," + ",".join(RUBRIC) + ",comment\n"
    codes = list(key)

    def sheet_for(scores):
        return header + "".join(
            f"{code}," + ",".join(str(s) for s in row) + ",\n"
            for code, row in zip(codes, scores, strict=True)
        )

    a = parse_ratings(
        sheet_for([[5] * 10, [3] * 10, ["NA"] + [1] * 9]),
        reviewer_id="rev-a",
        batch_id="b1",
        synthetic=True,
        key=key,
    )
    b = parse_ratings(
        sheet_for([[5] * 10, [3] * 10, [1] * 10]),
        reviewer_id="rev-b",
        batch_id="b1",
        synthetic=True,
        key=key,
    )
    assert a[2].scores["factual_grounding"] is None  # NA is missing, never zero
    result = agreement(a + b)
    assert result["human"]["reviewers"] == 0
    dims = result["synthetic"]["dimensions"]
    assert dims["clarity"]["krippendorff_alpha_ordinal"] == pytest.approx(1.0)
    assert dims["factual_grounding"]["paired_items"] == 2
    with pytest.raises(AnnotationError, match="1-5 or NA"):
        parse_ratings(
            sheet_for([[6] * 10, [3] * 10, [3] * 10]),
            reviewer_id="r",
            batch_id="b",
            synthetic=True,
            key=key,
        )
    with pytest.raises(AnnotationError, match="unknown item"):
        parse_ratings(
            header + "R-unknown," + ",".join(["3"] * 10) + ",\n",
            reviewer_id="r",
            batch_id="b",
            synthetic=True,
            key=key,
        )


def test_synthetic_and_human_annotations_are_exported_separately(tmp_path):
    rows = [
        AnnotationRow(
            batch_id="b",
            rubric_version="rubric-1.0",
            reviewer_id="rev-a",
            synthetic=True,
            unit="report",
            item_key="R-1",
            scores={"clarity": 3},
        ).model_dump(),
        AnnotationRow(
            batch_id="b",
            rubric_version="rubric-1.0",
            reviewer_id="rev-b",
            synthetic=False,
            unit="report",
            item_key="R-1",
            scores={"clarity": 4},
        ).model_dump(),
    ]
    experiment = {
        "experiment_key": "x",
        "spec": {},
        "manifest": {},
    }
    write_bundle(
        tmp_path,
        experiment=experiment,
        observations=[],
        score_set=None,
        analysis=None,
        annotations=rows,
    )
    assert "rev-a" in (tmp_path / "annotations_SYNTHETIC.csv").read_text()
    assert "rev-a" not in (tmp_path / "annotations_human.csv").read_text()


def test_settings_default_keeps_scheduler_opt_in_per_experiment():
    # The background scheduler only advances experiments someone started.
    assert settings().evaluation_scheduler_enabled is True


def test_case_used_by_an_experiment_cannot_be_deleted():
    with client(**unit_settings(cases_allow_deletion=True)) as api:
        experiment, scheduler, _ = setup(api, make_spec())
        api.portal.call(scheduler.start, experiment.id)
        drive(api, scheduler, experiment.id)
        run_id = observations(api, experiment.id)[0].run_id
        case_id = api.store.t.runs[run_id]["case_id"]
        assert api.post(f"/api/v1/cases/{case_id}/archive").status_code == 200
        response = api.delete(
            f"/api/v1/cases/{case_id}", params={"delete_runs": "true"}
        )
        assert response.status_code == 409
        assert response.json()["code"] == "evaluation_record"
        assert run_id in api.store.t.runs
