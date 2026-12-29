"""Trusted turn provenance and the immutable chat completion contract."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChatTurn:
    session_id: str
    turn_id: str
    user_text: str
    direct_user: bool
    trace_id: str
    #: The turn's own node in the causal trace tree; empty reads as ``turn_id``.
    span_id: str = ""
    #: The node that caused this turn (an assignment event, a lead turn); empty for a root.
    parent_span_id: str = ""
    #: Where the work really came from: chat, routine, trigger, agent, system.
    origin: str = ""
    #: False when the app went on by itself (a delegate finished, a card was
    #: answered, a plugin was connected). Such a turn keeps the person's standing,
    #: but ``user_text`` is not their message: it may be a model's or a teammate's.
    typed: bool = True

    @property
    def persons_message(self) -> bool:
        """Whether ``user_text`` is what the person themselves just wrote."""
        return self.direct_user and self.typed


def turn_span_id(turn: ChatTurn | None) -> str:
    """The span id of ``turn``, or ``""`` when no turn is in flight."""
    if turn is None:
        return ""
    return turn.span_id or turn.turn_id


def origin_of(turn: ChatTurn | None) -> str:
    """The real origin of work started under ``turn`` (``voice`` when there is no turn)."""
    if turn is None:
        return "voice"
    if turn.origin:
        return turn.origin
    return "chat" if turn.direct_user else "agent"


current_chat_turn: ContextVar[ChatTurn | None] = ContextVar("current_chat_turn", default=None)


def persons_words(text: str) -> str:
    """``text``, or "" inside a chat turn whose text the person did not write themselves."""
    turn = current_chat_turn.get()
    return text if turn is None or turn.persons_message else ""



#: The span a vendor CLI's MCP call names in the trusted harness header. Set by
#: the MCP route only, after a strict format check; a tool argument never reaches it.
mcp_span_ref: ContextVar[str | None] = ContextVar("mcp_span_ref", default=None)

#: ``{"origin": "mcp"}`` while a connected program makes a call itself: no chat turn is
#: in flight then, and it is no voice call. The caller empties the dict when it is done,
#: so work the call started in the background is not labelled as the program's own word.
client_origin: ContextVar[dict[str, str] | None] = ContextVar("client_origin", default=None)


@dataclass(frozen=True, slots=True)
class ChatCompletion:
    turn: ChatTurn
    events_json: str
