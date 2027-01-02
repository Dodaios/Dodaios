"""The end of a call is sounded once, at the moment the call is over for the person."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from dodaios.speech import pipeline as pl
from dodaios.speech.pipeline import SpeechPipeline


class _Player:
    def __init__(self) -> None:
        self.played: list[bytes] = []

    async def play_pcm(self, pcm: bytes, *, sample_rate: int) -> None:
        self.played.append(pcm)


def _pipeline() -> SpeechPipeline:
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._config = SimpleNamespace(ui=SimpleNamespace(sound_effects=True))
    pipe._player = _Player()  # type: ignore[assignment]
    return pipe


async def test_a_call_that_sounded_its_own_end_is_not_sounded_again() -> None:
    """A call that still waits for its record returns seconds after the hang-up:
    the earcon at the session's own end came that much late."""
    pipe = _pipeline()
    # Every other call: the session's end sounds it.
    assert pipe._disconnect_earcon_due() is True

    await pipe._sound_disconnect()

    assert pipe._player.played == [pl.DISCONNECT_PCM]
    assert pipe._disconnect_earcon_due() is False
    # Only that one session's end is skipped.
    assert pipe._disconnect_earcon_due() is True


async def test_no_tone_is_played_into_a_running_dictation() -> None:
    pipe = _pipeline()
    pipe._dictation_task = asyncio.create_task(asyncio.Event().wait())
    pipe._dictation_wake_block_until = time.time() + 60
    try:
        await pipe._sound_disconnect()

        assert pipe._player.played == []
        # Not then, and not at the session's end either.
        assert pipe._disconnect_earcon_due() is False
        assert pipe._disconnect_earcon_due() is False
    finally:
        pipe._dictation_task.cancel()
        await asyncio.gather(pipe._dictation_task, return_exceptions=True)
