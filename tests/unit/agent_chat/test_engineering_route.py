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
from tests.unit.agent_chat.test_devin_cli import _signed_in as acp_fixture  # noqa: F401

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
        session = client.post(
            base,
            json={
                "provider": "fakeprov",
                "model": "m",
                "effort": "high",
                "permission_mode": "ask",
            },
        ).json()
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


@pytest.mark.parametrize(
    "extra",
    [
        {"author": {"name": "Sender", "agent_id": "sender"}},
        {"direct_user": False},
        {"control_owned": True},
        {"native_goal": True},
        {"routine_run": True},
        {"incoming": object()},
        {"background_result": True},
    ],
)
async def test_wrappers_and_automation_are_not_new_requests(extra, briefs_on, monkeypatch):
    from types import SimpleNamespace

    from dodaios.agent_chat.service_parts.send import SendMixin

    data = dict(
        session=SimpleNamespace(surface="agent"),
        direct_user=True,
        author=None,
        incoming=None,
        control_owned=False,
        native_goal=False,
        display_text=None,
        routine_run=False,
        background_result=False,
        text="Build a multiplayer game",
        prompt="already composed",
    )
    data.update(extra)
    st = SimpleNamespace(**data)
    monkeypatch.setattr(engineering, "translate", lambda *args: pytest.fail("translated twice"))
    await SendMixin._send_engineering_notes(None, st)
    assert st.prompt == "already composed"


@pytest.mark.usefixtures("approved_chat_folder", "briefs_on")
def test_http_to_real_acp_process_preserves_the_order_once_across_resume(tmp_path, monkeypatch):
    """The application runs a real protocol process with no live model or credentials."""
    prompt = "Allow several people to edit a document together. Keep the existing format."
    follow_up = "Make this button blue"
    monkeypatch.setattr(writer, "direct_writer", lambda **kwargs: None)
    with TestClient(_app(tmp_path)) as client:
        base = "/api/agent-chat/sessions"
        created = client.post(base, json={"provider": "devin", "permission_mode": "accept-edits"})
        assert created.status_code == 201, created.text
        url = f"{base}/{created.json()['session_id']}"
        with client.websocket_connect(url + "/ws") as socket:
            assert socket.receive_json()["type"] == "snapshot"
            for text in (prompt, follow_up):
                response = client.post(url + "/messages", json={"text": text})
                assert response.status_code == 202, response.text
                while True:
                    event = socket.receive_json().get("event", {})
                    if event.get("kind") == "turn_finished":
                        assert event["payload"]["status"] == "done", event
                        break
        detail = client.get(url).json()
    messages = [e["payload"] for e in detail["events"] if e["kind"] == "user_message"]
    assert messages[0]["typed"] == prompt
    frames = [
        json.loads(row) for row in (tmp_path / "frames.jsonl").read_text("utf-8").splitlines()
    ]
    assert sum(frame.get("method") == "session/load" for frame in frames) == 1
    turns = [f["params"]["prompt"] for f in frames if f.get("method") == "session/prompt"]
    assert len(turns) == 2
    first, second = ["\n".join(b.get("text", "") for b in content) for content in turns]
    assert first.count(messages[0]["text"]) == 1
    assert first.count(prompt) == first.count(engineering.MARK) == 1
    assert "CRDT" in first
    assert second.count(follow_up) == 1 and engineering.MARK not in second
