"""A regular Dodaios call that Google's local client carries on the person's subscription.

The client proves the subscription and talks to Google. Microphone and speaker
are the app's own (``google_call_audio``), unless the client does not take them.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from uuid import uuid4

from dodaios.core.events import (
    RealtimeSessionReady,
    VoiceInputHeld,
    VoiceMuteChanged,
    VoiceSpeakerMuteChanged,
)
from dodaios.core.google_access import PROVIDER, call_options, client_path
from dodaios.i18n.catalog import t
from dodaios.sessions.constants import HANGUP_VOICE_PATTERN
from dodaios.speech.google_call_captions import CallCaptions
from dodaios.speech.google_call_hangup import GoogleCallHangup
from dodaios.speech.google_call_standby import Terms, standby
from dodaios.speech.google_voice_tools import (
    GoogleVoiceTools,
    ToolsUnavailableError,
    current_tools_fingerprint,
)
from dodaios.voice.subtitle_bridge import LiveSubtitleTranslationBridge

log = logging.getLogger(__name__)
#: Calls whose client is still hanging up; held so the task is not collected.
_closing: set[asyncio.Task[None]] = set()
#: Reading the chat's language is a few milliseconds; a busy disk must not hold a call.
_LANGUAGE_WAIT_S = 1.5
#: The client usually writes its record within ~2 s after hang-up. Waiting much
#: longer blocks immediate dictation handover even after the microphone is closed.
_RECORD_WAIT_S = 2.5


def _start_subtitle_bridge(pipe: Any, captions: CallCaptions) -> LiveSubtitleTranslationBridge | None:
    if getattr(pipe, "_bus", None) is None:
        return None
    bridge = LiveSubtitleTranslationBridge(
        pipe._config,
        attach=captions.attach_display_translation,
        publish=pipe._publish_event,
    )
    captions.set_subtitle_observer(bridge.observe)
    return bridge


async def _close_subtitle_bridge(bridge: LiveSubtitleTranslationBridge | None) -> None:
    if bridge is not None:
        await bridge.aclose()


def _closed(task: asyncio.Task[None]) -> None:
    _closing.discard(task)
    if not task.cancelled() and (error := task.exception()) is not None:
        log.warning("Google subscription call closed with %s", type(error).__name__)


async def _opening_language(pipe: Any) -> tuple[str, str]:
    """The language the call opens in, and what that rests on.

    The client is told who it is and which language to speak before anybody
    has spoken. A reply language the person chose decides ("chosen"). Otherwise
    their conversation so far does ("spoken"): the one running in this app,
    then their own sentences in the chat this call continues. Without any of
    them the resolver's default stays ("default"), and the voice is told to
    follow the person: a German speaker whose app had just restarted was
    greeted in English and the voice was told that English is their language
    (December 2026).
    """
    language = str(pipe._output_language(None, ""))
    brain = getattr(pipe, "_brain", None)
    pin = getattr(brain, "reply_language", None)
    if pin is None:
        pin = getattr(getattr(pipe._config, "brain", None), "reply_language", None)
    if str(pin or "").strip().lower() not in ("", "auto"):
        return language, "chosen"
    if getattr(brain, "conversation_language", ""):
        return language, "spoken"
    try:
        from dodaios.agent_chat.app_service import current_voice_language

        spoken = await asyncio.wait_for(
            asyncio.to_thread(current_voice_language, pin), _LANGUAGE_WAIT_S,
        )
    except Exception as exc:  # broad-except: whatever the chat store says, the call opens; logged
        log.info("Google call: the chat's language is unknown (%s)", type(exc).__name__)
        spoken = ""
    return (spoken, "spoken") if spoken else (language, "default")


class _Media:
    def __init__(self, pipe: Any, desk: Any = None) -> None:
        self.pipe = pipe
        #: The app's own microphone and speaker for this call, when it offers them.
        self.desk = desk
        self.control: Any = None
        self.held = False
        #: The volume the client was started with.
        self.started = self.client_volume()
        self._handlers = ((VoiceMuteChanged, self.mic), (VoiceInputHeld, self.hold),
                          (VoiceSpeakerMuteChanged, self.speaker))

    def listen(self, events: Any) -> None:
        """Follow the app's mute, dictation hold and speaker for this call."""
        if events is not None:
            for kind, handler in self._handlers:
                events.subscribe(kind, handler)

    def forget(self, events: Any) -> None:
        if events is not None:
            for kind, handler in self._handlers:
                events.unsubscribe(kind, handler)

    def volume(self) -> float:
        """The app's own speaker volume: what the person hears the call at."""
        return 0.0 if self.pipe.is_speaker_muted else float(self.pipe.get_tts_volume())

    def client_volume(self) -> float:
        """What the client starts at: full scale when the app's speaker plays it."""
        return 1.0 if self.desk is not None else self.volume()

    def attach(self, control: Any) -> None:
        self.control = control
        if control is None:
            return
        if control.own_audio:
            # Mute, speaker mute and volume work on the app's own devices.
            return
        if self.desk is not None:
            # This client records and plays by itself: the app's devices are free.
            self.desk.release()
        control.mic(self.pipe.is_muted or self.held)
        if round(self.volume() * 100) != round(self.started * 100):
            # The person changed it while the client was starting, or the
            # client plays by itself after all.
            control.volume(self.volume())

    def _typed(self) -> Any:
        """The client's own controls, while its own devices carry the call."""
        control = self.control
        return control if control is not None and not control.own_audio else None

    async def mic(self, event: VoiceMuteChanged) -> None:
        if (control := self._typed()) is not None:
            control.mic(event.muted or self.held)

    async def hold(self, event: VoiceInputHeld) -> None:
        self.held = event.held
        if self.desk is not None:
            self.desk.held = event.held
        if (control := self._typed()) is not None:
            control.mic(event.held or self.pipe.is_muted)

    async def speaker(self, event: VoiceSpeakerMuteChanged) -> None:
        if (control := self._typed()) is not None:
            control.volume(0 if event.muted else event.volume)


async def call_terms(pipe: Any) -> Terms:
    """What a client must be told for a call that started now."""
    language, basis = await _opening_language(pipe)
    return Terms(language, basis, call_options(pipe._config), current_tools_fingerprint())


def _cue_seconds() -> float:
    """How long the listening cue sounds: the microphone hears it too."""
    from dodaios.audio.chime import CHIME_PCM, CHIME_SAMPLE_RATE

    return len(CHIME_PCM) / 2 / CHIME_SAMPLE_RATE


async def _own_audio(pipe: Any, interruptions: bool, server: Any = None) -> Any:
    """The app's microphone and speaker for this call, opened.

    None when the client keeps its own: the app was started with a microphone
    server of its own, or no address could be opened for the client.
    """
    from dodaios.live.antigravity_handoff import environment_bridge
    from dodaios.speech.google_call_audio import CallAudio

    if environment_bridge():
        return None
    desk = CallAudio(pipe, interruptions=interruptions, server=server)
    try:
        await desk.start()
    except OSError as exc:
        # No address to offer the client: it uses its own devices, as before.
        log.warning("Google call: the app's audio could not be offered (%s)", exc)
        await desk.stop()
        return None
    return desk


def _tools_of(turns: tuple[Any, ...], used: list[tuple[int, str]]) -> list[tuple[str, ...]]:
    """Which of the call's tools ran in which turn: the last one that had begun by then."""
    ran: list[set[str]] = [set() for _ in turns]
    for at, name in used if turns else ():
        begun = [i for i, turn in enumerate(turns) if turn.started_ns and turn.started_ns <= at]
        ran[begun[-1] if begun else 0].add(name)
    return [tuple(sorted(names)) for names in ran]


async def _file_turns(
    pipe: Any, call_id: str, language: str, turns: tuple[Any, ...],
    used: list[tuple[int, str]], *, voice_name: str = "", captions: CallCaptions | None = None,
) -> None:
    """Publish what was said as this call's turns, like every other live call.

    The chat the call belongs to, the call's recap and the archive all read
    these events. They are published before the call is reported as ended:
    turns that arrive after that are filed nowhere. ``used`` are the tools the
    call ran: the next typed turn can then tell a call that did something from
    one that only talked about it.
    """
    from dodaios.core.events import VoiceTurnCompleted, VoiceTurnStarted
    from dodaios.core.turn_language import resolve_transcript_language
    from dodaios.speech.live_words import user_words

    layer = f"realtime.{PROVIDER}"
    for index, (turn, tools) in enumerate(zip(turns, _tools_of(turns, used), strict=True)):
        turn_id = f"{call_id}-{index + 1}"
        heard = resolve_transcript_language(language, turn.user)
        spoken = language if heard == "unknown" else heard
        # Filed at the times the client recorded, not at the end of the call.
        began = {"timestamp_ns": turn.started_ns} if turn.started_ns else {}
        ended = {"timestamp_ns": turn.ended_ns} if turn.ended_ns else {}
        await pipe._publish_event(VoiceTurnStarted(
            source_layer=layer, session_id=call_id, turn_id=turn_id, turn_index=index, **began,
        ))
        model = getattr(pipe, "_active_realtime_model", "") or "Gemini Live"
        user = captions.archived_words(index, turn.user) if captions else user_words(turn.user)
        await pipe._publish_event(VoiceTurnCompleted(
            source_layer=layer, session_id=call_id, turn_id=turn_id,
            user_text=user, user_lang=spoken, jarvis_text=turn.voice,
            jarvis_lang=spoken,
            tier="realtime", provider=PROVIDER, model=model,
            voice=voice_name, voice_provider=PROVIDER,
            tool_calls=tools, **ended,
        ))


async def _record_of(
    said: asyncio.Future[tuple[Any, ...]], call: asyncio.Task[None],
) -> tuple[Any, ...]:
    """What the client wrote down of the call, once it has; nothing when it never does."""
    either: set[asyncio.Future[Any]] = {said, call}
    await asyncio.wait(either, timeout=_RECORD_WAIT_S, return_when=asyncio.FIRST_COMPLETED)
    if said.done():
        return said.result()
    log.info("Google call: ended without the client's record of it")
    return ()


async def _microphone_lost(desk: Any) -> None:
    """Returns when the call's own microphone ended; never for a client on its own devices."""
    await (desk.lost if desk is not None else asyncio.Event()).wait()


async def run_subscription_call(pipe: Any) -> str:
    try:
        return await _run_call(pipe)
    finally:
        # The next call finds a client ready again.
        standby.after_call()


async def _run_call(pipe: Any) -> str:  # noqa: C901 - one call's whole life, kept in one place
    from dodaios.speech import pipeline as pl
    from dodaios.speech.realtime_session_runner import ring_until_cancelled

    language, basis = await _opening_language(pipe)
    options = call_options(pipe._config)
    ready = False
    reason = pl.HANGUP_ERROR
    desk: Any = None
    ringing: asyncio.Task[None] | None = None
    from dodaios.appshot.delivery import desktop_call_closed, desktop_call_opened

    call_id = pipe._current_voice_session_id or str(uuid4())
    #: What was said, as the client wrote it down when its voice chat stopped.
    said: asyncio.Future[tuple[Any, ...]] = asyncio.get_running_loop().create_future()
    #: The tools the call ran, each with the moment it returned.
    used: list[tuple[int, str]] = []
    #: The client held ready did not start its voice: a fresh one takes over.
    stale = False
    #: What the client's status row said last, whether or not it was passed on.
    row = "listening"
    captions = CallCaptions(pipe._publish_event, call_id)
    subtitle_bridge = _start_subtitle_bridge(pipe, captions)
    hangup = GoogleCallHangup(pipe, captions, language)

    async def words(heard: str, line: str, answer: str) -> None:
        if not ready or pipe._hangup_event.is_set() or hangup.event.is_set():
            return
        await hangup.observe_words(heard, line, answer, desk=desk)

    async def track_playback() -> None:
        while True:
            if ready and desk is not None and desk.talking and not pipe._hangup_event.is_set():
                await captions.advance(
                    desk.played_seconds * options.speed,
                    utterance_id=desk.utterance_id,
                )
            await asyncio.sleep(0.04)

    async def complete_utterance() -> None:
        duration = desk.last_utterance_seconds if desk is not None else 0.0
        await captions.complete(duration * options.speed if duration > 0 else None)

    def record(turns: tuple[Any, ...]) -> None:
        if not said.done():
            said.set_result(turns)

    async def stop_ringing() -> None:
        nonlocal ringing
        task, ringing = ringing, None
        if task is not None:
            task.cancel()
            # Until its sound has stopped the speaker plays no other: the
            # listening cue right after it was skipped.
            await asyncio.gather(task, return_exceptions=True)

    async def report(state: str) -> None:
        nonlocal ready, reason, stale
        if state in ("early", "active"):
            if desk is not None:
                desk.turn = played
                desk.completed = complete_utterance
                if state == "active":
                    # The client hears the person: kept words go first.
                    desk.open = True
                else:
                    desk.keep_words(_cue_seconds())
                    log.info("Google call: open for the person; the client hears in a moment")
            owner = media.control or (held.client if held is not None and not stale else None)
            model = getattr(owner, "model", "") or "Gemini Live"
            if not ready or model != pipe._active_realtime_model:
                pipe._active_realtime_provider = PROVIDER
                pipe._active_realtime_model = model
                await pipe._publish_event(RealtimeSessionReady(
                    session_id=call_id, provider=PROVIDER, model=model, surface="desktop",
                    language=language, source_layer="realtime.gemini-live",
                ))
            if ready:
                return
            # Until now the call stayed on "connecting": words spoken earlier
            # went nowhere. From here on they reach the client.
            ready = True
            desktop_call_opened(call_id)
            await stop_ringing()
            pipe._voice_engine_transitioning = False
            pipe._last_realtime_start_error = None
            await pipe._transition("LISTENING")
            pipe._start_listening_cue()
        elif state == "stale":
            stale = True
        elif state == "ended":
            reason = pl.HANGUP_HOTKEY
        else:
            log.info("Google subscription call did not start (%s)", state)
            pipe._last_realtime_start_error = {
                "provider": PROVIDER, "message": t(f"google_voice.{state}", language),
                "at": time.time(),
            }

    turn_of = {"listening": pl.TurnTakingState.LISTENING,
             "thinking": pl.TurnTakingState.PROCESSING,
             "speaking": pl.TurnTakingState.JARVIS_SPEAKING}

    async def phase(state: str) -> None:
        nonlocal row
        row = state
        if not ready or pipe._hangup_event.is_set():
            return
        if desk is not None and desk.carries and (state == "speaking" or desk.talking):
            # The app plays the answer: what it plays says when it speaks and
            # when that is over (``played``), not the client's row.
            return
        await pipe._set_turn_state(turn_of[state])

    async def played(state: str) -> None:
        if ready and not pipe._hangup_event.is_set():
            # Played out while the thinking model still works: thinking.
            await pipe._set_turn_state(turn_of["thinking" if state == "listening"
                                               and row == "thinking" else state])

    def ring() -> None:
        nonlocal ringing
        if ringing is None and not ready:
            # The client still starts (up to ten seconds): the person hears
            # that the call is being connected.
            ringing = asyncio.create_task(ring_until_cancelled(pipe), name="google-call-ringback")

    async def fresh(executable: str) -> None:
        from dodaios.live.antigravity_handoff import run_voice_client

        ring()
        async with GoogleVoiceTools.open(
            pipe._config, call_id, language, basis=basis, used=used,
            **hangup.tool_kwargs(),
        ) as harness:
            media.started = media.client_volume()
            await run_voice_client(None, executable, report, harness=harness,
                                   controls=media.attach, phase=phase,
                                   call=options, volume=media.started,
                                   audio=desk.server if desk is not None else None,
                                   record=record, words=words)

    async def client(executable: str) -> None:
        from dodaios.live.antigravity_handoff import run_voice_client

        try:
            if held is not None:
                def kept(turns: tuple[Any, ...]) -> None:
                    # A client that never started its voice heard nothing.
                    if turns or not stale:
                        record(turns)

                if not held.client.prepared:
                    # Taken over while it was being made ready.
                    ring()
                try:
                    held.bind(call_id, used)
                    hangup.bind_to(held)
                    await run_voice_client(None, executable, report, controls=media.attach,
                                           phase=phase, record=kept, client=held.client,
                                           words=words)
                finally:
                    await held.close()
                if not stale:
                    return
                log.info("Google call: a fresh client takes over")
                await desk.renew()
            await fresh(executable)
        finally:
            await stop_ringing()
            if desk is not None:
                # The address stays until the client's process is gone, so its
                # hang-up never meets a closed door.
                await desk.server.close()

    executable = client_path()
    if not executable:
        await report("missing_cli")
        return reason
    await pipe._transition(pl._REALTIME_CONNECTING_STATE)
    if pipe._hangup_event.is_set():
        return pl.HANGUP_HOTKEY
    held = await standby.take(Terms(language, basis, options, current_tools_fingerprint()))
    desk = await _own_audio(pipe, options.interruptions, held.server if held is not None else None)
    if held is not None and desk is None:
        # The app's audio could not be opened: the client held ready expects it.
        await held.close()
        held = None
    media = _Media(pipe, desk)
    media.listen(pipe._bus)
    call = asyncio.create_task(client(executable))
    stop = asyncio.create_task(pipe._hangup_event.wait())
    voice_stop = asyncio.create_task(hangup.event.wait())
    lost = asyncio.create_task(_microphone_lost(desk))
    tracker = asyncio.create_task(track_playback())
    hung_up = False
    try:
        done, _ = await asyncio.wait(
            {call, stop, voice_stop, lost}, return_when=asyncio.FIRST_COMPLETED,
        )
        if call not in done:
            if stop in done:
                hung_up = True
                return pl.HANGUP_HOTKEY
            if voice_stop in done:
                hung_up = True
                from dodaios.harness.computer_use_context import cancel_active_cu

                cancel_active_cu("voice_hangup")  # like every other way to hang up
                return HANGUP_VOICE_PATTERN
            # Without a microphone the call would go on in silence.
            await report("audio_unavailable")
            return pl.HANGUP_ERROR
        await call
    except ToolsUnavailableError:
        log.warning("Google subscription call refused: Dodaios tools are not ready")
        await report("tools_unavailable")
    except (OSError, RuntimeError, ImportError) as exc:
        log.warning("Google subscription call unavailable (%s)", type(exc).__name__)
        await report("unavailable")
    finally:
        tracker.cancel()
        await asyncio.gather(tracker, return_exceptions=True)
        desktop_call_closed(call_id)
        for task in (stop, voice_stop, lost, call):
            task.cancel()
        await stop_ringing()
        if desk is not None:
            # Silence and a closed microphone at once, whatever the client still does.
            await desk.stop()
        sounded: asyncio.Task[None] | None = None
        if hung_up and ready:
            # For the person the call is over now: its surface goes and its end
            # is sounded with the audio, while the client still writes down
            # what was said (two seconds, measured).
            await pipe._set_turn_state(pl.TurnTakingState.IDLE)
            sounded = asyncio.create_task(pipe._sound_disconnect())
        if ready:
            turns = await _record_of(said, call)
            if not turns:
                turns = captions.fallback_turns()
            # The chat keeps what the client wrote down (or live captions if no record arrived).
            await captions.settle(turns)
            await _file_turns(
                pipe, call_id, language, turns, used, voice_name=options.voice, captions=captions,
            )
        if sounded is not None:
            # Played out before the session goes on to open the microphone again.
            await asyncio.gather(sounded, return_exceptions=True)
        if hung_up:
            # The client takes a moment longer to leave; it finishes behind the call.
            _closing.add(call)
            call.add_done_callback(_closed)
        else:
            await asyncio.gather(call, return_exceptions=True)
        await asyncio.gather(stop, voice_stop, lost, return_exceptions=True)
        await _close_subtitle_bridge(subtitle_bridge)
        media.forget(pipe._bus)
    return reason
