"""Carry trusted CLI turn context across the local MCP HTTP boundary.

HTTP handlers do not inherit the task that launched the CLI's ContextVars.
Only a running, app-owned turn can register its context; tool arguments and
HTTP headers cannot supply user text or promote a scheduled turn to a user.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field

from dodaios.core.protocols import ChatTurn, current_chat_turn
from dodaios.safety.bypass import OUTSIDE, asks_first, asks_kind
from dodaios.safety.reversibility import autonomy_origin, origin_refs, unattended_origin
from dodaios.tasks.context import client_timezone


@dataclass(frozen=True)
class TurnContext:
    turn: ChatTurn
    timezone: str | None
    #: Who started the turn when it was not the owner (``autonomy_origin``), and its refs.
    autonomy: str = ""
    refs: dict[str, str] = field(default_factory=dict)
    #: How what the turn starts asks first (``safety.bypass.asks_kind``).
    asks: str = ""


_active: dict[str, TurnContext] = {}

#: session -> (its latest turn that was told more, how often, and the mark of work that asks
#: when such work told it: ``safety.bypass``). One entry per chat.
_told: dict[str, tuple[str, int, str]] = {}

# A remote capability cannot borrow the next turn while a catalog lookup awaits.
required_turn_id: ContextVar[str | None] = ContextVar("jarvis.required_tool_turn", default=None)


def register_turn(session_id: str) -> TurnContext | None:
    turn = current_chat_turn.get()
    if turn is None or turn.session_id != session_id:
        return None
    context = TurnContext(
        turn, client_timezone.get(), unattended_origin(None), origin_refs(), asks_kind()
    )
    _active[session_id] = context
    return context


def turn_runs(session_id: str, turn_id: str) -> bool:
    """Whether this turn's tool context is registered: it is the chat's running turn."""
    context = _active.get(session_id)
    return context is not None and context.turn.turn_id == turn_id


def turn_from_outside(session_id: str) -> bool:
    """Whether the chat's running turn is the work of an event or of somebody else."""
    context = _active.get(session_id)
    return context is not None and (
        OUTSIDE in (context.asks, told_by(session_id, context.turn.turn_id))
        or context.autonomy == "trigger"
    )


def unregister_turn(session_id: str, context: TurnContext | None) -> None:
    if context is not None and _active.get(session_id) is context:
        del _active[session_id]


def note_input(session_id: str, turn_id: str, asks: str = "") -> None:
    """A running turn was told something new: what it starts next is a new decision.

    Called for the person's words and for agents' results. Not for the app's own
    corrections, retries or nudges: a start after one of those can be a repeat.
    ``asks``: the mark of the work that gave it an order and asks (:func:`told_by`).
    """
    turn, count, before = _told.get(session_id, ("", 0, ""))
    if turn != turn_id:
        count, before = 0, ""
    # From outside counts more than an order, and both hold until the turn ends.
    _told[session_id] = (turn_id, count + 1, OUTSIDE if before == OUTSIDE else asks or before)


def told_by(session_id: str, turn_id: str) -> str:
    """The mark of work that asks which gave this running turn an order: the turn asks from
    then on, as if that work had started it, whatever the chat is switched to."""
    turn, _, asks = _told.get(session_id, ("", 0, ""))
    return asks if turn == turn_id else ""


def creation_order() -> dict[str, str]:
    """The trusted identity of what the current turn was last told, for tool calls."""
    turn = current_chat_turn.get()
    if turn is None:
        return {}
    told, count, _ = _told.get(turn.session_id, ("", 0, ""))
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
    origin: AbstractContextManager[None] = nullcontext()
    if context is not None and context.autonomy:
        origin = autonomy_origin(context.autonomy, **context.refs)
    try:
        asks = ""
        if context is not None:
            asks = told_by(context.turn.session_id, context.turn.turn_id) or context.asks
        with origin, asks_first(asks, by_mode=asks == "mode"):
            yield
    finally:
        client_timezone.reset(zone_token)
        current_chat_turn.reset(turn_token)
