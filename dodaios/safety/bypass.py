"""Whom "Bypass permissions" answers for.

Bypass is the owner's word that nothing asks (docs/risky-actions.md). It holds for what the
owner starts, for what they set up to run by itself, and for the work either hands on. So it
never answers for

* work an event from outside started (origin ``trigger``);
* somebody else's words: a group, a server, a friend, a second allowed user of a channel; and
* work a chat that asks handed on (:func:`asks_first`).

Such a call is judged as in Ask. Refusals (a deny rule, the dark web, the owner's stop, a
message with a secret in it) are made elsewhere and hold in every mode.

A coding agent that an agent starts is not handed the mode of a chat at all: it runs in the
mode the person set as that coding agent's own default (``dodaios.agent_own_mode``). Only for
the first two of the list above (:func:`started_outside`) it goes on asking.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

from dodaios.core.chat_turn import current_chat_turn
from dodaios.core.trigger_context import current_from_outside

from .reversibility import unattended_origin

__all__ = [
    "ASKS_FIRST_KEY",
    "ORDER",
    "OUTSIDE",
    "app_in_bypass",
    "app_program_env",
    "as_ordered",
    "asks_first",
    "asks_kind",
    "bypass_counts",
    "callers_env",
    "declared_asking",
    "follows_chat",
    "handed_on",
    "joined",
    "made_in",
    "mark_asks_first",
    "started_outside",
]

#: Key of a ``config_snapshot``, a message or a stored job: this work asks, whatever the mode
#: of the app or of the chat it lands in. Set in code, never read from tool arguments.
ASKS_FIRST_KEY: Final[str] = "asks_first"
#: Its values: a chat of the person's that asks ordered the work, or it came from outside (an
#: event, somebody else's words). A plain ``True``, stored before there were two, says neither
#: and counts as from outside.
ORDER: Final[str] = "order"
OUTSIDE: Final[str] = "outside"

#: ``""``, ``"mode"`` (the running chat itself asks), :data:`ORDER` or :data:`OUTSIDE` (whoever
#: ordered the work asks), the chat turn that was running when the block began, and the chat
#: whose mode it is.
_asks: ContextVar[tuple[str, Any, str]] = ContextVar(
    "dodaios.asks_first", default=("", None, "")
)


def _mark(kind: str, chat: str = "") -> tuple[str, Any, str]:
    turn = current_chat_turn.get()
    return kind, turn, chat or str(getattr(turn, "session_id", ""))


@contextmanager
def asks_first(active: Any = True, *, by_mode: bool = False, chat: str = "") -> Iterator[None]:
    """Everything started in this block asks, also what it hands on. ``active`` false: nothing
    changes, a mark of an outer block stays; it can also be the mark of a stored order.
    ``by_mode``: the running chat's own mode asks, which the person can change while the turn
    runs. ``chat``: that chat, where no turn of it is at hand (a coding thread at the tool
    server)."""
    if isinstance(active, Mapping):
        active = _stored(active)
    if not active:
        yield
        return
    token = _asks.set(_mark(_kind(active, by_mode), chat))
    try:
        yield
    finally:
        _asks.reset(token)


@contextmanager
def follows_chat(chat: str, stance: str) -> Iterator[None]:
    """What a call of ``chat`` hands on asks as the chat does now, not as it did when its turn
    began. ``stance``: its live one, ``""`` when nobody knows it. The mark of an order stays."""
    if not chat or stance in ("", "plan") or not bypass_counts(in_chat=chat):
        yield
        return
    token = _asks.set(_mark("" if stance == "bypass" else _kind(True, by_mode=True), chat))
    try:
        yield
    finally:
        _asks.reset(token)


@contextmanager
def as_ordered(order: Mapping[str, Any] | None = None) -> Iterator[None]:
    """The run of a stored job or a delivered message: it asks when the ``order`` says so
    (:func:`handed_on`), whatever was running where the app picked it up."""
    token = _asks.set(_mark(_stored(order)))
    try:
        yield
    finally:
        _asks.reset(token)


def mark_asks_first(active: Any = True, *, by_mode: bool = False) -> None:
    """:func:`asks_first` for the rest of the current task (one request of the app, a turn
    that goes on after a restart, a mission after a correction)."""
    if isinstance(active, Mapping):
        active = _stored(active)
    if active:
        _asks.set(_mark(_kind(active, by_mode)))


def _stored(order: Mapping[str, Any] | None) -> str:
    mark = (order or {}).get(ASKS_FIRST_KEY)
    return ORDER if mark == ORDER else OUTSIDE if mark else ""


def _kind(active: Any, by_mode: bool) -> str:
    if active == OUTSIDE or started_outside():
        return OUTSIDE
    return "mode" if by_mode and asks_kind() != ORDER else ORDER


def started_outside() -> bool:
    """Whether an event from outside or somebody else's words started this work. What asks for
    any other reason is the person's own work, in a chat they set to ask."""
    return (
        asks_kind() == OUTSIDE
        or current_from_outside.get()
        or unattended_origin(None) == "trigger"
    )


def made_in(chat: str) -> bool:
    """Whether a turn of ``chat`` makes this call, by the app's own record of it. The name a
    client sends along is no such record."""
    turn = current_chat_turn.get()
    return bool(chat) and chat in (_asks.get()[2], getattr(turn, "session_id", ""))


def asks_kind() -> str:
    """How this work is marked: ``""``, ``"mode"``, :data:`ORDER` or :data:`OUTSIDE`."""
    kind, began_in, _ = _asks.get()
    turn = current_chat_turn.get()
    if turn is not None and turn.persons_message and turn is not began_in:
        return ""  # the owner typed since; that turn has a mode of its own
    return kind


def bypass_counts(
    config_snapshot: Mapping[str, Any] | None = None, *, in_chat: str = ""
) -> bool:
    """Whether a chat or an app in Bypass answers for a call made here.

    ``in_chat``: the chat whose live mode the caller has just read. The mode that same chat had
    when its turn began no longer counts then.
    """
    if declared_asking(config_snapshot):
        return False
    kind = asks_kind()
    return not kind or (kind == "mode" and bool(in_chat) and _asks.get()[2] == in_chat)


def declared_asking(config_snapshot: Mapping[str, Any] | None = None) -> str:
    """Whether the layer that makes a call says it asks, and why: an event started it, or its
    order asks. ``""`` when it does not."""
    return OUTSIDE if unattended_origin(config_snapshot) == "trigger" else _stored(config_snapshot)


def app_in_bypass() -> bool:
    """Whether the running app's own mode is Bypass: for the words a model is told, and for a
    spoken request that goes on in a chat. A tool call is the executor's to judge, never this.
    Read where the executor reads it: a switch in the settings counts at once."""
    from dodaios.core import runtime_refs

    executor = getattr(runtime_refs.get_brain_manager(), "_tool_executor", None)
    return getattr(getattr(executor, "_evaluator", None), "bypass_permissions", False) is True


def app_program_env(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` for a program that work in the app's own mode starts (a mission's worker, a
    harness): what it calls on the app's command line asks as that work does. A team agent's work
    always does: the app keeps most of it from that agent in every mode."""
    from dodaios.cli_ctl.client import as_assistant
    from dodaios.society.inherit import caller_session_id, session_agent_id
    from dodaios.society.roster import LEAD_AGENT_ID

    of_a_team_agent = session_agent_id(caller_session_id()) not in (None, LEAD_AGENT_ID)
    asks = of_a_team_agent or not (app_in_bypass() and bypass_counts())
    return as_assistant(env, asks=asks, outside=started_outside())


def callers_env(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` for a program that a request to the app starts (the debugger's, git with the
    hooks of a repository). For the person nothing is added. One that an agent asks for is told
    whose work it does, as a shell line of the same chat is."""
    from dodaios.cli_ctl.client import as_assistant
    from dodaios.core.app_call import BY_AGENT

    in_bypass = bypass_counts()
    if in_bypass and not BY_AGENT.get():
        return dict(env)
    return as_assistant(env, asks=not in_bypass, outside=started_outside())


def handed_on(*, in_chat: str = "") -> dict[str, Any]:
    """What work handed over in a message or a job keeps, because it starts in a context of
    its own: never more rights than the run it comes from. ``in_chat``: it goes on in this
    chat, whose own mode is read again there (:func:`bypass_counts`)."""
    if bypass_counts(in_chat=in_chat):
        return {}
    return {ASKS_FIRST_KEY: OUTSIDE if started_outside() else ORDER}


def joined(*orders: Mapping[str, Any]) -> dict[str, Any]:
    """The mark of work that goes on with several orders (:func:`handed_on`): from outside counts
    more than a chat that asks."""
    kinds = set(map(_stored, orders))
    kind = OUTSIDE if OUTSIDE in kinds else ORDER if ORDER in kinds else ""
    return {ASKS_FIRST_KEY: kind} if kind else {}
