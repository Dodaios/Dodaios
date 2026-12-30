from __future__ import annotations

import asyncio
import json
import re
import tomllib
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain import provider_test
from dodaios.core import google_access as core_google_access
from dodaios.core.events import VoiceInputHeld, VoiceMuteChanged, VoiceSpeakerMuteChanged
from dodaios.core.google_access import (
    CallOptions,
    set_google_live_access,
    subscription_selected,
)
from dodaios.live import google_access
from dodaios.realtime import factory
from dodaios.speech import google_subscription_call
from dodaios.speech.google_voice_tools import GoogleVoiceTools, spoken_request, tool_catalog
from tests.fakes.fake_call_audio import FakeCallClient, FakeCallPipe, tone


def config(mode: str = "api_key", primary: str = "gemini-live") -> SimpleNamespace:
    return SimpleNamespace(
        brain=SimpleNamespace(
            realtime=SimpleNamespace(
                provider=primary,
                fallback_provider="vertex-live",
                fallback_provider_2="openai-live",
            )
        ),
        google=SimpleNamespace(live_access=mode),
    )


def test_saved_subscription_survives_reload_and_preserves_key_profile(tmp_path):
    p = tmp_path / "settings.toml"
    p.write_text(
        '[brain.realtime]\nprovider="openai-live"\nfallback_provider="vertex-live"\n'
        '[google]\nvertex_location="eu"\n',
        encoding="utf-8-sig",
    )
    set_google_live_access("subscription", path=p)
    saved = tomllib.loads(p.read_text(encoding="utf-8-sig"))
    assert saved["brain"]["realtime"] == {
        "provider": "gemini-live",
        "fallback_provider": "vertex-live",
    }
    assert saved["google"] == {"vertex_location": "eu", "live_access": "subscription"}
    set_google_live_access("api_key", path=p)
    assert tomllib.loads(p.read_text(encoding="utf-8-sig"))["google"]["live_access"] == "api_key"
    with pytest.raises(ValueError):
        set_google_live_access("other", path=p)


def test_subscription_never_resolves_a_key_or_cloud_fallback(monkeypatch):
    cfg = config("subscription")
    monkeypatch.setattr(factory, "get_secret_any", lambda *a: pytest.fail("read a paid key"))
    assert subscription_selected(cfg)
    assert factory._identified_provider_candidates(cfg) == []
    assert not factory.realtime_implicit_usage_fallback_allowed(cfg)
    assert not factory.realtime_requires_webrtc_offer(cfg)
    assert not subscription_selected(config())
    assert not subscription_selected(config("subscription", "openai-live"))


@pytest.mark.parametrize(
    ("outcome", "expected_status"),
    [
        ("eligible", provider_test.OK),
        ("missing_cli", provider_test.NOT_CONFIGURED),
        ("update_cli", provider_test.NOT_CONFIGURED),
        ("sign_in", provider_test.NOT_CONFIGURED),
        ("plan_required", provider_test.NO_CREDITS),
        ("quota_exhausted", provider_test.NO_CREDITS),
        ("unavailable", provider_test.UNREACHABLE),
    ],
)
async def test_provider_test_subscription_uses_plan_check_without_api_probe(
    monkeypatch, outcome: str, expected_status: str
):
    spec = SimpleNamespace(id="gemini-live", tier="realtime", auth_mode="api_key")
    cfg = config("subscription")

    async def fake_check() -> str:
        return outcome

    async def forbidden_probe(*_a: Any, **_kw: Any) -> float:
        pytest.fail("must not run paid realtime API-key probe in subscription mode")

    monkeypatch.setattr(google_access, "check_subscription", fake_check)
    monkeypatch.setattr(
        provider_test,
        "_is_credential_present",
        lambda *_a: pytest.fail("must not check API key credential in subscription mode"),
    )
    result = await provider_test.run_provider_test(spec, cfg, realtime_probe=forbidden_probe)
    assert result.provider == "gemini-live"
    assert result.status == expected_status


async def test_provider_test_subscription_maps_runtime_error_to_unreachable(monkeypatch):
    spec = SimpleNamespace(id="gemini-live", tier="realtime", auth_mode="api_key")
    cfg = config("subscription")

    async def failing_check() -> str:
        raise RuntimeError("pty unavailable")

    monkeypatch.setattr(google_access, "check_subscription", failing_check)
    result = await provider_test.run_provider_test(spec, cfg)
    assert result.status == provider_test.UNREACHABLE
    assert "pty unavailable" in result.detail


class _FakeBus:
    def __init__(self) -> None:
        self.handlers: dict[type, list[Any]] = {}

    def subscribe(self, kind: type, handler: Any) -> None:
        self.handlers.setdefault(kind, []).append(handler)

    def unsubscribe(self, kind: type, handler: Any) -> None:
        if kind in self.handlers and handler in self.handlers[kind]:
            self.handlers[kind].remove(handler)

    async def emit(self, event: Any) -> None:
        for handler in list(self.handlers.get(type(event), ())):
            await handler(event)


class _FakePipe(FakeCallPipe):
    def __init__(self, cfg: Any) -> None:
        super().__init__()
        self._config = cfg
        self._brain: Any = None
        self._bus = _FakeBus()
        self._hangup_event = asyncio.Event()
        self._current_voice_session_id = "call-123"
        self._active_realtime_provider = ""
        self._active_realtime_model = ""
        self._voice_engine_transitioning = True
        self._last_realtime_start_error: dict[str, Any] | None = None
        self.is_speaker_muted = False
        self._tts_volume = 1.0
        self.language = "en"
        self.transitions: list[str] = []
        self.turn_states: list[Any] = []
        self.cues = 0
        self.published: list[Any] = []
        self.sounded = 0
        #: Where the call notes the tools it ran (see ``_call_with``).
        self.tool_notes: list[list[tuple[int, str]]] = []

    def _start_listening_cue(self) -> None:
        self.cues += 1

    async def _publish_event(self, event: Any) -> None:
        self.published.append(event)

    async def _sound_disconnect(self) -> None:
        self.sounded += 1

    @property
    def is_muted(self) -> bool:
        return self._muted

    def _output_language(self, *_a: Any) -> str:
        return self.language

    def get_tts_volume(self) -> float:
        return self._tts_volume

    async def _transition(self, state: str) -> None:
        self.transitions.append(state)

    async def _set_turn_state(self, state: Any) -> None:
        self.turn_states.append(state)


async def test_run_subscription_call_missing_cli_reports_error_without_fallback(monkeypatch):
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: None)

    reason = await google_subscription_call.run_subscription_call(pipe)
    assert reason == pl.HANGUP_ERROR
    assert pipe._last_realtime_start_error is not None
    assert pipe._last_realtime_start_error["provider"] == "gemini-live"
    assert pipe.transitions == []


async def test_a_client_with_its_own_devices_is_muted_and_set_by_typing(monkeypatch):
    """A client that does not take the app's audio is driven as before."""
    from contextlib import asynccontextmanager

    from dodaios.speech import pipeline as pl

    cfg = config("subscription")
    cfg.google.live_voice = "Cleo"
    cfg.google.live_thinking_model = "gemini-4-neon-high"
    pipe = _FakePipe(cfg)
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        yield object()

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)

    mic_calls: list[bool] = []
    vol_calls: list[float] = []

    class _FakeControls:
        own_audio = False

        def mic(self, muted: bool) -> None:
            mic_calls.append(muted)

        def volume(self, value: float) -> None:
            vol_calls.append(value)

    started = asyncio.Event()

    async def fake_run_voice_client(
        _mgr: Any,
        _exe: str,
        report: Any,
        *,
        harness: Any = None,
        controls: Any = None,
        phase: Any = None,
        call: Any = None,
        volume: Any = None,
        audio: Any = None,
        record: Any = None,
        words: Any = None,
    ) -> None:
        assert harness is not None
        assert call == CallOptions(voice="Cleo", thinking_model="gemini-4-neon-high")
        # The app offered its own microphone and speaker, at full scale.
        assert audio is not None and audio.address
        assert volume == 1.0
        await asyncio.sleep(0.05)
        assert pipe.microphone.opened == 1
        controls(_FakeControls())
        # This client did not take them: the app's microphone is free again.
        await asyncio.sleep(0.05)
        assert pipe.microphone.closed == 1
        # Nothing is listening yet: the call stays on "connecting", without a cue.
        assert pipe.transitions == [pl._REALTIME_CONNECTING_STATE]
        assert pipe.cues == 0
        await report("active")
        await phase("listening")
        await phase("thinking")
        await phase("speaking")
        started.set()
        await asyncio.sleep(30)

    from dodaios.live import antigravity_handoff

    monkeypatch.setattr(antigravity_handoff, "run_voice_client", fake_run_voice_client)

    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(started.wait(), timeout=2.0)

    assert pipe._active_realtime_provider == "gemini-live"
    assert pipe._voice_engine_transitioning is False
    assert pipe.transitions == [pl._REALTIME_CONNECTING_STATE, "LISTENING"]
    assert pipe.cues == 1
    assert pipe.turn_states == [
        pl.TurnTakingState.LISTENING,
        pl.TurnTakingState.PROCESSING,
        pl.TurnTakingState.JARVIS_SPEAKING,
    ]

    await pipe._bus.emit(VoiceMuteChanged(muted=True))
    await pipe._bus.emit(VoiceInputHeld(held=True))
    await pipe._bus.emit(VoiceSpeakerMuteChanged(muted=True, volume=0.5))
    await pipe._bus.emit(VoiceSpeakerMuteChanged(muted=False, volume=0.4))
    assert mic_calls == [False, True, True]
    # Only the person's own changes during the call are typed into the client.
    assert vol_calls == [0, 0.4]

    pipe._hangup_event.set()
    reason = await asyncio.wait_for(task, timeout=2.0)
    assert reason == pl.HANGUP_HOTKEY
    assert all(not hs for hs in pipe._bus.handlers.values())


@pytest.mark.parametrize(
    ("bridged", "muted", "app_volume", "while_starting", "started_at", "typed"),
    [
        # Another microphone server carries the call: the client plays by itself
        # and starts at the app's volume, so nothing is typed.
        (True, True, 1.0, None, 0.0, []),
        (True, False, 0.6, None, 0.6, []),
        # Switched back on while the client was still starting.
        (True, True, 0.6, False, 0.0, [0.6]),
        (True, False, 1.0, True, 1.0, [0.0]),
        # The app offered its own speaker (full scale) and the client plays by
        # itself after all: the app's volume is typed, and put back afterwards.
        (False, False, 1.0, None, 1.0, []),
        (False, False, 0.6, None, 1.0, [0.6]),
        (False, True, 0.6, None, 1.0, [0.0]),
    ],
)
async def test_a_client_that_plays_by_itself_gets_the_apps_speaker_volume(
    monkeypatch, bridged, muted, app_volume, while_starting, started_at, typed,
):
    """The client keeps a typed volume for good: a later call stayed silent."""
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff

    if bridged:
        monkeypatch.setenv("ANTIGRAVITY_MIC", "127.0.0.1:4713")
    else:
        monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    pipe = _FakePipe(config("subscription"))
    pipe.is_speaker_muted = muted
    pipe._tts_volume = app_volume
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")
    started: list[float] = []
    volumes: list[float] = []

    class _Controls:
        own_audio = False

        def mic(self, muted: bool) -> None:
            return None

        def volume(self, value: float) -> None:
            volumes.append(value)

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        yield object()

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        started.append(options["volume"])
        assert (options["audio"] is None) is bridged
        if while_starting is not None:
            pipe.is_speaker_muted = while_starting
        options["controls"](_Controls())
        await report("ended")

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", client)

    await google_subscription_call.run_subscription_call(pipe)
    assert started == [started_at]
    assert volumes == typed


@pytest.fixture
def no_bridge(monkeypatch):
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)


def _call_with(monkeypatch, pipe: _FakePipe, client: Any) -> dict[str, Any]:
    """Run ``client`` in place of the hand-over; returns what the tools were opened with."""
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff

    opened: dict[str, Any] = {}
    used: list[list[tuple[int, str]]] = pipe.tool_notes

    @asynccontextmanager
    async def fake_open(_cfg: Any, _call_id: str, language: str, **options: Any):
        opened.update(language=language, basis=options["basis"])
        # The tools the call runs are noted in the caller's own list.
        used.append(options["used"])
        yield object()

    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")
    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", client)
    return opened


class _OwnAudio:
    """The controls of a client that took the app's microphone and speaker."""

    own_audio = True

    def __init__(self) -> None:
        self.typed: list[Any] = []

    def mic(self, muted: bool) -> None:
        self.typed.append(("mic", muted))

    def volume(self, value: float) -> None:
        self.typed.append(("volume", value))


async def test_the_call_is_heard_and_played_by_the_apps_own_devices(monkeypatch, no_bridge):
    """Left to its own recording, the client reached Google as sound without words."""
    from dodaios.live import client_audio
    from dodaios.speech import pipeline as pl

    monkeypatch.setattr(client_audio, "_HELLO_WAIT", 0.05)
    monkeypatch.setattr(client_audio, "_ANSWER_GAP", 0.1)
    cfg = config("subscription")
    # Talking over the answer is on: nothing is held back while the voice plays.
    cfg.google.live_interruptions = True
    pipe = _FakePipe(cfg)
    pipe._tts_volume = 0.6
    controls = _OwnAudio()
    wire: list[FakeCallClient] = []
    started: list[float] = []
    listening = asyncio.Event()

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        started.append(options["volume"])
        line = FakeCallClient(options["audio"].address)
        wire.append(line)
        await line.open_microphone()
        await line.open_speaker()
        await options["audio"].taken.wait()
        # Said while the client still starts: nobody would answer it.
        pipe.microphone.say(tone(0.02, 1000))
        await asyncio.sleep(0.1)
        options["controls"](controls)
        await report("active")
        listening.set()
        await asyncio.Event().wait()

    _call_with(monkeypatch, pipe, client)
    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(listening.wait(), 3)
    line = wire[0]

    # The app's speaker plays the voice at the app's volume, so the client sends full scale.
    assert started == [1.0]
    # The call opened a microphone of its own, as every call without a wake word does.
    assert pipe.microphone.buffers == [None]
    pipe.microphone.say(tone(0.02, 2000))
    assert await line.heard_voice() + await line.heard(320) == tone(0.02, 2000)

    await line.say(b"\x10\x00" * 2400)
    async with asyncio.timeout(3):
        while pipe._player.pcm != b"\x10\x00" * 2400:  # noqa: ASYNC110 - a plain list
            await asyncio.sleep(0.01)

    # Mute, a dictation and the speaker switch act on the app's devices: no key
    # and no command goes to the client, which would keep a typed volume for good.
    await pipe._bus.emit(VoiceInputHeld(held=True))
    pipe.microphone.say(tone(0.02, 3000))
    await asyncio.sleep(0.1)
    await pipe._bus.emit(VoiceInputHeld(held=False))
    pipe._muted = True
    await pipe._bus.emit(VoiceMuteChanged(muted=True))
    pipe.microphone.say(tone(0.02, 4000))
    await asyncio.sleep(0.1)
    pipe._muted = False
    await pipe._bus.emit(VoiceMuteChanged(muted=False))
    await pipe._bus.emit(VoiceSpeakerMuteChanged(muted=True, volume=0.6))
    pipe.microphone.say(tone(0.02, 5000))
    # What was said during the dictation and while muted never reached the client.
    assert await line.heard_voice() == tone(0.01, 5000)
    assert controls.typed == []

    pipe._hangup_event.set()
    assert await asyncio.wait_for(task, 3) == pl.HANGUP_HOTKEY
    # Silence and a closed microphone at once, whatever the client still does.
    assert pipe.microphone.closed == 1
    await line.say(b"\x20\x00" * 2400)
    await asyncio.sleep(0.2)
    assert pipe._player.pcm == b"\x10\x00" * 2400
    await line.close()


@pytest.mark.parametrize("interruptions", [True, False])
async def test_the_persons_choice_about_talking_over_reaches_the_microphone(
    monkeypatch, no_bridge, interruptions,
):
    """Without it the microphone is closed while the answer plays (no echo on speakers)."""
    from dodaios.speech import google_call_audio

    built: list[bool] = []

    class Recorded(google_call_audio.CallAudio):
        def __init__(self, pipe: Any, *, interruptions: bool, server: Any = None) -> None:
            built.append(interruptions)
            super().__init__(pipe, interruptions=interruptions, server=server)

    monkeypatch.setattr(google_call_audio, "CallAudio", Recorded)
    cfg = config("subscription")
    cfg.google.live_interruptions = interruptions
    pipe = _FakePipe(cfg)

    async def client(_mgr: Any, _exe: str, report: Any, **_options: Any) -> None:
        await report("ended")

    _call_with(monkeypatch, pipe, client)

    await google_subscription_call.run_subscription_call(pipe)

    assert built == [interruptions]


async def test_a_call_whose_microphone_is_lost_ends_with_the_reason(monkeypatch, no_bridge):
    """Without a microphone the call would go on in silence."""
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    closed: list[str] = []

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        options["controls"](_OwnAudio())
        await report("active")
        pipe.microphone.fail(RuntimeError("the microphone permission was taken away"))
        try:
            await asyncio.Event().wait()
        finally:
            closed.append("client")

    _call_with(monkeypatch, pipe, client)

    reason = await asyncio.wait_for(google_subscription_call.run_subscription_call(pipe), 3)

    assert reason == pl.HANGUP_ERROR
    assert closed == ["client"]
    assert pipe._last_realtime_start_error["message"]
    assert "microphone" in pipe._last_realtime_start_error["message"].lower()


async def test_a_call_without_an_address_to_offer_uses_the_clients_devices(
    monkeypatch, no_bridge,
):
    from dodaios.speech import google_call_audio

    async def no_address(_self: Any) -> str:
        raise OSError("no loopback address")

    monkeypatch.setattr(google_call_audio.CallAudio, "start", no_address)
    pipe = _FakePipe(config("subscription"))
    pipe._tts_volume = 0.6
    seen: dict[str, Any] = {}

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        seen.update(audio=options["audio"], volume=options["volume"])
        await report("ended")

    _call_with(monkeypatch, pipe, client)

    await google_subscription_call.run_subscription_call(pipe)

    assert seen == {"audio": None, "volume": 0.6}


@pytest.mark.parametrize(
    ("pin", "running", "chat", "default", "language", "basis"),
    [
        # A reply language the person chose decides, whatever was spoken before.
        ("de", "en", "es", "de", "de", "chosen"),
        # The conversation running in this app.
        ("auto", "de", "es", "de", "de", "spoken"),
        # After a restart: the person's own sentences in the chat the call continues.
        ("auto", "", "de", "en", "de", "spoken"),
        (None, "", "tr", "en", "tr", "spoken"),
        # Nothing known: the resolver's default, and the voice follows the person.
        ("auto", "", "", "en", "en", "default"),
    ],
)
async def test_the_call_opens_in_the_language_the_person_speaks(
    monkeypatch, no_bridge, pin, running, chat, default, language, basis,
):
    """A German speaker was greeted in English after every restart of the app."""
    from dodaios.agent_chat import app_service

    asked: list[Any] = []

    def spoken(reply_language: Any = None) -> str:
        asked.append(reply_language)
        return chat

    monkeypatch.setattr(app_service, "current_voice_language", spoken)
    cfg = config("subscription")
    cfg.brain.reply_language = pin
    pipe = _FakePipe(cfg)
    pipe.language = default
    pipe._brain = SimpleNamespace(reply_language=pin, conversation_language=running)

    async def client(_mgr: Any, _exe: str, report: Any, **_options: Any) -> None:
        await report("ended")

    opened = _call_with(monkeypatch, pipe, client)

    await google_subscription_call.run_subscription_call(pipe)

    assert opened == {"language": language, "basis": basis}
    # The chat is read only when nothing nearer says which language it is.
    assert asked == ([] if basis == "chosen" or running else [pin])


async def test_a_chat_that_cannot_be_read_does_not_hold_the_call(monkeypatch, no_bridge):
    from dodaios.agent_chat import app_service

    def broken(_reply_language: Any = None) -> str:
        raise RuntimeError("the chat store is locked")

    monkeypatch.setattr(app_service, "current_voice_language", broken)
    cfg = config("subscription")
    cfg.brain.reply_language = "auto"
    pipe = _FakePipe(cfg)

    async def client(_mgr: Any, _exe: str, report: Any, **_options: Any) -> None:
        await report("ended")

    opened = _call_with(monkeypatch, pipe, client)

    await google_subscription_call.run_subscription_call(pipe)

    assert opened == {"language": "en", "basis": "default"}


async def test_a_hang_up_ends_the_call_for_the_person_at_once(monkeypatch):
    """The client needs seconds to say goodbye. For the person the call is over
    when they hang up: its surface goes and its end is sounded, and the call
    itself waits a bounded moment for the record, never for the client."""
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff
    from dodaios.speech import pipeline as pl

    monkeypatch.setattr(google_subscription_call, "_RECORD_WAIT_S", 1.0)
    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")
    opened = asyncio.Event()
    released = asyncio.Event()
    closed: list[str] = []

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        try:
            yield object()
        finally:
            closed.append("tools")

    async def slow_to_close(_mgr: Any, _exe: str, report: Any, **_kw: Any) -> None:
        await report("active")
        opened.set()
        try:
            await asyncio.Event().wait()
        finally:
            await released.wait()
            closed.append("client")

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", slow_to_close)

    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(opened.wait(), timeout=2.0)
    pipe._hangup_event.set()
    async with asyncio.timeout(2):
        while not pipe.sounded:  # noqa: ASYNC110 - the fake counts in a plain field
            await asyncio.sleep(0.01)
    # Over for the person, although the call has not returned yet.
    assert pipe.turn_states[-1] is pl.TurnTakingState.IDLE
    assert not task.done()

    assert await asyncio.wait_for(task, timeout=4.0) == pl.HANGUP_HOTKEY
    assert closed == []
    from dodaios.core.events import RealtimeSessionReady

    assert [type(event) for event in pipe.published] == [RealtimeSessionReady]
    assert pipe.sounded == 1
    assert all(not handlers for handlers in pipe._bus.handlers.values())
    # The client is kept until it has hung up, then its tools are closed too.
    assert len(google_subscription_call._closing) == 1
    released.set()
    async with asyncio.timeout(2):
        while google_subscription_call._closing:  # noqa: ASYNC110 - a done-callback empties it
            await asyncio.sleep(0.01)
    assert closed == ["client", "tools"]


def _said() -> tuple[Any, ...]:
    from dodaios.live.client_record import Turn

    return (
        Turn("Wie viel ist zwei plus zwei?", "Zwei plus zwei ist vier.",  # i18n-allow
             1_000, 2_000),
        Turn("Und schick Anna die Liste.", "Ich schicke sie. Erledigt.",  # i18n-allow
             3_000, 9_000, handed_over=True),
    )


async def test_what_was_said_is_filed_before_the_call_is_over(monkeypatch, no_bridge):
    """The chat's recap said that no conversation was recorded, after every call:
    the client keeps the words to itself until its voice chat stops."""
    from dodaios.core.events import (
        RealtimeSessionReady,
        VoiceTranscriptUpdated,
        VoiceTurnCompleted,
        VoiceTurnStarted,
    )
    from dodaios.speech import pipeline as pl

    cfg = config("subscription")
    pipe = _FakePipe(cfg)
    pipe.language = "de"
    pipe._brain = SimpleNamespace(reply_language="auto", conversation_language="de")
    listening = asyncio.Event()

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        options["controls"](SimpleNamespace(own_audio=True, model="Gemini account model"))
        await report("active")
        listening.set()
        try:
            await asyncio.Event().wait()
        finally:
            # A tool of the app ran while the second request was being worked on.
            pipe.tool_notes[0].extend([(5_000, "send_mail"), (4_000, "contact_lookup")])
            await asyncio.sleep(0.1)  # the client writes its record a moment later
            options["record"](_said())
            await asyncio.sleep(0.5)  # ... and takes longer still to leave

    _call_with(monkeypatch, pipe, client)
    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(listening.wait(), 2)
    pipe._hangup_event.set()

    assert await asyncio.wait_for(task, 2) == pl.HANGUP_HOTKEY
    # Filed before the call returned: turns that come after its end are filed nowhere.
    captions = [event for event in pipe.published if isinstance(event, VoiceTranscriptUpdated)]
    ready = pipe.published.pop(0)
    assert isinstance(ready, RealtimeSessionReady) and ready.model == "Gemini account model"
    pipe.published = [event for event in pipe.published if event not in captions]
    kinds = [type(event) for event in pipe.published]
    assert kinds == [VoiceTurnStarted, VoiceTurnCompleted, VoiceTurnStarted, VoiceTurnCompleted]
    first, second = pipe.published[1], pipe.published[3]
    # The call's captions end as exactly what the client wrote down.
    assert [(c.role, c.text) for c in captions][:2] == [
        ("user", first.user_text), ("assistant", first.jarvis_text),
    ]
    assert (first.user_text, first.jarvis_text) == (
        "Wie viel ist zwei plus zwei?", "Zwei plus zwei ist vier.",  # i18n-allow
    )
    assert (first.session_id, first.turn_id, second.turn_id) == (
        "call-123", "call-123-1", "call-123-2",
    )
    assert pipe.published[0].turn_index == 0 and pipe.published[2].turn_index == 1
    assert (first.user_lang, first.jarvis_lang) == ("de", "de")
    assert (first.provider, first.model, first.tier) == ("gemini-live", ready.model, "realtime")
    # At the times the client recorded, not at the end of the call.
    assert [event.timestamp_ns for event in pipe.published] == [1_000, 2_000, 3_000, 9_000]
    # The next typed turn can tell a call that did something from one that only talked.
    assert first.tool_calls == ()
    assert second.tool_calls == ("contact_lookup", "send_mail")
    assert pipe.turn_states[-1] is pl.TurnTakingState.IDLE
    assert pipe.sounded == 1


async def test_a_call_the_client_ended_files_its_text_without_a_second_goodbye(
    monkeypatch, no_bridge,
):
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        await report("active")
        await report("ended")
        options["record"](_said())

    _call_with(monkeypatch, pipe, client)

    assert await google_subscription_call.run_subscription_call(pipe) == pl.HANGUP_HOTKEY
    assert [event.turn_id for event in pipe.published if hasattr(event, "turn_id")] == [
        "call-123-1", "call-123-1", "call-123-2", "call-123-2",
    ]
    # The session's own end sounds it and takes the surface away, as for every call.
    assert pipe.sounded == 0
    assert pl.TurnTakingState.IDLE not in pipe.turn_states


async def test_a_hang_up_before_the_line_opened_waits_for_no_record(monkeypatch, no_bridge):
    from dodaios.speech import pipeline as pl

    monkeypatch.setattr(google_subscription_call, "_RECORD_WAIT_S", 30.0)
    pipe = _FakePipe(config("subscription"))
    starting = asyncio.Event()
    released = asyncio.Event()

    async def client(_mgr: Any, _exe: str, _report: Any, **_options: Any) -> None:
        starting.set()
        try:
            await asyncio.Event().wait()
        finally:
            await released.wait()

    _call_with(monkeypatch, pipe, client)
    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(starting.wait(), 2)
    pipe._hangup_event.set()

    assert await asyncio.wait_for(task, 2) == pl.HANGUP_HOTKEY
    assert pipe.published == [] and pipe.sounded == 0
    released.set()
    async with asyncio.timeout(2):
        while google_subscription_call._closing:  # noqa: ASYNC110 - a done-callback empties it
            await asyncio.sleep(0.01)


def test_a_tool_belongs_to_the_turn_that_had_begun_when_it_returned():
    turns = _said()
    tools_of = google_subscription_call._tools_of
    assert tools_of(turns, []) == [(), ()]
    assert tools_of(turns, [(1_500, "weather"), (8_000, "send_mail"), (3_000, "send_mail")]) == [
        ("weather",), ("send_mail",),
    ]
    # Before anybody spoke (a clock that is off): the first turn, never lost.
    assert tools_of(turns, [(10, "weather")]) == [("weather",), ()]
    # A call nobody spoke in has no turn to carry them.
    assert tools_of((), [(10, "weather")]) == []


async def test_a_call_that_never_opens_gives_no_cue_and_names_the_reason(monkeypatch):
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        yield object()

    async def refused(_mgr: Any, _exe: str, report: Any, **_kw: Any) -> None:
        await report("quota_exhausted")

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", refused)

    assert await google_subscription_call.run_subscription_call(pipe) == pl.HANGUP_ERROR
    assert pipe.cues == 0
    assert pipe.transitions == [pl._REALTIME_CONNECTING_STATE]
    assert pipe._last_realtime_start_error["provider"] == "gemini-live"
    assert pipe._last_realtime_start_error["message"]


class _FakeBridge:
    """Stands in for the app's tool gateway: one read and one action."""

    declarations = (
        {
            "name": "get_weather",
            "description": "Read the weather\nfor one city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string"},
                    "unit": {"type": "string", "enum": ["c", "f"]},
                },
                "required": ["city"],
            },
        },
        {
            "name": "send_mail",
            "description": "Send a mail.",
            "parameters": {"type": "object", "properties": {"to": {"type": "string"}}},
        },
    )

    def __init__(self) -> None:
        self.executed: list[tuple[str, dict[str, Any], str]] = []

    def allows_unprompted_read(self, name: str) -> bool:
        return name == "get_weather"

    async def execute_client_tool(
        self, name: str, arguments: dict[str, Any], *, client_prompt: str = ""
    ) -> tuple[str, dict[str, Any]]:
        self.executed.append((name, arguments, client_prompt))
        return name, {"success": True, "keyword": "Zitronenfalter"}


def _briefing(*lines: str) -> str:
    """What the client hands its thinking model in a call."""
    return (
        "<voice_instructions>Complete the task for the agent.</voice_instructions>\n"
        "<talker_agent_context>\n" + "\n".join(lines) + "\n</talker_agent_context>"
    )


def _hook_note(tool: str, said: str, server: str = "dodaios") -> str:
    """The client's own note about the tool call it is about to make."""
    return json.dumps({
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {"ServerName": server, "ToolName": tool, "Arguments": {}},
        },
        "lastUserInput": said,
    })


async def test_google_voice_tools_auth_admit_invoke_and_revoke(tmp_path, monkeypatch):
    from dodaios.live import identity

    bridge = _FakeBridge()
    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", bridge)
    tools.url = "http://127.0.0.1:9999/mcp"

    # Refused before admit
    before = await tools.invoke("get_weather", {})
    assert before["success"] is False

    workspace = tmp_path / "conversation"
    workspace.mkdir()
    opts: dict[str, Any] = {"agentMode": "plan", "toolPermission": "strict"}
    tools.configure(workspace, opts)
    # Every declared tool is allowed in the client: its own question about a
    # tool is drawn in a window nobody sees and left the call waiting for good.
    # The app's approval card stays the gate for a tool that changes something.
    assert opts["permissions"]["allow"] == [
        "mcp(dodaios/get_call_context)",
        "mcp(dodaios/end_call)",
        "mcp(dodaios/get_weather)",
        "mcp(dodaios/send_mail)",
    ]
    assert {
        "command(*)",
        "write_file(*)",
        "read_file(*)",
        "edit_file(*)",
    }.issubset(opts["permissions"]["deny"])
    # Plan mode drafted a plan instead of calling a tool.
    assert opts["agentMode"] == ""
    rules = (workspace / "AGENTS.md").read_text(encoding="utf-8")
    assert "call_mcp_tool" in rules
    assert "- get_weather(city: string, unit?: c|f): Read the weather for one city." in rules
    assert "- send_mail(to?: string): Send a mail." in rules
    assert "Identity rules" not in rules

    await tools.admit(workspace)
    admitted = (workspace / "AGENTS.md").read_text(encoding="utf-8")
    # Who the assistant is comes before the tools: the client reads only the
    # first 24,000 bytes of the file, and the list of tools is the long part.
    assert "\nIdentity rules\n\n## Tools\n- get_weather(" in admitted
    assert admitted.endswith("- send_mail(to?: string): Send a mail.\n")
    ctx = await tools.invoke("get_call_context", {})
    assert ctx == {"success": True, "context": "Identity rules", "language": "de"}

    # Undeclared tool is rejected
    bad = await tools.invoke("delete_everything", {})
    assert bad["success"] is False

    # The client's hook runs in the folder that holds hooks.json and names the
    # client's own tool; the person's words reach the app's checks from there.
    hooks = json.loads((workspace / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    hook = hooks["dodaios-request"]["PreToolUse"][0]
    assert re.fullmatch(hook["matcher"], "call_mcp_tool")
    assert hook["hooks"][0]["command"].endswith("> tool-request.json")
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note("get_weather", _briefing(
            '[12:00:01] user: "What is the weather like in Berlin?"',
            '[12:00:02] talker: "Let me look."',
        )),
        encoding="utf-8",
    )
    ok = await tools.invoke("get_weather", {"city": "Berlin"})
    assert ok == {"success": True, "keyword": "Zitronenfalter"}
    assert bridge.executed == [
        ("get_weather", {"city": "Berlin"}, "What is the weather like in Berlin?"),
    ]

    # Unauthorized HTTP call is rejected with 403
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await tools(
        {"type": "http", "path": "/mcp", "query_string": b"", "headers": []},
        receive,
        send,
    )
    assert sent[0]["status"] == 403

    # Revoked session refuses further tool calls
    tools.revoke()
    after = await tools.invoke("get_weather", {})
    assert after["success"] is False


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        # A note about another tool or another server says nothing about this call.
        (_hook_note("send_mail", "Schick die Mail"), ""),
        (_hook_note("get_weather", "Wetter?", server="other"), ""),
        (json.dumps({"toolCall": {"name": "run_command"}, "lastUserInput": "Wetter?"}), ""),
        ("not json", ""),
        # A typed request has no briefing around it and counts as it is.
        (_hook_note("get_weather", "Wetter in Berlin?"), "Wetter in Berlin?"),
        # The older direct tool names still count.
        (
            json.dumps({"toolCall": {"name": "mcp__dodaios__get_weather"}, "lastUserInput": "Hi"}),
            "Hi",
        ),
    ],
)
async def test_only_the_note_about_this_very_tool_call_carries_the_persons_words(
    tmp_path, monkeypatch, note, expected
):
    from dodaios.live import identity

    bridge = _FakeBridge()
    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", bridge)
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)
    (workspace / ".agents" / "tool-request.json").write_text(note, encoding="utf-8")
    await tools.invoke("get_weather", {})
    assert bridge.executed == [("get_weather", {}, expected)]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # The voice's filler sentence comes after the request and is not part of it.
        (
            ('[1] user: "Switch the office light on."', '[2] talker: "Will do."'),
            "Switch the office light on.",
        ),
        # Only what the person said since the assistant last spoke is the request.
        (
            (
                '[1] user: "Start an agent for the tax return."',
                '[2] talker: "Done."',
                '[3] user: "And what will the"',
                '[4] user: "weather be tomorrow?"',
            ),
            "And what will the weather be tomorrow?",
        ),
        # A briefing without the person's words grants no request at all.
        (('[1] talker: "Hello, this is Nova."',), ""),
    ],
)
def test_the_request_is_what_the_person_said_last_not_the_briefing(lines, expected):
    text = _briefing(*lines)
    assert spoken_request(text) == expected
    # The briefing's own wording must never pass for the person's request.
    assert "agent" not in spoken_request(_briefing('[1] user: "What time is it?"'))
    assert spoken_request("What time is it?") == "What time is it?"


def test_the_tool_list_spares_the_model_a_lookup():
    assert tool_catalog(()) == ""
    listed = tool_catalog(_FakeBridge.declarations)
    assert listed.splitlines()[1:] == [
        "## Tools",
        "- get_weather(city: string, unit?: c|f): Read the weather for one city.",
        "- send_mail(to?: string): Send a mail.",
    ]


async def test_the_first_message_names_the_assistant_the_language_and_the_persons_rules(
    tmp_path, monkeypatch
):
    """The client's voice knows only the conversation: it introduced itself
    under the client's own name, in English, whatever the rules file said."""
    from dodaios.live import identity

    cfg = config("subscription")
    cfg.trigger = SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Nova"))
    cfg.google.live_instructions = "Keep  it short.\nNo filler phrases."
    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(cfg, "call-1", "de", _FakeBridge())
    opening = tools.opening()
    assert "you are Dodaios" in opening
    assert "say everything in German" in opening
    assert "The person's rules for calls: Keep it short. No filler phrases. " in opening
    # The greeting comes from the German catalog: the reply language is German.
    assert opening.endswith("Hallo, hier ist Dodaios. Was kann ich für dich tun?")  # i18n-allow

    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)
    rules = (workspace / "AGENTS.md").read_text(encoding="utf-8")
    assert (
        "\nIdentity rules\n\n## The person's rules for calls\nKeep  it short.\n"
        "No filler phrases.\n\n## Tools\n"
    ) in rules

    plain = GoogleVoiceTools(config("subscription"), "call-2", "en", _FakeBridge())
    assert "rules for calls" not in plain.opening()
    assert "say everything in English" in plain.opening()


def test_the_first_message_says_how_sure_the_language_is():
    """Nobody has spoken when the voice is told which language to use."""
    cfg = config("subscription")
    cfg.trigger = SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Nova"))

    # The person's conversation so far was German: German from the first word
    # (told only how to greet, the voice answered a German question in English),
    # and it follows them when they speak another language in the call.
    spoken = GoogleVoiceTools(cfg, "call-1", "de", _FakeBridge(), basis="spoken").opening()
    assert "say everything in German, from your first word." in spoken
    assert "Only when the person clearly speaks another language to you" in spoken
    assert spoken.endswith(
        "exactly this sentence and nothing else: "
        "Hallo, hier ist Dodaios. Was kann ich für dich tun?"  # i18n-allow
    )

    # A language the person chose is not up for change.
    chosen = GoogleVoiceTools(cfg, "call-2", "de", _FakeBridge(), basis="chosen").opening()
    assert "The person speaks German: say everything in German. " in chosen
    assert "another language" not in chosen

    # Nothing is known: told "the person speaks English", the voice greeted a
    # German speaker in English and was held to it.
    unknown = GoogleVoiceTools(cfg, "call-3", "en", _FakeBridge(), basis="default").opening()
    assert "It is not known which language the person speaks." in unknown
    assert "say everything in the language the person speaks to you" in unknown
    assert "The person speaks English" not in unknown

    # No greeting is written in Turkish: the voice says ours in the person's language.
    other = GoogleVoiceTools(cfg, "call-4", "tr", _FakeBridge(), basis="spoken").opening()
    assert "say everything in Turkish, from your first word." in other
    assert other.endswith(
        "with only this sentence, said in Turkish: Hi, this is Dodaios. What can I do for you?"
    )


def _many_tools(count: int, description: str) -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "name": f"tool_{index:03d}",
            "description": description,
            "parameters": {"type": "object", "properties": {"what": {"type": "string"}}},
        }
        for index in range(count)
    )


async def test_the_rule_file_stays_inside_what_the_client_reads_of_it(
    tmp_path, monkeypatch, caplog,
):
    """The client reads 24,000 bytes of a rule file and drops the rest without
    telling the model. With every tool of a real install the file was 43 KB:
    the thinking model never saw who it is, nor two fifths of the tools."""
    import logging

    from dodaios.live import identity
    from dodaios.speech import google_voice_tools

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "You are Nova.\n" + "x" * 4000)
    bridge = _FakeBridge()
    bridge.declarations = _many_tools(
        130, "Reads one thing of the person's own and says what it found, in full detail. " * 3,
    )
    cfg = config("subscription")
    cfg.google.live_instructions = "Keep it short."
    tools = GoogleVoiceTools(cfg, "call-1", "de", bridge)
    tools.url = "http://127.0.0.1:9999/mcp"
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    with caplog.at_level(logging.INFO, logger=google_voice_tools.__name__):
        await tools.admit(workspace)

    rules = (workspace / "AGENTS.md").read_bytes()
    assert len(rules) <= 24_000
    # The bytes that were fitted are the bytes on disk, on every system.
    assert b"\r" not in rules
    text = rules.decode("utf-8")
    # Everything the model must know is whole, in this order,
    assert text.index("You are Nova.") < text.index("Keep it short.") < text.index("## Tools")
    assert "x" * 4000 in text
    # every tool is still named with its arguments,
    lines = [line for line in text.split("## Tools\n", 1)[1].splitlines() if line]
    assert len(lines) == 130
    assert all(line.startswith(f"- tool_{index:03d}(what?: string)") for index, line in
               enumerate(lines))
    # and each description is as long as fits, cut at a word.
    said = {line.split("): ", 1)[1] for line in lines}
    assert len(said) == 1
    kept = said.pop()
    assert 20 < len(kept) < 240
    assert "Reads one thing of the person's own and says what it found".startswith(kept[:20])
    assert not kept.endswith(("Rea", "perso", "sa"))
    assert "shortened" in caplog.text


def test_a_list_of_tools_that_fits_is_left_whole():
    from dodaios.speech import google_voice_tools

    items = _many_tools(3, "Reads one thing. " * 30)
    whole = tool_catalog(items)
    assert tool_catalog(items, 100_000) == whole
    # 240 characters of each description at most, never half a word.
    assert all(len(line.split("): ", 1)[1]) <= 240 for line in whole.splitlines()[2:])
    assert whole.splitlines()[2].endswith("Reads one thing.")
    assert google_voice_tools._RULES_FILE_BYTES == 24_000


def test_tools_that_do_not_even_fit_by_name_are_counted_not_dropped_in_silence():
    items = _many_tools(40, "Reads one thing.")
    names_only = "\n## Tools\n" + "".join(f"- tool_{i:03d}(what?: string)\n" for i in range(40))
    assert tool_catalog(items, len(names_only.encode())) == names_only
    cut = tool_catalog(items, 600)
    assert len(cut.encode()) <= 600
    listed = [line for line in cut.splitlines() if line.startswith("- tool_")]
    assert 0 < len(listed) < 40
    assert cut.endswith(
        f"- {40 - len(listed)} more tools are not listed here: read a tool's schema file "
        "before you call one of them.\n"
    )
    # No room at all: no list, rather than a heading over nothing.
    assert tool_catalog(items, 5) == ""
    assert tool_catalog((), 600) == ""


async def test_rules_longer_than_the_client_reads_are_named(tmp_path, monkeypatch, caplog):
    import logging

    from dodaios.live import identity
    from dodaios.speech import google_voice_tools

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "y" * 30_000)
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", _FakeBridge())
    tools.url = "http://127.0.0.1:9999/mcp"
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    with caplog.at_level(logging.WARNING, logger=google_voice_tools.__name__):
        await tools.admit(workspace)
    assert "longer than the client reads" in caplog.text
    # Who the assistant is still comes first; the tools are what gives way.
    assert "## Tools" not in (workspace / "AGENTS.md").read_text(encoding="utf-8")


def test_the_first_message_keeps_simple_answers_with_the_voice():
    """With only its name and language the voice handed "what is two plus two"
    to the thinking model: an announced look-up and six seconds for one word."""
    cfg = config("subscription")
    cfg.trigger = SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Nova"))
    cfg.google.live_instructions = "Keep it short."
    opening = GoogleVoiceTools(cfg, "call-1", "de", _FakeBridge()).opening()
    assert (
        "Answer small talk, everyday questions and whatever you know yourself directly "
        "and at once, without announcing a look-up. "
    ) in opening
    # A request that needs the person's own things still goes to the tools.
    assert (
        "Pass a request on only when it needs the person's own data, accounts, devices "
        "or one of the tools. "
    ) in opening
    # The person's own rules come after it: where they differ, theirs are the later word.
    assert opening.index("without announcing a look-up") < opening.index("Keep it short.")
    # One line for the paste, and the sentence to answer with stays its end.
    assert "\n" not in opening
    assert opening.endswith("Hallo, hier ist Dodaios. Was kann ich für dich tun?")  # i18n-allow


@pytest.mark.parametrize(
    ("hours", "minutes", "name", "zone"),
    [
        (1, 0, "CET", "UTC+01:00 (CET)"),
        (-3, -30, "NST", "UTC-03:30 (NST)"),
        # A zone without a name of its own is named by its offset alone.
        (0, 0, None, "UTC+00:00"),
        (5, 45, None, "UTC+05:45"),
    ],
)
def test_the_first_message_names_the_persons_time_zone(monkeypatch, hours, minutes, name, zone):
    """The voice knows the time in UTC only: asked at one minute past eleven in
    Berlin it said "ten o'clock and one minute UTC". Told what the person's
    clock showed when the call began, it gave that time minutes later and
    rounded it ("exactly twenty to one" at 12:45)."""
    from datetime import datetime, timedelta, timezone

    from dodaios.speech import google_voice_tools

    offset = timedelta(hours=hours, minutes=minutes)
    local = datetime(
        2026, 12, 4, 11, 3, tzinfo=timezone(offset, name) if name else timezone(offset),
    )

    class _Clock:
        @staticmethod
        def now() -> Any:
            return SimpleNamespace(astimezone=lambda: local)

    monkeypatch.setattr(google_voice_tools, "datetime", _Clock)
    cfg = config("subscription")
    cfg.trigger = SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Nova"))
    opening = GoogleVoiceTools(cfg, "call-1", "de", _FakeBridge()).opening()
    assert f"The person's clock is at {zone}: work out their time and date" in opening
    assert "say them to the minute as their clock shows them" in opening
    assert "never give a time in UTC. " in opening
    # No time of day that is wrong a minute later, and no date either.
    assert "11:03" not in opening and "2026" not in opening


async def test_the_tools_a_call_ran_are_noted_with_the_moment_they_returned():
    import time

    class _Refusing(_FakeBridge):
        async def execute_client_tool(
            self, name: str, arguments: dict[str, Any], *, client_prompt: str = ""
        ) -> tuple[str, dict[str, Any]]:
            return name, {"success": False, "error": "The person said no."}

    used: list[tuple[int, str]] = []
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", _FakeBridge(), used=used)
    tools.admitted = True
    before = time.time_ns()
    assert (await tools.invoke("send_mail", {"to": "anna"}))["success"] is True
    assert [name for _at, name in used] == ["send_mail"]
    assert before <= used[0][0] <= time.time_ns()
    # The call's own context is no tool of the app, and an unknown tool did nothing.
    await tools.invoke("get_call_context", {})
    await tools.invoke("delete_everything", {})
    # Nor did a tool the person refused: the chat must not say it ran.
    refused = GoogleVoiceTools(config("subscription"), "call-2", "de", _Refusing(), used=used)
    refused.admitted = True
    assert (await refused.invoke("send_mail", {"to": "anna"}))["success"] is False
    assert [name for _at, name in used] == ["send_mail"]
    # Without a list of the caller's the tools keep their own.
    assert GoogleVoiceTools(config("subscription"), "call-3", "de", _FakeBridge()).used == []


async def test_realtime_switch_persists_subscription_even_when_sign_in_required(
    tmp_path, monkeypatch
):
    from fastapi import HTTPException

    from dodaios.ui.web import provider_routes, voice_runtime

    settings_file = tmp_path / "jarvis.toml"
    settings_file.write_text(
        '[brain.realtime]\nprovider="openai-live"\n[google]\n', encoding="utf-8-sig"
    )
    cfg = config("api_key", primary="openai-live")
    req = SimpleNamespace(
        scope={
            "type": "http",
            "client": ("127.0.0.1", 54321),
            "headers": [(b"host", b"127.0.0.1:8000")],
        },
        app=SimpleNamespace(state=SimpleNamespace(config=cfg)),
    )

    async def fake_check() -> str:
        return "sign_in"

    monkeypatch.setattr(google_access, "check_subscription", fake_check)
    monkeypatch.setattr(
        core_google_access,
        "set_google_live_access",
        lambda mode: set_google_live_access(mode, path=settings_file),
    )
    monkeypatch.setattr(voice_runtime, "reconnect_realtime", lambda *_a, **_kw: False)

    body = provider_routes.SwitchBody(
        provider="gemini-live", persist=True, gemini_access="subscription"
    )
    res = await provider_routes.realtime_switch(body, req)
    assert res["ok"] is True
    assert res["active"] == "gemini-live"
    assert res["access_status"] == "sign_in"
    assert cfg.google.live_access == "subscription"
    saved = tomllib.loads(settings_file.read_text(encoding="utf-8-sig"))
    assert saved["google"]["live_access"] == "subscription"
    assert saved["brain"]["realtime"]["provider"] == "gemini-live"

    # Invalid provider + gemini_access combination is rejected
    bad_body = provider_routes.SwitchBody(
        provider="openai-live", persist=False, gemini_access="subscription"
    )
    with pytest.raises(HTTPException) as exc:
        await provider_routes.realtime_switch(bad_body, req)
    assert exc.value.status_code == 400


async def test_voice_call_route_blocks_non_loopback_in_subscription_mode():
    from fastapi import HTTPException

    from dodaios.ui.web import voice_call_routes

    cfg = config("subscription")
    req = SimpleNamespace(
        scope={"type": "http", "client": ("192.168.1.50", 54321), "headers": []},
        app=SimpleNamespace(state=SimpleNamespace(config=cfg)),
    )
    with pytest.raises(HTTPException) as exc:
        await voice_call_routes.voice_call(req)
    assert exc.value.status_code == 403
    assert exc.value.detail == "google-voice-local-only"


class _Held:
    """A client held ready, as the standby hands it to a call."""

    def __init__(self) -> None:
        from dodaios.live.client_audio import ClientAudio

        async def nothing(*_a: Any) -> None:
            return None

        self.server = ClientAudio(nothing, nothing, nothing)
        self.client = SimpleNamespace(prepared=True)
        self.bound: list[str] = []
        self.closed = 0

    def bind(self, call_id: str, used: list[tuple[int, str]]) -> None:
        self.bound.append(call_id)

    async def close(self) -> None:
        self.closed += 1


async def _held_call(monkeypatch, pipe: _FakePipe, client: Any) -> _Held:
    from dodaios.speech import google_call_standby

    held = _Held()
    await held.server.start()
    _call_with(monkeypatch, pipe, client)
    rang: list[str] = []

    async def ring(_pipe: Any, _played: Any = None) -> None:
        rang.append("ring")

    monkeypatch.setattr("dodaios.speech.realtime_session_runner.ring_until_cancelled", ring)
    pipe.rang = rang  # type: ignore[attr-defined]

    async def take(_terms: Any) -> _Held:
        google_call_standby.standby.in_call = True
        return held

    monkeypatch.setattr(google_call_standby.standby, "take", take)
    return held


async def test_a_call_on_a_client_held_ready_is_open_at_once(monkeypatch, no_bridge):
    """The client held ready only starts its voice: the call shows itself open as
    soon as that has begun and keeps the person's words until the client hears."""
    from dodaios.speech import google_call_audio, google_call_standby

    pipe = _FakePipe(config("subscription"))
    kept: list[float] = []
    monkeypatch.setattr(google_call_audio.CallAudio, "keep_words",
                        lambda self, after_s=0.0: kept.append(after_s))
    seen: list[Any] = []

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        seen.append(options.get("client"))
        options["controls"](_OwnAudio())
        await report("early")
        assert pipe.transitions[-1] == "LISTENING" and pipe.cues == 1
        await report("active")
        await report("ended")

    held = await _held_call(monkeypatch, pipe, client)
    await google_subscription_call.run_subscription_call(pipe)

    assert seen == [held.client]
    assert held.bound == ["call-123"] and held.closed == 1
    # One "listening" and one cue, although both "early" and "active" came.
    assert pipe.transitions.count("LISTENING") == 1 and pipe.cues == 1
    assert kept and kept[0] > 0  # the cue's own sound is not kept
    assert pipe.rang == []  # nothing to wait for: no ringback
    assert google_call_standby.standby.in_call is False


async def test_a_client_held_ready_that_gave_up_is_replaced_by_a_fresh_one(monkeypatch, no_bridge):
    pipe = _FakePipe(config("subscription"))
    calls: list[Any] = []

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        calls.append(options.get("client"))
        if options.get("client") is not None:
            options["record"](())
            await report("stale")
            return
        await asyncio.sleep(0.05)  # a fresh client takes its time
        options["controls"](_OwnAudio())
        await report("active")
        await report("ended")

    held = await _held_call(monkeypatch, pipe, client)
    await asyncio.wait_for(google_subscription_call.run_subscription_call(pipe), 5)

    assert calls == [held.client, None]
    assert held.closed == 1
    # The fresh client was connected with the ringback, and then shown open.
    assert pipe.rang == ["ring"]
    assert pipe.transitions.count("LISTENING") == 1
    assert pipe._last_realtime_start_error is None


async def test_the_standby_hands_out_only_a_client_that_fits_the_call():
    from dodaios.speech.google_call_standby import ReadyClient, Standby, Terms

    closed: list[str] = []

    class _Ready(ReadyClient):
        @property
        def alive(self) -> bool:
            return True

        async def close(self, record: Any = None) -> None:
            closed.append(self.terms.language)

    terms = Terms("de", "spoken", CallOptions())
    keeper = Standby()
    keeper._ready = _Ready(terms)
    assert await keeper.take(terms) is not None
    keeper.after_call()

    # Another language: the client was told the wrong one, it is not used.
    keeper._ready = _Ready(Terms("en", "spoken", CallOptions()))
    assert await keeper.take(terms) is None
    await asyncio.sleep(0)
    await keeper.close()
    assert closed == ["en"]


async def test_a_call_waits_for_the_client_that_is_being_made_ready():
    from dodaios.speech.google_call_standby import ReadyClient, Standby, Terms

    terms = Terms("de", "chosen", CallOptions())
    keeper = Standby()
    made = asyncio.Event()

    class _Ready(ReadyClient):
        @property
        def alive(self) -> bool:
            return True

    async def make() -> ReadyClient:
        await made.wait()
        keeper._ready = _Ready(terms)
        return keeper._ready

    keeper._making = asyncio.create_task(make())
    taking = asyncio.create_task(keeper.take(terms))
    await asyncio.sleep(0.05)
    assert not taking.done()
    made.set()
    assert await asyncio.wait_for(taking, 2) is not None


async def test_the_clients_row_does_not_say_when_the_app_speaks(monkeypatch, no_bridge):
    """With the app's own speaker, what it plays says when the call speaks; the
    row said so half a second off and the Dodaios Bar flickered."""
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        options["controls"](_OwnAudio())
        await report("active")
        await options["phase"]("speaking")
        await options["phase"]("thinking")
        await options["phase"]("listening")
        await report("ended")

    _call_with(monkeypatch, pipe, client)
    await google_subscription_call.run_subscription_call(pipe)

    assert pl.TurnTakingState.JARVIS_SPEAKING not in pipe.turn_states
    assert pipe.turn_states[:2] == [pl.TurnTakingState.PROCESSING, pl.TurnTakingState.LISTENING]


async def test_the_tools_of_a_client_held_ready_close_in_the_task_that_opened_them(monkeypatch):
    """The tool server's task group must be left in the task that entered it; the
    call that took the client over closed it from another (RuntimeError)."""
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff
    from dodaios.speech import google_voice_tools
    from dodaios.speech.google_call_standby import ReadyClient, Terms

    tasks: list[str] = []

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        tasks.append(f"open in {id(asyncio.current_task())}")
        try:
            yield SimpleNamespace(bind=lambda *_: None)
        finally:
            tasks.append(f"close in {id(asyncio.current_task())}")

    class _Client:
        alive = True
        workspace = None

        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        async def start(self) -> str:
            return "eligible"

        async def prepare(self) -> bool:
            return True

        async def close(self, _record: Any = None) -> None:
            return None

    monkeypatch.setattr(google_voice_tools.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "VoiceClient", _Client)
    ready = ReadyClient(Terms("de", "chosen", CallOptions()))
    assert await asyncio.create_task(ready.prepare(config("subscription"), "/usr/bin/agy"))
    # The call runs in a task of its own and closes the client from there.
    await asyncio.create_task(ready.close())
    opened, closed = (entry.split(" in ")[1] for entry in tasks)
    assert tasks[0].startswith("open") and tasks[1].startswith("close")
    assert opened == closed


async def test_a_call_takes_over_a_client_once_it_was_told_who_it_is():
    """Waiting for the answer to its opening as well took longer than a fresh
    client, which starts its voice while that answer comes."""
    from dodaios.speech.google_call_standby import ReadyClient, Standby, Terms

    terms = Terms("de", "chosen", CallOptions())
    keeper = Standby()
    candidate = ReadyClient(terms)
    candidate.client = SimpleNamespace(alive=True, opened=asyncio.Event(), prepared=False)
    keeper._candidate = candidate
    keeper._making = asyncio.create_task(asyncio.Event().wait())
    taking = asyncio.create_task(keeper.take(terms))
    await asyncio.sleep(0.1)
    assert not taking.done()
    candidate.client.opened.set()
    assert await asyncio.wait_for(taking, 2) is candidate
    # It is the call's now: the standby does not hand it out again or close it.
    assert candidate.taken
    keeper._making.cancel()


async def test_a_client_taken_over_before_it_was_ready_is_connected_with_the_ringback(
    monkeypatch, no_bridge,
):
    pipe = _FakePipe(config("subscription"))

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        await asyncio.sleep(0.05)  # its voice starts once the opening is answered
        options["controls"](_OwnAudio())
        await report("active")
        await report("ended")

    held = await _held_call(monkeypatch, pipe, client)
    held.client.prepared = False
    await google_subscription_call.run_subscription_call(pipe)
    assert pipe.rang == ["ring"]
    assert pipe.transitions.count("LISTENING") == 1


async def test_a_client_left_behind_by_a_hard_end_is_removed_at_the_next_start(
    monkeypatch, tmp_path,
):
    """A client held ready runs while nobody calls; an app ended hard takes it
    along before it could clean up. Its conversation stayed in the person's client."""
    from dodaios.live import antigravity_handoff, client_record
    from dodaios.speech import google_call_standby

    monkeypatch.setattr(google_call_standby, "_notes", lambda: tmp_path / "ready.json")
    root = tmp_path / "dodaios-google-voice-abc"
    workspace = root / "conversation"
    workspace.mkdir(parents=True)
    other = tmp_path / "somewhere" / "conversation"
    other.mkdir(parents=True)
    google_call_standby._note(workspace, "/usr/bin/agy")
    google_call_standby._note(other, "/usr/bin/agy")
    forgotten: list[tuple[str, str]] = []

    async def conversation_in(path: Any) -> str:
        return "conv-1" if path == workspace else "conv-2"

    async def forget(executable: str, conversation: str, _env: Any) -> None:
        forgotten.append((executable, conversation))

    monkeypatch.setattr(client_record, "conversation_in", conversation_in)
    monkeypatch.setattr(client_record, "forget", forget)
    monkeypatch.setattr(antigravity_handoff, "_client_env", dict)

    await google_call_standby._forget_left_behind()

    assert forgotten == [("/usr/bin/agy", "conv-1")]
    assert not root.exists()
    # A folder the system already removed still has its conversation in the client.
    google_call_standby._note(workspace, "/usr/bin/agy")
    await google_call_standby._forget_left_behind()
    assert forgotten[-1] == ("/usr/bin/agy", "conv-1")
    # Only the app's own call folders are ever removed.
    assert other.exists()
    assert google_call_standby._noted() == {}


async def test_desktop_call_appshots_reach_only_its_tool_calls():
    from dodaios.appshot import delivery
    from dodaios.core.image_references import get_store, scope_for
    from dodaios.core.voice_tool_context import voice_tool_scope

    tools = GoogleVoiceTools(config("subscription"), "shot-call", "en", _FakeBridge())
    tools.admitted = True
    delivery.desktop_call_opened(tools.call_id)
    try:
        for image in (b"first", b"second"):
            assert await delivery.deliver_to_live(image, "image/png", "selected area")
        context = await tools.invoke("get_call_context", {})
        first, second = context["available_images"]
        assert first["id"] != second["id"]
        with voice_tool_scope(tools.call_id):
            scope = scope_for({}, "new-tool-trace")
            assert get_store().resolve(scope, [second["id"]])[0].data == b"second"
        assert not get_store().available("live:another-call")
    finally:
        delivery.desktop_call_closed(tools.call_id)
    assert not get_store().available(scope)


async def test_google_subscription_reported_exchange_and_confirmed_hangup(
    monkeypatch, no_bridge,
):
    """Real call: 'Okay, ciao, hang off' -> 'Mach ich', later 'Hallo' stays connected;
    only a separate explicit yes to the host confirmation disconnects and releases audio."""
    from dodaios.core.events import VoiceTranscriptUpdated
    from dodaios.harness import computer_use_context as cu_context
    from dodaios.sessions.constants import HANGUP_VOICE_PATTERN
    from dodaios.speech import pipeline as pl

    monkeypatch.setattr(cu_context, "_CU_SUPPRESS_UNTIL", 0.0)
    cfg = config("subscription")
    cfg.brain.reply_language = "de"
    pipe = _FakePipe(cfg)
    pipe.language = "de"
    listening = asyncio.Event()
    client_closed = asyncio.Event()
    words_cb: list[Any] = []

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        options["controls"](_OwnAudio())
        words_cb.append(options["words"])
        await report("active")
        listening.set()
        try:
            await asyncio.Event().wait()
        finally:
            client_closed.set()

    _call_with(monkeypatch, pipe, client)
    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(listening.wait(), 2)
    words = words_cb[0]

    # Reported turn 1: code-switched hang-up, client just replies "Mach ich" without end_call.
    await words("", "Okay, ciao, hang off", "Mach ich")  # i18n-allow
    assert not task.done()
    questions = [
        e.text for e in pipe.published
        if isinstance(e, VoiceTranscriptUpdated) and e.role == "assistant"
        and "auflegen" in e.text.lower()  # i18n-allow
    ]
    assert questions == ["Möchtest du wirklich auflegen?"]  # i18n-allow

    # Reported turn 2: greeting "Hallo" resets pending hang-up; call stays connected.
    await words("", "Hallo", "Ich lege jetzt auf.")  # i18n-allow
    await asyncio.sleep(0.05)
    assert not task.done()
    assert pipe.microphone.closed == 0

    # Turn 3 + Turn 4: new hang-up request -> question -> separate explicit "Ja" -> disconnect!
    await words("", "Okay, ciao, hang off", "Mach ich")  # i18n-allow
    assert not task.done()
    await words("", "Ja", "")  # i18n-allow
    reason = await asyncio.wait_for(task, 3)
    assert reason == HANGUP_VOICE_PATTERN
    assert cu_context.cu_recently_cancelled()  # Computer Use stops with the call
    assert pipe.microphone.closed == 1
    assert pipe.turn_states[-1] is pl.TurnTakingState.IDLE
    await asyncio.wait_for(client_closed.wait(), 2)


async def test_google_voice_tools_end_call_requires_confirmation_and_keeps_inflight_bg_work(
    tmp_path, monkeypatch,
):
    """GoogleVoiceTools exposes end_call with host confirmation, refuses greetings/unrelated
    turns, triggers real disconnect on separate yes, and leaves running background tools alive."""
    from dodaios.live import identity

    bg_started, bg_release = asyncio.Event(), asyncio.Event()

    class _SlowBridge(_FakeBridge):
        async def execute_client_tool(
            self, name: str, arguments: dict[str, Any], *, client_prompt: str = "",
        ) -> tuple[str, dict[str, Any]]:
            if name == "send_mail":
                bg_started.set()
                await bg_release.wait()
            return await super().execute_client_tool(name, arguments, client_prompt=client_prompt)

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    asked: list[str] = []
    disconnected: list[str] = []

    async def on_ask(question: str) -> None:
        asked.append(question)

    async def on_confirm() -> None:
        disconnected.append("confirmed")

    tools = GoogleVoiceTools(
        config("subscription"), "call-hang", "de", _SlowBridge(),
        on_ask_hangup=on_ask, on_confirm_hangup=on_confirm,
    )
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)

    # Start background work before hang-up.
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note("send_mail", _briefing('[1] user: "Send the report"')),
        encoding="utf-8",
    )
    bg_task = asyncio.create_task(tools.invoke("send_mail", {"to": "anna"}))
    await asyncio.wait_for(bg_started.wait(), 2)

    # Greeting must never request or confirm hang-up.
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note("end_call", _briefing('[2] user: "Hallo"')),  # i18n-allow
        encoding="utf-8",
    )
    refused = await tools.invoke("end_call", {})
    assert refused["success"] is False
    assert not disconnected

    # Code-switched hang-up requests confirmation in German.
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note("end_call", _briefing('[3] user: "Okay, ciao, hang off"')),
        encoding="utf-8",
    )
    first = await tools.invoke("end_call", {})
    assert first["success"] is False and first.get("confirmation_required") is True
    assert first.get("question") == "Möchtest du wirklich auflegen?"  # i18n-allow
    assert asked == ["Möchtest du wirklich auflegen?"]  # i18n-allow
    assert not disconnected

    # Separate explicit "Ja" triggers actual disconnect callback.
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note("end_call", _briefing(
            '[3] user: "Okay, ciao, hang off"',
            '[4] talker: "Möchtest du wirklich auflegen?"',  # i18n-allow
            '[5] user: "Ja"',  # i18n-allow
        )),
        encoding="utf-8",
    )
    confirmed = await tools.invoke("end_call", {})
    assert confirmed["success"] is True
    assert disconnected == ["confirmed"]

    # Revoking tools on call teardown must not cancel already-running background work.
    tools.revoke()
    bg_release.set()
    assert (await asyncio.wait_for(bg_task, 2))["success"] is True
