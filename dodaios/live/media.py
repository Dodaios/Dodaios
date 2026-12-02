"""Ephemeral browser media measurements; never transcripts or stored usage."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

if TYPE_CHECKING:
    from dodaios.live.session import LiveVoiceSession


async def handle_device_report(session: LiveVoiceSession, message: dict) -> bool:
    """Consume optional device telemetry without treating it as call input."""
    if message.get("type") == "startup_timing":
        if session._startup_timing is not None:
            session._startup_timing.browser(message.get("marks_ms"))
        return True
    if message.get("type") == "playback_marker_snapshot":
        session._playback_marker.reply(message)
        return True
    if message.get("type") == "media_levels":
        try:
            await session._receive_media_levels(message)
        except Exception:  # broad-except: optional browser feedback must not end speech
            logging.getLogger(__name__).warning("Browser media feedback failed", exc_info=True)
        return True
    return False


Level = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


class MediaLevels(BaseModel):
    """One normalized snapshot from the client that owns this voice session."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["media_levels"]
    input_level: Level
    output_level: Level
    input_active: StrictBool
    playback_active: StrictBool


class InputPrefix(BaseModel):
    """One PCM16 wake prefix before browser audio, never stored in a ledger."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["input_prefix"] = "input_prefix"
    sample_rate: Annotated[int, Field(strict=True, ge=8_000, le=192_000)]
    audio: Annotated[str, Field(max_length=15_360_000)]
