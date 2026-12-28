"""REST and SSE endpoints for durable workflow runs."""

import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse, StreamingResponse

from judge_api.agents.registry import PROMPT_VERSION
from judge_api.agents.schemas import Role, TaskKind
from judge_api.http import (
    StoreDep,
    page_limit,
    require_access,
    settings_of,
    token_verified,
)
from judge_api.orchestration.schemas import ProfileName, WorkflowConfig
from judge_api.persistence.store import NewRun, Store
from judge_api.runs.config import (
    CONFIG_VERSION,
    CaseFacts,
    build_manifest,
    check_permissions,
    request_digest,
    resolve_config,
)
from judge_api.runs.export import bundle
from judge_api.runs.schemas import (
    TERMINAL_STATUSES,
    CancelResult,
    EventPage,
    ExecutionDetail,
    ExecutionSummary,
    Overview,
    ReportEnvelope,
    RunCreate,
    RunDetail,
    RunFilters,
    RunPage,
    RunRerun,
    RunStatus,
    SubmissionPage,
)
from judge_api.runs.stream import event_stream

router = APIRouter(tags=["Workflow runs"], dependencies=[Depends(require_access)])
IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    ),
]
MAX_EXPORT_EVENTS = 50_000
CANCEL_NOTES = {
    "cancelled": "The queued run was cancelled before execution.",
    "requested": "Cancellation was requested. It is cooperative: running agents "
    "stop at the next opportunity. Provider requests already sent may still "
    "incur usage and charges.",
    "already_requested": "Cancellation was already requested.",
    "terminal": "The run had already finished; nothing was changed.",
}


def manager_of(request: Request):
    return request.app.state.manager


async def start_run(
    request: Request,
    store: Store,
    *,
    case_id: UUID,
    revision_id: UUID | None,
    config: WorkflowConfig,
    idempotency_key: str | None,
    rerun_of: UUID | None = None,
) -> tuple[RunDetail, bool]:
    settings = settings_of(request)
    case = await store.get_case(case_id)
    revision_id = revision_id or case.current_revision_id
    if revision_id is None:
        raise HTTPException(409, "The case has no revision to run.")
    revision = await store.get_revision(case_id, revision_id)
    config = resolve_config(config, settings)
    facts = CaseFacts(case.classification, case.research_use, case.status)
    check_permissions(
        config,
        facts,
        revision.dossier,
        settings,
        token_verified=token_verified(request),
    )
    manifest = build_manifest(
        config=config,
        case_id=case_id,
        revision_id=revision.id,
        revision_number=revision.number,
        fingerprint=revision.dossier_fingerprint,
        schema_version=revision.schema_version,
        case=facts,
        settings=settings,
        corpus_versions=await store.corpus_versions(),
    )
    detail, created = await store.create_run(
        NewRun(
            id=uuid4(),
            case_id=case_id,
            revision_id=revision.id,
            rerun_of=rerun_of,
            config=config,
            config_version=CONFIG_VERSION,
            prompt_version=PROMPT_VERSION,
            manifest=manifest,
            request_digest=request_digest(revision.id, config),
            idempotency_key=idempotency_key,
            max_queued=settings.workflow_max_queued_runs,
            expected_classification=case.classification,
            expected_research_use=case.research_use,
        )
    )
    if created:
        manager_of(request).wake()
    return detail, created


def accepted(detail: RunDetail, created: bool, response: Response) -> RunDetail:
    response.status_code = 202
    response.headers["Location"] = f"/api/v1/runs/{detail.id}"
    if not created:
        response.headers["Idempotent-Replayed"] = "true"
    return detail


@router.post("/cases/{case_id}/runs", status_code=202)
async def create_run(
    case_id: UUID,
    data: RunCreate,
    request: Request,
    response: Response,
    store: StoreDep,
    idempotency_key: IdempotencyKey = None,
) -> RunDetail:
    """Queue a workflow on one immutable revision and return immediately.

    The run executes in the background. Reusing an ``Idempotency-Key`` with an
    identical request returns the original run; with a different request it
    is rejected with 409.
    """
    detail, created = await start_run(
        request,
        store,
        case_id=case_id,
        revision_id=data.revision_id,
        config=data.config,
        idempotency_key=idempotency_key,
    )
    return accepted(detail, created, response)


def run_filters(**values) -> RunFilters:
    return RunFilters(**values)


@router.get("/cases/{case_id}/runs")
async def list_case_runs(
    case_id: UUID,
    request: Request,
    store: StoreDep,
    status: RunStatus | None = None,
    profile: ProfileName | None = None,
    mode: Literal["assistance", "research"] | None = None,
    provider: Literal["mock", "openai"] | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> RunPage:
    await store.get_case(case_id)
    filters = run_filters(
        case_id=case_id,
        status=status,
        profile=profile,
        mode=mode,
        provider=provider,
        created_from=created_from,
        created_to=created_to,
    )
    return await store.list_runs(filters, page_limit(request, limit), offset)


@router.get("/overview", tags=["Workflow runs"])
async def overview(store: StoreDep) -> Overview:
    """Exact case, run and report counts for the dashboard (no records)."""
    return await store.overview()


@router.get("/runs")
async def list_runs(
    request: Request,
    store: StoreDep,
    case_id: UUID | None = None,
    status: RunStatus | None = None,
    profile: ProfileName | None = None,
    mode: Literal["assistance", "research"] | None = None,
    provider: Literal["mock", "openai"] | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> RunPage:
    """List run summaries, newest first, without transcripts."""
    filters = run_filters(
        case_id=case_id,
        status=status,
        profile=profile,
        mode=mode,
        provider=provider,
        created_from=created_from,
        created_to=created_to,
    )
    return await store.list_runs(filters, page_limit(request, limit), offset)


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, store: StoreDep) -> RunDetail:
    return await store.get_run(run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: UUID, request: Request, response: Response, store: StoreDep
) -> CancelResult:
    """Cancel a queued run, or request cooperative cancellation of a running
    one. Repeated requests are idempotent."""
    detail, outcome = await store.request_cancel(run_id)
    if outcome in {"requested", "already_requested"}:
        manager_of(request).request_cancel(run_id)
        response.status_code = 202
    return CancelResult(outcome=outcome, note=CANCEL_NOTES[outcome], run=detail)


@router.post("/runs/{run_id}/rerun", status_code=202)
async def rerun(
    run_id: UUID,
    data: RunRerun,
    request: Request,
    response: Response,
    store: StoreDep,
    idempotency_key: IdempotencyKey = None,
) -> RunDetail:
    """Create a new run from an earlier run. The earlier run is unchanged."""
    source = await store.get_run(run_id)
    if source.status not in TERMINAL_STATUSES:
        raise HTTPException(409, "Only finished runs can be rerun.")
    # Without overrides the rerun keeps the original resolved configuration,
    # including its budgets; it gets its own identifier and manifest.
    config = data.config or WorkflowConfig.model_validate(
        source.config.model_dump(mode="json") | {"run_id": None}
    )
    detail, created = await start_run(
        request,
        store,
        case_id=source.case_id,
        revision_id=None if data.use_current_revision else source.revision_id,
        config=config,
        idempotency_key=idempotency_key,
        rerun_of=source.id,
    )
    return accepted(detail, created, response)


# Execution records


@router.get("/runs/{run_id}/agents")
async def list_agents(run_id: UUID, store: StoreDep) -> list[ExecutionSummary]:
    return await store.list_executions(run_id)


@router.get("/runs/{run_id}/agents/{agent_run_id}")
async def get_agent(
    run_id: UUID, agent_run_id: UUID, store: StoreDep
) -> ExecutionDetail:
    return await store.get_execution(run_id, agent_run_id)


@router.get("/runs/{run_id}/submissions")
async def list_submissions(
    run_id: UUID,
    request: Request,
    store: StoreDep,
    role: Role | None = None,
    kind: TaskKind | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> SubmissionPage:
    return await store.list_submissions(
        run_id, role, kind, page_limit(request, limit), offset
    )


@router.get("/runs/{run_id}/events")
async def list_events(
    run_id: UUID,
    request: Request,
    store: StoreDep,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=5000)] = 200,
) -> EventPage:
    """Persisted events after sequence ``after``, in order."""
    limit = min(limit, settings_of(request).event_page_limit)
    events, status = await store.list_events(run_id, after, limit)
    return EventPage(
        run_id=run_id,
        items=events,
        next_after=events[-1].sequence if events else after,
        has_more=len(events) == limit,
        run_status=status,
        terminal=status in TERMINAL_STATUSES,
    )


async def all_events(store: Store, run_id: UUID, page: int) -> list:
    events, after = [], 0
    while len(events) < MAX_EXPORT_EVENTS:
        batch, _ = await store.list_events(run_id, after, page)
        events.extend(batch)
        if len(batch) < page:
            break
        after = batch[-1].sequence
    return events


@router.get(
    "/runs/{run_id}/events.jsonl",
    response_class=PlainTextResponse,
    responses={200: {"content": {"application/x-ndjson": {}}}},
)
async def export_events(run_id: UUID, request: Request, store: StoreDep):
    """Download the persisted event trace as JSON Lines."""
    events = await all_events(store, run_id, settings_of(request).event_page_limit)
    body = "".join(
        json.dumps(e.model_dump(mode="json"), separators=(",", ":")) + "\n"
        for e in events
    )
    return Response(
        body,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="run-{run_id}-events.jsonl"'
        },
    )


def resume_point(value: str | None) -> int | UUID | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:
        return UUID(value)
    except ValueError as exc:
        raise HTTPException(
            400, "Last-Event-ID must be a sequence or event ID."
        ) from exc


@router.get(
    "/runs/{run_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream(
    run_id: UUID,
    request: Request,
    store: StoreDep,
    after: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[
        str | None, Header(alias="Last-Event-ID", max_length=64)
    ] = None,
):
    """Stream persisted and live workflow events as Server-Sent Events.

    Each event's SSE ``id`` is its sequence number. Reconnect with
    ``Last-Event-ID`` (or ``after``) to resume. Delivery is at-least-once;
    deduplicate by ``id``. The stream ends with an ``end`` event once the run
    is terminal. Disconnecting never cancels the run.
    """
    settings = settings_of(request)
    await store.get_run(run_id)
    resume = resume_point(last_event_id)
    if isinstance(resume, UUID):
        sequence = await store.event_sequence(run_id, resume)
        if sequence is None:
            raise HTTPException(
                400, "Last-Event-ID does not name an event of this run."
            )
        resume = sequence
    start = max(after, resume or 0)
    return StreamingResponse(
        event_stream(
            store,
            request.app.state.manager.notifier,
            run_id,
            start,
            page=min(200, settings.event_page_limit),
            heartbeat=settings.sse_heartbeat_seconds,
            poll=settings.sse_poll_seconds,
            is_disconnected=request.is_disconnected,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Reports and exports


@router.get("/runs/{run_id}/report")
async def get_report(run_id: UUID, store: StoreDep) -> ReportEnvelope:
    """The exact structured report stored when the run finished."""
    envelope, _ = await store.get_report(run_id)
    return envelope


@router.get(
    "/runs/{run_id}/report.md",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/markdown": {}}}},
)
async def get_report_markdown(run_id: UUID, store: StoreDep):
    """The deterministic Markdown rendering stored with the report."""
    envelope, markdown = await store.get_report(run_id)
    return Response(
        markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="run-{run_id}-report.md"',
            "X-Report-SHA256": envelope.markdown_sha256,
        },
    )


@router.get(
    "/runs/{run_id}/bundle",
    response_class=Response,
    responses={200: {"content": {"application/json": {}}}},
)
async def get_bundle(run_id: UUID, request: Request, store: StoreDep):
    """A research execution bundle with the revision snapshot, manifest,
    structured agent outputs, findings, report, usage and events."""
    parts = await store.run_parts(run_id)
    events = await all_events(store, run_id, settings_of(request).event_page_limit)
    return Response(
        json.dumps(bundle(parts, events), indent=2, sort_keys=True),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="run-{run_id}-bundle.json"'
        },
    )
