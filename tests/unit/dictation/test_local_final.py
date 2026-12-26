"""The on-device final pass: spawn gating, crossable failures, worker replacement.

No subprocess and no model anywhere here — the worker proxy is a fake with the
``transcribe(samples, language, beam_size)`` surface of ``_WorkerModel``.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import dodaios.dictation.local_final as local_final_mod
from dodaios.dictation.local_final import (
    FINAL_BEAM_SIZE,
    FINAL_COMPUTE,
    LocalEngineUnavailable,
    LocalFinalSTT,
)
from dodaios.dictation.recognition_io import run_delivery_io, run_recognizer_setup
from dodaios.speech.stt_failure import classify_stt_failure, is_crossable_failure

#: The slice of faster-whisper's accepted codes these tests speak.
_KNOWN_LANGUAGE_CODES = frozenset({"de", "en", "es"})


class _FakeWorker:
    def __init__(self, device: str = "cuda", *, fail: str = "") -> None:
        self.device = device
        self.compute = "int8_float16"
        self.calls: list[dict[str, Any]] = []
        self.closed = False
        self._fail = fail

    def transcribe(
        self, samples: Any, language: str | None = None, beam_size: int = 1, **_: Any
    ) -> tuple[list[Any], Any]:
        self.calls.append(
            {"n": int(np.asarray(samples).size), "language": language, "beam": beam_size}
        )
        # faster-whisper takes an ISO code or nothing, and answers anything else
        # with a ValueError listing its 99 codes. The fake used to accept every
        # string, which is why "auto" reached the live worker on every press.
        if language is not None and language not in _KNOWN_LANGUAGE_CODES:
            raise ValueError(
                f"{language!r} is not a valid language code "
                "(accepted language codes: de, en, es, ...)"
            )
        if self._fail:
            raise RuntimeError(self._fail)
        segments = [
            SimpleNamespace(start=0.0, end=1.2, text=" Hallo"),
            SimpleNamespace(start=1.2, end=2.0, text=" Welt."),
        ]
        info = SimpleNamespace(language="de", language_probability=0.97)
        return segments, info

    def close(self) -> None:
        self.closed = True


def _pcm(seconds: float = 1.0) -> bytes:
    return (np.zeros(int(16_000 * seconds), dtype="<i2") + 1000).tobytes()


@pytest.fixture
def _local_ok(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """faster-whisper present, plenty of free memory, a CUDA worker on spawn."""
    import dodaios.dictation.local_preview as preview_mod
    import dodaios.hardware.detection as detection

    spawned: dict[str, Any] = {"args": []}

    def _spawn(model_name: str, *, compute: str | None = None) -> _FakeWorker:
        spawned["args"].append((model_name, compute))
        return spawned.get("next") or _FakeWorker()

    monkeypatch.setattr(preview_mod, "faster_whisper_available", lambda: True)
    monkeypatch.setattr(preview_mod, "_spawn_worker_model", _spawn)
    monkeypatch.setattr(detection, "free_accelerator_gb", lambda: (6.0, "nvml"))
    return spawned


def test_a_worker_error_is_a_crossable_failure() -> None:
    reason = classify_stt_failure(LocalEngineUnavailable("card is full"))
    assert reason == "unavailable"
    assert is_crossable_failure(reason)


def test_the_final_pass_decodes_with_a_beam_and_keeps_the_timings(
    _local_ok: dict[str, Any],
) -> None:
    stt = LocalFinalSTT("large-v3-turbo")

    transcript = asyncio.run(stt.transcribe_pcm(_pcm(2.0), language=None))

    assert _local_ok["args"] == [("large-v3-turbo", FINAL_COMPUTE)]
    assert transcript.text == "Hallo Welt."
    assert transcript.raw_text == "Hallo Welt."
    assert transcript.language == "de"
    assert transcript.segments[-1]["end"] == 2.0
    worker = stt._worker
    assert worker.calls[0]["beam"] == FINAL_BEAM_SIZE
    assert worker.calls[0]["language"] is None
    assert stt.last_used_model == "large-v3-turbo"
    assert stt.provider_label == "faster-whisper"
    assert stt.is_warm


def test_auto_recognition_reaches_the_decoder_as_detect_it_yourself(
    _local_ok: dict[str, Any],
) -> None:
    """ "auto" is a SETTING, not a language. faster-whisper answers the word
    itself with a ValueError, which killed the worker, locked the local pass
    out for a minute and sent every press to the cloud (live logs 2026-09-03)."""
    stt = LocalFinalSTT()

    transcript = asyncio.run(stt.transcribe_pcm(_pcm(), language="auto"))

    assert stt._worker.calls[0]["language"] is None
    assert transcript.text == "Hallo Welt."
    assert transcript.language == "de"  # what the decoder detected, not "auto"
    assert stt.is_warm  # the worker survived — nothing crossed to the cloud


def test_a_pinned_language_still_reaches_the_decoder(
    _local_ok: dict[str, Any],
) -> None:
    stt = LocalFinalSTT()

    asyncio.run(stt.transcribe_pcm(_pcm(), language="de"))

    assert stt._worker.calls[0]["language"] == "de"


def test_a_full_card_declines_the_spawn_and_crosses_over(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import dodaios.hardware.detection as detection

    monkeypatch.setattr(detection, "free_accelerator_gb", lambda: (0.8, "nvml"))
    stt = LocalFinalSTT(min_free_gb=1.5)

    with pytest.raises(LocalEngineUnavailable) as caught:
        asyncio.run(stt.transcribe_pcm(_pcm()))

    assert "0.8 GB" in str(caught.value)
    assert _local_ok["args"] == []  # never spawned
    assert not stt.is_warm


def test_unknown_free_memory_never_blocks_the_spawn(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apple unified memory / ROCm have no cheap reading — refusing on a number
    nobody can read would brick every such box (AP-22 shape)."""
    import dodaios.hardware.detection as detection

    monkeypatch.setattr(detection, "free_accelerator_gb", lambda: (0.0, "none"))
    stt = LocalFinalSTT(min_free_gb=1.5)

    transcript = asyncio.run(stt.transcribe_pcm(_pcm()))

    assert transcript.text == "Hallo Welt."


def test_a_cpu_only_worker_is_declined(_local_ok: dict[str, Any]) -> None:
    """A beam-search turbo decode of a 25 s window on a CPU is slower than the
    cloud it would replace; the preview keeps a CPU floor, the final pass not."""
    cpu_worker = _FakeWorker(device="cpu")
    _local_ok["next"] = cpu_worker
    stt = LocalFinalSTT()

    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))

    assert cpu_worker.closed
    assert "CPU" in stt.unavailable_reason


def test_a_computer_without_an_accelerator_is_asked_once(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An Apple M4, 2026-11-12: the worker can only come up on the CPU there, and
    it was started again every minute. Each start loaded the whole checkpoint
    (12 to 26 s) on the path of a dictation, which waited for the decline before
    its audio went to the keyed provider behind."""
    import dodaios.hardware.detection as detection

    monkeypatch.setattr(detection, "free_accelerator_gb", lambda: (0.0, "none"))
    _local_ok["next"] = _FakeWorker(device="cpu")
    stt = LocalFinalSTT()

    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))
    assert len(_local_ok["args"]) == 1

    stt._next_attempt_at = 0.0  # the retry is due
    with pytest.raises(LocalEngineUnavailable) as caught:
        asyncio.run(stt.transcribe_pcm(_pcm()))
    stt._next_attempt_at = 0.0
    stt.warm_up()  # the start at key-down asks the same question

    assert len(_local_ok["args"]) == 1  # never started again
    assert "CPU" in str(caught.value)
    assert is_crossable_failure(classify_stt_failure(caught.value))
    assert "CPU" in stt.unavailable_reason


def test_a_cpu_start_beside_a_card_is_tried_again(_local_ok: dict[str, Any]) -> None:
    """Where a card answers, the CPU was a passing state (the card was full for
    one start): the next attempt may come up on the card."""
    _local_ok["next"] = _FakeWorker(device="cpu")
    stt = LocalFinalSTT()

    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))

    _local_ok["next"] = _FakeWorker(device="cuda")
    stt._next_attempt_at = 0.0  # the retry is due
    transcript = asyncio.run(stt.transcribe_pcm(_pcm()))

    assert len(_local_ok["args"]) == 2
    assert transcript.text == "Hallo Welt."


def test_a_computer_without_an_accelerator_decodes_once_nothing_stands_behind(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The decline is about the provider behind. When the lane is rebuilt
    without one, the CPU is the only engine there is and it is used."""
    import dodaios.hardware.detection as detection

    monkeypatch.setattr(detection, "free_accelerator_gb", lambda: (0.0, "none"))
    _local_ok["next"] = _FakeWorker(device="cpu")
    stt = LocalFinalSTT()
    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))

    stt._allow_cpu = True  # what the lane sets when no cloud provider is keyed
    stt._next_attempt_at = 0.0
    transcript = asyncio.run(stt.transcribe_pcm(_pcm()))

    assert transcript.text == "Hallo Welt."
    assert stt.device == "cpu"


def test_an_unreadable_accelerator_probe_keeps_the_retry(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import dodaios.hardware.detection as detection

    def _broken() -> tuple[float, str]:
        raise OSError("driver went away")

    _local_ok["next"] = _FakeWorker(device="cpu")
    stt = LocalFinalSTT(min_free_gb=0.0)  # the spawn gate does not ask the card
    monkeypatch.setattr(detection, "free_accelerator_gb", _broken)

    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))
    stt._next_attempt_at = 0.0
    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))

    assert len(_local_ok["args"]) == 2


def test_a_missing_runtime_is_declined_without_probing_the_card(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import dodaios.dictation.local_preview as preview_mod

    monkeypatch.setattr(preview_mod, "faster_whisper_available", lambda: False)
    stt = LocalFinalSTT()

    stt.warm_up()  # quiet — a warm-up must never raise

    assert not stt.is_warm
    assert "faster-whisper" in stt.unavailable_reason


def test_a_failing_worker_is_replaced_and_the_call_crosses_over(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = _FakeWorker(fail="preview worker exited")
    _local_ok["next"] = broken
    stt = LocalFinalSTT()

    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))

    assert broken.closed
    assert not stt.is_warm
    # The retry window keeps a dying worker from being respawned on every press…
    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm()))
    assert len(_local_ok["args"]) == 1
    # …and ``recover()`` opens it again at once (AP-24: replace, never wait).
    _local_ok["next"] = None
    stt.recover()
    transcript = asyncio.run(stt.transcribe_pcm(_pcm()))
    assert transcript.text == "Hallo Welt."
    assert len(_local_ok["args"]) == 2


def test_a_press_during_a_cold_spawn_crosses_instead_of_waiting_it_out(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cold spawn takes minutes on a contended box (137 s measured on the
    2026-09-03 boot). A press must not park a worker thread behind it — it
    crosses to the cloud and comes back to the local engine once it is up."""
    import dodaios.dictation.local_preview as preview_mod

    release = threading.Event()
    spawning = threading.Event()

    spawns: list[str] = []

    def _slow_spawn(model_name: str, *, compute: str | None = None) -> _FakeWorker:
        spawns.append(model_name)
        spawning.set()
        release.wait(timeout=5.0)
        return _FakeWorker()

    monkeypatch.setattr(preview_mod, "_spawn_worker_model", _slow_spawn)
    stt = LocalFinalSTT()

    warmer = threading.Thread(target=stt.warm_up, name="test-warmup")
    warmer.start()
    try:
        assert spawning.wait(timeout=5.0)
        assert stt.is_loading is True  # starting, not wedged

        with pytest.raises(LocalEngineUnavailable) as caught:
            asyncio.run(stt.transcribe_pcm(_pcm()))
        assert "still starting" in str(caught.value)
        # Crossable, so the chain reaches the cloud rather than ending the press.
        assert is_crossable_failure(classify_stt_failure(caught.value))
    finally:
        release.set()
        warmer.join(timeout=5.0)

    assert stt.is_warm
    assert stt.is_loading is False
    # One spawn, not two: the press never started a second worker on the card.
    assert len(spawns) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("previous_press", [False, True])
async def test_stop_during_warmup_keeps_the_recording_or_uses_a_stand_in(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    speech_by_loudness: None, fallback: bool, previous_press: bool,
) -> None:
    from dodaios.dictation import local_preview
    from dodaios.dictation.take import Recognizer, Take

    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    worker = _FakeWorker()
    spawns = []

    def spawn(model_name: str, *, compute: str | None = None) -> _FakeWorker:
        spawns.append(model_name)
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return worker

    class StandIn:
        async def transcribe_pcm(self, pcm: bytes, **kwargs: Any) -> Any:
            return SimpleNamespace(text="backup", language="en")

    monkeypatch.setattr(local_preview, "_spawn_worker_model", spawn)
    local = LocalFinalSTT()
    chain = [Recognizer("local", local, on_device=True)]
    if fallback:
        chain.append(Recognizer("backup", StandIn()))
    take = Take(chain, on_partial=lambda *_: None)
    previous = None
    if previous_press:
        previous = asyncio.create_task(asyncio.to_thread(local.warm_up))
        await asyncio.wait_for(started.wait(), 2)
    take.warm()
    try:
        await asyncio.wait_for(started.wait(), 2)
        take.feed(_pcm(0.4))
        final = asyncio.create_task(take.finish())
        if fallback:
            result = await asyncio.wait_for(final, 2)
            assert result.text == "backup"
        else:
            # Keep the loader blocked past the ordinary half-second retry.
            done, _ = await asyncio.wait({final}, timeout=0.8)
            assert not done
            release.set()
            result = await asyncio.wait_for(final, 2)
            assert result.text == "Hallo Welt."  # i18n-allow: scripted worker output
            assert result.calls == 1
            assert result.lost_audio_s == 0
        assert len(spawns) == 1
    finally:
        release.set()
        take.cancel()
        if previous is not None:
            await previous
        await asyncio.to_thread(local.close)


def test_is_loading_is_false_when_nothing_is_starting(_local_ok: dict[str, Any]) -> None:
    """The dictation lane reads this to tell a slow first load from a hang; it
    must not claim a load that is not happening."""
    stt = LocalFinalSTT()

    assert stt.is_loading is False
    asyncio.run(stt.transcribe_pcm(_pcm()))
    assert stt.is_loading is False
    assert stt.is_warm


def test_a_second_caller_replaces_an_abandoned_worker(
    _local_ok: dict[str, Any],
) -> None:
    """A call that outlived its ceiling left a response in the pipe; reading
    it as the answer to the NEXT press would deliver someone else's words."""
    stt = LocalFinalSTT()
    asyncio.run(stt.transcribe_pcm(_pcm()))
    first_worker = stt._worker
    assert stt._call_lock.acquire(blocking=False)  # simulate the abandoned call
    try:
        with pytest.raises(LocalEngineUnavailable):
            asyncio.run(stt.transcribe_pcm(_pcm()))
    finally:
        stt._call_lock.release()
    assert first_worker.closed
    assert not stt.is_warm


def test_warm_up_spawns_off_the_press_path(_local_ok: dict[str, Any]) -> None:
    stt = LocalFinalSTT()

    stt.warm_up()

    assert stt.is_warm
    assert stt.device == "cuda"
    assert _local_ok["args"] == [(local_final_mod.DEFAULT_FINAL_MODEL, FINAL_COMPUTE)]


@pytest.mark.asyncio
async def test_cancelled_waiter_keeps_the_pipe_guard_until_reader_exits(_local_ok):
    entered, release = threading.Event(), threading.Event()

    class SlowWorker(_FakeWorker):
        def transcribe(self, *args, **kwargs):
            entered.set()
            assert release.wait(3)
            return super().transcribe(*args, **kwargs)

    worker = SlowWorker()
    stt = LocalFinalSTT()
    stt._worker = worker
    task = asyncio.create_task(stt.transcribe_pcm(_pcm()))
    try:
        for _ in range(100):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert worker.closed
        assert stt._call_lock.locked()
        assert stt._worker is None
    finally:
        release.set()
        for _ in range(100):
            if not stt._call_lock.locked():
                break
            await asyncio.sleep(0.01)
    assert not stt._call_lock.locked()
    assert (await stt.transcribe_pcm(_pcm())).text == "Hallo Welt."


def test_local_only_final_pass_keeps_the_isolated_cpu_floor(_local_ok):
    _local_ok["next"] = _FakeWorker(device="cpu")
    stt = LocalFinalSTT(allow_cpu=True)
    assert asyncio.run(stt.transcribe_pcm(_pcm())).text == "Hallo Welt."
    assert stt.device == "cpu"


def test_a_retired_read_cannot_drop_the_replacement(_local_ok, monkeypatch):
    stt = LocalFinalSTT()
    replacement = _FakeWorker()

    class RetiredWorker(_FakeWorker):
        def transcribe(self, *args, **kwargs):
            stt._worker = replacement
            raise RuntimeError("old pipe closed")

    stt._worker = RetiredWorker()
    with pytest.raises(LocalEngineUnavailable):
        stt._transcribe_blocking(_pcm(), None)
    assert stt._worker is replacement
    assert not replacement.closed


# ---------------------------------------------------------------------------
# A busy card (2026-10-27: three renders on the GPU, 15 s spoken -> 13 s wait)
# ---------------------------------------------------------------------------


class _Clock:
    """Stands in for ``time`` inside the module so decode speed is scripted."""

    def __init__(self) -> None:
        self.now = 1000.0

    def perf_counter(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now


class _TimedWorker(_FakeWorker):
    """A decode costs ``rtf[beam]`` seconds per second of audio on the clock."""

    def __init__(self, clock: _Clock, rtf: dict[int, float]) -> None:
        super().__init__()
        self._clock = clock
        self.rtf = rtf

    def transcribe(
        self, samples: Any, language: str | None = None, beam_size: int = 1, **kw: Any
    ) -> tuple[list[Any], Any]:
        self._clock.now += self.rtf[beam_size] * np.asarray(samples).size / 16_000
        return super().transcribe(samples, language=language, beam_size=beam_size, **kw)


@pytest.fixture
def _clocked(
    _local_ok: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> tuple[_Clock, _TimedWorker]:
    clock = _Clock()
    worker = _TimedWorker(clock, {FINAL_BEAM_SIZE: 0.9, 1: 0.5})
    _local_ok["next"] = worker
    monkeypatch.setattr(local_final_mod, "time", clock)
    return clock, worker


def test_a_busy_card_switches_the_next_decodes_to_greedy(
    _clocked: tuple[_Clock, _TimedWorker],
) -> None:
    _clock, worker = _clocked
    stt = LocalFinalSTT()

    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))

    assert [c["beam"] for c in worker.calls] == [FINAL_BEAM_SIZE, 1]


def test_a_free_card_brings_the_beam_back(_clocked: tuple[_Clock, _TimedWorker]) -> None:
    _clock, worker = _clocked
    stt = LocalFinalSTT()
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    worker.rtf = {FINAL_BEAM_SIZE: 0.04, 1: 0.02}  # the render finished

    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))

    assert [c["beam"] for c in worker.calls] == [FINAL_BEAM_SIZE, 1, FINAL_BEAM_SIZE]


def test_a_short_clip_never_moves_the_decode_width(
    _clocked: tuple[_Clock, _TimedWorker],
) -> None:
    _clock, worker = _clocked
    stt = LocalFinalSTT()

    asyncio.run(stt.transcribe_pcm(_pcm(0.5), language="de"))
    asyncio.run(stt.transcribe_pcm(_pcm(0.5), language="de"))

    assert [c["beam"] for c in worker.calls] == [FINAL_BEAM_SIZE, FINAL_BEAM_SIZE]


def test_a_few_seconds_of_audio_say_nothing_about_the_card(
    _clocked: tuple[_Clock, _TimedWorker],
) -> None:
    """A dictation is read at the pauses of the speaker, so most clips are a
    few seconds long. The fixed cost of a call dominates them: 1.3 s of audio
    that took 0.27 s must not count as a busy card."""
    _clock, worker = _clocked
    stt = LocalFinalSTT()

    asyncio.run(stt.transcribe_pcm(_pcm(3.0), language="de"))
    asyncio.run(stt.transcribe_pcm(_pcm(3.0), language="de"))

    assert [c["beam"] for c in worker.calls] == [FINAL_BEAM_SIZE, FINAL_BEAM_SIZE]


def test_a_busy_card_hands_dictations_to_the_cloud_behind_it(
    _clocked: tuple[_Clock, _TimedWorker],
) -> None:
    clock, worker = _clocked
    stt = LocalFinalSTT()
    stt.cloud_behind = True
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))

    with pytest.raises(LocalEngineUnavailable) as caught:
        asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    assert is_crossable_failure(classify_stt_failure(caught.value))
    assert len(worker.calls) == 1


def test_a_busy_card_is_measured_again_in_the_background(
    _clocked: tuple[_Clock, _TimedWorker], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody waits on the re-measurement: the dictation still goes to the
    cloud, and a greedy decode of the same audio runs after it."""
    clock, worker = _clocked
    started: list[threading.Thread] = []
    real_thread = threading.Thread

    def _thread(*args: Any, **kwargs: Any) -> threading.Thread:
        t = real_thread(*args, **kwargs)
        if kwargs.get("name") == "dictation-busy-probe":
            started.append(t)
        return t

    monkeypatch.setattr(local_final_mod.threading, "Thread", _thread)
    stt = LocalFinalSTT()
    stt.cloud_behind = True
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    clock.now += local_final_mod._BUSY_RECHECK_S + 1
    worker.rtf = {FINAL_BEAM_SIZE: 0.04, 1: 0.02}  # the render finished

    with pytest.raises(LocalEngineUnavailable):
        asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    assert len(started) == 1
    started[0].join(timeout=5)

    assert [c["beam"] for c in worker.calls] == [FINAL_BEAM_SIZE, 1]
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    assert [c["beam"] for c in worker.calls] == [FINAL_BEAM_SIZE, 1, FINAL_BEAM_SIZE]


def test_a_dictation_during_the_probe_goes_to_the_cloud_without_killing_the_worker(
    _clocked: tuple[_Clock, _TimedWorker],
) -> None:
    _clock, worker = _clocked
    stt = LocalFinalSTT()
    stt.cloud_behind = True
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    assert stt._call_lock.acquire(blocking=False)
    stt._probe_running = True
    try:
        with pytest.raises(LocalEngineUnavailable):
            asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))
    finally:
        stt._probe_running = False
        stt._call_lock.release()
    assert stt._worker is worker and not worker.closed


def test_without_a_cloud_behind_a_busy_card_still_decodes_locally(
    _clocked: tuple[_Clock, _TimedWorker],
) -> None:
    """A user who keeps audio on the machine never has it sent anywhere."""
    _clock, worker = _clocked
    stt = LocalFinalSTT()
    asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))

    transcript = asyncio.run(stt.transcribe_pcm(_pcm(10.0), language="de"))

    assert transcript.text == "Hallo Welt."
    assert len(worker.calls) == 2


@pytest.mark.asyncio
async def test_recognition_and_delivery_bypass_busy_desktop_queues(_local_ok, monkeypatch):
    from anyio.to_thread import current_default_thread_limiter

    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    busy = asyncio.Event()
    release = threading.Event()
    stt = LocalFinalSTT(idle_release_s=0.0)

    def occupy():
        loop.call_soon_threadsafe(busy.set)
        release.wait(5)

    def deliver(*, text):
        assert threading.get_ident() != loop_thread
        return text

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        patch.setattr(loop, "_default_executor", pool)
        blocked = loop.run_in_executor(None, occupy)
        try:
            await asyncio.wait_for(busy.wait(), 2)
            limit = current_default_thread_limiter()
            patch.setattr(limit, "total_tokens", 1)
            async with asyncio.timeout(3), limit:
                await run_recognizer_setup(stt.warm_up)
                result = await stt.transcribe_pcm(_pcm())
                assert await run_delivery_io(deliver, text=result.text) == "Hallo Welt."
            assert not blocked.done()
            assert len(_local_ok["args"]) == 1
        finally:
            release.set()
            await blocked
            stt.close()


@pytest.mark.asyncio
async def test_warm_decode_dispatches_before_the_next_ui_loop_turn(_local_ok):
    entered = threading.Event()
    threads = []

    class Observed(_FakeWorker):
        def transcribe(self, *args, **kwargs):
            threads.append(threading.current_thread())
            entered.set()
            return super().transcribe(*args, **kwargs)

    _local_ok["next"] = Observed()
    stt = LocalFinalSTT(idle_release_s=0.0)
    await run_recognizer_setup(stt.warm_up)
    try:
        for _ in range(2):
            entered.clear()
            task = asyncio.create_task(stt.transcribe_pcm(_pcm()))
            await asyncio.sleep(0)
            # Deliberately hold the loop. A queued coroutine would never
            # start the decoder while the desktop is busy on this turn.
            assert entered.wait(1.0)
            await task
        assert threads[0] is threads[1] and threads[0].daemon
        assert threads[0] is not threading.current_thread()
    finally:
        stt.close()
    assert stt._reader is None
    await asyncio.to_thread(threads[0].join, 1)
    assert not threads[0].is_alive()


@pytest.mark.asyncio
async def test_cancelled_warmups_keep_their_slots_without_starving_delivery_or_decode(_local_ok):
    from dodaios.dictation.recognition_io import _limit

    loop = asyncio.get_running_loop()
    entered = [asyncio.Event(), asyncio.Event()]
    release = threading.Event()
    unwanted = threading.Event()
    stt = LocalFinalSTT(idle_release_s=0.0)
    stt.warm_up()

    def hold(index):
        loop.call_soon_threadsafe(entered[index].set)
        release.wait(5)

    tasks = [asyncio.create_task(run_recognizer_setup(hold, i)) for i in range(2)]
    try:
        async with asyncio.timeout(3):
            for started in entered:
                await started.wait()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            assert _limit("setup").borrowed_tokens == 2
            queued = asyncio.create_task(run_recognizer_setup(unwanted.set))
            await asyncio.sleep(0)
            queued.cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued
            assert await run_delivery_io(str, 12) == "12"
            assert (await stt.transcribe_pcm(_pcm())).text == "Hallo Welt."
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        stt.close()
    # Wait until a subsequent setup has passed the cancelled request in the queue.
    await asyncio.wait_for(run_recognizer_setup(lambda: None), 3)
    assert not unwanted.is_set()


@pytest.mark.asyncio
async def test_stalled_reads_can_always_be_retired_and_queued_cancellation_frees_the_guard(
    _local_ok,
):
    loop = asyncio.get_running_loop()

    class HeldWorker(_FakeWorker):
        def __init__(self):
            super().__init__()
            self.entered = asyncio.Event()
            self.release = threading.Event()

        def transcribe(self, *args, **kwargs):
            loop.call_soon_threadsafe(self.entered.set)
            assert self.release.wait(5)
            return super().transcribe(*args, **kwargs)

        def close(self):
            self.release.set()
            super().close()

    workers = [HeldWorker(), HeldWorker()]
    readers = [LocalFinalSTT(idle_release_s=0.0) for _ in workers]
    for reader, worker in zip(readers, workers, strict=True):
        reader._worker = worker
    tasks = [asyncio.create_task(reader.transcribe_pcm(_pcm())) for reader in readers]
    queued = LocalFinalSTT(idle_release_s=0.0)
    try:
        async with asyncio.timeout(3):
            for worker in workers:
                await worker.entered.wait()
            waiter = asyncio.create_task(queued.transcribe_pcm(_pcm()))
            await asyncio.sleep(0)
            assert queued._call_lock.locked()
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert not queued._call_lock.locked()
            tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[0]
            assert workers[0].closed and not workers[1].closed
            assert (await queued.transcribe_pcm(_pcm())).text == "Hallo Welt."
            assert queued._worker.calls == [{"n": 16000, "language": None, "beam": FINAL_BEAM_SIZE}]
    finally:
        for obj in workers:
            obj.release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        for instance in [*readers, queued]:
            instance.close()


@pytest.mark.asyncio
async def test_idle_reference_swap_allows_the_event_loop_to_keep_running(_local_ok):
    stt = LocalFinalSTT(idle_release_s=0.0)
    stt.warm_up()
    stt._releasing = True
    assert stt._call_lock.acquire(blocking=False)

    def finish_swap():
        stt._releasing = False
        stt._call_lock.release()

    asyncio.get_running_loop().call_soon(finish_swap)
    try:
        assert (await stt.transcribe_pcm(_pcm())).text == "Hallo Welt."
    finally:
        stt.close()


@pytest.mark.asyncio
async def test_repeated_warmup_never_waits_behind_the_same_cold_build(_local_ok, monkeypatch):
    from dodaios.dictation import local_preview

    loop = asyncio.get_running_loop()
    building = asyncio.Event()
    release = threading.Event()
    calls = []

    def slow_spawn(model_name, *, compute=None):
        calls.append(model_name)
        loop.call_soon_threadsafe(building.set)
        assert release.wait(5)
        return _FakeWorker()

    monkeypatch.setattr(local_preview, "_spawn_worker_model", slow_spawn)
    stt = LocalFinalSTT(idle_release_s=0.0)
    warm = asyncio.create_task(run_recognizer_setup(stt.warm_up))
    try:
        async with asyncio.timeout(3):
            await building.wait()
            await run_recognizer_setup(stt.warm_up)
            assert stt.is_loading and not warm.done()
            assert await run_recognizer_setup(str, 12) == "12"
            with pytest.raises(LocalEngineUnavailable, match="still starting"):
                await stt.transcribe_pcm(_pcm())
    finally:
        release.set()
        await warm
        stt.close()
    assert len(calls) == 1
