"""Ephemeral browser media measurements; never transcripts or stored usage."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

if TYPE_CHECKING:
    from dodaios.live.session import LiveVoiceSession


async def playback_changed(session: LiveVoiceSession, active: bool) -> None:
    """Timestamp the device edge before waiting for a potentially slow observer."""
    from dodaios.core.events import AudioOutFirst

    first = active and not session.playback_active
    ended = session.playback_active and not active
    session.playback_active = active
    session._speaking = active
    if not active:
        session._thinking = session._has_pending_work()
    edge = AudioOutFirst(
        source_layer="live.media", trace_id=session._indicator_trace_id,
    ) if first else None
    # The browser sends the edge before its next level sample. The previous
    # sample's timer must not declare the stream idle during this dispatch.
    previous = session._media_timeout
    if previous is not None:
        previous.cancel()
    try:
        await session._emit_indicator({"type": session.phase})
        if ended and session._media_received:
            from dodaios.audio import level_tap

            level_tap.reset_playing()
        if edge is not None and session._bus is not None and not session._closing:
            # Keep publication after the speaking state, with the original time.
            await session._bus.publish(edge)
    finally:
        if (previous is not None and session._media_timeout is previous
                and not session._closing):
            session._media_timeout = asyncio.get_running_loop().call_later(
                1.5, session._expire_media_levels,
            )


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
