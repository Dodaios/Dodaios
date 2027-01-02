"""End-to-end unit tests for cloud and detached-SSH turn continuity across restarts."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncssh
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import remote_cli_detached, turn_errors, turn_host_client
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.remote_turn_resume import has_remote_turns_in_db
from dodaios.agent_chat.runner_cli import (
    claude_cloud_stream,
    cloud_runner,
    codex_cloud_wham,
)
from dodaios.agent_chat.runner_cli import cloud as cloud_mod
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.computers import identity, remote_os
from dodaios.computers import service as computer_service
from dodaios.computers.probe import PROBE_SCRIPT
from dodaios.computers.service import ComputerService
from dodaios.computers.store import ComputerStore
from tests.fakes.fake_ssh_server import FakeSshServer


@pytest.fixture(autouse=True)
def _no_real_cloud_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read the developer's real Claude or Codex login in unit tests."""
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(claude_cloud_stream, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env=None: ("", ""))
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env=None: ("", ""))


def _ev_sse(payload: dict[str, Any], seq: int, ts: str = "") -> str:
    env: dict[str, Any] = {"sequence_num": str(seq), "payload": payload}
    if ts:
        env["created_at"] = ts
    return f"event: client_event\nid: {seq}\ndata: {json.dumps(env)}\n\n"


def _assistant_env(
    seq: int,
    mid: str,
    blocks: list[dict[str, Any]],
    *,
    ts: str = "",
) -> dict[str, Any]:
    env: dict[str, Any] = {
        "sequence_num": str(seq),
        "payload": {
            "type": "assistant",
            "message": {"id": mid, "content": blocks},
        },
    }
    if ts:
        env["created_at"] = ts
    return env


def _user_tool_result_env(seq: int, call_id: str, content: str, *, ts: str = "") -> dict[str, Any]:
    env: dict[str, Any] = {
        "sequence_num": str(seq),
        "payload": {
            "type": "user",
            "message": {
                "content": [
                    {"type": "tool_result", "tool_use_id": call_id, "content": content},
                ]
            },
        },
    }
    if ts:
        env["created_at"] = ts
    return env


def _result_env(
    seq: int,
    *,
    cost_usd: float = 0.42,
    input_tokens: int = 1200,
    output_tokens: int = 350,
    ts: str = "",
) -> dict[str, Any]:
    env: dict[str, Any] = {
        "sequence_num": str(seq),
        "payload": {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "total_cost_usd": cost_usd,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        },
    }
    if ts:
        env["created_at"] = ts
    return env


def _slice_events_url(url: str, envelopes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Parse ``.../events?limit=100&sort_order=asc&cursor=N`` for fake HTTP clients."""
    import urllib.parse

    parsed = urllib.parse.urlsplit(url)
    if not parsed.path.endswith("/events"):
        return None
    qs = urllib.parse.parse_qs(parsed.query)
    after = int((qs.get("cursor") or ["0"])[0])
    limit = int((qs.get("limit") or ["100"])[0])
    page = [e for e in envelopes if int(e["sequence_num"]) > after][:limit]
    has_more = (
        any(int(e["sequence_num"]) > int(page[-1]["sequence_num"]) for e in envelopes)
        if page
        else False
    )
    return {"data": page, "has_more": has_more}


def _terminal_status(store: AgentChatStore, session_id: str, turn_id: str) -> str | None:
    term = store.turn_terminal(session_id, turn_id)
    if term is None:
        return None
    return str((term.get("payload") or {}).get("status") or "")


@pytest.mark.asyncio
async def test_claude_cloud_survives_clean_shutdown_and_cold_reboot_with_traces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing Dodaios and rebooting keeps Claude Cloud alive and restores all missed traces."""
    auth = claude_cloud_stream.ClaudeCloudAuth(
        access_token="tok-cloud",  # noqa: S106
        org_uuid="org-cloud",
    )
    interrupts: list[str] = []

    async def _fake_interrupt(sid: str, _auth: Any) -> None:
        interrupts.append(sid)

    first_batch_done = asyncio.Event()
    cloud_envelopes: list[dict[str, Any]] = [
        {
            "sequence_num": "1",
            "created_at": "2026-12-08T10:00:00Z",
            "payload": {"type": "system", "subtype": "init", "model": "claude-opus-4-6"},
        },
        _assistant_env(
            2,
            "msg_1",
            [
                {"type": "thinking", "thinking": "Initial plan before shutdown"},
                {
                    "type": "tool_use",
                    "id": "tool_sub_1",
                    "name": "Agent",
                    "input": {"description": "Map SSH and cloud"},
                },
            ],
            ts="2026-12-08T10:00:05Z",
        ),
    ]
    cloud_status = {"worker_status": "running", "status": "active"}
    mode = {"phase": "live"}

    class _FakeResp:
        def __init__(
            self, status_code: int = 200, body: Any = None, sse: list[str] | None = None
        ) -> None:
            self.status_code = status_code
            self._body = body
            self._sse = sse or []

        def json(self) -> Any:
            return self._body

        async def __aenter__(self) -> _FakeResp:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def aiter_lines(self):
            for line in self._sse:
                yield line
            first_batch_done.set()
            # Keep SSE open until shutdown cancels the task cleanly.
            await asyncio.sleep(60)

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        def stream(self, method: str, url: str, headers: dict[str, str]) -> _FakeResp:
            del method, url, headers
            if mode["phase"] == "live":
                raw = "".join(
                    _ev_sse(e["payload"], int(e["sequence_num"]), str(e.get("created_at") or ""))
                    for e in cloud_envelopes
                )
                return _FakeResp(200, sse=raw.splitlines())
            return _FakeResp(200, sse=[])

        async def get(
            self, url: str, headers: dict[str, str], params: dict[str, Any] | None = None
        ) -> _FakeResp:
            del headers, params
            sliced = _slice_events_url(url, cloud_envelopes)
            if sliced is not None:
                return _FakeResp(200, body=sliced)
            return _FakeResp(200, body=cloud_status)

    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(claude_cloud_stream, "send_claude_cloud_interrupt", _fake_interrupt)
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: auth)
    monkeypatch.setattr(cloud_runner._rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(
        cloud_runner,
        "run_pty_for_url",
        lambda *a, **kw: asyncio.sleep(
            0, result=(0, "https://claude.ai/code/session_01CONTINUITY\n", "", False)
        ),
    )
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)
    monkeypatch.setattr(turn_host_client, "may_hold_turns", lambda: False)

    db_path = tmp_path / "agent_chat.db"
    store1 = AgentChatStore(db_path)
    svc1 = AgentChatService(store1, default_cwd=lambda *_: str(tmp_path))
    session = svc1.create_session(
        provider="claude-api",
        surface="agent",
        computer_id="cloud",
        cloud_repo="Dodaios/Dodaios",
    )
    try:
        turn_id = await svc1.send(session.session_id, "Refactor cloud continuity")
        await asyncio.wait_for(first_batch_done.wait(), timeout=5.0)
        # Wait briefly for seq=2 to flush into SQLite.
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            rec = store1.get_remote_turn(session.session_id, turn_id)
            if rec is not None and int(rec["state"].get("last_seq") or 0) >= 2:
                break
            await asyncio.sleep(0.02)
        rec = store1.get_remote_turn(session.session_id, turn_id)
        assert rec is not None and rec["kind"] == "claude_cloud"
        assert rec["state"]["last_seq"] == 2
        # Restart check must NOT treat this cloud turn as dying with the local process.
        assert session.session_id not in svc1.turns_a_restart_would_end()

        # App shuts down cleanly: turn detaches WITHOUT interrupting Claude Cloud!
        await svc1.cancel_all()
        assert interrupts == []
        assert store1.turn_terminal(session.session_id, turn_id) is None
        assert store1.get_remote_turn(session.session_id, turn_id) is not None
    finally:
        store1.close()

    # While PC is off: >100 cloud events occur (testing multi-page catch-up),
    # including a redacted thinking block, plain reasoning trace, tool result,
    # final assistant reply, usage, and cost.
    mode["phase"] = "reattach"
    for seq in range(3, 108):
        cloud_envelopes.append(
            {
                "sequence_num": str(seq),
                "created_at": "2026-12-08T10:01:00Z",
                "payload": {"type": "env_manager_log", "message": f"step {seq}"},
            }
        )
    cloud_envelopes.extend(
        [
            _user_tool_result_env(
                108, "tool_sub_1", "Mapped all SSH and cloud files", ts="2026-12-08T10:02:00Z"
            ),
            _assistant_env(
                109,
                "msg_2",
                [
                    {"type": "redacted_thinking", "data": "opaque"},
                    {
                        "type": "thinking",
                        "thinking": "Synthesizing cloud changes while PC was asleep",
                    },
                    {"type": "text", "text": "Cloud work completed while your PC was off."},
                ],
                ts="2026-12-08T10:02:09Z",
            ),
            _result_env(
                110, cost_usd=0.87, input_tokens=2400, output_tokens=510, ts="2026-12-08T10:02:10Z"
            ),
        ]
    )
    cloud_status["worker_status"] = "idle"

    # Cold reboot: brand-new store & service, no local turn_host!
    store2 = AgentChatStore(db_path)
    svc2 = AgentChatService(store2, default_cwd=lambda *_: str(tmp_path))
    try:
        await svc2.wait_reattached()
        await svc2.wait_turn(session.session_id)

        events = store2.list_events(session.session_id)
        finished = [e for e in events if e["kind"] == "turn_finished"]
        assert len(finished) == 1
        fin = finished[0]["payload"]
        assert fin["status"] == "done"
        assert fin["error"] is None
        assert fin["cost_usd"] == pytest.approx(0.87)
        assert fin["usage"].get("input_tokens") == 2400
        assert fin["usage"].get("output_tokens") == 510

        # No duplicate tool_call from seq 2; missed subagent result, reasoning and text arrived.
        tool_calls = [
            e
            for e in events
            if e["kind"] == "tool_call" and e["payload"]["call_id"] == "tool_sub_1"
        ]
        assert len(tool_calls) == 1
        tool_results = [
            e
            for e in events
            if e["kind"] == "tool_result" and e["payload"]["call_id"] == "tool_sub_1"
        ]
        assert len(tool_results) == 1
        assert "Mapped all SSH and cloud files" in tool_results[0]["payload"]["output"]

        reasonings = [e["payload"] for e in events if e["kind"] == "reasoning"]
        assert (
            sum(1 for r in reasonings if "Initial plan before shutdown" in r.get("text", "")) == 1
        )
        assert any(
            "Synthesizing cloud changes while PC was asleep" in r.get("text", "")
            for r in reasonings
        )
        # Redacted thinking also carries timestamp-derived duration_ms.
        assert any((r.get("duration_ms") or 0) >= 9000 for r in reasonings)

        texts = [e["payload"]["text"] for e in events if e["kind"] == "assistant_text"]
        assert texts == ["Cloud work completed while your PC was off."]
        # Remote tracking row cleaned up once real completion persisted.
        assert store2.get_remote_turn(session.session_id, turn_id) is None
    finally:
        await svc2.cancel_all()
        store2.close()


@pytest.mark.asyncio
async def test_claude_cloud_explicit_stop_does_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pressing Stop explicitly still interrupts Claude Cloud and marks the turn cancelled."""
    auth = claude_cloud_stream.ClaudeCloudAuth(access_token="tok", org_uuid="org")  # noqa: S106
    interrupts: list[str] = []
    started = asyncio.Event()

    async def _fake_interrupt(sid: str, _auth: Any) -> None:
        interrupts.append(sid)

    class _SlowResp:
        status_code = 200

        async def __aenter__(self) -> _SlowResp:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def aiter_lines(self):
            started.set()
            await asyncio.sleep(60)
            yield ""

    class _SlowClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _SlowClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        def stream(self, *_a: Any, **_kw: Any) -> _SlowResp:
            return _SlowResp()

    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", _SlowClient)
    monkeypatch.setattr(claude_cloud_stream, "send_claude_cloud_interrupt", _fake_interrupt)
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: auth)
    monkeypatch.setattr(cloud_runner._rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(
        cloud_runner,
        "run_pty_for_url",
        lambda *a, **kw: asyncio.sleep(
            0, result=(0, "https://claude.ai/code/session_01STOPME\n", "", False)
        ),
    )
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)

    store = AgentChatStore(tmp_path / "chat.db")
    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    session = svc.create_session(provider="claude-api", surface="agent", computer_id="cloud")
    try:
        turn_id = await svc.send(session.session_id, "Long task")
        await asyncio.wait_for(started.wait(), timeout=5.0)
        assert await svc.cancel(session.session_id) is True
        assert interrupts == ["session_01STOPME"]
        assert _terminal_status(store, session.session_id, turn_id) == "cancelled"
        assert store.get_remote_turn(session.session_id, turn_id) is None
    finally:
        await svc.cancel_all()
        store.close()


@pytest.mark.asyncio
async def test_claude_cloud_reattach_retries_offline_and_wakes_on_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When offline at boot, reattach backs off and wakes immediately when the thread opens."""
    auth = claude_cloud_stream.ClaudeCloudAuth(access_token="tok", org_uuid="org")  # noqa: S106
    first_fail = asyncio.Event()
    online = {"ok": False}

    envelopes = [
        _assistant_env(
            2,
            "m_off",
            [
                {"type": "thinking", "thinking": "Offline trace"},
                {"type": "text", "text": "Back online!"},
            ],
        ),
        _result_env(3),
    ]

    class _FakeResp:
        def __init__(self, body: Any) -> None:
            self.status_code = 200
            self._body = body

        def json(self) -> Any:
            return self._body

    class _FlakyClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FlakyClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(
            self, url: str, headers: dict[str, str], params: dict[str, Any] | None = None
        ) -> _FakeResp:
            del headers, params
            if not online["ok"]:
                first_fail.set()
                raise httpx.ConnectError("Network unreachable")
            sliced = _slice_events_url(url, envelopes)
            if sliced is not None:
                return _FakeResp(sliced)
            return _FakeResp({"worker_status": "idle", "status": "active"})

    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", _FlakyClient)
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: auth)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)

    db_path = tmp_path / "chat.db"
    store = AgentChatStore(db_path)
    session = store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
        computer_id="cloud",
    )
    store.keep_vendor_session(session, "session_01OFFLINE")
    store.append_event(session.session_id, make_event("turn_started", {"turn_id": "t_off"}))
    store.save_remote_turn(
        session.session_id,
        "t_off",
        "claude_cloud",
        {
            "runner": "claude-cli",
            "vendor_session": "session_01OFFLINE",
            "start_seq": 0,
            "last_seq": 0,
            "new_session": True,
            "started_at": time.time() - 30.0,
        },
    )

    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    try:
        await svc.wait_reattached()
        await asyncio.wait_for(first_fail.wait(), timeout=5.0)
        # Network comes back and user opens the thread -> immediate wake!
        online["ok"] = True
        assert await svc.ensure_remote_reattach(session.session_id) is True
        await asyncio.wait_for(svc.wait_turn(session.session_id), timeout=5.0)

        events = store.list_events(session.session_id)
        assert _terminal_status(store, session.session_id, "t_off") == "done"
        assert any(
            e["kind"] == "reasoning" and "Offline trace" in e["payload"]["text"] for e in events
        )
        assert any(
            e["kind"] == "assistant_text" and e["payload"]["text"] == "Back online!" for e in events
        )
    finally:
        await svc.cancel_all()
        store.close()


@pytest.mark.asyncio
async def test_legacy_app_restarted_claude_cloud_turn_recovers_on_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing Claude Cloud thread sealed with APP_RESTARTED reopens and recovers on open."""
    auth = claude_cloud_stream.ClaudeCloudAuth(access_token="tok", org_uuid="org")  # noqa: S106
    envelopes = [
        _assistant_env(
            1,
            "msg_old",
            [
                {
                    "type": "tool_use",
                    "id": "sub_1",
                    "name": "Agent",
                    "input": {"description": "Map cloud"},
                }
            ],
        ),
        _user_tool_result_env(2, "sub_1", "Subagent finished"),
        _assistant_env(
            3,
            "msg_new",
            [
                {"type": "thinking", "thinking": "Recovered cloud thought"},
                {"type": "text", "text": "Recovered final cloud answer"},
            ],
        ),
        _result_env(4, cost_usd=0.19),
    ]

    class _Resp:
        def __init__(self, body: Any) -> None:
            self.status_code = 200
            self._body = body

        def json(self) -> Any:
            return self._body

    class _Client:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(
            self, url: str, headers: dict[str, str], params: dict[str, Any] | None = None
        ) -> _Resp:
            del headers, params
            sliced = _slice_events_url(url, envelopes)
            if sliced is not None:
                return _Resp(sliced)
            return _Resp({"worker_status": "idle", "status": "active"})

    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(claude_cloud_stream, "load_claude_cloud_auth", lambda _env=None: auth)
    monkeypatch.setattr(
        claude_cloud_stream, "fetch_claude_cloud_status", lambda _sid, _env=None: ("idle", "")
    )
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: auth)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)

    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
        computer_id="cloud",
    )
    store.keep_vendor_session(session, "session_01LEGACY")
    store.append_event(session.session_id, make_event("user_message", {"text": "Check cloud"}))
    store.append_event(session.session_id, make_event("turn_started", {"turn_id": "t_legacy"}))
    store.append_event(
        session.session_id,
        make_event(
            "tool_call", {"turn_id": "t_legacy", "call_id": "sub_1", "name": "Agent", "input": {}}
        ),
    )
    store.append_event(
        session.session_id,
        make_event(
            "turn_finished",
            {
                "turn_id": "t_legacy",
                "status": "error",
                "duration_ms": 262_000,
                "usage": {},
                "error": turn_errors.APP_RESTARTED,
                "cost_usd": None,
            },
        ),
    )

    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    sub = svc.subscribe(session.session_id)
    try:
        assert await svc.ensure_remote_reattach(session.session_id) is True
        # Wait for background probe -> reopen -> resume -> finish.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if _terminal_status(store, session.session_id, "t_legacy") == "done":
                break
            await asyncio.sleep(0.02)
        await svc.wait_turn(session.session_id)

        live_kinds: list[str] = []
        while not sub.empty():
            live_kinds.append(sub.get_nowait()["kind"])
        assert "turn_resumed" in live_kinds

        events = store.list_events(session.session_id)
        finished = [e for e in events if e["kind"] == "turn_finished"]
        assert len(finished) == 1
        assert finished[0]["payload"]["status"] == "done"
        assert finished[0]["payload"]["error"] is None
        # Earlier tool_call was deduplicated (still 1, not 2).
        assert (
            sum(
                1 for e in events if e["kind"] == "tool_call" and e["payload"]["call_id"] == "sub_1"
            )
            == 1
        )
        assert any(
            e["kind"] == "reasoning" and "Recovered cloud thought" in e["payload"]["text"]
            for e in events
        )
        assert any(
            e["kind"] == "assistant_text" and e["payload"]["text"] == "Recovered final cloud answer"
            for e in events
        )
    finally:
        svc.unsubscribe(session.session_id, sub)
        await svc.cancel_all()
        store.close()


@pytest.mark.asyncio
async def test_codex_cloud_persists_reasoning_and_survives_cold_reboot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex Cloud persists reasoning traces, detaches cleanly, and reattaches after reboot."""
    # Verify rich WHAM reasoning extraction (thoughts, reasoning_recap, output_items reasoning).
    parsed = codex_cloud_wham.parse_wham_task_details(
        "task_trace_1",
        {
            "task": {"id": "task_trace_1", "title": "Audit"},
            "current_assistant_turn": {
                "id": "a_1",
                "turn_status": "completed",
                "output_items": [
                    {
                        "type": "reasoning",
                        "summary": [{"type": "summary_text", "text": "Inspecting auth flow"}],
                    },
                    {
                        "type": "message",
                        "content": [{"content_type": "text", "text": "Final Codex answer"}],
                    },
                    {"type": "output_diff", "diff": "+fixed line\n"},
                ],
                "worklog": {
                    "messages": [
                        {
                            "author": {"role": "assistant"},
                            "content": {
                                "thoughts": [
                                    {"summary": "Check store", "content": "Reviewing SQLite schema"}
                                ]
                            },
                        },
                        {
                            "author": {"role": "assistant"},
                            "content": {
                                "content_type": "reasoning_recap",
                                "content": "Thought for 14s",
                            },
                        },
                    ]
                },
            },
        },
        current_turn_only=True,
    )
    assert "Inspecting auth flow" in parsed.worklog_steps
    assert any("Check store" in s and "Reviewing SQLite schema" in s for s in parsed.worklog_steps)
    assert "Thought for 14s" in parsed.worklog_steps

    first_poll_done = asyncio.Event()
    phase = {"stage": "live"}

    def _fake_get_details(tid: str, **_kw: Any) -> codex_cloud_wham.CodexTaskDetails:
        if phase["stage"] == "live":
            first_poll_done.set()
            return codex_cloud_wham.CodexTaskDetails(
                task_id=tid,
                state="pending",
                turn_status="in_progress",
                title="Audit",
                assistant_messages=(),
                worklog_steps=("Inspecting auth flow",),
                diff="",
                error="",
                turn_id="a_1",
            )
        return parsed

    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
    monkeypatch.setattr(codex_cloud_wham, "get_wham_task_details", _fake_get_details)
    monkeypatch.setattr(
        cloud_runner,
        "submit_wham_turn",
        lambda _p, _t, env: codex_cloud_wham.WhamTurnReceipt("task_trace_1", "u_1"),
    )
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda *_a, **_kw: cloud_runner.CodexEnvResolution(
            env_id="env_1", label="Dodaios/Dodaios"
        ),
    )
    monkeypatch.setattr(cloud_runner, "codex_cloud_ws_enabled", lambda: False)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(codex_cloud_wham, "_POLL_INITIAL_S", 0.05)
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)
    monkeypatch.setattr(turn_host_client, "may_hold_turns", lambda: False)

    db_path = tmp_path / "codex.db"
    store1 = AgentChatStore(db_path)
    svc1 = AgentChatService(store1, default_cwd=lambda *_: str(tmp_path))
    session = svc1.create_session(
        provider="openai-codex",
        surface="agent",
        computer_id="cloud",
        cloud_repo="Dodaios/Dodaios",
        cloud_branch="main",
    )
    try:
        turn_id = await svc1.send(session.session_id, "Audit cloud")
        await asyncio.wait_for(first_poll_done.wait(), timeout=5.0)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if any(e["kind"] == "reasoning" for e in store1.list_events(session.session_id)):
                break
            await asyncio.sleep(0.02)
        assert any(
            e["kind"] == "reasoning" and "Inspecting auth flow" in e["payload"]["text"]
            for e in store1.list_events(session.session_id)
        )
        assert session.session_id not in svc1.turns_a_restart_would_end()

        # App closes cleanly -> detached, no "Stopped waiting locally", turn stays open.
        await svc1.cancel_all()
        assert store1.turn_terminal(session.session_id, turn_id) is None
        assert not any(
            e["kind"] == "assistant_text" for e in store1.list_events(session.session_id)
        )
    finally:
        store1.close()

    # Cloud finishes while PC is off, then PC boots fresh.
    phase["stage"] = "reattach"
    store2 = AgentChatStore(db_path)
    svc2 = AgentChatService(store2, default_cwd=lambda *_: str(tmp_path))
    try:
        await svc2.wait_reattached()
        await asyncio.wait_for(svc2.wait_turn(session.session_id), timeout=5.0)
        events = store2.list_events(session.session_id)
        assert _terminal_status(store2, session.session_id, turn_id) == "done"
        reasonings = [e["payload"] for e in events if e["kind"] == "reasoning"]
        assert any("Reviewing SQLite schema" in r["text"] for r in reasonings)
        assert all(r["message_id"] == f"codex-worklog-{turn_id}" for r in reasonings)
        answers = [e["payload"]["text"] for e in events if e["kind"] == "assistant_text"]
        assert len(answers) == 1
        assert "Final Codex answer" in answers[0]
        assert "+fixed line" in answers[0]
        assert store2.get_remote_turn(session.session_id, turn_id) is None
    finally:
        await svc2.cancel_all()
        store2.close()


@pytest.mark.asyncio
async def test_boot_schedule_turn_reattach_wakes_for_remote_turns_after_cold_reboot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a cold reboot without a local turn host, boot reattach wakes for DB remote turns."""
    from dodaios.ui.web import agent_chat_routes

    monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
    monkeypatch.setattr(turn_host_client, "may_hold_turns", lambda: False)
    monkeypatch.setattr(agent_chat_routes, "_REATTACH_DELAY_S", 0.0)

    db_path = tmp_path / "agent_chat.db"
    store = AgentChatStore(db_path)
    session = store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
        computer_id="cloud",
    )
    store.close()

    assert has_remote_turns_in_db(db_path) is False
    built: list[str] = []
    state = SimpleNamespace(
        agent_chat=None,
        agent_chat_db=db_path,
        agent_chat_factory=lambda: built.append("built") or "svc",
    )
    task = agent_chat_routes.schedule_turn_reattach(state)
    assert task is not None
    await task
    assert built == []

    # Now record a pending remote turn in SQLite and verify boot wakes the service.
    store = AgentChatStore(db_path)
    store.save_remote_turn(
        session.session_id, "t1", "claude_cloud", {"vendor_session": "session_1"}
    )
    store.close()
    assert has_remote_turns_in_db(db_path) is True

    task2 = agent_chat_routes.schedule_turn_reattach(state)
    assert task2 is not None
    await task2
    assert built == ["built"]


@pytest.mark.skipif(sys.platform == "win32", reason="detached SSH POSIX shell requires /bin/sh")
@pytest.mark.asyncio
async def test_detached_posix_ssh_turn_outlives_disconnect_and_replays_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Detached POSIX SSH worker survives detach, replays missed output, takes stdin, cleans up."""
    secrets: dict[str, str] = {}
    for mod in (identity, computer_service):
        if hasattr(mod, "get_secret"):
            monkeypatch.setattr(mod, "get_secret", lambda k, env_fallback=None: secrets.get(k))
        if hasattr(mod, "set_secret"):
            monkeypatch.setattr(mod, "set_secret", lambda k, v: secrets.__setitem__(k, v) or True)
        if hasattr(mod, "delete_secret"):
            monkeypatch.setattr(mod, "delete_secret", lambda k: secrets.pop(k, None) is not None)
    home = tmp_path / "remote-home"
    work = home / "workspace"
    bin_dir = home / ".local" / "bin"
    work.mkdir(parents=True)
    bin_dir.mkdir(parents=True)

    # Tiny fake coding CLI written in Python: emits NDJSON line 1, waits for a trigger file,
    # emits line 2 (while app is detached!), then reads one steered line from stdin and exits 0.
    trigger = home / "go_step2"
    fake_cli = bin_dir / "fakecli"
    fake_cli.write_text(
        f"""#!{sys.executable}
import json, pathlib, sys, time
init = sys.stdin.readline().strip()
print(json.dumps({{"step": 1, "init": init}}), flush=True)
print("diag-stderr-1", file=sys.stderr, flush=True)
trigger = pathlib.Path({str(trigger)!r})
for _ in range(200):
    if trigger.exists():
        break
    time.sleep(0.02)
print(json.dumps({{"step": 2, "while_away": True}}), flush=True)
steered = sys.stdin.readline().strip()
print(json.dumps({{"step": 3, "steered": steered}}), flush=True)
""",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)

    # Real POSIX shell execution behind FakeSshServer using `home` as $HOME.
    async def _run_real_sh(command: str, process: Any) -> bool:
        if PROBE_SCRIPT in command:
            return False
        if command.strip() == remote_os.DETECT_COMMAND:
            process.stdout.write("%OS% :OS\n")
            process.exit(0)
            return True
        if "printf 'home %s\\n'" in command:
            process.stdout.write(f"home {home}\nshell /bin/sh\nsystem Linux\nbash /bin/sh\n")
            process.exit(0)
            return True
        if "__JARVIS_PATH__" in command:
            process.stdout.write(f"__JARVIS_PATH__{bin_dir}:/usr/bin:/bin__JARVIS_PATH__\n")
            process.exit(0)
            return True
        env = {
            **os.environ,
            "HOME": str(home),
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        }
        proc = await asyncio.create_subprocess_exec(
            "/bin/sh",
            "-s",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        proc.stdin.write(command.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        async def _pipe(src: Any, dst: Any) -> None:
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            while True:
                chunk = await src.read(4096)
                if not chunk:
                    tail = decoder.decode(b"", final=True)
                    if tail:
                        with contextlib.suppress(OSError, asyncssh.Error):
                            dst.write(tail)
                    break
                text = decoder.decode(chunk)
                if text:
                    try:
                        dst.write(text)
                    except (OSError, asyncssh.Error):
                        break

        async def _run_and_wait() -> int:
            await asyncio.gather(
                _pipe(proc.stdout, process.stdout),
                _pipe(proc.stderr, process.stderr),
            )
            return await proc.wait()

        run_task = asyncio.create_task(_run_and_wait())
        closed_task = asyncio.create_task(process.wait_closed())
        rc = 0
        try:
            done, pending = await asyncio.wait(
                {run_task, closed_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await p
            if run_task in done:
                rc = run_task.result()
            else:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                return True
        except Exception:
            run_task.cancel()
            closed_task.cancel()
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            rc = 1
        with contextlib.suppress(OSError, asyncssh.Error):
            process.exit(rc)
        return True

    server = FakeSshServer(sftp_root=home)
    server.state.authorized.add(identity.public_key_line())
    server.state.handler = _run_real_sh
    await server.start()

    comp_path = tmp_path / "computers.json"
    monkeypatch.setattr("dodaios.computers.store.default_path", lambda: comp_path)
    comps = ComputerService(ComputerStore(comp_path))
    monkeypatch.setattr(computer_service, "_SERVICE", comps)
    remote_os._CACHE.clear()

    try:
        comp = await comps.add_server(name="LinuxVPS", host="127.0.0.1", port=server.port)
        acked: list[int] = []
        started = await remote_cli_detached.spawn_detached(
            comp.id,
            turn_id="turn_ssh_1",
            agent_id="a1",
            runner="claude-cli",
            binary="fakecli",
            argv=["fakecli"],
            local_cwd=str(tmp_path),
            env={},
            stdin_text='{"prompt":"hello"}\n',
            keep_stdin=True,
            meta={"runner": "claude-cli", "shape": "claude", "keep_stdin": True},
            remote_cwd_override=str(work),
            on_ack=acked.append,
        )
        assert started is not None
        proc1, state = started
        assert state["pid"] > 0

        # Read line 1, then trigger line 2 ACK by calling detach() (simulating app close).
        raw1 = await asyncio.wait_for(proc1.stdout.readline(), timeout=5.0)
        assert json.loads(raw1.decode()) == {"step": 1, "init": '{"prompt":"hello"}'}
        assert proc1.stdout.replaying is False
        proc1.detach()
        assert acked[-1] == 1
        state["acked_lines"] = acked[-1]

        # While the app is closed, remote CLI produces step 2.
        trigger.write_text("go", encoding="utf-8")
        await asyncio.sleep(0.15)

        # App restarts and reattaches!
        proc2 = remote_cli_detached.attach_detached(state)
        r1 = await asyncio.wait_for(proc2.stdout.readline(), timeout=5.0)
        assert json.loads(r1.decode())["step"] == 1
        assert proc2.stdout.replaying is True  # silently replayed to rebuild state!

        r2 = await asyncio.wait_for(proc2.stdout.readline(), timeout=5.0)
        assert json.loads(r2.decode()) == {"step": 2, "while_away": True}
        assert proc2.stdout.replaying is False  # new output produced while PC was off!

        # Steer over FIFO after reattach and close stdin cleanly.
        assert proc2.stdin is not None
        proc2.stdin.write(b'{"steer":"keep going"}\n')
        await proc2.stdin.drain()
        proc2.stdin.close()

        r3 = await asyncio.wait_for(proc2.stdout.readline(), timeout=5.0)
        assert json.loads(r3.decode()) == {"step": 3, "steered": '{"steer":"keep going"}'}
        rc = await asyncio.wait_for(proc2.wait(), timeout=5.0)
        assert rc == 0

        err_line = await asyncio.wait_for(proc2.stderr.readline(), timeout=2.0)
        assert b"diag-stderr-1" in err_line

        await proc2.cleanup()
        assert not (home / state["turn_dir"]).exists()
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_detached_ssh_returns_none_on_windows_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Windows SSH computers lack POSIX FIFO/setsid and fall back cleanly to remote_cli.spawn."""
    win_host = remote_os.RemoteHost(
        os="windows",
        default_shell="powershell",
        home="C:/Users/ada",
        bash="C:/Git/bin/bash.exe",
    )

    class _Ctx:
        async def __aenter__(self) -> Any:
            return SimpleNamespace(host_key="k1")

        async def __aexit__(self, *a: Any) -> None:
            return None

    fake_svc = SimpleNamespace(
        session=lambda _cid: _Ctx(),
        get=lambda _cid: SimpleNamespace(id="c1", name="WinBox"),
    )
    monkeypatch.setattr(computer_service, "get_service", lambda: fake_svc)

    async def _fake_remote_host(*_a: Any, **_kw: Any) -> remote_os.RemoteHost:
        return win_host

    monkeypatch.setattr(remote_os, "remote_host", _fake_remote_host)
    res = await remote_cli_detached.spawn_detached(
        "c1",
        turn_id="t_win",
        agent_id="a1",
        runner="claude-cli",
        binary="claude",
        argv=["claude"],
        local_cwd=str(tmp_path),
        env={},
        stdin_text="hi\n",
        keep_stdin=True,
        meta={},
    )
    assert res is None


@pytest.mark.asyncio
async def test_legacy_app_restarted_codex_cloud_turn_recovers_on_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing Codex Cloud thread sealed with APP_RESTARTED recovers its reasoning + answer."""
    completed = codex_cloud_wham.CodexTaskDetails(
        task_id="task_legacy_cdx",
        state="ready",
        turn_status="completed",
        title="Legacy Codex",
        assistant_messages=("Recovered Codex cloud result",),
        worklog_steps=("Inspecting legacy turn", "Verified cloud output"),
        diff="+recovered\n",
        error="",
        turn_id="a_legacy",
    )
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
    monkeypatch.setattr(
        codex_cloud_wham,
        "get_wham_task_details",
        lambda _tid, **_kw: completed,
    )
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)

    store = AgentChatStore(tmp_path / "legacy_codex.db")
    session = store.create_session(
        provider="openai-codex",
        model="",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
        computer_id="cloud",
    )
    store.keep_vendor_session(session, "task_legacy_cdx")
    store.append_event(session.session_id, make_event("user_message", {"text": "Check codex"}))
    store.append_event(session.session_id, make_event("turn_started", {"turn_id": "t_cdx_old"}))
    store.append_event(
        session.session_id,
        make_event(
            "turn_finished",
            {
                "turn_id": "t_cdx_old",
                "status": "error",
                "duration_ms": 91_000,
                "usage": {},
                "error": turn_errors.APP_RESTARTED,
                "cost_usd": None,
            },
        ),
    )

    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    sub = svc.subscribe(session.session_id)
    try:
        assert await svc.ensure_remote_reattach(session.session_id) is True
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if _terminal_status(store, session.session_id, "t_cdx_old") == "done":
                break
            await asyncio.sleep(0.02)
        await svc.wait_turn(session.session_id)

        live_kinds: list[str] = []
        while not sub.empty():
            live_kinds.append(sub.get_nowait()["kind"])
        assert "turn_resumed" in live_kinds

        events = store.list_events(session.session_id)
        finished = [e for e in events if e["kind"] == "turn_finished"]
        assert len(finished) == 1
        assert finished[0]["payload"]["status"] == "done"
        assert finished[0]["payload"]["error"] is None
        assert any(
            e["kind"] == "reasoning" and "Verified cloud output" in e["payload"]["text"]
            for e in events
        )
        assert any(
            e["kind"] == "assistant_text" and "Recovered Codex cloud result" in e["payload"]["text"]
            for e in events
        )
    finally:
        svc.unsubscribe(session.session_id, sub)
        await svc.cancel_all()
        store.close()


def test_cloud_sync_route_triggers_remote_reattach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/agent-chat/sessions/{id}/cloud/sync calls ensure_remote_reattach(force=True)."""
    from dodaios.ui.web.agent_chat_routes import router as agent_chat_router

    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)
    store = AgentChatStore(tmp_path / "route.db")
    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    session = svc.create_session(
        provider="claude-api",
        surface="agent",
        computer_id="cloud",
    )
    store.keep_vendor_session(session, "session_01SYNC")

    calls: list[tuple[str, bool]] = []

    async def _fake_ensure(sid: str, *, force: bool = False) -> bool:
        calls.append((sid, force))
        return True

    monkeypatch.setattr(svc, "ensure_remote_reattach", _fake_ensure)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)

    app = FastAPI()
    app.include_router(agent_chat_router)
    app.state.agent_chat = svc
    try:
        with TestClient(app) as client:
            resp = client.post(f"/api/agent-chat/sessions/{session.session_id}/cloud/sync")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "syncing": True, "running": False}
        assert calls == [(session.session_id, True)]
    finally:
        store.close()
