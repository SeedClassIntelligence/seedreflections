"""Thread-safe and async-safe per-workspace Server-Sent Events (SSE) bus.

Allows background import/analysis workers (threads) and async FastAPI endpoints
to publish real-time progress, agent token deltas, tool traces, and permission
cards strictly scoped by workspace_id so one tenant never sees another's events.
"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncIterator


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class WorkspaceEvent:
    id: str
    workspace_id: str
    event_type: str
    payload: dict[str, Any]
    created_at: str

    def format_sse(self) -> str:
        body = json.dumps(
            {
                "id": self.id,
                "type": self.event_type,
                "payload": self.payload,
                "created_at": self.created_at,
            },
            ensure_ascii=False,
        )
        return f"id: {self.id}\nevent: {self.event_type}\ndata: {body}\n\n"


class WorkspaceEventBus:
    """In-process pub/sub fan-out scoped by workspace_id with ring history."""

    def __init__(self, max_queue_size: int = 256, history_limit: int = 50):
        self.import_wakeup: threading.Event | None = None
        self._max_queue_size = max_queue_size
        self._history_limit = history_limit
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[WorkspaceEvent]]]] = defaultdict(list)
        self._history: dict[str, list[WorkspaceEvent]] = defaultdict(list)

    def publish(self, workspace_id: str, event_type: str, payload: dict[str, Any]) -> WorkspaceEvent:
        event = WorkspaceEvent(
            id=uuid.uuid4().hex,
            workspace_id=workspace_id,
            event_type=event_type,
            payload=dict(payload),
            created_at=_now(),
        )
        with self._lock:
            hist = self._history[workspace_id]
            hist.append(event)
            if len(hist) > self._history_limit:
                del hist[:-self._history_limit]
            targets = list(self._subscribers.get(workspace_id, ()))

        if self.import_wakeup is not None and event_type in ("archive.updated", "import.completed"):
            self.import_wakeup.set()
        for loop, queue in targets:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(self._enqueue_nowait, queue, event)
            except RuntimeError:
                pass
        return event

    @staticmethod
    def _enqueue_nowait(queue: asyncio.Queue[WorkspaceEvent], event: WorkspaceEvent) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pass

    def recent(self, workspace_id: str, limit: int = 20) -> list[WorkspaceEvent]:
        with self._lock:
            return list(self._history.get(workspace_id, ())[-max(1, limit):])

    async def subscribe(self, workspace_id: str, *, replay_recent: int = 0) -> AsyncIterator[WorkspaceEvent]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[WorkspaceEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        with self._lock:
            replay = list(self._history.get(workspace_id, ())[-replay_recent:]) if replay_recent > 0 else []
            self._subscribers[workspace_id].append((loop, queue))
        try:
            for item in replay:
                yield item
            while True:
                event = await queue.get()
                yield event
        finally:
            with self._lock:
                subs = self._subscribers.get(workspace_id)
                if subs:
                    self._subscribers[workspace_id] = [(l, q) for l, q in subs if q is not queue]
