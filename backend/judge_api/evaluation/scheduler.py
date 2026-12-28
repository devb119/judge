"""Schedule an experiment's observations onto the durable workflow queue.

The scheduler is not a second workflow engine. It creates (or reuses) one
persistent fictional case per benchmark input, queues each observation as an
ordinary workflow run through ``queue_run`` (with the same permission checks
as the API) and copies run outcomes back onto observations. The
``WorkflowManager`` executes the runs.

Guarantees:

* At most ``concurrency`` observations are queued or running at once.
* Each observation's run has an idempotency key derived from the experiment
  and observation IDs, so resuming after a crash cannot queue it twice.
* Global budgets are checked before each new run with conservative
  accounting: runs in flight count at their per-run caps.
* Nothing is retried. Interrupted, failed and budget-exhausted observations
  stay in the record; unscheduled ones become ``not_run`` with a reason.
* Scheduling halts, with a recorded reason, if the dataset or the corpus no
  longer matches the fingerprints captured at creation.
* Paid experiments need a recorded confirmation before the first run.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

from judge_api.cases.schemas import CaseCreate, RevisionCreate
from judge_api.evaluation.datasets import (
    Dataset,
    DatasetError,
    case_fingerprint,
    dataset_fingerprint,
    load_dataset,
    workflow_input,
)
from judge_api.evaluation.plan import price_table as load_prices
from judge_api.evaluation.pricing import PriceTable
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.evaluation.store import (
    TERMINAL_EXPERIMENT,
    EvaluationStore,
    ExperimentDetail,
)
from judge_api.orchestration.schemas import WorkflowConfig
from judge_api.persistence.store import CapacityExceeded, Conflict, Store
from judge_api.runs.config import ExecutionDenied
from judge_api.runs.queue import queue_run
from judge_api.settings import Settings

logger = logging.getLogger(__name__)
FAILED = {"failed", "interrupted"}


class ExperimentRefused(Exception):
    """The experiment cannot be scheduled in its current state."""


@dataclass
class TickResult:
    status: str
    queued: list[str] = field(default_factory=list)
    not_run: list[str] = field(default_factory=list)
    synced: int = 0
    note: str | None = None


class ExperimentScheduler:
    def __init__(
        self,
        store: Store,
        evaluation: EvaluationStore,
        settings: Settings,
        *,
        corpus_fingerprint: Callable[[], Awaitable[str]],
        wake: Callable[[], None] = lambda: None,
        token_verified: bool = False,
        load: Callable[[str, str], Dataset] = load_dataset,
        price_table: PriceTable | None = None,
    ) -> None:
        self.store = store
        self.evaluation = evaluation
        self.settings = settings
        self.corpus_fingerprint = corpus_fingerprint
        self.wake = wake
        self.token_verified = token_verified
        self.load = load
        self.price_table = price_table
        self.datasets: dict[str, Dataset] = {}

    async def start(self, experiment_id: UUID) -> ExperimentDetail:
        experiment = await self.evaluation.get_experiment(experiment_id)
        if experiment.status in TERMINAL_EXPERIMENT:
            raise ExperimentRefused(f"The experiment is {experiment.status}.")
        if experiment.paid and experiment.paid_confirmed_at is None:
            raise ExperimentRefused(
                "This experiment makes paid provider requests. Confirm it "
                "explicitly before it can start."
            )
        if experiment.status == "planned":
            return await self.evaluation.set_status(experiment_id, "running")
        return experiment

    def dataset(self, spec: ExperimentSpec) -> Dataset:
        key = f"{spec.dataset.dataset_id}@{spec.dataset.version}"
        if key not in self.datasets:
            self.datasets[key] = self.load(
                spec.dataset.dataset_id, spec.dataset.version
            )
        return self.datasets[key]

    async def finish_if_idle(
        self, experiment: ExperimentDetail, status: str, note: str | None
    ) -> TickResult:
        observations = await self.evaluation.list_observations(experiment.id)
        busy = [o for o in observations if o.status in {"queued", "running"}]
        if busy:
            return TickResult(status=experiment.status, note=note)
        await self.evaluation.set_status(experiment.id, status, note)
        return TickResult(status=status, note=note)

    async def abandon(self, experiment_id: UUID, note: str) -> list[str]:
        keys = []
        for observation in await self.evaluation.list_observations(experiment_id):
            if observation.status == "planned":
                await self.evaluation.mark_not_run(observation.id, note)
                keys.append(observation.observation_key)
        return keys

    async def halt(self, experiment: ExperimentDetail, status: str, note: str):
        not_run = await self.abandon(experiment.id, note)
        if experiment.status == "running":
            await self.evaluation.set_status(experiment.id, "running", note)
        result = await self.finish_if_idle(experiment, status, note)
        result.not_run = not_run
        return result

    async def benchmark_case(self, dataset: Dataset, case_id: str):
        case = dataset.cases[case_id]
        fingerprint = case_fingerprint(case)
        found = await self.evaluation.benchmark_case(
            dataset.info.dataset_id, dataset.info.version, case_id, fingerprint
        )
        if found:
            return found
        dossier = workflow_input(case)
        created = await self.store.create_case(
            CaseCreate(
                title=f"Benchmark {dataset.key} {case_id}"[:200],
                description="Fictional benchmark input created by the evaluation "
                "framework. Labels are stored separately and never given to agents.",
                classification="fictional",
                research_use="public-research"
                if dossier.public_research
                else "local-research",
                initial_revision=RevisionCreate(
                    dossier=dossier,
                    summary=f"Benchmark input {case_id}",
                ),
            )
        )
        return await self.evaluation.record_benchmark_case(
            dataset.info.dataset_id,
            dataset.info.version,
            case_id,
            fingerprint,
            created.id,
            created.current_revision_id,
        )

    def budget_problem(self, spec: ExperimentSpec, usage, config: WorkflowConfig):
        total = spec.total_budget
        if usage.runs + 1 > total.max_runs:
            return "the total run budget is used"
        if total.max_input_tokens is not None and (
            usage.committed_input + config.budgets.max_input_tokens
            > total.max_input_tokens
        ):
            return "the remaining input-token budget cannot cover another run"
        if total.max_output_tokens is not None and (
            usage.committed_output + config.budgets.max_output_tokens
            > total.max_output_tokens
        ):
            return "the remaining output-token budget cannot cover another run"
        if total.max_cost is not None and spec.base.provider != "mock":
            # Finished runs count at their estimated cost; runs in flight and
            # the next run count at their caps. Unknown spend stops scheduling.
            if usage.finished_runs and usage.estimated_cost_usd is None:
                return "spend so far is unknown, so the cost cap cannot be checked"
            table = self.price_table or load_prices(spec)
            price = table.models.get(spec.base.model or "") if table else None
            if price is None:
                return "no price is configured, so the cost cap cannot be checked"
            worst = (
                (usage.in_flight_input_cap + config.budgets.max_input_tokens)
                * price.input_per_million
                + (usage.in_flight_output_cap + config.budgets.max_output_tokens)
                * price.output_per_million
            ) / 1_000_000
            if (usage.estimated_cost_usd or 0) + worst > total.max_cost:
                return "the remaining cost budget cannot cover another run"
        return None

    async def tick(self, experiment_id: UUID) -> TickResult:
        synced = await self.evaluation.sync_observations(experiment_id)
        experiment = await self.evaluation.get_experiment(experiment_id)
        if experiment.status in TERMINAL_EXPERIMENT or experiment.status == "planned":
            return TickResult(status=experiment.status, synced=synced)
        spec = ExperimentSpec.model_validate(experiment.spec)
        if experiment.status == "cancel_requested":
            for observation in await self.evaluation.list_observations(experiment_id):
                if observation.run_id and observation.status in {"queued", "running"}:
                    await self.store.request_cancel(observation.run_id)
            result = await self.halt(
                experiment, "cancelled", "The experiment was cancelled."
            )
            result.synced = synced
            return result
        if experiment.paid and experiment.paid_confirmed_at is None:
            raise ExperimentRefused("Paid execution has not been confirmed.")
        try:
            dataset = self.dataset(spec)
        except DatasetError as error:
            return await self.halt(
                experiment, "halted", f"Dataset unavailable: {error}"
            )
        if dataset_fingerprint(dataset) != experiment.dataset_fingerprint:
            return await self.halt(
                experiment,
                "halted",
                "The dataset changed after the experiment was created; the "
                "remaining observations would not be comparable.",
            )
        if await self.corpus_fingerprint() != experiment.corpus_fingerprint:
            return await self.halt(
                experiment,
                "halted",
                "The legal corpus changed after the experiment was created; the "
                "remaining observations would not be comparable.",
            )
        observations = await self.evaluation.list_observations(experiment_id)
        failures = sum(1 for o in observations if o.status in FAILED)
        limit = spec.failure_policy.stop_after_failures
        if limit is not None and failures >= limit:
            return await self.halt(
                experiment,
                "halted",
                f"Stopped after {failures} failed or interrupted observations.",
            )
        busy = sum(1 for o in observations if o.status in {"queued", "running"})
        planned = [o for o in observations if o.status == "planned"]
        if not planned:
            return await self.finish_if_idle(experiment, "completed", None)
        result = TickResult(status=experiment.status, synced=synced)
        # A paid experiment's confirmation was recorded through a token-verified
        # request (API) or by the operator (CLI); it stands in for the token.
        verified = self.token_verified or experiment.paid_confirmed_at is not None
        for observation in planned[: max(0, spec.concurrency - busy)]:
            config = WorkflowConfig.model_validate(observation.config)
            usage = await self.evaluation.usage(experiment_id)
            problem = self.budget_problem(spec, usage, config)
            if problem and usage.in_flight_runs:
                # Runs in flight count at their caps; their actual usage may
                # leave room. Wait for them instead of giving up.
                result.note = f"Waiting for runs in flight: {problem}."
                break
            if problem:
                halted = await self.halt(
                    experiment, "budget_exhausted", f"Scheduling stopped: {problem}."
                )
                halted.queued = result.queued
                return halted
            case_id, revision_id = await self.benchmark_case(
                dataset, observation.benchmark_case_id
            )
            try:
                run, _ = await queue_run(
                    self.store,
                    self.settings,
                    case_id=case_id,
                    revision_id=revision_id,
                    config=config,
                    idempotency_key=observation.idempotency_key,
                    token_verified=verified,
                )
            except CapacityExceeded:
                result.note = "The workflow queue is full; retrying on the next tick."
                break
            except (ExecutionDenied, Conflict) as error:
                message = getattr(error, "message", str(error))
                await self.evaluation.mark_not_run(
                    observation.id, f"The run was refused: {message}"
                )
                result.not_run.append(observation.observation_key)
                continue
            await self.evaluation.attach_run(observation.id, run.id)
            result.queued.append(observation.observation_key)
        if result.queued:
            self.wake()
        return result
