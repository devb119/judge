"""Score every observation of an experiment into an immutable score set.

Every planned observation produces a row, including those that never ran,
failed or were excluded, so nothing disappears from the record. Labels are
read here, after the workflow has finished; they never reach the agents.
"""

from uuid import UUID

from judge_api.agents.handoff import dossier_fingerprint
from judge_api.evaluation.datasets import Dataset, label_fingerprint, workflow_input
from judge_api.evaluation.metrics import METRICS_VERSION, ObservationData, score
from judge_api.evaluation.store import EvaluationStore, ScoreSetRecord
from judge_api.persistence.store import Conflict, Store


async def observation_rows(
    store: Store, evaluation: EvaluationStore, experiment_id: UUID, dataset: Dataset
) -> list[dict]:
    rows = []
    for obs in await evaluation.list_observations(experiment_id):
        case = dataset.cases[obs.benchmark_case_id]
        run = report = None
        submissions: list[dict] = []
        if obs.run_id is not None:
            parts = await store.run_parts(obs.run_id)
            run = parts.run.model_dump(mode="json")
            report = parts.report.report if parts.report else None
            submissions = [s.model_dump(mode="json") for s in parts.submissions]
            if parts.run.dossier_fingerprint != case_fingerprint_dossier(case):
                raise ValueError(
                    f"Run {obs.run_id} was bound to a different dossier than "
                    f"benchmark case {obs.benchmark_case_id}."
                )
        metrics = score(
            ObservationData(
                run=run,
                report=report,
                submissions=submissions,
                case=case,
                annotation=dataset.annotations.get(obs.benchmark_case_id),
            )
        )
        annotation = dataset.annotations.get(obs.benchmark_case_id)
        rows.append(
            {
                "observation_key": obs.observation_key,
                "attempt": obs.attempt,
                "position": obs.position,
                "benchmark_case_id": obs.benchmark_case_id,
                "family": obs.family,
                "split": case.split,
                "condition": obs.condition,
                "repetition": obs.repetition,
                "run_id": str(obs.run_id) if obs.run_id else None,
                "observation_status": obs.status,
                "status_note": obs.status_note,
                "excluded": obs.excluded,
                "exclusion_reason": obs.exclusion_reason,
                "provider": (run or {}).get("provider"),
                "model": (run or {}).get("model"),
                "annotation_status": annotation.status if annotation else None,
                "metrics": metrics.values,
                "ratios": {k: list(v) for k, v in metrics.ratios.items()},
                "missing": metrics.missing,
            }
        )
    return rows


def case_fingerprint_dossier(case) -> str:
    return dossier_fingerprint(workflow_input(case))


async def score_experiment(
    store: Store, evaluation: EvaluationStore, experiment_id: UUID, dataset: Dataset
) -> ScoreSetRecord:
    experiment = await evaluation.get_experiment(experiment_id)
    if experiment.status not in {
        "completed",
        "cancelled",
        "budget_exhausted",
        "halted",
    }:
        raise Conflict(
            "experiment_running",
            "Score a finished experiment. Scores of a running experiment would "
            "be incomplete.",
        )
    rows = await observation_rows(store, evaluation, experiment_id, dataset)
    return await evaluation.add_score_set(
        experiment_id, METRICS_VERSION, label_fingerprint(dataset), rows
    )
