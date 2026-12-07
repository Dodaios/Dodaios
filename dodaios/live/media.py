"""Ephemeral browser media measurements; never transcripts or stored usage."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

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


def clear_media_levels(session: LiveVoiceSession) -> None:
    if session._media_timeout is not None:
        session._media_timeout.cancel()
        session._media_timeout = None
    if session._media_received:
        from dodaios.audio import level_tap, mic_level

        level_tap.reset_playing()
        if session._mic_feedback_owned:
            mic_level.publish(0.0, owner=session.session_id)
            mic_level.release_external(session.session_id)
            session._mic_feedback_owned = False
    session._input_active = False
    session.playback_active = False
    session._speaking = False


def expire_media_levels(session: LiveVoiceSession) -> None:
    session._clear_media_levels()
    if not session._closing and not session._recovering:
        task = asyncio.create_task(
            session._emit_indicator({"type": session.phase}), name="live-media-expired"
        )
        session._control_tasks.add(task)
        task.add_done_callback(session._control_tasks.discard)


async def receive_media_levels(session: LiveVoiceSession, message: dict) -> None:
    from dodaios.audio import level_tap, mic_level

    if not session.is_active:
        return
    try:
        levels = MediaLevels.model_validate(message)
    except ValidationError:
        logging.getLogger(__name__).debug("Ignoring invalid browser media measurements")
        return
    previous_phase = session.phase
    previous_playback = session.playback_active
    first_media = not session._media_received
    was_ready = session.ready_for_report
    microphone_ready = all(
        callable(getattr(mic_level, name, None))
        for name in ("claim_external", "release_external", "publish")
    )
    meter_owned = microphone_ready and not session._input_held
    if meter_owned:
        mic_level.claim_external(session.session_id)
        session._mic_feedback_owned = True
    elif not microphone_ready and not session._mic_feedback_warning:
        session._mic_feedback_warning = True
        logging.getLogger(__name__).warning(
            "Browser microphone meter needs an app restart; voice remains connected"
        )
    session._media_received = True
    session._input_active = levels.input_active
    if levels.playback_active != previous_playback:
        await session._playback_changed(levels.playback_active)
    elif session.phase != previous_phase or session._indicator_phase != session.phase:
        await session._emit_indicator({"type": session.phase})
    if session._closing:
        return
    if first_media or not was_ready:
        session._notify_pause()
    if levels.playback_active:
        level_tap.publish(levels.output_level)
        level_tap.note_playing(0.3)
    elif previous_playback:
        level_tap.reset_playing()
    if meter_owned:
        mic_level.publish(levels.input_level, owner=session.session_id)
    if session._media_timeout is not None:
        session._media_timeout.cancel()
    session._media_timeout = asyncio.get_running_loop().call_later(
        1.5, expire_media_levels, session
    )
