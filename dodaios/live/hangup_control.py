"""Host-owned two-turn voice hang-up orchestration for live voice sessions.

Extracted from ``dodaios.live.session`` so every live adapter (OpenAI Live,
ChatGPT Live subscription, Gemini Live API, Vertex Live, Grok Realtime, Local
Voice, Local Realtime) shares one deterministic hang-up controller without
growing ``session.py`` or adding branch complexity to transport event loops.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal
from uuid import uuid4

from dodaios.live.state import TranscriptFragment
from dodaios.live.tools import LiveTools
from dodaios.realtime.protocol import PHONE_SURFACE
from dodaios.speech.hangup import (
    confirms_hangup,
    hangup_cancelled_reply,
    hangup_confirmation_question,
    should_preserve_language_for_hangup,
    user_asked_to_hang_up,
)
from dodaios.speech.live_words import display_caption

log = logging.getLogger(__name__)

__all__ = [
    "deliver_live_hangup_prompt",
    "emit_audio_closed_once",
    "emit_audio_stopping",
    "emit_live_hangup_teardown",
    "handle_live_transcript_event",
    "handle_live_voice_hangup",
    "note_live_user_caption",
    "reject_native_tool_if_hangup_suppressed",
    "should_preserve_language_for_hangup",
    "stop_computer_use_on_hangup",
]

#: The reasons a session ends with because the person said so.
_SPOKEN_HANGUPS = frozenset({"voice_pattern", "tool_hangup"})


def stop_computer_use_on_hangup(session: Any, reason: str) -> None:
    """A spoken hang-up at the desk stops Computer Use, like the hotkey and the X do."""
    if reason not in _SPOKEN_HANGUPS or not session._shares_desktop_voice:
        return
    from dodaios.harness.computer_use_context import cancel_active_cu

    if cancel_active_cu("voice_hangup"):
        log.info("Spoken hang-up: active Computer-Use mission cancelled.")


def note_live_user_caption(tools: Any, text: str, segment_id: str, *, is_final: bool) -> None:
    """Pass ``is_final`` to ``LiveTools`` while staying compatible with 2-arg test stubs."""
    if isinstance(tools, LiveTools):
        tools.note_user_caption(text, segment_id, is_final=is_final)
    else:
        tools.note_user_caption(text, segment_id)


async def deliver_live_hangup_prompt(session: Any, text: str, language: str) -> None:
    """Speak or display a host-owned hang-up confirmation/cancellation prompt."""
    if session._surface == PHONE_SURFACE:
        if session._connection is not None:
            try:
                await session._connection.send(
                    {
                        "type": "session.commentary.append",
                        "delegation_id": None,
                        "content": text,
                    }
                )
            except Exception:  # broad-except: phone wire may close mid-prompt
                log.warning("Live phone hang-up prompt could not be delivered", exc_info=True)
        return
    await session._clear_playback()
    await session._ask_voice_hangup(text, language=language)


async def handle_live_voice_hangup(session: Any, text: str, *, turn_key: object) -> bool:
    """Evaluate one finalized user utterance for host-owned two-turn hang-up.

    Never depends on the live model choosing to call ``end_call``: a model that
    replies "Mach ich" or hallucinates a hang-up on "Hallo" cannot bypass or
    stall host confirmation and teardown.
    """
    if session._closing or session._tools is None or not hasattr(
        session._tools, "observe_hangup_turn"
    ):
        return False
    clean = text.strip()
    if not clean:
        return False
    if turn_key is not None and turn_key == session._last_hangup_turn:
        return bool(session._hangup_suppress_output)
    if (
        getattr(session._tools, "hangup_pending", False)
        and getattr(session._tools, "_pending", None)
        and confirms_hangup(clean)
        and not user_asked_to_hang_up(clean)
    ):
        # Ambiguous bare "yes" while an action approval is also waiting: keep
        # action approval and hang-up consent strictly separate.
        session._hangup_suppress_output = False
        return False
    session._update_user_language(clean)
    decision = session._tools.observe_hangup_turn(clean, turn_key)
    session._last_hangup_turn = turn_key
    if not decision:
        session._hangup_suppress_output = False
        return False
    lang = session._conversation_language or session._language
    if decision == "confirmed":
        session._hangup_suppress_output = True
        session._tools.end_requested = True
        await session.end(reason="voice_pattern")
        return True
    if decision == "request":
        question = hangup_confirmation_question(lang)
        session._hangup_suppress_output = session._surface != PHONE_SURFACE
        await session._deliver_hangup_prompt(question, lang)
        session._tools.arm_hangup(turn_key)
        return True
    if decision == "cancelled":
        reply = hangup_cancelled_reply(lang)
        session._hangup_suppress_output = session._surface != PHONE_SURFACE
        await session._deliver_hangup_prompt(reply, lang)
        return True
    # "waiting": same turn already armed; keep suppressing stray model audio.
    return True


async def emit_audio_stopping(session: Any) -> None:
    """Tell the voice surface to stop playback immediately on teardown."""
    if session._connection is None:
        return
    try:
        await session._send_json({"type": "audio_stopping"})
    except Exception:  # broad-except: surface transport may already be closed
        log.debug("Voice surface already disconnected before audio_stopping", exc_info=True)


async def emit_audio_closed_once(session: Any) -> None:
    """Emit ``audio_closed`` at most once so callers always release microphone/WebRTC."""
    if session._audio_closed_sent:
        return
    session._audio_closed_sent = True
    try:
        await session._send_json({"type": "audio_closed"})
    except Exception:  # broad-except: surface transport may already be closed
        log.debug("Voice surface already disconnected before audio_closed", exc_info=True)


async def emit_live_hangup_teardown(session: Any, reason: str, *, require_connection: bool) -> None:
    """Emit hang-up and audio-release frames when ending a live session."""
    if require_connection and session._connection is None:
        return
    if reason in _SPOKEN_HANGUPS:
        try:
            await session._send_json({"type": "hangup", "reason": reason})
        except Exception:  # broad-except: surface transport may already be closed
            log.debug("Voice surface already disconnected before hangup", exc_info=True)
    await emit_audio_closed_once(session)


async def reject_native_tool_if_hangup_suppressed(session: Any, event: Any) -> bool:
    """Refuse unrelated native tool calls while host hang-up owns the current turn."""
    if not session._hangup_suppress_output or event.tool_name == "end_call":
        return False
    await session._connection.send_tool_result(
        event.call_id,
        event.tool_name,
        {
            "success": False,
            "executed": False,
            "error": "Hang-up confirmation is pending. Stay on the call.",
        },
    )
    return True


async def handle_live_transcript_event(
    session: Any,
    kind: str,
    event: dict,
    *,
    caption_epoch: int | None,
    says_something: Any,
) -> None:
    """Handle streaming and final transcript events with host-owned hang-up checks."""
    role: Literal["user", "assistant"] = (
        "user" if kind.startswith("session.input_") else "assistant"
    )
    if role == "assistant" and session._hangup_suppress_output:
        return
    is_final = kind == "session.input_transcript.done"
    delta = str(event.get("transcript") if is_final else event.get("delta", ""))
    fragment = TranscriptFragment(
        session.session_id,
        event.get("event_id") or str(uuid4()),
        role,
        delta,
        session._timeline_offset + int(event.get("start_ms", 0)),
        session._timeline_offset + int(event.get("end_ms", 0)),
    )
    if not await asyncio.to_thread(session._ledger.append, fragment):
        return
    caption = session._transcript.feed(
        session_id=session.session_id, trace_id=session._indicator_trace_id,
        event_id=fragment.event_id, role=role, text=delta,
        start_ms=fragment.start_ms, end_ms=fragment.end_ms, snapshot=is_final,
    )
    session._captions[role] = caption.text
    if session._bus is not None:
        published = display_caption(caption)
        await session._bus.publish(published)
        session._observe_subtitle_caption(published)
    current = fragment.end_ms >= session._last_end[role]
    session._last_end[role] = max(session._last_end[role], fragment.end_ms)
    if role == "user" and current:
        _note_live_user_turn(session, caption.segment_id, delta, is_final, says_something)
    await session._send_json({
        "type": "transcript", "role": role, "text": session._captions[role],
        "is_final": is_final, "fragment": delta, "event_id": fragment.event_id,
        "start_ms": fragment.start_ms, "end_ms": fragment.end_ms,
    })
    if role == "user" and current and is_final:
        session._transcript.finish("user")
        await session._handle_voice_hangup(session._captions[role], turn_key=caption.segment_id)
    elif current and session._is_current_output_caption(role, caption_epoch):
        await session._speech_timing(caption, delta, event.get("start_ms"), event.get("end_ms"))
        await session._note_thinking()


def _note_live_user_turn(
    session: Any, segment_id: str, delta: str, is_final: bool, says_something: Any,
) -> None:
    if segment_id != session._last_hangup_turn:
        session._hangup_suppress_output = False
    note_live_user_caption(session._tools, session._captions["user"], segment_id, is_final=is_final)
    if says_something(delta):
        session._tools.revision += 1
    if not session._closing and not session._recovering:
        session._resume_needs_input = False
        session._tools.accept_new_input()
        session._reconnect_attempts = 0
