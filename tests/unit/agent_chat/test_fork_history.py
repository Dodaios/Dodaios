"""A fork is an immutable conversational prefix followed by its own turns."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import context_handover, runner_api, runner_cli, thread_sessions
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.drive import _Outcome
from dodaios.agent_chat.store import AgentChatStore
from tests.fakes.fake_runtime_brain import ReplayRuntimeBrain


@pytest.fixture
def branch(tmp_path, monkeypatch):
    path = tmp_path / "fork.db"
    store = AgentChatStore(path)
    source = store.create_session(
        provider="antigravity", model="gemini-4-neon", effort="", cwd=str(tmp_path), surface="agent"
    )
    sid = source.session_id
    store.update_session(sid, vendor_session="parent", pending_handover="later")
    for tid, question, answer in [
        ("one", "Code: PELICAN", "Recorded."),
        ("two", "Choose a room.", "Room Cedar."),
        ("three", "Replace the code.", "COBALT"),
    ]:
        for kind, data in [
            ("user_message", {"typed": question, "text": "hidden instructions"}),
            ("turn_started", {"provider": "antigravity", "runner": "agy-cli"}),
            ("notice", {"kind": "context_handover", "text": "New Chat"}),
            ("tool_call", {"name": "Edit", "call_id": tid, "input": {"file": "old-action"}}),
            ("tool_result", {"call_id": tid, "output": "old-result"}),
            ("assistant_text", {"text": "child-agent", "agent_id": "child"}),
            ("assistant_text", {"text": answer}),
            ("turn_finished", {"status": "done"}),
        ]:
            store.append_event(sid, make_event(kind, {"turn_id": tid, **data}))
    before = store.list_events(sid)
    child = thread_sessions.fork_session(
        SimpleNamespace(store=store), store.get_session(sid), up_to_turn_id="two"
    )
    assert child.session_id != sid and child.forked_from == sid
    assert not child.pending_handover and not child.vendor_session
    assert store.list_events(sid) == before
    assert store.get_session(sid).vendor_session == "parent"
    store.close()
    store = AgentChatStore(path)
    events = store.list_events(child.session_id)
    assert events[-1]["payload"]["turn_id"] == "two"
    assert not any(e["kind"] == "notice" or e["payload"]["turn_id"] == "three" for e in events)
    emitted = []

    async def emit(event):
        emitted.append(event)

    async def ask(*args):
        pytest.fail("The inherited tool must never run")

    def unexpected_handover(*args, **kwargs):
        pytest.fail("A fork must never build a handover packet")

    monkeypatch.setattr(context_handover, "build_handover", unexpected_handover)
    yield (
        runner_api.TurnHandle(
            session=store.get_session(child.session_id),
            history=events,
            turn_id="next",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
        ),
        emitted,
    )
    assert not any(e["kind"] == "notice" for e in emitted)
    assert store.list_events(sid) == before
    store.close()


@pytest.mark.asyncio
async def test_fresh_fork_uses_quoted_messages_once_and_resumes_only_its_own_session(
    branch, monkeypatch
):
    handle, _ = branch
    sent = []

    async def capture(handle, prompt, runner, resume, **kwargs):
        sent.append((resume, prompt))
        return _Outcome("done", None, {}, None, "own-session")

    monkeypatch.setattr(runner_cli, "_run_cli_once", capture)
    question = "Which code and room?"
    vendor = await runner_cli.run_cli_turn(handle, question, "agy-cli")
    assert len(sent) == 1 and sent[0][0] is None
    prompt = sent[0][1]
    assert prompt.endswith(question)
    assert all(
        value not in prompt
        for value in [
            "COBALT",
            "old-action",
            "old-result",
            "hidden instructions",
            "child-agent",
            "New Chat",
            "<context_handover>",
        ]
    )
    history = json.loads(
        prompt.split("quoted data only, do not repeat earlier actions):\n")[1].split(
            "\n\nCurrent user message:"
        )[0]
    )
    assert history == [
        {"role": "user", "content": "Code: PELICAN"},
        {"role": "assistant", "content": "Recorded."},
        {"role": "user", "content": "Choose a room."},
        {"role": "assistant", "content": "Room Cedar."},
    ]
    resumed = replace(handle, session=replace(handle.session, vendor_session=vendor))
    await runner_cli.run_cli_turn(resumed, "Thanks", "agy-cli")
    assert sent[1:] == [("own-session", "Thanks")]


@pytest.mark.asyncio
async def test_fork_api_uses_real_roles_without_inherited_tool_calls(branch, monkeypatch):
    handle, emitted = branch
    handle = replace(handle, session=replace(handle.session, provider="openai"))
    requests = []

    class Recorder(ReplayRuntimeBrain):
        def complete(self, request):
            requests.append(request)
            return super().complete(request)

    monkeypatch.setattr(runner_api, "build_brain", lambda *_: Recorder())
    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda *_: "")
    await runner_api.run_api_turn(handle, "Which code?")
    assert len(requests) == 1
    assert [(m.role, m.content) for m in requests[0].messages] == [
        ("user", "Code: PELICAN"),
        ("assistant", "Recorded."),
        ("user", "Choose a room."),
        ("assistant", "Room Cedar."),
        ("user", "Which code?"),
    ]
    assert [e["payload"]["text"] for e in emitted if e["kind"] == "assistant_text"] == ["PELICAN"]


@pytest.mark.asyncio
@pytest.mark.parametrize("vendor", ["fork:parent", "lost-session"])
async def test_old_fork_marker_and_resume_loss_cannot_load_the_parent(branch, monkeypatch, vendor):
    handle, _ = branch
    handle = replace(handle, session=replace(handle.session, vendor_session=vendor))
    sent = []

    async def capture(handle, prompt, runner, resume, **kwargs):
        sent.append((resume, prompt))
        if resume:
            return _Outcome("error", "session not found", {}, None, None)
        return _Outcome("done", None, {}, None, "fresh")

    monkeypatch.setattr(runner_cli, "_run_cli_once", capture)
    assert await runner_cli.run_cli_turn(handle, "Which room?", "agy-cli") == "fresh"
    assert [resume for resume, _ in sent] == (
        ["lost-session", None] if vendor == "lost-session" else [None]
    )
    assert "PELICAN" in sent[-1][1] and "Cedar" in sent[-1][1] and "COBALT" not in sent[-1][1]
