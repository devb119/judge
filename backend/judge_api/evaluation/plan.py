"""Expand an experiment specification into planned observations.

An observation is one (benchmark case, condition, repetition) triple. Its ID
is deterministic, so planning the same specification twice gives the same
observations, and its run idempotency key is derived from the experiment and
observation IDs, so a resumed experiment cannot queue a second run for it.

The plan includes a worst-case usage bound from the per-run caps, and an
optional calibrated estimate from earlier runs. Seeds fix the *order* of
observations; they do not make model outputs reproducible.
"""

import hashlib
import random
from pathlib import Path

from pydantic import Field

from judge_api.agents.schemas import Contract
from judge_api.evaluation.conditions import (
    CONDITIONS,
    check_isolation,
    condition_config,
)
from judge_api.evaluation.datasets import Dataset, case_fingerprint
from judge_api.evaluation.pricing import (
    CostEstimate,
    PriceTable,
    estimate,
    load_price_table,
)
from judge_api.evaluation.schemas import STATUS_ORDER
from judge_api.evaluation.spec import ExperimentSpec, spec_sha256
from judge_api.orchestration.schemas import WorkflowConfig
from judge_api.settings import REPOSITORY_ROOT


class PlannedObservation(Contract):
    observation_id: str
    position: int
    benchmark_case_id: str
    family: str
    case_fingerprint: str
    condition: str
    repetition: int
    idempotency_key: str
    config: WorkflowConfig


class UsageBound(Contract):
    runs: int
    max_input_tokens: int
    max_output_tokens: int
    max_agent_executions: int
    cost: CostEstimate
    basis: str


class Plan(Contract):
    experiment_id: str
    spec_sha256: str
    dataset: str
    dataset_fingerprint: str
    cases: list[str]
    conditions: list[str]
    observations: list[PlannedObservation]
    worst_case: UsageBound
    calibrated: UsageBound | None = None
    paid: bool
    problems: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def observation_id(case_id: str, condition: str, repetition: int) -> str:
    return f"{case_id}:{condition}:r{repetition}"


def idempotency_key(experiment_id: str, obs_id: str, attempt: int = 1) -> str:
    digest = hashlib.sha256(f"{experiment_id}|{obs_id}|{attempt}".encode()).hexdigest()
    return f"eval:{digest[:40]}"


def select_cases(spec: ExperimentSpec, dataset: Dataset) -> tuple[list, list[str]]:
    problems = []
    cases = dataset.split(spec.dataset.split)
    if spec.dataset.cases is not None:
        wanted = set(spec.dataset.cases)
        missing = wanted - set(dataset.cases)
        if missing:
            problems.append("Unknown benchmark cases: " + ", ".join(sorted(missing)))
        wrong = [
            c
            for c in wanted & set(dataset.cases)
            if spec.dataset.split != "all"
            and dataset.cases[c].split != spec.dataset.split
        ]
        if wrong:
            problems.append(
                f"Cases outside the {spec.dataset.split} split: "
                + ", ".join(sorted(wrong))
            )
        cases = [c for c in cases if c.benchmark_case_id in wanted]
    if spec.dataset.max_cases is not None:
        cases = cases[: spec.dataset.max_cases]
    return cases, problems


def order_observations(spec: ExperimentSpec, rows: list[dict]) -> list[dict]:
    rng = random.Random(spec.seed)
    if spec.order == "as-listed":
        return rows
    if spec.order == "randomised":
        rows = list(rows)
        rng.shuffle(rows)
        return rows
    # Case-blocked: cases in random order, conditions shuffled within a case.
    by_case: dict[str, list[dict]] = {}
    for row in rows:
        by_case.setdefault(row["case"].benchmark_case_id, []).append(row)
    keys = sorted(by_case)
    rng.shuffle(keys)
    ordered = []
    for key in keys:
        block = by_case[key]
        rng.shuffle(block)
        ordered += block
    return ordered


def price_table(spec: ExperimentSpec) -> PriceTable | None:
    if not spec.pricing_file:
        return None
    path = (REPOSITORY_ROOT / spec.pricing_file).resolve()
    if not path.is_relative_to(REPOSITORY_ROOT):
        raise ValueError("The pricing file must be inside the repository.")
    return load_price_table(path)


def usage_bound(
    spec: ExperimentSpec,
    observations: list[PlannedObservation],
    table: PriceTable | None,
    per_condition: dict[str, tuple[int, int]] | None = None,
) -> UsageBound:
    tokens_in = tokens_out = executions = 0
    for obs in observations:
        if per_condition is not None:
            i, o = per_condition.get(obs.condition, (0, 0))
        else:
            i, o = (
                obs.config.budgets.max_input_tokens,
                obs.config.budgets.max_output_tokens,
            )
        tokens_in += i
        tokens_out += o
        executions += obs.config.budgets.max_agent_executions
    return UsageBound(
        runs=len(observations),
        max_input_tokens=tokens_in,
        max_output_tokens=tokens_out,
        max_agent_executions=executions,
        cost=estimate(
            spec.base.provider, spec.base.model, tokens_in, tokens_out, table
        ),
        basis="per-run token caps (worst case; a single call can overrun its "
        "reservation slightly)"
        if per_condition is None
        else "mean usage per condition from calibration runs",
    )


def plan(
    spec: ExperimentSpec,
    dataset: Dataset,
    *,
    calibration: dict[str, tuple[int, int]] | None = None,
) -> Plan:
    problems = list(check_isolation(spec.conditions, spec.base, spec.budget_protocol))
    warnings = []
    if dataset.info.dataset_id != spec.dataset.dataset_id or (
        dataset.info.version != spec.dataset.version
    ):
        problems.append("The loaded dataset does not match the specification.")
    cases, selection = select_cases(spec, dataset)
    problems += selection
    if not cases:
        problems.append("No benchmark cases were selected.")
    minimum = STATUS_ORDER[spec.annotation.minimum_status]
    below = [
        c.benchmark_case_id
        for c in cases
        if c.benchmark_case_id in dataset.annotations
        and STATUS_ORDER[dataset.annotations[c.benchmark_case_id].status] < minimum
    ]
    if below:
        problems.append(
            f"{len(below)} case(s) are below the required annotation status "
            f"{spec.annotation.minimum_status}."
        )
    if spec.stage == "confirmatory" and dataset.frozen is None:
        problems.append("Confirmatory experiments require a frozen dataset version.")
    if spec.dataset.split == "test" and spec.stage in {"engineering-pilot", "pilot"}:
        warnings.append(
            "Pilot runs on the held-out test split consume it; prefer the "
            "development or validation split."
        )
    if spec.base.provider == "mock":
        warnings.append(
            "Mock-provider results are engineering validation only and are not "
            "evidence about legal reasoning quality."
        )
    if any(
        CONDITIONS[c].retrieval_mode in {"semantic", "hybrid"} for c in spec.conditions
    ) or (spec.base.retrieval_mode != "lexical"):
        warnings.append(
            "Semantic or hybrid retrieval needs a complete compatible embedding "
            "index; mock embeddings are not evidence of commercial embedding quality."
        )
    rows = [
        {"case": case, "condition": condition, "repetition": repetition}
        for case in cases
        for condition in spec.conditions
        for repetition in range(1, spec.repetitions + 1)
    ]
    observations = []
    for position, row in enumerate(order_observations(spec, rows), start=1):
        case = row["case"]
        oid = observation_id(
            case.benchmark_case_id, row["condition"], row["repetition"]
        )
        observations.append(
            PlannedObservation(
                observation_id=oid,
                position=position,
                benchmark_case_id=case.benchmark_case_id,
                family=case.family,
                case_fingerprint=case_fingerprint(case),
                condition=row["condition"],
                repetition=row["repetition"],
                idempotency_key=idempotency_key(spec.experiment_id, oid),
                config=condition_config(
                    CONDITIONS[row["condition"]], spec.base, spec.budget_protocol
                ),
            )
        )
    if len(observations) > spec.total_budget.max_runs:
        problems.append(
            f"The plan needs {len(observations)} runs but the total budget allows "
            f"{spec.total_budget.max_runs}."
        )
    try:
        table = price_table(spec)
    except (OSError, ValueError) as error:
        table = None
        problems.append(f"The pricing file could not be loaded: {error}")
    worst = usage_bound(spec, observations, table)
    total = spec.total_budget
    if (
        total.max_input_tokens is not None
        and worst.max_input_tokens > total.max_input_tokens
    ):
        warnings.append(
            "The worst-case input tokens exceed the total budget; scheduling "
            "will stop when the remaining budget cannot cover another run."
        )
    if spec.base.provider == "openai":
        if worst.cost.basis == "unknown":
            warnings.append("Cost is unknown: no price is configured for the model.")
        if total.max_cost is not None and worst.cost.amount is not None:
            if total.currency and worst.cost.currency != total.currency:
                problems.append("The total budget currency differs from the pricing.")
        if total.max_cost is not None and worst.cost.basis == "unknown":
            problems.append(
                "A cost cap was set but cost cannot be estimated without pricing."
            )
    from judge_api.evaluation.datasets import dataset_fingerprint

    return Plan(
        experiment_id=spec.experiment_id,
        spec_sha256=spec_sha256(spec),
        dataset=dataset.key,
        dataset_fingerprint=dataset_fingerprint(dataset),
        cases=[c.benchmark_case_id for c in cases],
        conditions=spec.conditions,
        observations=observations,
        worst_case=worst,
        calibrated=usage_bound(spec, observations, table, calibration)
        if calibration
        else None,
        paid=spec.base.provider != "mock",
        problems=problems,
        warnings=warnings,
    )


def output_path(spec: ExperimentSpec) -> Path:
    return (REPOSITORY_ROOT / spec.output_directory / spec.experiment_id).resolve()
