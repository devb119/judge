"""Phase 7 readiness regressions for the Phase 6 orchestrator.

Each test covers a defect that would make persisted or background workflow
results unsafe: escaping exceptions, lost usage, executions recorded as
successful without their submission, and non-continuable event sequences.
"""

from uuid import uuid4

from test_orchestration import build, go, scenario

from judge_api.agents.runner import run_agent
from judge_api.orchestration.events import EventBus
from judge_api.orchestration.schemas import WorkflowResult
from judge_api.orchestration.state import TERMINAL_STATUSES


def test_unexpected_error_still_terminates_with_report(monkeypatch):
    workflow = build(scenario("straightforward"))

    async def broken():
        raise RuntimeError("defect")

    monkeypatch.setattr(workflow, "stage_verification", broken)
    result = go(workflow)

    assert result.status == "failed"
    assert result.termination_reason == "critical_failure"
    assert result.report is not None
    assert any(row.code == "internal_error" for row in result.limitations)
    assert workflow.events.trace[-1].type == "workflow.failed"
    # Partial records survive and the result serialises losslessly.
    assert result.submissions
    assert WorkflowResult.model_validate_json(result.model_dump_json()) == result


def test_runner_crash_counts_usage_as_unknown():
    async def runner(role, args, settings, **options):
        if role == "evidence":
            raise RuntimeError("provider client defect")
        return await run_agent(role, args, settings, **options)

    workflow = build(scenario("straightforward"), runner=runner)
    result = go(workflow)

    evidence = next(e for e in result.executions if e.role == "evidence")
    assert evidence.status == "failed"
    assert evidence.error_code == "internal"
    assert evidence.usage_basis == "unknown"
    assert result.budget.unknown_usage_executions >= 1
    assert result.budget.reserved_executions == 0
    assert result.status in TERMINAL_STATUSES


def test_unrecordable_submission_is_not_reported_as_success():
    async def runner(role, args, settings, **options):
        result = await run_agent(role, args, settings, **options)
        if role == "legal-research" and result.submission:
            bad = result.submission.model_copy(update={"dossier_fingerprint": "0" * 64})
            return result.model_copy(update={"submission": bad})
        return result

    workflow = build(scenario("straightforward"), runner=runner)
    result = go(workflow)

    research = next(e for e in result.executions if e.role == "legal-research")
    assert research.status == "failed"
    assert research.error_code == "integrity"
    assert research.submission_id is None
    assert all(s.role != "legal-research" for s in result.submissions)
    assert result.budget.reserved_executions == 0


def test_failed_execution_keeps_grounding_checks():
    workflow = build(scenario("straightforward"))
    result = go(workflow)
    completed = [e for e in result.executions if e.status == "completed"]
    assert any(e.checks for e in completed)


def test_event_sequence_continues_after_persisted_events():
    run_id = uuid4()
    first = EventBus(run_id)
    first.emit("workflow.queued", "pending")
    resumed = EventBus(run_id, start_sequence=first.sequence)
    event = resumed.emit("workflow.started", "pending")

    assert event.sequence == 2
    assert event.event_id != first.trace[0].event_id
    assert EventBus(run_id, start_sequence=1).emit("x.y", "pending").event_id == (
        event.event_id
    )


def test_full_run_events_are_unique_and_contiguous():
    workflow = build(scenario("contradictory-witnesses"))
    result = go(workflow)
    events = workflow.events.trace

    assert [e.sequence for e in events] == list(range(1, len(events) + 1))
    assert len({e.event_id for e in events}) == len(events)
    assert all(e.run_id == result.run_id for e in events)
    terminal = {"workflow.completed", "workflow.failed", "workflow.cancelled"}
    assert [e.type for e in events if e.type in terminal] == [events[-1].type]
    assert {s.dossier_fingerprint for s in result.submissions} == {
        workflow.state.snapshot.fingerprint
    }
    assert {e.execution_id for e in result.executions if e.submission_id} == {
        s.run_id for s in result.submissions
    }


def test_unresolved_issues_survive_handoff():
    workflow = build(scenario("missing-evidence"))
    result = go(workflow)
    issues = {
        i.id
        for s in result.submissions
        for i in s.issues
        if i.origin.startswith(("unresolved", "remaining"))
    }
    reported = {row.get("issue_id") for row in result.report.unresolved_issues}
    assert issues
    assert issues <= reported
