"""Loopback HTTP reverse proxy inside ``turn_host`` for Dodaios's local MCP server.

When a detached CLI (lead assistant or coding thread) runs inside ``turn_host``
and calls Dodaios's local MCP server (``/api/control/mcp/``), an app restart
temporarily closes port 47821 (connection refused) or returns 503 while the new
app boots and reattaches turns. Vendor CLI binaries treat a single connection
refusal as a hard MCP failure and abort or degrade the turn.

Running this tiny loopback proxy inside ``turn_host`` — which outlives the
desktop app — keeps the CLI's MCP endpoint reachable across the restart window:

* Only the app's own MCP paths are accepted (never an open proxy).
* Only loopback HTTP upstreams (``127.0.0.1`` / ``localhost`` / ``::1``) are allowed.
* Authentication headers (the Bearer key, ``X-Jarvis-Chat-Session``, the signed
  ``X-Dodaios-Thread``, ``X-Jarvis-Span``) pass through untouched to the app's
  real MCP ASGI surface, which checks them on every request.
* Connection refusals and 503 boot responses are retried with bounded backoff
  until the restarted app reconnects (or the retry window expires, returning a
  clean 503 rather than hanging forever). A program of another account that took
  the port meanwhile counts as an app that is away: it never sees the key.
* Non-idempotent ``tools/call`` requests that were already transmitted over an
  established socket are NOT blindly replayed on mid-flight socket drop; only
  pre-connection refusals and explicit 503 boot responses retry them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from http import HTTPStatus
from typing import Any
from urllib.parse import urlparse

from loguru import logger

from dodaios.core.peer_owner import anothers_program
from dodaios.core.route_safety import TURN_HOST_VIA

#: Maximum wall-clock time a single MCP request waits across an app restart.
MCP_RETRY_TIMEOUT_S = 35.0
MCP_INITIAL_BACKOFF_S = 0.1
MCP_MAX_BACKOFF_S = 1.0
#: Maximum time to wait for a newly detached app client to reconnect before
#: probing the upstream address directly.
MCP_RECONNECT_GRACE_S = 4.0
#: Read timeout for an in-flight upstream MCP tool call (covers approval/question cards).
MCP_UPSTREAM_READ_TIMEOUT_S = 660.0
#: Maximum incoming HTTP request body (matches large tool payloads).
MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024
_HEADER_LIMIT_BYTES = 64 * 1024

_ALLOWED_EXACT_PATHS = frozenset(
    {
        "/api/control/mcp",
        "/api/control/mcp/",
        "/api/control/mcp/agents",
        "/api/control/mcp/agents/",
        "/api/control/assistant-tools",
        "/api/control/assistant-tools/",
        "/api/control/mcp/threads",
    }
)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "origin",
        "sec-fetch-site",
        "sec-fetch-mode",
        "sec-fetch-dest",
        "via",
    }
)


def _validate_loopback_upstream(base_url: str) -> str:
    """Return a normalized loopback HTTP base URL, or ``""`` when invalid."""
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
        return ""
    if not parsed.port:
        return ""
    return f"http://{parsed.hostname}:{parsed.port}"


def _normalize_allowed_mcp_target(target: str) -> str | None:
    """Validate and normalize an incoming MCP proxy request target.

    Refuses dot-segments, percent-encoded slashes/dots, backslashes, fragments,
    and control characters so clients cannot traverse out of ``/api/control/mcp``.
    """
    import posixpath

    if not target or not target.startswith("/"):
        return None
    if any(ch in target for ch in ("#", "\\", "\r", "\n", "\x00")):
        return None
    raw_path, sep, query = target.partition("?")
    low = raw_path.lower()
    if any(tok in low for tok in ("..", "%2e", "%2f", "%5c", "%00")):
        return None
    normalized = posixpath.normpath(raw_path)
    if raw_path.endswith("/") and not normalized.endswith("/"):
        normalized += "/"
    if normalized not in _ALLOWED_EXACT_PATHS:
        return None
    return f"{normalized}?{query}" if sep else normalized


def _allowed_mcp_path(target: str) -> bool:
    return _normalize_allowed_mcp_target(target) is not None


def _is_allowed_proxy_headers(headers: list[tuple[str, str]]) -> bool:
    """Reject browser cross-origin and DNS-rebound Host headers."""
    for name, value in headers:
        low = name.lower()
        if low in ("origin", "sec-fetch-site"):
            return False
        if low == "host":
            parsed = urlparse(f"http://{value.strip()}")
            if (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
                return False
    return True


def _is_safe_after_disconnect(method: str, body: bytes) -> bool:
    """Whether retrying after an established-socket drop cannot double-run a tool."""
    if method.upper() != "POST":
        return True
    if not body:
        return True
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        logger.debug("Turn host MCP proxy: unreadable request body ({})", type(exc).__name__)
        return False
    if not isinstance(parsed, dict):
        return False
    return str(parsed.get("method") or "") != "tools/call"


def _status_phrase(code: int) -> str:
    try:
        return HTTPStatus(code).phrase
    except ValueError:
        logger.debug("Turn host MCP proxy: non-standard HTTP status {}", code)
        return "Status"


async def _read_chunked_body(reader: asyncio.StreamReader) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        size_line = await reader.readline()
        if not size_line:
            raise ValueError("unexpected EOF in chunked body")
        size_str = size_line.split(b";", 1)[0].strip()
        chunk_size = int(size_str, 16)
        if chunk_size < 0 or total + chunk_size > MAX_REQUEST_BODY_BYTES:
            raise ValueError("chunked body exceeds limit")
        if chunk_size == 0:
            # Consume trailing headers up to the final CRLF.
            while True:
                trailer = await reader.readline()
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
            break
        data = await reader.readexactly(chunk_size)
        chunks.append(data)
        total += chunk_size
        crlf = await reader.readexactly(2)
        if crlf != b"\r\n":
            raise ValueError("malformed chunk terminator")
    return b"".join(chunks)


async def _read_http_request(
    reader: asyncio.StreamReader,
) -> tuple[str, str, list[tuple[str, str]], bytes, bool] | None:
    """Read one HTTP/1.x request: ``(method, target, headers, body, close_after)``."""
    request_line = await reader.readline()
    if not request_line:
        return None
    parts = request_line.decode("latin-1").strip().split(" ")
    if len(parts) != 3:
        raise ValueError("malformed HTTP request line")
    method, target, version = parts
    headers: list[tuple[str, str]] = []
    header_bytes = len(request_line)
    while True:
        line = await reader.readline()
        if not line:
            raise ValueError("unexpected EOF in HTTP headers")
        header_bytes += len(line)
        if header_bytes > _HEADER_LIMIT_BYTES:
            raise ValueError("HTTP headers exceed limit")
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("latin-1").rstrip("\r\n")
        name, sep, value = decoded.partition(":")
        if not sep:
            raise ValueError("malformed HTTP header")
        headers.append((name.strip(), value.strip()))

    header_map = {k.lower(): v for k, v in headers}
    conn_hdr = header_map.get("connection", "").lower()
    close_after = version.upper() == "HTTP/1.0" or "close" in conn_hdr

    transfer_encoding = header_map.get("transfer-encoding", "").lower()
    if "chunked" in transfer_encoding:
        body = await _read_chunked_body(reader)
    elif "content-length" in header_map:
        length = int(header_map["content-length"])
        if length < 0 or length > MAX_REQUEST_BODY_BYTES:
            raise ValueError("invalid Content-Length")
        body = await reader.readexactly(length) if length > 0 else b""
    else:
        body = b""

    return method.upper(), target, headers, body, close_after


async def _write_simple_response(
    writer: asyncio.StreamWriter,
    status: int,
    body: bytes,
    *,
    content_type: str = "application/json",
    close: bool = True,
) -> None:
    phrase = _status_phrase(status)
    conn = "close" if close else "keep-alive"
    head = (
        f"HTTP/1.1 {status} {phrase}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: {conn}\r\n"
        "\r\n"
    ).encode("latin-1")
    writer.write(head + body)
    await writer.drain()


class TurnHostMcpProxy:
    """Resilient loopback HTTP proxy for Dodaios's local MCP server."""

    def __init__(
        self,
        *,
        retry_timeout_s: float = MCP_RETRY_TIMEOUT_S,
        initial_backoff_s: float = MCP_INITIAL_BACKOFF_S,
        max_backoff_s: float = MCP_MAX_BACKOFF_S,
        reconnect_grace_s: float = MCP_RECONNECT_GRACE_S,
    ) -> None:
        self._retry_timeout_s = retry_timeout_s
        self._initial_backoff_s = initial_backoff_s
        self._max_backoff_s = max_backoff_s
        self._reconnect_grace_s = reconnect_grace_s
        self._upstream_base: str = ""
        self._had_client: bool = False
        self._app_connected: bool = False
        self._app_ready = asyncio.Event()
        self._server: asyncio.AbstractServer | None = None
        self._http_client: Any = None
        self.port: int = 0
        self.in_flight: int = 0

    @property
    def upstream_base(self) -> str:
        return self._upstream_base

    def set_upstream(self, base_url: str, *, ready: bool = True) -> bool:
        """Update the loopback Dodaios API base URL (e.g. ``http://127.0.0.1:47821``)."""
        validated = _validate_loopback_upstream(base_url)
        if not validated:
            return False
        self._upstream_base = validated
        if ready:
            self.set_app_connected(True)
        return True

    def set_app_connected(self, connected: bool) -> None:
        if connected:
            self._had_client = True
            self._app_connected = True
            self._app_ready.set()
        else:
            self._app_connected = False
            self._app_ready.clear()

    async def start(self) -> int:
        self._server = await asyncio.start_server(
            self._handle_connection, host="127.0.0.1", port=0
        )
        self.port = int(self._server.sockets[0].getsockname()[1])
        logger.info("Turn host MCP proxy listening on 127.0.0.1:{}", self.port)
        return self.port

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        if self._http_client is not None:
            with contextlib.suppress(Exception):
                await self._http_client.aclose()
            self._http_client = None

    def _client(self) -> Any:
        if self._http_client is None:
            import httpx

            self._http_client = httpx.AsyncClient(
                trust_env=False,
                # Only negotiate encodings the downstream CLI advertises.
                headers={"Accept-Encoding": "identity"},
                timeout=httpx.Timeout(
                    connect=5.0,
                    read=MCP_UPSTREAM_READ_TIMEOUT_S,
                    write=30.0,
                    pool=30.0,
                ),
            )
        return self._http_client

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                try:
                    req = await _read_http_request(reader)
                except (ValueError, asyncio.IncompleteReadError, ConnectionError, OSError) as exc:
                    logger.debug(
                        "Turn host MCP proxy: malformed client request ({})", type(exc).__name__
                    )
                    with contextlib.suppress(Exception):
                        await _write_simple_response(
                            writer, 400, b'{"error":"Malformed HTTP request."}', close=True
                        )
                    return
                if req is None:
                    return
                method, target, headers, body, close_after = req
                normalized_target = _normalize_allowed_mcp_target(target)
                if normalized_target is None:
                    await _write_simple_response(
                        writer,
                        404,
                        b'{"error":"Only Dodaios MCP paths are served by this proxy."}',
                        close=close_after,
                    )
                    if close_after:
                        return
                    continue
                if not _is_allowed_proxy_headers(headers):
                    await _write_simple_response(
                        writer,
                        403,
                        b'{"error":"Forbidden proxy request headers."}',
                        close=True,
                    )
                    return
                self.in_flight += 1
                try:
                    keep_open = await self._forward(
                        writer, method, normalized_target, headers, body, close_after
                    )
                finally:
                    self.in_flight -= 1
                if not keep_open:
                    return
        except (ConnectionError, OSError):
            logger.debug("Turn host MCP proxy: client connection closed")
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    async def _wait_for_reconnect(self, deadline: float, backoff: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        delay = min(backoff, remaining)
        if not self._app_connected:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._app_ready.wait(), timeout=delay)
        else:
            await asyncio.sleep(delay)

    async def _wait_upstream_ready(self, deadline: float, waited_for_reconnect: bool) -> bool:
        """Wait for an upstream URL or a brief reconnect grace; return updated wait flag."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return waited_for_reconnect
        if not self._upstream_base:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._app_ready.wait(), timeout=remaining)
            return waited_for_reconnect
        if self._had_client and not self._app_connected and not waited_for_reconnect:
            grace = min(remaining, self._reconnect_grace_s)
            if grace > 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._app_ready.wait(), timeout=grace)
            return True
        return waited_for_reconnect

    async def _relay_upstream_response(
        self,
        writer: asyncio.StreamWriter,
        resp: Any,
        close_after: bool,
        headers_sent: list[bool],
    ) -> bool:
        phrase = _status_phrase(resp.status_code)
        resp_headers = [
            (k, v) for k, v in resp.headers.multi_items() if k.lower() not in _HOP_BY_HOP
        ]
        # We forward Content-Encoding. Keep the matching wire bytes for both
        # response shapes, or the CLI decodes a large tools/list a second time.
        chunks = resp.aiter_raw()
        is_sse = "text/event-stream" in (resp.headers.get("content-type") or "").lower()
        if is_sse:
            lines = [f"HTTP/1.1 {resp.status_code} {phrase}"]
            lines.extend(f"{k}: {v}" for k, v in resp_headers)
            lines.extend(("Transfer-Encoding: chunked", "Connection: close"))
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
            await writer.drain()
            headers_sent[0] = True
            async for chunk in chunks:
                if not chunk:
                    continue
                writer.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                await writer.drain()
            writer.write(b"0\r\n\r\n")
            await writer.drain()
            return False

        resp_body = b"".join([chunk async for chunk in chunks])
        conn_hdr = "close" if close_after else "keep-alive"
        lines = [f"HTTP/1.1 {resp.status_code} {phrase}"]
        lines.extend(f"{k}: {v}" for k, v in resp_headers)
        lines.extend((f"Content-Length: {len(resp_body)}", f"Connection: {conn_hdr}"))
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + resp_body)
        await writer.drain()
        return not close_after

    async def _send_jsonrpc_error(
        self, writer: asyncio.StreamWriter, status: int, message: str
    ) -> None:
        payload = json.dumps(
            {"jsonrpc": "2.0", "error": {"code": -32000, "message": message}}
        ).encode("utf-8")
        await _write_simple_response(writer, status, payload, close=True)

    async def _forward(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        target: str,
        headers: list[tuple[str, str]],
        body: bytes,
        close_after: bool,
    ) -> bool:
        """Forward one MCP request with restart-window retry; return whether to keep socket open."""
        import httpx

        deadline = time.monotonic() + self._retry_timeout_s
        backoff = self._initial_backoff_s
        waited_for_reconnect = False
        fwd_headers = [(k, v) for k, v in headers if k.lower() not in _HOP_BY_HOP]
        fwd_headers.append(("Via", TURN_HOST_VIA))
        safe_after_disconnect = _is_safe_after_disconnect(method, body)
        attempts = 0

        while True:
            if time.monotonic() >= deadline:
                await self._send_jsonrpc_error(
                    writer, 503, "Dodaios MCP server unavailable after restart retry window."
                )
                return False

            waited_for_reconnect = await self._wait_upstream_ready(deadline, waited_for_reconnect)
            if not self._upstream_base or time.monotonic() >= deadline:
                continue
            if await asyncio.to_thread(anothers_program, self._upstream_base):
                logger.debug("Turn host MCP proxy: another account holds the app's port — waiting")
                await self._wait_for_reconnect(deadline, backoff)
                backoff = min(backoff * 2, self._max_backoff_s)
                continue

            attempts += 1
            headers_sent = [False]
            try:
                async with self._client().stream(
                    method, f"{self._upstream_base}{target}", headers=fwd_headers, content=body
                ) as resp:
                    if resp.status_code == 503 and time.monotonic() < deadline:
                        logger.debug(
                            "Turn host MCP proxy: upstream returned 503 on attempt {} — retrying",
                            attempts,
                        )
                    else:
                        return await self._relay_upstream_response(
                            writer, resp, close_after, headers_sent
                        )
            except (
                httpx.ConnectError,
                httpx.ConnectTimeout,
                ConnectionRefusedError,
                OSError,
            ) as exc:
                if headers_sent[0]:
                    return False
                logger.debug(
                    "Turn host MCP proxy: upstream unreachable on attempt {} ({}) — retrying",
                    attempts,
                    type(exc).__name__,
                )
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.CloseError) as exc:
                if headers_sent[0]:
                    return False
                if not safe_after_disconnect or time.monotonic() >= deadline:
                    logger.warning(
                        "Turn host MCP proxy: upstream dropped mid-request ({})", type(exc).__name__
                    )
                    await self._send_jsonrpc_error(
                        writer, 502, "Dodaios MCP upstream connection closed during tool execution."
                    )
                    return False
                logger.debug(
                    "Turn host MCP proxy: upstream closed before response on attempt {} ({}) "
                    "— retrying safe request",
                    attempts,
                    type(exc).__name__,
                )
            except httpx.HTTPError as exc:
                if not headers_sent[0]:
                    logger.warning("Turn host MCP proxy: HTTP error forwarding request: {}", exc)
                    await self._send_jsonrpc_error(writer, 502, "Dodaios MCP proxy error.")
                return False

            await self._wait_for_reconnect(deadline, backoff)
            backoff = min(backoff * 2, self._max_backoff_s)


__all__ = [
    "MCP_INITIAL_BACKOFF_S",
    "MCP_MAX_BACKOFF_S",
    "MCP_RECONNECT_GRACE_S",
    "MCP_RETRY_TIMEOUT_S",
    "TurnHostMcpProxy",
]
