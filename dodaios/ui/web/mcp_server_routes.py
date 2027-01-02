"""Jarvis' outward MCP surfaces, on one mount.

* ``/api/control/mcp``        — Jarvis' own TOOLS, so a session Jarvis spawned
  can reach back in and drive the app: open an app, read the wiki, switch
  provider. The model's hands are the voice's hands.
* ``/api/control/mcp/agents`` — the AGENT ECOSYSTEM, for any client holding the
  control key: the roster, the board, rooms, assignments, approvals. This is
  what lets Claude Desktop, Cursor or another Jarvis talk to the team.
* ``/api/control/mcp/threads`` — one tool for a CODING THREAD: open other
  coding agents as threads of their own (``dodaios.mcp.threads_server``).

Mounted as a raw ASGI sub-app rather than a FastAPI router: the MCP Streamable
HTTP transport needs the untouched ``(scope, receive, send)`` triple — it
streams, negotiates its own content types and answers ``GET``/``DELETE`` as
well as ``POST``. Wrapping that in a response model would fight it.

ONE mount serves them all, choosing on the rest of the path (``_surface_for``); two
Starlette mounts cannot, because a ``Mount`` requires a path segment AFTER its
prefix and a plain ``POST /api/control/mcp/agents`` would silently fall through
to the shorter one.

Authentication is the Control API's Bearer key, checked here instead of by a
dependency for the same reason. The rule is the Control API's rule (see
``control_auth``): loopback does NOT bypass it. The key is exactly what makes
these surfaces safe to exist — anything on the machine could otherwise open a
socket and start driving the person's calendar, or their agents.

Each surface keeps its own stateless session manager (a fresh transport per
request), so a chat turn that dies mid-tool leaves nothing to clean up. Their
task groups start on first use and live for the process — there is no lifespan
hook on this app to hang them from, and one background task per surface is
cheaper than one per request.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from dodaios.core.route_safety import ASSISTANT_CALL_HEADER, TURN_HOST_VIA

log = logging.getLogger(__name__)

_UNAUTHORIZED_BODY = b'{"error":"Invalid or missing Dodaios Control API key."}'
_NOT_A_SURFACE_BODY = (
    b'{"error":"No Dodaios MCP surface at this path. '
    b'Use /api/control/mcp, /api/control/mcp/agents or /api/control/mcp/threads."}'
)
_NOT_FOR_THIS_PROGRAM_BODY = (
    b'{"error":"A program of the assistant or another agent does not reach these tools by '
    b'itself. Use your own tools; if you do not have them, leave it to the person."}'
)


class _Surface:
    """One mounted MCP server: its builder plus the session manager it runs on.

    The surfaces share this machinery — ``tools`` (Jarvis' hands, for a session
    Jarvis spawned), ``agents`` (the ecosystem, for any client holding the
    control key) and ``threads`` (one tool, for a coding thread). Each keeps its
    OWN manager because the transport's task group is per server; sharing one
    would put every catalog on one connection and make a client choose tools it
    was never offered.
    """

    def __init__(self, name: str, builder: Callable[[], Any]) -> None:
        self.name = name
        self._builder = builder
        self._manager: Any | None = None
        self._ready: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def manager(self) -> Any | None:
        """The session manager for the CURRENT event loop, built on first use.

        The loop identity check is not paranoia. The transport's task group is
        anyio's, and anyio task groups belong to the loop that created them: a
        manager cached across a loop restart answers every request with
        ``RuntimeError: Task group is not initialized`` and never recovers on
        its own. Rebuilding when the loop changed costs one construction and
        turns a permanently dead surface into a self-healing one.
        """
        loop = asyncio.get_running_loop()
        if self._manager is not None and self._ready is not None and self._loop is loop:
            await self._ready.wait()
            return self._manager
        if self._loop is not None and self._loop is not loop:
            log.debug("jarvis MCP: %s surface rebuilding on a new event loop", self.name)
            self._manager = None
            self._ready = None
            self._task = None
        try:
            from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

            server = self._builder()
        except Exception:  # noqa: BLE001 — no MCP library → the surface is simply absent
            log.warning("jarvis MCP: %s server unavailable", self.name, exc_info=True)
            return None
        manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True)
        ready = asyncio.Event()
        self._manager = manager
        self._ready = ready
        self._loop = loop
        self._task = asyncio.create_task(_run_manager(manager, ready))
        await ready.wait()
        return manager


def _build_tools_server() -> Any:
    from dodaios.mcp.dodaios_tools_server import build_server

    return build_server()


def _build_agents_server() -> Any:
    from dodaios.mcp.agents import build_server

    return build_server()


def _build_threads_server() -> Any:
    from dodaios.mcp.threads_server import build_server

    return build_server()


_TOOLS_SURFACE = _Surface("tools", _build_tools_server)
_AGENTS_SURFACE = _Surface("agents", _build_agents_server)
_THREADS_SURFACE = _Surface("threads", _build_threads_server)


def _bearer(scope: dict[str, Any]) -> str | None:
    for raw_name, raw_value in scope.get("headers") or ():
        if raw_name == b"authorization":
            scheme, _, token = raw_value.decode("latin-1").partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
    return None


#: The agent-chat session header, lower-cased as ASGI hands headers over.
_SESSION_HEADER = b"x-jarvis-chat-session"


def session_ref(scope: dict[str, Any]) -> str | None:
    """The chat session id a request names, or ``None`` (any other client)."""
    for raw_name, raw_value in scope.get("headers") or ():
        if raw_name == _SESSION_HEADER:
            value = raw_value.decode("latin-1").strip()
            # Society chats use a namespaced roster slug, while ordinary chats
            # use opaque alphanumeric IDs. Preserve that scope for tool lookup.
            if len(value) <= 128 and re.fullmatch(
                r"society:[a-z0-9]+(?:-[a-z0-9]+)*"
                r"(?::routine:[a-zA-Z0-9_-]+:[a-zA-Z0-9_-]+|:with:[a-z0-9]+(?:-[a-z0-9]+)*)?",
                value,
            ):
                return value
            if len(value) <= 64 and re.fullmatch(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", value):
                return value
    return None


#: A coding thread names itself here (``dodaios_harness.THREAD_HEADER_NAME``).
_THREAD_HEADER = b"x-dodaios-thread"


def thread_ref(scope: dict[str, Any]) -> tuple[str | None, bool]:
    """The coding thread a request names (``society_caller.persons_thread`` looks it up), and
    whether the app signed that name for it."""
    from dodaios.core.control_key import turn_of_key

    for raw_name, raw_value in scope.get("headers") or ():
        if raw_name == _THREAD_HEADER:
            named = raw_value.decode("latin-1").strip()
            signed = turn_of_key(named)
            return (signed[0], True) if signed else (named or None, False)
    return None, False


#: A coding thread's CLI that is offered the two app-action tools only
#: (``agent_chat.app_tools.TOOL_SET_HEADER``). Any other value changes nothing.
_TOOL_SET = (b"x-jarvis-tool-set", b"app-actions")


_SPAN_HEADER = b"x-jarvis-span"


def span_ref(scope: dict[str, Any]) -> str | None:
    """The trace span the harness header names, or ``None``.

    Trusted like the session header: only the harness writes it into the CLI's
    MCP config, and a value of any other shape is dropped. It carries no
    authority beyond placing work in the trace tree.
    """
    from dodaios.orchestrator.traces import SPAN_ID_RE

    for raw_name, raw_value in scope.get("headers") or ():
        if raw_name == _SPAN_HEADER:
            value = raw_value.decode("latin-1").strip()
            return value if SPAN_ID_RE.fullmatch(value) else None
    return None


async def _reject(send: Any, status: int, body: bytes) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _run_manager(manager: Any, ready: asyncio.Event) -> None:
    """Hold the manager's task group open for the life of the process."""
    try:
        async with manager.run():
            ready.set()
            await asyncio.Event().wait()  # never set — cancelled at shutdown
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — a dead manager must not take the web server with it
        log.warning("jarvis MCP: session manager stopped", exc_info=True)
    finally:
        ready.set()  # unblock waiters so they fail fast instead of hanging


#: Rest-path suffixes that select a surface, matched after the mount strips
#: ``/api/control/mcp``. Empty (or ``/``) is the tools surface, which is what
#: every already-configured client sends.
_SUFFIX_SURFACES: dict[str, _Surface] = {
    "": _TOOLS_SURFACE,
    "agents": _AGENTS_SURFACE,
    "threads": _THREADS_SURFACE,
}


def surface_suffix(scope: dict[str, Any]) -> str:
    """The path left after the mount prefix, without slashes.

    Starlette ≥ 0.33 leaves ``scope["path"]`` as the FULL request path and
    reports the mount prefix separately in ``root_path``; older releases handed
    the sub-app the remainder in ``path``. Both are handled here, because
    guessing wrong routes every client to the wrong catalog.
    """
    path = scope.get("path") or ""
    root = scope.get("root_path") or ""
    if root and path.startswith(root):
        path = path[len(root) :]
    return path.strip("/")


def _surface_for(scope: dict[str, Any]) -> _Surface | None:
    """Which surface a request is for, from the path left after the mount.

    ONE mount serves both, dispatched here rather than by two Starlette mounts.
    A ``Mount`` on ``/api/control/mcp/agents`` builds the path regex
    ``^/api/control/mcp/agents(?P<path>/.*)$`` — it requires something AFTER
    the mount path, so a plain ``POST /api/control/mcp/agents`` does not match
    it at all and falls through to the shorter mount. The client would then get
    the tools catalog on the agents URL: same transport, same auth, wrong
    tools, and no error anywhere to notice it by.
    """
    return _SUFFIX_SURFACES.get(surface_suffix(scope))


def _authorized(scope: dict[str, Any], surface: _Surface | None) -> bool:
    """Whether this request may proceed.

    Two credentials open the agent surface: the Control API key (the owner at
    their own machine, full scope) and a per-client MCP token (named, scoped,
    individually revocable). The tools surface takes the control key, or the key
    of one running turn (``control_key.turn_key``; :func:`_turn_key_live` asks
    whether it runs, after a reattach): a scoped token has no meaning for a
    catalog that is Jarvis' own hands. The threads surface takes the control key,
    or a coding thread's key to it (:func:`opening_thread`).
    """
    from dodaios.core import control_key as ck

    presented = _bearer(scope)
    if ck.verify_control_key(presented):
        return True
    if surface is _THREADS_SURFACE:
        return bool(opening_thread(scope))
    if surface is not _AGENTS_SURFACE:
        return ck.turn_of_key(presented) is not None
    from dodaios.mcp.agents import tokens

    return tokens.store().verify(presented) is not None


def opening_thread(scope: dict[str, Any]) -> str:
    """The coding thread that asks the threads surface to open agents: the one whose key to it
    is presented, or whose signed name stands in the thread's header beside the control key. A
    bare name may be another thread's, so it is nobody's here."""
    from dodaios.core import control_key as ck

    presented = _bearer(scope)
    if ck.verify_control_key(presented):
        named, signed = thread_ref(scope)
        return (named or "") if signed else ""
    thread, kind = ck.turn_of_key(presented) or ("", "")
    return thread if kind == ck.OPENS_AGENTS else ""


def _turn_of(scope: dict[str, Any]) -> str:
    """The chat or coding thread whose turn's key a request presents, ``""`` for none."""
    from dodaios.core.control_key import turn_of_key

    return (turn_of_key(_bearer(scope)) or ("", ""))[0]


def _turn_key_live(scope: dict[str, Any], caller: str | None) -> bool:
    """False for a turn key whose turn is over, or that names another chat than ``caller``."""
    from dodaios.agent_chat.tool_context import turn_runs
    from dodaios.core import control_key as ck

    made_for = ck.turn_of_key(_bearer(scope))
    return made_for is None or (made_for[0] == caller and turn_runs(*made_for))


def _agent_identity(scope: dict[str, Any]) -> tuple[str, str]:
    """``(scope_name, client_name)`` for the credential this request carries.

    The control key is the owner, so it is ``full`` with no client name. A
    token carries whatever scope it was issued with — verified a second time
    here rather than threaded through, because the check is a dict lookup and
    one compare, and a single source of truth beats a faster hand-off.
    """
    from dodaios.core import control_key as ck

    presented = _bearer(scope)
    if ck.verify_control_key(presented):
        return "full", ""
    from dodaios.mcp.agents import tokens

    token = tokens.store().verify(presented)
    if token is None:  # pragma: no cover — _authorized already rejected it
        return "read", ""
    return token.scope, token.name


def _says_an_agent_calls(scope: dict[str, Any]) -> bool:
    """Whether a program of the assistant or another agent makes this request: it says so, or
    the app found it (``society_caller.with_its_caller``)."""
    from starlette.datastructures import Headers

    return ASSISTANT_CALL_HEADER in Headers(scope=scope)


def _from_an_agents_program(scope: dict[str, Any]) -> bool:
    """The same for the surface for other clients. What the turn host passes on comes
    from a turn it runs; which program there called cannot be seen, and none is sent here."""
    from starlette.datastructures import Headers

    return _says_an_agent_calls(scope) or TURN_HOST_VIA in Headers(scope=scope).getlist("via")


#: Maximum wait when a reattaching lead turn hits ``/api/control/mcp/`` right
#: as the restarted app binds HTTP, before ``_reattach_hosted`` finishes arming
#: ``tool_context`` and ``ChatApprovalBridge``.
_REATTACH_WAIT_S = 10.0


async def _ensure_hosted_turn_reattached(scope: dict[str, Any], chat_session: str | None) -> None:
    """Wait for a hosted lead turn's context and approval bridge to reattach first."""
    if not chat_session:
        return
    app_obj = scope.get("app")
    state = getattr(app_obj, "state", None) if app_obj is not None else None
    if state is None:
        return
    svc = getattr(state, "agent_chat", None)
    if svc is None:
        from dodaios.agent_chat import turn_host_client

        if not turn_host_client.may_hold_turns():
            return
        try:
            from dodaios.agent_chat.app_service import service_from_state
            from dodaios.agent_chat.service import remember_app_loop

            remember_app_loop(asyncio.get_running_loop())
            svc = await asyncio.to_thread(service_from_state, state)
        except (ImportError, OSError, RuntimeError, ValueError):
            log.debug("jarvis MCP: could not build chat service for reattach", exc_info=True)
            return
    if svc is None:
        return
    held = getattr(svc, "_held_for_reattach", None)
    reattach_task = getattr(svc, "_reattach_task", None)
    waiter = getattr(svc, "wait_reattached", None)
    if not callable(waiter):
        return
    if (isinstance(held, set) and chat_session in held) or (
        reattach_task is not None and not reattach_task.done()
    ):
        try:
            await asyncio.wait_for(waiter(), timeout=_REATTACH_WAIT_S)
        except TimeoutError:
            log.warning(
                "jarvis MCP: timed out waiting for hosted turn reattach (%s)", chat_session
            )
        except (RuntimeError, OSError, ValueError):
            log.debug("jarvis MCP: wait_reattached failed for %s", chat_session, exc_info=True)


async def _open_agents(manager: Any, scope: dict[str, Any], receive: Any, send: Any) -> None:
    """One request to the threads surface: it counts as its thread's, and asks as the turn
    that runs there does (``society_caller.running_thread``). A team agent opens its coding
    agents itself, within its own limits, so neither a program of one nor a thread it opened
    does it here."""
    from dodaios.mcp.dodaios_tools_server import THREAD_REF
    from dodaios.ui.web.society_caller import persons_thread, running_thread, team_agent_of

    app, thread = scope.get("app"), opening_thread(scope)
    await _ensure_hosted_turn_reattached(scope, thread)
    may = await persons_thread(app, thread) and not await team_agent_of(app, session_ref(scope))
    token = THREAD_REF.set(running_thread(app, thread if may else "", signed=True))
    try:
        await manager.handle_request(scope, receive, send)
    finally:
        THREAD_REF.reset(token)


async def _tools_caller(scope: dict[str, Any]) -> tuple[str | None, str | None, bool]:
    """``(chat, coding thread, whether the app signed the thread's name)`` of a request to the
    tools surface. One of the first two is ``None``, for a client nobody knows both are."""
    from dodaios.ui.web.society_caller import is_coding_thread, team_agent_of

    app, chat, of_turn = scope.get("app"), session_ref(scope), _turn_of(scope)
    thread, signed = thread_ref(scope)
    if thread is None and of_turn and await is_coding_thread(app, of_turn):
        thread, signed = of_turn, True
    if not chat:
        return None, thread, signed
    if signed and await team_agent_of(app, thread) == await team_agent_of(app, chat):
        # The app added the chat of the agent that opened this thread
        # (``society_caller.with_its_caller``): it is the thread that calls.
        return None, thread, True
    if await is_coding_thread(app, chat):
        return None, chat, False
    return chat, None, False


async def _use_tools(manager: Any, scope: dict[str, Any], receive: Any, send: Any) -> None:
    """One request to the tools surface, as the chat or the coding thread that makes it.

    Both travel in ContextVars: the stateless transport runs the tool call in a task started
    from this request, which inherits the context, and the tool server reads them when it
    builds the executor's approval surface (``dodaios_tools_server.approval_snapshot``).
    """
    from dodaios.core.app_call import UNNAMED_CLIENT
    from dodaios.core.chat_turn import mcp_span_ref
    from dodaios.mcp.dodaios_tools_server import (
        AGENTS_THREAD,
        APP_ACTIONS_ONLY,
        CHAT_SESSION_REF,
        PERSONS_THREAD,
        THREAD_REF,
    )
    from dodaios.ui.web.society_caller import persons_thread, running_thread, team_agent_of

    app = scope.get("app")
    chat, thread, signed = await _tools_caller(scope)
    await _ensure_hosted_turn_reattached(scope, chat or thread)
    if not _turn_key_live(scope, chat or thread):
        await _reject(send, 401, _UNAUTHORIZED_BODY)
        return
    if not (chat or signed) and _says_an_agent_calls(scope):
        # Its own tools name its chat; this program does not, or names one that is not its.
        await _reject(send, 403, _NOT_FOR_THIS_PROGRAM_BODY)
        return
    own_thread = signed and await persons_thread(app, thread)
    of_an_agent = signed and await team_agent_of(app, thread) is not None
    # The key of a thread's turn opens the two app-action tools and no more.
    asked = any((name, value) == _TOOL_SET for name, value in scope.get("headers") or ())
    only_actions = asked or bool(thread and _turn_of(scope))
    said: tuple[tuple[ContextVar[Any], Any], ...] = (
        (CHAT_SESSION_REF, chat),
        (PERSONS_THREAD, own_thread),
        (AGENTS_THREAD, of_an_agent),
        (THREAD_REF, running_thread(app, thread, signed=signed)),
        (UNNAMED_CLIENT, chat is None and not own_thread),
        (mcp_span_ref, span_ref(scope)),
        (APP_ACTIONS_ONLY, only_actions),
    )
    tokens = [(var, var.set(value)) for var, value in said]
    try:
        await manager.handle_request(scope, receive, send)
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def build_mcp_asgi_app(*, tools_only: bool = False) -> Any:
    """Build the original two-surface mount or its tools-only alias.

    * ``/api/control/mcp``         — Jarvis' own tools, for a session it spawned.
    * ``/api/control/mcp/agents``  — the agent ecosystem, for any client holding
      the control key: roster, board, rooms, assignments, approvals.
    * ``/api/control/mcp/threads`` — one tool, for a coding thread whose turn runs.

    ``tools_only`` keeps the alias from exposing another agent-ecosystem URL.
    Authentication is the Control API's for both, and loopback does NOT bypass
    Authentication is the Control API's for all, and loopback does NOT bypass
    it: anything on the machine could otherwise open a socket and start driving
    the person's team.
    """

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            return
        # The surface is resolved BEFORE authentication because which
        # credentials are accepted depends on it: scoped MCP tokens open the
        # agent surface, the control key opens both.
        surface = _surface_for(scope)
        if tools_only and surface is not _TOOLS_SURFACE:
            surface = None
        if surface is None:
            await _reject(send, 404, _NOT_A_SURFACE_BODY)
            return
        if not _authorized(scope, surface):
            await _reject(send, 401, _UNAUTHORIZED_BODY)
            return
        manager = await surface.manager()
        if manager is None:
            await _reject(send, 503, b'{"error":"Dodaios MCP server is not available."}')
            return
        if surface is _AGENTS_SURFACE:
            # A remote client is not one of Jarvis' own spawned sessions, so
            # there is no chat card to route an approval to; parked actions
            # surface through the approvals_list tool instead.
            #
            # The scope travels in ContextVars the same way the chat session
            # does on the other surface: the stateless transport runs the tool
            # call in a task started from this request, which inherits the
            # context, and the server reads it when it lists and dispatches.
            from dodaios.mcp.agents.server import REQUEST_CLIENT, REQUEST_SCOPE
            from dodaios.ui.web.society_caller import team_agent_of

            scope_name, client_name = _agent_identity(scope)
            # An agent works through its own tools, within its own limits: here it reads.
            if team_agent := await team_agent_of(scope.get("app"), session_ref(scope)):
                scope_name, client_name = "read", f"the agent {team_agent}"
            elif _from_an_agents_program(scope):
                scope_name, client_name = "read", "a program of an agent"
            scope_token = REQUEST_SCOPE.set(scope_name)
            client_token = REQUEST_CLIENT.set(client_name)
            try:
                await manager.handle_request(scope, receive, send)
            finally:
                REQUEST_SCOPE.reset(scope_token)
                REQUEST_CLIENT.reset(client_token)
            return
        if surface is _THREADS_SURFACE:
            await _open_agents(manager, scope, receive, send)
            return
        await _use_tools(manager, scope, receive, send)

    return app


__all__ = ["build_mcp_asgi_app", "opening_thread", "session_ref", "surface_suffix"]
