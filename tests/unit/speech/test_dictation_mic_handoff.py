"""One microphone owner at a time — a dictation takes the wake stream over.

The wake loop sits inside ``_run_parallel_wake`` with the input device open
whenever Jarvis is idle, which is exactly the state the dictation shortcut is
pressed in. Opening the dictation's own capture there meant TWO native input
streams on one device for the whole dictation: the BUG-014 family, and a shared
native engine between concurrent callers (AP-24).

So the dictation lane goes through the same single-owner handoff every other
session start uses. The tests that matter most are the ones about giving the
stream BACK: a dictation that ends normally, one that is cancelled mid-recording,
and one whose audio source dies under it must all leave the wake loop able to
re-arm its own microphone — a wake word that never comes back is BUG-037, whose
only cure is an app restart.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest

import dodaios.speech.pipeline as pipeline_mod
from dodaios.core.config import DictationConfig
from dodaios.core.protocols import AudioChunk
from dodaios.speech.pipeline import PipelineState, SpeechPipeline

pytestmark = pytest.mark.usefixtures("granted_microphone")


class _FakeTTS:
    name = "fake-tts"
    supports_streaming = False

    async def synthesize(self, text: str, **_kwargs) -> AsyncIterator[bytes]:
        if False:  # pragma: no cover - protocol-shaped empty iterator
            yield text.encode()


class _StubSTT:
    """Returns nothing, so no test here depends on a transcription."""

    async def transcribe_pcm(self, pcm: bytes, **_kwargs):
        class _Empty:
            text = ""
            language = ""

        return _Empty()


class _ControlledMic:
    """A microphone whose open/close edges and frames the test drives."""

    def __init__(self, queue_depth: int = 63) -> None:
        self.frames: asyncio.Queue[AudioChunk | BaseException] = asyncio.Queue()
        self.entered = asyncio.Event()
        self.open_count = 0
        self.close_count = 0
        self.closed = False
        #: Mirrors ``MicrophoneCapture``: the bound a borrower may re-set for
        #: the kind of consumer it is, and every depth it was ever left at.
        self.queue_depth = queue_depth
        self.depth_history: list[int] = []

    def set_queue_depth(self, max_queue_chunks: int) -> int:
        previous = self.queue_depth
        self.queue_depth = max(1, int(max_queue_chunks))
        self.depth_history.append(self.queue_depth)
        return previous

    async def __aenter__(self) -> _ControlledMic:
        self.open_count += 1
        self.closed = False
        self.entered.set()
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        self.closed = True
        self.close_count += 1
        return False

    async def stream(self) -> AsyncIterator[AudioChunk]:
        while True:
            item = await self.frames.get()
            if isinstance(item, BaseException):
                raise item
            yield item
            self.frames.task_done()


class _NeverWake:
    async def detect(self, chunks: AsyncIterator[AudioChunk]) -> AsyncIterator[str]:
        async for _chunk in chunks:
            await asyncio.Event().wait()
        if False:  # pragma: no cover - protocol-shaped async iterator
            yield ""


def _chunk(pcm: bytes, *, timestamp_ns: int = 1) -> AudioChunk:
    return AudioChunk(pcm=pcm, sample_rate=16_000, timestamp_ns=timestamp_ns)


def _wake_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[SpeechPipeline, _ControlledMic, list[int]]:
    """A pipeline whose every ``MicrophoneCapture`` is the same fake device."""
    mic = _ControlledMic()
    factory_calls: list[int] = []

    def _mic_factory(**_kwargs) -> _ControlledMic:
        factory_calls.append(1)
        return mic

    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", _mic_factory)
    pipeline = SpeechPipeline(tts=_FakeTTS(), bus=None)
    pipeline._wake_enabled = True
    pipeline._wake = _NeverWake()  # type: ignore[assignment]
    pipeline._utterance_stt = _StubSTT()
    # No live preview: this file is about the microphone lease, not transcription.
    pipeline._dictation_cfg = DictationConfig(partial_interval_s=0.0, sound=False)
    pipeline._dictation_anchor_primed = True
    monkeypatch.setattr(pipeline, "_dictation_resolution", lambda: SimpleNamespace(recognizers=()))
    pipeline._state = PipelineState.IDLE

    async def _no_delivery(**_kwargs) -> str:
        return ""

    pipeline._finish_dictation = _no_delivery  # type: ignore[assignment]
    return pipeline, mic, factory_calls


# --------------------------------------------------------------------------
# The handoff itself
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_dictation_takes_the_live_wake_microphone_instead_of_opening_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline, mic, factory_calls = _wake_pipeline(monkeypatch)

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)
    assert len(factory_calls) == 1

    marker = _chunk(b"dictated-word")
    async with pipeline._capture_dictation_input() as source:
        # Still exactly one device open, and it is the wake loop's.
        assert len(factory_calls) == 1
        assert mic.closed is False
        await mic.frames.put(marker)
        assert await asyncio.wait_for(anext(source.stream()), timeout=1.0) is marker

    await asyncio.wait_for(wake_task, timeout=1.0)
    assert len(factory_calls) == 1
    assert mic.open_count == 1
    assert mic.close_count == 1
    assert pipeline._wake_capture_released.is_set()


@pytest.mark.asyncio
@pytest.mark.usefixtures("speech_by_loudness")
@pytest.mark.parametrize("already_offered", [False, True])
async def test_dictation_keeps_the_first_word_but_no_wake_audio(
    monkeypatch: pytest.MonkeyPatch, already_offered: bool
) -> None:
    """Keep the press-to-claim interval, including on an already offered stream."""
    from dodaios.dictation.take import Take

    pipeline, mic, factory_calls = _wake_pipeline(monkeypatch)
    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)
    await mic.frames.put(_chunk(b"\x01\x00" * 512))
    await asyncio.wait_for(mic.frames.join(), timeout=1.0)
    if already_offered:
        pipeline._wake_stop_event.set()
        await asyncio.wait_for(pipeline._wake_handoff_ready.wait(), timeout=1.0)

    claim = pipeline._claim_wake_capture_for_dictation
    release = asyncio.Event()

    async def delayed_claim():
        await release.wait()
        return await claim()

    monkeypatch.setattr(pipeline, "_claim_wake_capture_for_dictation", delayed_claim)
    first = b"\x00\x08" * 256
    last = b"\x00\x10" * 512
    reached_take = asyncio.Event()
    recorded: list[bytes] = []
    feed = Take.feed

    def observe(take: Take, pcm: bytes) -> None:
        recorded.append(pcm)
        feed(take, pcm)
        if pcm == last:
            reached_take.set()

    monkeypatch.setattr(Take, "feed", observe)
    assert pipeline.start_dictation(target="chat", source="ws")
    pressed = pipeline._dictation_pressed_ns
    task = pipeline._dictation_task
    assert task is not None
    # A callback already queued at the press must stay out even if it runs late.
    await mic.frames.put(_chunk(b"\x02\x00" * 512, timestamp_ns=pressed))
    # The 32 ms callback straddles the click. Only the last 16 ms belong.
    mixed = b"\x03\x00" * 256 + first
    await mic.frames.put(_chunk(mixed, timestamp_ns=pressed + 16_000_000))
    await asyncio.wait_for(mic.frames.join(), timeout=1.0)
    release.set()
    if not already_offered:
        await asyncio.wait_for(pipeline._wake_handoff_ready.wait(), timeout=1.0)
    await mic.frames.put(_chunk(last, timestamp_ns=pressed + 48_000_000))
    await asyncio.wait_for(reached_take.wait(), timeout=2.0)
    assert pipeline.stop_dictation()
    await asyncio.wait_for(task, timeout=2.0)
    await asyncio.wait_for(wake_task, timeout=1.0)
    assert len(factory_calls) == mic.open_count == mic.close_count == 1
    assert recorded == [first, last]


@pytest.mark.asyncio
async def test_the_borrowed_stream_is_deepened_for_the_dictation_and_handed_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A borrowed wake stream must not keep the wake detector's shallow bound.

    The wake mic is opened shallow on purpose — a detector scoring seconds-old
    audio is its own bug. But a dictation is a BULK consumer: every frame is a
    word, and the queue's drop-oldest policy deletes speech rather than
    staleness. Live telemetry over 797 dictations: 56 % lost frames this way,
    the worst 7.4 s out of a 15.4 s recording, all reported as clean successes.

    The deep bound written for dictation only ever applied to the fallback
    capture, which never runs on an install with a wake word — so it protected
    nobody. Both halves are pinned here: it is raised while the dictation owns
    the stream, and it is PUT BACK, or this fix simply trades itself for the
    missed-wake-word bug.
    """
    pipeline, mic, _factory_calls = _wake_pipeline(monkeypatch)
    shallow = mic.queue_depth

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)
    assert mic.queue_depth == shallow

    async with pipeline._capture_dictation_input():
        assert mic.queue_depth == pipeline_mod._DICTATION_CAPTURE_QUEUE_CHUNKS
        assert mic.queue_depth > shallow

    assert mic.queue_depth == shallow
    assert mic.depth_history == [
        pipeline_mod._DICTATION_CAPTURE_QUEUE_CHUNKS,
        shallow,
    ]
    await asyncio.wait_for(wake_task, timeout=1.0)


@pytest.mark.asyncio
async def test_the_depth_is_restored_even_when_the_dictation_blows_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crash inside the recording must not leave wake deaf-by-staleness."""
    pipeline, mic, _factory_calls = _wake_pipeline(monkeypatch)
    shallow = mic.queue_depth

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)

    with pytest.raises(RuntimeError, match="recording fell over"):
        async with pipeline._capture_dictation_input():
            assert mic.queue_depth > shallow
            raise RuntimeError("recording fell over")

    assert mic.queue_depth == shallow
    await asyncio.wait_for(wake_task, timeout=1.0)


@pytest.mark.asyncio
async def test_a_handoff_without_a_capture_behind_it_still_dictates() -> None:
    """A hand-fed buffer (every unit test, and the Restore route) has no mic.

    The re-bound is a safeguard, never a gate: nothing about it may turn a
    missing attribute into a failed dictation.
    """
    buffer = pipeline_mod._SessionInputBuffer()

    assert buffer.capture is None


@pytest.mark.asyncio
async def test_a_dictation_opens_one_capture_when_no_wake_stream_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The headless / wake-parked case: nothing to take over, so open one."""
    pipeline, mic, factory_calls = _wake_pipeline(monkeypatch)
    assert pipeline._wake_capture_released.is_set()

    async with pipeline._capture_dictation_input() as source:
        assert len(factory_calls) == 1
        marker = _chunk(b"first-word")
        await mic.frames.put(marker)
        assert await asyncio.wait_for(anext(source.stream()), timeout=1.0) is marker

    assert mic.close_count == 1


@pytest.mark.asyncio
async def test_a_pipeline_without_wake_plumbing_still_dictates() -> None:
    """Unit-test pipelines built via ``__new__`` have no handoff events."""
    bare = SpeechPipeline.__new__(SpeechPipeline)
    assert await bare._claim_wake_capture_for_dictation() is None


# --------------------------------------------------------------------------
# Giving the stream back — the part a restart would otherwise be needed for
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_wake_loop_gets_its_microphone_back_after_a_dictation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full lane: start the dictation, stop it, and re-arm wake on one device."""
    pipeline, mic, factory_calls = _wake_pipeline(monkeypatch)

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)

    assert pipeline.start_dictation(target="chat") is True
    dictation = pipeline._dictation_task
    assert dictation is not None
    # The wake stream is handed over, not duplicated.
    await asyncio.wait_for(pipeline._wake_handoff_ready.wait(), timeout=1.0)
    end = pipeline._dictation_pressed_ns + 500_000_000
    await mic.frames.put(_chunk(b"\x01\x02" * 8_000, timestamp_ns=end))
    await asyncio.sleep(0)
    assert len(factory_calls) == 1

    pipeline.stop_dictation()
    await asyncio.wait_for(dictation, timeout=2.0)
    await asyncio.wait_for(wake_task, timeout=1.0)

    assert mic.open_count == 1
    assert mic.close_count == 1
    assert pipeline._wake_capture_released.is_set()
    # And the gate that kept wake quiet is open again, so the next
    # ``_run_parallel_wake`` can re-open the device.
    assert pipeline._dictation_blocks_activation() is False

    mic.entered.clear()
    rearmed = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)
    assert mic.open_count == 2
    rearmed.cancel()
    with pytest.raises(asyncio.CancelledError):
        await rearmed


@pytest.mark.asyncio
async def test_a_cancelled_dictation_still_releases_the_wake_microphone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The crash path: nothing runs an orderly stop, and wake must still return."""
    pipeline, mic, _factory_calls = _wake_pipeline(monkeypatch)

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)

    assert pipeline.start_dictation(target="chat") is True
    dictation = pipeline._dictation_task
    assert dictation is not None
    await asyncio.wait_for(pipeline._wake_handoff_ready.wait(), timeout=1.0)

    dictation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await dictation

    await asyncio.wait_for(wake_task, timeout=1.0)
    assert mic.close_count == 1
    assert pipeline._wake_capture_released.is_set()
    assert pipeline._dictation_blocks_activation() is False


@pytest.mark.asyncio
async def test_a_dying_audio_source_ends_the_dictation_and_frees_wake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The device disappears mid-dictation — both lanes have to unwind."""
    pipeline, mic, _factory_calls = _wake_pipeline(monkeypatch)

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)

    assert pipeline.start_dictation(target="chat") is True
    dictation = pipeline._dictation_task
    assert dictation is not None
    await asyncio.wait_for(pipeline._wake_handoff_ready.wait(), timeout=1.0)

    await mic.frames.put(RuntimeError("input device went away"))

    await asyncio.wait_for(dictation, timeout=2.0)
    await asyncio.wait_for(wake_task, timeout=1.0)
    assert mic.close_count == 1
    assert pipeline._wake_capture_released.is_set()


# --------------------------------------------------------------------------
# The detectors must not eat the dictated words (AP-24)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_wake_detectors_are_starved_while_a_dictation_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dictation that did NOT take the stream still must not feed wake.

    Reachable whenever the wake microphone opens while a dictation is already
    recording on its own capture. Feeding those frames to a detector both risks
    tripping the wake word on the user's dictated words and runs a second
    consumer on the same native engine.
    """
    pipeline, mic, _factory_calls = _wake_pipeline(monkeypatch)

    seen: list[AudioChunk] = []

    class _CountingWake:
        async def detect(self, chunks: AsyncIterator[AudioChunk]) -> AsyncIterator[str]:
            async for chunk in chunks:
                seen.append(chunk)
            if False:  # pragma: no cover - protocol-shaped async iterator
                yield ""

    pipeline._wake = _CountingWake()  # type: ignore[assignment]

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)

    await mic.frames.put(_chunk(b"before"))
    for _ in range(6):
        await asyncio.sleep(0)
    assert len(seen) == 1

    # A dictation is now running on its own capture (the gate is a plain state
    # gate, so the test can set it exactly as ``start_dictation`` does).
    blocking = asyncio.create_task(asyncio.Event().wait())
    pipeline._dictation_task = blocking  # type: ignore[assignment]
    pipeline._dictation_wake_block_until = pipeline_mod.time.time() + 300.0
    try:
        await mic.frames.put(_chunk(b"dictated"))
        for _ in range(6):
            await asyncio.sleep(0)
        assert len(seen) == 1, "dictated audio must never reach a wake detector"
    finally:
        blocking.cancel()
        pipeline._dictation_task = None

    await mic.frames.put(_chunk(b"after"))
    for _ in range(6):
        await asyncio.sleep(0)
    assert len(seen) == 2, "wake hears again the moment the dictation is over"

    wake_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await wake_task


@pytest.mark.asyncio
@pytest.mark.parametrize("finished", [False, True])
async def test_a_wake_dropped_by_a_dictation_says_so_in_the_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, finished: bool
) -> None:
    """The pre-emit gate used to hardcode "desktop activation is unavailable".

    That line is read during live diagnoses, and naming the window when the real
    cause is a running dictation is exactly the wrong-cause detour the shared
    reason resolver exists to prevent.
    """
    pipeline, mic, _factory_calls = _wake_pipeline(monkeypatch)

    release = asyncio.Event()

    class _HeldWake:
        async def detect(self, chunks: AsyncIterator[AudioChunk]) -> AsyncIterator[str]:
            await anext(chunks)
            await release.wait()
            yield "jarvis"

    pipeline._wake = _HeldWake()  # type: ignore[assignment]

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)
    await mic.frames.put(_chunk(b"hey"))
    for _ in range(6):
        await asyncio.sleep(0)

    blocking = asyncio.create_task(asyncio.Event().wait())
    pipeline._dictation_task = blocking  # type: ignore[assignment]
    pipeline._dictation_wake_block_until = pipeline_mod.time.time() + 300.0
    try:
        if finished:
            # A brief dictation was cancelled before it could claim the
            # capture. The worker result is stale even with the gate open.
            pipeline._dictation_pressed_ns = pipeline_mod.time.time_ns()
            pipeline._dictation_task = None
            assert pipeline._activation_allowed()
        with caplog.at_level("INFO", logger="dodaios.speech.pipeline"):
            release.set()
            await asyncio.wait_for(wake_task, timeout=2.0)
        messages = [r.getMessage() for r in caplog.records]
        reason = "dictation took over" if finished else "a dictation is running"
        assert any(f"Wake detection discarded: {reason}" in m for m in messages), messages
        assert not pipeline._call_event.is_set()
    finally:
        blocking.cancel()
        pipeline._dictation_task = None


@pytest.mark.asyncio
async def test_a_wake_side_that_never_confirms_its_release_cannot_hold_the_dictation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REGRESSION (BUG-191 family): the lease waited for the confirmation forever.

    A wake owner whose teardown wedges never sets ``_wake_capture_released``.
    The dictation used to await it with no bound, so its task never ended,
    every later press was refused as "already running", and only a restart
    cleared it. The wait is bounded now: the wake side is told, the dictation
    finishes.
    """
    pipeline, mic, _ = _wake_pipeline(monkeypatch)
    monkeypatch.setattr(pipeline_mod, "_DICTATION_WAKE_RELEASE_TIMEOUT_S", 0.05)

    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), timeout=1.0)

    async def _dictate_under_a_wedged_wake() -> None:
        async with pipeline._capture_dictation_input():
            # The confirmation nobody will ever give: swap in an event no
            # teardown knows about, so the wait can only end on its bound.
            pipeline._wake_capture_released = asyncio.Event()

    await asyncio.wait_for(_dictate_under_a_wedged_wake(), timeout=1.0)
    await asyncio.wait_for(wake_task, timeout=1.0)


@pytest.mark.asyncio
async def test_delayed_key_callback_retains_only_the_owned_wake_overlap(monkeypatch):
    from dodaios.trigger.hotkey import _TimedEdge

    pipeline, mic, calls = _wake_pipeline(monkeypatch)
    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    await asyncio.wait_for(mic.entered.wait(), 2)
    pressed = pipeline_mod.time.time_ns() - 250_000_000
    early = b"\x01\x00" * 512
    wanted = b"\x00\x08" * 256
    await mic.frames.put(_chunk(early, timestamp_ns=pressed - 1))
    await mic.frames.put(_chunk(early[:512] + wanted, timestamp_ns=pressed + 16_000_000))
    await asyncio.wait_for(mic.frames.join(), timeout=2)
    heard = asyncio.Event()
    finished = asyncio.Event()
    recorded = []

    async def observe():
        async with pipeline._capture_dictation_input() as source:
            recorded.append((await anext(source.stream())).pcm)
            heard.set()
            await finished.wait()

    async def edges():
        yield _TimedEdge("dictate_press", pressed)
        await asyncio.wait_for(heard.wait(), 2)
        yield _TimedEdge("dictate_release", pressed + 200_000_000)

    monkeypatch.setattr(pipeline, "_dictation_session", observe)
    try:
        await pipeline._hotkey_loop(SimpleNamespace(events=edges))
        assert pipeline._dictation_pressed_ns == pressed
        assert pipeline._dictation_stopped_ns == pressed + 200_000_000
        assert pipeline._dictation_edge_ns == 0
        assert recorded == [wanted]
        assert len(calls) == 1
    finally:
        finished.set()
        if pipeline._dictation_task is not None:
            await asyncio.wait_for(pipeline._dictation_task, 3)
        wake_task.cancel()
        await asyncio.gather(wake_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_final_block_crossing_key_up_keeps_only_the_pre_release_samples(monkeypatch):
    pipeline, _, _ = _wake_pipeline(monkeypatch)
    pipeline._dictation_stop_event = asyncio.Event()
    pipeline._dictation_stop_event.set()
    pipeline._dictation_stopped_ns = 1_000_000_000
    wanted = b"\x00\x10" * 256
    after = b"\x00\x12" * 256

    async def audio():
        yield _chunk(wanted + after, timestamp_ns=1_016_000_000)
        yield _chunk(after, timestamp_ns=1_032_000_000)

    recorded = []
    quality = SimpleNamespace(add_chunk=lambda *_args, **_kwargs: None)
    await pipeline._drain_dictation(
        SimpleNamespace(stream=audio), SimpleNamespace(feed=recorded.append), quality
    )
    assert recorded == [wanted]


@pytest.mark.asyncio
async def test_an_agents_call_sees_the_level_of_the_open_wake_microphone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The call opens no second microphone, and idle room noise still reaches no window."""
    from dodaios.audio import mic_level
    from dodaios.ui.web.server_parts import websocket

    pipeline, mic, factory_calls = _wake_pipeline(monkeypatch)
    monkeypatch.setattr(websocket, "_get_speech_pipeline_cached", lambda: pipeline)
    mic_level.reset_for_tests()
    levels: list[float] = []
    unsubscribe = mic_level.subscribe(levels.append)
    wake_task = asyncio.create_task(pipeline._run_parallel_wake())
    loud = _chunk(b"\x00\x40" * 512)
    try:
        await asyncio.wait_for(mic.entered.wait(), timeout=1.0)
        await mic.frames.put(loud)
        await asyncio.wait_for(mic.frames.join(), timeout=1.0)
        assert not levels and not websocket._voice_input_streaming_active()
        mic_level.watch("call")
        await mic.frames.put(loud)
        await asyncio.wait_for(mic.frames.join(), timeout=1.0)
        assert levels[-1] > 0.5 and websocket._voice_input_streaming_active()
        mic_level.unwatch("call")
        assert not websocket._voice_input_streaming_active()
        assert len(factory_calls) == 1
    finally:
        mic_level.unwatch("call")
        unsubscribe()
        mic_level.reset_for_tests()
        wake_task.cancel()
        await asyncio.gather(wake_task, return_exceptions=True)
