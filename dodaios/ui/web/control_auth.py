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
- ``assert_bind_safe`` — fail-closed boot check (cloud-first): never expose a
  non-loopback bind without a key.
"""
from __future__ import annotations

import ipaddress
import logging

from fastapi import HTTPException, Request, status

from dodaios.core import control_key as ck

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


def _bearer_token(request: Request) -> str | None:
    """Extract a non-empty Bearer token, or ``None``. Never logs it."""
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


def person_at_window(request: Request) -> bool:
    """Whether the request positively comes from the person at the app's window.

    The person is identified by what only the desktop UI carries: its session
    cookie, or (open local access, the default, has no cookie at all) the
    browser-set ``Sec-Fetch-Site: same-origin`` header on a request without an
    ``Authorization`` header. A script presenting the control key, an
    in-process app command the brain made, and a local process presenting no
    credential at all are not the person.

    Honest limit: ``Sec-Fetch-Site`` is a "forbidden header" for page scripts,
    so a page cannot fake it, but a local process that deliberately forges it
    is indistinguishable from the WebView. This tells a person from an agent
    that follows its instructions; it is not a boundary against malware.
    """
    if validate_token(request.cookies.get(COOKIE_NAME, "")):
        return True
    if _bearer_token(request) is not None:
        return False
    return request.headers.get("sec-fetch-site", "").strip().lower() == "same-origin"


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


def assert_bind_safe(host: str, key: str | None) -> None:
    """Fail-closed: refuse a non-loopback bind without a control key.

    On a VPS the key is the only boundary — binding ``0.0.0.0`` with no key
    would expose an unauthenticated control surface. Desktop (127.0.0.1) needs
    no key to bind. Called at the bind site before uvicorn starts.
    """
    if host and host not in _LOOPBACK_HOSTS and not key:
        raise RuntimeError(
            "Refusing to bind the Dodaios Control API to a non-loopback address "
            f"({host!r}) without a control key. The API key is the security "
            "boundary on a VPS — generate one first (control_key.ensure_control_key)."
        )
