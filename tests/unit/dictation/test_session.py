"""One dictation from the key press to the delivered text.

The session records, reads the recording once after the stop and delivers the
text. These tests drive it with a scripted microphone and a fake recognizer
and pin what every surface relies on: the events and their order, that no
text exists before the stop, what a recording without speech becomes, and
that the rules for pauses and spoken layout commands reach the delivered text
while the recognizer's own words stay available as the raw text.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import dodaios.speech.pipeline as pipeline_mod
from dodaios.core.config import DictationConfig
from dodaios.core.events import (
    DictationCaptureReady,
    DictationCompleted,
    DictationTranscribing,
    DictationTranscript,
    MicrophoneTrouble,
)
from dodaios.speech.pipeline import SpeechPipeline

pytestmark = pytest.mark.usefixtures("speech_by_loudness")

RATE = 16_000


def _loud(seconds: float) -> bytes:
    return (np.ones(int(seconds * RATE), dtype=np.int16) * 6_000).tobytes()


def _silent(seconds: float) -> bytes:
    return np.zeros(int(seconds * RATE), dtype=np.int16).tobytes()


def _quiet_room(seconds: float) -> bytes:
    """Noise far below speech: a microphone that works and hears nobody."""
    rng = np.random.default_rng(7)
    return rng.integers(-3, 4, int(seconds * RATE), dtype=np.int16).tobytes()


class _Recognizer:
    """Answers every clip with one fixed text and counts its calls."""

    name = "test-recognizer"

    def __init__(self, text: str, language: str = "de") -> None:
        self.text = text
        self.language = language
        self.calls = 0

    async def transcribe_pcm(self, pcm: bytes, language: str | None = None) -> Any:
        self.calls += 1
        return SimpleNamespace(text=self.text, language=self.language)


class _Mic:
    """Delivers a recording in one-second chunks, then stays open."""

    def __init__(self, pcm: bytes, delivered: asyncio.Event) -> None:
        self._pcm = pcm
        self._delivered = delivered

    async def __aenter__(self) -> _Mic:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def stream(self):  # noqa: ANN201 - async generator of chunks
        step = RATE * 2
        for offset in range(0, len(self._pcm), step):
            yield SimpleNamespace(pcm=self._pcm[offset : offset + step])
            await asyncio.sleep(0)
        self._delivered.set()
        await asyncio.Event().wait()


def _pipeline(recognizer: _Recognizer, cfg: DictationConfig | None = None):
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._utterance_stt = recognizer
    pipe._dictation_cfg = cfg or DictationConfig(history_enabled=False, polish=False)
    pipe._dictation_target = "chat"
    pipe._dictation_max_s = 30.0
    pipe._dictation_completion_published = False
    pipe._dictation_anchor_primed = True
    pipe._input_device = None
    pipe._input_priority = None
    pipe._dictation_stop_event = asyncio.Event()
    pipe._hangup_event = asyncio.Event()
    events: list[object] = []

    async def _publish(event: object) -> None:
        events.append(event)

    pipe._publish_event = _publish  # type: ignore[assignment]
    pipe._publish_event_soon = events.append  # type: ignore[assignment]
    return pipe, events


async def _dictate(
    monkeypatch: pytest.MonkeyPatch,
    pipe: SpeechPipeline,
    recording: bytes,
    *,
    discard: bool = False,
) -> None:
    delivered = asyncio.Event()
    monkeypatch.setattr(
        pipeline_mod, "MicrophoneCapture", lambda **_kw: _Mic(recording, delivered)
    )
    task = asyncio.create_task(pipe._dictation_session())
    await asyncio.wait_for(delivered.wait(), timeout=10.0)
    if discard:
        pipe._dictation_discard_requested = True
    pipe._dictation_stop_event.set()
    await asyncio.wait_for(task, timeout=10.0)


async def test_one_dictation_is_transcribing_then_one_text_then_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recognizer = _Recognizer("Das ist ein Test.")  # i18n-allow: German fixture
    pipe, events = _pipeline(recognizer)

    # Shorter than a live preview interval, regardless of provider timing.
    await _dictate(monkeypatch, pipe, _loud(0.7))

    kinds = [type(event).__name__ for event in events]
    assert kinds == [
        "DictationCaptureReady",
        "DictationTranscribing",
        "DictationTranscript",
        "DictationCompleted",
    ]
    transcript = next(e for e in events if isinstance(e, DictationTranscript))
    assert transcript.is_final is True
    assert transcript.text == "Das ist ein Test."  # i18n-allow: German fixture
    assert transcript.target == "chat"
    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert completed.outcome == "chat"
    assert completed.stt_providers == ("test-recognizer",)
    assert completed.stt_calls == 1
    assert recognizer.calls == 1


async def test_live_interim_transcript_streams_while_the_microphone_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Interactive chat dictation streams non-final live transcripts while
    recording, then ends with DictationTranscribing, final DictationTranscript,
    and DictationCompleted."""
    recognizer = _Recognizer("words")
    pipe, events = _pipeline(recognizer)
    delivered = asyncio.Event()
    monkeypatch.setattr(
        pipeline_mod, "MicrophoneCapture", lambda **_kw: _Mic(_loud(3.0), delivered)
    )

    task = asyncio.create_task(pipe._dictation_session())
    await asyncio.wait_for(delivered.wait(), timeout=10.0)
    for _ in range(20):
        await asyncio.sleep(0.01)

    partials = [e for e in events if isinstance(e, DictationTranscript) and not e.is_final]
    assert partials, "expected live interim transcript while speaking"
    assert partials[-1].text == "words"

    pipe._dictation_stop_event.set()
    await asyncio.wait_for(task, timeout=10.0)
    final_events = [
        type(e).__name__
        for e in events
        if not (isinstance(e, DictationTranscript) and not e.is_final)
    ]
    assert final_events == [
        "DictationCaptureReady",
        "DictationTranscribing",
        "DictationTranscript",
        "DictationCompleted",
    ]


@pytest.mark.parametrize("end", ["stop", "cancel", "disconnect"])
async def test_button_forwards_first_frames_while_provider_is_blocked(
    monkeypatch: pytest.MonkeyPatch, end: str
) -> None:
    """Drive the WS command, capture, level bridge and terminal events together."""
    from dodaios.core import runtime_refs
    from dodaios.core.bus import EventBus
    from dodaios.core.config import JarvisConfig
    from dodaios.ui.web.server import WebServer
    from dodaios.ui.web.server_parts import websocket
    from tests.fakes.fake_permission_service import FakePermissionService

    recognizer = _Recognizer("first word")
    pipe, events = _pipeline(
        recognizer, DictationConfig(history_enabled=False, polish=False, sound=False)
    )
    gate = FakePermissionService()
    monkeypatch.setattr("dodaios.platform.permission_service.get_permission_service", lambda: gate)
    monkeypatch.setattr(runtime_refs, "get_speech_pipeline", lambda: pipe)
    monkeypatch.setattr(websocket, "_get_speech_pipeline_cached", lambda: pipe)
    chunks: asyncio.Queue[bytes] = asyncio.Queue()
    opened, closed = asyncio.Event(), asyncio.Event()
    ready = asyncio.Event()
    levels: asyncio.Queue[float] = asyncio.Queue()
    windows: list[list[int]] = []
    waiting = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    resolve = pipe._dictation_resolution

    def observe(event: object) -> None:
        events.append(event)
        if isinstance(event, DictationCaptureReady):
            ready.set()

    monkeypatch.setattr(pipe, "_publish_event_soon", observe)

    def delayed() -> Any:
        loop.call_soon_threadsafe(waiting.set)
        assert release.wait(5)
        return resolve()

    class Mic:
        async def __aenter__(self) -> Mic:
            assert not opened.is_set()
            opened.set()
            return self

        async def __aexit__(self, *_: object) -> None:
            closed.set()

        async def stream(self):
            while True:
                yield SimpleNamespace(pcm=await chunks.get())

    class Client:
        async def send_json(self, frame: dict[str, Any]) -> None:
            assert frame["type"] == "audio.level"
            windows.append(frame.get("dictation_levels", []))
            levels.put_nowait(frame["input"])

    monkeypatch.setattr(pipe, "_dictation_resolution", delayed)
    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **_: Mic())
    server = WebServer(JarvisConfig(), bus=EventBus())
    monkeypatch.setitem(server._clients, "owner", Client())
    server._client_send_locks["owner"] = asyncio.Lock()
    server._mic_level_sessions.add("owner")
    server._ensure_mic_level_bridge()
    assert not opened.is_set()
    try:
        async with asyncio.timeout(4):
            await server._handle_dictation({"mode": "start"}, "owner")
            await waiting.wait()
            assert opened.is_set() and pipe.dictation_capture_phase() == "starting"
            await chunks.put(_silent(0.032))
            await ready.wait()
            assert pipe.dictation_capture_phase() == "recording"
            assert levels.empty()
            # A quiet first syllable below the old meter's cold-start gate.
            await chunks.put(np.full(512, 96, dtype=np.int16).tobytes())
            soft = await levels.get()
            await chunks.put(_loud(0.7))
            assert 0 < soft < await levels.get() <= 1
            for _ in range(8):
                await chunks.put(_silent(0.032))
            while await levels.get() != 0:
                continue
            assert windows[-1][0] == windows[-1][-1] == 0
            assert 0 < windows[-1][1] < windows[-1][2]
            assert not release.is_set() and recognizer.calls == 0
            server._remove_ws_client("unrelated")
            assert not closed.is_set()
            if end == "disconnect":
                server._remove_ws_client("owner")
            else:
                await server._handle_dictation({"mode": end}, "owner")
            await closed.wait()
            if end == "stop":
                assert pipe.dictation_capture_phase() == "transcribing"
            release.set()
            await asyncio.gather(pipe._dictation_task, return_exceptions=True)
    finally:
        release.set()
        server._remove_ws_client("owner")
    assert pipe.dictation_capture_phase() == "idle"
    assert not pipeline_mod.mic_level.dictation_levels()
    assert sum(isinstance(e, DictationCaptureReady) for e in events) == 1
    finals = [e for e in events if isinstance(e, DictationTranscript) and e.is_final and e.text]
    assert [e.text for e in finals] == (["first word"] if end == "stop" else [])
    assert recognizer.calls == int(end == "stop")
    assert sum(isinstance(e, DictationCompleted) for e in events) == 1


@pytest.mark.parametrize("stop", ["dictate_release", "dictate", "dictate_toggle"])
@pytest.mark.parametrize("outcome", ["inserted", "cancelled", "failed"])
async def test_hotkey_stop_precedes_tail_and_delivers_at_most_once(monkeypatch, stop, outcome):
    from dodaios.dictation.insert import InsertResult

    frames = asyncio.Event()
    drain = asyncio.Event()
    reading = asyncio.Event()
    resume = asyncio.Event()
    inserted = []
    levels = []

    class Delayed(_Recognizer):
        async def transcribe_pcm(self, pcm, language=None):
            reading.set()
            await resume.wait()
            if outcome == "failed":
                raise RuntimeError("recognizer unavailable")
            return await super().transcribe_pcm(pcm, language)

    class Tail(_Mic):
        async def stream(self):
            yield SimpleNamespace(pcm=_loud(0.35))
            frames.set()
            await drain.wait()
            yield SimpleNamespace(
                pcm=_loud(0.032), timestamp_ns=pipe._dictation_stopped_ns + 16_000_000,
                sample_rate=RATE,
            )

    pipe, events = _pipeline(Delayed("Final words.", "en"))
    pipe._dictation_target = "insert"
    pipe._dictate_key_down = stop == "dictate_release"
    pipe._dictation_cfg.sound = False
    pipe._dictation_cfg.keep_failed_audio = False
    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **kw: Tail(b"", frames))
    monkeypatch.setattr(
        pipe, "_insert_dictation",
        lambda text: inserted.append(text) or InsertResult("inserted", "", False),
    )
    unsubscribe = pipeline_mod.mic_level.subscribe(levels.append)
    task = pipe._dictation_task = asyncio.create_task(pipe._dictation_session())
    try:
        async with asyncio.timeout(5):
            await frames.wait()
            assert levels[-1] > 0
            pipe._dispatch_hotkey_event(stop)
            assert pipe.dictation_capture_phase() == "transcribing"
            assert levels[-1] == 0 and not pipeline_mod.mic_level.dictation_levels()
            levels.clear()
            assert pipe.stop_dictation()
            await pipe._dictation_indicator
            assert [type(e) for e in events] == [DictationCaptureReady, DictationTranscribing]
            assert not reading.is_set()
            drain.set()
            await reading.wait()
            assert not inserted and not levels
            if outcome == "cancelled":
                pipe.request_dictation_stop(discard=True)
            else:
                resume.set()
            await asyncio.gather(task, return_exceptions=True)
        assert inserted == (["Final words."] if outcome == "inserted" else [])
        assert [e.outcome for e in events if isinstance(e, DictationCompleted)] == [outcome]
        assert pipe.dictation_capture_phase() == "idle"
        assert pipe._dictation_indicator is None
    finally:
        unsubscribe()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_stop_drains_queued_words_only_up_to_the_stop_timestamp() -> None:
    from dodaios.dictation.audio_preprocessing import AudioQualityAccumulator
    from dodaios.dictation.take import Take

    pipe, _ = _pipeline(_Recognizer("unused"))
    take = Take([])
    first, last = _loud(0.7), _loud(0.5)

    class Backlog:
        async def stream(self):
            yield SimpleNamespace(pcm=first, timestamp_ns=1)
            pipe._dictation_stop_event.set()
            pipe._dictation_stopped_ns = 30
            yield SimpleNamespace(pcm=last, timestamp_ns=29)
            yield SimpleNamespace(pcm=_silent(0.5), timestamp_ns=31)

    await pipe._drain_dictation(Backlog(), take, AudioQualityAccumulator())
    assert take.audio == first + last


async def test_quiet_last_words_after_a_loud_phrase_reach_the_recognizer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ending = np.full(8000, 170, dtype=np.int16).tobytes()

    class CheckingRecognizer(_Recognizer):
        async def transcribe_pcm(self, pcm: bytes, language: str | None = None) -> Any:
            self.text = "complete" if ending in pcm else "cut off"
            return await super().transcribe_pcm(pcm, language)

    pipe, events = _pipeline(CheckingRecognizer(""))
    await _dictate(monkeypatch, pipe, _loud(6) + _silent(1) + ending + _silent(0.4))
    final = [e for e in events if isinstance(e, DictationTranscript) and e.is_final]
    assert len(final) == 1 and final[0].text == "complete"


async def test_stop_during_open_never_reports_ready_or_reads_late_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opening, resume, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class SlowMic(_Mic):
        async def __aenter__(self) -> SlowMic:
            opening.set()
            await resume.wait()
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            closed.set()
            return False

    recognizer = _Recognizer("unexpected")
    pipe, events = _pipeline(recognizer)
    mic = SlowMic(_loud(1.0), asyncio.Event())
    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **_: mic)
    pipe._dictation_task = asyncio.create_task(pipe._dictation_session())
    await asyncio.wait_for(opening.wait(), timeout=3)
    assert pipe.stop_dictation()
    resume.set()
    await asyncio.wait_for(pipe._dictation_task, timeout=5)
    assert closed.is_set() and recognizer.calls == 0
    assert not any(isinstance(event, DictationCaptureReady) for event in events)


async def test_a_recording_without_speech_is_empty_and_names_the_microphone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recognizer = _Recognizer("Thank you.")
    pipe, events = _pipeline(recognizer)

    await _dictate(monkeypatch, pipe, _silent(3.0))

    assert recognizer.calls == 0, "silence was sent to the recognizer"
    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert completed.outcome == "empty"
    assert completed.text == ""
    assert completed.error is None
    assert "microphone" in completed.detail
    transcript = next(e for e in events if isinstance(e, DictationTranscript))
    assert transcript.text == ""


async def test_a_discarded_dictation_reads_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recognizer = _Recognizer("never delivered")
    pipe, events = _pipeline(recognizer)

    await _dictate(monkeypatch, pipe, _loud(2.0), discard=True)

    assert recognizer.calls == 0
    assert not any(isinstance(e, DictationTranscribing) for e in events)
    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert completed.outcome == "cancelled"
    assert completed.text == ""


async def test_spoken_layout_and_pause_marks_are_formatted_and_the_raw_text_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    heard = (
        "Erster Punkt... den wir besprechen. Neuer Absatz. "  # i18n-allow: German fixture
        "Zweiter Punkt, neue Zeile, dritter Punkt."  # i18n-allow: German fixture
    )
    recognizer = _Recognizer(heard)
    pipe, events = _pipeline(recognizer)

    await _dictate(monkeypatch, pipe, _loud(4.0))

    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert completed.text == (
        "Erster Punkt den wir besprechen.\n\n"  # i18n-allow: German fixture
        "Zweiter Punkt\nDritter Punkt."  # i18n-allow: German fixture
    )
    assert "..." not in completed.text
    assert completed.raw_text == heard


async def test_a_recording_of_exact_zeros_says_the_microphone_delivered_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exact zeros are not a quiet room. The notice then points at the input
    device instead of at a voice that was too soft."""
    recognizer = _Recognizer("never asked")
    pipe, events = _pipeline(recognizer)

    await _dictate(monkeypatch, pipe, _silent(2.0))

    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert completed.outcome == "empty"
    assert completed.audio_rms == 0.0
    assert "no signal at all" in completed.detail
    assert "Choose another microphone" in completed.detail


async def test_a_recording_of_exact_zeros_names_the_microphone_it_came_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "The microphone" is whichever input the automatic choice landed on, and
    the person cannot see that. The sentence names it, and the window gets the
    event that offers the microphone picker."""
    monkeypatch.setattr(pipeline_mod, "last_input_name", lambda: "External Microphone")
    pipe, events = _pipeline(_Recognizer("never asked"))
    pipe._input_device = "auto-headset"

    await _dictate(monkeypatch, pipe, _silent(2.0))

    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert "The microphone 'External Microphone' delivered no signal at all" in completed.detail
    (trouble,) = [e for e in events if isinstance(e, MicrophoneTrouble)]
    assert trouble.reason == "silent"
    assert trouble.device == "External Microphone"
    assert trouble.feature == "dictation"
    assert trouble.automatic is True


async def test_a_quiet_room_is_not_reported_as_a_silent_microphone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only exact zeros say that the input carries nothing."""
    pipe, events = _pipeline(_Recognizer(""))

    await _dictate(monkeypatch, pipe, _quiet_room(2.0))

    completed = next(e for e in events if isinstance(e, DictationCompleted))
    assert completed.outcome == "empty"
    assert not [e for e in events if isinstance(e, MicrophoneTrouble)]


async def test_release_reads_the_last_piece_during_teardown_but_waits_to_deliver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closing, closed = asyncio.Event(), asyncio.Event()
    reading, spoken = asyncio.Event(), asyncio.Event()

    class SlowClose(_Mic):
        async def __aexit__(self, *_exc: object) -> bool:
            closing.set()
            await closed.wait()
            return False

    class Observed(_Recognizer):
        async def transcribe_pcm(self, pcm: bytes, language: str | None = None) -> Any:
            reading.set()
            return await super().transcribe_pcm(pcm, language)

    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **kw: SlowClose(_loud(2), spoken))
    recognizer = Observed("The last words.", "en")
    pipe, events = _pipeline(recognizer)
    task = asyncio.create_task(pipe._dictation_session())
    try:
        await asyncio.wait_for(spoken.wait(), 3)
        pipe._dictation_stop_event.set()
        await asyncio.wait_for(closing.wait(), 3)
        await asyncio.wait_for(reading.wait(), 3)
        assert not task.done()
        assert [type(event) for event in events] == [
            DictationCaptureReady, DictationTranscribing
        ]
    finally:
        closed.set()
        await asyncio.wait_for(task, 5)
    assert recognizer.calls == 1
    assert [type(event) for event in events] == [
        DictationCaptureReady, DictationTranscribing, DictationTranscript, DictationCompleted
    ]


async def test_cancelling_a_release_retires_recognition_and_never_delivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closing, reading, retired, spoken = (asyncio.Event() for _ in range(4))

    class SlowClose(_Mic):
        async def __aexit__(self, *_exc: object) -> bool:
            closing.set()
            await asyncio.Event().wait()
            return False

    class Pending(_Recognizer):
        async def transcribe_pcm(self, pcm: bytes, language: str | None = None) -> Any:
            reading.set()
            try:
                await asyncio.Event().wait()
            finally:
                retired.set()

    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **kw: SlowClose(_loud(2), spoken))
    pipe, events = _pipeline(Pending("never delivered", "en"))
    task = asyncio.create_task(pipe._dictation_session())
    try:
        await asyncio.wait_for(spoken.wait(), 3)
        pipe._dictation_stop_event.set()
        await asyncio.wait_for(closing.wait(), 3)
        await asyncio.wait_for(reading.wait(), 3)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
    assert retired.is_set()
    assert [type(event) for event in events] == [
        DictationCaptureReady, DictationTranscribing, DictationCompleted
    ]
    assert events[-1].outcome == "cancelled"


async def test_optional_voice_activity_model_never_holds_the_final_words(monkeypatch):
    from dodaios.dictation import speech_map

    warming = asyncio.Event()
    retired = asyncio.Event()

    async def blocked():
        warming.set()
        try:
            await asyncio.Event().wait()
        finally:
            retired.set()

    monkeypatch.setattr(speech_map, "warm_speech_model", blocked)
    recognizer = _Recognizer("Release the last words.", "en")
    pipe, events = _pipeline(recognizer)
    await asyncio.wait_for(_dictate(monkeypatch, pipe, _loud(0.7)), 4)
    assert warming.is_set() and retired.is_set()
    results = [e.text for e in events if isinstance(e, DictationTranscript) and e.is_final]
    assert results == ["Release the last words."]
    assert len([event for event in events if isinstance(event, DictationCompleted)]) == 1


async def test_history_cannot_delay_the_next_press_or_retain_delivered_audio(monkeypatch):
    pipe, _ = _pipeline(
        _Recognizer("Delivered", "en"), DictationConfig(polish=False, history_enabled=True)
    )
    busy, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def delayed(**values):
        calls.append(values)
        busy.set()
        await release.wait()

    monkeypatch.setattr(pipe, "_record_dictation", delayed)
    pipe._dictation_task = asyncio.create_task(
        pipe._finish_dictation(
            raw_text="Delivered.", language="en", duration_s=1.5, target="chat", hung_up=False,
            audio=b"sample",
        )
    )
    try:
        await asyncio.wait_for(busy.wait(), 2)
        assert not pipe.dictation_active()
        assert calls[0]["audio"] is None
        assert calls[0]["cleaned"] == "Delivered."
    finally:
        release.set()
        await pipe._dictation_task
        await pipe._dictation_history_task


async def test_released_before_start_does_not_open_a_new_device(monkeypatch):
    recognizer = _Recognizer("unexpected")
    pipe, events = _pipeline(recognizer)
    opened = []
    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **kw: opened.append(kw))
    pipe._dictation_stop_event.set()
    await pipe._dictation_session()
    assert not opened and not recognizer.calls
    assert not any(isinstance(event, DictationCaptureReady) for event in events)
    assert [e.outcome for e in events if isinstance(e, DictationCompleted)] == ["empty"]


@pytest.mark.parametrize("delay", [0.01, 0.12])
async def test_final_callback_after_release_only_feeds_the_owned_prefix(delay):
    pipe, events = _pipeline(_Recognizer("unused"))
    pipe._dictation_stop_event.set()
    pipe._dictation_stopped_ns = 1_000_000_000
    frames = []
    wanted = _loud(0.016)

    async def delayed():
        await asyncio.sleep(delay)
        yield SimpleNamespace(
            pcm=wanted + _silent(0.016), timestamp_ns=1_016_000_000, sample_rate=RATE
        )
        await asyncio.Event().wait()

    reader = asyncio.create_task(pipe._drain_dictation(
        SimpleNamespace(stream=delayed), SimpleNamespace(feed=frames.append),
        SimpleNamespace(add_chunk=lambda *_args, **_kwargs: None),
    ))
    try:
        await pipe._flush_dictation_callbacks("stop", reader)
        assert frames == [wanted] and reader.done()
        assert events == []  # A delayed first block cannot reopen the mic display.
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
