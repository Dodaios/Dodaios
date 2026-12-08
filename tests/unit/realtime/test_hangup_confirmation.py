"""Call control stays separate from spoken tasks and their approvals."""

import asyncio

import pytest

from dodaios.realtime.protocol import RealtimeEvent
from dodaios.realtime.session import RealtimeVoiceSession
from tests.unit.realtime.test_session import FakeProvider, FakeToolBridge, _cfg


@pytest.mark.parametrize("answer", ["No", "Yes, keep talking", "Explain the screen"])
async def test_unconfirmed_call_stays_open_even_if_model_calls_end_call(answer):
    provider = FakeProvider([
        RealtimeEvent(type="input_transcript", text="Hang up", is_final=True),
        RealtimeEvent(type="tool_call", call_id="end-1", tool_name="end_call"),
        RealtimeEvent(type="turn_complete"),
        RealtimeEvent(type="speech_started"),
        RealtimeEvent(type="input_transcript", text=answer, is_final=True),
        RealtimeEvent(type="tool_call", call_id="end-2", tool_name="end_call"),
        RealtimeEvent(type="turn_complete"),
        RealtimeEvent(type="speech_started"),
        RealtimeEvent(type="input_transcript", text="Yes", is_final=True),
        RealtimeEvent(type="tool_call", call_id="end-3", tool_name="end_call"),
        RealtimeEvent(type="turn_complete"),
    ])
    messages = []
    session = RealtimeVoiceSession(
        session_id="hangup-confirmation", provider=provider, config=_cfg(), bus=None,
        send_binary=lambda _data: asyncio.sleep(0),
        send_json=lambda msg: messages.append(msg) or asyncio.sleep(0),
        tool_bridge=FakeToolBridge(),
    )
    await session.handle_control({"type": "audio_start", "sample_rate": 16000})
    await asyncio.wait_for(session.wait_finished(), 5)
    assert not session.hangup_reason
    assert not any(m.get("type") == "hangup" for m in messages)
    assert all(not result[2]["success"] for result in provider.session.tool_results)
    await session.end(reason="client_stop")


async def test_request_does_not_authorize_an_action_and_button_still_ends_immediately():
    bridge = FakeToolBridge()
    provider = FakeProvider([])
    messages = []
    session = RealtimeVoiceSession(
        session_id="hangup-button", provider=provider, config=_cfg(), bus=None,
        send_binary=lambda _data: asyncio.sleep(0),
        send_json=lambda msg: messages.append(msg) or asyncio.sleep(0), tool_bridge=bridge,
    )
    session._turn_id = "request"
    session._last_user_text = "Hang up"
    assert await session._handle_voice_hangup_input()
    assert not session.hangup_reason
    assert bridge.calls == []
    assert any(m.get("type") == "error_spoken" for m in messages)
    await session.handle_control({"type": "audio_stop"})
    assert session._ended


@pytest.mark.parametrize("text", [
    "Don't hang up", 'What does "hang up" mean?', "Please quit the editor",
])
async def test_closing_words_in_normal_speech_never_prompt(text):
    messages = []
    session = RealtimeVoiceSession(
        session_id="normal-speech", provider=FakeProvider([]), config=_cfg(), bus=None,
        send_binary=lambda _data: asyncio.sleep(0),
        send_json=lambda msg: messages.append(msg) or asyncio.sleep(0),
    )
    session._turn_id = "ordinary-turn"
    session._last_user_text = text
    assert not await session._handle_voice_hangup_input()
    assert messages == []
    await session.end(reason="client_stop")


async def test_reported_exchange_and_confirmed_teardown_on_realtime_session():
    from dodaios.core.protocols import AudioChunk

    audio = AudioChunk(pcm=b"\x01\x00" * 160, sample_rate=24000, timestamp_ns=0)
    provider = FakeProvider([
        RealtimeEvent(type="input_transcript", text="Okay, ciao, hang off", is_final=True),
        RealtimeEvent(type="output_transcript_delta", text="Mach ich"),  # i18n-allow
        RealtimeEvent(type="audio_delta", audio=audio),
        RealtimeEvent(type="turn_complete"),
        RealtimeEvent(type="speech_started"),
        RealtimeEvent(type="input_transcript", text="Hallo", is_final=True),  # i18n-allow
        RealtimeEvent(type="tool_call", call_id="end-hallo", tool_name="end_call"),
        RealtimeEvent(type="output_transcript_delta", text="Ich lege jetzt auf."),  # i18n-allow
        RealtimeEvent(type="audio_delta", audio=audio),
        RealtimeEvent(type="turn_complete"),
        RealtimeEvent(type="speech_started"),
        RealtimeEvent(type="input_transcript", text="Okay, ciao, hang off", is_final=True),
        RealtimeEvent(type="turn_complete"),
        RealtimeEvent(type="speech_started"),
        RealtimeEvent(type="input_transcript", text="Ja", is_final=True),  # i18n-allow
        RealtimeEvent(type="turn_complete"),
    ])
    messages = []
    cfg = _cfg()
    cfg.brain.reply_language = "de"
    session = RealtimeVoiceSession(
        session_id="realtime-reported-hangup", provider=provider, config=cfg, bus=None,
        send_binary=lambda _data: asyncio.sleep(0),
        send_json=lambda msg: messages.append(msg) or asyncio.sleep(0),
        tool_bridge=FakeToolBridge(),
    )
    await session.handle_control({"type": "audio_start", "sample_rate": 16000})
    await asyncio.wait_for(session.wait_finished(), 5)
    questions = [m.get("text") for m in messages if m.get("type") == "error_spoken"]
    assert questions == [
        "Möchtest du wirklich auflegen?",  # i18n-allow
        "Möchtest du wirklich auflegen?",  # i18n-allow
    ]
    # "Hallo" must never hang up even when the model calls end_call.
    assert any(
        call_id == "end-hallo" and result.get("success") is False
        for call_id, _name, result in provider.session.tool_results
    )
    assert session.hangup_reason == "voice_pattern"
    assert any(m.get("type") == "hangup" for m in messages)
    await session.end(reason="voice_pattern")
    assert provider.session.closed
