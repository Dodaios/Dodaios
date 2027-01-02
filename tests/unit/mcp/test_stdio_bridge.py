"""Unit tests for the stdlib-only local stdio-to-HTTP MCP bridge."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from dodaios.mcp import stdio_bridge


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "http://127.0.0.1:47821/api/control/assistant-tools/",
            ("127.0.0.1", 47821, "/api/control/assistant-tools/"),
        ),
        (
            "http://localhost:47821/api/control/mcp/",
            ("localhost", 47821, "/api/control/mcp/"),
        ),
        (
            "http://[::1]:47821/api/control/mcp",
            ("::1", 47821, "/api/control/mcp"),
        ),
    ],
)
def test_validate_loopback_mcp_url_accepts_allowed_endpoints(
    url: str, expected: tuple[str, int, str]
) -> None:
    assert stdio_bridge.validate_loopback_mcp_url(url) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "https://127.0.0.1:47821/api/control/mcp/",
        "http://example.com:47821/api/control/mcp/",
        "http://127.0.0.1/api/control/mcp/",
        "http://127.0.0.1:47821/api/control/mcp/agents",
        "http://127.0.0.1:47821/api/health",
        "http://127.0.0.1:47821/api/control/../control/mcp/",
        "http://127.0.0.1:47821/api/control/%2e%2e/mcp/",
        "http://127.0.0.1:47821/api/control/mcp/#frag",
        "http://127.0.0.1:47821/api/control/mcp/\r\nX: y",
    ],
)
def test_validate_loopback_mcp_url_rejects_disallowed_targets(bad_url: str) -> None:
    with pytest.raises(ValueError):
        stdio_bridge.validate_loopback_mcp_url(bad_url)


def test_bridge_command_resolves_windows_gui_exe_to_sibling_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gui_exe = tmp_path / "DodaiosApp.exe"
    gui_exe.write_bytes(b"")
    py_exe = tmp_path / "python.exe"
    py_exe.write_bytes(b"")
    monkeypatch.setattr(stdio_bridge.sys, "platform", "win32")
    monkeypatch.setattr(stdio_bridge.sys, "frozen", False, raising=False)
    monkeypatch.setattr(stdio_bridge.sys, "executable", str(gui_exe))

    cmd, args = stdio_bridge.bridge_command(
        "http://127.0.0.1:47821/api/control/assistant-tools/",
        session_id="sess-1",
        span_id="span-9",
    )
    assert cmd == str(py_exe)
    assert args[0] == str(Path(stdio_bridge.__file__).resolve())
    assert args[1:] == [
        "--url",
        "http://127.0.0.1:47821/api/control/assistant-tools/",
        "--session",
        "sess-1",
        "--span",
        "span-9",
    ]


def test_bridge_command_uses_frozen_flag_when_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stdio_bridge.sys, "frozen", True, raising=False)
    monkeypatch.setattr(stdio_bridge.sys, "executable", "C:\\app\\Dodaios.exe")

    cmd, args = stdio_bridge.bridge_command("http://127.0.0.1:47821/api/control/mcp/")
    assert cmd == "C:\\app\\Dodaios.exe"
    assert args == [stdio_bridge.FROZEN_FLAG, "--url", "http://127.0.0.1:47821/api/control/mcp/"]


def _start_server() -> tuple[http.server.ThreadingHTTPServer, dict[str, Any]]:
    state: dict[str, Any] = {
        "headers": [],
        "list_hits": 0,
        "call_hits": 0,
        "fail_list_once": True,
        "fail_call_503": False,
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            state["headers"].append({k.lower(): v for k, v in self.headers.items()})
            method = req.get("method")
            req_id = req.get("id")
            if method == "server/discover":
                self._send(
                    400,
                    "application/json",
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32601, "message": "unknown"},
                        }
                    ).encode("utf-8"),
                )
                return
            if method == "initialize":
                self._send(
                    200,
                    "application/json",
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "protocolVersion": "2025-11-25",
                                "capabilities": {"tools": {"listChanged": False}},
                            },
                        }
                    ).encode("utf-8"),
                )
                return
            if method == "notifications/initialized":
                self._send(202, "application/json", b"")
                return
            if method == "tools/list":
                state["list_hits"] += 1
                if state["fail_list_once"]:
                    state["fail_list_once"] = False
                    self._send(503, "text/plain", b"starting up")
                    return
                payload = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"tools": [{"name": "home_assistant"}]},
                    }
                ).encode("utf-8")
                self._send(
                    200,
                    "text/event-stream",
                    b"event: message\r\ndata: " + payload + b"\r\n\r\n",
                )
                return
            if method == "tools/call":
                state["call_hits"] += 1
                if state["fail_call_503"]:
                    self._send(503, "text/plain", b"busy")
                    return
                if (req.get("params") or {}).get("name") == "slow":
                    time.sleep(0.15)
                self._send(
                    200,
                    "application/json",
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"content": [{"type": "text", "text": "ok"}]},
                        }
                    ).encode("utf-8"),
                )
                return
            self._send(404, "text/plain", b"missing")

        def _send(self, code: int, ctype: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


def test_stdio_bridge_forwards_headers_sse_errors_retries_and_concurrency() -> None:
    srv, state = _start_server()
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/api/control/assistant-tools/"
    token_val = "jctl_test_token_value"  # noqa: S105 - synthetic test credential
    env = {**os.environ, stdio_bridge.KEY_ENV_VAR: token_val}
    cmd, args = stdio_bridge.bridge_command(
        url, session_id="sess-42", span_id="span-7", python=sys.executable
    )
    assert token_val not in " ".join([cmd, *args])

    requests = [
        {"jsonrpc": "2.0", "id": "disc", "method": "server/discover"},
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "slow"}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "fast"}},
    ]
    raw_in = "\n".join(json.dumps(r) for r in requests) + "\n"
    try:
        proc = subprocess.run(
            [cmd, *args],
            input=raw_in,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        by_id = {r["id"]: r for r in replies}
        assert set(by_id) == {"disc", 1, 2, 3, 4}
        assert by_id["disc"]["error"]["code"] == -32601
        assert by_id[1]["result"]["protocolVersion"] == "2025-11-25"
        assert by_id[2]["result"]["tools"] == [{"name": "home_assistant"}]
        assert by_id[3]["result"]["content"][0]["text"] == "ok"
        assert by_id[4]["result"]["content"][0]["text"] == "ok"
        # tools/list retried past the transient 503.
        assert state["list_hits"] == 2
        seen_headers = state["headers"]
        assert all(h["authorization"] == f"Bearer {token_val}" for h in seen_headers)
        assert all(h["x-jarvis-chat-session"] == "sess-42" for h in seen_headers)
        assert all(h["x-jarvis-span"] == "span-7" for h in seen_headers)
        assert all("mcp-protocol-version" not in h for h in seen_headers)
        assert token_val not in proc.stderr

        # tools/call must NOT retry on 503.
        state["fail_call_503"] = True
        state["call_hits"] = 0
        proc2 = subprocess.run(
            [cmd, *args],
            input=json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call"}) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=10,
            check=False,
        )
        assert proc2.returncode == 0
        reply = json.loads(proc2.stdout.strip())
        assert reply["id"] == 9
        assert reply["error"]["code"] == -32603
        assert state["call_hits"] == 1
        assert token_val not in proc2.stdout and token_val not in proc2.stderr
    finally:
        srv.shutdown()
        srv.server_close()
