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
