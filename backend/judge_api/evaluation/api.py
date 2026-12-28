"""REST endpoints for datasets, experiments, results and run comparability.

All routes share the existing access restriction (local clients or the
execution token). Starting a paid experiment additionally needs the
execution token and an explicit confirmation naming the specification's
SHA-256. The API never returns annotation contents or evidence text.
"""

import asyncio
import io
import logging
import tempfile
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field

from judge_api.agents.schemas import Contract
from judge_api.evaluation.analysis import analyse
from judge_api.evaluation.annotation import agreement
from judge_api.evaluation.comparability import DIMENSION_NAMES, Comparability, compare
from judge_api.evaluation.conditions import CONDITIONS, NOT_IMPLEMENTED, Condition
from judge_api.evaluation.datasets import (
    DatasetError,
    list_datasets,
    load_dataset,
    summary,
    validate,
)
from judge_api.evaluation.exports import write_bundle, zip_directory
from judge_api.evaluation.plan import price_table
from judge_api.evaluation.scheduler import ExperimentRefused, ExperimentScheduler
from judge_api.evaluation.scoring import score_experiment
from judge_api.evaluation.service import (
    PlanRejected,
    corpus_fingerprint,
    create,
    prepare,
)
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.evaluation.store import (
    EvaluationStore,
    ExperimentDetail,
    ExperimentPage,
    ExperimentUsage,
    ObservationRecord,
)
from judge_api.http import (
    StoreDep,
    page_limit,
    require_access,
    settings_of,
    token_verified,
)
from judge_api.persistence.store import Unavailable

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/evaluation", tags=["Evaluation"], dependencies=[Depends(require_access)]
)


def evaluation_of(request: Request) -> EvaluationStore:
    return request.app.state.evaluation


EvaluationDep = Annotated[EvaluationStore, Depends(evaluation_of)]


class DatasetSummary(Contract):
    dataset_id: str
    version: str
    title: str
    purpose: str
    cases: int
    families: int
    by_split: dict[str, int]
    by_category: dict[str, int]
    annotation_status: dict[str, int]
    expert_reviewed_cases: int
    frozen: dict[str, Any] | None
    input_fingerprint: str
    label_fingerprint: str
    dataset_fingerprint: str


class DatasetCase(Contract):
    benchmark_case_id: str
    family: str
    variant: str
    split: str
    categories: list[str]
    difficulty: str
    legal_date: str
    title: str
    evidence_items: int
    annotation_status: str | None
    perturbation: str | None


class DatasetProblem(Contract):
    level: str
    code: str
    detail: str
    case_id: str | None


class DatasetDetail(DatasetSummary):
    description: str
    representativeness: str
    licence: str
    corpus_requirements: list[str]
    changelog: list[str]
    case_list: list[DatasetCase]
    problems: list[DatasetProblem]
    problems_note: str


class ConditionCatalogue(Contract):
    conditions: list[Condition]
    not_implemented: dict[str, str]
    comparability_dimensions: list[str]


class ExperimentView(Contract):
    experiment: ExperimentDetail
    usage: ExperimentUsage


class StartRequest(Contract):
    confirm_paid_spec_sha256: str | None = Field(
        default=None, pattern=r"^[a-f0-9]{64}$"
    )


class ExclusionRequest(Contract):
    reason: str = Field(min_length=10, max_length=2000)
    decided_by: str = Field(min_length=2, max_length=80)


class ComparabilityRequest(Contract):
    run_ids: list[UUID] = Field(min_length=2, max_length=8)
    intended: list[str] = Field(default_factory=list, max_length=len(DIMENSION_NAMES))


class ResultsView(Contract):
    experiment_id: UUID
    score_set_id: UUID | None
    metrics_version: str | None
    scored_at: str | None
    content_sha256: str | None
    analysis: dict[str, Any] | None
    rows: list[dict[str, Any]]


def dataset_summary(dataset) -> DatasetSummary:
    data = summary(dataset)
    return DatasetSummary(**{k: data[k] for k in DatasetSummary.model_fields})


def load(dataset_id: str, version: str):
    try:
        return load_dataset(dataset_id, version)
    except DatasetError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/datasets")
async def datasets() -> list[DatasetSummary]:
    """Benchmark dataset versions with counts and fingerprints (no labels)."""
    return [dataset_summary(load(i, v)) for i, v in list_datasets()]


@router.get("/datasets/{dataset_id}/{version}")
async def dataset_detail(dataset_id: str, version: str) -> DatasetDetail:
    dataset = load(dataset_id, version)
    problems = validate(dataset)
    cases = []
    for case in dataset.split(None):
        annotation = dataset.annotations.get(case.benchmark_case_id)
        cases.append(
            DatasetCase(
                benchmark_case_id=case.benchmark_case_id,
                family=case.family,
                variant=case.variant,
                split=case.split,
                categories=list(case.categories),
                difficulty=case.difficulty.level,
                legal_date=case.legal_date.isoformat(),
                title=case.title,
                evidence_items=len(case.dossier.evidence),
                annotation_status=annotation.status if annotation else None,
                perturbation=annotation.robustness.perturbation
                if annotation and annotation.robustness
                else None,
            )
        )
    info = dataset.info
    return DatasetDetail(
        **dataset_summary(dataset).model_dump(),
        description=info.description,
        representativeness=info.representativeness,
        licence=info.licence,
        corpus_requirements=info.corpus_requirements,
        changelog=info.changelog,
        case_list=cases,
        problems=[DatasetProblem(**p.as_dict()) for p in problems],
        problems_note="Structural validation only. Corpus checks run in the CLI "
        "(datasets validate --corpus) and when an experiment is planned.",
    )


@router.get("/conditions")
async def conditions() -> ConditionCatalogue:
    return ConditionCatalogue(
        conditions=list(CONDITIONS.values()),
        not_implemented=NOT_IMPLEMENTED,
        comparability_dimensions=DIMENSION_NAMES,
    )


@router.post("/plan")
async def plan_experiment(spec: ExperimentSpec, request: Request) -> dict[str, Any]:
    """Dry run: validate the dataset against the corpus and plan observations.
    Nothing is written and no workflow runs."""
    prepared = await prepare(spec, request.app.state.db_sessions, settings_of(request))
    payload = prepared.plan.model_dump(mode="json")
    payload["observations"] = [
        {k: o[k] for k in ("position", "observation_id", "condition", "repetition")}
        for o in payload["observations"]
    ]
    payload["corpus_fingerprint"] = prepared.corpus_fingerprint
    payload["validation"] = prepared.validation
    return payload


@router.post("/experiments", status_code=201)
async def create_experiment(
    spec: ExperimentSpec,
    request: Request,
    response: Response,
    evaluation: EvaluationDep,
) -> ExperimentDetail:
    """Create an experiment from a specification. It stays ``planned`` until
    it is started. Re-submitting the identical specification returns the
    existing experiment; a different specification with the same ID is
    rejected."""
    prepared = await prepare(spec, request.app.state.db_sessions, settings_of(request))
    try:
        experiment, created = await create(prepared, evaluation)
    except PlanRejected as error:
        raise HTTPException(422, "; ".join(error.problems)[:2000]) from error
    if not created:
        response.status_code = 200
    response.headers["Location"] = f"/api/v1/evaluation/experiments/{experiment.id}"
    return experiment


@router.get("/experiments")
async def list_experiments(
    request: Request,
    evaluation: EvaluationDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> ExperimentPage:
    return await evaluation.list_experiments(page_limit(request, limit), offset)


@router.get("/experiments/{experiment_id}")
async def get_experiment(
    experiment_id: UUID, evaluation: EvaluationDep
) -> ExperimentView:
    return ExperimentView(
        experiment=await evaluation.get_experiment(experiment_id),
        usage=await evaluation.usage(experiment_id),
    )


@router.get("/experiments/{experiment_id}/observations")
async def observations(
    experiment_id: UUID, evaluation: EvaluationDep
) -> list[ObservationRecord]:
    return await evaluation.list_observations(experiment_id)


def scheduler_for(request: Request, spec: ExperimentSpec) -> ExperimentScheduler:
    sessions = request.app.state.db_sessions
    return ExperimentScheduler(
        request.app.state.store,
        request.app.state.evaluation,
        settings_of(request),
        corpus_fingerprint=lambda: corpus_fingerprint(sessions),
        wake=request.app.state.manager.wake,
        token_verified=token_verified(request),
        price_table=price_table(spec),
    )


@router.post("/experiments/{experiment_id}/start", status_code=202)
async def start_experiment(
    experiment_id: UUID,
    data: StartRequest,
    request: Request,
    evaluation: EvaluationDep,
) -> ExperimentDetail:
    """Start (or resume) scheduling. Paid experiments need the execution token
    and ``confirm_paid_spec_sha256`` equal to the specification's SHA-256."""
    experiment = await evaluation.get_experiment(experiment_id)
    spec = ExperimentSpec.model_validate(experiment.spec)
    if experiment.paid and experiment.paid_confirmed_at is None:
        if not token_verified(request):
            raise HTTPException(403, "Paid experiments need the execution token.")
        if data.confirm_paid_spec_sha256 != experiment.spec_sha256:
            raise HTTPException(
                409,
                "Paid execution must be confirmed with the specification SHA-256 "
                f"({experiment.spec_sha256}).",
            )
        await evaluation.confirm_paid(experiment_id)
    try:
        started = await scheduler_for(request, spec).start(experiment_id)
    except ExperimentRefused as error:
        raise HTTPException(409, str(error)) from error
    request.app.state.experiment_driver.wake()
    return started


@router.post("/experiments/{experiment_id}/cancel")
async def cancel_experiment(
    experiment_id: UUID, request: Request, evaluation: EvaluationDep
) -> ExperimentDetail:
    """Stop scheduling and request cancellation of queued or running runs.
    Provider requests already sent may still incur charges."""
    experiment = await evaluation.request_cancel(experiment_id)
    request.app.state.experiment_driver.wake()
    return experiment


@router.post("/experiments/{experiment_id}/observations/{observation_id}/exclusion")
async def exclude_observation(
    experiment_id: UUID,
    observation_id: UUID,
    data: ExclusionRequest,
    evaluation: EvaluationDep,
) -> ObservationRecord:
    rows = {o.id: o for o in await evaluation.list_observations(experiment_id)}
    if observation_id not in rows:
        raise HTTPException(404, "Observation not found in this experiment.")
    await evaluation.exclude(observation_id, data.reason, data.decided_by)
    rows = {o.id: o for o in await evaluation.list_observations(experiment_id)}
    return rows[observation_id]


@router.post("/experiments/{experiment_id}/score", status_code=201)
async def score(
    experiment_id: UUID, store: StoreDep, evaluation: EvaluationDep
) -> ResultsView:
    experiment = await evaluation.get_experiment(experiment_id)
    spec = ExperimentSpec.model_validate(experiment.spec)
    dataset = load(spec.dataset.dataset_id, spec.dataset.version)
    await score_experiment(store, evaluation, experiment_id, dataset)
    return await results(experiment_id, evaluation)


@router.get("/experiments/{experiment_id}/results")
async def results(experiment_id: UUID, evaluation: EvaluationDep) -> ResultsView:
    """The latest score set and its analysis. Analysis is recomputed
    deterministically from the immutable score set."""
    experiment = await evaluation.get_experiment(experiment_id)
    record = await evaluation.latest_score_set(experiment_id)
    if record is None:
        return ResultsView(
            experiment_id=experiment_id,
            score_set_id=None,
            metrics_version=None,
            scored_at=None,
            content_sha256=None,
            analysis=None,
            rows=[],
        )
    spec = ExperimentSpec.model_validate(experiment.spec)
    return ResultsView(
        experiment_id=experiment_id,
        score_set_id=record.id,
        metrics_version=record.metrics_version,
        scored_at=record.created_at.isoformat(),
        content_sha256=record.content_sha256,
        analysis=analyse(spec, record.rows),
        rows=record.rows,
    )


@router.get(
    "/experiments/{experiment_id}/export",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
async def export(experiment_id: UUID, evaluation: EvaluationDep) -> StreamingResponse:
    """A reproducibility bundle (manifest, CSV, statistics, Markdown, LaTeX,
    SVG figures, SHA256SUMS) including every observation."""
    experiment = await evaluation.get_experiment(experiment_id)
    spec = ExperimentSpec.model_validate(experiment.spec)
    record = await evaluation.latest_score_set(experiment_id)
    observations = [
        o.model_dump(mode="json")
        for o in await evaluation.list_observations(experiment_id)
    ]
    annotations = [
        a.model_dump() for a in await evaluation.list_annotations(experiment_id)
    ]

    def build() -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            write_bundle(
                Path(tmp),
                experiment=experiment.model_dump(mode="json"),
                observations=observations,
                score_set=record.model_dump(mode="json") if record else None,
                analysis=analyse(spec, record.rows) if record else None,
                annotations=annotations,
            )
            return zip_directory(Path(tmp))

    data = await asyncio.to_thread(build)
    name = f"judge-experiment-{experiment.experiment_key}.zip"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/experiments/{experiment_id}/annotations/agreement")
async def annotation_agreement(
    experiment_id: UUID, evaluation: EvaluationDep
) -> dict[str, Any]:
    """Inter-rater agreement, human and synthetic reported separately."""
    await evaluation.get_experiment(experiment_id)
    rows = await evaluation.list_annotations(experiment_id)
    result = agreement(rows)
    result["annotations"] = {
        "human": sum(not r.synthetic for r in rows),
        "synthetic": sum(r.synthetic for r in rows),
    }
    return result


@router.post("/comparability")
async def comparability(data: ComparabilityRequest, store: StoreDep) -> Comparability:
    """Check whether runs differ only in the intended dimensions. Sharing a
    case is never enough for runs to be comparable."""
    unknown = [d for d in data.intended if d not in DIMENSION_NAMES]
    if unknown:
        raise HTTPException(422, "Unknown dimensions: " + ", ".join(unknown))
    runs = [
        (await store.get_run(run_id)).model_dump(mode="json") for run_id in data.run_ids
    ]
    return compare(runs, data.intended)


class ExperimentDriver:
    """Advances started experiments in the background. It never starts an
    experiment by itself and never retries a run."""

    def __init__(self, scheduler: ExperimentScheduler, poll_seconds: float) -> None:
        self.scheduler = scheduler
        self.poll_seconds = poll_seconds
        self.event = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.unavailable = False

    def wake(self) -> None:
        self.event.set()

    async def start(self) -> None:
        self.task = asyncio.create_task(self.loop(), name="judge-experiments")

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def loop(self) -> None:
        while True:
            try:
                for (
                    experiment_id
                ) in await self.scheduler.evaluation.active_experiments():
                    try:
                        await self.scheduler.tick(experiment_id)
                    except ExperimentRefused as error:
                        logger.warning(
                            "Experiment %s refused: %s", experiment_id, error
                        )
            except asyncio.CancelledError:
                raise
            except Unavailable:
                # The database is down; readiness reports it. Retry quietly.
                if not self.unavailable:
                    logger.warning("Experiment scheduling paused: database unavailable")
                self.unavailable = True
            except Exception:  # noqa: BLE001 - keep the loop alive; logged below
                logger.exception("Experiment scheduling failed; retrying")
            try:
                await asyncio.wait_for(self.event.wait(), self.poll_seconds)
            except TimeoutError:
                pass
            self.event.clear()
