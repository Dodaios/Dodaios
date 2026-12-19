"""Tell the chat which memory lines a turn's prompt carried.

The lines come from the prompt that was handed to the model
(:mod:`dodaios.memory.vault.attached`). One ``memories_used`` event is stored
with the session, and the thread draws it under the person's message. An
empty ``lines`` list means the lookup attached nothing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import Token
from typing import Any

from dodaios.agent_chat.events import make_event
from dodaios.memory.vault.attached import close_sent_memories, watch_sent_memories

log = logging.getLogger(__name__)

_TASKS: set[asyncio.Task[None]] = set()


def memories_used_event(turn_id: str, lines: tuple[str, ...]) -> dict[str, Any]:
    """The event that carries one turn's attached memory lines."""
    return make_event("memories_used", {"turn_id": turn_id, "lines": list(lines)})


async def drain_memories_used() -> None:
    """Finish writes already scheduled, so ``turn_finished`` stays the last event."""
    pending = tuple(_TASKS)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def schedule_memories_used(
    emit: Callable[[dict[str, Any]], Awaitable[None]],
    turn_id: str,
    lines: tuple[str, ...],
) -> None:
    """Store ``lines`` for ``turn_id`` without waiting on the write.

    Called from the prompt path. The write rides on the loop so a slow disk
    cannot hold the model call, and a failure is logged rather than raised.
    """
    event = memories_used_event(turn_id, lines)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.debug("memories_used: no running loop, lines not stored")
        return
    task = loop.create_task(_emit(emit, event), name="memories-used")
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def _emit(emit: Callable[[dict[str, Any]], Awaitable[None]], event: dict[str, Any]) -> None:
    try:
        await emit(event)
    except Exception:  # noqa: BLE001  # broad-except: the receipt must not break the turn
        log.debug("memories_used: could not store the lines", exc_info=True)


def open_memory_watch(
    source: str,
    emit: Callable[[dict[str, Any]], Awaitable[None]],
    turn_id: str,
) -> Token[Any]:
    """Listen for prompts of ``source`` and store their memory lines on ``turn_id``."""

    def on_lines(lines: tuple[str, ...]) -> None:
        schedule_memories_used(emit, turn_id, lines)

    return watch_sent_memories(source, on_lines)


def close_memory_watch(token: Token[Any]) -> None:
    """Stop the watch :func:`open_memory_watch` started."""
    close_sent_memories(token)


__all__ = [
    "close_memory_watch",
    "drain_memories_used",
    "memories_used_event",
    "open_memory_watch",
    "schedule_memories_used",
]
