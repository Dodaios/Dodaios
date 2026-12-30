"""Voice hangup continuity: spawned work, in-flight tools, and open tasks continue in chat."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import (
    delegation_wait,
    parked_work,
    send_queue,
    voice_continuation,
)
from dodaios.agent_chat import service as service_mod
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.parked_work import BACKGROUND_ORIGIN
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.voice_continuation import detect_unfinished_spoken_task
from dodaios.agent_chat.voice_mirror import VoiceChatMirror
from dodaios.core import call_reports, voice_handoff
from dodaios.core.bus import EventBus
from dodaios.core.delegated_work import DelegatedWork, register_delegated_work
from dodaios.core.delegation import result_announcement
from dodaios.core.events import (
    VoiceSessionEnded,
    VoiceSessionStarted,
    VoiceTranscriptUpdated,
    VoiceTurnCompleted,
    VoiceTurnStarted,
)
from dodaios.core.voice_handoff import InflightVoiceWork, ToolExecutionRecord
from dodaios.core.voice_tool_context import voice_tool_scope
from dodaios.live.native import NativeLiveVoiceSession
from dodaios.live.session import LiveVoiceSession
from dodaios.live.tasks import BackgroundTask
from dodaios.sessions.recorder import SessionRecorder
from dodaios.sessions.store import SessionStore
from dodaios.speech.google_call_captions import CallCaptions
from dodaios.speech.google_voice_tools import GoogleVoiceTools


async def _until(predicate, limit_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.005)


class ChatHarness:
    """Real AgentChatService + VoiceChatMirror with a scripted chat runner."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        voice_handoff._reset_for_tests()
        monkeypatch.setattr(delegation_wait, "POLL_SECONDS", 0.005)
        monkeypatch.setattr(parked_work, "_POLL_S", 0.005)
        monkeypatch.setattr(send_queue, "_POLL_S", 0.005)
        monkeypatch.setattr(voice_continuation, "_POLL_S", 0.005)
        self.store = AgentChatStore(tmp_path / "chat.db")
        self.svc = AgentChatService(self.store)
        self.chat_id = self.store.create_session(
            provider="openai", model="m", effort="low", surface="jarvis", cwd=str(tmp_path)
        ).session_id
        self.svc.bind_voice_chat(self.chat_id)
        self.bus = EventBus()
        self.sessions = SessionStore(tmp_path / "sessions.db")
        self.sessions.open()
        SessionRecorder(self.sessions).attach(self.bus)
        self.mirror = VoiceChatMirror(lambda: self.svc, self.sessions)
        self.mirror.attach(self.bus)
        self.prompts: list[tuple[str, str]] = []
        monkeypatch.setattr(service_mod, "run_brain_turn", self._model)
        monkeypatch.setattr(service_mod, "resolve_runner", lambda *a, **kw: "brain")

    async def _model(self, handle: Any, prompt: str, *args: Any, **kwargs: Any) -> None:
        self.prompts.append((handle.turn_id, prompt))
        await handle.emit(
            make_event(
                "assistant_text",
                {"turn_id": handle.turn_id, "text": "Continued and completed in chat."},
            )
        )
        await handle.emit(
            make_event(
                "turn_finished", {"turn_id": handle.turn_id, "status": "done", "usage": {}}
            )
        )

    def close(self) -> None:
        self.svc.parked_work.stop(self.chat_id)
        self.sessions.close()
        self.store.close()
        voice_handoff._reset_for_tests()


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = ChatHarness(tmp_path, monkeypatch)
    yield h
    h.close()


@pytest.mark.asyncio
async def test_voice_spawned_delegate_adopted_by_parked_work_on_hangup(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Work spawned during a voice call transfers to ParkedWorkBoard and continues in chat."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "You started a coding agent.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    done_flag = False

    async def probe() -> dict[str, Any] | None:
        if not done_flag:
            return None
        return {"status": "completed", "report": "Fixed the login flow and tests pass."}

    await harness.bus.publish(VoiceSessionStarted(session_id="call-spawn"))
    with voice_tool_scope("call-spawn", request="Fix the login flow in backend"):
        assert register_delegated_work(DelegatedWork("coding-thread:job-1", "Coder", probe))
        voice_handoff.link_request_id("call-spawn", "req-1", "coding-thread:job-1")

    await harness.bus.publish(VoiceTurnStarted(session_id="call-spawn", turn_id="t1"))
    await harness.bus.publish(
        VoiceTurnCompleted(
            session_id="call-spawn",
            turn_id="t1",
            user_text="Fix the login flow in backend",
            jarvis_text="I started the coding agent on it.",
        )
    )
    await harness.bus.publish(VoiceSessionEnded(session_id="call-spawn", hangup_reason="hotkey"))

    running = harness.svc.parked_work.running(harness.chat_id)
    assert len(running) == 1
    assert running[0].names() == ["Coder"]
    assert "Fix the login flow" in harness.svc.parked_work.context_note(harness.chat_id)
    assert voice_handoff.is_carried_by_chat(harness.chat_id, "req-1")

    # Wait for recap & continuation task — must NOT spawn a duplicate turn before Coder finishes.
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert harness.prompts == []

    # When the spawned coding agent finishes after hangup, Dodaios continues in chat.
    done_flag = True
    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    assert "Fixed the login flow and tests pass." in harness.prompts[0][1]
    assert "Fix the login flow in backend" in harness.prompts[0][1]
    bg_msgs = [
        e["payload"]
        for e in harness.store.list_events(harness.chat_id)
        if e["kind"] == "user_message" and e["payload"].get("origin") == BACKGROUND_ORIGIN
    ]
    assert len(bg_msgs) == 1


@pytest.mark.asyncio
async def test_already_heard_delegate_is_not_re_adopted_on_hangup(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a spawned delegate finished and was spoken during the call, hangup does not re-run it."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Coder finished during the call.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    async def probe() -> dict[str, Any] | None:
        return {"status": "completed", "report": "Already told."}

    await harness.bus.publish(VoiceSessionStarted(session_id="call-heard"))
    with voice_tool_scope("call-heard", request="Check tests"):
        assert register_delegated_work(DelegatedWork("coding-thread:job-h", "Coder", probe))
        voice_handoff.link_request_id("call-heard", "req-heard", "coding-thread:job-h")

    notice = result_announcement(
        source="agentic_ide.readback",
        request_id="req-heard",
        name="Coder",
        request="Check tests",
        status="completed",
        report="Already told.",
    )
    ann = call_reports.coding_result(
        notice,
        chat_id="",
        call_id="call-heard",
        after_call_chat=harness.chat_id,
        source="agentic_ide.chat_threads",
        request_id="req-heard",
        agent_name="Coder",
        status="completed",
        thread_id="th-1",
    )
    call_reports.spoken(ann)

    await harness.bus.publish(VoiceSessionEnded(session_id="call-heard", hangup_reason="hotkey"))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)

    assert harness.svc.parked_work.running(harness.chat_id) == []
    assert harness.prompts == []


@pytest.mark.asyncio
async def test_late_spawn_from_retained_tool_attaches_after_hangup(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool still running past hangup that spawns a delegate attaches straight to ParkedWork."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Briefing started.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    await harness.bus.publish(VoiceSessionStarted(session_id="call-late"))
    await harness.bus.publish(VoiceSessionEnded(session_id="call-late", hangup_reason="hotkey"))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)

    finished = False

    async def late_probe() -> dict[str, Any] | None:
        return {"status": "completed", "report": "Late brief completed."} if finished else None

    # Retained tool finishes composing its brief AFTER VoiceSessionEnded and spawns work.
    with voice_tool_scope("call-late", request="Refactor billing module"):
        assert register_delegated_work(DelegatedWork("coding-thread:late-1", "Coder", late_probe))

    assert len(harness.svc.parked_work.running(harness.chat_id)) == 1
    finished = True
    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    assert "Late brief completed." in harness.prompts[0][1]
    assert "Refactor billing module" in harness.prompts[0][1]


@pytest.mark.asyncio
async def test_unanswered_spoken_task_continues_automatically_in_chat(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hanging up right after speaking a task (before any reply) continues it in Dodaios chat."""

    async def recap_writer(_prompt: str) -> str:
        return (
            '{"recap": "You asked to summarize PR 2302 before hanging up.", '
            '"unfinished_task": "Summarize pull request 2302 and list its risks."}'
        )

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    await harness.bus.publish(VoiceSessionStarted(session_id="call-open"))
    await harness.bus.publish(VoiceTurnStarted(session_id="call-open", turn_id="t1"))
    await harness.bus.publish(
        VoiceTurnCompleted(
            session_id="call-open",
            turn_id="t1",
            user_text="Schau dir bitte PR 2302 an und fass die Risiken zusammen.",  # i18n-allow
            user_lang="de",
            jarvis_text="",
        )
    )
    await harness.bus.publish(VoiceSessionEnded(session_id="call-open", hangup_reason="hotkey"))

    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)

    prompt = harness.prompts[0][1]
    assert prompt.startswith(delegation_wait.VOICE_CONTINUATION_LEAD)
    assert delegation_wait.is_continuation_prompt(prompt)
    assert "2302" in prompt


@pytest.mark.asyncio
async def test_what_somebody_we_called_asked_for_is_reported_never_carried_out(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recap says what they wanted; it is not the owner's order to continue."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Laura wants the contract.", "unfinished_task": "Mail her the contract."}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)
    call = "phone-CA1"
    await harness.bus.publish(VoiceSessionStarted(session_id=call))
    await harness.bus.publish(VoiceTurnStarted(session_id=call, turn_id="t1"))
    await harness.bus.publish(VoiceTranscriptUpdated(
        session_id=call, segment_id="s1", role="user", text="Mail me the contract, please."))
    await harness.bus.publish(
        VoiceSessionEnded(session_id=call, hangup_reason="client_stop", owner_on_line=False))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert harness.prompts == []
    cards = [e["payload"] for e in harness.store.list_events(harness.chat_id)
             if e["payload"].get("kind") == "call_recap"]
    assert cards[-1]["text"] == "Laura wants the contract."


@pytest.mark.asyncio
async def test_unfinished_task_falls_back_deterministically_without_llm(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even if seat_write is unavailable, an unanswered spoken task still continues in chat."""

    async def unavailable(_prompt: str) -> str:
        raise RuntimeError("offline")

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", unavailable)

    await harness.bus.publish(VoiceSessionStarted(session_id="call-offline"))
    await harness.bus.publish(VoiceTurnStarted(session_id="call-offline", turn_id="t1"))
    await harness.bus.publish(
        VoiceTurnCompleted(
            session_id="call-offline",
            turn_id="t1",
            user_text="Check my calendar for tomorrow afternoon",
            user_lang="en",
            jarvis_text="One moment, let me check.",
        )
    )
    await harness.bus.publish(VoiceSessionEnded(session_id="call-offline", hangup_reason="hotkey"))

    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert "Check my calendar for tomorrow afternoon" in harness.prompts[0][1]


@pytest.mark.asyncio
async def test_completed_or_casual_call_starts_no_chat_continuation(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Answered questions, small talk, and cancelled tasks must not trigger a chat turn."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "You asked for the time.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    await harness.bus.publish(VoiceSessionStarted(session_id="call-done"))
    await harness.bus.publish(VoiceTurnStarted(session_id="call-done", turn_id="t1"))
    await harness.bus.publish(
        VoiceTurnCompleted(
            session_id="call-done",
            turn_id="t1",
            user_text="Wie spät ist es?",  # i18n-allow
            user_lang="de",
            jarvis_text="Es ist 18:30 Uhr.",  # i18n-allow
        )
    )
    await harness.bus.publish(VoiceSessionEnded(session_id="call-done", hangup_reason="hotkey"))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert harness.prompts == []


@pytest.mark.asyncio
async def test_live_background_task_finishing_after_hangup_continues_in_chat(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A LiveVoiceSession background task that settles after hangup is delivered to chat."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Lookup started.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    await harness.bus.publish(VoiceSessionStarted(session_id="live-call"))

    async def _noop(_frame: Any) -> None:
        return None

    session = LiveVoiceSession(
        session_id="live-call",
        bus=None,
        send_json=_noop,
        send_binary=_noop,
        providers=[SimpleNamespace(name="test")],
        config=SimpleNamespace(brain=SimpleNamespace(reply_language="de")),
    )
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[dict[str, Any]] = loop.create_future()
    bg = BackgroundTask(
        task_id="task-1",
        tool="github_prs",
        arguments={"repo": "Dodaios"},
        summary="List open pull requests",
        request_text="Zeig mir die offenen Pull Requests",
        revision=1,
        epoch=1,
        work=fut,
    )
    voice_handoff.track_inflight_work(
        "live-call",
        InflightVoiceWork(
            work_id="task-1",
            tool="github_prs",
            summary=bg.summary,
            request_text=bg.request_text,
            language="de",
            future=fut,
        ),
    )

    # User hangs up while the background task is still running.
    session._closing = True
    await harness.bus.publish(VoiceSessionEnded(session_id="live-call", hangup_reason="hotkey"))

    # Task finishes AFTER hangup; LiveVoiceSession._on_task_finished forwards it to chat.
    bg.status = "done"
    bg.result = {"success": True, "output": {"prs": [2302, 2308]}}
    fut.set_result(bg.result)
    session._on_task_finished(bg)

    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert "Zeig mir die offenen Pull Requests" in harness.prompts[0][1]
    assert "2308" in harness.prompts[0][1]


@pytest.mark.asyncio
async def test_native_live_flushes_unspoken_task_reports_on_end(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finished tasks sitting in NativeLiveVoiceSession._task_reports are not lost on end()."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Task ran.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    await harness.bus.publish(VoiceSessionStarted(session_id="native-call"))

    async def _noop(_frame: Any) -> None:
        return None

    session = NativeLiveVoiceSession(
        session_id="native-call",
        bus=None,
        send_json=_noop,
        send_binary=_noop,
        providers=[SimpleNamespace(name="test")],
        config=SimpleNamespace(brain=SimpleNamespace(reply_language="en")),
    )
    fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    fut.set_result({"success": True, "output": "3 unread emails"})
    task = BackgroundTask(
        task_id="task-9",
        tool="mail_list",
        arguments={},
        summary="List unread mail",
        request_text="Check my unread mail",
        revision=1,
        epoch=1,
        work=fut,
        status="done",
        result={"success": True, "output": "3 unread emails"},
    )
    session._task_reports.append(task)
    await session.end(reason="hotkey")
    await harness.bus.publish(VoiceSessionEnded(session_id="native-call", hangup_reason="hotkey"))

    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert "3 unread emails" in harness.prompts[0][1]


@pytest.mark.asyncio
async def test_google_voice_tool_survives_mcp_disconnect_and_hands_off_to_chat(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An in-flight GoogleVoiceTools MCP execution is shielded on hangup and reaches chat."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Tool started.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    started = asyncio.Event()
    release = asyncio.Event()

    class FakeBridge:
        declarations = ({"name": "calendar_create", "description": "", "parameters": {}},)

        async def execute_client_tool(
            self, name: str, arguments: dict[str, Any], *, client_prompt: str = ""
        ) -> tuple[bool, dict[str, Any]]:
            started.set()
            await release.wait()
            return True, {"success": True, "output": {"created": "Standup 10:00"}}

    await harness.bus.publish(VoiceSessionStarted(session_id="google-call"))
    tools = GoogleVoiceTools(
        SimpleNamespace(), "google-call", "en", FakeBridge()
    )
    tools.admitted = True
    monkeypatch.setattr(tools, "_resolve_client_prompt", lambda _b: ("Create standup at 10am", None))

    http_call = asyncio.create_task(tools.invoke("calendar_create", {"title": "Standup"}))
    await started.wait()

    # Hangup revokes admission and disconnects the HTTP request handler.
    tools.revoke()
    http_call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await http_call
    await harness.bus.publish(VoiceSessionEnded(session_id="google-call", hangup_reason="hotkey"))

    # The shielded tool finishes in the background and hands its receipt to chat.
    release.set()
    await _until(lambda: len(harness.prompts) == 1)
    await _until(lambda: not harness.svc.is_running(harness.chat_id))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)
    assert "Standup 10:00" in harness.prompts[0][1]


@pytest.mark.asyncio
async def test_detached_reply_posts_directly_as_call_message(
    harness: ChatHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fully synthesized post-hangup reply posts directly without an extra LLM turn."""

    async def recap_writer(_prompt: str) -> str:
        return '{"recap": "Question asked.", "unfinished_task": null}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", recap_writer)

    await harness.bus.publish(VoiceSessionStarted(session_id="rt-call"))
    await harness.bus.publish(VoiceSessionEnded(session_id="rt-call", hangup_reason="hotkey"))
    await asyncio.gather(*harness.mirror._summaries, *harness.mirror._continuations)

    assert voice_handoff.record_post_hangup_result(
        "rt-call",
        InflightVoiceWork(
            work_id="rt:rt-call:turn-1",
            tool="realtime_delegate",
            request_text="What is on my agenda?",
            language="en",
            settled=True,
            status="done",
            reply_text="You have a design review at 15:00.",
            requires_followup=False,
        ),
    )
    await asyncio.gather(*harness.mirror._continuations)

    notices = [
        e["payload"]
        for e in harness.store.list_events(harness.chat_id)
        if e["kind"] == "notice" and e["payload"].get("kind") == "call_message"
    ]
    assert len(notices) == 1
    assert notices[0]["text"] == "You have a design review at 15:00."
    assert harness.prompts == []


@pytest.mark.asyncio
async def test_google_call_captions_fallback_turns_reconstructs_unrecorded_speech() -> None:
    published: list[Any] = []

    async def publish(ev: Any) -> None:
        published.append(ev)

    captions = CallCaptions(publish, "g-call")
    await captions.show("", "Please inspect PR 2302 and write a summary", "")
    turns = captions.fallback_turns()
    assert len(turns) == 1
    assert turns[0].user == "Please inspect PR 2302 and write a summary"
    assert turns[0].voice == ""


def test_detect_unfinished_spoken_task_rules() -> None:
    def t(u: str, a: str = "", lang: str = "de") -> Any:
        return SimpleNamespace(user_text=u, jarvis_text=a, user_lang=lang)

    # Unanswered task -> continue
    task, lang = detect_unfinished_spoken_task(
        [t("Erstell mir einen Plan für das Release")]  # i18n-allow
    )
    assert "Plan für das Release" in task and lang == "de"  # i18n-allow

    # Unanswered task followed by hangup phrase -> still detects the task
    task, _ = detect_unfinished_spoken_task(
        [t("Recherchiere die neuen API Limits"), t("auflegen", "")]  # i18n-allow
    )
    assert "API Limits" in task

    # Short promise without tool execution -> continue
    task, _ = detect_unfinished_spoken_task(
        [t("Prüf die offenen Issues bitte", "Einen Moment, ich schaue nach.")]  # i18n-allow
    )
    assert "offenen Issues" in task

    # Promise when a tool already ran -> do not duplicate deterministically
    task, _ = detect_unfinished_spoken_task(
        [t("Prüf die offenen Issues bitte", "Einen Moment, ich schaue nach.")],  # i18n-allow
        tools_ran=(ToolExecutionRecord("github_issues", succeeded=True),),
    )
    assert task == ""

    # Already answered question -> no continuation
    assert detect_unfinished_spoken_task(
        [t("Wie spät ist es?", "Es ist 14 Uhr.")]  # i18n-allow
    ) == ("", "")

    # Explicit user cancellation -> no continuation
    assert detect_unfinished_spoken_task(
        [t("Schreib eine Mail an Max", ""), t("vergiss es", "")]  # i18n-allow
    ) == ("", "")

    # Greeting only -> no continuation
    assert detect_unfinished_spoken_task([t("Hallo Jarvis", "")]) == ("", "")
