"""The local outgoing-call ringback cue (48 kHz mono WAV asset)."""

from __future__ import annotations

import wave
from functools import cache
from importlib.resources import files


@cache
def load_ringback() -> tuple[bytes, int]:
    asset = files("dodaios.assets").joinpath("audio", "outgoing-ringback.wav")
    with asset.open("rb") as stream, wave.open(stream, "rb") as wav:
        return wav.readframes(wav.getnframes()), wav.getframerate()
