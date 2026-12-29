"""Who may call a route of the app, decided here for every HTTP and WebSocket request.

* The person at the window: every route.
* The main assistant, through the app's own tools (``core.app_call``): the same, except for
  the person's logins and keys (``route_classes.AT_THE_WINDOW``) and lifting their stop
  (``LIFTS_A_STOP``). It does what the person asked for in the chat; the tool rules say what
  asks first.
* A client with the control key from outside: not those logins and keys, nor what is the
  person's own (:data:`PERSONS_OWN`), because agents hold that key as well.
* The chat of any other agent, and a coding thread it opened: only :data:`TEAM_AGENT`.
  A route added later is closed to it until it is listed there.

``SurfaceSecurity`` asks behind its own checks. Except ``AT_THE_WINDOW`` it trusts a local
request without any credential like the window (``open_access_granted``). A program of the
assistant or another agent that does not say so is found by its socket where that matters
(:func:`with_its_caller`).
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Final

from dodaios.app_actions.route_classes import AT_THE_WINDOW, LIFTS_A_STOP, route_patterns
from dodaios.core import control_key as ck
from dodaios.core.app_call import FIXED, MARK
from dodaios.core.calling_program import PEER_SCOPE_KEY, told_to
from dodaios.core.calling_program import an_agents_copy as _an_agents_copy
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER, ASSISTANT_CLI, is_mutating

from .surface_security import Scope, _headers, _presented_bearer

if TYPE_CHECKING:
    import re

    from starlette.requests import HTTPConnection

    from dodaios.society.roster import AgentRecord
    from dodaios.society.runtime import SocietyRuntime

__all__ = [
    "PERSONS_OWN", "TEAM_AGENT", "calling_agent", "is_coding_thread", "key_from_outside",
    "persons_thread", "refusal", "running_thread", "team_agent_of", "with_its_caller",
]

log = logging.getLogger(__name__)

_SOCIETY: Final = "/api/society"
_CHAT_HEADER: Final = "x-jarvis-chat-session"
_OWN: Final = f"{_SOCIETY}/agents/{{me}}"

#: What an agent's chat may call. ``{me}``: its own id. ``**``: everything below.
TEAM_AGENT: Final[tuple[str, ...]] = (
    "GET /api/health",
    "GET /api/openapi.json",
    "* /api/control/mcp**",  # its tool server, which checks the chat
    # The team, without what somebody else wrote, stored or has to decide.
    f"GET {_SOCIETY}/agents",
    f"GET {_SOCIETY}/agents/{{id}}",
    f"GET {_SOCIETY}/capabilities",
    f"GET {_SOCIETY}/providers",
    f"GET {_SOCIETY}/quests",
    f"GET {_SOCIETY}/quests/{{id}}",
    f"GET {_SOCIETY}/rooms",
    f"GET {_SOCIETY}/status",
    # Itself.
    f"GET {_OWN}/browser",
    f"GET {_OWN}/conversations",
    f"GET {_OWN}/credentials",
    f"GET {_OWN}/inbox",
    f"GET {_OWN}/knowledge",
    f"GET {_OWN}/knowledge/file",
    f"GET {_OWN}/logins",
    f"GET {_OWN}/review-queue",
    f"GET {_OWN}/routines",
    f"GET {_OWN}/routines/{{id}}/runs",
    f"GET {_OWN}/routines-activity",
    f"GET {_OWN}/sandbox/file",
    f"GET {_OWN}/sandbox/files",
    f"GET {_OWN}/skills",
    # A teammate, or an edit of it, within the agent's own limits (``society.inherit``).
    f"POST {_SOCIETY}/agents",
    f"PATCH {_SOCIETY}/agents/{{id}}",
    f"POST {_SOCIETY}/agents/{{id}}/readiness",
    f"POST {_SOCIETY}/kill-switch",
)

#: What a client with the key gets no answer from: the person's memory (ADR-0044).
#: ``GET /api/soul`` answers it without the memory pages (:func:`key_from_outside`).
PERSONS_OWN: Final[tuple[str, ...]] = (
    "* /api/memory/vault**",
    "DELETE /api/soul/entries/{target}/{id}",
)
#: ``memory.search`` and ``memory.remember``, the two documented methods of the API v1.
_API_V1: Final[tuple[str, ...]] = (
    "GET /api/memory/vault/items",
    "POST /api/memory/vault/items",
)


_TEAM_AGENT, _PERSONS_OWN, _BY_API_V1, _AT_THE_WINDOW, _LIFTS_A_STOP = map(
    route_patterns, (TEAM_AGENT, PERSONS_OWN, _API_V1, AT_THE_WINDOW, LIFTS_A_STOP)
)


def _listed(patterns: list[re.Pattern[str]], request: str) -> str | None:
    """The agent id a listed request is about, ``""`` for any; ``None`` when it is not listed."""
    for pattern in patterns:
        if found := pattern.fullmatch(request):
            return found.groupdict().get("me", "")
    return None


async def calling_agent(
    request: HTTPConnection, rt: SocietyRuntime, *, changes: AgentRecord | None = None
) -> AgentRecord | None:
    """The live society agent making this request, or ``None`` for the UI/CLI.

    An agent's chat only ``changes`` the agent itself and one it created: what an agent is
    told to do counts with that agent's own rights.
    """
    from fastapi import HTTPException

    from dodaios.society.inherit import CallerInactive, caller_chat, live_caller

    try:
        caller = await live_caller(rt, caller_chat(request))
    except CallerInactive as exc:
        raise HTTPException(403, str(exc)) from exc
    if caller is not None and changes is not None and caller.agent_id not in (
        rt.lead_id, changes.agent_id, changes.parent_agent_id
    ):
        raise HTTPException(403, "An agent's chat only changes itself and agents it created.")
    return caller


async def team_agent_of(app: Any, session_id: str | None) -> str | None:
    """The agent behind a chat; ``None`` for the person, a program of theirs and the lead."""
    from dodaios.society.inherit import chat_agent_id
    from dodaios.society.roster import LEAD_AGENT_ID

    chat = getattr(getattr(app, "state", None), "agent_chat", None)
    agent_id = await chat_agent_id(session_id, chat)
    return None if agent_id == LEAD_AGENT_ID else agent_id


async def is_coding_thread(app: Any, session_id: str) -> bool:
    """Whether this is a coding thread. One names itself in a header of its own, which the app
    signs (:func:`running_thread`): whoever writes its name into that of a chat is not it."""
    store = getattr(getattr(getattr(app, "state", None), "agent_chat", None), "store", None)
    if store is None or session_id.startswith("society:"):
        return False
    session = await asyncio.to_thread(store.get_session, session_id)
    return getattr(session, "surface", "") == "agent"


async def persons_thread(app: Any, thread_id: str | None) -> bool:
    """Whether this is a coding thread of the app that no team agent opened."""
    store = getattr(getattr(getattr(app, "state", None), "agent_chat", None), "store", None)
    if not thread_id or store is None:
        return False
    if await asyncio.to_thread(store.get_session, thread_id) is None:
        return False
    return await team_agent_of(app, thread_id) is None


def running_thread(app: Any, thread_id: str | None, *, signed: bool) -> tuple[str, str]:
    """``thread_id`` and how its calls ask (``safety.bypass.asks_kind``), while a turn of that
    coding thread runs (its approval bridge is armed); no thread for anybody else. The
    thread's mode is read as it is now; a turn ordered by work that asks goes on asking. A
    name the app did not sign may be another thread's: what it calls asks, and on nobody's
    card. So does what a thread that asks still calls when its turn is over."""
    from dodaios.agent_chat.approval_bridge import approval_ref
    from dodaios.safety.bypass import ORDER

    if not thread_id:
        return "", ""
    if not signed:
        return "", ORDER
    bridge = getattr(getattr(getattr(app, "state", None), "agent_chat", None), "_bridge", None)
    if bridge is None:
        return "", ""
    if not (stance := bridge.stance(approval_ref(thread_id))):
        return "", "" if bridge.chat_stance(thread_id) in ("", "bypass") else ORDER
    if asks := bridge.ordered(approval_ref(thread_id)):
        return thread_id, asks
    return thread_id, "" if stance == "bypass" else "mode"


def _header(scope: Scope, name: str) -> str:
    return next(iter(_headers(scope, name)), "").strip()


def _via_api_v1(scope: Scope) -> bool:
    """The API v1 made this request in-process, for a client with the key (``api_v1.registry``)."""
    return _header(scope, "via").lower().endswith("dodaios-api-v1")


def key_from_outside(scope: Scope) -> bool:
    """The caller has the control key and is not one of the app's own tools."""
    if scope.get(MARK):
        return False
    return _via_api_v1(scope) or ck.verify_control_key(_presented_bearer(scope)[1])


def _at_the_window(scope: Scope) -> bool:
    from starlette.requests import HTTPConnection

    from .control_auth import person_at_window

    return person_at_window(HTTPConnection(scope))


#: Its tools, which an agent's own program calls for its turn with its chat's name. Not the
#: surface for other clients beside them, where it only reads, nor the one a coding thread
#: opens agents on, where a team agent's is refused (``mcp_server_routes``).
_TOOL_SERVER: Final = route_patterns(("* /api/control/mcp", "* /api/control/mcp/"))
#: One thread of its own: a stop button does not wait behind other work.
_LOOKUPS: Final = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caller")
#: Who made a connection, by the identity of its peer's address: the server builds that once
#: per connection, and the reference keeps the identity from being used again.
_CONNECTED: dict[int, tuple[Any, dict[str, str]]] = {}
_MAX_CONNECTED: Final = 512


async def with_its_caller(scope: Scope) -> Scope:
    """``scope`` with what the app's command line would have said for the program behind it,
    or the stricter word where the program said one itself.

    Asked for every change, and for a read the app keeps from the assistant or the person
    blocked. A connection is looked up once.
    """
    peer = scope.get(PEER_SCOPE_KEY)
    if peer is None or not _matters_who(scope):
        return scope
    known = _CONNECTED.get(id(peer))
    if known is None or known[0] is not peer:
        loop = asyncio.get_running_loop()
        known = peer, await loop.run_in_executor(_LOOKUPS, _who_connected, dict(scope))
        if len(_CONNECTED) >= _MAX_CONNECTED:
            _CONNECTED.clear()
        _CONNECTED[id(peer)] = known
    if ASSISTANT_CALL_HEADER not in known[1]:
        return scope
    from dodaios.cli_ctl.client import SENT_AS

    words = _header(scope, ASSISTANT_CALL_HEADER), known[1][ASSISTANT_CALL_HEADER]
    strictest = next(word for word in SENT_AS.values() if word in words)
    found = {**known[1], ASSISTANT_CALL_HEADER: strictest}
    said = [(name.lower().encode(), value.encode()) for name, value in found.items()]
    left_out = {name for name, _ in said}
    kept = [(name, value) for name, value in scope["headers"] if name.lower() not in left_out]
    return {**scope, "headers": [*kept, *said]}


def _matters_who(scope: Scope) -> bool:
    from dodaios.app_actions.catalog import is_excluded
    from dodaios.app_actions.policy import load_policy

    method, path = str(scope.get("method", "WS")), str(scope.get("path", ""))
    if _listed(_TOOL_SERVER, f"{method} {path}") is not None and _header(scope, _CHAT_HEADER):
        return False
    if method == "WS" or is_mutating(method):
        return True
    return path.startswith("/api/") and (
        is_excluded(path, method) or "block" in load_policy().values()
    )


def _who_connected(scope: Scope) -> dict[str, str]:
    """The headers the app's command line would send in that program's place. Without
    ``ASSISTANT_CALL_HEADER`` for the person and whoever cannot be found. Blocking."""
    from dodaios.cli_ctl.client import said_to_the_app

    try:
        told = [] if _an_agents_copy() else told_to(scope)
        if told is None:  # it did not wait for an answer, which the window does
            return {ASSISTANT_CALL_HEADER: ASSISTANT_CLI}
        return said_to_the_app(told)
    except Exception:  # broad-except: a system nobody tried must not lock the person out
        log.warning("the program behind a request could not be looked up", exc_info=True)
        return {}


async def refusal(scope: Scope) -> str | None:
    """Why this caller may not make this request; ``None`` when it may."""
    # A route's own pattern also takes a path with one line break behind it.
    request = f"{scope.get('method', 'WS')} {scope.get('path', '').removesuffix(chr(10))}"
    if _listed(_AT_THE_WINDOW, request) is not None and not _at_the_window(scope):
        return "Only the person at the app's window can do this."
    if _listed(_LIFTS_A_STOP, request) is not None and (
        MARK in scope or _headers(scope, ASSISTANT_CALL_HEADER)
    ):
        return "Only the person lifts a stop, not the assistant."
    if scope.get(MARK) == FIXED:
        return None
    session = _header(scope, _CHAT_HEADER)
    if _via_api_v1(scope):  # it passes no chat's name on, but runs in that chat's turn
        from dodaios.society.inherit import caller_session_id

        session = session or caller_session_id() or ""
    if session and (about := _listed(_TEAM_AGENT, request)) != "":
        agent = await team_agent_of(scope.get("app"), session)
        if agent and agent != about:
            return "Only the person or the assistant can do this, not another agent's chat."
    if (
        _listed(_PERSONS_OWN, request) is not None
        and key_from_outside(scope)
        and not (_via_api_v1(scope) and _listed(_BY_API_V1, request) is not None)
    ):
        return "Only the person can do this, in the app. The key cannot."
    return None
