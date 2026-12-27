"""Recovery of bounded terminal output without adding transient events to history."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes.files import _send_snapshot


class _Socket:
    def __init__(self) -> None:
        self.query_params = {"pages": "1"}
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


def packet(kind: str, **fields: Any) -> dict[str, Any]:
    return make_event(kind, {"turn_id": "t", "call_id": "c", **fields})


def opened(store: AgentChatStore) -> str:
    session = store.create_session(provider="fake", model="m", effort="", cwd="", surface="agent")
    sid = session.session_id
    store.append_event(sid, packet("turn_started"))
    store.append_event(sid, packet("tool_call", name="Shell"))
    return sid


async def test_live_reload_and_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "chat.db"
    store = AgentChatStore(db)
    svc = AgentChatService(store)
    sid = opened(store)
    other = opened(store)
    q = svc.subscribe(sid)
    before = store._conn.total_changes
    try:
        for i in range(20):
            await svc._emit(
                sid,
                packet(
                    "tool_output",
                    output="x" * 8000 + f" tail {i}",
                    stderr="password=private",
                    cwd="https://a:b@host",
                    progress=i,
                    raw="untrusted",
                ),
            )
        assert q.qsize() == 20
        assert store.last_seq(sid) == 2
        assert not store.tool_previews(other)
        assert store._conn.total_changes - before < 20
        assert "tail 19" in store.tool_previews(sid)[0]["payload"]["output"]
    finally:
        store.close()
    store = AgentChatStore(db)
    # Simulate the turn host retaining its process across the restart.
    monkeypatch.setattr(AgentChatService, "_seal_orphaned_turns", lambda self: None)
    svc = AgentChatService(store)
    monkeypatch.setattr(svc, "reports_running", lambda _: True)
    try:
        for cursor in (0, 2):
            ws = _Socket()
            assert await _send_snapshot(ws, svc, store.get_session(sid), cursor) == 2
            assert ws.frames[-2]["type"] == "snapshot"
            frame = ws.frames[-1]["event"]
            assert frame["kind"] == "tool_output" and frame["seq"] == 0
            preview = frame["payload"]
            assert preview["truncated"] and len(preview["output"]) <= 4096
            assert preview["output"].endswith("tail 19")
            assert preview["progress"] == 19
            assert not any(word in str(preview) for word in ("private", "a:b@", "untrusted"))
        monkeypatch.setattr(svc, "reports_running", lambda _: False)
        ws = _Socket()
        await _send_snapshot(ws, svc, store.get_session(sid), 2)
        assert ws.frames[-1]["type"] == "snapshot"
    finally:
        store.close()


@pytest.mark.parametrize("kind", ["tool_result", "turn_finished", "conversation_cleared", "delete"])
def test_finish_drops_preview_and_rejects_late_packets(kind: str) -> None:
    store = AgentChatStore()
    try:
        sid = opened(store)
        assert store.save_tool_preview(sid, packet("tool_output", output="start"))
        assert not store.save_tool_preview(sid, packet("tool_output", agent_id="other"))
        if kind == "delete":
            assert store.delete_session(sid)
        else:
            store.append_event(sid, packet(kind))
        assert not store.tool_previews(sid)
        assert not store.save_tool_preview(sid, packet("tool_output", output="late"))
    finally:
        store.close()


def test_orphan_is_closed_on_restart(tmp_path: Path) -> None:
    db = tmp_path / "chat.db"
    store = AgentChatStore(db)
    sid = opened(store)
    assert store.save_tool_preview(sid, packet("tool_output", output="started"))
    store.close()
    store = AgentChatStore(db)
    try:
        AgentChatService(store)
        assert store.turn_terminal(sid, "t") is not None
        assert store.tool_previews(sid) == []
    finally:
        store.close()


def test_bound_and_scoped_tool_ids() -> None:
    store = AgentChatStore()
    try:
        sid = opened(store)
        for i in range(150):
            store.append_event(sid, packet("tool_call", agent_id=str(i), name="RunCommand"))
            event = packet("tool_output", agent_id=str(i), output=f"Task {i}")
            assert store.save_tool_preview(sid, event)
            assert not store.save_tool_preview(sid, {**event, "ts_ms": 1})
        assert len(store.tool_previews(sid)) == 128
        store.append_event(sid, packet("tool_result", agent_id="149"))
        assert len(store.tool_previews(sid)) == 127
        store.append_event(sid, packet("turn_finished"))
        assert store.tool_previews(sid) == []
    finally:
        store.close()
