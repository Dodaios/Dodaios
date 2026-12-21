"""A real HTTP message through admission, history, API streaming and continuation."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from dodaios.agentic_ide import writer
from dodaios.briefs import engineering
from dodaios.core.protocols import BrainDelta
from tests.unit.agent_chat.test_agent_chat_service import ScriptedBrain, _app
from tests.unit.agent_chat.test_agent_chat_service import scripted as scripted_fixture

scripted = scripted_fixture


def test_engineering_turn_reaches_the_api_once(
    tmp_path, approved_chat_folder, scripted, briefs_on, monkeypatch
):
    prompt = "Keep the last three sensor readings for each buoy across a restart. No cloud."
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="buoys"\nversion="1.0"\ndependencies=["duckdb==1.3.2"]\n',
        encoding="utf-8",
    )
    note = {
        "basis": "last three sensor readings",
        "approach": "Order per buoy by sample sequence to survive late delivery.",
        "check": "Restart after four samples and verify only sequences 2, 3 and 4 remain.",
    }
    data = json.dumps({"engineering": [note]})
    scripted.script = [
        [BrainDelta(content=data[:22]), BrainDelta(content=data[22:])],
        [BrainDelta(content="Done.")],
        [BrainDelta(content="Updated.")],
    ]
    monkeypatch.setattr(writer, "direct_writer", lambda **kw: ScriptedBrain())
    with TestClient(_app(tmp_path)) as client:
        base = "/api/agent-chat/sessions"
        session = client.post(base, json={
            "provider": "fakeprov", "model": "m", "effort": "high", "permission_mode": "ask",
        }).json()
        url = f"{base}/{session['session_id']}"
        with client.websocket_connect(url + "/ws") as socket:
            assert socket.receive_json()["type"] == "snapshot"
            for text in (prompt, "Change this button to blue"):
                body = {"text": text}
                if text == prompt:
                    body["reply_to"] = {"text": "PRIVATE quoted context", "author": "assistant"}
                sent = client.post(url + "/messages", json=body)
                assert sent.status_code == 202, sent.text
                while True:
                    frame = socket.receive_json()
                    if frame.get("event", {}).get("kind") == "turn_finished":
                        assert frame["event"]["payload"]["status"] == "done"
                        break
        detail = client.get(url).json()
    for key in ("provider", "model", "effort", "account_id", "permission_mode"):
        assert detail["session"].get(key) == session.get(key)
    events = [e["payload"] for e in detail["events"] if e["kind"] == "user_message"]
    assert events[0]["typed"] == prompt
    delivered = events[0]["text"]
    assert delivered.count(prompt) == delivered.count(engineering.MARK) == 1
    assert note["approach"] in delivered and note["check"] in delivered
    assert events[1]["text"] == "Change this button to blue"
    translation, first, second = scripted.seen
    assert not translation.tools
    assert "pyproject.toml" in translation.messages[0].content
    assert "PRIVATE quoted context" not in translation.messages[0].content
    assert delivered.count("PRIVATE quoted context") == 1
    assert first.messages[-1].content == delivered
    assert second.messages[-1].content == events[1]["text"]
    assert sum(m.content == delivered for m in second.messages) == 1


@pytest.mark.parametrize("extra", [
    {"author": {"name": "Sender", "agent_id": "sender"}},
    {"direct_user": False}, {"control_owned": True}, {"native_goal": True},
    {"routine_run": True},
    {"incoming": object()}, {"background_result": True},
])
async def test_wrappers_and_automation_are_not_new_requests(extra, briefs_on, monkeypatch):
    from types import SimpleNamespace

    from dodaios.agent_chat.service_parts.send import SendMixin

    data = dict(
        session=SimpleNamespace(surface="agent"), direct_user=True, author=None, incoming=None,
        control_owned=False, native_goal=False, display_text=None, routine_run=False,
        background_result=False, text="Build a multiplayer game", prompt="already composed",
    )
    data.update(extra)
    st = SimpleNamespace(**data)
    monkeypatch.setattr(engineering, "translate", lambda *args: pytest.fail("translated twice"))
    await SendMixin._send_engineering_notes(None, st)
    assert st.prompt == "already composed"
