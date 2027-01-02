"""Coalesced "read this view again" notices for connected windows (ADR-0049, item 7).

Several views kept themselves current by polling every few seconds even while
the window's WebSocket was connected. They now poll slowly as a fallback and
re-read when the backend says their data changed. This module is how the
backend says so: the place where the state changes calls :func:`invalidate`
with a topic, and connected windows receive one small ``UiViewInvalidated``
event per topic. The event carries no state, only the topic (and an optional
key), so the window's own read stays the single source of truth.

Cheap by design:

- Callable from any thread and from the event loop. With no window
  connected (no publisher attached) it returns at once.
- Coalesced: every topic is sent at most once per :data:`COALESCE_S`. A burst
  of changes (a workspace of twelve panes opening) becomes one notice.

The WebSocket hub attaches the publisher when the first window connects and
detaches it when the last one leaves (``server_parts/websocket.py``).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from loguru import logger

#: The Agentic-IDE state (``GET /api/agentic-ide/state``): grids, panes, tabs.
TOPIC_IDE_STATE = "ide_state"
#: The project tree (``GET /api/agentic-ide/projects``).
TOPIC_IDE_PROJECTS = "ide_projects"
#: The pane notification list (``GET /api/agentic-ide/notifications``).
TOPIC_IDE_NOTIFICATIONS = "ide_notifications"
#: The sidebar's thread groups (``GET /api/agent-chat/thread-groups``).
TOPIC_THREAD_GROUPS = "thread_groups"
#: Pinned, archived and flagged threads (``GET /api/agent-chat/thread-marks``).
TOPIC_THREAD_MARKS = "thread_marks"

#: At most one notice per topic in this window.
COALESCE_S = 0.25

Publisher = Callable[[Any], Awaitable[None]]


class _Invalidator:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._publish: Publisher | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: set[tuple[str, str]] = set()
        self._scheduled = False
        self._tasks: set[asyncio.Task[None]] = set()

    def attach(self, publish: Publisher, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._publish = publish
            self._loop = loop

    def detach(self) -> None:
        with self._lock:
            self._publish = None
            self._loop = None
            self._pending.clear()
            self._scheduled = False

    @property
    def attached(self) -> bool:
        return self._publish is not None

    def invalidate(self, topic: str, key: str = "") -> None:
        with self._lock:
            loop = self._loop
            if self._publish is None or loop is None:
                return
            self._pending.add((topic, key))
            if self._scheduled:
                return
            self._scheduled = True
        try:
            loop.call_soon_threadsafe(self._arm, loop)
        except RuntimeError as exc:
            # The loop closed (shutdown) between attach and now: nobody is left
            # to tell, and the next attach starts clean.
            logger.debug("view invalidation dropped, loop closed: {}", exc)
            with self._lock:
                self._scheduled = False
                self._pending.clear()

    def _arm(self, loop: asyncio.AbstractEventLoop) -> None:
        loop.call_later(COALESCE_S, self._flush)

    def _flush(self) -> None:
        with self._lock:
            publish = self._publish
            items = sorted(self._pending)
            self._pending.clear()
            self._scheduled = False
        if publish is None or not items:
            return
        task = asyncio.get_running_loop().create_task(self._send(publish, items))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _send(publish: Publisher, items: list[tuple[str, str]]) -> None:
        from dodaios.core.events import UiViewInvalidated

        for topic, key in items:
            try:
                await publish(
                    UiViewInvalidated(topic=topic, key=key, source_layer="core.view_invalidation")
                )
            except Exception as exc:  # broad-except: the fallback poll still delivers the change  # noqa: BLE001
                logger.warning("Could not send the {} view invalidation: {}", topic, exc)


_INVALIDATOR = _Invalidator()


def invalidate(topic: str, key: str = "") -> None:
    """Tell connected windows that ``topic`` changed. Never raises, never blocks."""
    _INVALIDATOR.invalidate(topic, key)


def attach(publish: Publisher, loop: asyncio.AbstractEventLoop) -> None:
    """Route notices onto ``publish`` (the app bus), scheduled on ``loop``."""
    _INVALIDATOR.attach(publish, loop)


def detach() -> None:
    """Stop sending notices; nobody is connected to hear them."""
    _INVALIDATOR.detach()


def attached() -> bool:
    """Whether a publisher is attached (a window is connected)."""
    return _INVALIDATOR.attached
