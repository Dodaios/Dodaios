"""The node card is the deliverable. Inspection frames belong to the model."""

from __future__ import annotations

import base64
import json

import pytest

from dodaios.agent_chat.media import is_node_inspection, node_inspection_log
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore


@pytest.mark.parametrize(
    ("name", "wrapped"),
    [("node", True), ("mcp__dodaios__node", False), ("clip", True)],
)
async def test_node_checks_stay_out_of_chat_and_archive(tmp_path, monkeypatch, name, wrapped):
    root = tmp_path / "archive"
    monkeypatch.setenv("JARVIS_ISOLATION_ROOT", str(root))
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        session = store.create_session(provider="test", model="", effort="", cwd=str(tmp_path))
        sid = session.session_id
        service = AgentChatService(store)
        queue = service.subscribe(sid)
        call = {"turn_id": "t", "call_id": "check"}
        args = {"operation": "look", "node": "a"}
        payload = {**call, "name": name, "input": {"arguments": args} if wrapped else args}
        await service._emit(sid, {"kind": "tool_call", "ts_ms": 1, "payload": payload})
        image = base64.b64encode(b"internal screenshot").decode()
        blocks = [
            {"type": "text", "text": "Check the labels."},
            {"type": "image", "mimeType": "image/jpeg", "data": image},
        ]
        output = json.dumps({"content": blocks} if wrapped else blocks)
        result = {"kind": "tool_result", "ts_ms": 2, "payload": {**call, "output": output}}
        await service._emit(sid, result)
        stored = store.list_events(sid)
        assert [e["kind"] for e in stored] == ["tool_call", "tool_result"]
        assert [queue.get_nowait(), queue.get_nowait()] == stored
        assert queue.empty()
        assert "Check the labels." in stored[1]["payload"]["output"]
        assert image not in json.dumps(stored)
        assert not list(root.rglob("chat-media-*"))
        assert result["payload"]["output"] == output
    finally:
        store.close()


def test_inspections_do_not_affect_exports_or_other_tools():
    assert not is_node_inspection("clip", {"operation": "export"})
    assert not is_node_inspection("node", {"operation": "create"})
    assert not is_node_inspection("other", {"operation": "look"})
    assert not is_node_inspection("node", None)
    for output in ("[error] Could not draw", '{"error":"failed"}', "No page"):
        event = {"payload": {"output": output}}
        assert node_inspection_log(event) == event
