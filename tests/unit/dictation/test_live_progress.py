"""Live composer progress is independent of the final transcription boundaries."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from dodaios.dictation import take as module
from dodaios.dictation.take import Recognizer, Take

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("speech_by_loudness")]


class _Words:
    """Each second of synthetic PCM has a unique amplitude naming its word."""

    def __init__(self) -> None:
        self.clips: list[list[str]] = []
        self.active = False

    async def transcribe_pcm(self, pcm: bytes, language: str | None = None) -> SimpleNamespace:
        assert not self.active
        self.active = True
        try:
            await asyncio.sleep(0)
            samples = np.unique(np.frombuffer(pcm, dtype=np.int16))
            words = [f"word{int(n) - 6000}" for n in samples if n]
            self.clips.append(words)
            return SimpleNamespace(text=" ".join(words), language="en")
        finally:
            self.active = False


def _word(index: int) -> bytes:
    return np.full(16384, 6000 + index, dtype=np.int16).tobytes()


async def _settle() -> None:
    for _ in range(12):
        await asyncio.sleep(0)


@pytest.mark.parametrize("local", [True, False])
async def test_words_received_during_a_slow_read_appear_without_another_frame(monkeypatch, local):
    started, release, caught_up = asyncio.Event(), asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(module, "_LIVE_PREVIEW_MIN_INTERVAL_S", 0.0)

    class Delayed(_Words):
        async def transcribe_pcm(self, pcm, language=None):
            started.set()
            await release.wait()
            return await super().transcribe_pcm(pcm, language)

    seen = []

    def show(committed, interim):
        seen.append(f"{committed} {interim}".split())
        if seen[-1][-1] == "word5":
            caught_up.set()

    engine = Delayed()
    take = Take([Recognizer("test", engine, on_device=local)], on_partial=show)
    try:
        async with asyncio.timeout(3):
            take.feed(_word(1))
            await started.wait()
            for index in range(2, 6):
                take.feed(_word(index))
            release.set()
            await caught_up.wait()
            assert len(engine.clips) == 2
            expected = [f"word{i}" for i in range(1, 6)]
            assert seen[-1] == expected
            assert (await take.finish()).text.split() == expected
    finally:
        take.cancel()


async def test_corrected_words_can_replace_an_equal_length_preview() -> None:
    displayed: list[str] = []
    take = Take([], on_partial=lambda c, i: displayed.append(f"{c} {i}".strip()))
    for words in ("take four", "take four", "take more", "take more"):
        take._emit_live_partial(words)
    assert displayed[-1] == "take more"


@pytest.mark.parametrize("local", [True, False])
async def test_live_text_keeps_up_for_forty_seconds_without_a_pause(
    monkeypatch: pytest.MonkeyPatch, local: bool
) -> None:
    now = 10.0
    monkeypatch.setattr(module, "time", SimpleNamespace(perf_counter=lambda: now))
    monkeypatch.setattr(module, "_slow_until", {})
    # Even a cold first recognition must not disable live text for five minutes.
    monkeypatch.setattr(module, "_AHEAD_SLOW_BASE_S", -10.0)
    engine = _Words()
    displayed: list[list[str]] = []
    take = Take(
        [Recognizer("test", engine, on_device=local)],
        on_partial=lambda c, i: displayed.append(f"{c} {i}".split()),
    )
    expected: list[str] = []
    try:
        for index in range(1, 41):
            now += 1.024
            expected.append(f"word{index}")
            take.feed(_word(index))
            await _settle()
            assert displayed[-1] == expected
        assert max(map(len, engine.clips)) <= 9
        final = await take.finish()
        assert final.text.split() == expected
        assert engine.clips[-1] == expected
    finally:
        take.cancel()


async def test_new_piece_does_not_inherit_the_previous_live_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(module, "PIECE_MIN_S", 2.0)
    monkeypatch.setattr(module, "_CUT_LADDER", ((2.0, 0.3),))
    displayed: list[str] = []
    take = Take(
        [Recognizer("test", _Words())],
        on_partial=lambda c, i: displayed.append(f"{c} {i}".strip()),
    )
    try:
        for block in (_word(1), _word(2), bytes(16384), _word(3)):
            take.feed(block)
            await _settle()
        assert displayed[-1] == "word1 word2 word3"
        assert (await take.finish()).text.split() == ["word1", "word2", "word3"]
    finally:
        take.cancel()


async def test_remote_preview_timeout_leaves_the_final_fallback_available(monkeypatch):
    from dodaios.dictation.local_final import LocalEngineUnavailable

    class Starting:
        async def transcribe_pcm(self, pcm, language=None):
            raise LocalEngineUnavailable("still starting")

    class Remote(_Words):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.cancelled = asyncio.Event()
            self.calls = 0

        async def transcribe_pcm(self, pcm, language=None):
            self.calls += 1
            if self.calls == 1:
                self.started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    self.cancelled.set()
            # The real final pass gets its normal budget, even on the same provider.
            await asyncio.sleep(0.06)
            return await super().transcribe_pcm(pcm, language)

    monkeypatch.setattr(module, "_LIVE_PREVIEW_CLOUD_TIMEOUT_S", 0.02)
    monkeypatch.setattr(module, "_LIVE_PREVIEW_MIN_INTERVAL_S", 0.0)
    remote = Remote()
    take = Take(
        [Recognizer("local", Starting(), on_device=True), Recognizer("remote", remote)],
        on_partial=lambda *_: None,
    )
    try:
        async with asyncio.timeout(3):
            take.feed(_word(1))
            await remote.started.wait()
            await remote.cancelled.wait()
            await _settle()
            assert not take._timed_out and not take._set_aside
            take.feed(_word(2))
            await _settle()
            assert remote.calls == 1
            result = await take.finish()
        assert result.text == "word1 word2"
        assert result.lost_audio_s == 0
        assert remote.calls == 2
    finally:
        take.cancel()


@pytest.mark.parametrize("resume", [False, True])
async def test_live_pause_prepares_one_full_local_result_and_never_loses_the_tail(
    monkeypatch, resume
):
    monkeypatch.setattr(module, "_LIVE_PREVIEW_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(module, "_slow_until", {})
    engine = _Words()
    displayed = []
    take = Take(
        [Recognizer("local", engine, on_device=True)],
        on_partial=lambda c, i: displayed.append(f"{c} {i}".split()),
    )
    try:
        # Speech has already moved past the six-second rolling window.
        for index in range(1, 10):
            take.feed(_word(index))
            await _settle()
        assert "word1" not in engine.clips[-1]
        take.feed(bytes(16_384))
        await _settle()
        expected = [f"word{i}" for i in range(1, 10)]
        assert engine.clips[-1] == displayed[-1] == expected
        count = len(engine.clips)
        take.feed(bytes(16_384))
        await _settle()
        assert len(engine.clips) == count
        if resume:
            take.feed(_word(10)[:6400])
            expected.append("word10")
        result = await take.finish()
        assert result.text.split() == expected
        assert len(engine.clips) == count + int(resume)
        assert not result.lost_audio_s
    finally:
        take.cancel()


async def test_extra_pause_read_does_not_call_a_remote_fallback(monkeypatch):
    class Refusing(_Words):
        async def transcribe_pcm(self, pcm, language=None):
            raise RuntimeError("local reader not ready")

    monkeypatch.setattr(module, "_slow_until", {})
    remote = _Words()
    take = Take(
        [Recognizer("local", Refusing(), on_device=True), Recognizer("remote", remote)],
        on_partial=lambda *_: None,
    )
    try:
        take.feed(_word(1) + bytes(16_384))
        await _settle()
        assert not remote.clips
        assert (await take.finish()).text == "word1"
        assert remote.clips == [["word1"]]
    finally:
        take.cancel()


async def test_stop_skips_a_queued_preview_but_reads_every_word():
    engine = _Words()
    take = Take(
        [Recognizer("local", engine, on_device=True)],
        on_partial=lambda *_: None,
    )
    try:
        take.feed(_word(1))
        assert take._ahead is not None
        take.feed(_word(2))
        async with asyncio.timeout(3):
            result = await take.finish()
        assert result.text == "word1 word2"
        assert engine.clips == [["word1", "word2"]]
    finally:
        take.cancel()


async def test_drain_keeps_last_words_without_starting_another_preview():
    engine = _Words()
    take = Take([Recognizer("local", engine, on_device=True)], on_partial=lambda *_: None)
    try:
        take.feed(_word(1))
        take.stop_previews()
        take.feed(_word(2))
        await _settle()
        assert not engine.clips
        result = await take.finish()
        assert result.text == "word1 word2"
        assert engine.clips == [["word1", "word2"]]
    finally:
        take.cancel()


async def test_a_late_local_refusal_cannot_start_a_remote_preview_after_stop():
    from dodaios.dictation.local_final import LocalEngineUnavailable

    entered = asyncio.Event()
    release = asyncio.Event()

    class Starting(_Words):
        async def transcribe_pcm(self, pcm, language=None):
            if not entered.is_set():
                entered.set()
                await release.wait()
                raise LocalEngineUnavailable("still starting")
            return await super().transcribe_pcm(pcm, language)

    local, remote = Starting(), _Words()
    take = Take(
        [Recognizer("local", local, on_device=True), Recognizer("remote", remote)],
        on_partial=lambda *_: None,
    )
    try:
        async with asyncio.timeout(3):
            take.feed(_word(1))
            await entered.wait()
            take.feed(_word(2))
            final = asyncio.create_task(take.finish())
            await asyncio.sleep(0)
            release.set()
            result = await final
        assert result.text == "word1 word2"
        assert local.clips == [["word1", "word2"]]
        assert not remote.clips
    finally:
        release.set()
        take.cancel()
