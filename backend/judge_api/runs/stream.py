"""Server-Sent Events over persisted workflow events.

Events are always read from PostgreSQL, so replay, live delivery and
reconnection follow one path and memory stays bounded to one page per
subscriber. An in-process notifier wakes readers early; polling covers
missed signals and other processes. Delivery is at-least-once: a client may
receive an event twice around a reconnection and should deduplicate by the
SSE ``id`` (the run's sequence number) or the ``event_id`` in the payload.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from time import monotonic
from uuid import UUID

from judge_api.orchestration.schemas import WorkflowEvent
from judge_api.persistence.store import Store, Unavailable
from judge_api.runs.manager import RunNotifier
from judge_api.runs.schemas import TERMINAL_STATUSES

logger = logging.getLogger(__name__)
RETRY_MS = 3000


def format_event(event: WorkflowEvent) -> str:
    data = json.dumps(event.model_dump(mode="json"), separators=(",", ":"))
    return f"id: {event.sequence}\ndata: {data}\n\n"


def format_named(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


async def event_stream(
    store: Store,
    notifier: RunNotifier,
    run_id: UUID,
    after: int,
    *,
    page: int,
    heartbeat: float,
    poll: float,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> AsyncIterator[str]:
    """Replay events after ``after``, follow live events, end at a terminal run.

    A slow client only slows its own generator: the workflow writes to
    PostgreSQL and never waits for subscribers.
    """
    yield f"retry: {RETRY_MS}\n\n"
    last_sent = monotonic()
    while True:
        if await is_disconnected():
            return
        try:
            events, status = await store.list_events(run_id, after, page)
        except Unavailable:
            yield format_named("error", {"code": "unavailable", "retry": True})
            await asyncio.sleep(poll)
            continue
        for event in events:
            yield format_event(event)
            after = event.sequence
        if events:
            last_sent = monotonic()
            if len(events) == page:
                continue
        elif status in TERMINAL_STATUSES:
            # Terminal status and terminal events commit together, so nothing
            # remains after an empty page read under a terminal status.
            yield format_named(
                "end", {"run_id": str(run_id), "status": status, "last_sequence": after}
            )
            return
        if monotonic() - last_sent >= heartbeat:
            yield ": heartbeat\n\n"
            last_sent = monotonic()
        remaining = max(0.0, heartbeat - (monotonic() - last_sent))
        await notifier.wait(min(poll, remaining) or poll)
