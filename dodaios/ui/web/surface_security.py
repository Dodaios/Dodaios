"""Global Host, Origin, and credential guard for Jarvis web surfaces.

The desktop UI, a normal browser, ``jarvisctl``, and public provider callbacks
all share one ASGI application.  Route-local authentication is therefore not a
safe outer boundary: a newly mounted router or WebSocket can otherwise become
public by accident.  :class:`SurfaceSecurity` is the dependency-light outer
guard used by both the serve-first bootstrap and the full FastAPI app.

The module intentionally imports neither FastAPI nor Starlette.  Credential
stores are imported lazily only when a protected request presents a credential,
so applying the guard cannot add their import graphs to the boot critical path.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from http.cookies import CookieError, SimpleCookie
from typing import Any, ClassVar, Literal
from urllib.parse import parse_qs, urlsplit

from dodaios.core.branding import SESSION_COOKIE_NAME
from dodaios.core.peer_owner import peer_is_local_user
from dodaios.core.route_safety import TURN_HOST_VIA

log = logging.getLogger(__name__)

COOKIE_NAME = SESSION_COOKIE_NAME
MOBILE_COOKIE_NAME = "jarvis_mobile"
MOBILE_COOKIE_PATH = "/api/mobile/app"
_MOBILE_COOKIE_MAX_AGE_S = 365 * 24 * 3600

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SAFE_HTTP_METHODS = frozenset({"GET", "HEAD"})
_UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._~-]+$")
_PORT_RE = re.compile(r"[0-9]{1,5}")

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]
CredentialValidator = Callable[[str], bool]
AuthKind = Literal["control", "session", "open", "mcp", "gateway", "mobile", "mobile_cookie"]
Origin = tuple[str, str, int | None]

_BOOTSTRAP_TOKEN_LOCK = threading.Lock()
_BOOTSTRAP_TOKENS: set[str] = set()


# ---------------------------------------------------------------------------
# Optional browser lock — "ask for the Control Key in a browser".
#
# OFF by default: a request whose Host header AND client peer are BOTH
# loopback — and that carries no forwarding-indicator header — is authorized
# without any credential, so opening the UI on the very machine Jarvis runs on
# never shows the lock screen. The Control Key stays mandatory for every
# non-loopback caller (LAN, VPS, reverse proxy) regardless of this flag; the
# one caveat is a headerless L4 relay on the same machine, which no request
# inspection can detect (see open_access_granted). The flag is shared
# module-globally (like the WS ticket store) so the fast-boot boundary, the
# full app's boundary, and the live Settings toggle agree within one process.
# ---------------------------------------------------------------------------
_BROWSER_LOGIN_LOCK = threading.Lock()
_BROWSER_LOGIN_REQUIRED: bool | None = None


def _read_browser_login_required_from_config() -> bool:
    """Raw ``[ui].require_browser_login`` read (no ``load_config``).

    Dependency-light on purpose (stdlib ``tomllib`` only) so the fast-boot
    boundary can answer before the heavy config graph imports. A missing file
    or field means the schema default (``False`` — no browser lock); a file or
    value that cannot be read fails closed (``True``) until the real config load
    seeds the value via :func:`set_browser_login_required`.
    """
    import tomllib

    path = (os.environ.get("JARVIS_CONFIG") or "").strip()
    try:
        if not path:
            from dodaios.core.identity_boot import resolve_config_file

            repo_root = os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            )
            path = str(resolve_config_file(repo_root))
        with open(path, "rb") as fh:
            raw = fh.read()
        # The atomic config writer tolerates a UTF-8 BOM (AP-7); tomllib does not.
        data = tomllib.loads(raw.removeprefix(b"\xef\xbb\xbf").decode("utf-8"))
        value = data.get("ui", {}).get("require_browser_login", False)
    except FileNotFoundError:
        value = False
    except Exception:  # broad-except: whatever is wrong with the file, the lock holds
        return True
    value = os.environ.get("JARVIS__UI__REQUIRE_BROWSER_LOGIN", value)
    # The spellings of "off" that the full config load accepts.
    return str(value).strip().lower() not in {"false", "0", "0.0", "no", "off", "n", "f"}


def browser_login_required() -> bool:
    """Whether a loopback browser must present the Control Key (lazy-seeded)."""
    global _BROWSER_LOGIN_REQUIRED
    with _BROWSER_LOGIN_LOCK:
        if _BROWSER_LOGIN_REQUIRED is None:
            _BROWSER_LOGIN_REQUIRED = _read_browser_login_required_from_config()
        return _BROWSER_LOGIN_REQUIRED


def set_browser_login_required(required: bool) -> None:
    """Seed/override the browser-lock flag (config load + live Settings toggle)."""
    global _BROWSER_LOGIN_REQUIRED
    with _BROWSER_LOGIN_LOCK:
        _BROWSER_LOGIN_REQUIRED = bool(required)


def reset_browser_login_required() -> None:
    """Test hook: forget the cached flag so the next read re-derives it."""
    global _BROWSER_LOGIN_REQUIRED
    with _BROWSER_LOGIN_LOCK:
        _BROWSER_LOGIN_REQUIRED = None


def _register_bootstrap_tokens(tokens: Iterable[str]) -> None:
    """Register process-local tokens that may only mint one UI session."""
    valid = {token for token in tokens if isinstance(token, str) and token}
    if not valid:
        return
    with _BOOTSTRAP_TOKEN_LOCK:
        _BOOTSTRAP_TOKENS.update(valid)


def _bootstrap_token_is_valid(token: str) -> bool:
    with _BOOTSTRAP_TOKEN_LOCK:
        return token in _BOOTSTRAP_TOKENS


def _consume_bootstrap_token(token: str) -> bool:
    """Atomically consume a bootstrap token so concurrent replay fails."""
    with _BOOTSTRAP_TOKEN_LOCK:
        if token not in _BOOTSTRAP_TOKENS:
            return False
        _BOOTSTRAP_TOKENS.remove(token)
        return True


# One-time WebSocket handshake tickets. WebKit (Safari / WKWebView on macOS,
# WebKitGTK on Linux) does not attach the HttpOnly + SameSite=Strict session
# cookie to a WebSocket handshake — the same cookie that authenticates every
# fetch — so cookie-only WS auth silently bricks the live event channel on
# every non-Chromium engine (BUG-065). A ticket is minted over an
# authenticated HTTP request (where the cookie IS sent on all engines),
# expires quickly, and is consumed on first presentation, so a leaked URL
# cannot be replayed. Process-local and shared module-globally so a ticket
# minted by the fast-boot bootstrap's boundary instance stays valid for the
# real app's boundary instance after the serve-first handoff.
_WS_TICKET_LOCK = threading.Lock()
_WS_TICKETS: dict[str, float] = {}
_WS_TICKET_TTL_S = 60.0
_WS_TICKET_MAX_LIVE = 256  # runaway-mint guard; a UI needs a handful


def _mint_ws_ticket() -> str | None:
    """Mint a single-use, short-lived WebSocket ticket (None when saturated)."""
    now = time.monotonic()
    with _WS_TICKET_LOCK:
        expired = [ticket for ticket, expiry in _WS_TICKETS.items() if expiry < now]
        for ticket in expired:
            del _WS_TICKETS[ticket]
        if len(_WS_TICKETS) >= _WS_TICKET_MAX_LIVE:
            return None
        ticket = secrets.token_urlsafe(32)
        _WS_TICKETS[ticket] = now + _WS_TICKET_TTL_S
        return ticket


def _consume_ws_ticket(ticket: str) -> bool:
    """Atomically consume a live ticket; expired or replayed tickets fail."""
    if not ticket:
        return False
    with _WS_TICKET_LOCK:
        expiry = _WS_TICKETS.pop(ticket, None)
    return expiry is not None and expiry >= time.monotonic()


def reset_ws_tickets() -> None:
    """Test hook: clears the ticket store entirely."""
    with _WS_TICKET_LOCK:
        _WS_TICKETS.clear()


_SESSION_RATE_LOCK = threading.Lock()
#: Per client, least recently failing first: when each failed attempt was made.
_SESSION_FAILURES: dict[str, dict[tuple[str, object], float]] = {}
_SESSION_FAIL_WINDOW_S = 60.0
_SESSION_FAIL_MAX = 20
#: All clients that relays name, together: a program on this computer can put another
#: address into ``X-Forwarded-For`` with every guess.
_RELAYED = "relayed"
_RELAYED_FAIL_MAX = 200
_LAST_SESSION_FAILURE = float("-inf")
_SESSION_RATE_MAX_CLIENTS = 1024

_DEFAULT_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", b"frame-ancestors 'self'"),
)
# A page of the app itself (HTML without a policy of its own) is never framed: a
# sandbox belongs to the frame, so a local page in the browser panel could lead its
# frame here and keep the rights it had. And the frames on it, a look or a page an
# agent wrote, stay on this app or a program on this computer: their own policy
# does not govern where their script sends them. ``about:`` is the srcdoc frames; a
# click on a mail address or phone number leaves the page as it is.
_APP_PAGE_CSP = b"frame-ancestors 'none'; frame-src 'self' about: mailto: tel: " + b" ".join(
    f"{scheme}://{host}:*".encode() for scheme in ("http", "https")
    for host in ("localhost", "127.0.0.1", "0.0.0.0")  # noqa: S104 - an address to frame
)


def _client_keys(scope: Scope) -> tuple[str, ...]:
    """Whose failed attempts count together: one address's, and all relayed ones'.

    This computer's own is shared. Guesses that come through a relay on it, or from
    another account, never lock out the person's own programs, nor their coding threads.
    """
    client = scope.get("client")
    host = str(client[0]) if isinstance(client, (tuple, list)) and client else "unknown"
    marks = _relay_marks(scope)
    if host not in _LOOPBACK_HOSTS:  # a named one is any text the relay was sent
        return (f"relayed {host}", _RELAYED) if marks else (host,)
    own = peer_is_local_user(scope)
    if marks:
        own_proxy = own and marks == {b"via"} and _headers(scope, "via") == [TURN_HOST_VIA]
        return ("turn host" if own_proxy else "relay",)
    return (host if own else "another account",)


def _session_rate_limited(scope: Scope) -> bool:
    now = time.monotonic()
    cutoff = now - _SESSION_FAIL_WINDOW_S
    if _LAST_SESSION_FAILURE < cutoff:  # so an ordinary call pays for no lookup of its account
        return False
    client_keys = _client_keys(scope)
    with _SESSION_RATE_LOCK:
        for client_key in client_keys:
            stamps = _SESSION_FAILURES.get(client_key, {})
            fresh = sum(1 for t in stamps.values() if t >= cutoff)
            if fresh >= (_RELAYED_FAIL_MAX if client_key == _RELAYED else _SESSION_FAIL_MAX):
                return True
    return False


def _record_session_failure(scope: Scope, bearer: str | None = None) -> None:
    """Count a failed attempt. A Bearer counts once: a program that keeps sending
    an old key guesses nothing, and must not lock out the others at its address."""
    global _LAST_SESSION_FAILURE
    now = time.monotonic()
    cutoff = now - _SESSION_FAIL_WINDOW_S
    key = object() if bearer is None else hashlib.sha256(bearer.encode("latin-1")).digest()
    client_keys = _client_keys(scope)
    guess = (client_keys[0], key)
    with _SESSION_RATE_LOCK:
        _LAST_SESSION_FAILURE = now
        for client_key in client_keys:
            old = _SESSION_FAILURES.pop(client_key, {})
            stamps = {g: t for g, t in old.items() if t >= cutoff}
            if len(_SESSION_FAILURES) >= _SESSION_RATE_MAX_CLIENTS:
                del _SESSION_FAILURES[next(iter(_SESSION_FAILURES))]
            stamps.setdefault(guess, now)
            _SESSION_FAILURES[client_key] = stamps


def _clear_session_failures(scope: Scope) -> None:
    client_key = _client_keys(scope)[0]
    with _SESSION_RATE_LOCK:
        _SESSION_FAILURES.pop(client_key, None)


def reset_session_rate_limit() -> None:
    """Test hook: clears recorded failed session-bootstrap attempts."""
    with _SESSION_RATE_LOCK:
        _SESSION_FAILURES.clear()


def default_security_headers() -> dict[str, str]:
    """The same headers for an answer that is sent outside this guard."""
    return {name.decode(): value.decode() for name, value in _DEFAULT_SECURITY_HEADERS}


def _with_security_headers(scope: Scope, send: Send) -> Send:
    """Attach default framing and MIME-sniffing headers on HTTP responses if absent."""
    if scope.get("type") != "http":
        return send

    async def wrapped(message: dict[str, Any]) -> None:
        if message.get("type") == "http.response.start":
            raw_headers = list(message.get("headers") or ())
            present = {bytes(name).lower(): bytes(value) for name, value in raw_headers}
            added = [pair for pair in _DEFAULT_SECURITY_HEADERS if pair[0] not in present]
            is_page = present.get(b"content-type", b"").lower().startswith(b"text/html")
            if is_page and b"content-security-policy" not in present:
                added[-1] = (b"content-security-policy", _APP_PAGE_CSP)
            if added:
                message = {**message, "headers": raw_headers + added}
        await send(message)

    return wrapped


def _iter_values(value: str | Iterable[str] | None) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in value)


_HEADER_INDEX_CACHE = threading.local()


def _header_index(scope: Scope) -> dict[bytes, list[str]]:
    """Build a single-pass header map per ASGI request without mutating ``scope``."""
    raw_headers = scope.get("headers", ())
    cached = getattr(_HEADER_INDEX_CACHE, "entry", None)
    try:
        raw_len = len(raw_headers)
    except TypeError:  # non-sized header iterable skips single-pass cache
        raw_len = -1
    if cached is not None and cached[0] is raw_headers and cached[1] == raw_len:
        return cached[2]

    index: dict[bytes, list[str]] = {}
    bad: set[bytes] = set()
    for raw_name, raw_value in raw_headers:
        key = bytes(raw_name).lower()
        if key in bad:
            continue
        try:
            val = bytes(raw_value).decode("latin-1").strip()
        except (AttributeError, UnicodeDecodeError):
            bad.add(key)
            index.pop(key, None)
            continue
        bucket = index.get(key)
        if bucket is None:
            index[key] = [val]
        else:
            bucket.append(val)
    if raw_len >= 0:
        _HEADER_INDEX_CACHE.entry = (raw_headers, raw_len, index)
    return index


def _headers(scope: Scope, name: str) -> list[str]:
    values = _header_index(scope).get(name.lower().encode("latin-1"))
    return list(values) if values else []


def _single_header(scope: Scope, name: str) -> str | None:
    values = _headers(scope, name)
    if len(values) != 1:
        return None
    return values[0]


def _normalise_hostname(value: str) -> str | None:
    host = value.strip().rstrip(".")
    if not host or any(ch.isspace() for ch in host):
        return None
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        return host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return None


def _parse_authority(value: str) -> tuple[str, int | None] | None:
    """Parse a Host/authority value without accepting URL-like ambiguity."""
    authority = value.strip()
    if (
        not authority
        or any(ch.isspace() for ch in authority)
        or any(ch in authority for ch in "/\\@,?#")
    ):
        return None

    host_text: str
    port: int | None = None
    if authority.startswith("["):
        closing = authority.find("]")
        if closing <= 1:
            return None
        host_text = authority[1:closing]
        suffix = authority[closing + 1 :]
        if suffix:
            if not suffix.startswith(":") or not _PORT_RE.fullmatch(suffix[1:]):
                return None
            port = int(suffix[1:])
    elif authority.count(":") == 1:
        host_text, port_text = authority.rsplit(":", 1)
        if not _PORT_RE.fullmatch(port_text):
            return None
        port = int(port_text)
    elif ":" in authority:
        # RFC 3986 requires an IPv6 literal in an authority to be bracketed.
        return None
    else:
        host_text = authority

    if port is not None and not 0 < port <= 65535:
        return None
    host = _normalise_hostname(host_text)
    if host is None:
        return None
    return host, port


def _parse_url_host(value: str) -> str | None:
    raw = value.strip()
    if not raw:
        return None
    if "://" not in raw:
        parsed = _parse_authority(raw)
        return parsed[0] if parsed is not None else None
    try:
        split = urlsplit(raw)
        if split.scheme.lower() not in {"http", "https", "ws", "wss"}:
            return None
        if split.username is not None or split.password is not None:
            return None
        return _normalise_hostname(split.hostname or "")
    except (ValueError, UnicodeError):
        return None


def _parse_origin(value: str) -> Origin | None:
    raw = value.strip()
    if not raw or raw.lower() == "null" or any(ch.isspace() for ch in raw):
        return None
    try:
        split = urlsplit(raw)
        scheme = split.scheme.lower()
        if scheme not in {"http", "https"}:
            return None
        if split.username is not None or split.password is not None:
            return None
        if split.path not in {"", "/"} or split.query or split.fragment:
            return None
        host = _normalise_hostname(split.hostname or "")
        if host is None:
            return None
        port = split.port
    except (ValueError, UnicodeError):
        return None
    if port == (80 if scheme == "http" else 443):
        port = None
    return scheme, host, port


def _scope_authority(scope: Scope) -> tuple[str, int | None] | None:
    host = _single_header(scope, "host") or _single_header(scope, ":authority")
    return _parse_authority(host) if host is not None else None


def _scope_origin(scope: Scope) -> Origin | None:
    authority = _scope_authority(scope)
    if authority is None:
        return None
    scheme = str(scope.get("scheme", "http") or "http").lower()
    scheme = {"ws": "http", "wss": "https"}.get(scheme, scheme)
    if scheme not in {"http", "https"}:
        return None
    host, port = authority
    if port == (80 if scheme == "http" else 443):
        port = None
    return scheme, host, port


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _env_trusted_hosts() -> tuple[str, ...]:
    raw = os.environ.get("JARVIS_TRUSTED_HOSTS", "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _trusted_hostnames(
    *,
    trusted_hosts: str | Iterable[str] | None = None,
    public_urls: str | Iterable[str] | None = None,
    vite_dev_url: str | None = None,
) -> frozenset[str]:
    result = set(_LOOPBACK_HOSTS)
    for item in (*_env_trusted_hosts(), *_iter_values(trusted_hosts)):
        host = _parse_url_host(item)
        if host is not None:
            result.add(host)
    for item in (*_iter_values(public_urls), *_iter_values(vite_dev_url)):
        host = _parse_url_host(item)
        if host is not None:
            result.add(host)
    return frozenset(result)


def _trusted_origin_values(
    *,
    trusted_origins: str | Iterable[str] | None = None,
    public_urls: str | Iterable[str] | None = None,
    vite_dev_url: str | None = None,
) -> frozenset[Origin]:
    result: set[Origin] = set()
    for item in (
        *_iter_values(trusted_origins),
        *_iter_values(public_urls),
        *_iter_values(vite_dev_url),
    ):
        origin = _parse_origin(item)
        if origin is not None:
            result.add(origin)
    return frozenset(result)


def scope_host_is_trusted(
    scope: Scope,
    *,
    trusted_hosts: str | Iterable[str] | None = None,
    public_urls: str | Iterable[str] | None = None,
    vite_dev_url: str | None = None,
) -> bool:
    """Return whether ``scope`` carries a non-ambiguous trusted Host header.

    Loopback names and syntactically valid IP literals are accepted on any
    port.  DNS names must be configured by URL, constructor argument, or the
    comma-separated ``JARVIS_TRUSTED_HOSTS`` environment variable.
    """
    authority = _scope_authority(scope)
    if authority is None:
        return False
    host, _ = authority
    if _is_ip_literal(host):
        return True
    return host in _trusted_hostnames(
        trusted_hosts=trusted_hosts,
        public_urls=public_urls,
        vite_dev_url=vite_dev_url,
    )


def scope_origin_is_trusted(
    scope: Scope,
    *,
    trusted_origins: str | Iterable[str] | None = None,
    public_urls: str | Iterable[str] | None = None,
    vite_dev_url: str | None = None,
    required: bool = False,
) -> bool:
    """Validate an Origin against the exact request or configured origins.

    A missing Origin is accepted only when ``required`` is false.  ``null``,
    malformed, multi-value, and foreign origins always fail.
    """
    values = _headers(scope, "origin")
    if not values:
        return not required
    if len(values) != 1:
        return False
    origin = _parse_origin(values[0])
    if origin is None:
        return False
    if origin == _scope_origin(scope):
        return True
    return origin in _trusted_origin_values(
        trusted_origins=trusted_origins,
        public_urls=public_urls,
        vite_dev_url=vite_dev_url,
    )


def is_loopback_request(scope: Scope) -> bool:
    """True for a direct loopback-client-to-loopback-Host request.

    Requiring both loopback endpoints avoids treating a public request forwarded
    by a same-host reverse proxy as local merely because the proxy's peer socket
    is ``127.0.0.1``.
    """
    authority = _scope_authority(scope)
    if authority is None:
        return False
    request_host, _ = authority
    try:
        host_is_loopback = ipaddress.ip_address(request_host).is_loopback
    except ValueError:
        host_is_loopback = request_host == "localhost"
    if not host_is_loopback:
        return False
    client = scope.get("client")
    client_host = str(client[0]) if isinstance(client, (tuple, list)) and client else ""
    try:
        return ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        return client_host == "localhost"


def is_secure_or_loopback(scope: Scope) -> bool:
    """True for HTTPS/WSS or a direct loopback-client-to-loopback-Host request."""
    if str(scope.get("scheme", "")).lower() in {"https", "wss"}:
        return True
    return is_loopback_request(scope) and not _relay_indicator_present(scope)


# Headers a forwarding intermediary (HTTP reverse proxy, CDN edge, tunnel
# agent) stamps onto relayed requests. Their presence proves the loopback
# peer socket belongs to a relay, not to the local user's own client — open
# access must then refuse, or a remote caller behind the relay could claim
# ``Host: 127.0.0.1`` and look local.
_RELAY_INDICATOR_HEADERS = frozenset(
    {
        b"cdn-loop",
        b"cf-connecting-ip",
        b"cf-connecting-ipv6",
        b"cf-ray",
        b"do-connecting-ip",
        b"fastly-client-ip",
        b"fly-client-ip",
        b"forwarded",
        b"true-client-ip",
        b"via",
        b"x-appengine-user-ip",
        b"x-azure-clientip",
        b"x-azure-socketip",
        b"x-client-ip",
        b"x-cluster-client-ip",
        b"x-envoy-external-address",
        b"x-original-host",
        b"x-real-ip",
    }
)
_RELAY_INDICATOR_PREFIXES = (b"x-forwarded-", b"x-original-forwarded-")


def _relay_marks(scope: Scope) -> set[bytes]:
    return {
        name
        for name in _header_index(scope)
        if name in _RELAY_INDICATOR_HEADERS or name.startswith(_RELAY_INDICATOR_PREFIXES)
    }

#: Public tuple of edge/proxy forwarding headers that mark a request as off-loopback.
EDGE_FORWARDING_HEADERS: tuple[str, ...] = _RELAY_INDICATOR_HEADERS

#: HTTP 403 error message returned when an admin route is hit off loopback or via an edge proxy.
ADMIN_OFF_EDGE_DETAIL = "Administration endpoints are restricted to local loopback."

#: Admin path prefixes where ANY HTTP method is restricted to direct local loopback.
_ADMIN_ANY_METHOD_PREFIXES: tuple[str, ...] = (
    "/api/control/api-key",
    "/api/secrets",
    "/api/control/secrets",
)

#: Admin paths where unsafe HTTP methods (POST/PUT/PATCH/DELETE) stay off the edge.
_ADMIN_UNSAFE_METHOD_PREFIXES: tuple[str, ...] = (
    "/api/settings/restart-app",
    "/api/settings/restart-unelevated",
    "/api/plugins",
    "/api/marketplace/install",
    "/api/marketplace/uninstall",
    "/api/marketplace/plugins/install",
    "/api/marketplace/plugins/uninstall",
    "/api/control/config",
    "/api/config",
)


def _host_is_loopback(host: str) -> bool:
    """True only for genuine loopback addresses (including IPv4-mapped IPv6)."""
    candidate = host.strip().lower()
    if not candidate:
        return False
    if candidate == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        log.debug("surface_security: host %r is not a loopback IP literal", host)
        return False
    if addr.is_loopback:
        return True
    mapped = getattr(addr, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


def _relay_indicator_present(scope: Scope) -> bool:
    return bool(_relay_marks(scope))


def is_edge_forwarded_scope(scope: Scope) -> bool:
    """True when *scope* carries any reverse-proxy / CDN forwarding header."""
    return _relay_indicator_present(scope)


def is_loopback_peer_scope(scope: Scope) -> bool:
    """True only when *scope* came directly from a loopback peer with no edge headers."""
    if is_edge_forwarded_scope(scope):
        return False
    client = scope.get("client")
    if not (isinstance(client, (tuple, list)) and client):
        return False
    return _host_is_loopback(str(client[0]))


def _path_matches_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(f"{prefix}/")


def is_admin_surface_path(path: str, method: str) -> bool:
    """True when ``(path, method)`` targets a local-only administration surface (ADR-0045)."""
    normalized_path = (path or "").rstrip("/") or "/"
    upper_method = (method or "GET").upper()
    if any(_path_matches_prefix(normalized_path, p) for p in _ADMIN_ANY_METHOD_PREFIXES):
        return True
    if upper_method in _UNSAFE_HTTP_METHODS:
        return any(_path_matches_prefix(normalized_path, p) for p in _ADMIN_UNSAFE_METHOD_PREFIXES)
    return False


def foreign_site_initiated(scope: Scope) -> bool:
    """True when a browser says another site started this request.

    Browsers stamp ``Sec-Fetch-Site`` on every request, including the ones
    that carry no ``Origin``: an ``<img>``, a ``<script>``, a ``no-cors``
    fetch, or a navigation another site triggered. Those requests ride the
    session cookie and loopback open access exactly like the app's own, so
    the header is the only signal that tells them apart. ``same-site`` counts
    as foreign too: ports do not separate sites, so any other server on
    ``127.0.0.1`` (a preview server, another local app) is "same-site" here.
    Clients that send no fetch metadata (CLIs, older browsers) are unaffected.
    """
    return any(
        value.strip().lower() in {"cross-site", "same-site"}
        for value in _headers(scope, "sec-fetch-site")
    )


def chrome_transport_allowed(scope: Scope) -> bool:
    """Only the two extension transport endpoints have independent pairing auth."""
    kind = scope.get("type")
    path = scope.get("path")
    method = str(scope.get("method", "GET")).upper()
    if not (
        (kind == "http" and path == "/api/society/browser/chrome/pair" and method == "POST")
        or (kind == "websocket" and path == "/api/society/browser/chrome/connect")
    ):
        return False
    if not is_loopback_request(scope) or _relay_indicator_present(scope):
        return False
    origins = _headers(scope, "origin")
    # An extension's privileged fetch may omit Origin; ordinary webpages must
    # never use this path. The route still requires a one-time code or token.
    return not origins or (
        len(origins) == 1 and bool(re.fullmatch(r"chrome-extension://[a-p]{32}", origins[0]))
    )


def open_access_granted(scope: Scope) -> bool:
    """True when the optional browser lock is OFF and the request is local.

    "Local" means BOTH ends are loopback (see :func:`is_loopback_request`)
    AND the request carries no forwarding-indicator header — so a LAN, VPS,
    or well-behaved reverse-proxy surface never opens — AND, where the
    listener can tell (``peer_owner``), the connecting process runs under
    this user's account: loopback is shared by every account on the machine,
    and another account is not "the machine's own user". Honest limitation: a
    raw TCP relay that adds no headers (``ssh -L``, ``socat``, an L4 tunnel)
    is indistinguishable from a local client at this layer; whoever forwards
    the Jarvis port to a network re-exposes the instance and must turn the
    browser lock ON (documented in the Control-Key guide). When open access
    grants, the validity of any credential the caller happens to present is
    irrelevant — the machine's own user is trusted by decision, not by token.
    """
    return (
        not browser_login_required()
        and is_loopback_request(scope)
        and not _relay_indicator_present(scope)
        and peer_is_local_user(scope)
    )


def build_set_cookie_header(token: str, secure: bool) -> str:
    """Build the process-session cookie without importing a web framework."""
    if not token or not _TOKEN_RE.fullmatch(token):
        raise ValueError("session token must be a non-empty URL-safe value")
    cookie = SimpleCookie()
    cookie[COOKIE_NAME] = token
    morsel = cookie[COOKIE_NAME]
    morsel["path"] = "/"
    morsel["httponly"] = True
    morsel["samesite"] = "Strict"
    if secure:
        morsel["secure"] = True
    return morsel.OutputString()


def append_session_cookie(response: Any, token: str, secure: bool) -> Any:
    """Append a session cookie to a Starlette-like response and return it."""
    value = build_set_cookie_header(token, secure)
    headers = getattr(response, "headers", None)
    append = getattr(headers, "append", None)
    if callable(append):
        append("set-cookie", value)
        return response
    raw_headers = getattr(response, "raw_headers", None)
    if isinstance(raw_headers, list):
        raw_headers.append((b"set-cookie", value.encode("latin-1")))
        return response
    raise TypeError("response does not expose appendable headers")


def _presented_bearer(scope: Scope) -> tuple[bool, str | None]:
    values = _headers(scope, "authorization")
    if not values:
        return False, None
    if len(values) != 1:
        return True, None
    scheme, separator, token = values[0].partition(" ")
    if separator and scheme.lower() == "bearer" and token.strip():
        return True, token.strip()
    return True, None


def build_mobile_cookie_header(token: str, secure: bool) -> str:
    """Build the HttpOnly mobile-device cookie scoped strictly to ``/api/mobile/app``."""
    if not token or not _TOKEN_RE.fullmatch(token):
        raise ValueError("mobile device token must be a non-empty URL-safe value")
    cookie = SimpleCookie()
    cookie[MOBILE_COOKIE_NAME] = token
    morsel = cookie[MOBILE_COOKIE_NAME]
    morsel["path"] = MOBILE_COOKIE_PATH
    morsel["httponly"] = True
    morsel["samesite"] = "Strict"
    morsel["max-age"] = str(_MOBILE_COOKIE_MAX_AGE_S)
    if secure:
        morsel["secure"] = True
    return morsel.OutputString()


def build_clear_mobile_cookie_header(secure: bool) -> str:
    """Expire the mobile-device cookie on unpair or revocation."""
    cookie = SimpleCookie()
    cookie[MOBILE_COOKIE_NAME] = ""
    morsel = cookie[MOBILE_COOKIE_NAME]
    morsel["path"] = MOBILE_COOKIE_PATH
    morsel["httponly"] = True
    morsel["samesite"] = "Strict"
    morsel["max-age"] = "0"
    if secure:
        morsel["secure"] = True
    return morsel.OutputString()


def _presented_cookie(scope: Scope, name: str) -> str | None:
    found: list[str] = []
    for header in _headers(scope, "cookie"):
        try:
            cookie = SimpleCookie()
            cookie.load(header)
        except (CookieError, ValueError):
            return None
        morsel = cookie.get(name)
        if morsel is not None and morsel.value:
            found.append(morsel.value)
    if not found or len(set(found)) != 1:
        return None
    return found[0]


def _presented_session_cookie(scope: Scope) -> str | None:
    return _presented_cookie(scope, COOKIE_NAME)


def _presented_mobile_cookie(scope: Scope) -> str | None:
    return _presented_cookie(scope, MOBILE_COOKIE_NAME)


def _default_control_key_validator(token: str) -> bool:
    try:
        from dodaios.core.control_key import verify_control_key

        return bool(verify_control_key(token))
    except Exception:
        return False


def _default_session_validator(token: str) -> bool:
    try:
        from dodaios.ui.web.missions_auth import validate_token

        return bool(validate_token(token))
    except Exception:
        return False


#: Scope key stamped by :class:`SurfaceSecurity` after it consumed a valid
#: one-time WebSocket ticket. Tickets are single-use, so a route-level
#: re-check can never re-validate the raw credential — it must honor this
#: process-internal stamp instead. Clients cannot forge it: ASGI scopes are
#: built by the server from the wire request; arbitrary keys never cross it.
WS_TICKET_SCOPE_KEY = "jarvis.ws_ticket_authenticated"


def credentials_valid(scope: Scope) -> bool:
    """Validate the credential carried by ``scope`` without Host/Origin checks.

    This is the route-level defense-in-depth helper for tool-capable sockets.
    A Bearer may be either the persistent control key or a registered ephemeral
    UI token.  Cookie credentials are ephemeral UI tokens.  Supplying any
    malformed Authorization header is authoritative and prevents cookie
    fallback.  A websocket the outer boundary authenticated via a one-time
    ticket (BUG-065: WebKit engines drop the HttpOnly session cookie from WS
    handshakes) carries the boundary's scope stamp — the ticket itself was
    already consumed and cannot be checked twice.
    """
    if scope.get(WS_TICKET_SCOPE_KEY) is True:
        return True
    if open_access_granted(scope):
        return True
    bearer_present, bearer = _presented_bearer(scope)
    if bearer_present:
        if bearer is None:
            return False
        if _default_control_key_validator(bearer):
            return True
        return _default_session_validator(bearer)

    token = _presented_session_cookie(scope)
    if token is None:
        return False
    return _default_session_validator(token)


async def _reject(
    scope: Scope,
    send: Send,
    *,
    status_code: int,
    detail: str,
    ws_code: int,
    authenticate: bool = False,
    receive: Receive | None = None,
) -> None:
    if scope.get("type") == "websocket":
        # Accept, then close with the specific code. Closing BEFORE the accept
        # turns into an opaque HTTP handshake failure that every browser
        # reports as code 1006 — indistinguishable from "server down", which
        # made a WebKit auth miss render as a permanent OFFLINE (BUG-065).
        # Accepting first costs nothing, leaks nothing, and lets the client
        # read the real 4401/4403 and react (mint a ticket, stop retrying).
        if receive is not None:
            await receive()  # consume the pending websocket.connect event
        await send({"type": "websocket.accept"})
        await send({"type": "websocket.close", "code": ws_code, "reason": detail})
        return
    body = json.dumps({"detail": detail}, separators=(",", ":")).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
    ]
    if authenticate:
        headers.append((b"www-authenticate", b"Bearer"))
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body})


async def reject_host(scope: Scope, send: Send, receive: Receive | None = None) -> None:
    """Reject an untrusted Host for HTTP or WebSocket before downstream code."""
    await _reject(
        scope,
        send,
        status_code=400,
        detail="Untrusted Host header.",
        ws_code=4403,
        receive=receive,
    )


async def reject_origin(scope: Scope, send: Send, receive: Receive | None = None) -> None:
    """Reject a foreign, null, malformed, or required-but-missing Origin."""
    await _reject(
        scope,
        send,
        status_code=403,
        detail="Untrusted Origin header.",
        ws_code=4403,
        receive=receive,
    )


async def reject_unauthorized(scope: Scope, send: Send, receive: Receive | None = None) -> None:
    """Reject a request that lacks a valid Jarvis credential."""
    await _reject(
        scope,
        send,
        status_code=401,
        detail="Invalid or missing Dodaios credential.",
        ws_code=4401,
        authenticate=True,
        receive=receive,
    )


async def reject_admin_off_edge(
    scope: Scope, send: Send, receive: Receive | None = None
) -> None:
    """Reject an administration request that arrived off loopback or via an edge proxy."""
    await _reject(
        scope,
        send,
        status_code=403,
        detail=ADMIN_OFF_EDGE_DETAIL,
        ws_code=4403,
        receive=receive,
    )




def caller_gate(app: ASGIApp) -> ASGIApp:
    """``app``, once the table in ``society_caller`` lets this caller call this route."""

    async def call(scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") in {"http", "websocket"}:
            from .society_caller import refusal, with_its_caller

            scope = await with_its_caller(scope)
            if (why := await refusal(scope)) is not None:
                await _reject(
                    scope, send, status_code=403, detail=why, ws_code=4403, receive=receive
                )
                return
        await app(scope, receive, send)

    return call


async def _reject_rate_limited(scope: Scope, send: Send, receive: Receive | None = None) -> None:
    await _reject(
        scope,
        send,
        status_code=429,
        detail="Too many failed sign-in attempts; retry shortly.",
        ws_code=4429,
        receive=receive,
    )


def _presented_ws_ticket(scope: Scope) -> str | None:
    """Extract the single ``ticket`` query value from a websocket scope.

    Returns ``None`` when absent; an ambiguous (repeated) or empty value is
    returned as ``""`` so the caller rejects instead of falling back to other
    credentials — presenting a ticket is authoritative, like a Bearer header.
    """
    raw = scope.get("query_string", b"")
    try:
        query = parse_qs(bytes(raw).decode("latin-1"), keep_blank_values=True)
    except (AttributeError, UnicodeDecodeError, ValueError):
        return None
    values = query.get("ticket")
    if values is None:
        return None
    if len(values) != 1:
        return ""
    return values[0]


def _is_static_request(path: str, method: str) -> bool:
    if method not in _SAFE_HTTP_METHODS:
        return False
    protected_prefixes = ("/api", "/ws", "/internal")
    return not any(path == prefix or path.startswith(f"{prefix}/") for prefix in protected_prefixes)


def _external_http_auth(path: str, method: str) -> bool:
    return (
        (path == "/api/telephony/voice" and method == "POST")
        or (path == "/api/marketplace/oauth/callback" and method == "GET")
        or (
            method == "POST"
            and re.fullmatch(
                r"/api/tasks/hooks/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", path
            )
            is not None
        )
    )


def _http_auth_exception(path: str, method: str) -> bool:
    return (
        # These exact routes authenticate a one-use pairing code, a scoped
        # paired credential, or a one-use opening ticket inside the handler.
        (path == "/api/computers/pairing/redeem" and method == "POST")
        or (path == "/api/computers/pairing/status" and method == "GET")
        or (
            path in {"/api/computers/pairing/launch", "/api/computers/pairing/disconnect"}
            and method == "POST"
        )
        or (path == "/api/computers/pairing/enter" and method in {"GET", "POST"})
        # A phone spends a one-use pairing code inside the handler (mobile_routes).
        or (path == "/api/mobile/pair/redeem" and method == "POST")
        or _is_static_request(path, method)
        # A page an agent wrote sends its reader here; it only shows the address it is given.
        or (path == "/api/outputs/leave" and method == "GET")
        or (path == "/api/health" and method == "GET")
        or (path == "/api/ui/shell-painted" and method == "POST")
        # First-boot reads remain public. Mutations use the same authenticated
        # session / trusted local-open policy as other application writes.
        or (method == "GET" and path in {"/api/onboarding/state", "/api/onboarding/terms"})
        or _external_http_auth(path, method)
    )


def _look_frame_request(path: str, method: str) -> bool:
    """A read of a look's frame file (``looks_routes.py``, docs/looks.md).

    The look runs in a sandboxed frame with an opaque origin, so its own loads
    arrive with ``Origin: null`` and no credential. These files are public
    pack content, every response limits the frame to its own folder by CSP,
    and only GET and HEAD pass; every other route keeps refusing the frame.
    """
    return method in {"GET", "HEAD"} and path.startswith("/looks-frame/")


def _clip_media_request(path: str, method: str) -> bool:
    """A read of a clip's library file (``clip_routes.py``, docs/clips-editor.md).

    The clip page plays its videos inside a sandboxed frame with an opaque
    origin, so those loads arrive with ``Origin: null`` (or none) and no
    credential. Each file is named by a random id, every response may run
    nothing, and only GET and HEAD pass; every other route keeps refusing the
    frame.
    """
    return method in {"GET", "HEAD"} and path.startswith("/clip-media/")


class SurfaceSecurity:
    """Pure-ASGI outer security boundary for every Jarvis HTTP/WS surface."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        vite_dev_url: str | None = None,
        public_urls: str | Iterable[str] | None = None,
        trusted_hosts: str | Iterable[str] | None = None,
        trusted_origins: str | Iterable[str] | None = None,
        bootstrap_tokens: tuple[str, ...] = (),
        control_key_validator: CredentialValidator | None = None,
        session_validator: CredentialValidator | None = None,
        allow_remote_admin: bool = False,
    ) -> None:
        self.app = caller_gate(app)
        self._allow_remote_admin = bool(allow_remote_admin)
        self._trusted_hosts = _trusted_hostnames(
            trusted_hosts=trusted_hosts,
            public_urls=public_urls,
            vite_dev_url=vite_dev_url,
        )
        self._trusted_origins = _trusted_origin_values(
            trusted_origins=trusted_origins,
            public_urls=public_urls,
            vite_dev_url=vite_dev_url,
        )
        # Bootstrap credentials are deliberately separate from authenticated
        # sessions: they are accepted only by POST /api/ui/session, never as a
        # Bearer token or cookie on a protected API/WebSocket.
        _register_bootstrap_tokens(bootstrap_tokens)
        self._local_session_tokens: set[str] = set()
        self._control_key_validator = control_key_validator or _default_control_key_validator
        self._session_validator = session_validator or _default_session_validator

    def host_is_trusted(self, scope: Scope) -> bool:
        authority = _scope_authority(scope)
        if authority is None:
            return False
        host, _ = authority
        return _is_ip_literal(host) or host in self._trusted_hosts

    def origin_is_trusted(self, scope: Scope, *, required: bool = False) -> bool:
        values = _headers(scope, "origin")
        if not values:
            return not required
        if len(values) != 1:
            return False
        origin = _parse_origin(values[0])
        if origin is None:
            return False
        return origin == _scope_origin(scope) or origin in self._trusted_origins

    #: The only path where a per-client MCP token counts as a credential.
    #: Deliberately exact: the desktop UI routes are NOT key-gated — they rely
    #: on this guard — so a token accepted app-wide would open them too.
    _MCP_AGENT_SURFACE_PATH: ClassVar[str] = "/api/control/mcp/agents"

    def _mcp_token_accepted(self, scope: Scope, bearer: str) -> bool:
        """Whether ``bearer`` is a live MCP token AND this is the MCP path.

        An MCP token is a Bearer credential like the control key, so a request
        carrying one is not browser-shaped and needs no Origin (see the CSRF
        rule below). It is scoped to one path because it grants less: the agent
        ecosystem, never the rest of the Control API or the UI routes. The key of
        one chat turn (``control_key.turn_key``) is the same for the tools path, and
        that of a coding thread for the path it opens agents on.
        """
        path = str(scope.get("path", "") or "").rstrip("/")
        tools = self._MCP_AGENT_SURFACE_PATH.removesuffix("/agents")
        if path in (tools, f"{tools}/threads"):
            from dodaios.core.control_key import turn_of_key

            return turn_of_key(bearer) is not None
        if path != self._MCP_AGENT_SURFACE_PATH:
            return False
        try:
            from dodaios.mcp.agents import tokens
        except Exception:  # noqa: BLE001 — no MCP package → no such credential
            return False
        try:
            return tokens.store().verify(bearer) is not None
        except Exception:  # noqa: BLE001 — an unreadable token store denies, never crashes
            log.debug("surface security: MCP token check failed", exc_info=True)
            return False

    #: Where a paired phone's device token counts as a credential (and nowhere
    #: else): the phone companion's own routes. It grants the lead conversation
    #: on a phone, never the desktop settings, the Control API or a socket.
    _MOBILE_APP_PREFIX: ClassVar[str] = "/api/mobile/app/"

    def _mobile_token_accepted(self, scope: Scope, bearer: str) -> bool:
        if scope.get("type") != "http":
            return False
        if not str(scope.get("path", "") or "").startswith(self._MOBILE_APP_PREFIX):
            return False
        try:
            from dodaios.mobile.devices import device_token_valid
        except Exception:  # noqa: BLE001 — no companion package → no such credential
            return False
        return device_token_valid(bearer)

    def _authenticate(self, scope: Scope, *, control_key: bool = True) -> AuthKind | None:
        bearer_present, bearer = _presented_bearer(scope)
        if bearer_present:
            if bearer is None:
                return None
            if bearer in self._local_session_tokens:
                return "session"
            try:
                if control_key and self._control_key_validator(bearer):
                    return "control"
            except Exception:
                return None
            if self._mcp_token_accepted(scope, bearer):
                return "mcp"
            if self._mobile_token_accepted(scope, bearer):
                return "mobile"
            try:
                return "session" if self._session_validator(bearer) else None
            except Exception:
                return None
        mobile_token = _presented_mobile_cookie(scope)
        if mobile_token is not None and self._mobile_token_accepted(scope, mobile_token):
            return "mobile_cookie"
        token = _presented_session_cookie(scope)
        if token is None:
            return None
        if token in self._local_session_tokens:
            return "session"
        try:
            return "session" if self._session_validator(token) else None
        except Exception:
            return None

    async def _admit(
        self, scope: Scope, receive: Receive, send: Send, *, open_access: bool = True
    ) -> AuthKind | None:
        """How the caller is let in; ``None`` once it has been refused.

        A Bearer is a guess at the Control Key like one at ``/api/ui/session``, so
        after too many failures it is not compared with that key any more. The random
        tokens of phones, MCP clients and sessions cannot be guessed.
        """
        _, bearer = _presented_bearer(scope)
        limited = bearer is not None and _session_rate_limited(scope)
        auth_kind = self._authenticate(scope, control_key=not limited)
        # A write without an Origin has only its key to go by, so it is told of the limit.
        key_only = scope.get("method") in _UNSAFE_HTTP_METHODS and not _headers(scope, "origin")
        if auth_kind is None and open_access and open_access_granted(scope):
            if not (limited and key_only):
                return "open"
        if auth_kind is None and limited:
            await _reject_rate_limited(scope, send, receive)
        elif auth_kind is None:
            if bearer is not None:
                _record_session_failure(scope, bearer)
            await reject_unauthorized(scope, send, receive)
        return auth_kind

    def issued_session_presented(self, scope: Scope) -> bool:
        """Whether ``scope`` carries a session cookie THIS boundary issued.

        A set lookup only — no credential store is imported — so the fast-boot
        warming surface can ask it on the boot critical path (AP-26).
        """
        token = _presented_session_cookie(scope)
        return token is not None and token in self._local_session_tokens

    def _register_local_tokens_if_available(self) -> None:
        """Mirror bootstrap-issued tokens once the normal token store is loaded.

        Merely checking a bootstrap token must not import FastAPI or the token
        store.  Once the full app has naturally imported ``missions_auth``, this
        best-effort sync lets its route-local WebSocket guards recognize tokens
        issued while only the dependency-light holding app existed.
        """
        if not self._local_session_tokens:
            return
        module = sys.modules.get("dodaios.ui.web.missions_auth")
        register = getattr(module, "register_token", None) if module is not None else None
        if not callable(register):
            return
        for token in tuple(self._local_session_tokens):
            try:
                register(token)
            except Exception:  # noqa: S112 - best-effort sync must not block serving
                continue

    def sync_local_tokens(self) -> None:
        """Publish issued bootstrap sessions once the normal store is loaded."""
        self._register_local_tokens_if_available()

    def _consume_session_token(self, token: str) -> None:
        """Invalidate a one-time token after it has minted an HttpOnly session."""
        self._local_session_tokens.discard(token)
        module = sys.modules.get("dodaios.ui.web.missions_auth")
        revoke = getattr(module, "revoke_token", None) if module is not None else None
        if callable(revoke):
            try:
                revoke(token)
            except Exception:  # noqa: S110 - invalidation is best effort here
                pass

    def _issued_session_token_valid(self, token: str) -> bool:
        if token in self._local_session_tokens:
            return True
        try:
            return bool(self._session_validator(token))
        except Exception:
            return False

    async def _read_session_request(self, receive: Receive) -> dict[str, Any] | None:
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            kind = message.get("type")
            if kind == "http.disconnect":
                return None
            if kind != "http.request":
                return None
            body = bytes(message.get("body", b""))
            size += len(body)
            if size > 16 * 1024:
                return None
            chunks.append(body)
            if not message.get("more_body", False):
                break
        try:
            payload = json.loads(b"".join(chunks).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, TypeError):
            return None
        return payload if isinstance(payload, dict) else None

    async def _handle_session_request(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not is_secure_or_loopback(scope):
            await _reject(
                scope,
                send,
                status_code=403,
                detail="UI session bootstrap requires HTTPS or direct loopback.",
                ws_code=4403,
            )
            return

        payload = None
        if not _session_rate_limited(scope):
            payload = await self._read_session_request(receive)
        # Again: other attempts may have failed while this body was on its way.
        if _session_rate_limited(scope):
            await _reject_rate_limited(scope, send)
            return

        if payload is None:
            await _reject(
                scope,
                send,
                status_code=400,
                detail="Invalid UI session request.",
                ws_code=4400,
            )
            return

        control_value = payload.get("control_key")
        session_value = payload.get("session_token")
        control_token = control_value.strip() if isinstance(control_value, str) else ""
        session_token = session_value.strip() if isinstance(session_value, str) else ""
        if bool(control_token) == bool(session_token):
            await _reject(
                scope,
                send,
                status_code=400,
                detail="Provide exactly one UI session credential.",
                ws_code=4400,
            )
            return

        valid = False
        bootstrap_session = False
        if control_token:
            try:
                valid = bool(self._control_key_validator(control_token))
            except Exception:
                valid = False
        elif session_token:
            bootstrap_session = _bootstrap_token_is_valid(session_token)
            valid = bootstrap_session or self._issued_session_token_valid(session_token)
        if not valid:
            _record_session_failure(scope)
            await reject_unauthorized(scope, send)
            return
        _clear_session_failures(scope)
        if session_token:
            if bootstrap_session and not _consume_bootstrap_token(session_token):
                # A concurrent exchange already consumed the one-time token.
                await reject_unauthorized(scope, send)
                return
            self._consume_session_token(session_token)

        issued = secrets.token_urlsafe(32)
        self._local_session_tokens.add(issued)
        self._register_local_tokens_if_available()
        secure = str(scope.get("scheme", "")).lower() in {"https", "wss"}
        cookie = build_set_cookie_header(issued, secure)
        await send(
            {
                "type": "http.response.start",
                "status": 204,
                "headers": [
                    (b"cache-control", b"no-store"),
                    (b"content-length", b"0"),
                    (b"set-cookie", cookie.encode("latin-1")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    async def _handle_ws_ticket_request(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Mint a one-time WebSocket ticket for an already-authenticated caller.

        The ticket exists because WebKit engines drop the HttpOnly session
        cookie from WebSocket handshakes (BUG-065): the browser proves its
        session over plain HTTP here — where the cookie IS sent — and gets a
        short-lived, single-use credential its next WS handshake can carry.
        Framework-free and implemented at this boundary (like the session
        exchange above) so it exists identically behind the fast-boot
        bootstrap and the full app.
        """
        if not is_secure_or_loopback(scope):
            # Mirror the session exchange: a bearer credential must never be
            # minted over sniffable plain HTTP on a non-loopback bind.
            await _reject(
                scope,
                send,
                status_code=403,
                detail="WebSocket tickets require HTTPS or direct loopback.",
                ws_code=4403,
                receive=receive,
            )
            return
        auth_kind = await self._admit(scope, receive, send, open_access=False)
        if auth_kind is None:
            return
        if auth_kind == "session" and not self.origin_is_trusted(scope, required=True):
            await reject_origin(scope, send, receive)
            return
        ticket = _mint_ws_ticket()
        if ticket is None:
            await _reject(
                scope,
                send,
                status_code=503,
                detail="WebSocket ticket store is saturated; retry shortly.",
                ws_code=1013,
                receive=receive,
            )
            return
        body = json.dumps(
            {"ticket": ticket, "expires_in": int(_WS_TICKET_TTL_S)},
            separators=(",", ":"),
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _admin_request_blocked(self, scope: Scope, path: str, method: str) -> bool:
        """True when an administration endpoint is reached across the edge (ADR-0045)."""
        if self._allow_remote_admin:
            return False
        if not is_admin_surface_path(path, method):
            return False
        return not (is_loopback_peer_scope(scope) and is_loopback_request(scope))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        send = _with_security_headers(scope, send)

        if not self.host_is_trusted(scope):
            await reject_host(scope, send, receive)
            return

        path = str(scope.get("path", "") or "")
        method = str(scope.get("method", "GET") or "GET").upper()
        self._register_local_tokens_if_available()

        # A supplied Origin is never advisory: malformed, null, or foreign
        # values fail even on otherwise-public static and health requests.
        if chrome_transport_allowed(scope):
            # These exact local transports authenticate their first payload;
            # the extension never receives the general app control credential.
            await self.app(scope, receive, send)
            return
        if kind == "http" and (
            _look_frame_request(path, method) or _clip_media_request(path, method)
        ):
            await self.app(scope, receive, send)
            return
        if not self.origin_is_trusted(scope):
            await reject_origin(scope, send, receive)
            return

        if kind == "websocket" and path == "/api/telephony/media":
            await self.app(scope, receive, send)
            return

        if kind == "http":
            # Browser preflights do not carry cookies or Authorization. Let the
            # inner CORS middleware answer one from a configured other origin; the
            # app's own origin never sends any, so every other OPTIONS request
            # needs the credential of an ordinary one.
            if (
                method == "OPTIONS"
                and _headers(scope, "access-control-request-method")
                and _parse_origin(_single_header(scope, "origin") or "") in self._trusted_origins
            ):
                await self.app(scope, receive, send)
                return
            if path == "/api/ui/session" and method == "POST":
                await self._handle_session_request(scope, receive, send)
                return
            if path == "/api/ui/ws-ticket" and method == "POST":
                await self._handle_ws_ticket_request(scope, receive, send)
                return
            if path == "/api/ui/shell-painted" and method == "POST":
                if not self.origin_is_trusted(scope, required=True):
                    await reject_origin(scope, send, receive)
                    return
                await self.app(scope, receive, send)
                return
            if _http_auth_exception(path, method):
                await self.app(scope, receive, send)
                return
            if self._admin_request_blocked(scope, path, method):
                await reject_admin_off_edge(scope, send, receive)
                return

            auth_kind = await self._admit(scope, receive, send)
            if auth_kind is None:
                return
            # Cookie- and open-access requests are browser-shaped, so unsafe
            # methods keep the CSRF defense: a browser always attaches Origin
            # to POST/PUT/PATCH/DELETE. A local non-browser tool that sends no
            # Origin must present the control key instead (Bearer is exempt).
            if auth_kind in ("session", "open", "mobile_cookie") and method in _UNSAFE_HTTP_METHODS:
                if not self.origin_is_trusted(scope, required=True):
                    await reject_origin(scope, send, receive)
                    return
            # The same browser-shaped credentials on a SAFE method: a GET that
            # another site started (an <img>, a link, a no-cors fetch) carries
            # no Origin, so only fetch metadata can refuse it. A configured
            # trusted Origin (the Vite dev server) still passes.
            if (
                auth_kind in ("session", "open", "mobile_cookie")
                and foreign_site_initiated(scope)
                and not self.origin_is_trusted(scope, required=True)
            ):
                await reject_origin(scope, send, receive)
                return
            await self.app(scope, receive, send)
            return

        # A presented ticket is authoritative (no cookie fallback), mirroring
        # the Bearer rule: WebKit engines cannot attach the HttpOnly session
        # cookie to a WS handshake, so this one-time credential — minted via
        # POST /api/ui/ws-ticket over cookie-authenticated HTTP — is how a
        # non-Chromium browser opens the live event channel (BUG-065).
        # Transport rule mirrors the mint: HTTPS/WSS or direct loopback only.
        ticket = _presented_ws_ticket(scope)
        if ticket is not None:
            if not is_secure_or_loopback(scope):
                await _reject(
                    scope,
                    send,
                    status_code=403,
                    detail="WebSocket tickets require HTTPS or direct loopback.",
                    ws_code=4403,
                    receive=receive,
                )
                return
            if not _consume_ws_ticket(ticket):
                await reject_unauthorized(scope, send, receive)
                return
            if not self.origin_is_trusted(scope, required=True):
                await reject_origin(scope, send, receive)
                return
            # Stamp the scope so route-level defense-in-depth re-checks
            # (credentials_valid) recognize the already-consumed ticket.
            scope[WS_TICKET_SCOPE_KEY] = True
            await self.app(scope, receive, send)
            return

        auth_kind = await self._admit(scope, receive, send)
        if auth_kind is None:
            return
        if auth_kind in ("session", "open") and not self.origin_is_trusted(scope, required=True):
            await reject_origin(scope, send, receive)
            return
        await self.app(scope, receive, send)


__all__ = [
    "ADMIN_OFF_EDGE_DETAIL",
    "COOKIE_NAME",
    "EDGE_FORWARDING_HEADERS",
    "MOBILE_COOKIE_NAME",
    "MOBILE_COOKIE_PATH",
    "SurfaceSecurity",
    "WS_TICKET_SCOPE_KEY",
    "append_session_cookie",
    "browser_login_required",
    "build_clear_mobile_cookie_header",
    "build_mobile_cookie_header",
    "build_set_cookie_header",
    "credentials_valid",
    "default_security_headers",
    "foreign_site_initiated",
    "is_admin_surface_path",
    "is_edge_forwarded_scope",
    "is_loopback_peer_scope",
    "is_loopback_request",
    "is_secure_or_loopback",
    "open_access_granted",
    "reject_admin_off_edge",
    "reject_host",
    "reject_origin",
    "reject_unauthorized",
    "reset_browser_login_required",
    "reset_session_rate_limit",
    "reset_ws_tickets",
    "scope_host_is_trusted",
    "scope_origin_is_trusted",
    "set_browser_login_required",
]
