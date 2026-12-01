"""Carry trusted CLI turn context across the local MCP HTTP boundary.

HTTP handlers do not inherit the task that launched the CLI's ContextVars.
Only a running, app-owned turn can register its context; tool arguments and
HTTP headers cannot supply user text or promote a scheduled turn to a user.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from dodaios.core.protocols import ChatTurn, current_chat_turn
from dodaios.tasks.context import client_timezone


@dataclass(frozen=True)
class TurnContext:
    turn: ChatTurn
    timezone: str | None


_active: dict[str, TurnContext] = {}

#: session -> (its latest turn that was told more, how often). One entry per chat.
_told: dict[str, tuple[str, int]] = {}

# A remote capability cannot borrow the next turn while a catalog lookup awaits.
required_turn_id: ContextVar[str | None] = ContextVar("jarvis.required_tool_turn", default=None)


def register_turn(session_id: str) -> TurnContext | None:
    turn = current_chat_turn.get()
    if turn is None or turn.session_id != session_id:
        return None
    context = TurnContext(turn, client_timezone.get())
    _active[session_id] = context
    return context


def unregister_turn(session_id: str, context: TurnContext | None) -> None:
    if context is not None and _active.get(session_id) is context:
        del _active[session_id]


def note_input(session_id: str, turn_id: str) -> None:
    """A running turn was told something new: what it starts next is a new decision.

    Called for the person's words and for agents' results. Not for the app's own
    corrections, retries or nudges: a start after one of those can be a repeat.
    """
    turn, count = _told.get(session_id, ("", 0))
    _told[session_id] = (turn_id, count + 1 if turn == turn_id else 1)


def creation_order() -> dict[str, str]:
    """The trusted identity of what the current turn was last told, for tool calls."""
    turn = current_chat_turn.get()
    if turn is None:
        return {}
    told, count = _told.get(turn.session_id, ("", 0))
    count = count if told == turn.turn_id else 0
    return {"creation_order": f"{turn.session_id}:{turn.turn_id}:{count}"}


@contextmanager
def restore_turn(session_id: str | None) -> Iterator[None]:
    context = _active.get(session_id or "")
    expected = required_turn_id.get()
    if context is not None and expected is not None and context.turn.turn_id != expected:
        context = None
    turn_token = current_chat_turn.set(context.turn if context else None)
    zone_token = client_timezone.set(context.timezone if context else None)
    try:
        yield
    finally:
        client_timezone.reset(zone_token)
        current_chat_turn.reset(turn_token)
