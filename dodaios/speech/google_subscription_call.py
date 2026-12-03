"""A regular Dodaios call whose audio devices belong to Google's local client."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from uuid import uuid4

from dodaios.core.events import VoiceInputHeld, VoiceMuteChanged, VoiceSpeakerMuteChanged
from dodaios.core.google_access import PROVIDER, call_options, client_path
from dodaios.i18n.catalog import t
from dodaios.speech.google_voice_tools import GoogleVoiceTools

log = logging.getLogger(__name__)
#: Calls whose client is still hanging up; held so the task is not collected.
_closing: set[asyncio.Task[None]] = set()


def _closed(task: asyncio.Task[None]) -> None:
    _closing.discard(task)
    if not task.cancelled() and (error := task.exception()) is not None:
        log.warning("Google subscription call closed with %s", type(error).__name__)


class _Media:
    def __init__(self, pipe: Any) -> None:
        self.pipe = pipe
        self.control: Any = None
        self.held = False
        #: The volume the client was started with.
        self.started = self.volume()

    def volume(self) -> float:
        """The app's own speaker volume: what the person hears the call at."""
        return 0.0 if self.pipe.is_speaker_muted else float(self.pipe.get_tts_volume())

    def attach(self, control: Any) -> None:
        self.control = control
        if control is not None:
            control.mic(self.pipe.is_muted or self.held)
            if round(self.volume() * 100) != round(self.started * 100):
                # The person changed it while the client was starting.
                control.volume(self.volume())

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
            # The client hears the person from here on. Until now the call
            # stayed on "connecting": words spoken earlier went nowhere.
            ready = True
            pipe._active_realtime_provider = PROVIDER
            pipe._active_realtime_model = "Gemini Live"
            pipe._voice_engine_transitioning = False
            pipe._last_realtime_start_error = None
            await pipe._transition("LISTENING")
            pipe._start_listening_cue()
        elif state == "ended":
            reason = pl.HANGUP_HOTKEY
        else:
            log.info("Google subscription call did not start (%s)", state)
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
            media.started = media.volume()
            await run_voice_client(None, executable, report, harness=harness,
                                   controls=media.attach, phase=phase,
                                   call=call_options(pipe._config), volume=media.started)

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
    hung_up = False
    try:
        done, _ = await asyncio.wait({call, stop}, return_when=asyncio.FIRST_COMPLETED)
        if stop in done and call not in done:
            hung_up = True
            return pl.HANGUP_HOTKEY
        await call
    except (OSError, RuntimeError, ImportError) as exc:
        log.warning("Google subscription call unavailable (%s)", type(exc).__name__)
        await report("unavailable")
    finally:
        stop.cancel()
        call.cancel()
        if hung_up:
            # The client stops its audio at once but takes a moment to confirm.
            # The call ends for the person now; the client finishes behind it.
            _closing.add(call)
            call.add_done_callback(_closed)
            await asyncio.gather(stop, return_exceptions=True)
        else:
            await asyncio.gather(call, stop, return_exceptions=True)
        if events is not None:
            for kind, handler in handlers:
                events.unsubscribe(kind, handler)
    return reason
