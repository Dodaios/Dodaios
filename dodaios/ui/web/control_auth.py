"""Authentication for the Jarvis Control API (``/api/control/*``).

A per-user Bearer key (see ``dodaios.core.control_key``) is the security boundary
for the Control API — NOT the localhost binding. This keeps the existing
same-origin desktop UI routes (``/api/settings/*`` etc.) untouched (zero
regression) while the new control surface, which external local agents (Codex
CLI, Claude Code) drive, is key-gated.

- ``require_control_key`` — every control route. Bearer required, constant-time
  compared. Never logs the presented or stored key.
- ``require_control_key_or_session`` — key-reveal / rotate and local permission
  endpoints. A valid authenticated UI session may use them; a raw loopback peer
  is never treated as authenticated.
- ``keep_from_assistant`` — every route and WebSocket: an action the person blocked is refused to
  the assistant, and what the app keeps from it also to its own CLI, which holds the
  control key. That one cannot ask either, so outside Bypass it is refused what asks.
  Any other program of an agent counts as that CLI (``society_caller.with_its_caller``).
- ``assert_bind_safe`` — fail-closed boot check (cloud-first): never expose a
  non-loopback bind without a key.
"""
from __future__ import annotations

import ipaddress
import logging


import asyncio
from typing import Any

from fastapi import HTTPException, Request, status
from starlette.requests import HTTPConnection

from dodaios.core import control_key as ck
from dodaios.core.app_call import BY_AGENT, MARK
from dodaios.core.route_safety import (
    ASSISTANT_CALL_HEADER,
    ASSISTANT_CLI,
    ASSISTANT_CLI_IN_BYPASS,
    ASSISTANT_CLI_WITH_A_YES,
    WORK_FROM_OUTSIDE_HEADER,
)
from dodaios.safety.bypass import ORDER, OUTSIDE, bypass_counts, mark_asks_first

from .missions_auth import validate_token
from .surface_security import (
    ADMIN_OFF_EDGE_DETAIL,
    COOKIE_NAME,
    EDGE_FORWARDING_HEADERS,
    is_edge_forwarded_scope,
    open_access_granted,
)

log = logging.getLogger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_UNAUTHORIZED = {
    "status_code": status.HTTP_401_UNAUTHORIZED,
    "detail": "Invalid or missing Dodaios Control API key.",
    "headers": {"WWW-Authenticate": "Bearer"},
}


def _bearer_token(request: HTTPConnection) -> str | None:
    """Extract a non-empty Bearer token, or ``None``. Never logs it."""
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


def person_at_window(request: HTTPConnection) -> bool:
    """Whether the request positively comes from the person at the app's window.

    The person is identified by what only the desktop UI carries: its session
    cookie, or (open local access, the default, has no cookie at all) the
    browser-set ``Sec-Fetch-Site: same-origin`` header on a request without an
    ``Authorization`` header. A script presenting the control key, an
    in-process app command the brain made, and a local process presenting no
    credential at all are not the person.

    Honest limit: ``Sec-Fetch-Site`` is a "forbidden header" for page scripts,
    so a page cannot fake it, but a local process that deliberately forges it
    is indistinguishable from the WebView. So is one that signs in like a
    browser: it exchanges the control key for a session, or takes the cookie of
    whoever turns the browser lock on. This tells a person from an agent
    that follows its instructions; it is not a boundary against malware.
    """
    if _bearer_token(request) is not None:
        return False
    if validate_token(request.cookies.get(COOKIE_NAME, "")):
        return True
    return request.headers.get("sec-fetch-site", "").strip().lower() == "same-origin"


def assistant_in_bypass(request: Request) -> bool:
    """Whether the assistant makes this request in a chat or an app that stands in Bypass:
    through a tool of the app, or through its own command line.

    Work that asks carries its mark into the request (``safety.bypass``). Honest limit, as for
    :func:`person_at_window`: a program with the key that names itself like that command line
    cannot be told from it, unless the app finds it below an agent
    (``society_caller.with_its_caller``). One that says nothing is a program.
    """
    told = request.headers.get(ASSISTANT_CALL_HEADER)
    own = bool(request.scope.get(MARK)) or told == ASSISTANT_CLI_IN_BYPASS
    return own and bypass_counts()


async def require_control_key(request: Request) -> None:
    """FastAPI dependency: require a valid Bearer control key (401 otherwise).

    Loopback does NOT bypass this — a local agent on desktop must present the
    key, otherwise the key would be meaningless for the very callers it exists
    to gate.
    """
    if not ck.verify_control_key(_bearer_token(request)):
        raise HTTPException(**_UNAUTHORIZED)


async def require_control_key_or_session(request: Request) -> None:
    """Allow a control Bearer, an authenticated UI session, or local open access.

    Open access mirrors the outer boundary (``surface_security``): when the
    optional browser lock is off, a loopback-to-loopback UI has no session
    cookie at all, yet must still reach the key panel — otherwise the user
    could never see the key they would need to turn the lock ON.
    """
    session_token = request.cookies.get(COOKIE_NAME, "")
    if validate_token(session_token) or ck.verify_control_key(_bearer_token(request)):
        return
    if open_access_granted(request.scope):
        return
    raise HTTPException(**_UNAUTHORIZED)


def is_edge_forwarded(request: Request) -> bool:
    """True when *request* carries any reverse-proxy / CDN edge forwarding header."""
    headers = getattr(request, "headers", None)
    if headers is not None:
        lowered = {str(k).lower(): str(v) for k, v in headers.items()}
        for name in EDGE_FORWARDING_HEADERS:
            if name in lowered:
                return True
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict) and is_edge_forwarded_scope(scope):
        return True
    return False


def is_loopback_peer(request: Request) -> bool:
    """True only when *request* arrives directly from local loopback without edge headers.

    Missing peer, non-loopback peer, or any reverse-proxy forwarding header
    (``X-Forwarded-For``, ``Forwarded``, ``CF-Connecting-IP``, ``X-Real-IP``,
    etc.) is treated fail-closed as off-loopback.
    """
    if is_edge_forwarded(request):
        return False
    host = ""
    client = getattr(request, "client", None)
    if client is not None:
        host = str(getattr(client, "host", "") or "").strip()
    if not host:
        scope = getattr(request, "scope", None)
        if isinstance(scope, dict):
            scope_client = scope.get("client")
            if isinstance(scope_client, (tuple, list)) and scope_client:
                host = str(scope_client[0] or "").strip()
    if not host:
        return False
    lowered = host.lower()
    if lowered == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(lowered)
    except ValueError:
        log.debug("control_auth: peer %r is not a loopback IP literal", host)
        return False
    if addr.is_loopback:
        return True
    mapped = getattr(addr, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


async def require_local_admin(request: Request) -> None:
    """FastAPI dependency: fail-closed loopback-only boundary for admin routes (ADR-0045).

    Refuses any non-loopback or edge-forwarded request with HTTP 403 even when
    the caller presents a valid Bearer control key or UI session cookie.
    """
    if not is_loopback_peer(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ADMIN_OFF_EDGE_DETAIL,
        )



async def _sent(conn: HTTPConnection) -> dict[str, Any]:
    """The JSON fields of a request; the body stays readable for the route."""
    if not isinstance(conn, Request):
        return {}
    try:
        sent = await conn.json()
    except (ValueError, RuntimeError):  # no JSON, or an upload FastAPI has read: it answers that
        return {}
    return sent if isinstance(sent, dict) else {}


async def keep_from_assistant(conn: HTTPConnection) -> None:
    """App-wide dependency: 403 for what the assistant may not reach.

    Its CLI refuses such a call itself, but it judges a spelling and the static
    list, and a tool that wraps a route names no action (``team_thread``); here the
    route is already chosen, and the person's blocks are known.
    """
    caller = conn.headers.get(ASSISTANT_CALL_HEADER)
    if not caller:
        return
    BY_AGENT.set(True)
    from dodaios.agent_chat.tool_context import turn_from_outside
    from dodaios.app_actions.catalog import assistant_refusal
    from dodaios.cli_ctl.client import OWN_READS

    method, path = str(conn.scope.get("method", "WS")), str(conn.scope["path"])
    if method == "GET" and path in OWN_READS:
        return
    asks = caller in (ASSISTANT_CLI, ASSISTANT_CLI_WITH_A_YES)
    cli = asks or caller == ASSISTANT_CLI_IN_BYPASS
    if asks:
        # What the request starts (a workflow run) asks as the chat does. A coding thread's
        # shell names no turn, so its own word on where the work came from counts as well.
        chat = conn.headers.get("x-jarvis-chat-session") or ""
        outside = WORK_FROM_OUTSIDE_HEADER in conn.headers or turn_from_outside(chat)
        mark_asks_first(OUTSIDE if outside else ORDER)
    refusal = await asyncio.to_thread(
        assistant_refusal, conn.app, method, path, cli=cli, asks=caller == ASSISTANT_CLI,
        sent=await _sent(conn) if cli else None,
    )
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)


def assert_bind_safe(host: str, key: str | None) -> None:
    """Fail-closed: refuse a non-loopback bind without a control key.

    On a VPS the key is the only boundary — binding ``0.0.0.0`` with no key
    would expose an unauthenticated control surface. Desktop (127.0.0.1) needs
    no key to bind. An empty host means every address. Called at the bind site
    before uvicorn starts.
    """
    if host not in _LOOPBACK_HOSTS and not ck.is_control_key(key):
        raise RuntimeError(
            "Refusing to bind the Dodaios Control API to a non-loopback address "
            f"({host!r}) without a control key. The API key is the security "
            "boundary on a VPS — generate one first (control_key.ensure_control_key)."
        )
