"""Native cloud recovery across desktop, handover service and cold starts."""

from __future__ import annotations

import asyncio
import json
import os

import pytest
from websockets.asyncio.server import serve

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import cloud_runner, codex_cloud_wham
from dodaios.agent_chat.runner_cli.codex_cloud_ws import CodexWsOutcome
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core import background_service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("completed", "done"),
        ("inProgress", "done"),
        ("interrupted", "cancelled"),
        ("failed", "error"),
        ("missing", "error"),
    ],
)
async def test_desktop_collects_only_original_turn(tmp_path, monkeypatch, status, expected):
    calls = []
    first = {"type": "agentMessage", "id": "first", "text": "Progress", "phase": "commentary"}
    final = {"type": "agentMessage", "id": "last", "text": "Finished"}

    async def server(ws):
        async for raw in ws:
            request = json.loads(raw)
            method = request["method"]
            calls.append(method)
            if "id" not in request:
                continue
            result = {}
            if method == "thread/start":
                result = {"thread": {"id": "thread-a"}}
            elif method == "turn/start":
                result = {"turn": {"id": "remote-a"}}
            elif method == "thread/resume":
                assert request["params"] == {"threadId": "thread-a"}
                turns = [{"id": "other", "status": "completed", "items": [final]}]
                if status != "missing":
                    items = [first, final] if status == "completed" else [first]
                    turns.append({"id": "remote-a", "status": status, "items": items})
                result = {"thread": {"id": "thread-a", "turns": turns}}
            await ws.send(json.dumps({"id": request["id"], "result": result}))
            if method == "turn/start":
                await ws.send(json.dumps({"method": "item/completed", "params": {"item": first}}))
            elif method == "thread/resume" and status == "inProgress":
                for tid in ("other", "remote-a"):
                    await ws.send(
                        json.dumps(
                            {
                                "method": "item/completed",
                                "params": {"turnId": tid, "item": final},
                            }
                        )
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "method": "turn/completed",
                                "params": {"turn": {"id": tid, "status": "completed"}},
                            }
                        )
                    )

    marker = {}
    monkeypatch.setattr(background_service, "read_marker", lambda: marker)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("fake", "acct"))
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda *a, **kw: cloud_runner.CodexEnvResolution(
            caas_only=True,
            caas_environments=({"id": "asenvcfg_1", "label": "org/repo"},),
        ),
    )
    db = tmp_path / "chat.db"

    def boot():
        return AgentChatService(AgentChatStore(db), default_cwd=lambda *_: str(tmp_path))

    async with serve(server, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "1")
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}/")
        svc = boot()
        try:
            sid = svc.create_session(
                provider="openai-codex",
                surface="agent",
                computer_id="cloud",
                cloud_repo="org/repo",
                cloud_branch="main",
            ).session_id
            sub = svc.subscribe(sid)
            tid = await svc.send(sid, "Audit")
            async with asyncio.timeout(8):
                while (await sub.get())["kind"] != "assistant_text":
                    continue
            svc.unsubscribe(sid, sub)
            record = svc.store.get_remote_turn(sid, tid)
            assert record["state"]["remote_turn_id"] == "remote-a"
            assert "fake" not in json.dumps(record)
        finally:
            await svc.cancel_all()
            svc.store.close()

        marker.update(pid=os.getpid(), persistent=False)
        background = boot()
        try:
            await background.wait_reattached()
            assert background.is_running(sid)
            assert "thread/resume" not in calls
        finally:
            await background.cancel_all()
            background.store.close()

        marker.clear()
        desktop = boot()
        try:
            await desktop.wait_reattached()
            await asyncio.wait_for(desktop.wait_turn(sid), timeout=5)
            events = desktop.store.list_events(sid)
            assert [e["payload"]["status"] for e in events if e["kind"] == "turn_finished"] == [
                expected
            ]
            assert desktop.store.get_remote_turn(sid, tid) is None
            answers = [e["payload"]["text"] for e in events if e["kind"] == "assistant_text"]
            assert answers == (["Progress", "Finished"] if expected == "done" else ["Progress"])
            assert sum(e["kind"] == "user_message" for e in events) == 1
            assert calls.count("thread/resume") == calls.count("turn/start") == 1
            assert "turn/interrupt" not in calls
        finally:
            await desktop.cancel_all()
            desktop.store.close()


@pytest.mark.asyncio
async def test_cold_boot_multiple_cloud_sessions_after_offline_start(tmp_path, monkeypatch):
    db = tmp_path / "cold.db"
    store = AgentChatStore(db)
    sessions = {}
    for i in range(12):
        sid = store.create_session(
            provider="openai-codex",
            model="",
            effort="",
            cwd=str(tmp_path),
            surface="agent",
            computer_id="cloud",
        ).session_id
        tid = f"local-{i}"
        sessions[sid] = tid
        store.append_event(sid, make_event("turn_started", {"turn_id": tid}))
        store.save_remote_turn(
            sid,
            tid,
            "codex_cloud",
            {
                "runner": "codex-cli",
                "transport": "websocket",
                "vendor_session": f"thread-{tid}",
                "remote_turn_id": f"remote-{tid}",
            },
        )
    store.close()
    attempts = []
    offline = asyncio.Event()

    async def attach(handle, *, prompt, resume, existing_turn, **kwargs):
        tid = sessions[handle.session.session_id]
        assert (prompt, resume, existing_turn) == ("", f"thread-{tid}", f"remote-{tid}")
        attempts.append(tid)
        if len(attempts) == 1:
            offline.set()
            return CodexWsOutcome(attempted=True, admitted=False, retryable=True)
        return CodexWsOutcome(attempted=True, admitted=True, thread_id=resume)

    monkeypatch.setattr(cloud_runner, "run_codex_cloud_ws_turn", attach)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("fake", "acct"))
    svc = AgentChatService(AgentChatStore(db))
    try:
        async with asyncio.timeout(10):
            await svc.wait_reattached()
            await offline.wait()
            await asyncio.gather(*(svc.wait_turn(sid) for sid in sessions))
        assert len(attempts) == 13
        assert set(attempts) == set(sessions.values())
        assert svc.store.list_remote_turns() == []
        for sid in sessions:
            events = svc.store.list_events(sid)
            assert [e["payload"]["status"] for e in events if e["kind"] == "turn_finished"] == [
                "done"
            ]
            assert not any(e["kind"] == "user_message" for e in events)
    finally:
        await svc.cancel_all()
        svc.store.close()
