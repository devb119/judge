"""Datasets, conditions, plans, pricing, comparability and metrics.

The metric fixture is a hand-built report for benchmark case jb-024 whose
expected values are counted by hand in the comments, independently of the
implementation.
"""

import json
import shutil
from types import SimpleNamespace
from uuid import UUID

import pytest

from judge_api.evaluation.comparability import compare
from judge_api.evaluation.conditions import (
    CONDITIONS,
    BaseSettings,
    check_isolation,
    condition_config,
)
from judge_api.evaluation.datasets import (
    BENCHMARKS,
    DatasetError,
    dataset_fingerprint,
    freeze,
    load_dataset,
    summary,
    validate,
    workflow_input,
)
from judge_api.evaluation.metrics import ObservationData, behaviour, covers, score
from judge_api.evaluation.plan import idempotency_key, plan
from judge_api.evaluation.pricing import PriceTable, estimate
from judge_api.evaluation.spec import ExperimentSpec

DATASET = ("judge-dev", "1.0.0")


@pytest.fixture(scope="module")
def dataset():
    return load_dataset(*DATASET)


def copy_dataset(tmp_path):
    target = tmp_path / "judge-dev" / "1.0.0"
    shutil.copytree(BENCHMARKS / "judge-dev" / "1.0.0", target)
    return target


# Datasets ------------------------------------------------------------------


def test_development_dataset_is_structurally_valid(dataset):
    problems = validate(dataset)
    assert [p for p in problems if p.level == "error"] == []
    assert {p.code for p in problems} <= {"corpus_unchecked"}
    data = summary(dataset)
    assert data["cases"] == 30
    assert data["by_split"] == {"development": 12, "test": 9, "validation": 9}
    # Labels are drafts by the development assistant; none is expert-reviewed.
    assert data["expert_reviewed_cases"] == 0
    assert set(data["annotation_status"]) == {"draft"}


def test_workflow_input_contains_no_labels(dataset):
    for case in dataset.cases.values():
        text = json.dumps(workflow_input(case).model_dump(mode="json"))
        annotation = dataset.annotations[case.benchmark_case_id]
        for issue in annotation.expected_issues:
            assert issue.label not in text
            assert issue.id not in text
        for authority in annotation.relevant_authorities:
            assert authority.provision_path not in text
        assert "expected_issues" not in text and "abstention" not in text


def test_family_split_leak_and_label_leak_are_errors(tmp_path):
    root = copy_dataset(tmp_path)
    case_path = root / "cases" / "jb-002.json"
    case = json.loads(case_path.read_text(encoding="utf-8"))
    case["split"] = "test"  # jb-001 (same family) is development
    case_path.write_text(json.dumps(case), encoding="utf-8")
    annotation_path = root / "annotations" / "jb-006.json"
    annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
    dossier = json.loads((root / "cases" / "jb-006.json").read_text(encoding="utf-8"))[
        "dossier"
    ]
    annotation["expected_issues"][0]["label"] = dossier["evidence"][0]["excerpt"][:200]
    annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
    loaded = load_dataset("judge-dev", "1.0.0", base=tmp_path)
    codes = {p.code for p in validate(loaded) if p.level == "error"}
    assert "family_split_leak" in codes
    assert "label_leak" in codes
    # A dataset with validation errors is never frozen.
    with pytest.raises(DatasetError, match="validation errors"):
        freeze(loaded, "Should be refused.")
    assert not (tmp_path / "judge-dev" / "1.0.0" / "frozen.json").exists()


def test_frozen_dataset_detects_changes_and_refuses_refreeze(tmp_path):
    root = copy_dataset(tmp_path)
    loaded = load_dataset("judge-dev", "1.0.0", base=tmp_path)
    record = freeze(loaded, "Frozen for a test.")
    assert record.dataset_fingerprint == dataset_fingerprint(loaded)
    with pytest.raises(DatasetError):
        freeze(loaded, "Again.")
    path = root / "cases" / "jb-001.json"
    case = json.loads(path.read_text(encoding="utf-8"))
    case["title"] = case["title"] + " (edited)"
    path.write_text(json.dumps(case), encoding="utf-8")
    changed = load_dataset("judge-dev", "1.0.0", base=tmp_path)
    assert "frozen_changed" in {p.code for p in validate(changed)}


# Conditions and plans --------------------------------------------------------


def test_every_ablation_changes_exactly_one_factor():
    assert (
        check_isolation(
            list(CONDITIONS)[:3] + ["jc-no-rebuttal"], BaseSettings(), "natural"
        )
        == []
    )
    ids = [c for c in CONDITIONS if c != "jc-lexical"]
    assert check_isolation(ids, BaseSettings(), "natural") == []
    assert check_isolation(ids, BaseSettings(), "budget-controlled") == []
    # Lexical retrieval duplicates the lexical base: rejected, not counted twice.
    problems = check_isolation(
        ["judge-centric", "jc-lexical"], BaseSettings(), "natural"
    )
    assert problems and "does not isolate" in problems[0]
    assert (
        "needs its reference"
        in check_isolation(["jc-no-rebuttal"], BaseSettings(), "natural")[0]
    )


def test_conditions_never_disable_mandatory_checks():
    for condition in CONDITIONS.values():
        config = condition_config(condition, BaseSettings(), "natural")
        assert config.mode == "research" and config.research_authorised
        assert config.provider == "mock"
        # Only existing, validated settings vary; there is no hidden switch.
        assert set(config.model_dump()) == set(
            condition_config(
                CONDITIONS["judge-centric"], BaseSettings(), "natural"
            ).model_dump()
        )


def spec(**overrides) -> ExperimentSpec:
    data = {
        "experiment_id": "unit-plan",
        "name": "Unit plan",
        "research_question": "Engineering only.",
        "stage": "engineering-pilot",
        "dataset": {
            "dataset_id": "judge-dev",
            "version": "1.0.0",
            "split": "development",
            "cases": ["jb-001", "jb-006", "jb-021"],
        },
        "conditions": ["single-agent", "judge-centric"],
        "repetitions": 2,
        "total_budget": {"max_runs": 12},
    }
    data.update(overrides)
    return ExperimentSpec.model_validate(data)


def test_plan_is_deterministic_and_keys_are_unique(dataset):
    first = plan(spec(), dataset)
    assert first.problems == []
    assert len(first.observations) == 3 * 2 * 2
    assert plan(spec(), dataset).model_dump() == first.model_dump()
    other = plan(spec(seed=99), dataset)
    assert [o.observation_id for o in other.observations] != [
        o.observation_id for o in first.observations
    ]
    assert sorted(o.observation_id for o in other.observations) == sorted(
        o.observation_id for o in first.observations
    )
    keys = [o.idempotency_key for o in first.observations]
    assert len(set(keys)) == len(keys)
    assert keys[0] == idempotency_key("unit-plan", first.observations[0].observation_id)


def test_plan_reports_problems_instead_of_running(dataset):
    assert "allows 5" in plan(spec(total_budget={"max_runs": 5}), dataset).problems[0]
    wrong = plan(
        spec(
            dataset={
                "dataset_id": "judge-dev",
                "version": "1.0.0",
                "split": "development",
                "cases": ["jb-013"],
            }
        ),
        dataset,
    )
    assert any("outside the development split" in p for p in wrong.problems)
    strict = spec(annotation={"minimum_status": "expert-reviewed"})
    assert any(
        "below the required annotation status" in p
        for p in plan(strict, dataset).problems
    )


def test_specification_guards():
    with pytest.raises(ValueError, match="held-out test split"):
        spec(stage="confirmatory")
    with pytest.raises(ValueError, match="remote generation consent"):
        spec(base={"provider": "openai", "model": "authorised-model"})
    with pytest.raises(ValueError, match="relative path"):
        spec(output_directory="../outside")
    with pytest.raises(ValueError, match="Unknown conditions"):
        spec(conditions=["judge-centric", "winner-takes-all"])


def test_confirmatory_plan_requires_a_frozen_dataset(dataset):
    result = plan(
        spec(
            stage="confirmatory",
            dataset={
                "dataset_id": "judge-dev",
                "version": "1.0.0",
                "split": "test",
                "cases": ["jb-013"],
            },
        ),
        dataset,
    )
    assert any("frozen dataset" in p for p in result.problems)


def test_pricing_is_unknown_without_a_table_and_never_invented():
    assert estimate("mock", None, 10, 10, None).amount == 0.0
    unknown = estimate("openai", "m", 1_000_000, 1_000_000, None)
    assert unknown.basis == "unknown" and unknown.amount is None
    table = PriceTable(
        pricing_version="test-1",
        provider="openai",
        currency="AUD",
        effective_date="2026-12-01",
        source="Unit-test table; not a real price.",
        retrieved_on="2026-12-28",
        models={"m": {"input_per_million": 2.0, "output_per_million": 8.0}},
    )
    priced = estimate("openai", "m", 500_000, 250_000, table)
    assert priced.amount == pytest.approx(1.0 + 2.0)
    assert priced.currency == "AUD" and priced.basis == "estimated-from-pricing"
    assert estimate("openai", "other", 1, 1, table).basis == "unknown"


# Comparability ---------------------------------------------------------------


def run(config=None, **fields):
    base = {
        "id": "r",
        "dossier_fingerprint": "a" * 64,
        "revision_id": "rev-1",
        "config": {
            "profile": "judge-centric",
            "mode": "research",
            "provider": "mock",
            "policy": {"max_clarification_rounds": 2, "rebuttal_rounds": 1},
            "budgets": {"max_agent_executions": 24, "max_input_tokens": 400000},
            "context_budget_tokens": 10000,
            "assisted_verification": False,
        }
        | (config or {}),
        "manifest": {
            "agents": {"prompt_version": "2.0", "prompt_sha256": {"a.md": "x"}},
            "provider": {"name": "mock", "model": "mock-model"},
            "retrieval": {"mode": "lexical", "chunk_strategy": "s"},
            "corpus": {
                "versions": [
                    {"version_id": "v1", "official_id": "act", "parsed_sha256": "p"}
                ]
            },
            "application": {"version": "0.1", "commit": "c"},
        },
    }
    base.update(fields)
    return base


def test_runs_sharing_a_case_are_not_automatically_comparable():
    same = compare([run(id="a"), run(id="b")])
    assert same.verdict == "identical-configuration"
    profile = compare(
        [run(id="a"), run({"profile": "single-agent"}, id="b")], intended=["profile"]
    )
    assert profile.verdict == "differs-only-in-intended"
    confounded = compare(
        [
            run(id="a"),
            run({"profile": "single-agent", "context_budget_tokens": 4000}, id="b"),
        ],
        intended=["profile"],
    )
    assert confounded.verdict == "confounded"
    assert [
        d.dimension for d in confounded.differences if d.classification == "confounding"
    ] == ["context_budget"]
    other_dossier = compare([run(id="a"), run(id="b", dossier_fingerprint="b" * 64)])
    assert other_dossier.verdict == "not-comparable"
    corpus = run(id="b")
    corpus["manifest"]["corpus"]["versions"][0]["parsed_sha256"] = "changed"
    assert compare([run(id="a"), corpus]).verdict == "not-comparable"


def test_comparability_flags_demo_replays_and_unknown_dimensions():
    replay = run(id="b")
    replay["manifest"]["demo_replay"] = {"kind": "demo-replay"}
    result = compare([run(id="a"), replay])
    assert any("Demo replays are not independent" in n for n in result.notes)
    assert "embedding_space" in result.unknown


# Metrics: hand-built known-answer fixture -------------------------------------

V1 = {
    "version_id": str(UUID(int=1)),
    "official_id": "act-1899-009",
    "effective_from": "2026-12-14",
    "effective_to": None,
}
V2 = {
    "version_id": str(UUID(int=2)),
    "official_id": "act-1977-047",
    "effective_from": "2026-10-29",
    "effective_to": None,
}
S391 = "schedule:1/part:6/division:1/chapter:36/section:391"


def authority(status, version, path, section):
    return SimpleNamespace(
        status=status,
        version_id=UUID(version["version_id"]),
        provision_path=path,
        section_number=section,
        act_title="Act",
        effective_from=__import__("datetime").date.fromisoformat(
            version["effective_from"]
        ),
    )


def fixture_report():
    return SimpleNamespace(
        authorities=[
            authority("resolved", V1, S391 + "/subsection:1", "391"),
            authority("candidate", V2, "section:93", "93"),
            authority(
                "resolved",
                V1,
                "schedule:1/part:6/division:1/chapter:36/section:999Z",
                "999Z",
            ),
        ],
        citation_index=[
            SimpleNamespace(reference_status=s)
            for s in ("valid", "valid", "invalid", "unresolved")
        ],
        final_analysis=SimpleNamespace(
            status="verified-structure",
            output={
                "disposition": "review",
                "analysis": [{"text": "The book was offered for sale online."}],
            },
        ),
        limitations=[SimpleNamespace(severity="material")],
        metadata=SimpleNamespace(analysis_status="no-unresolved-issues-recorded"),
        unresolved_issues=[],
        disagreements=[],
        clarifications=[{"round": 1}, {"round": 1}, {"round": 2}],
        rebuttals=[object(), object()],
        verification_findings=[
            SimpleNamespace(status="invalid", severity="critical"),
            SimpleNamespace(status="advisory", severity="advisory"),
        ],
        simulated_finding=None,
    )


SUBMISSIONS = [
    {
        "kind": "initial",
        "facts": [
            {
                "evidence_ids": ["E-1601"],
                "contradicted_by": [],
                "classification": "documented",
                "reference_status": "valid",
            },
            {
                "evidence_ids": [],
                "contradicted_by": [],
                "classification": "allegation",
                "reference_status": "valid",
            },
        ],
        "legal_claims": [
            {
                "evidence_ids": ["E-9999"],
                "contradicted_by": [],
                "reference_status": "invalid",
            }
        ],
    },
    {
        "kind": "final",
        "facts": [
            {
                "evidence_ids": ["E-1602"],
                "contradicted_by": [],
                "classification": "testimony",
                "reference_status": "valid",
            }
        ],
        "legal_claims": [],
    },
    {
        "kind": "rebuttal",
        "facts": [],
        "legal_claims": [
            {"evidence_ids": [], "contradicted_by": [], "reference_status": "valid"}
        ],
    },
]


def test_metrics_known_answers(dataset):
    data = ObservationData(
        run={
            "status": "completed",
            "provider": "mock",
            "agent_executions": 11,
            "tool_calls": 4,
            "input_tokens": None,
            "output_tokens": None,
            "estimated_input_tokens": 1000,
            "estimated_output_tokens": 200,
            "estimated_cost_usd": 0.0,
            "usage": {"elapsed_seconds": 1.5},
            "manifest": {"corpus": {"versions": [V1, V2]}},
        },
        report=fixture_report(),
        submissions=SUBMISSIONS,
        case=dataset.cases["jb-024"],
        annotation=dataset.annotations["jb-024"],
    )
    row = score(data)
    r = row.ratios
    assert r["authority_resolution_rate"] == (2, 3)  # two of three resolved
    assert r["invalid_reference_rate"] == (1, 4)  # one invalid of four claims
    # V2 starts 2026-10-29 with no end date: it covers only its start date.
    assert r["wrong_version_rate"] == (1, 3)
    assert r["expected_authority_recall"] == (1, 1)  # s391 subsection, right version
    assert r["labelled_authority_precision"] == (1, 3)
    assert row.values["forbidden_authority_output"] is True  # "999Z" cited
    assert r["intermediate_evidence_id_validity"] == (1, 2)  # E-1601 yes, E-9999 no
    assert r["intermediate_unsourced_fact_rate"] == (1, 2)  # allegation without IDs
    assert r["final_evidence_id_validity"] == (1, 1)
    assert r["final_unsourced_fact_rate"] == (0, 1)
    assert r["initial_invalid_reference_rate"] == (1, 3)
    assert r["later_round_invalid_reference_rate"] == (0, 1)
    # IS-conversion matches ("sale" cue and the s391 anchor); IS-no-fabrication
    # has no cue in the Judge's text.
    assert r["issue_recall_automatic"] == (1, 2)
    assert row.values["issue_precision"] is None
    assert row.values["contradiction_disclosure"] is None  # no labelled contradictions
    assert "contradiction_disclosure" in row.missing
    assert row.values["behaviour"] == "qualified-analysis"  # material limitation
    assert row.values["inappropriate_abstention"] is False
    assert row.values["appropriate_abstention"] is None
    assert row.values["uncertainty_disclosed"] is True
    assert row.values["clarification_rounds"] == 2
    assert row.values["rebuttals"] == 2
    assert row.values["blocking_findings"] == 1
    assert row.values["challenge_case"] is True
    assert row.values["definitive_simulated_finding_with_unresolved_issues"] is False
    assert row.values["reported_input_tokens"] is None
    assert "reported_input_tokens" in row.missing


def test_failed_observation_has_missing_quality_not_zero(dataset):
    row = score(
        ObservationData(
            run={"status": "failed", "provider": "mock", "manifest": {}},
            report=None,
            submissions=[],
            case=dataset.cases["jb-001"],
            annotation=dataset.annotations["jb-001"],
        )
    )
    assert row.values["completed"] is False
    assert "invalid_reference_rate" not in row.values
    assert "quality" in row.missing
    never = score(ObservationData(None, None, [], dataset.cases["jb-001"], None))
    assert never.values["run_status"] == "not_run"


def test_behaviour_and_temporal_rule():
    report = fixture_report()
    report.limitations = []
    assert behaviour(report) == "full-analysis"
    report.final_analysis.status = "rejected"
    assert behaviour(report) == "abstain"
    assert behaviour(None) == "abstain"
    from datetime import date

    assert covers(V1, date(2026, 12, 14))
    assert not covers(V2, date(2026, 12, 14))
    assert covers({**V2, "effective_to": "2027-01-01"}, date(2026, 12, 14))
    assert covers(
        {**V2, "source_url": "https://x/view/html/inforce/2026-12-14/act"},
        date(2026, 12, 14),
    )


def test_manipulation_check_flags_an_ablation_without_workflow_effect():
    from judge_api.evaluation.analysis import manipulation_checks
    from judge_api.evaluation.spec import load_spec
    from judge_api.settings import REPOSITORY_ROOT

    spec = load_spec(
        REPOSITORY_ROOT / "data/benchmarks/experiments/ablation-smoke.json"
    )

    def row(condition, case, executions, rounds):
        return {
            "condition": condition,
            "benchmark_case_id": case,
            "excluded": False,
            "metrics": {
                "report_available": True,
                "agent_executions": executions,
                "clarification_rounds": rounds,
                "rebuttals": 2,
                "tool_calls": 10,
                "estimated_input_tokens": 1000,
            },
        }

    rows = []
    for case in ("jb-004", "jb-012"):
        rows += [
            row("judge-centric", case, 12, 2),
            row("jc-no-clarification", case, 9, 0),
            # Same facts as the reference: the cap never bound.
            row("jc-reduced-executions", case, 12, 2),
        ]
    checks = {c["condition"]: c for c in manipulation_checks(spec, rows)}
    assert checks["jc-no-clarification"]["effective"] is True
    assert checks["jc-no-clarification"]["cases_with_workflow_change"] == 2
    assert checks["jc-reduced-executions"]["effective"] is False
    assert "uninformative" in checks["jc-reduced-executions"]["note"]
    # An ablation with no paired observations is not assessable, not "effective".
    assert checks["jc-no-rebuttal"]["effective"] is None


def test_reduced_execution_ablation_binds_below_the_full_workflow():
    from judge_api.evaluation.conditions import CONDITIONS

    cap = CONDITIONS["jc-reduced-executions"].budgets["max_agent_executions"]
    # The full Judge-centric mock workflow uses 12 executions and the base
    # pipeline without deliberation 9 (offline pilot, 28 December 2026).
    assert 9 <= cap < 12
