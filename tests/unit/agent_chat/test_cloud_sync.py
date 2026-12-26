"""A provider client continues a finished chat while the desktop listens."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import cloud_sync
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import cloud_history as history
from dodaios.agent_chat.runner_cli.base import ACCOUNT_OVERRIDE
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore


def _user(key: str, text: str, **flags: Any) -> dict[str, Any]:
    return {"payload": {"type": "user", "uuid": key, "message": {"content": text}, **flags}}


def _chat(tmp_path: Path) -> tuple[AgentChatService, str]:
    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
        computer_id="cloud",
    )
    store.keep_vendor_session(session, "session_01HISTORY")
    sid = session.session_id
    store.append_event(sid, make_event("user_message", {"text": "start"}))
    store.append_event(sid, make_event("turn_started", {"turn_id": "original"}))
    store.append_event(sid, make_event("turn_finished", {"turn_id": "original", "status": "done"}))
    return AgentChatService(store, default_cwd=lambda *_: str(tmp_path)), sid


@pytest.mark.asyncio
async def test_open_finished_chat_follows_mobile_and_reopens_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    service, sid = _chat(tmp_path)
    items = [
        _user("a", "start"),
        _user("replay", "internal", isReplay=True),
        _user("b", "again"),
        {
            "payload": {
                "type": "assistant",
                "message": {"id": "m", "content": [{"type": "thinking", "thinking": "step"}]},
            }
        },
    ]

    async def read(runner: str, vendor: str, cursor: int) -> tuple[list[history.RemotePrompt], int]:
        assert runner == "claude-cli" and vendor == "session_01HISTORY"
        return history.session_prompts(items), len(items)

    monkeypatch.setattr(cloud_sync, "read_prompts", read)
    monkeypatch.setattr(cloud_sync, "_POLL_SECONDS", 0.05)
    q = service.subscribe(sid)
    try:
        await service.ensure_remote_reattach(sid)
        await service.ensure_remote_reattach(sid)
        first = [await asyncio.wait_for(q.get(), 5) for _ in range(3)]
        assert [e["kind"] for e in first] == ["user_message", "turn_started", "reasoning"]
        assert first[-1]["payload"]["text"] == "step"
        assert service.store.open_turns() == []
        items.extend(
            [
                {
                    "payload": {
                        "type": "assistant",
                        "message": {"id": "answer", "content": [{"type": "text", "text": "done"}]},
                    }
                },
                {"payload": {"type": "result"}},
                _user("c", "again"),
                {"payload": {"type": "result"}},
            ]
        )
        second = [await asyncio.wait_for(q.get(), 5) for _ in range(5)]
        assert [e["kind"] for e in second] == [
            "assistant_text",
            "turn_finished",
            "user_message",
            "turn_started",
            "turn_finished",
        ]
        assert second[2]["payload"]["turn_id"] != first[0]["payload"]["turn_id"]
    finally:
        service.unsubscribe(sid, q)
        await asyncio.wait_for(asyncio.gather(*service._remote_reattach_tasks), 5)
        service.store.close()
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        reopened = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
        await reopened.ensure_remote_reattach(sid, force=True)
        await asyncio.gather(*reopened._remote_reattach_tasks)
        assert [e["payload"]["text"] for e in store.list_events_of(sid, ("user_message",))] == [
            "start",
            "again",
            "again",
        ]
        assert store.last_seq(sid) == 11
    finally:
        store.close()


@pytest.mark.asyncio
async def test_account_changed_during_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, sid = _chat(tmp_path)
    store = service.store
    store.update_session(sid, account_id="original")

    async def changed(*args: Any) -> tuple[list[history.RemotePrompt], int]:
        assert ACCOUNT_OVERRIDE.get() == "original"
        store.update_session(sid, account_id="other")
        return [history.RemotePrompt("x", "private")], 1

    monkeypatch.setattr(cloud_sync, "read_prompts", changed)
    try:
        assert await cloud_sync.sync_once(service, store.get_session(sid), "claude-cli", 0) == 0
        assert store.last_seq(sid) == 3
    finally:
        store.close()


def test_task_active_path() -> None:
    def node(key: str, parent: str, role: str, **fields: Any) -> dict[str, Any]:
        return {"parent": parent, "turn": {"role": role, "id": key, **fields}}

    data = {
        "current_turn_id": "reply",
        "turn_mapping": {
            "user": node(
                "user",
                "",
                "user",
                input_items=[{"content": [{"content_type": "text", "text": "phone"}]}],
            ),
            "other": node("other", "user", "assistant", turn_status="failed"),
            "reply": node(
                "reply",
                "user",
                "assistant",
                turn_status="completed",
                output_items=[
                    {"type": "reasoning", "summary": [{"type": "summary_text", "text": "trace"}]},
                    {"type": "message", "content": [{"type": "output_text", "text": "answer"}]},
                ],
            ),
        },
    }
    (prompt,) = history.task_prompts(data)
    assert prompt.text == "phone" and prompt.status == "done"
    assert [e["payload"]["text"] for e in prompt.events] == ["trace", "answer"]


@pytest.mark.asyncio
async def test_durable_thread_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from websockets.asyncio.server import serve

    methods = []

    async def server(socket: Any) -> None:
        async for message in socket:
            req = json.loads(message)
            methods.append(req["method"])
            if "id" not in req:
                continue
            thread = {
                "id": "thread",
                "turns": [
                    {
                        "id": "mobile",
                        "status": "completed",
                        "items": [
                            {"type": "userMessage", "content": [{"type": "text", "text": "ask"}]},
                            {"type": "reasoning", "summary": ["trace"], "id": "r"},
                            {"type": "agentMessage", "text": "answer", "id": "a"},
                        ],
                    }
                ],
            }
            await socket.send(json.dumps({"id": req["id"], "result": {"thread": thread}}))

    async with serve(server, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        monkeypatch.delenv("DODAIOS_CODEX_CLOUD_WS_URL", raising=False)
        monkeypatch.setenv("JARVIS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}")
        (prompt,) = await history._read_thread("thread", "test", "")
    assert methods == ["initialize", "initialized", "thread/read"]
    assert prompt.text == "ask" and prompt.status == "done"
    assert [e["payload"]["text"] for e in prompt.events] == ["trace", "answer"]
