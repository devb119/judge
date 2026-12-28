"""Bounded background execution of persisted workflow runs.

The manager claims queued runs from PostgreSQL (``FOR UPDATE SKIP LOCKED``),
executes each one with the unchanged Phase 6 ``CourtroomWorkflow`` and writes
events, agent executions, submissions and usage in transactional batches.
Ownership is a lease: a worker renews it with every batch, and a run whose
lease expires is marked ``interrupted`` by recovery. Recovery never executes
a run again, so it never repeats paid provider calls.
"""

import asyncio
import logging
import os
import socket
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID, uuid4

from judge_api.agents.runner import run_agent
from judge_api.orchestration.events import EventBus
from judge_api.orchestration.report import render_markdown
from judge_api.orchestration.schemas import WorkflowEvent, WorkflowInput, WorkflowResult
from judge_api.orchestration.workflow import CourtroomWorkflow, ProviderFactory
from judge_api.persistence.store import (
    ClaimedRun,
    Control,
    Progress,
    Store,
    Terminal,
    Unavailable,
)
from judge_api.runs.lifecycle import control_event, persisted_status
from judge_api.settings import Settings

logger = logging.getLogger(__name__)
HISTORICAL_GAPS = {"historical_version_unavailable", "version_unavailable"}


class RunNotifier:
    """In-process wake-up for event readers. Readers also poll PostgreSQL,
    so a missed signal (or another process) only delays delivery."""

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def signal(self) -> None:
        previous, self._event = self._event, asyncio.Event()
        previous.set()

    async def wait(self, timeout: float) -> None:
        event = self._event
        try:
            await asyncio.wait_for(event.wait(), timeout)
        except TimeoutError:
            pass


@dataclass
class ActiveRun:
    claim: ClaimedRun
    workflow: CourtroomWorkflow | None = None
    task: asyncio.Task | None = None
    pending: list[WorkflowEvent] = field(default_factory=list)
    saved_executions: int = 0
    saved_submissions: set = field(default_factory=set)
    dirty: asyncio.Event = field(default_factory=asyncio.Event)
    cancel_requested: bool = False
    interrupted: bool = False
    lost: bool = False
    persist_error: bool = False
    saved_sequence: int = 0
    last_saved: float = field(default_factory=monotonic)


def default_worker_id(settings: Settings) -> str:
    if settings.workflow_worker_id:
        return settings.workflow_worker_id
    return f"{socket.gethostname()[:40]}-{os.getpid()}-{uuid4().hex[:8]}"


class WorkflowManager:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        *,
        corpus_factory: Callable[[], object | None] | None = None,
        provider_factory: ProviderFactory | None = None,
        runner=run_agent,
        notifier: RunNotifier | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        self.corpus_factory = corpus_factory or (lambda: None)
        self.provider_factory = provider_factory
        self.runner = runner
        self.notifier = notifier or RunNotifier()
        self.worker_id = worker_id or default_worker_id(settings)
        self.active: dict[UUID, ActiveRun] = {}
        self.stopping = False
        self.loop_task: asyncio.Task | None = None
        self.wake_event = asyncio.Event()
        self.failures = 0
        # Wall-clock time of the last loop pass that reached the database.
        self.last_poll_at: datetime | None = None

    # Lifecycle

    @property
    def running(self) -> bool:
        return self.loop_task is not None and not self.loop_task.done()

    async def start(self) -> None:
        if self.settings.workflow_worker_enabled and not self.running:
            self.stopping = False
            self.loop_task = asyncio.create_task(self.loop(), name="judge-worker")

    def wake(self) -> None:
        self.wake_event.set()

    def request_cancel(self, run_id: UUID) -> bool:
        """Signal a run executing in this process. Returns False otherwise;
        another worker picks the request up from PostgreSQL."""
        active = self.active.get(run_id)
        if active is None or active.workflow is None:
            return False
        self.begin_cancel(active)
        return True

    async def stop(self) -> None:
        """Stop claiming, let active runs finish within the grace period, then
        interrupt the rest cooperatively and persist their partial state."""
        self.stopping = True
        self.wake()
        if self.loop_task is not None:
            self.loop_task.cancel()
            await asyncio.gather(self.loop_task, return_exceptions=True)
        tasks = [a.task for a in self.active.values() if a.task]
        if not tasks:
            return
        grace = self.settings.workflow_shutdown_grace_seconds
        done, pending = await asyncio.wait(tasks, timeout=grace)
        for active in list(self.active.values()):
            if active.task in pending and active.workflow is not None:
                active.interrupted = True
                active.workflow.cancel()
        if pending:
            done, pending = await asyncio.wait(pending, timeout=max(2.0, grace))
        for task in pending:
            # The lease expires and recovery marks the run interrupted.
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    # Claim loop

    async def loop(self) -> None:
        next_recovery = 0.0
        while not self.stopping:
            try:
                if monotonic() >= next_recovery:
                    if await self.store.recover_stale():
                        self.notifier.signal()
                    next_recovery = (
                        monotonic() + self.settings.workflow_recovery_seconds
                    )
                while (
                    not self.stopping
                    and len(self.active) < self.settings.workflow_max_concurrent_runs
                ):
                    claim = await self.store.claim_next(
                        self.worker_id, self.settings.workflow_lease_seconds
                    )
                    if claim is None:
                        break
                    self.launch(claim)
                self.failures = 0
                self.last_poll_at = datetime.now(UTC)
            except asyncio.CancelledError:
                raise
            except Unavailable:
                self.failures += 1
                if self.failures in (1, 10) or self.failures % 100 == 0:
                    logger.warning("Workflow worker cannot reach the database.")
            except Exception:  # noqa: BLE001 - the loop must survive defects
                self.failures += 1
                logger.exception("Workflow worker loop failed")
            delay = (
                self.settings.workflow_poll_seconds * min(2**self.failures, 30)
                if self.failures
                else self.settings.workflow_poll_seconds
            )
            self.wake_event.clear()
            try:
                await asyncio.wait_for(self.wake_event.wait(), delay)
            except TimeoutError:
                pass

    def launch(self, claim: ClaimedRun) -> None:
        active = ActiveRun(claim=claim)
        self.active[claim.id] = active
        active.task = asyncio.create_task(self.execute(active), name=f"run-{claim.id}")
        self.notifier.signal()

    # Execution

    def begin_cancel(self, active: ActiveRun) -> None:
        if active.cancel_requested or active.workflow is None:
            return
        active.cancel_requested = True
        workflow = active.workflow
        workflow.events.emit(
            "workflow.cancellation_requested", workflow.state.stage, data={}
        )
        workflow.cancel()

    async def execute(self, active: ActiveRun) -> None:
        claim = active.claim
        flusher = None
        try:
            try:
                workflow = self.build(claim)
            except Exception as exc:  # noqa: BLE001 - recorded as a failed run
                logger.error("Run %s could not start: %s", claim.id, type(exc).__name__)
                await self.fail_before_start(active, exc)
                return
            active.workflow = workflow
            workflow.events.add_callback(
                lambda event: (active.pending.append(event), active.dirty.set())
            )
            flusher = asyncio.create_task(self.flush_loop(active))
            result = await workflow.run()
            flusher.cancel()
            await asyncio.gather(flusher, return_exceptions=True)
            flusher = None
            if active.interrupted:
                workflow.events.emit(
                    "workflow.interrupted",
                    workflow.state.stage,
                    data={
                        "status": "interrupted",
                        "reason": "application_shutdown",
                        "repeated": False,
                    },
                )
            await self.finish(active, result)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - logged; lease expiry recovers the run
            logger.exception("Run %s execution failed in the manager", claim.id)
        finally:
            if flusher is not None:
                flusher.cancel()
                await asyncio.gather(flusher, return_exceptions=True)
            self.active.pop(claim.id, None)
            self.notifier.signal()
            self.wake()

    def build(self, claim: ClaimedRun) -> CourtroomWorkflow:
        config = claim.config
        if config.run_id != claim.id:
            raise ValueError("The stored configuration names a different run.")
        return CourtroomWorkflow(
            WorkflowInput(dossier=claim.dossier, config=config),
            self.settings,
            corpus=self.corpus_factory(),
            provider_factory=self.provider_factory,
            runner=self.runner,
            events=EventBus(claim.id, start_sequence=claim.last_sequence),
        )

    def collect(self, active: ActiveRun) -> Progress:
        """Snapshot unsaved records. Synchronous, so it is consistent."""
        workflow = active.workflow
        state = workflow.state
        executions = list(enumerate(state.executions))[active.saved_executions :]
        submissions = [
            (index, sub)
            for index, sub in enumerate(state.submissions.values())
            if sub.submission_id not in active.saved_submissions
        ]
        return Progress(
            events=list(active.pending),
            executions=executions,
            submissions=submissions,
            stage=state.stage,
            usage=workflow.ledger.snapshot(),
            acknowledge_cancel=active.cancel_requested,
        )

    @staticmethod
    def mark_saved(active: ActiveRun, progress: Progress) -> None:
        if progress.events:
            active.saved_sequence = max(
                active.saved_sequence, *(e.sequence for e in progress.events)
            )
        del active.pending[: len(progress.events)]
        active.saved_executions += len(progress.executions)
        active.saved_submissions.update(
            s.submission_id for _, s in progress.submissions
        )
        active.last_saved = monotonic()

    async def flush_loop(self, active: ActiveRun) -> None:
        lease = self.settings.workflow_lease_seconds
        interval = self.settings.workflow_flush_seconds
        beat = lease / 3
        while True:
            try:
                await asyncio.wait_for(active.dirty.wait(), interval)
            except TimeoutError:
                pass
            if not active.dirty.is_set() and monotonic() - active.last_saved < beat:
                continue
            active.dirty.clear()
            progress = self.collect(active)
            try:
                control = await self.store.save_progress(
                    active.claim.id, self.worker_id, progress, lease
                )
            except Unavailable:
                if monotonic() - active.last_saved > lease:
                    # Ownership can no longer be proven: stop doing work.
                    logger.warning("Run %s lost its lease; stopping", active.claim.id)
                    active.lost = True
                    active.workflow.cancel()
                    return
                active.dirty.set()
                await asyncio.sleep(min(1.0, beat))
                continue
            except Exception:  # noqa: BLE001 - never keep running unrecorded
                logger.exception("Run %s progress could not be saved", active.claim.id)
                active.persist_error = True
                active.workflow.cancel()
                return
            self.apply(active, progress, control)

    def apply(self, active: ActiveRun, progress: Progress, control: Control) -> None:
        if not control.owned:
            logger.warning("Run %s is no longer owned by this worker", active.claim.id)
            active.lost = True
            active.workflow.cancel()
            return
        self.mark_saved(active, progress)
        self.notifier.signal()
        if control.status == "cancellation_requested":
            self.begin_cancel(active)

    async def finish(self, active: ActiveRun, result: WorkflowResult) -> None:
        if active.lost:
            return
        if active.persist_error:
            await self.fail_persistence(active)
            return
        workflow = active.workflow
        report = result.report
        status = persisted_status(result.status, interrupted=active.interrupted)
        error_code = error_message = None
        if status in {"failed", "partial", "budget_exhausted", "interrupted"}:
            critical = [r for r in result.limitations if r.severity == "critical"]
            if active.interrupted:
                error_code = "interrupted"
                error_message = (
                    "The application shut down while the run was active. Partial "
                    "records are preserved; the run was not repeated."
                )
            elif critical:
                error_code, error_message = critical[0].code[:40], critical[0].detail
        terminal = Terminal(
            status=status,
            termination_reason="application_shutdown"
            if active.interrupted
            else result.termination_reason,
            error_code=error_code,
            error_message=error_message,
            outcome=outcome(result, workflow, active),
            report=report,
            markdown=render_markdown(report) if report else None,
            authorities=[a.model_dump(mode="json") for a in report.authorities]
            if report
            else [],
        )
        for attempt in range(4):
            progress = self.collect(active)
            try:
                saved = await self.store.finish_run(
                    active.claim.id, self.worker_id, progress, terminal
                )
            except Unavailable:
                await asyncio.sleep(0.5 * 2**attempt)
                continue
            if saved:
                self.mark_saved(active, progress)
            else:
                logger.warning(
                    "Run %s finished after losing ownership", active.claim.id
                )
            return
        logger.error(
            "Run %s terminal state could not be saved; recovery will mark it "
            "interrupted",
            active.claim.id,
        )

    async def fail_persistence(self, active: ActiveRun) -> None:
        """Close a run whose records could not be written. Unsaved records
        are not persisted; the terminal event keeps the sequence contiguous."""
        claim = active.claim
        sequence = max(active.saved_sequence, claim.last_sequence) + 1
        event = control_event(
            claim.id,
            sequence,
            "workflow.failed",
            active.workflow.state.stage,
            {"status": "failed", "error_code": "persistence_error"},
        )
        terminal = Terminal(
            status="failed",
            termination_reason="critical_failure",
            error_code="persistence_error",
            error_message="Workflow records could not be saved; the run was "
            "stopped. Records saved before the error are preserved.",
            outcome={"workflow_status": "failed", "persistence_error": True},
        )
        try:
            await self.store.finish_run(
                claim.id, self.worker_id, Progress(events=[event]), terminal
            )
        except Exception:  # noqa: BLE001 - lease expiry recovers the run
            logger.exception("Run %s failure could not be saved", claim.id)

    async def fail_before_start(self, active: ActiveRun, exc: Exception) -> None:
        claim = active.claim
        event = control_event(
            claim.id,
            claim.last_sequence + 1,
            "workflow.failed",
            "pending",
            {"status": "failed", "error_code": "invalid_configuration"},
        )
        terminal = Terminal(
            status="failed",
            termination_reason="critical_failure",
            error_code="invalid_configuration",
            error_message=f"The run could not start ({type(exc).__name__}).",
            outcome={"workflow_status": "failed"},
        )
        try:
            await self.store.finish_run(
                claim.id, self.worker_id, Progress(events=[event]), terminal
            )
        except Unavailable:
            logger.error("Run %s failure could not be saved", claim.id)


def outcome(result: WorkflowResult, workflow: CourtroomWorkflow, active) -> dict:
    """Observed execution facts for the manifest's reproducibility record."""
    executions = result.executions
    report = result.report
    codes = sorted({code for e in executions for code in e.coverage_codes})
    cancellation = None
    if active.cancel_requested:
        cancellation = (
            "cancelled"
            if result.status == "cancelled"
            else "completed_before_acknowledgement"
        )
    return {
        "workflow_status": result.status,
        "termination_reason": result.termination_reason,
        "final_analysis_status": report.final_analysis.status if report else None,
        "stages": result.stages,
        "actual_providers": sorted({e.provider for e in executions if e.provider}),
        "actual_models": sorted({e.model for e in executions if e.model}),
        "prompt_versions": sorted(
            {e.prompt_version for e in executions if e.prompt_version}
        ),
        "executions_by_status": dict(Counter(e.status for e in executions)),
        "usage": result.budget.model_dump(mode="json"),
        "retrieved_authorities": [
            a.model_dump(mode="json", exclude={"cited_by"}) for a in report.authorities
        ]
        if report
        else [],
        "coverage_codes": codes,
        "historical_source_gaps": sorted(set(codes) & HISTORICAL_GAPS),
        "limitations": [row.code for row in result.limitations],
        "event_count": workflow.events.sequence,
        "dropped_events": result.dropped_events,
        "cancellation": cancellation,
        "interruption": "application_shutdown" if active.interrupted else None,
    }
