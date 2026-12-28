"""Create experiments from specifications: validate, plan, record the manifest.

Shared by the CLI and the API so both apply the same checks.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from judge_api.evaluation.corpus import authority_resolver, corpus_snapshot
from judge_api.evaluation.datasets import (
    Dataset,
    load_dataset,
    validate,
)
from judge_api.evaluation.manifest import build_manifest, database_state
from judge_api.evaluation.plan import Plan, plan
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.evaluation.store import (
    EvaluationStore,
    ExperimentDetail,
    NewExperiment,
    NewObservation,
)
from judge_api.settings import Settings


class PlanRejected(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class Prepared:
    spec: ExperimentSpec
    dataset: Dataset
    plan: Plan
    manifest: dict
    corpus_fingerprint: str
    validation: list[dict]


async def corpus_fingerprint(sessions: async_sessionmaker[AsyncSession]) -> str:
    async with sessions() as session:
        return (await corpus_snapshot(session)).fingerprint


async def prepare(
    spec: ExperimentSpec,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    dataset: Dataset | None = None,
) -> Prepared:
    """Dry run: everything except writing the experiment."""
    dataset = dataset or load_dataset(spec.dataset.dataset_id, spec.dataset.version)
    async with sessions() as session:
        resolver = await authority_resolver(session)
        snapshot = await corpus_snapshot(session)
        database = await database_state(session)
    problems = validate(dataset, resolver)
    validation = [p.as_dict() for p in problems]
    result = plan(spec, dataset)
    errors = [p for p in problems if p.level == "error"]
    if errors:
        result.problems.append(
            f"The dataset has {len(errors)} validation error(s): "
            + "; ".join(f"{p.code} ({p.case_id})" for p in errors[:5])
        )
    manifest = build_manifest(
        spec=spec,
        plan=result,
        dataset=dataset,
        corpus=snapshot,
        database=database,
        settings=settings,
        validation=validation,
    )
    return Prepared(spec, dataset, result, manifest, snapshot.fingerprint, validation)


async def create(
    prepared: Prepared, evaluation: EvaluationStore
) -> tuple[ExperimentDetail, bool]:
    if prepared.plan.problems:
        raise PlanRejected(prepared.plan.problems)
    spec, result = prepared.spec, prepared.plan
    return await evaluation.create_experiment(
        NewExperiment(
            experiment_key=spec.experiment_id,
            name=spec.name,
            stage=spec.stage,
            spec=spec.model_dump(mode="json"),
            spec_sha256=result.spec_sha256,
            dataset_id=spec.dataset.dataset_id,
            dataset_version=spec.dataset.version,
            dataset_fingerprint=result.dataset_fingerprint,
            corpus_fingerprint=prepared.corpus_fingerprint,
            manifest=prepared.manifest,
            provider=spec.base.provider,
            paid=result.paid,
            observations=[
                NewObservation(
                    observation_key=o.observation_id,
                    position=o.position,
                    benchmark_case_id=o.benchmark_case_id,
                    family=o.family,
                    case_fingerprint=o.case_fingerprint,
                    condition=o.condition,
                    repetition=o.repetition,
                    idempotency_key=o.idempotency_key,
                    config=o.config.model_dump(mode="json"),
                )
                for o in result.observations
            ],
        )
    )
