"""Typed EventBus notifications and per-session live WebSocket event broker.

All EventBus payloads are lightweight immutable dataclasses (zero large text or
binary blobs). Per-session streaming uses bounded ``asyncio.Queue`` instances
so a slow browser tab drops cleanly and triggers a ``seq``-based resync instead
of stalling active turns.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from dodaios.agent_studio.models import AgentEvent
from dodaios.core.bus import EventBus
from dodaios.core.events import Event

log = logging.getLogger(__name__)

#: Default per-subscriber bounded queue depth before signalling a resync drop.
DEFAULT_SUBSCRIBER_QUEUE_SIZE = 256


@dataclass(frozen=True, slots=True)
class AgentStudioAttentionChanged(Event):
    """Lightweight global badge notification for the Agents rail and overview."""

    topic: str = "agent.attention_changed"
    pending_approvals: int = 0
    failed_sessions: int = 0
    running_sessions: int = 0


@dataclass(frozen=True, slots=True)
class AgentApprovalNeeded(Event):
    """Lightweight notification emitted when a session pauses on a tool approval."""

    topic: str = "agent.approval_needed"
    agent_id: str = ""
    session_id: str = ""
    approval_id: str = ""
    tool_name: str = ""
    summary: str = ""


class SessionEventBroker:
    """In-memory pub/sub fan-out for per-session live ``AgentEvent`` frames."""

    def __init__(self, *, max_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_SIZE) -> None:
        self._max_queue_size = max(16, int(max_queue_size))
        self._subscribers: dict[str, set[asyncio.Queue[AgentEvent | None]]] = defaultdict(set)

    def subscribe(
        self, session_id: str
    ) -> tuple[asyncio.Queue[AgentEvent | None], Callable[[], None]]:
        """Register a bounded queue for *session_id* and return ``(queue, unsubscribe)``."""
        queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue(maxsize=self._max_queue_size)
        bucket = self._subscribers[session_id]
        bucket.add(queue)

        def unsubscribe() -> None:
            queues = self._subscribers.get(session_id)
            if queues is not None:
                queues.discard(queue)
                if not queues:
                    self._subscribers.pop(session_id, None)

        return queue, unsubscribe

    def publish(self, event: AgentEvent) -> None:
        """Fan out *event* to all active subscribers of ``event.session_id``."""
        queues = self._subscribers.get(event.session_id)
        if not queues:
            return
        stale: list[asyncio.Queue[AgentEvent | None]] = []
        for queue in list(queues):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Signal the slow consumer to close/resync from SQLite by seq.
                log.debug(
                    "agent_studio: subscriber queue full for session %s; signalling resync",
                    event.session_id,
                )
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:  # consumer drained the queue concurrently
                    pass
                try:
                    queue.put_nowait(None)
                except asyncio.QueueFull:  # queue refilled concurrently; detached below
                    pass
                stale.append(queue)
        for queue in stale:
            queues.discard(queue)
        if not queues:
            self._subscribers.pop(event.session_id, None)

    def close_session(self, session_id: str) -> None:
        """Signal all subscribers of *session_id* to close cleanly."""
        queues = self._subscribers.pop(session_id, None)
        if not queues:
            return
        for queue in queues:
            self._push_close_sentinel(queue)

    def close_all(self) -> None:
        """Signal every active subscriber across all sessions to close cleanly."""
        for session_id in list(self._subscribers):
            self.close_session(session_id)

    def subscriber_count(self, session_id: str | None = None) -> int:
        """Return active subscriber count (for one session or globally)."""
        if session_id is not None:
            return len(self._subscribers.get(session_id, ()))
        return sum(len(qs) for qs in self._subscribers.values())

    @staticmethod
    def _push_close_sentinel(queue: asyncio.Queue[AgentEvent | None]) -> None:
        try:
            queue.put_nowait(None)
        except asyncio.QueueFull:  # evict oldest frame so close sentinel is delivered
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:  # consumer emptied queue before replacement
                pass
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:  # consumer will observe shutdown on cancellation
                pass


async def emit_attention_changed(
    bus: EventBus | None,
    *,
    pending_approvals: int,
    failed_sessions: int,
    running_sessions: int,
) -> AgentStudioAttentionChanged:
    """Publish an ``agent.attention_changed`` event on *bus* if provided."""
    event = AgentStudioAttentionChanged(
        source_layer="agent_studio",
        pending_approvals=max(0, int(pending_approvals)),
        failed_sessions=max(0, int(failed_sessions)),
        running_sessions=max(0, int(running_sessions)),
    )
    if bus is not None:
        await bus.publish(event)
    return event


async def emit_approval_needed(
    bus: EventBus | None,
    *,
    agent_id: str,
    session_id: str,
    approval_id: str,
    tool_name: str,
    summary: str,
) -> AgentApprovalNeeded:
    """Publish an ``agent.approval_needed`` event on *bus* if provided."""
    event = AgentApprovalNeeded(
        source_layer="agent_studio",
        agent_id=agent_id,
        session_id=session_id,
        approval_id=approval_id,
        tool_name=tool_name,
        summary=summary[:240],
    )
    if bus is not None:
        await bus.publish(event)
    return event


__all__ = [
    "DEFAULT_SUBSCRIBER_QUEUE_SIZE",
    "AgentApprovalNeeded",
    "AgentStudioAttentionChanged",
    "SessionEventBroker",
    "emit_approval_needed",
    "emit_attention_changed",
]
