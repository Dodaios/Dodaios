"""Stdlib-only stdio-to-HTTP bridge for Dodaios's local MCP tool server.

Some local Windows HTTP interceptors and Bun-based ``fetch()`` implementations
in Claude Code reject valid loopback ``application/json`` MCP responses with
``InvalidHTTPResponse``. Spawning this lightweight bridge as a ``stdio`` MCP
server keeps the CLI off that HTTP stack while forwarding every JSON-RPC call
verbatim to Dodaios's existing authenticated loopback endpoint.

This module imports nothing from ``dodaios`` so it boots in tens of
milliseconds when invoked as a standalone script by a coding CLI.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import posixpath
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlparse

__all__ = [
    "FROZEN_FLAG",
    "KEY_ENV_VAR",
    "bridge_command",
    "main",
    "validate_loopback_mcp_url",
]

FROZEN_FLAG: Final[str] = "--mcp-stdio-bridge"
KEY_ENV_VAR: Final[str] = "JARVIS_CONTROL_API_KEY"
SESSION_HEADER: Final[str] = "X-Jarvis-Chat-Session"
SPAN_HEADER: Final[str] = "X-Jarvis-Span"

_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_PATHS: Final[frozenset[str]] = frozenset(
    {
        "/api/control/mcp",
        "/api/control/mcp/",
        "/api/control/assistant-tools",
        "/api/control/assistant-tools/",
    }
)
_REQUEST_TIMEOUT_S: Final[float] = 660.0
_RETRY_BACKOFF_S: Final[tuple[float, ...]] = (0.15, 0.3, 0.6)
_RETRYABLE_ERRORS: Final[tuple[type[BaseException], ...]] = (
    ConnectionRefusedError,
    ConnectionResetError,
    BrokenPipeError,
    http.client.RemoteDisconnected,
)
_MAX_WORKERS: Final[int] = 8


def validate_loopback_mcp_url(url: str) -> tuple[str, int, str]:
    """Validate that ``url`` targets a Dodaios loopback MCP endpoint.

    Returns ``(host, port, target_path)``. Raises :class:`ValueError` on any
    non-loopback host, non-HTTP scheme, traversal sequence, or unexpected path.
    """
    raw = (url or "").strip()
    if not raw or any(ch in raw for ch in ("#", "\\", "\r", "\n", "\x00")):
        raise ValueError("Invalid MCP bridge URL")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in _LOOPBACK_HOSTS:
        raise ValueError("MCP bridge allows only loopback http:// URLs")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid MCP bridge port") from exc
    if port is None or not (1 <= port <= 65535):
        raise ValueError("MCP bridge requires an explicit valid port")
    raw_path = parsed.path or "/"
    low_path = raw_path.lower()
    if any(tok in low_path for tok in ("..", "%2e", "%2f", "%5c", "%00")):
        raise ValueError("Invalid MCP bridge path")
    normalized = posixpath.normpath(raw_path)
    if raw_path.endswith("/") and not normalized.endswith("/"):
        normalized += "/"
    if normalized not in _ALLOWED_PATHS:
        raise ValueError(f"Unsupported MCP bridge path: {normalized}")
    target = f"{normalized}?{parsed.query}" if parsed.query else normalized
    return host, port, target


def _resolve_interpreter(python: str | None = None) -> str:
    """Pick a console-pipe-capable Python executable on Windows desktop launches.

    Inside the desktop app ``sys.executable`` is ``DodaiosApp.exe`` or
    ``pythonw.exe``, neither of which reliably relays stdio pipes back to a
    parent process. Prefer the sibling ``python.exe`` inside the same venv.
    """
    if python:
        return python
    interpreter = sys.executable or "python3"
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        exe = Path(interpreter)
        if exe.name.lower() != "python.exe":
            sibling = exe.with_name("python.exe")
            if sibling.is_file():
                return str(sibling)
    return interpreter


def bridge_command(
    url: str,
    *,
    session_id: str | None = None,
    span_id: str | None = None,
    python: str | None = None,
) -> tuple[str, list[str]]:
    """Build ``(command, args)`` for launching the stdio bridge.

    Secrets are never placed in ``args``; the bridge reads
    :data:`KEY_ENV_VAR` from its environment.
    """
    validate_loopback_mcp_url(url)
    interpreter = _resolve_interpreter(python)
    if getattr(sys, "frozen", False) and python is None:
        args = [FROZEN_FLAG]
    else:
        args = [str(Path(__file__).resolve())]
    args += ["--url", url]
    if session_id:
        args += ["--session", session_id]
    if span_id:
        args += ["--span", span_id]
    return interpreter, args


def _parse_jsonrpc(raw: bytes) -> tuple[str | None, Any]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):  # non-JSON lines still forward verbatim; no id/method
        return None, None
    if not isinstance(parsed, dict):
        return None, None
    method = parsed.get("method")
    req_id = parsed.get("id")
    return (str(method) if isinstance(method, str) else None), req_id


def _is_jsonrpc_payload(data: bytes) -> bool:
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):  # non-JSON error body is wrapped as JSON-RPC error
        return False
    return isinstance(parsed, dict) and parsed.get("jsonrpc") == "2.0"


def _extract_sse_messages(data: bytes) -> list[bytes]:
    out: list[bytes] = []
    for line in data.splitlines():
        if line.startswith(b"data:"):
            payload = line[5:].strip()
            if payload:
                out.append(payload)
    return out


def _jsonrpc_error(req_id: Any, message: str) -> bytes:
    return json.dumps(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": message}},
        ensure_ascii=False,
    ).encode("utf-8")


class _BridgeState:
    def __init__(
        self,
        host: str,
        port: int,
        target: str,
        *,
        session_id: str | None = None,
        span_id: str | None = None,
        token: str = "",
    ) -> None:
        self.host = host
        self.port = port
        self.target = target
        self.base_headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if token:
            self.base_headers["Authorization"] = f"Bearer {token}"
        if session_id:
            self.base_headers[SESSION_HEADER] = session_id
        if span_id:
            self.base_headers[SPAN_HEADER] = span_id

    def _headers(self) -> dict[str, str]:
        # Intentionally omit MCP-Protocol-Version: local Windows HTTP filters
        # have been observed replacing Content-Length with a bogus
        # Transfer-Encoding: chunked header (leaving an unchunked JSON body)
        # whenever that header is sent on loopback POST requests.
        return dict(self.base_headers)

    def _forward_once(self, body: bytes) -> tuple[int, list[bytes]]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=_REQUEST_TIMEOUT_S)
        try:
            conn.request("POST", self.target, body=body, headers=self._headers())
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
            ctype = (resp.getheader("content-type") or "").lower()
        finally:
            conn.close()
        if status == 202 or not data.strip():
            return status, []
        if "text/event-stream" in ctype:
            return status, _extract_sse_messages(data)
        return status, [data.strip()]

    def forward(self, raw: bytes) -> list[bytes]:
        method, req_id = _parse_jsonrpc(raw)
        can_retry = method != "tools/call"
        attempts = (1 + len(_RETRY_BACKOFF_S)) if can_retry else 1
        last_exc: BaseException | None = None
        for idx in range(attempts):
            try:
                status, messages = self._forward_once(raw)
            except _RETRYABLE_ERRORS as exc:
                last_exc = exc
                if idx < attempts - 1:
                    sys.stderr.write(f"dodaios mcp bridge retrying after {type(exc).__name__}\n")
                    sys.stderr.flush()
                    time.sleep(_RETRY_BACKOFF_S[idx])
                    continue
                break
            except Exception as exc:  # noqa: BLE001  # broad-except: stdio boundary returns JSON-RPC error
                sys.stderr.write(f"dodaios mcp bridge error: {type(exc).__name__}\n")
                sys.stderr.flush()
                return (
                    []
                    if req_id is None
                    else [
                        _jsonrpc_error(req_id, f"Dodaios MCP bridge failed ({type(exc).__name__})")
                    ]
                )
            if status == 503 and can_retry and idx < attempts - 1:
                time.sleep(_RETRY_BACKOFF_S[idx])
                continue
            if status >= 400 and (len(messages) != 1 or not _is_jsonrpc_payload(messages[0])):
                return (
                    []
                    if req_id is None
                    else [_jsonrpc_error(req_id, f"Dodaios MCP server returned HTTP {status}")]
                )
            return messages
        err_name = type(last_exc).__name__ if last_exc is not None else "ConnectionError"
        sys.stderr.write(f"dodaios mcp bridge unreachable: {err_name}\n")
        sys.stderr.flush()
        return (
            []
            if req_id is None
            else [_jsonrpc_error(req_id, f"Dodaios MCP bridge request failed ({err_name})")]
        )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stdio bridge for Dodaios local MCP tools.")
    parser.add_argument("--url", required=True, help="Loopback Dodaios MCP HTTP URL.")
    parser.add_argument("--session", default="", help="Optional chat session ID header value.")
    parser.add_argument("--span", default="", help="Optional trace span ID header value.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Read newline-delimited JSON-RPC from stdin and forward to loopback HTTP."""
    args = _parse_args(argv)
    try:
        host, port, target = validate_loopback_mcp_url(args.url)
    except ValueError as exc:
        sys.stderr.write(f"dodaios mcp bridge config error: {exc}\n")
        sys.stderr.flush()
        return 2

    state = _BridgeState(
        host,
        port,
        target,
        session_id=args.session or None,
        span_id=args.span or None,
        token=os.environ.get(KEY_ENV_VAR, ""),
    )
    stdin = sys.stdin.buffer if sys.stdin is not None else os.fdopen(0, "rb", closefd=False)
    stdout = sys.stdout.buffer if sys.stdout is not None else os.fdopen(1, "wb", closefd=False)
    write_lock = threading.Lock()

    def handle_line(raw: bytes) -> None:
        messages = state.forward(raw.strip())
        if not messages:
            return
        with write_lock:
            for msg in messages:
                stdout.write(msg + b"\n")
            stdout.flush()

    with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
        for line in stdin:
            if not line.strip():
                continue
            pool.submit(handle_line, line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
