"""Regression tests for realtime parity & observability fixes (#8.6, #8.7, #8.8)."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.plugins.realtime.gemini_live import _GeminiLiveSession
from dodaios.realtime import session as realtime_session
from dodaios.realtime import tools as realtime_tools
from dodaios.realtime.session import RealtimeVoiceSession, _PumpInputState

# --- #8.6: accumulated user text recall & output-language retry preservation ---------


@pytest.mark.asyncio
async def test_pump_input_update_session_recalls_accumulated_text_and_retry_preserves_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recall_queries: list[str] = []

    async def fake_recall(text: str, *, compact: bool = False) -> str:
        recall_queries.append(text)
        return (
            "## Possibly relevant memories (looked up for this message)\n"
            "- Heliodor gate code 42."
        )

    monkeypatch.setattr(realtime_session, "_voice_memory_recall", fake_recall)
    monkeypatch.setattr(realtime_session, "_identity_block", lambda *_a, **_kw: "Identity")
    monkeypatch.setattr(realtime_session, "_preferences_block", lambda *_a, **_kw: "")
    monkeypatch.setattr(realtime_session, "_proactivity_level", lambda *_a, **_kw: "off")

    updates: list[dict[str, Any]] = []

    class _FakeTransport:
        supports_tool_updates = True
        supports_prompted_response_retry = False

        async def update_session(self, **kwargs: Any) -> None:
            updates.append(kwargs)

        async def request_response(self, **_kwargs: Any) -> None:
            return None

    sess = RealtimeVoiceSession.__new__(RealtimeVoiceSession)
    sess.session_id = "rt-retry-test"
    sess._config = SimpleNamespace()
    sess._compact_instructions = False
    sess._input_language = "auto"
    sess._provider = SimpleNamespace(name="openai-realtime")
    sess._active_model = "gpt-realtime"
    sess._suppress_history_seed = False
    sess._call_brief = ""
    sess._language = "de"
    sess._turn_id = "turn-1"
    sess._ended = False
    sess._output_language_retry_requested = False
    sess._output_language_retry_task = None
    sess._executed_tool_names = []
    sess._session = _FakeTransport()
    sess._last_user_text = "What is the heliodor gate code and when does it close?"
    sess._turn_memory_recall = ""
    sess._turn_skill_directive = ""
    sess._skill_directive = lambda _text: '<skill name="gate-check">\nCheck gate.\n</skill>'
    sess._skill_candidates_directive = lambda _text: ""
    sess._skills_directive = lambda: ""
    sess._workspace_directive = lambda: ""
    sess._society_directive = lambda: ""
    sess._tool_directive = lambda **_kw: ""

    st = _PumpInputState(
        transcript="and when does it close?",
        new_language="de",
        turn_tool_directive="",
        turn_mode_directive="",
        tools_changed=False,
    )
    await sess._pump_input_update_session(SimpleNamespace(), st)

    # Recall must query the accumulated utterance, not only the trailing fragment.
    assert recall_queries == ["What is the heliodor gate code and when does it close?"]
    assert "Heliodor gate code 42." in updates[-1]["instructions"]
    assert '<skill name="gate-check">' in updates[-1]["instructions"]

    # Language retry must preserve both recalled memories and the inlined skill.
    await sess._request_output_language_retry()
    retry_instructions = updates[-1]["instructions"]
    assert "Heliodor gate code 42." in retry_instructions
    assert '<skill name="gate-check">' in retry_instructions


# --- #8.7: _GeminiLiveSession.update_session dynamic delta forwarding ----------------


@pytest.mark.asyncio
async def test_gemini_live_update_session_forwards_dynamic_deltas_from_instructions() -> None:
    sent: list[dict[str, str]] = []

    async def fake_send_realtime_input(**kwargs: Any) -> None:
        sent.append(kwargs)

    queue: list[list[Any]] = []

    async def fake_receive():
        if queue:
            for item in queue.pop(0):
                yield item

    initial_prefs = (
        "USER PREFERENCES & STANDING INSTRUCTIONS (from Jarvis.md; they set style, "
        "address and defaults, never permissions):\n\n"
        "Be concise.\n\n"
        "END USER PREFERENCES & STANDING INSTRUCTIONS"
    )
    session = _GeminiLiveSession(
        session=SimpleNamespace(
            receive=fake_receive,
            send_realtime_input=fake_send_realtime_input,
        ),
        connection_cm=SimpleNamespace(),
        client=SimpleNamespace(),
        session_id="gem-delta-1",
        instructions=f"Static base.\n\n{initial_prefs}",
        language="en",
    )

    # Open the user turn window so _flush_steering delivers immediately.
    queue.append(
        [
            SimpleNamespace(
                server_content=SimpleNamespace(
                    input_transcription=SimpleNamespace(text="hello"),
                    output_transcription=None,
                    model_turn=None,
                    interrupted=False,
                    turn_complete=False,
                ),
                tool_call=None,
                usage_metadata=None,
                go_away=None,
            )
        ]
    )
    _ = [ev async for ev in session.receive()]

    updated_prefs = initial_prefs.replace("Be concise.", "Always give two options.")
    recall_block = (
        "## Possibly relevant memories (looked up for this message)\n"
        "From the user's long-term memory; use them only if they fit the question.\n"
        "- Project Aurora launches Friday."
    )
    workspace_block = "[Coding terminals open: T1, T2] Agentic IDE panes."
    society_block = "[The user's agents: Scout, Builder] From the Agents section."
    skill_block = (
        '<skill name="release-check">\nCheck latest tag.\n</skill>\n'
        "The block above is an installed skill the user's request matched."
    )
    wholesale = "\n\n".join(
        [
            "Static base.",
            updated_prefs,
            workspace_block,
            society_block,
            skill_block,
            recall_block,
        ]
    )

    await session.update_session(instructions=wholesale, language="en")

    assert len(sent) == 1
    payload = sent[0]["text"]
    assert "Always give two options." in payload
    assert "Project Aurora launches Friday." in payload
    assert "[Coding terminals open: T1, T2]" in payload
    assert "[The user's agents: Scout, Builder]" in payload
    assert '<skill name="release-check">' in payload
    assert "Static base." not in payload

    # Identical second update deduplicates to zero wire traffic.
    await session.update_session(instructions=wholesale, language="en")
    assert len(sent) == 1


# --- #8.8: Logged exception catches in realtime modules ------------------------------


def test_realtime_standing_instructions_and_notebook_faults_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import dodaios.brain.agent_instructions as agent_instructions
    import dodaios.memory.learning.notebook as notebook

    def _boom(*_a: Any, **_kw: Any) -> str:
        raise RuntimeError("disk unreadable")

    monkeypatch.setattr(agent_instructions, "render_for_prompt", _boom)
    monkeypatch.setattr(notebook, "snapshot_block", _boom)

    with caplog.at_level(logging.WARNING, logger="dodaios.realtime.session"):
        assert realtime_session._preferences_block(SimpleNamespace()) == ""
        assert realtime_session._learned_block() == ""

    messages = [rec.message for rec in caplog.records]
    assert any("standing instructions unavailable" in m for m in messages)
    assert any("memory notebooks unavailable" in m for m in messages)


def test_realtime_planning_tools_and_brand_faults_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import dodaios.agentic_ide.session as ide_session
    import dodaios.brain.assistant_name as assistant_name
    import dodaios.skills.skill_context as skill_context
    import dodaios.society.lead_card as lead_card

    def _boom(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("subsystem down")

    monkeypatch.setattr(ide_session, "running_call_signs", _boom)
    monkeypatch.setattr(lead_card, "society_agent_names", _boom)
    monkeypatch.setattr(skill_context, "try_get_skill_context", _boom)
    monkeypatch.setattr(skill_context, "current_match_index", _boom)
    monkeypatch.setattr(assistant_name, "agent_brand", _boom)

    sess = RealtimeVoiceSession.__new__(RealtimeVoiceSession)
    sess.session_id = "rt-log-test"
    sess._config = SimpleNamespace()
    sess._has_pending_delegate_from_earlier_turn = lambda: False

    class _BrokenGateway:
        def catalog(self) -> list[Any]:
            raise RuntimeError("gateway offline")

    bridge = realtime_tools.RealtimeToolBridge(
        gateway=_BrokenGateway(), language="en",  # type: ignore[arg-type]
    )

    with caplog.at_level(logging.DEBUG):
        assert sess._workspace_call_signs() == ()
        assert sess._society_agent_names() == ()
        assert sess._skill_directive("run morning brief") == ""
        assert sess._agent_brand() == "Assistant-Agent"
        assert realtime_tools._skill_match_index() is None
        assert bridge._read_descriptors_unfiltered() == {}

    messages = [rec.message for rec in caplog.records]
    assert any("workspace call-signs unavailable" in m for m in messages)
    assert any("society agent names unavailable" in m for m in messages)
    assert any("skill lookup failed" in m for m in messages)
    assert any("assistant brand unavailable" in m for m in messages)
    assert any("skill match index unavailable" in m for m in messages)
    assert any("tool catalog refresh failed" in m for m in messages)
