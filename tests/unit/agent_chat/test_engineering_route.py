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
        {"approved_plan": True},
        {"routine_run": True},
        {"incoming": object()},
        {"background_result": True},
    ],
)
async def test_wrappers_and_automation_are_not_new_requests(extra, briefs_on, monkeypatch):
    from types import SimpleNamespace

    from dodaios.agent_chat.service_parts.send import SendMixin

    data = dict(
        session=SimpleNamespace(
            surface="agent", model="selected", effort="", computer_id="", cwd=""
        ),
        selected_runner="codex-cli",
        direct_user=True,
        author=None,
        incoming=None,
        control_owned=False,
        native_goal=False,
        approved_plan=False,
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


async def test_research_question_uses_existing_card_and_answer_bypasses_the_writer(
    tmp_path, scripted, briefs_on, monkeypatch
):
    from types import SimpleNamespace

    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.briefs import settings
    from tests.unit.agent_chat.test_agent_chat_service import _drain
    from tests.unit.agent_chat.test_turn_prompts import _reply_with_block

    settings.configure(SimpleNamespace(briefs=SimpleNamespace(direct_mode="research")))
    question = "Which account may incur the SMS costs?"
    payload = {
        "questions": [
            {
                "question": question,
                "options": [{"label": "Use the test account"}, {"label": "Stay in simulation"}],
            }
        ]
    }
    selected = []

    def choose(**kwargs):
        selected.append("writer")
        return ScriptedBrain()

    monkeypatch.setattr(writer, "direct_writer", choose)
    scripted.script = [
        [
            BrainDelta(
                tool_call={
                    "name": "ask_clarification",
                    "input": {"questions": [{"question": question}]},
                }
            )
        ],
        [BrainDelta(content=_reply_with_block(payload), finish_reason="stop")],
        [BrainDelta(content="Staying in simulation.", finish_reason="stop")],
    ]
    store = AgentChatStore(":memory:")
    service = AgentChatService(store)
    session = service.create_session(provider="fakeprov", cwd=str(tmp_path))
    sid = session.session_id
    queue = service.subscribe(sid)
    try:
        prompt = "Add SMS reminders. I have not selected the account yet."
        await service.send(sid, prompt)
        card = (await _drain(queue, "question_required"))[-1]["payload"]
        assert card["deferred"] and card["questions"][0]["question"] == question
        assert await service.answer_turn_question(sid, card["question_id"], option_index=1)
        await service.wait_turn(sid)
        assert not await service.answer_turn_question(sid, card["question_id"], option_index=0)
        assert selected == ["writer"]
        research, first, resumed = scripted.seen
        assert "lookup_references" in {schema["name"] for schema in research.tools}
        assert first.messages[-1].content.count(prompt) == 1
        assert question in first.messages[-1].content
        assert "Stay in simulation" in resumed.messages[-1].content
        assert engineering.MARK not in resumed.messages[-1].content
    finally:
        await service.cancel_all()
        store.close()


async def test_cancelling_a_pending_writer_releases_admission_without_sending(
    tmp_path, scripted, briefs_on, monkeypatch
):
    import asyncio

    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore

    started = asyncio.Event()
    cancelled = asyncio.Event()

    class WaitingWriter:
        async def complete(self, request):
            started.set()
            try:
                await asyncio.Event().wait()
                yield BrainDelta(content="unreachable")
            finally:
                cancelled.set()

    monkeypatch.setattr(writer, "direct_writer", lambda **kwargs: WaitingWriter())
    store = AgentChatStore(":memory:")
    service = AgentChatService(store)
    sid = service.create_session(provider="fakeprov", cwd=str(tmp_path)).session_id
    try:
        pending = asyncio.create_task(service.send(sid, "Build an offline mobile editor"))
        await asyncio.wait_for(started.wait(), 5)
        assert await service.cancel(sid)
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert cancelled.is_set() and not scripted.seen
        assert not any(e["kind"] == "user_message" for e in store.list_events(sid))
        await service.send(sid, "Fix the typo.")
        await service.wait_turn(sid)
        assert len(scripted.seen) == 1
        assert scripted.seen[0].messages[-1].content == "Fix the typo."
    finally:
        await service.cancel_all()
        store.close()
