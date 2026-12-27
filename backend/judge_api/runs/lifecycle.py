"""Legal workflow run transitions. Terminal runs never run again.

The same table is enforced by the ``judge_check_run_update`` trigger in
migration 0005, so the database rejects an illegal transition even when
application code is wrong.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid5

from judge_api.orchestration.schemas import WorkflowConfig, WorkflowEvent
from judge_api.runs.schemas import TERMINAL_STATUSES

INTERRUPTED_MESSAGE = (
    "The worker stopped before the run finished. Partial records are preserved "
    "and the run was not repeated; start a rerun to execute it again."
)

TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelled"}),
    "running": frozenset({"cancellation_requested", *TERMINAL_STATUSES}),
    "cancellation_requested": frozenset(TERMINAL_STATUSES),
    **{status: frozenset() for status in TERMINAL_STATUSES},
}


class InvalidRunTransition(RuntimeError):
    pass


def check_transition(old: str, new: str) -> None:
    if old == new:
        return
    if new not in TRANSITIONS[old]:
        raise InvalidRunTransition(f"A run cannot move from {old} to {new}.")


def persisted_status(workflow_status: str, *, interrupted: bool = False) -> str:
    """Map a Phase 6 terminal status to the persisted run status.

    A run stopped by application shutdown is ``interrupted``, not
    ``cancelled``: nobody asked for it to stop. A run that completed before
    its cancellation request was acknowledged keeps its completed status.
    """
    if interrupted:
        return "interrupted"
    if workflow_status not in TERMINAL_STATUSES:
        return "failed"
    return workflow_status


def control_event(
    run_id: UUID,
    sequence: int,
    type: str,
    stage: str,
    data: dict,
    timestamp: datetime | None = None,
) -> WorkflowEvent:
    """A lifecycle event written outside the orchestrator (queue, cancel,
    interruption). Identifiers follow the orchestrator's scheme."""
    return WorkflowEvent(
        event_id=uuid5(run_id, f"event:{sequence}"),
        run_id=run_id,
        sequence=sequence,
        timestamp=timestamp or datetime.now(UTC),
        type=type,
        stage=stage,
        data=data,
    )


def queued_data(
    config: WorkflowConfig, revision_number: int, fingerprint: str, rerun_of
) -> dict:
    return {
        "profile": config.profile,
        "mode": config.mode,
        "provider": config.provider,
        "revision_number": revision_number,
        "dossier_fingerprint": fingerprint,
        "rerun_of": str(rerun_of) if rerun_of else None,
    }
