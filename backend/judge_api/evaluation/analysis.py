"""Aggregate a score set into an analysis with full observation accounting.

Rules:

* Every planned observation is accounted for: completed, failed, not run,
  interrupted or excluded. Exclusions need a recorded reason.
* Failed observations count as failures in completion metrics. Quality
  metrics are missing for them; a case missing a value for either condition
  leaves that comparison and is listed, never dropped silently.
* Comparisons are paired by case, with repetitions averaged first.
* The primary metric family is Holm-corrected; secondary metrics are not
  and are labelled exploratory.
* The evidence label says what the numbers can support: engineering
  validation (mock provider), exploratory (pilot) or confirmatory.
"""

from collections import defaultdict
from dataclasses import asdict

from judge_api.evaluation.conditions import CONDITIONS
from judge_api.evaluation.schemas import STATUS_ORDER
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.evaluation.statistics import describe, holm, paired

ANALYSIS_VERSION = "analysis-1.1"
# Pre-specified in docs/EXPERIMENTAL_PROTOCOL.md. Direction: +1 higher is
# better, -1 lower is better.
PRIMARY = {
    "invalid_reference_rate": -1,
    "issue_recall_automatic": 1,
    "completed": 1,
    "uncertainty_disclosed": 1,
}
SECONDARY = {
    "authority_resolution_rate": 1,
    "wrong_version_rate": -1,
    "expected_authority_recall": 1,
    "labelled_authority_precision": 1,
    "intermediate_evidence_id_validity": 1,
    "final_evidence_id_validity": 1,
    "intermediate_unsourced_fact_rate": -1,
    "final_unsourced_fact_rate": -1,
    "contradiction_disclosure": 1,
    "initial_invalid_reference_rate": -1,
    "later_round_invalid_reference_rate": -1,
    "inappropriate_abstention": -1,
    "appropriate_abstention": 1,
    "unwarranted_qualification": -1,
    "forbidden_authority_output": -1,
    "definitive_simulated_finding_with_unresolved_issues": -1,
}
EFFICIENCY = (
    "agent_executions",
    "tool_calls",
    "estimated_input_tokens",
    "estimated_output_tokens",
    "reported_input_tokens",
    "reported_output_tokens",
    "elapsed_seconds",
    "estimated_cost_usd",
)
BINARY = {
    "completed",
    "uncertainty_disclosed",
    "inappropriate_abstention",
    "appropriate_abstention",
    "unwarranted_qualification",
    "forbidden_authority_output",
    "definitive_simulated_finding_with_unresolved_issues",
}


def numeric(value) -> float | None:
    if value is None or isinstance(value, str):
        return None
    return float(value)


# Workflow facts an ablation is expected to change. If none of them differs
# from the reference on any paired case, the manipulation had no observable
# effect and its comparison says nothing about the factor.
WORKFLOW_FACTS = (
    "agent_executions",
    "clarification_rounds",
    "rebuttals",
    "tool_calls",
    "estimated_input_tokens",
    "reported_input_tokens",
    "blocking_findings",
)


def manipulation_checks(spec: ExperimentSpec, rows: list[dict]) -> list[dict]:
    """For each ablation whose reference is in the experiment, whether the
    manipulated factor changed the recorded workflow on any paired case."""
    included = [
        r for r in rows if not r["excluded"] and r["metrics"].get("report_available")
    ]
    facts: dict[tuple[str, str], list[tuple]] = defaultdict(list)
    for row in included:
        facts[(row["condition"], row["benchmark_case_id"])].append(
            tuple(row["metrics"].get(k) for k in WORKFLOW_FACTS)
        )
    checks = []
    for cid in spec.conditions:
        condition = CONDITIONS[cid]
        if condition.kind != "ablation" or condition.reference not in spec.conditions:
            continue
        cases = sorted(
            {c for (cond, c) in facts if cond == cid}
            & {c for (cond, c) in facts if cond == condition.reference}
        )
        changed = [
            c
            for c in cases
            if sorted(facts[(cid, c)], key=repr)
            != sorted(facts[(condition.reference, c)], key=repr)
        ]
        checks.append(
            {
                "condition": cid,
                "reference": condition.reference,
                "factor": condition.factor,
                "paired_cases": len(cases),
                "cases_with_workflow_change": len(changed),
                "effective": bool(changed) if cases else None,
                "note": None
                if changed or not cases
                else "The ablation did not change any recorded workflow fact "
                "(executions, rounds, rebuttals, tool calls, tokens, blocking "
                "findings) on any paired case. Its comparison is uninformative "
                "about the factor.",
            }
        )
    return checks


def comparisons_for(spec: ExperimentSpec) -> list[tuple[str, str]]:
    """Pre-specified pairs (a, b); differences are reported as b - a."""
    chosen = set(spec.conditions)
    pairs = [
        (a, b)
        for a, b in (
            ("single-agent", "judge-centric"),
            ("independent", "judge-centric"),
            ("single-agent", "independent"),
        )
        if a in chosen and b in chosen
    ]
    for cid in spec.conditions:
        condition = CONDITIONS[cid]
        if condition.kind == "ablation" and condition.reference in chosen:
            pairs.append((condition.reference, cid))
    return pairs


def evidence_label(spec: ExperimentSpec, rows: list[dict]) -> tuple[str, list[str]]:
    reasons = []
    providers = {r["provider"] for r in rows if r["provider"]}
    if providers <= {"mock"}:
        return "engineering-validation", [
            "All runs used the deterministic mock provider. The results validate "
            "the pipeline and say nothing about legal reasoning quality."
        ]
    if spec.stage != "confirmatory":
        return "exploratory", [f"The experiment stage is {spec.stage}."]
    statuses = {r["annotation_status"] for r in rows if r["annotation_status"]}
    if (
        not statuses
        or min(STATUS_ORDER[s] for s in statuses) < STATUS_ORDER["expert-reviewed"]
    ):
        reasons.append("Some labels are not expert-reviewed.")
    if reasons:
        return "confirmatory-requirements-not-met", reasons
    return "confirmatory", []


def analyse(spec: ExperimentSpec, rows: list[dict], *, seed: int | None = None) -> dict:
    seed = spec.seed if seed is None else seed
    included = [r for r in rows if not r["excluded"]]
    accounting = {
        "planned": len(rows),
        "excluded": [
            {
                "observation_key": r["observation_key"],
                "reason": r["exclusion_reason"],
            }
            for r in rows
            if r["excluded"]
        ],
        "by_status": dict(
            sorted(
                defaultdict(int, _count(r["observation_status"] for r in rows)).items()
            )
        ),
        "not_run": [
            {"observation_key": r["observation_key"], "note": r["status_note"]}
            for r in rows
            if r["observation_status"] == "not_run"
        ],
        "without_report": [
            r["observation_key"]
            for r in included
            if not r["metrics"].get("report_available")
        ],
    }
    by_condition: dict[str, list[dict]] = defaultdict(list)
    for row in included:
        by_condition[row["condition"]].append(row)
    metrics = list(PRIMARY) + list(SECONDARY) + list(EFFICIENCY)
    summaries = {}
    for condition in spec.conditions:
        cells = by_condition.get(condition, [])
        summary = {"observations": len(cells), "metrics": {}}
        for metric in metrics:
            values = [numeric(r["metrics"].get(metric)) for r in cells]
            stats = asdict(describe(values))
            stats["missing"] = sum(v is None for v in values)
            ratios = [r["ratios"][metric] for r in cells if metric in r["ratios"]]
            if ratios:
                num = sum(n for n, _ in ratios)
                den = sum(d for _, d in ratios)
                stats["pooled"] = {
                    "numerator": num,
                    "denominator": den,
                    "value": None if den == 0 else num / den,
                }
            summary["metrics"][metric] = stats
        summaries[condition] = summary
    families = {r["benchmark_case_id"]: r["family"] for r in rows}
    comparisons = []
    for a, b in comparisons_for(spec):
        for metric in list(PRIMARY) + list(SECONDARY) + list(EFFICIENCY):
            values: dict[tuple[str, str], list[float | None]] = defaultdict(list)
            for row in included:
                if row["condition"] in (a, b):
                    values[(row["benchmark_case_id"], row["condition"])].append(
                        numeric(row["metrics"].get(metric))
                    )
            result = paired(
                metric, a, b, values, families, seed=seed, binary=metric in BINARY
            )
            entry = asdict(result)
            entry["family"] = (
                "primary"
                if metric in PRIMARY
                else "secondary"
                if metric in SECONDARY
                else "efficiency"
            )
            entry["direction"] = PRIMARY.get(metric) or SECONDARY.get(metric)
            comparisons.append(entry)
    # Holm across the primary family within each condition pair.
    for a, b in comparisons_for(spec):
        family = {
            c["metric"]: c["permutation_p"]
            for c in comparisons
            if c["family"] == "primary"
            and c["condition_a"] == a
            and c["condition_b"] == b
        }
        adjusted = holm(family)
        for c in comparisons:
            if c["family"] == "primary" and (c["condition_a"], c["condition_b"]) == (
                a,
                b,
            ):
                c["holm_p"] = adjusted.get(c["metric"])
    label, reasons = evidence_label(spec, rows)
    statuses = [r["annotation_status"] for r in rows if r["annotation_status"]]
    return {
        "analysis_version": ANALYSIS_VERSION,
        "experiment_id": spec.experiment_id,
        "stage": spec.stage,
        "evidence_label": label,
        "evidence_label_reasons": reasons,
        "weakest_annotation_status": min(statuses, key=STATUS_ORDER.get)
        if statuses
        else None,
        "unit_of_analysis": "benchmark case (repetitions averaged; families "
        "clustered in bootstrap and permutation tests)",
        "accounting": accounting,
        "conditions": summaries,
        "comparisons": comparisons,
        "manipulation_checks": manipulation_checks(spec, rows),
        "pareto": pareto(summaries),
        "notes": [
            "Differences are condition B minus condition A.",
            "p-values are reported only with at least 6 paired cases in 2 or more "
            "families. Holm correction applies to the primary family only.",
            "No winner is declared. Point estimates without inference are descriptive.",
            "Automatic issue recall is lexical and unvalidated; human mapping "
            "is required for issue precision.",
        ],
    }


def _count(items) -> dict:
    counts: dict = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return counts


def pareto(summaries: dict) -> list[dict]:
    """Mean estimated tokens against mean primary metrics, per condition.

    Reported as data. Higher token use is not assumed to mean better analysis.
    """
    points = []
    for condition, summary in summaries.items():
        m = summary["metrics"]
        reported = m["reported_input_tokens"]["mean"]
        tokens = (
            reported if reported is not None else m["estimated_input_tokens"]["mean"]
        )
        points.append(
            {
                "condition": condition,
                "mean_input_tokens": tokens,
                "token_basis": "reported" if reported is not None else "estimated",
                "mean_agent_executions": m["agent_executions"]["mean"],
                **{f"mean_{k}": m[k]["mean"] for k in PRIMARY},
            }
        )
    return points
