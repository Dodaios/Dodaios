"""ACP coding-agent turns hosted in the turn host survive app restarts."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import runner_api, turn_host, turn_host_client
from dodaios.agent_chat.runner_cli import resume_hosted_cli_turn
from dodaios.agent_chat.runner_cli.base import CliPlan
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.agentic_ide import host_mode
from dodaios.terminal.pty_host_client import _handshake

TOKEN = "test-acp-token"  # noqa: S105 - fixture value

# Minimal fake ACP agent speaking JSON-RPC 2.0 over stdio:
# 1. initialize -> capabilities
# 2. session/new -> sessionId "acp-sess-1"
# 3. session/prompt -> emits text chunk + tool_call, then asks for permission,
#    waits for the permission response, emits tool_call_update + final text +
#    prompt result (id 3), and keeps reading stdin until EOF (like agy/devin).
_FAKE_ACP_AGENT = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

seen_methods = []
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    rid = msg.get("id")
    if method == "initialize":
        seen_methods.append("initialize")
        send({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "fake-acp", "version": "1.0"},
                "agentCapabilities": {"loadSession": True},
            },
        })
    elif method == "session/new":
        seen_methods.append("session/new")
        send({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {"sessionId": "acp-sess-1"},
        })
    elif method == "session/prompt":
        seen_methods.append("session/prompt")
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "acp-sess-1",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "before-restart "},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "acp-sess-1",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-1",
                    "title": "Run tests",
                    "rawInput": {"command": "pytest"},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "session/request_permission",
            "params": {
                "sessionId": "acp-sess-1",
                "toolCall": {
                    "toolCallId": "tc-1",
                    "title": "Run tests",
                    "rawInput": {"command": "pytest"},
                },
                "options": [
                    {"optionId": "opt-allow", "kind": "allow_once"},
                    {"optionId": "opt-deny", "kind": "reject_once"},
                ],
            },
        })
    elif rid == 99 and "result" in msg:
        # Permission answered after restart: finish tool and reply with seen_methods.
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "acp-sess-1",
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-1",
                    "status": "completed",
                    "content": [{"type": "text", "text": "ok"}],
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "acp-sess-1",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "after-restart:" + ",".join(seen_methods)},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": 3,
            "result": {"stopReason": "end_turn"},
        })
"""

# ACP agent that finishes immediately on session/prompt and waits for stdin EOF.
_QUICK_ACP_AGENT = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    rid = msg.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": "acp-spool-1"}})
    elif method == "session/prompt":
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "acp-spool-1",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "spooled-answer"},
                },
            },
        })
        send({"jsonrpc": "2.0", "id": 3, "result": {"stopReason": "end_turn"}})
"""


async def _start_host(
    tmp_path: Path, *, idle_exit_s: float = 60.0, unwatched_stdin_s: float = 120.0
) -> tuple[turn_host.TurnHost, asyncio.Task[None], int]:
    host = turn_host.TurnHost(
        TOKEN, tmp_path / "spool", idle_exit_s=idle_exit_s, unwatched_stdin_s=unwatched_stdin_s
    )
    state = tmp_path / "state.json"
    task = asyncio.create_task(host.serve(state))
    for _ in range(200):
        if state.exists():
            break
        await asyncio.sleep(0.02)
    return host, task, int(json.loads(state.read_text(encoding="utf-8"))["port"])


async def _client(port: int) -> turn_host_client.TurnHostClient:
    found = await _handshake(
        port,
        TOKEN,
        3.0,
        proto=turn_host.PROTOCOL_VERSION,
        limit=turn_host.MAX_FRAME_BYTES,
    )
    assert found is not None
    return turn_host_client._client_from(*found)


async def _stop(host: turn_host.TurnHost, task: asyncio.Task[None]) -> None:
    if host._client is not None:
        host._client.close()
    host._stop.set()
    await asyncio.wait_for(task, timeout=10)


@pytest.fixture
def app_host_mode() -> Any:
    host_mode.enable()
    yield
    host_mode.reset()


async def _first_input_after_start(proc: Any) -> None:
    """The first byte must come from the later message, with no synthetic prompt."""
    try:
        assert proc.stdin is not None and not proc.stdin.is_closing()
        proc.stdin.write(b'{"jsonrpc":"2.0","id":9,"method":"initialize","params":{}}\n')
        await proc.stdin.drain()
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=10)
        assert json.loads(line.decode("utf-8"))["id"] == 9
        proc.stdin.close()
        assert await asyncio.wait_for(proc.wait(), timeout=10) == 0
    finally:
        if proc.returncode is None:
            proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=10)


@pytest.mark.parametrize("hosted", [False, True])
async def test_steerable_turn_can_start_without_an_initial_input_frame(
    tmp_path: Path, hosted: bool,
) -> None:
    from dodaios.agent_chat.runner_cli.drive import _spawn_child
    from tests.fakes import fake_acp_agent

    argv = [sys.executable, "-u", fake_acp_agent.__file__]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env["PYTHONUTF8"] = "1"
    if not hosted:
        plan = CliPlan(
            argv=argv, env=env, stdin_text=None, keep_stdin=True,
            shape="text", vendor_session=None,
        )
        proc = await _spawn_child(plan, tmp_path, None, "test")
        assert isinstance(proc, asyncio.subprocess.Process)
        await _first_input_after_start(proc)
        return

    host, task, port = await _start_host(tmp_path)
    try:
        client = await _client(port)
        cli = await client.spawn(
            argv, cwd=str(tmp_path), env=env, stdin=None, keep_stdin=True,
            meta={"turn_id": "waiting", "keep_stdin": True},
        )
        try:
            await _first_input_after_start(cli)
        finally:
            cli.release()
            client.detach()
    finally:
        await _stop(host, task)


async def test_acp_thread_turn_spawns_in_turn_host_and_carries_on_across_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_host_mode: Any
) -> None:
    """An ACP thread turn (e.g. agy-cli / devin-cli) runs in the turn host and survives restart."""
    host, task, port = await _start_host(tmp_path)
    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="antigravity",
            model="",
            effort="medium",
            cwd=str(tmp_path),
            surface="agent",
            permission_mode="default",
        )
        first_client = await _client(port)

        async def _fake_get_client(*, start: bool = True) -> turn_host_client.TurnHostClient:
            del start
            return first_client

        monkeypatch.setattr(turn_host_client, "get_client", _fake_get_client)

        acp = AcpTurn(
            turn_id="t-acp-1",
            cwd=str(tmp_path),
            prompt_text="run tests",
            auto_allow=False,
            auto_deny=False,
            idle_limit=False,
            runner="agy-cli",
        )
        plan = CliPlan(
            argv=[sys.executable, "-c", _FAKE_ACP_AGENT],
            env={},
            stdin_text=None,
            shape="acp",
            vendor_session=None,
            keep_stdin=True,
            acp=acp,
        )

        # Spawn via the same helper run_cli_turn uses.
        from dodaios.agent_chat.runner_cli import drive as _drive

        first_events: list[dict[str, Any]] = []
        reached_permission = asyncio.Event()
        old_app_quitting = asyncio.Event()

        async def first_emit(ev: dict[str, Any]) -> None:
            first_events.append(ev)

        async def first_ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
            del call_id, name, args, summary
            reached_permission.set()
            # Block until the old app "restarts" and hands the turn over.
            await old_app_quitting.wait()
            return "cancel"

        first_handle = runner_api.TurnHandle(
            session=session,
            turn_id="t-acp-1",
            emit=first_emit,
            request_approval=first_ask,
            cancel=asyncio.Event(),
        )

        # The synthetic host has no installed provider or account to discover.
        monkeypatch.setattr(_drive._rc, "read_agy_models_for_turn", lambda _model: [])
        monkeypatch.setattr(_drive._rc, "_agy_catalog_cached", lambda: [])
        monkeypatch.setitem(_drive._PLANNERS, "agy-cli", lambda **kw: plan)

        first_turn = asyncio.create_task(
            _drive._run_cli_once(first_handle, "run tests", "agy-cli", None)
        )
        await asyncio.wait_for(reached_permission.wait(), timeout=10)
        assert len(host._turns) == 1
        host_id = next(iter(host._turns))
        assert host._turns[host_id].close_stdin_on == "acp_prompt"
        assert "acp" in host._turns[host_id].meta

        # Simulate app restart: second client connects, replacing the first.
        second_client = await _client(port)
        old_app_quitting.set()
        with pytest.raises(turn_host_client.TurnHandedOver):
            await asyncio.wait_for(first_turn, timeout=10)

        again = await second_client.attach(host_id)
        assert again is not None

        second_events: list[dict[str, Any]] = []
        asked_after_restart: list[str] = []

        async def second_emit(ev: dict[str, Any]) -> None:
            second_events.append(ev)

        async def second_ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
            del name, args, summary
            asked_after_restart.append(call_id)
            return "allow"

        second_handle = runner_api.TurnHandle(
            session=session,
            turn_id="t-acp-1",
            emit=second_emit,
            request_approval=second_ask,
            cancel=asyncio.Event(),
        )
        vendor = await asyncio.wait_for(resume_hosted_cli_turn(second_handle, again), timeout=10)

        assert vendor == "acp-sess-1"
        assert asked_after_restart == ["tc-1"]
        second_kinds = [e["kind"] for e in second_events]
        # Tool call was emitted before restart; only tool_result and final text arrive now.
        assert "tool_call" not in second_kinds
        assert "tool_result" in second_kinds
        assert second_kinds[-1] == "turn_finished"
        assert second_events[-1]["payload"]["status"] == "done"
        texts = [e["payload"]["text"] for e in second_events if e["kind"] == "assistant_text"]
        # Confirm initialize/session/new/session/prompt were NOT re-sent during replay.
        assert texts == ["after-restart:initialize,session/new,session/prompt"]
        second_client.detach()
        first_client.detach()
    finally:
        store.close()
        await _stop(host, task)


async def test_acp_turn_finishing_while_unwatched_closes_stdin_and_spools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ACP turn that answers while no app is attached has stdin closed and spools cleanly."""
    monkeypatch.setattr(turn_host, "_IDLE_POLL_S", 0.05)
    host, task, port = await _start_host(tmp_path, unwatched_stdin_s=0.15)
    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="antigravity",
            model="m",
            effort="medium",
            cwd=str(tmp_path),
            surface="agent",
        )
        acp = AcpTurn(
            turn_id="t-acp-spool",
            cwd=str(tmp_path),
            prompt_text="quick",
            auto_allow=True,
            idle_limit=False,
            runner="agy-cli",
        )
        client = await _client(port)
        cli = await client.spawn(
            [sys.executable, "-c", _QUICK_ACP_AGENT],
            cwd=str(tmp_path),
            env=None,
            stdin=acp.opening_frame(),
            keep_stdin=True,
            close_stdin_on="acp_prompt",
            meta={
                "session_id": session.session_id,
                "turn_id": "t-acp-spool",
                "runner": "agy-cli",
                "shape": "acp",
                "keep_stdin": True,
                "control": False,
                "vendor_session": None,
                "discover": False,
                "codex_home": "",
                "cwd": str(tmp_path),
                "started_at": time.time(),
                "acp": acp.to_hosted_meta(),
            },
        )
        # Drive handshake through session/prompt, then detach before the answer arrives.
        init_line = json.loads((await cli.stdout.readline()).decode("utf-8"))
        assert init_line["id"] == 1
        assert cli.stdin is not None
        cli.stdin.write(
            (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "session/new",
                        "params": {"cwd": str(tmp_path)},
                    }
                )
                + "\n"
            ).encode("utf-8")
        )
        await cli.stdin.drain()
        sess_line = json.loads((await cli.stdout.readline()).decode("utf-8"))
        assert sess_line["id"] == 2
        cli.stdin.write(
            (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "session/prompt",
                        "params": {
                            "sessionId": "acp-spool-1",
                            "prompt": [{"type": "text", "text": "quick"}],
                        },
                    }
                )
                + "\n"
            ).encode("utf-8")
        )
        await cli.stdin.drain()
        # Arm the short idle timeout only once the CLI is running. The initial
        # handshake can take longer than this on shared Windows runners.
        monkeypatch.setattr(host, "_idle_exit_s", 0.3)
        client.detach()
        await asyncio.wait_for(task, timeout=15)
        del host

        monkeypatch.setattr(turn_host_client, "spool_dir", lambda: tmp_path / "spool")
        [record] = turn_host_client.read_spool()
        events: list[dict[str, Any]] = []

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        async def no_ask(*_args: Any) -> str:
            pytest.fail("spooled ACP turn must not ask")

        handle = runner_api.TurnHandle(
            session=session,
            turn_id="t-acp-spool",
            emit=emit,
            request_approval=no_ask,
            cancel=asyncio.Event(),
        )
        vendor = await resume_hosted_cli_turn(handle, turn_host_client.spooled_cli(record))
        assert vendor == "acp-spool-1"
        texts = [e["payload"]["text"] for e in events if e["kind"] == "assistant_text"]
        assert texts == ["spooled-answer"]
        assert events[-1]["kind"] == "turn_finished"
        assert events[-1]["payload"]["status"] == "done"
    finally:
        store.close()
