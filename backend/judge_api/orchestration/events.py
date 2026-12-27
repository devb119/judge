"""Typed workflow events with bounded, non-blocking delivery.

Events carry identifiers, counts, statuses and error codes. They never carry
API keys, prompts, provider reasoning or evidence text.
"""

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid5

from judge_api.orchestration.schemas import WorkflowEvent

logger = logging.getLogger(__name__)
_CLOSED = object()


class Subscription:
    """Async iterator over events. Drops the oldest event when full."""

    def __init__(self, maxsize: int) -> None:
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self.dropped = 0
        self.closed = False

    def offer(self, event) -> None:
        if self.closed:
            return
        while True:
            try:
                self.queue.put_nowait(event)
                return
            except asyncio.QueueFull:
                try:
                    self.queue.get_nowait()
                    self.dropped += 1
                except asyncio.QueueEmpty:  # pragma: no cover - race guard
                    pass

    def close(self) -> None:
        self.offer(_CLOSED)
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self) -> WorkflowEvent:
        item = await self.queue.get()
        if item is _CLOSED:
            raise StopAsyncIteration
        return item


class EventBus:
    def __init__(
        self, run_id: UUID, max_trace: int = 20_000, start_sequence: int = 0
    ) -> None:
        """Sequences continue after ``start_sequence`` (events persisted earlier)."""
        if start_sequence < 0:
            raise ValueError("start_sequence must not be negative.")
        self.run_id = run_id
        self.sequence = start_sequence
        self.trace: list[WorkflowEvent] = []
        self.max_trace = max_trace
        self.truncated = 0
        self.subscribers: list[Subscription] = []
        self.callbacks: list[Callable[[WorkflowEvent], None]] = []

    def subscribe(self, maxsize: int = 256) -> Subscription:
        subscription = Subscription(maxsize)
        self.subscribers.append(subscription)
        return subscription

    def add_callback(self, callback: Callable[[WorkflowEvent], None]) -> None:
        """Register a fast, synchronous callback. A failing callback is removed."""
        self.callbacks.append(callback)

    def emit(
        self,
        type: str,
        stage: str,
        *,
        role: str | None = None,
        round: int | None = None,
        record_ids=(),
        data: dict | None = None,
    ) -> WorkflowEvent:
        self.sequence += 1
        event = WorkflowEvent(
            event_id=uuid5(self.run_id, f"event:{self.sequence}"),
            run_id=self.run_id,
            sequence=self.sequence,
            timestamp=datetime.now(UTC),
            type=type,
            stage=stage,
            role=role,
            round=round,
            record_ids=[str(item) for item in record_ids],
            data=data or {},
        )
        if len(self.trace) < self.max_trace:
            self.trace.append(event)
        else:
            self.truncated += 1
        for subscription in self.subscribers:
            subscription.offer(event)
        for callback in list(self.callbacks):
            try:
                callback(event)
            except Exception:  # noqa: BLE001 - consumers must not break the run
                logger.warning("Removed a failing workflow event callback.")
                self.callbacks.remove(callback)
        return event

    @property
    def dropped(self) -> int:
        return sum(s.dropped for s in self.subscribers) + self.truncated

    def close(self) -> None:
        for subscription in self.subscribers:
            subscription.close()

    def write_jsonl(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as target:
            for event in self.trace:
                target.write(json.dumps(event.model_dump(mode="json")) + "\n")
