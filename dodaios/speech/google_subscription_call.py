"""A regular Dodaios call whose audio devices belong to Google's local client."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from uuid import uuid4

from dodaios.core.events import VoiceInputHeld, VoiceMuteChanged, VoiceSpeakerMuteChanged
from dodaios.core.google_access import PROVIDER, client_path
from dodaios.i18n.catalog import t
from dodaios.speech.google_voice_tools import GoogleVoiceTools

log = logging.getLogger(__name__)


class _Media:
    def __init__(self, pipe: Any) -> None:
        self.pipe = pipe
        self.control: Any = None
        self.held = False

    def attach(self, control: Any) -> None:
        self.control = control
        if control is not None:
            control.mic(self.pipe.is_muted or self.held)
            if self.pipe.is_speaker_muted or self.pipe.get_tts_volume() != 1:
                control.volume(0 if self.pipe.is_speaker_muted else self.pipe.get_tts_volume())

    async def mic(self, event: VoiceMuteChanged) -> None:
        if self.control:
            self.control.mic(event.muted or self.held)

    async def hold(self, event: VoiceInputHeld) -> None:
        self.held = event.held
        if self.control:
            self.control.mic(event.held or self.pipe.is_muted)

    async def speaker(self, event: VoiceSpeakerMuteChanged) -> None:
        if self.control:
            self.control.volume(0 if event.muted else event.volume)


async def run_subscription_call(pipe: Any) -> str:
    from dodaios.speech import pipeline as pl

    language = pipe._output_language(None, "")
    events = pipe._bus
    ready = False
    reason = pl.HANGUP_ERROR
    media = _Media(pipe)

    async def report(state: str) -> None:
        nonlocal ready, reason
        if state == "active":
            ready = True
            pipe._active_realtime_provider = PROVIDER
            pipe._active_realtime_model = "Gemini Live"
            pipe._voice_engine_transitioning = False
            pipe._last_realtime_start_error = None
            await pipe._transition("LISTENING")
        elif state == "ended":
            reason = pl.HANGUP_HOTKEY
        else:
            pipe._last_realtime_start_error = {
                "provider": PROVIDER, "message": t(f"google_voice.{state}", language),
                "at": time.time(),
            }

    async def phase(state: str) -> None:
        if ready and not pipe._hangup_event.is_set():
            turn = {"listening": pl.TurnTakingState.LISTENING,
                    "thinking": pl.TurnTakingState.PROCESSING,
                    "speaking": pl.TurnTakingState.JARVIS_SPEAKING}[state]
            await pipe._set_turn_state(turn)

    async def client(executable: str) -> None:
        from dodaios.live.antigravity_handoff import run_voice_client

        session_id = pipe._current_voice_session_id or str(uuid4())
        async with GoogleVoiceTools.open(pipe._config, session_id, language) as harness:
            await run_voice_client(None, executable, report, harness=harness,
                                   controls=media.attach, phase=phase)

    executable = client_path()
    if not executable:
        await report("missing_cli")
        return reason
    await pipe._transition(pl._REALTIME_CONNECTING_STATE)
    if pipe._hangup_event.is_set():
        return pl.HANGUP_HOTKEY
    handlers = ((VoiceMuteChanged, media.mic), (VoiceInputHeld, media.hold),
                (VoiceSpeakerMuteChanged, media.speaker))
    if events is not None:
        for kind, handler in handlers:
            events.subscribe(kind, handler)
    call = asyncio.create_task(client(executable))
    stop = asyncio.create_task(pipe._hangup_event.wait())
    try:
        done, _ = await asyncio.wait({call, stop}, return_when=asyncio.FIRST_COMPLETED)
        if stop in done:
            return pl.HANGUP_HOTKEY
        await call
    except (OSError, RuntimeError, ImportError) as exc:
        log.warning("Google subscription call unavailable (%s)", type(exc).__name__)
        await report("unavailable")
    finally:
        for task in (call, stop):
            task.cancel()
        await asyncio.gather(call, stop, return_exceptions=True)
        if events is not None:
            for kind, handler in handlers:
                events.unsubscribe(kind, handler)
    return reason
