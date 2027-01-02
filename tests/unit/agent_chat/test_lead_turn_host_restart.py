"""Dodaios lead-assistant CLI turns survive desktop app restarts via turn_host.

Covers:
* Live mid-turn restart with detached TurnHost (events streamed while app is down,
  sequence-numbered replay with no duplicates and no APP_RESTARTED error banner).
* Spooled lead turn that finished completely while the app was down.
* Truly dead host surfacing an honest APP_RESTARTED error rather than hanging.
* Restored tool_context and ChatApprovalBridge on reattached lead turns.
* TurnHost loopback MCP reverse proxy tolerating a brief app restart window
  (ConnectionRefusedError + 503 boot responses) and failing cleanly after timeout.
* MCP ASGI route awaiting hosted reattach before dispatching tool calls.
* Queued lead follow-up messages and side-thread continuity across restarts.
* All CLI runners parity for lead restart survival and MCP proxy URL override.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest

from dodaios.agent_chat import (
    dodaios_harness,
    runner_api,
    runner_cli,
    send_queue,
    side_threads,
    tool_context,
    turn_errors,
    turn_host,
    turn_host_client,
)
from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, approval_ref
from dodaios.agent_chat.runner_cli.base import CliPlan
from dodaios.agent_chat.runner_cli.drive import _survives_restart
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.runner_cli.turn import hosted_turn_meta, resume_hosted_cli_turn
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import host_mode
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.events import ActionApprovalRequired, ActionApproved
from dodaios.core.protocols import ChatTurn, current_chat_turn
from dodaios.tasks.context import client_timezone
from dodaios.terminal.pty_host_client import _handshake

TOKEN = "lead-restart-test-token"  # noqa: S105 - test fixture token


async def _until(predicate: Any, timeout_s: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached within timeout")
        await asyncio.sleep(0.02)


async def _start_host(
    tmp_path: Path,
    *,
    retry_timeout_s: float = 5.0,
    initial_backoff_s: float = 0.02,
    max_backoff_s: float = 0.1,
    reconnect_grace_s: float = 0.2,
) -> tuple[turn_host.TurnHost, asyncio.Task[None], Path, int]:
    host = turn_host.TurnHost(TOKEN, tmp_path / "spool")
    host._mcp_proxy._retry_timeout_s = retry_timeout_s
    host._mcp_proxy._initial_backoff_s = initial_backoff_s
    host._mcp_proxy._max_backoff_s = max_backoff_s
    host._mcp_proxy._reconnect_grace_s = reconnect_grace_s
    state = tmp_path / "turn_host_state.json"
    task = asyncio.create_task(host.serve(state))
    for _ in range(200):
        if state.exists():
            break
        await asyncio.sleep(0.02)
    port = int(json.loads(state.read_text(encoding="utf-8"))["port"])
    return host, task, state, port


async def _stop_host(host: turn_host.TurnHost, task: asyncio.Task[None]) -> None:
    host._stop.set()
    await asyncio.wait_for(task, timeout=10)


async def _connect_client(port: int) -> turn_host_client.TurnHostClient:
    found = await _handshake(
        port,
        TOKEN,
        3.0,
        proto=turn_host.PROTOCOL_VERSION,
        limit=turn_host.MAX_FRAME_BYTES,
    )
    assert found is not None
    return turn_host_client._client_from(*found)


@pytest.fixture
def app_host_mode() -> Any:
    host_mode.enable()
    yield
    host_mode.reset()
    turn_host_client.detach_all()


# Fake lead CLI (Claude stream-json shape) synchronized by two marker files so
# the test can deterministically trigger a restart mid-turn, emit lines while
# the app is down, then finish after reattach.
_PHASED_LEAD_CLI = r"""
import json, pathlib, sys, time

gate1 = pathlib.Path(sys.argv[1])
gate2 = pathlib.Path(sys.argv[2])

def emit(obj):
    print(json.dumps(obj), flush=True)

emit({"type": "system", "subtype": "init", "session_id": "lead-vendor-1"})
emit({
    "type": "assistant",
    "message": {"id": "m1", "content": [{"type": "text", "text": "Checking before restart."}]},
})

while not gate1.exists():
    time.sleep(0.02)

# Emitted while the desktop app is completely down.
emit({
    "type": "assistant",
    "message": {
        "id": "m2",
        "content": [
            {"type": "tool_use", "id": "tu1", "name": "mcp__dodaios__check_status", "input": {}}
        ],
    },
})
emit({
    "type": "user",
    "message": {
        "content": [
            {"type": "tool_result", "tool_use_id": "tu1", "content": "ok", "is_error": False}
        ]
    },
})
emit({
    "type": "assistant",
    "message": {"id": "m3", "content": [{"type": "text", "text": "Progress while app was down."}]},
})

while not gate2.exists():
    time.sleep(0.02)

emit({
    "type": "assistant",
    "message": {
        "id": "m4",
        "content": [{"type": "text", "text": "Finished cleanly after restart."}],
    },
})
emit({
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.02,
    "usage": {"output_tokens": 11},
})
"""


async def test_lead_cli_turn_survives_app_restart_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_host_mode: Any
) -> None:
    """Mid-turn app restart keeps the detached lead CLI alive and replays missed lines cleanly."""
    host, host_task, state_path, _port = await _start_host(tmp_path)
    monkeypatch.setattr(turn_host_client, "_state_path", lambda: state_path)
    monkeypatch.setattr(turn_host_client, "spool_dir", lambda: tmp_path / "spool")
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda st: bool(st and st.get("port")))
    monkeypatch.setattr(turn_host_client, "_client", None)

    gate1 = tmp_path / "gate1.flag"
    gate2 = tmp_path / "gate2.flag"
    script_path = tmp_path / "fake_lead_cli.py"
    script_path.write_text(_PHASED_LEAD_CLI, encoding="utf-8")

    ident_file = tmp_path / "lead-identity.md"
    ident_file.write_text("You are Dodaios.", encoding="utf-8")

    async def fake_build_identity(**kwargs: Any) -> dodaios_harness.Identity:
        return dodaios_harness.Identity(
            session_id=kwargs["session_id"],
            text="You are Dodaios.",
            compact="You are Dodaios.",
            path=ident_file,
        )

    def fake_plan_claude(
        *,
        prompt: str,
        cwd: Path,
        model: str,
        effort: str,
        permission_mode: str,
        resume: str | None,
        identity: dodaios_harness.Identity | None = None,
    ) -> CliPlan:
        del prompt, cwd, model, effort, permission_mode, identity
        return CliPlan(
            argv=[sys.executable, "-u", str(script_path), str(gate1), str(gate2)],
            env={},
            stdin_text='{"type":"user"}\n',
            shape="claude",
            vendor_session=resume or "lead-vendor-1",
            keep_stdin=True,
            control_init=None,
        )

    monkeypatch.setattr(dodaios_harness, "build_identity", fake_build_identity)
    monkeypatch.setattr(runner_cli, "warm_claude_capabilities", lambda: None)
    planners = {**runner_cli.plans._PLANNERS, "claude-cli": fake_plan_claude}
    monkeypatch.setattr(runner_cli.plans, "_PLANNERS", planners)
    monkeypatch.setattr(runner_cli.drive, "_PLANNERS", planners)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)

    db = tmp_path / "agent_chat.db"
    svc1 = AgentChatService(AgentChatStore(db))
    try:
        lead = svc1.store.create_session(
            provider="claude-api",
            model="claude-sonnet-5-5",
            effort="medium",
            cwd=str(tmp_path),
            surface="jarvis",
        )
        sid = lead.session_id
        svc1.store.set_lead_session_id(sid)

        turn_id = await svc1.send(sid, "Run a multi-step check")
        assert turn_id

        # Wait until the first assistant message is persisted by app #1.
        await _until(
            lambda: any(
                e["kind"] == "assistant_text"
                and e["payload"].get("text") == "Checking before restart."
                for e in svc1.store.list_events(sid)
            )
        )
        # Ensure the host has processed the line ack before shutdown.
        await asyncio.sleep(0.1)

        # App #1 restarts gracefully: detached lead turn stays alive in TurnHost.
        assert sid not in svc1.turns_a_restart_would_end()
        await svc1.cancel_all()
        assert ident_file.exists(), "identity file must remain while detached lead CLI is alive"
        assert svc1.store.turn_terminal(sid, turn_id) is None
        svc1.store.close()

        # While the app is completely down, let the detached CLI emit tool calls and text.
        gate1.write_text("go", encoding="utf-8")
        await _until(
            lambda: any(len(t.lines) >= 5 for t in host._turns.values()),
            timeout_s=10.0,
        )

        # App #2 starts on the same DB and automatically reattaches.
        svc2 = AgentChatService(AgentChatStore(db))
        try:
            assert svc2.is_running(sid), "lead session must be held while reattaching"
            await svc2.wait_reattached()

            # Wait until missed lines emitted during downtime are replayed into app #2.
            await _until(
                lambda: any(
                    e["kind"] == "assistant_text"
                    and e["payload"].get("text") == "Progress while app was down."
                    for e in svc2.store.list_events(sid)
                )
            )

            # Let the detached CLI emit its final response and exit cleanly.
            gate2.write_text("done", encoding="utf-8")
            await _until(lambda: not svc2.is_running(sid), timeout_s=10.0)

            events = svc2.store.list_events(sid)
            texts = [
                e["payload"]["text"]
                for e in events
                if e["kind"] == "assistant_text" and not e["payload"].get("fast_ack")
            ]
            assert texts == [
                "Checking before restart.",
                "Progress while app was down.",
                "Finished cleanly after restart.",
            ]
            tool_calls = [e for e in events if e["kind"] == "tool_call"]
            assert len(tool_calls) == 1
            finishes = [e["payload"] for e in events if e["kind"] == "turn_finished"]
            assert len(finishes) == 1
            assert finishes[0]["status"] == "done"
            assert finishes[0]["error"] is None
            assert all(
                turn_errors.APP_RESTARTED not in str(e.get("payload"))
                for e in events
            )
            assert svc2.store.get_session(sid).vendor_session == "lead-vendor-1"  # type: ignore[union-attr]
            assert not ident_file.exists(), "identity file must be removed after reattach ends"
        finally:
            await svc2.cancel_all()
            svc2.store.close()
    finally:
        await _stop_host(host, host_task)


async def test_lead_turn_finished_while_app_was_down_replays_from_spool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_host_mode: Any
) -> None:
    """A lead CLI turn that completed and spooled while down finishes cleanly on boot."""
    spool = tmp_path / "spool"
    spool.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(turn_host_client, "spool_dir", lambda: spool)
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda _st: False)

    async def no_live_host(*, start: bool = True) -> None:
        return None

    monkeypatch.setattr(turn_host_client, "get_client", no_live_host)

    db = tmp_path / "agent_chat.db"
    store = AgentChatStore(db)
    lead = store.create_session(
        provider="antigravity",
        model="gemini-4-neon",
        effort="medium",
        cwd=str(tmp_path),
        surface="jarvis",
    )
    sid = lead.session_id
    turn_id = "lead-spooled-1"
    store.append_event(
        sid,
        {
            "kind": "turn_started",
            "ts_ms": 1_000,
            "payload": {"turn_id": turn_id, "runner": "claude-cli", "surface": "jarvis"},
        },
    )
    lines = [
        {"type": "system", "subtype": "init", "session_id": "lead-sess-spooled"},
        {
            "type": "assistant",
            "message": {"id": "m1", "content": [{"type": "text", "text": "Already seen."}]},
        },
        {
            "type": "assistant",
            "message": {"id": "m2", "content": [{"type": "text", "text": "Finished while down."}]},
        },
        {"type": "result", "subtype": "success", "is_error": False, "usage": {"output_tokens": 7}},
    ]
    record = {
        "id": "host-lead-spooled",
        "pid": 1,
        "meta": {
            "session_id": sid,
            "turn_id": turn_id,
            "surface": "jarvis",
            "runner": "claude-cli",
            "shape": "claude",
            "keep_stdin": False,
            "control": False,
            "vendor_session": "lead-sess-spooled",
            "discover": False,
            "codex_home": "",
            "cwd": str(tmp_path),
            "started_at": time.time() - 4,
            "identity": True,
        },
        "alive": False,
        "code": 0,
        "acked": 2,
        "stdout": [json.dumps(line) for line in lines],
        "stderr": [],
        "truncated": False,
    }
    (spool / "host-lead-spooled.json").write_text(json.dumps(record), encoding="utf-8")
    store.close()

    svc = AgentChatService(AgentChatStore(db))
    try:
        assert svc.is_running(sid)
        await svc.wait_reattached()
        await _until(lambda: not svc.is_running(sid))

        events = svc.store.list_events(sid)
        texts = [e["payload"]["text"] for e in events if e["kind"] == "assistant_text"]
        assert texts == ["Finished while down."]
        end = events[-1]
        assert end["kind"] == "turn_finished"
        assert end["payload"]["status"] == "done"
        assert end["payload"]["error"] is None
    finally:
        svc.store.close()


@pytest.mark.parametrize("host_was_alive_initially", [False, True])
async def test_truly_dead_host_surfaces_honest_restart_error_for_lead_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_host_mode: Any,
    host_was_alive_initially: bool,
) -> None:
    """Dead host (or missing turn) seals the lead turn honestly instead of hanging."""
    monkeypatch.setattr(turn_host_client, "spool_dir", lambda: tmp_path / "empty-spool")
    monkeypatch.setattr(turn_host_client, "may_hold_turns", lambda: host_was_alive_initially)
    monkeypatch.setattr(turn_host_client, "host_running", lambda: False)

    async def no_client(*, start: bool = True) -> None:
        return None

    monkeypatch.setattr(turn_host_client, "get_client", no_client)

    db = tmp_path / "agent_chat.db"
    store = AgentChatStore(db)
    lead = store.create_session(
        provider="antigravity",
        model="gemini-4-neon",
        effort="medium",
        cwd=str(tmp_path),
        surface="jarvis",
    )
    sid = lead.session_id
    store.append_event(
        sid,
        {
            "kind": "turn_started",
            "ts_ms": 1_000,
            "payload": {"turn_id": "t-dead-lead", "runner": "agy-cli", "surface": "jarvis"},
        },
    )
    store.close()

    svc = AgentChatService(AgentChatStore(db))
    try:
        await svc.wait_reattached()
        assert not svc.is_running(sid)
        end = svc.store.list_events(sid)[-1]
        assert end["kind"] == "turn_finished"
        assert end["payload"]["status"] == "error"
        assert end["payload"]["error"] == turn_errors.APP_RESTARTED
        assert svc.store.open_turns() == []
    finally:
        svc.store.close()


async def test_reattached_lead_turn_restores_tool_context_and_approval_bridge(
    tmp_path: Path,
) -> None:
    """Reattached lead turns restore tool_context and arm ChatApprovalBridge for MCP callbacks."""
    host, host_task, _state_path, port = await _start_host(tmp_path)
    bus = EventBus()
    bridge = ChatApprovalBridge(bus)
    store = AgentChatStore(":memory:")
    svc = AgentChatService(store, bus=lambda: bus)
    try:
        lead = store.create_session(
            provider="claude-api",
            model="m",
            effort="medium",
            cwd=str(tmp_path),
            surface="jarvis",
            permission_mode="ask",
        )
        sid = lead.session_id
        client = await _connect_client(port)
        init_line = json.dumps({"type": "system", "subtype": "init", "session_id": "vs-1"})
        res_line = json.dumps(
            {"type": "result", "subtype": "success", "is_error": False, "usage": {}}
        )
        child_src = (
            "import sys\n"
            f"print({init_line!r}, flush=True)\n"
            "sys.stdin.readline()\n"
            f"print({res_line!r}, flush=True)\n"
        )
        cli = await client.spawn(
            [sys.executable, "-u", "-c", child_src],
            cwd=str(tmp_path),
            env=None,
            stdin=None,
            keep_stdin=True,
            meta={
                "session_id": sid,
                "turn_id": "lead-t-ctx",
                "surface": "jarvis",
                "runner": "claude-cli",
                "shape": "claude",
                "keep_stdin": True,
                "control": False,
                "vendor_session": "vs-1",
                "discover": False,
                "codex_home": "",
                "cwd": str(tmp_path),
                "started_at": time.time(),
                "identity": True,
                "stance": "ask",
                "timezone": "Europe/Berlin",
                "turn_origin": {
                    "user_text": "Send the report",
                    "direct_user": True,
                    "trace_id": "trace-42",
                    "span_id": "lead-t-ctx",
                    "parent_span_id": "",
                    "origin": "chat",
                },
            },
        )
        assert await cli.stdout.readline()  # init line
        client.detach()

        second = await _connect_client(port)
        attached = await second.attach(cli.host_id)
        assert attached is not None

        handle = runner_api.TurnHandle(
            session=lead,
            turn_id="lead-t-ctx",
            emit=lambda ev: svc._emit(sid, ev),
            request_approval=lambda cid, name, args, summary: svc._ask(
                sid, "lead-t-ctx", cid, name, args, summary
            ),
            cancel=asyncio.Event(),
            bus=bus,
            surface="jarvis",
            stance="ask",
            control_service=svc,
        )
        task = asyncio.create_task(
            resume_hosted_cli_turn(
                handle, attached, bridge=bridge, always_allowed=svc.always_allowed(sid)
            )
        )
        await _until(lambda: bridge.is_armed(approval_ref(sid)))

        # Verify tool_context restores the exact ChatTurn and timezone for MCP handlers.
        with tool_context.restore_turn(sid):
            restored = current_chat_turn.get()
            assert restored is not None
            assert restored.session_id == sid
            assert restored.turn_id == "lead-t-ctx"
            assert restored.user_text == "Send the report"
            assert restored.direct_user is True
            assert restored.trace_id == "trace-42"
            assert client_timezone.get() == "Europe/Berlin"

        # Verify an approval published on the bus routes to the chat card and resolves.
        approved_events: list[ActionApproved] = []

        async def _capture_approved(ev: ActionApproved) -> None:
            approved_events.append(ev)

        bus.subscribe(ActionApproved, _capture_approved)
        trace_uuid = uuid4()
        await bus.publish(
            ActionApprovalRequired(
                trace_id=trace_uuid,
                tool_name="run_shell",
                args_preview="echo hi",
                approval_ref=approval_ref(sid),
            )
        )
        await _until(lambda: bool(svc.pending_approvals(sid)))
        aid = svc.pending_approvals(sid)[0]
        assert svc.resolve_approval(sid, aid, "allow")
        await _until(lambda: len(approved_events) == 1)
        assert approved_events[0].trace_id == trace_uuid

        assert attached.stdin is not None
        attached.stdin.write(b"go\n")
        await asyncio.wait_for(task, timeout=10)

        assert not bridge.is_armed(approval_ref(sid))
        with tool_context.restore_turn(sid):
            assert current_chat_turn.get() is None
        second.detach()
    finally:
        store.close()
        await _stop_host(host, host_task)


async def _start_fake_mcp_server(
    responses: list[tuple[int, dict[str, Any]]],
    recorded: list[dict[str, Any]],
    *,
    compress: bool = False,
    sse: bool = False,
) -> tuple[asyncio.AbstractServer, int]:
    """Minimal loopback HTTP/1.1 server standing in for Dodaios's /api/control/mcp/."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            if not line:
                return
            method, target, _ = line.decode("latin-1").strip().split(" ")
            headers: dict[str, str] = {}
            while True:
                hline = await reader.readline()
                if not hline or hline in (b"\r\n", b"\n"):
                    break
                k, _, v = hline.decode("latin-1").strip().partition(":")
                headers[k.lower()] = v.strip()
            length = int(headers.get("content-length", "0"))
            body = await reader.readexactly(length) if length > 0 else b""
            recorded.append({"method": method, "target": target, "headers": headers, "body": body})
            status, payload = responses.pop(0) if len(responses) > 1 else responses[0]
            raw = json.dumps(payload).encode("utf-8")
            content_type = "text/event-stream" if sse else "application/json"
            if sse:
                raw = b"data: " + raw + b"\n\n"
            encoding = ""
            if compress and "gzip" in headers.get("accept-encoding", ""):
                raw = gzip.compress(raw)
                encoding = "Content-Encoding: gzip\r\n"
            head = (
                f"HTTP/1.1 {status} OK\r\n"
                f"Content-Type: {content_type}\r\n"
                f"{encoding}"
                f"Content-Length: {len(raw)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            writer.write(head + raw)
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, host="127.0.0.1", port=0)
    return server, int(server.sockets[0].getsockname()[1])


@pytest.mark.parametrize("sse", [False, True])
async def test_hosted_tool_list_is_decoded_exactly_once(tmp_path: Path, sse: bool) -> None:
    """A fresh model must be able to read a compressed tools/list through the host."""
    host, host_task, _, _ = await _start_host(tmp_path)
    recorded: list[dict[str, Any]] = []
    tool = {"name": "recall", "description": "history " * 512}
    payload = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [tool]}}
    upstream, port = await _start_fake_mcp_server(
        [(200, payload)], recorded, compress=True, sse=sse
    )
    try:
        proxy = host._mcp_proxy
        proxy.set_upstream(f"http://127.0.0.1:{port}")
        url = f"http://127.0.0.1:{proxy.port}/api/control/mcp/"
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        async with httpx.AsyncClient(trust_env=False) as http:
            response = await http.post(url, json=request, headers={"Accept-Encoding": "gzip"})
            assert response.headers["content-encoding"] == "gzip"
            if sse:
                assert response.headers["transfer-encoding"] == "chunked"
                assert json.loads(response.text.removeprefix("data: ")) == payload
            else:
                assert int(response.headers["content-length"]) == response.num_bytes_downloaded
                assert response.json() == payload

            # A client without a decoder must not inherit the proxy's own codecs.
            del http.headers["Accept-Encoding"]
            plain = await http.post(url, json=request)
            assert "content-encoding" not in plain.headers
            assert plain.content == response.content
            assert len(recorded) == 2
    finally:
        upstream.close()
        await upstream.wait_closed()
        await _stop_host(host, host_task)


async def test_turn_host_mcp_proxy_tolerates_brief_app_restart_window(tmp_path: Path) -> None:
    """In-flight MCP calls wait and retry across an app restart (ConnectionRefused + 503)."""
    host, host_task, _state_path, port = await _start_host(
        tmp_path,
        retry_timeout_s=5.0,
        initial_backoff_s=0.02,
        max_backoff_s=0.1,
        reconnect_grace_s=1.0,
    )
    recorded_1: list[dict[str, Any]] = []
    upstream1, up_port1 = await _start_fake_mcp_server(
        [(200, {"jsonrpc": "2.0", "id": 1, "result": {"from": "app1"}})],
        recorded_1,
    )
    upstream2: asyncio.AbstractServer | None = None
    try:
        client1 = await _connect_client(port)
        proxy_base = client1.mcp_proxy_base_url()
        assert proxy_base is not None
        client1.sync_mcp_upstream(f"http://127.0.0.1:{up_port1}", ready=True)
        await asyncio.sleep(0.05)

        async with httpx.AsyncClient(trust_env=False) as http:
            # Non-MCP path is strictly refused.
            bad = await http.get(f"{proxy_base}/api/settings")
            assert bad.status_code == 404

            # Normal MCP call forwards headers untouched.
            ok1 = await http.post(
                f"{proxy_base}/api/control/mcp/",
                headers={
                    "Authorization": "Bearer secret-key",
                    "X-Jarvis-Chat-Session": "lead-1",
                    "X-Jarvis-Span": "span-1",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "ping"},
                },
            )
            assert ok1.status_code == 200
            assert ok1.json()["result"] == {"from": "app1"}
            assert recorded_1[0]["headers"]["authorization"] == "Bearer secret-key"
            assert recorded_1[0]["headers"]["x-jarvis-chat-session"] == "lead-1"
            assert recorded_1[0]["headers"]["x-jarvis-span"] == "span-1"

            # Simulate app restart: upstream1 goes completely down and client1 detaches.
            upstream1.close()
            await upstream1.wait_closed()
            client1.detach()
            await asyncio.sleep(0.05)

            # Detached CLI calls tools/call right while the app is restarting!
            inflight = asyncio.create_task(
                http.post(
                    f"{proxy_base}/api/control/mcp/",
                    headers={
                        "Authorization": "Bearer secret-key",
                        "X-Jarvis-Chat-Session": "lead-1",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "delegate"},
                    },
                )
            )
            await asyncio.sleep(0.15)
            assert not inflight.done(), "proxy must wait across the restart instead of failing fast"

            # App #2 comes back up on a new port: first returns 503 (booting), then 200 OK.
            recorded_2: list[dict[str, Any]] = []
            upstream2, up_port2 = await _start_fake_mcp_server(
                [
                    (503, {"error": "Dodaios MCP server is not available."}),
                    (200, {"jsonrpc": "2.0", "id": 2, "result": {"from": "app2"}}),
                ],
                recorded_2,
            )
            client2 = await _connect_client(port)
            client2.sync_mcp_upstream(f"http://127.0.0.1:{up_port2}", ready=True)

            ok2 = await asyncio.wait_for(inflight, timeout=5.0)
            assert ok2.status_code == 200
            assert ok2.json()["result"] == {"from": "app2"}
            assert len(recorded_2) == 2  # 503 retried cleanly, then 200 succeeded
            client2.detach()
    finally:
        if upstream2 is not None:
            upstream2.close()
            await upstream2.wait_closed()
        await _stop_host(host, host_task)


async def test_turn_host_mcp_proxy_fails_cleanly_when_app_never_returns(tmp_path: Path) -> None:
    """When the app is permanently closed, the MCP proxy returns 503 after retry_timeout_s."""
    host, host_task, _state_path, port = await _start_host(
        tmp_path,
        retry_timeout_s=0.25,
        initial_backoff_s=0.02,
        max_backoff_s=0.05,
        reconnect_grace_s=0.05,
    )
    try:
        client = await _connect_client(port)
        proxy_base = client.mcp_proxy_base_url()
        assert proxy_base is not None
        # Point at a closed port (bind and immediately close to get an unused loopback port).
        probe = await asyncio.start_server(lambda _r, _w: None, host="127.0.0.1", port=0)
        dead_port = int(probe.sockets[0].getsockname()[1])
        probe.close()
        await probe.wait_closed()
        client.sync_mcp_upstream(f"http://127.0.0.1:{dead_port}", ready=True)
        await asyncio.sleep(0.03)
        client.detach()

        async with httpx.AsyncClient(trust_env=False) as http:
            resp = await asyncio.wait_for(
                http.post(
                    f"{proxy_base}/api/control/mcp/",
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                ),
                timeout=3.0,
            )
        assert resp.status_code == 503
        assert "unavailable" in resp.text.lower()
    finally:
        await _stop_host(host, host_task)


async def test_mcp_route_waits_for_hosted_reattach_before_executing() -> None:
    """An MCP call arriving right at boot waits for held hosted turns to finish reattaching."""
    from dodaios.ui.web.mcp_server_routes import _ensure_hosted_turn_reattached

    reattached = asyncio.Event()
    order: list[str] = []

    async def wait_reattached() -> None:
        await reattached.wait()
        order.append("reattached")

    svc = SimpleNamespace(
        _held_for_reattach={"lead-1"},
        _reattach_task=None,
        wait_reattached=wait_reattached,
    )
    scope = {"app": SimpleNamespace(state=SimpleNamespace(agent_chat=svc))}

    waiter = asyncio.create_task(_ensure_hosted_turn_reattached(scope, "lead-1"))
    await asyncio.sleep(0.05)
    assert not waiter.done()
    reattached.set()
    await asyncio.wait_for(waiter, timeout=2.0)
    assert order == ["reattached"]


async def test_queued_lead_followup_survives_restart_and_runs_after_reattached_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_host_mode: Any
) -> None:
    """Shutdown keeps persisted queued follow-ups so they run once the reattached turn ends."""
    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    host, host_task, state_path, _port = await _start_host(tmp_path)
    monkeypatch.setattr(turn_host_client, "_state_path", lambda: state_path)
    monkeypatch.setattr(turn_host_client, "spool_dir", lambda: tmp_path / "spool")
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda st: bool(st and st.get("port")))
    monkeypatch.setattr(turn_host_client, "_client", None)

    gate = tmp_path / "finish_turn1.flag"
    script = tmp_path / "cli_turn1.py"
    q_init = json.dumps({"type": "system", "subtype": "init", "session_id": "vs-q1"})
    q_m1 = json.dumps(
        {
            "type": "assistant",
            "message": {"id": "m1", "content": [{"type": "text", "text": "Working on turn 1."}]},
        }
    )
    q_m2 = json.dumps(
        {
            "type": "assistant",
            "message": {"id": "m2", "content": [{"type": "text", "text": "Turn 1 complete."}]},
        }
    )
    q_res = json.dumps({"type": "result", "subtype": "success", "is_error": False, "usage": {}})
    script.write_text(
        "import pathlib, sys, time\n"
        "gate = pathlib.Path(sys.argv[1])\n"
        f"print({q_init!r}, flush=True)\n"
        f"print({q_m1!r}, flush=True)\n"
        "while not gate.exists(): time.sleep(0.02)\n"
        f"print({q_m2!r}, flush=True)\n"
        f"print({q_res!r}, flush=True)\n",
        encoding="utf-8",
    )

    async def fake_identity(**kwargs: Any) -> dodaios_harness.Identity:
        return dodaios_harness.Identity(kwargs["session_id"], "id", "id")

    def fake_plan(**kwargs: Any) -> CliPlan:
        return CliPlan(
            argv=[sys.executable, "-u", str(script), str(gate)],
            env={},
            stdin_text='{"type":"user"}\n',
            shape="claude",
            vendor_session="vs-q1",
            keep_stdin=True,
            control_init=None,
        )

    monkeypatch.setattr(dodaios_harness, "build_identity", fake_identity)
    monkeypatch.setattr(runner_cli, "warm_claude_capabilities", lambda: None)
    planners = {**runner_cli.plans._PLANNERS, "claude-cli": fake_plan}
    monkeypatch.setattr(runner_cli.plans, "_PLANNERS", planners)
    monkeypatch.setattr(runner_cli.drive, "_PLANNERS", planners)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)

    db = tmp_path / "agent_chat.db"
    svc1 = AgentChatService(AgentChatStore(db))
    try:
        lead = svc1.store.create_session(
            provider="claude-api", model="m", effort="medium", cwd=str(tmp_path), surface="jarvis"
        )
        sid = lead.session_id
        svc1.store.set_lead_session_id(sid)

        t1 = await svc1.send(sid, "First request")
        assert t1
        await _until(
            lambda: any(
                e["kind"] == "assistant_text" and e["payload"].get("text") == "Working on turn 1."
                for e in svc1.store.list_events(sid)
            )
        )

        # Queue a follow-up behind the running lead turn, then restart cleanly.
        t_none, queue_id = await send_queue.send_or_queue(svc1, sid, "Queued follow-up")
        assert t_none == "" and queue_id

        await svc1.cancel_all()
        assert svc1.store.queued_message(queue_id) is not None
        dequeued_before = [
            e for e in svc1.store.list_events(sid)
            if e["kind"] == "notice" and e["payload"].get("kind") == "message_dequeued"
        ]
        assert dequeued_before == []
        svc1.store.close()

        # App #2 boots, reattaches turn 1, and runs restart recovery.
        svc2 = AgentChatService(AgentChatStore(db))
        try:
            await svc2.wait_reattached()
            assert svc2.is_running(sid)

            followup_texts: list[str] = []
            orig_send = svc2.send

            async def track_send(session_id: str, text: str, *a: Any, **kw: Any) -> str:
                followup_texts.append(text)
                return await orig_send(session_id, text, *a, **kw)

            monkeypatch.setattr(svc2, "send", track_send)
            await svc2.recover_after_restart()
            assert send_queue.has_waiting(svc2, sid)
            await asyncio.sleep(0.08)
            assert followup_texts == [], "follow-up must wait until reattached turn 1 finishes"

            # Finish turn 1 -> queued follow-up wakes immediately and runs.
            gate.write_text("done", encoding="utf-8")
            # send() can yield before the follow-up owns the seat. Wait for
            # the queue to acknowledge delivery before checking for idle.
            await _until(lambda: svc2.store.queued_message(queue_id) is None)
            await _until(lambda: not svc2.is_running(sid), timeout_s=10.0)
            assert followup_texts == ["Queued follow-up"]
        finally:
            await svc2.cancel_all()
            svc2.store.close()
    finally:
        await _stop_host(host, host_task)


async def test_side_thread_survives_restart_and_posts_finished_notice_to_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_host_mode: Any
) -> None:
    """A hosted lead side thread keeps running across restart and posts its answer to the parent."""
    host, host_task, state_path, _port = await _start_host(tmp_path)
    monkeypatch.setattr(turn_host_client, "_state_path", lambda: state_path)
    monkeypatch.setattr(turn_host_client, "spool_dir", lambda: tmp_path / "spool")
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda st: bool(st and st.get("port")))
    monkeypatch.setattr(turn_host_client, "_client", None)

    gate = tmp_path / "side_done.flag"
    script = tmp_path / "cli_side.py"
    s_init = json.dumps({"type": "system", "subtype": "init", "session_id": "vs-side"})
    s_msg = json.dumps(
        {
            "type": "assistant",
            "message": {"id": "ms", "content": [{"type": "text", "text": "Canberra."}]},
        }
    )
    s_res = json.dumps({"type": "result", "subtype": "success", "is_error": False, "usage": {}})
    script.write_text(
        "import pathlib, sys, time\n"
        "gate = pathlib.Path(sys.argv[1])\n"
        f"print({s_init!r}, flush=True)\n"
        "while not gate.exists(): time.sleep(0.02)\n"
        f"print({s_msg!r}, flush=True)\n"
        f"print({s_res!r}, flush=True)\n",
        encoding="utf-8",
    )

    async def fake_identity(**kwargs: Any) -> dodaios_harness.Identity:
        return dodaios_harness.Identity(kwargs["session_id"], "id", "id")

    def fake_plan(**kwargs: Any) -> CliPlan:
        return CliPlan(
            argv=[sys.executable, "-u", str(script), str(gate)],
            env={},
            stdin_text='{"type":"user"}\n',
            shape="claude",
            vendor_session="vs-side",
            keep_stdin=True,
            control_init=None,
        )

    monkeypatch.setattr(dodaios_harness, "build_identity", fake_identity)
    monkeypatch.setattr(runner_cli, "warm_claude_capabilities", lambda: None)
    planners = {**runner_cli.plans._PLANNERS, "claude-cli": fake_plan}
    monkeypatch.setattr(runner_cli.plans, "_PLANNERS", planners)
    monkeypatch.setattr(runner_cli.drive, "_PLANNERS", planners)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)

    db = tmp_path / "agent_chat.db"
    svc1 = AgentChatService(AgentChatStore(db))
    try:
        lead = svc1.store.create_session(
            provider="claude-api", model="m", effort="medium", cwd=str(tmp_path), surface="jarvis"
        )
        parent_id = lead.session_id
        svc1.store.set_lead_session_id(parent_id)

        side_id = await side_threads.start(svc1, parent_id, "Capital of Australia?")
        await _until(lambda: bool(host._turns))

        # App #1 restarts while side thread is still running in TurnHost.
        await svc1.cancel_all()
        assert svc1.store.side_thread(side_id)["status"] == "running"  # type: ignore[index]
        svc1.store.close()

        # App #2 boots, reattaches the side thread, and runs restart recovery.
        svc2 = AgentChatService(AgentChatStore(db))
        try:
            await svc2.recover_after_restart()
            assert svc2.is_running(side_id)
            assert svc2.store.side_thread(side_id)["status"] == "running"  # type: ignore[index]

            # Complete the side thread -> parent receives side_thread_finished(status="done").
            gate.write_text("done", encoding="utf-8")
            await _until(
                lambda: any(
                    e["kind"] == "notice"
                    and e["payload"].get("kind") == side_threads.FINISHED
                    and e["payload"].get("side_id") == side_id
                    for e in svc2.store.list_events(parent_id)
                ),
                timeout_s=10.0,
            )
            finished = [
                e["payload"]
                for e in svc2.store.list_events(parent_id)
                if e["kind"] == "notice" and e["payload"].get("kind") == side_threads.FINISHED
            ]
            assert len(finished) == 1
            assert finished[0]["status"] == "done"
            assert finished[0]["answer"] == "Canberra."
            assert svc2.store.side_thread(side_id)["status"] == "done"  # type: ignore[index]
        finally:
            await svc2.cancel_all()
            svc2.store.close()
    finally:
        await _stop_host(host, host_task)


@pytest.mark.parametrize("runner", sorted(CLI_RUNNERS))
def test_all_cli_runners_survive_restart_for_lead_and_roundtrip_identity_meta(
    runner: str, tmp_path: Path
) -> None:
    """Every coding-agent runner supports restart-surviving lead turns and MCP proxy overrides."""
    store = AgentChatStore(":memory:")
    try:
        lead = store.create_session(
            provider="antigravity",
            model="",
            effort="medium",
            cwd=str(tmp_path),
            surface="jarvis",
        )

        async def _noop(*_args: Any, **_kwargs: Any) -> Any:
            return "allow"

        ident = dodaios_harness.Identity(
            session_id=lead.session_id,
            text="You are Dodaios.",
            compact="You are Dodaios.",
            path=tmp_path / "ident.md",
        )
        handle = runner_api.TurnHandle(
            session=lead,
            turn_id=f"lead-{runner}",
            emit=_noop,
            request_approval=_noop,
            cancel=asyncio.Event(),
            surface="jarvis",
            stance="ask",
            output_language="de",
        )
        assert _survives_restart(handle, identity=ident)
        assert not _survives_restart(
            runner_api.TurnHandle(
                session=lead,
                turn_id=f"goal-{runner}",
                emit=_noop,
                request_approval=_noop,
                cancel=asyncio.Event(),
                goal_turn=True,
            ),
            identity=ident,
        )
        assert not _survives_restart(
            runner_api.TurnHandle(
                session=lead,
                turn_id=f"plain-{runner}",
                emit=_noop,
                request_approval=_noop,
                cancel=asyncio.Event(),
                tools_disabled=True,
            ),
            identity=ident,
        )

        origin = ChatTurn(
            lead.session_id,
            handle.turn_id,
            "Check my inbox",
            True,
            "trace-99",
            span_id=handle.turn_id,
            origin="chat",
        )
        token = current_chat_turn.set(origin)
        try:
            meta = hosted_turn_meta(
                handle,
                runner,
                CliPlan(argv=[runner], env={}, stdin_text=None, shape="text", vendor_session="vs"),
                tmp_path,
                1234.0,
                identity=ident,
            )
        finally:
            current_chat_turn.reset(token)

        assert meta["surface"] == "jarvis"
        assert meta["identity"] is True
        assert meta["identity_path"] == str(tmp_path / "ident.md")
        assert meta["output_language"] == "de"
        assert meta["stance"] == "ask"
        assert meta["turn_origin"]["user_text"] == "Check my inbox"
    finally:
        store.close()


def test_use_mcp_base_overrides_every_runner_mcp_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """``dodaios_harness.use_mcp_base`` routes every CLI runner's MCP config through the proxy."""
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "jctl_test_key_1234")
    try:
        assert dodaios_harness.endpoint() == "http://127.0.0.1:47821/api/control/assistant-tools/"
        with dodaios_harness.use_mcp_base("http://127.0.0.1:59999"):
            expected = "http://127.0.0.1:59999/api/control/assistant-tools/"
            assert dodaios_harness.endpoint() == expected
            claude_cfg = json.loads(dodaios_harness.mcp_config_json("lead-1") or "{}")
            claude_entry = claude_cfg["mcpServers"]["dodaios"]
            assert claude_entry["type"] == "stdio"
            assert "--url" in claude_entry["args"] and expected in claude_entry["args"]
            claude_remote = json.loads(
                dodaios_harness.mcp_config_json("lead-1", remote=True) or "{}"
            )
            assert claude_remote["mcpServers"]["dodaios"]["url"] == expected
            assert any(expected in arg for arg in dodaios_harness.codex_config_args("lead-1"))
            agy_entry = dodaios_harness.agy_mcp_server_entry("lead-1")
            assert agy_entry is not None and agy_entry["serverUrl"] == expected
            grok_entry = dodaios_harness.grok_mcp_server_entry("lead-1")
            assert grok_entry is not None and grok_entry["url"] == expected
            opencode_cfg = dodaios_harness.opencode_mcp_config("lead-1")
            assert opencode_cfg is not None and opencode_cfg["mcp"]["dodaios"]["url"] == expected
            kimi_cfg = dodaios_harness.kimi_mcp_config("lead-1")
            assert kimi_cfg is not None and kimi_cfg["mcpServers"]["dodaios"]["url"] == expected
        assert dodaios_harness.endpoint() == "http://127.0.0.1:47821/api/control/assistant-tools/"
    finally:
        runtime_refs._reset_for_tests()


@pytest.mark.parametrize(
    ("mode", "stance", "runs"),
    [("ask", "ask", 1), ("plan", "plan", 0), ("ask", "plan", 0)],  # last: a review, a meeting
)
async def test_a_reattached_plan_turn_may_only_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, stance: str, runs: int
) -> None:
    """Plan stays read-only in the process that carries its turn on after a restart."""
    import mcp.types as types

    from dodaios.agent_chat import tool_context
    from dodaios.agent_chat.service import _Running
    from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
    from dodaios.core import tool_read_only
    from dodaios.core.config import SafetyConfig
    from dodaios.mcp import dodaios_tools_server as tools_server
    from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
    from tests.fakes.fake_permission_tool import FakePermissionTool

    monkeypatch.setattr(tool_read_only, "_sessions", {})  # a new process knows no chat yet
    bus = EventBus()
    tool = FakePermissionTool("monitor")  # not a declared read
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    gateway = BrainSupervisorToolGateway(
        SimpleNamespace(_tool_executor=executor, _tools={tool.name: tool}, _config=None)
    )
    previous = runtime_refs.get_supervisor_tool_gateway()
    runtime_refs.set_supervisor_tool_gateway(gateway)
    store = AgentChatStore(":memory:")
    service = AgentChatService(store, bus=lambda: bus)
    session = store.create_session(
        provider="claude-api", model="m", effort="medium", cwd=str(tmp_path),
        surface="jarvis", permission_mode=mode,
    )
    called = asyncio.Event()

    tools_open: list[bool] = []

    async def cli_calls_a_tool(*_a: Any, **_k: Any) -> Any:
        # The key in a project file of this turn (``control_key.turn_key``) still fits.
        tools_open.append(tool_context.turn_runs(session.session_id, "t1"))
        token = tools_server.CHAT_SESSION_REF.set(session.session_id)
        try:
            handler = tools_server.build_server().request_handlers[types.CallToolRequest]
            params = types.CallToolRequestParams(name=tool.name, arguments={})
            await handler(types.CallToolRequest(method="tools/call", params=params))
        finally:
            tools_server.CHAT_SESSION_REF.reset(token)
            called.set()
        raise RuntimeError("the turn itself is not under test")

    monkeypatch.setattr(runner_cli, "_drive_cli", cli_calls_a_tool)
    proc = SimpleNamespace(
        meta={
            "session_id": session.session_id, "turn_id": "t1", "surface": "jarvis",
            "runner": "claude-cli", "shape": "claude", "cwd": str(tmp_path),
            "started_at": time.time(), "identity": True, "stance": stance,
            "turn_origin": {"user_text": "Look around", "direct_user": True,
                            "trace_id": "", "span_id": "t1", "origin": "chat"},
        },
        kill=lambda: None, release=lambda: None, returncode=None,
    )
    run = _Running("t1", asyncio.Event())
    service._running[session.session_id] = run
    try:
        service._resume_hosted_turn(session.session_id, run, proc)
        await asyncio.wait_for(called.wait(), 10)
        assert store.get_session(session.session_id).permission_mode == mode
        assert len(tool.calls) == runs
        assert tools_open == [True]
        await asyncio.wait_for(run.task, 10)
        assert tool_read_only.chat_is_read_only(session.session_id) is (mode == "plan")
    finally:
        await service.cancel_all()
        store.close()
        runtime_refs.set_supervisor_tool_gateway(previous)
