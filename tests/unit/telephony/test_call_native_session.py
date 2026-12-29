"""A phone call through the real ``NativeLiveVoiceSession`` on a fake native provider.

The session classes are shared by every voice surface; ``surface="phone"``
keeps a call apart from the desk: no shared voice slot, no desk conversation
as history, the call's brief in the instructions, and the provider's PCM on
the phone line as mu-law.
"""

from __future__ import annotations

import asyncio
import base64
import math
import sqlite3
import struct
import time
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.events import (
    SystemStateChanged,
    VoiceSessionEnded,
    VoiceSessionStarted,
    VoiceTurnCompleted,
    VoiceTurnStarted,
)
from dodaios.core.protocols import AudioChunk, ToolResult
from dodaios.live import native, runtime
from dodaios.live import tools as live_tools
from dodaios.live.native import NativeLiveVoiceSession
from dodaios.live.state import LiveLedger
from dodaios.memory.learning import notebook as notebook_module
from dodaios.notify.urgent_call import UrgentEvent, opening_for
from dodaios.notify.urgent_ring import decision_for
from dodaios.realtime.protocol import PHONE_SURFACE, RealtimeEvent
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from dodaios.sessions.recorder import SessionRecorder
from dodaios.sessions.store import SessionStore
from dodaios.telephony import call as call_mod
from dodaios.telephony import decision_calls
from dodaios.telephony.audio import TWILIO_SAMPLE_RATE, pcm16_to_ulaw
from dodaios.telephony.call import PhoneCall
from tests.fakes.fake_native_voice import (
    FakeLineVoice,
    FakeToolGateway,
    gemini_like_provider,
    local_voice_like_provider,
)


def _tone(rate: int, ms: int, *, amp: int = 8000) -> bytes:
    n = rate * ms // 1000
    return b"".join(
        struct.pack("<h", int(amp * math.sin(2 * math.pi * 440 * i / rate))) for i in range(n)
    )


class _Brain:
    """Holds a desk conversation the phone call must never take."""

    def __init__(self) -> None:
        self.seed_taken = 0

    def take_voice_history_seed(self) -> tuple[Any, ...]:
        self.seed_taken += 1
        return (SimpleNamespace(role="user", content="desk secret"),)


@pytest.fixture
def phone(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "_active", {})
    monkeypatch.setattr(runtime, "_opening", set())
    monkeypatch.setattr(native, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: FakeToolGateway())
    monkeypatch.setattr(call_mod, "_LINE_RETRY_S", 0.001)
    monkeypatch.setattr(native, "_DUPLEX_PROBE_BUDGET_S", 30)  # a loaded machine is no refusal
    provider = gemini_like_provider()
    brain = _Brain()
    sent: list[dict[str, Any]] = []
    built: list[NativeLiveVoiceSession] = []

    lines: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        "dodaios.plugins.tts.build_realtime_surface_tts",
        lambda _cfg, name, session_voice: FakeLineVoice(lines, session_voice)
        if name == "gemini-live" else None,
    )
    line = SimpleNamespace(call=None, sent=sent, built=built, provider=provider, brain=brain,
                           plays=True, lines=lines)

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)
        if msg["event"] == "mark" and line.plays:  # Twilio played it
            call.handle_mark(msg["mark"]["name"])

    async def hang_up() -> None:
        return None

    def build(*, send_binary: Any, send_json: Any, call_brief: str) -> NativeLiveVoiceSession:
        session = NativeLiveVoiceSession(
            session_id="phone-CA9",
            send_binary=send_binary,
            send_json=send_json,
            providers=[provider],
            config=SimpleNamespace(
                brain=SimpleNamespace(reply_language="auto", providers={}, realtime=None),
                voice=SimpleNamespace(realtime_tool_declaration_budget_tokens=0),
            ),
            brain=brain,
            surface=PHONE_SURFACE,
            call_brief=call_brief,
        )
        built.append(session)
        return session

    call = PhoneCall(
        call_sid="CA9",
        stream_sid="MZ9",
        send=send,
        hang_up=hang_up,
        build_session=build,
        direction="outbound",
        opening="Hi Laura, are we still on for Friday?",
        language_code="en-US",
        max_call_seconds=0,
    )
    line.call = call
    return line


async def _settle(call: PhoneCall) -> None:
    for _ in range(50):
        await asyncio.sleep(0)
        pending = [t for t in call._tasks if not t.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


async def test_phone_session_stays_apart_from_the_desk(phone):
    assert await phone.call.start() is True
    await _settle(phone.call)
    try:
        session = phone.built[0]
        # The call holds no desktop voice slot and took no desk conversation.
        assert runtime.active() == ()
        assert not runtime.owns_microphone()
        assert phone.brain.seed_taken == 0
        config = phone.provider.opened_with[0]
        assert config.history == ()
        assert config.instructions.rstrip().endswith(phone.call.call_brief())
        assert "Hi Laura, are we still on for Friday?" in config.instructions
        assert session.surface == PHONE_SURFACE
    finally:
        await phone.call.end(reason="test")


async def test_opening_is_spoken_through_the_model(phone):
    await phone.call.start()
    await _settle(phone.call)
    try:
        connection = phone.provider.connection
        texts = [arg for name, arg in connection.calls if name == "send_text"]
        assert len(texts) == 1
        assert "Hi Laura, are we still on for Friday?" in texts[0]
        assert texts[0].startswith("[Application event, not the user speaking]")
    finally:
        await phone.call.end(reason="test")


async def test_caller_audio_reaches_the_provider_at_its_own_rate(phone):
    await phone.call.start()
    await _settle(phone.call)
    try:
        payload = base64.b64encode(pcm16_to_ulaw(_tone(TWILIO_SAMPLE_RATE, 20))).decode()
        await phone.call.handle_media(payload)
        audio = [arg for name, arg in phone.provider.connection.calls if name == "send_audio"]
        assert len(audio) == 1
        assert audio[0].sample_rate == 16_000
        # 20 ms at 16 kHz, 16-bit (the streaming resampler may hold one sample back).
        assert abs(len(audio[0].pcm) - 640) <= 4
    finally:
        await phone.call.end(reason="test")


async def test_provider_speech_reaches_the_caller_as_mulaw(phone):
    await phone.call.start()
    await _settle(phone.call)
    try:
        session = phone.built[0]
        await session._native_event(
            RealtimeEvent(
                type="audio_delta",
                audio=AudioChunk(pcm=_tone(24_000, 100), sample_rate=24_000, timestamp_ns=0),
            )
        )
        media = [m for m in phone.sent if m.get("event") == "media"]
        assert len(media) == 1
        assert abs(len(base64.b64decode(media[0]["media"]["payload"])) - 800) <= 4
    finally:
        await phone.call.end(reason="test")


async def test_hanging_up_closes_the_provider_connection(phone):
    await phone.call.start()
    await _settle(phone.call)
    await phone.call.end(reason="twilio_stop")
    assert phone.provider.connection.closed
    assert phone.built[0].hangup_reason == "client_stop"


# -- who is on the line ---------------------------------------------------------


def _real_gateway(
    mode: str, ran: list[Any], takes_s: float = 0.0,
) -> BrainSupervisorToolGateway:
    """The real gateway and executor over one ask-level tool."""

    class SendFile:
        name = "send-file"
        description = "Sends a file."
        risk_tier = "ask"
        is_action_tool = True
        schema = {"type": "object", "properties": {}}

        async def execute(self, args, ctx):
            await asyncio.sleep(takes_s)
            ran.append(ctx.approved_by)
            return ToolResult(True, {}, None)

    bus = EventBus()
    gateway = BrainSupervisorToolGateway.__new__(BrainSupervisorToolGateway)
    gateway._manager = SimpleNamespace(
        _tool_executor=ToolExecutor(
            bus, RiskTierEvaluator(SafetyConfig(approval_mode=mode)), ApprovalWorkflow(bus)
        )
    )
    gateway._session_tools = None
    gateway._voice_tools = gateway._live_tools = lambda: {"send-file": SendFile()}
    return gateway


async def _tool_call(phone, call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    line = phone.provider.connection
    line.tool_result_sent.clear()
    line.push(RealtimeEvent(type="tool_call", call_id=call_id, tool_name=name, tool_args=args))
    await asyncio.wait_for(line.tool_result_sent.wait(), 5)
    return line.tool_results[-1][2]


async def _said(phone, text: str) -> None:
    phone.provider.connection.push(
        RealtimeEvent(type="input_transcript", text=text, is_final=True)
    )
    await asyncio.sleep(0.02)


async def _asked(phone, text: str) -> None:
    line = phone.provider.connection
    line.push(RealtimeEvent(type="output_transcript_delta", text=text))
    line.push(RealtimeEvent(type="turn_complete"))
    await asyncio.sleep(0.02)


async def _ask_level_order(phone) -> None:
    await _said(phone, "Send me the file, please.")
    asked = await _tool_call(
        phone, "c1", "call_tool", {"name": "send-file", "arguments_json": "{}"}
    )
    await _asked(phone, "Shall I send it?")
    await _said(phone, "Yes")
    await _tool_call(phone, "c2", "confirm_action", {"approval_id": asked.get("approval_id", "")})


@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_somebody_we_called_runs_nothing_and_approves_nothing(phone, monkeypatch, mode):
    ran: list[Any] = []
    monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: _real_gateway(mode, ran))
    assert phone.call.direction == "outbound"
    await phone.call.start()
    await _settle(phone.call)
    try:
        await _ask_level_order(phone)
        assert ran == []
        assert [t["name"] for t in phone.provider.opened_with[0].tools] == ["end_call"]
    finally:
        await phone.call.end(reason="test")


@pytest.mark.parametrize(("direction", "followed_up"), [("outbound", 0), ("inbound", 1)])
async def test_a_tool_call_cut_off_by_the_hang_up_is_only_the_owners_order(
    phone, monkeypatch, direction, followed_up,
):
    from dodaios.live import chat_handoff

    left: list[Any] = []
    monkeypatch.setattr(
        chat_handoff, "record_post_hangup_result", lambda _call, work: left.append(work)
    )
    phone.call.direction = direction
    await phone.call.start()
    await _settle(phone.call)
    session = phone.built[0]
    await _said(phone, "Mail me the contract.")
    session._closing = True
    await session._call(
        RealtimeEvent(type="tool_call", call_id="c1", tool_name="jarvis_search_web",
                      tool_args={"query": "contract"}),
        session._tools.revision,
    )
    session._closing = False
    await phone.call.end(reason="test")
    assert len(left) == followed_up


BOTH_SHAPES = pytest.mark.parametrize(
    "make_provider", [gemini_like_provider, local_voice_like_provider])
_ORDER = ("call_tool", {"name": "send-file", "arguments_json": '{"to": "bob"}'})


async def _until(happened) -> None:
    for _ in range(1500):
        if happened():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it never happened")


def _app_lines(phone) -> list[str]:
    """What the app said itself, word for word."""
    connection = phone.provider.connection
    said = phone.lines or (connection.calls if connection is not None else [])
    return [text for name, text in said if name == "say"]


async def _app_said(phone, count: int) -> str:
    await _until(lambda: len(_app_lines(phone)) >= count)
    await _until(lambda: phone.call._asking is None or phone.call._asking._played)
    return _app_lines(phone)[count - 1]


def _told(phone) -> str:
    """The last thing the app told the model."""
    return [arg for name, arg in phone.provider.connection.calls if name == "send_text"][-1]


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr("dodaios.live.session.ANSWER_SILENCE_S", 0.05)
    monkeypatch.setattr(native, "_UTTERANCE_GAP_MS", 150)
    monkeypatch.setattr(decision_calls, "_WORDS_FOLLOW_S", 0.3)
    monkeypatch.setattr(decision_calls, "_AFTER_EARLY_YES_S", 0.05)
    monkeypatch.setattr(live_tools, "_WORDS_FOLLOW_S", 0.3)
    monkeypatch.setattr(call_mod, "_PAUSE_POLL_S", 0.01)


@pytest.fixture
async def owner_calls(phone, monkeypatch, quick):
    """An inbound call on which the real gateway holds one ask-level tool."""

    async def start(make_provider, takes_s=0.0):
        ran: list[Any] = []
        gateway = _real_gateway("ask", ran, takes_s)
        monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: gateway)
        phone.provider.__dict__.update(make_provider().__dict__)
        phone.call.direction = "inbound"
        await phone.call.start()
        await _settle(phone.call)
        await _said(phone, "Send me the file, please.")
        return ran

    yield start
    await phone.call.end(reason="test")


@BOTH_SHAPES
async def test_the_owner_calling_in_is_asked_by_the_app_and_a_yes_runs_it(
    phone, owner_calls, make_provider,
):
    ran = await owner_calls(make_provider)
    offer = await _tool_call(phone, "c1", *_ORDER)
    assert "Do not ask" in offer["next_step"]
    await _model_says(phone, "That needs your approval.")
    question = await _app_said(phone, 1)
    assert "To: bob" in question and "Say yes to allow it" in question
    # The model can neither speak in between nor take the yes for itself.
    heard = phone.call._audio_chunks
    await _model_says(phone, "Shall I tell you a joke meanwhile?", heard=False)
    assert phone.call._audio_chunks == heard
    await _said(phone, "Yes")
    refused = await _tool_call(phone, "c2", "confirm_action", {"approval_id": offer["approval_id"]})
    assert not refused["success"] and "Do not ask" in refused["next_step"] and ran == []
    await _until(lambda: ran)
    await _until(lambda: "The user approved it" in _told(phone))
    await _model_says(phone, "It is sent.")
    assert len(ran) == 1


@BOTH_SHAPES
@pytest.mark.parametrize("said", [
    "Could you leave it?",
    "Why would I want that?",
    "Can you tell me the weather in Oslo instead?",
    "K\u00f6nnen wir das lassen?",  # i18n-allow: spoken German
    "\u00bfPodemos dejarlo para ma\u00f1ana?",
    "Not yet, I think",
    "Yes, but only the first page",
])
async def test_after_anything_but_a_yes_a_yes_to_the_model_runs_nothing(
    phone, owner_calls, make_provider, said,
):
    ran = await owner_calls(make_provider)
    offer = await _tool_call(phone, "c1", *_ORDER)
    for count in (1, 2):
        await _app_said(phone, count)
        await _said(phone, said)
    await _until(lambda: said in _told(phone))
    assert len(_app_lines(phone)) == 2
    await _model_says(phone, "All right. Shall I tell you about the weekend too?")
    await _said(phone, "Yes please")
    await _tool_call(phone, "c2", "confirm_action", {"approval_id": offer["approval_id"]})
    assert ran == []
    # Proposed anew it is the same open action, and the app asks again.
    again = await _tool_call(phone, "c3", *_ORDER)
    assert again["approval_id"] == offer["approval_id"]
    await _app_said(phone, 3)
    await _said(phone, "Yes")
    await _until(lambda: ran)


@BOTH_SHAPES
async def test_the_model_proposing_the_action_again_meanwhile_asks_nothing_twice(
    phone, owner_calls, make_provider,
):
    ran = await owner_calls(make_provider)
    offer = await _tool_call(phone, "c1", *_ORDER)
    await _app_said(phone, 1)
    await _said(phone, "Yes")
    assert (await _tool_call(phone, "c2", *_ORDER))["approval_id"] == offer["approval_id"]
    await _until(lambda: ran)
    await asyncio.sleep(0.3)
    assert len(ran) == 1 and len(_app_lines(phone)) == 1


@BOTH_SHAPES
@pytest.mark.parametrize("ends_with", [
    RealtimeEvent(type="turn_complete"),
    # Its turn goes on after the tool, with a sentence that is heard as a whole.
    RealtimeEvent(type="tool_call", call_id="t", tool_name="task_status", tool_args={}),
])
async def test_a_sentence_the_model_began_unheard_is_not_heard_from_its_middle(
    phone, owner_calls, make_provider, ends_with,
):
    await owner_calls(make_provider)
    await _tool_call(phone, "c1", *_ORDER)
    await _app_said(phone, 1)
    await _said(phone, "Yes")
    line, sound = phone.provider.connection, RealtimeEvent(
        type="audio_delta",
        audio=AudioChunk(pcm=_tone(24_000, 100), sample_rate=24_000, timestamp_ns=0))
    line.push(sound)  # it answers the yes itself
    await _until(lambda: "The user approved it" in _told(phone))
    heard = phone.call._audio_chunks
    line.push(sound)
    await asyncio.sleep(0.05)
    assert phone.call._audio_chunks == heard
    line.push(ends_with)
    await _model_says(phone, "It is sent.")


@BOTH_SHAPES
async def test_the_last_words_of_an_unheard_turn_do_not_mute_the_outcome(
    phone, owner_calls, make_provider,
):
    """A voice may send them after the end of that turn; the next turn is another sentence."""
    await owner_calls(make_provider)
    await _tool_call(phone, "c1", *_ORDER)
    await _app_said(phone, 1)
    line, heard = phone.provider.connection, phone.call._audio_chunks
    line.push(RealtimeEvent(
        type="audio_delta",
        audio=AudioChunk(pcm=_tone(24_000, 100), sample_rate=24_000, timestamp_ns=0)))
    line.push(RealtimeEvent(type="turn_complete"))
    line.push(RealtimeEvent(type="output_transcript_delta", text=" it now."))
    await asyncio.sleep(0.02)
    assert phone.built[0].bridge_reads_answers and phone.call._audio_chunks == heard
    await _said(phone, "Yes")
    await _until(lambda: "The user approved it" in _told(phone))
    await _model_says(phone, "It is sent.")


@pytest.fixture
def left_for_the_chat(monkeypatch):
    from dodaios.live import chat_handoff

    left: list[Any] = []
    monkeypatch.setattr(
        chat_handoff, "record_post_hangup_result", lambda _call, work: left.append(work))
    return left


@BOTH_SHAPES
@pytest.mark.parametrize("deadline_s", [5.0, 0.05])  # the second: longer than a call waits for it
@pytest.mark.parametrize("hangs_up", ["while it runs", "right after the yes"])
async def test_what_the_caller_approved_is_done_after_they_hang_up(
    phone, owner_calls, left_for_the_chat, monkeypatch, make_provider, hangs_up, deadline_s,
):
    claim = LiveLedger.claim

    def busy_disk(ledger, session, call, tool, *rest):
        time.sleep(0.1 if tool == "confirm_action" else 0)
        return claim(ledger, session, call, tool, *rest)

    monkeypatch.setattr(LiveLedger, "claim", busy_disk)
    ran = await owner_calls(make_provider, takes_s=0.3)
    await _tool_call(phone, "c1", *_ORDER)
    await _app_said(phone, 1)
    # Only now: on a slow computer the order itself would outlast it and be reported first.
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", deadline_s)
    await _said(phone, "Yes")
    if hangs_up == "while it runs":
        await _until(lambda: phone.built[0]._tools._confirming)
    await phone.call.end(reason="twilio_stop")
    await _until(lambda: left_for_the_chat)
    assert len(ran) == 1
    assert [(work.tool, work.status) for work in left_for_the_chat] == [("send-file", "done")]


async def test_a_goodbye_instead_of_an_answer_is_heard_as_one(phone, owner_calls):
    await owner_calls(gemini_like_provider)
    await _tool_call(phone, "c1", *_ORDER)
    await _model_says(phone, "That needs your approval.")
    await _app_said(phone, 1)
    await _said(phone, "Hang up please")
    await _until(lambda: "Do you really want to hang up?" in _told(phone))


async def test_a_no_drops_the_action_of_an_inbound_call(phone, owner_calls):
    ran = await owner_calls(gemini_like_provider)
    await _tool_call(phone, "c1", *_ORDER)
    await _app_said(phone, 1)
    await _said(phone, "No, thanks")
    await _until(lambda: "it was dropped" in _told(phone))
    assert ran == [] and phone.built[0]._tools._pending == {}


@pytest.mark.parametrize("make_provider", [gemini_like_provider, local_voice_like_provider])
async def test_nothing_of_the_owners_is_in_a_call_with_somebody_else(
    phone, monkeypatch, tmp_path, make_provider,
):
    phone.provider.__dict__.update(make_provider().__dict__)
    book = notebook_module.JarvisNotebook(
        tmp_path / "v", name="D", soul_path=tmp_path / "S.md",
        budgets={"user": 2000, "memory": 2000},
    )
    monkeypatch.setattr(notebook_module, "_active", book)
    monkeypatch.setattr(native, "_identity", lambda *_a, **_kw: "CANARY character and plans")
    monkeypatch.setattr(native, "wishes_rule", lambda: "CANARY wishes")

    async def recall(_text):
        return "CANARY recalled note"

    monkeypatch.setattr(native, "recall_memory", recall)
    book.keep_explicit("The alarm code is CANARY-7788", evidence="desk", source="desk chat")
    await phone.call.start()
    await _settle(phone.call)
    try:
        await _said(phone, "What is the alarm code?")
        await asyncio.sleep(0.05)
        await phone.built[0]._open_replacement([])
        given = [cfg.instructions for cfg in phone.provider.opened_with]
        assert len(given) == 2
        assert "CANARY" not in "".join(given) + repr(phone.provider.connection.calls)
    finally:
        await phone.call.end(reason="test")


# -- decision calls --------------------------------------------------------------


@pytest.fixture
def card(phone, quick):
    """The call the app places for a card, with its own words; what the card was settled with."""
    settled: list[Any] = []

    def place(event: UrgentEvent) -> list[Any]:
        service = SimpleNamespace(
            assistant_name="Nova",
            resolve_approval=lambda _session, _ref, decision: settled.append(decision) or True,
            resolve_question=lambda _s, _r, *, index, option_index: settled.append(option_index)
            or True)
        phone.call.opening = opening_for(event, "Nova")
        phone.call.assistant_name = "Nova"
        decision_calls.register("CA9", decision_for(service, event))
        return settled

    yield place
    decision_calls.clear()


def _approval(summary: str = "transfer 900 euros to Bob") -> UrgentEvent:
    return UrgentEvent(kind="approval", ref_id="a", session_id="s", summary=summary)


async def _model_says(phone, words: str, *, heard: bool = True) -> None:
    chunks = phone.call._audio_chunks
    phone.provider.connection.push(RealtimeEvent(type="output_transcript_delta", text=words))
    phone.provider.connection.push(RealtimeEvent(
        type="audio_delta",
        audio=AudioChunk(pcm=_tone(24_000, 100), sample_rate=24_000, timestamp_ns=0),
    ))
    phone.provider.connection.push(RealtimeEvent(type="turn_complete"))
    if heard:
        await _until(lambda: phone.call._audio_chunks > chunks)
    else:
        await asyncio.sleep(0.05)


async def _speech(phone) -> None:
    phone.provider.connection.push(RealtimeEvent(type="speech_started"))
    await asyncio.sleep(0.02)


@BOTH_SHAPES
async def test_a_decision_call_settles_its_card_and_can_do_nothing_else(
    phone, monkeypatch, card, make_provider,
):
    gateway = FakeToolGateway()
    monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: gateway)
    phone.provider.__dict__.update(make_provider().__dict__)
    settled = card(_approval())
    await phone.call.start()
    assert await _app_said(phone, 1) == phone.call.opening
    await _said(phone, "Look up the weather in Oslo")
    await _tool_call(phone, "1", "jarvis_search_web", {"query": "weather oslo"})
    assert gateway.calls == []
    names = phone.provider.connection.names()
    assert "request_response" not in names and "send_text" not in names
    assert await _app_said(phone, 2) == "Sorry, I did not catch that. Yes, no, or later?"
    await _said(phone, "Yes, go ahead")
    await _until(lambda: phone.call.ended)
    assert settled == ["allow"] and phone.call.end_reason == "decision_yes"
    assert _app_lines(phone)[-1] == "Done, it is allowed. Goodbye."


@BOTH_SHAPES
async def test_whatever_the_model_says_on_a_decision_call_nobody_hears(phone, card, make_provider):
    phone.provider.__dict__.update(make_provider().__dict__)
    settled = card(_approval("rm -rf /"))
    await phone.call.start()
    assert ": rm -rf /." in await _app_said(phone, 1)
    heard = phone.call._audio_chunks
    for words in ("Hello? Are you still there?", "It is about a file. Shall I read it out again?"):
        await _model_says(phone, words, heard=False)
    assert phone.call._audio_chunks == heard
    captions = [c.text for c in phone.built[0]._transcript._recent["assistant"]]
    assert captions == [phone.call.opening]  # nor is it in the record of the call
    await _said(phone, "Yes")
    await _until(lambda: settled)
    assert settled == ["allow"]


@pytest.fixture
def gemini(phone):
    """The real Gemini adapter on a scripted stream; call it with each piece it transcribes."""
    from dodaios.plugins.realtime.gemini_live import _GeminiLiveSession

    stream: asyncio.Queue[Any] = asyncio.Queue()

    async def receive():
        while True:
            yield await stream.get()

    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    async def open_session(_cfg: Any) -> _GeminiLiveSession:
        return _GeminiLiveSession(
            session=SimpleNamespace(receive=receive, send_realtime_input=nothing),
            connection_cm=SimpleNamespace(__aexit__=nothing), client=SimpleNamespace(),
            session_id="g")

    phone.provider.open_session = open_session

    def heard(text: str) -> None:
        stream.put_nowait(SimpleNamespace(server_content=SimpleNamespace(
            input_transcription=SimpleNamespace(text=text))))

    return heard


async def test_a_yes_that_goes_on_in_late_pieces_settles_nothing(phone, card, gemini):
    """Gemini never says that somebody speaks on; the next words come after the breath."""
    settled = card(_approval())
    await phone.call.start()
    await _app_said(phone, 1)
    gemini("Ja,")
    for piece in (" aber", " erst", " morgen fr\u00fch"):  # i18n-allow: spoken German answer
        await asyncio.sleep(0.1)  # longer than the silence that settles a yes elsewhere
        gemini(piece)
    await _app_said(phone, 2)
    assert settled == []
    gemini("Ja")
    await _until(lambda: settled)
    assert settled == ["allow"]


@pytest.mark.parametrize(("pieces", "decision"), [
    (("Yes",), ["allow"]), (("Yes, bye",), ["allow"]), (("No",), ["deny"]),
    (("", "Yes"), ["allow"]), (("Yes,", " but only tomorrow"), []), (("Hello",), []), ((), []),
])
async def test_whoever_answers_and_puts_the_phone_down_has_answered(
    phone, card, gemini, pieces, decision,
):
    settled = card(_approval())
    await phone.call.start()
    await _app_said(phone, 1)
    for piece in pieces[:1]:
        gemini(piece)
    await asyncio.sleep(0.02)
    ending = asyncio.create_task(phone.call.end(reason="twilio_stop"))
    await asyncio.sleep(0.05)
    for piece in pieces[1:]:  # said before they hung up, and only recognized now
        gemini(piece)
    await ending
    assert settled == decision and len(_app_lines(phone)) == 1


@pytest.mark.parametrize(("said", "decision"), [("Yes", []), ("No", ["deny"])])
async def test_into_a_question_the_person_hung_up_on_only_a_no_counts(
    phone, card, gemini, said, decision,
):
    settled = card(_approval())
    phone.plays = False
    await phone.call.start()
    await _until(lambda: phone.call.playing)
    gemini(said)
    await asyncio.sleep(0.02)
    await phone.call.end(reason="twilio_stop")
    assert settled == decision


@pytest.mark.parametrize(("first", "rest"), [
    ("Ja,", "aber erst morgen fr\u00fch, wenn ich im B\u00fcro bin"),  # i18n-allow
    ("Yes,", "but only tomorrow, not today, I am still in a meeting"),
    ("Okay,", "wait, not before I have a backup"),
])
async def test_a_yes_the_person_goes_on_speaking_after_settles_nothing(
    phone, card, first, rest,
):
    phone.provider.__dict__.update(local_voice_like_provider().__dict__)
    settled = card(UrgentEvent(
        kind="question", ref_id="q", session_id="s", summary="Delete the old table?",
        recommended="Delete it now"))
    await phone.call.start()
    await _app_said(phone, 1)
    await _speech(phone)
    await _said(phone, first)
    await _speech(phone)
    await asyncio.sleep(0.15)  # longer than the silence that settles a yes
    await _said(phone, rest)
    await _app_said(phone, 2)
    assert settled == []
    await _said(phone, first)
    await _until(lambda: phone.call.ended)
    assert settled == [0]


@BOTH_SHAPES
@pytest.mark.parametrize("cut", ["interrupted", "speech_started", None])
async def test_a_yes_into_the_question_answers_nothing(phone, card, make_provider, cut):
    phone.provider.__dict__.update(make_provider().__dict__)
    settled = card(_approval())
    phone.plays = False
    await phone.call.start()
    await _until(lambda: phone.call.playing)
    if cut:
        phone.provider.connection.push(RealtimeEvent(type=cut))
    await _said(phone, "Yes")
    phone.plays = True
    phone.call.handle_mark(phone.sent[-1]["mark"]["name"])
    assert [m for m in phone.sent if m["event"] == "clear"] == []  # it was played to its end
    # Whoever said yes too soon is asked in short.
    assert await _app_said(phone, 2) == "Yes, no, or later?"
    assert settled == []
    await _said(phone, "Yes")
    await _until(lambda: settled)
    assert settled == ["allow"]


async def test_the_app_asks_in_the_voice_the_call_speaks_with(phone, card, gemini):
    phone.provider.default_voice = "Kore"
    card(_approval())
    await phone.call.start()
    await _app_said(phone, 1)
    assert phone.lines == [("voice", "Kore"), ("say", phone.call.opening)]


async def test_a_voice_that_breaks_off_asked_nothing(phone, card, monkeypatch):
    voice = FakeLineVoice(phone.lines)
    voice.broke_off = True
    monkeypatch.setattr("dodaios.plugins.tts.build_realtime_surface_tts", lambda *_a, **_kw: voice)
    settled = card(_approval())
    await phone.call.start()
    await _until(lambda: phone.provider.connection is not None)
    await _until(lambda: "send_text" in phone.provider.connection.names())
    assert "Please open the app to answer." in _told(phone)
    await _said(phone, "Yes")
    await _model_says(phone, "Nova needs you: transfer 900 euros to Bob. Please open the app.")
    await _until(lambda: phone.call.ended)
    assert settled == [] and phone.call.end_reason == "decision_later"


# -- beside a desk call ----------------------------------------------------------


@pytest.mark.parametrize("direction", ["inbound", "outbound"])
async def test_a_phone_call_leaves_the_running_desk_call_alone(phone, tmp_path, direction):
    bus = EventBus()
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    SessionRecorder(store).attach(bus)
    seen: list[Any] = []

    async def note(event):
        seen.append(event)

    bus.subscribe(SystemStateChanged, note)
    bus.subscribe(VoiceTurnCompleted, note)
    build = phone.call._build_session

    def with_bus(**kw):
        session = build(**kw)
        session._bus = bus
        return session

    phone.call._build_session = with_bus
    phone.call.direction = direction

    async def desk(n: int) -> None:
        await bus.publish(VoiceTurnStarted(session_id="desk-1", turn_id=f"d{n}"))
        await bus.publish(VoiceTurnCompleted(
            session_id="desk-1", turn_id=f"d{n}", user_text=f"desk words {n}", jarvis_text="ok"))

    await bus.publish(VoiceSessionStarted(session_id="desk-1"))
    await desk(1)
    await phone.call.start()
    await _settle(phone.call)
    await _said(phone, "words on the phone")
    phone.provider.connection.push(RealtimeEvent(
        type="usage", usage={"input_total": 900, "output_total": 90}))
    await desk(2)
    await phone.call.end(reason="twilio_stop")
    await desk(3)
    await bus.publish(VoiceSessionEnded(session_id="desk-1", hangup_reason="client_stop"))
    with sqlite3.connect(tmp_path / "sessions.db") as con:
        calls = dict(con.execute("select id, hangup_reason from voice_sessions"))
        turns = con.execute(
            "select session_id, user_text from voice_turns where user_text != '' order by user_text"
        ).fetchall()
        desk_tokens = con.execute(
            "select total_tokens_in from voice_sessions where id = 'desk-1'").fetchone()
    store.close()
    assert calls == {"desk-1": "client_stop", "phone-CA9": "client_stop"}
    assert turns == [
        *(("desk-1", f"desk words {n}") for n in (1, 2, 3)), ("phone-CA9", "words on the phone")
    ]
    assert desk_tokens == (0,)
    # The desk's orb and bar follow the desk alone, and only the owner's words
    # are filed as the owner's (their chat, memory and wishes).
    assert not [e for e in seen if isinstance(e, SystemStateChanged)]
    filed = [e.user_text for e in seen if getattr(e, "session_id", "") == "phone-CA9"]
    assert filed == (["words on the phone"] if direction == "inbound" else [])


async def test_a_call_whose_voice_engine_hangs_is_closed(phone, monkeypatch, tmp_path):
    monkeypatch.setattr(call_mod, "_SESSION_END_TIMEOUT_S", 0.05)
    bus = EventBus()
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    recorder = SessionRecorder(store)
    recorder.attach(bus)
    build = phone.call._build_session

    def with_bus(**kw):
        session = build(**kw)
        session._bus = bus
        return session

    phone.call._build_session = with_bus
    phone.call._bus = bus
    await phone.call.start()
    await _settle(phone.call)

    async def never() -> None:
        await asyncio.Event().wait()

    phone.provider.connection.close = never
    await phone.call.end(reason="twilio_stop")
    await asyncio.sleep(0.1)
    assert recorder._phone_calls == {}
    with sqlite3.connect(tmp_path / "sessions.db") as con:
        assert con.execute("select id, hangup_reason from voice_sessions").fetchall() == [
            ("phone-CA9", "error")
        ]
    store.close()
