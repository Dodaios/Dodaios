"""Event publishing, stall watchdog, provider response identity and latency marks."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session import _DelegateTurnState
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _TurnEventsMixin(_HostBase):
    """Event publishing, stall watchdog, provider response identity and latency marks."""

    async def _publish_error(
        self, error_type: str, message: str, *, recoverable: bool
    ) -> None:
        if self._bus is None:
            return
        try:
            from dodaios.core.events import ErrorOccurred

            await self._bus.publish(
                ErrorOccurred(
                    **self._event_trace_kwargs(),
                    layer=f"realtime.{self.active_provider or 'provider'}",
                    error_type=error_type,
                    message=message[:800],
                    recoverable=recoverable,
                )
            )
        except Exception:  # noqa: BLE001, S110 — telemetry must never break voice
            pass

    async def _publish_ready(self) -> None:
        # The accepted handshake is the Realtime tab's evidence: its status dot
        # reads this instead of opening a (billed) session of its own.
        from dodaios.brain import provider_health_ledger as health_ledger

        health_ledger.record_success(
            self.active_provider,
            health_ledger.MODALITY_REALTIME,
            model=self._active_model,
        )
        if self._bus is None:
            return
        try:
            from dodaios.core.events import RealtimeSessionReady

            await self._bus.publish(
                RealtimeSessionReady(
                    source_layer=f"realtime.{self.active_provider}",
                    session_id=self.session_id,
                    provider=self.active_provider,
                    model=self._active_model,
                    surface=self._surface,
                    language=self._language,
                    input_sample_rate=self._input_sample_rate,
                    output_sample_rate=int(
                        getattr(self._provider, "output_sample_rate", 24_000) or 24_000
                    ),
                )
            )
        except Exception:  # noqa: BLE001, S110
            pass

    async def _publish_browser_session_started(self) -> None:
        if self._bus is None:
            return
        try:
            from dodaios.core.events import VoiceSessionStarted

            await self._bus.publish(
                VoiceSessionStarted(
                    source_layer=f"realtime.{self.active_provider}",
                    session_id=self.session_id,
                    wake_keyword="browser_microphone",
                    language=self._language,
                )
            )
        except Exception:  # noqa: BLE001, S110
            pass

    def _browser_timed_output(self) -> bool:
        """True when browser PCM playback owns the hardware speech clock."""
        return self._surface == "browser" and not bool(
            getattr(self._provider, "requires_webrtc_offer", False)
        )

    def _cue_planner(self) -> Any:
        planner = getattr(self, "_browser_cue_planner", None)
        if planner is None:
            from dodaios.core.speech_sync import AudioAnchoredCuePlanner

            planner = AudioAnchoredCuePlanner()
            self._browser_cue_planner = planner
        return planner

    def _attach_browser_timing_ready(self, ready: dict[str, Any], *, reset: bool = False) -> None:
        if not self._browser_timed_output():
            return
        if reset:
            self._cue_planner().on_clear(reset_timeline=True)
        ready["output_transport"] = "timed_pcm"
        ready["session_id"] = self.session_id

    def _browser_reply_line_id(self) -> str:
        turn = str(self._turn_id or "")
        return f"rt:{self.session_id}:{turn}" if turn and self._browser_timed_output() else ""

    async def _send_browser_speech_cues(self, cues: list[Any]) -> None:
        if not cues or not self._browser_timed_output():
            return
        from dodaios.live.playback import SpeechTimingFrame, playback_frame

        epoch = int(getattr(self, "_browser_playback_epoch", 0))
        for cue in cues:
            frame = playback_frame(
                SpeechTimingFrame,
                epoch=epoch,
                line_id=cue.line_id,
                text=cue.text,
                char_start=cue.char_start,
                char_end=cue.char_end,
                start_ms=cue.start_ms,
                end_ms=cue.end_ms,
            )
            if frame is not None:
                await self._send_json(frame)

    async def _deliver_audio_pcm(self, pcm: bytes, rate: int) -> None:
        await self._send_binary(pcm)
        await self._note_browser_audio_chunk(pcm, rate)

    async def _note_browser_audio_chunk(self, pcm: bytes, rate: int) -> None:
        if not self._browser_timed_output():
            return
        _s_ms, _e_ms, cues = self._cue_planner().on_audio(pcm, rate)
        await self._send_browser_speech_cues(cues)

    async def _flush_browser_turn_cues(self) -> None:
        if not self._browser_timed_output():
            return
        await self._send_browser_speech_cues(self._cue_planner().on_turn_complete())

    async def _emit_tts_cancel(self) -> None:
        if self._browser_timed_output():
            self._cue_planner().on_clear(reset_timeline=True)
        await self._send_json({"type": "tts_cancel"})

    def _schedule_browser_transcript_cues(self, text: str) -> None:
        line_id = self._browser_reply_line_id()
        if not line_id or not text:
            return
        cues = self._cue_planner().on_transcript(line_id, text)
        if not cues:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _s.log.debug("realtime[%s] browser cue skipped: no running loop", self.session_id)
            return
        pending = getattr(self, "_browser_cue_tasks", None)
        if pending is None:
            pending = set()
            self._browser_cue_tasks = pending
        task = loop.create_task(self._send_browser_speech_cues(cues))
        pending.add(task)
        task.add_done_callback(pending.discard)

    def _note_reply_delta(self) -> None:
        """Hand the UI the reply as it grows (word by word, coalesced)."""
        text = "".join(self._output_transcript)
        self._schedule_browser_transcript_cues(text)
        if self._bus is None:
            return
        try:
            from dodaios.core.text_stream import TextDeltaPublisher

            turn = str(self._turn_id or "")
            if self._reply_delta is None or self._reply_delta_turn != turn:
                self._reply_delta = TextDeltaPublisher(
                    self._bus,
                    channel="realtime",
                    thread_id=self.session_id,
                    trace_id=self._turn_trace_id,
                    source_layer=f"realtime.{self.active_provider}",
                    line_id=self._browser_reply_line_id(),
                )
                self._reply_delta_turn = turn
            self._reply_delta.set_text(text)
        except Exception:  # noqa: BLE001 — a live preview must never touch the turn
            _s.log.debug("realtime[%s] reply delta skipped", self.session_id, exc_info=True)

    async def _close_reply_delta(self) -> None:
        """Publish the last snapshot of the turn's reply with ``done=True``."""
        publisher, self._reply_delta = self._reply_delta, None
        self._reply_delta_turn = None
        if publisher is None:
            return
        try:
            await publisher.flush(done=True)
        except Exception:  # noqa: BLE001
            _s.log.debug("realtime[%s] reply delta close skipped", self.session_id, exc_info=True)

    async def _publish_transcription(self, text: str, is_final: bool) -> None:
        if self._bus is None:
            return
        try:
            from dodaios.core.events import TranscriptionUpdate

            await self._bus.publish(
                TranscriptionUpdate(
                    **self._event_trace_kwargs(),
                    source_layer=f"realtime.{self.active_provider}",
                    text=text,
                    is_final=is_final,
                )
            )
        except Exception:  # noqa: BLE001, S110
            pass

    async def _publish_delegate_bridge_spoken(self, text: str) -> None:
        """Persist an audible delegate bridge as part of the spoken track."""
        cleaned = str(text or "").strip()
        if self._bus is None or not cleaned:
            return
        try:
            from dodaios.core.events import SpeechSpoken

            await self._bus.publish(
                SpeechSpoken(
                    **self._event_trace_kwargs(),
                    source_layer=f"realtime.{self.active_provider}",
                    text=cleaned,
                    language=self._language,
                    spoken_kind=_s.SPOKEN_KIND_PROGRESS,
                )
            )
        except Exception:  # noqa: BLE001, S110
            pass

    async def _ensure_turn_started(self) -> None:
        """Open one explicit turn as soon as either side produces turn evidence."""
        if self._turn_id:
            return
        trace_id = uuid4()
        self._turn_trace_id = trace_id
        self._turn_id = str(trace_id)
        self._current_turn_index = self._turn_index
        self._turn_index += 1
        self._latency_tracker = self._create_latency_tracker(trace_id)
        self._arm_turn_stall_watchdog()
        if self._external_update is None:
            await self._publish_turn_started()

    def _note_turn_activity(self) -> None:
        """Record that the provider is still producing something for this turn."""
        self._turn_activity_at = time.monotonic()

    def _cancel_turn_stall_watchdog(self) -> None:
        task = self._turn_stall_task
        self._turn_stall_task = None
        if task is not None and not task.done():
            task.cancel()

    def _arm_turn_stall_watchdog(self) -> None:
        """Start the one watchdog that owns THIS turn.

        Re-armed per turn on purpose (AP-19): a shared counter that survives a
        boundary fires against the next turn's fresh answer, which is exactly
        BUG-032. Cancelled in ``_reset_turn_tracking``, so its lifetime cannot
        outlive the turn that created it.
        """
        self._cancel_turn_stall_watchdog()
        self._note_turn_activity()
        turn_id = self._turn_id
        if not turn_id:
            return
        self._turn_stall_task = asyncio.create_task(
            self._watch_turn_for_stall(turn_id),
            name=f"rt-turn-stall-{self.session_id}",
        )

    def _turn_stall_is_excusable(self, turn_id: str) -> bool:
        """Whether silence right now is legitimate rather than a wedge."""
        return bool(
            self._ended
            or self._failed.is_set()
            or self._hangup_reason
            or self._session is None
            # A delegated Brain turn is allowed to be silent: it has its own
            # budget (_DELEGATE_TIMEOUT_S) and its own readback watchdog.
            or self._turn_has_pending_delegate(turn_id)
            or self._has_pending_delegate_from_earlier_turn()
            # The user is audibly mid-utterance; the provider owes nothing yet.
            or self._user_speech_active
            # Audio is flowing, so the transport is demonstrably alive.
            or self._output_active
            or self._output_samples_sent > 0
            or self._gate.pending_audio_ms > 0
            # A native tool call blocks the live model (ADR-0034). The
            # transport emits nothing until send_tool_result. youtube_music
            # play regularly takes 18-28 s — longer than
            # _TURN_STALL_TIMEOUT_S — so this silence is work, not a wedge
            # (live 2026-08-19 18:17, session 128fbac6, BUG-157).
            or self._native_tools_in_flight
        )

    async def _watch_turn_for_stall(self, turn_id: str) -> None:
        """Break a turn that produced nothing at all, and say why out loud.

        The provider iterator has no timeout and neither does the surface's
        ``wait_finished()``, so an adapter that stops emitting entirely — no
        audio, no transcript, no boundary, no error — leaves the call open
        forever with the microphone held shut by half-duplex. This is the
        independent backstop for that: it never trusts the transport to
        report its own death.
        """
        try:
            while True:
                await asyncio.sleep(_s._TURN_STALL_POLL_S)
                if self._turn_id != turn_id:
                    return
                if self._turn_stall_is_excusable(turn_id):
                    self._note_turn_activity()
                    continue
                silent_s = time.monotonic() - self._turn_activity_at
                if silent_s < _s._TURN_STALL_TIMEOUT_S:
                    continue
                await self._recover_stalled_turn(turn_id, silent_s)
                return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the backstop must never end the call
            _s.log.warning(
                "realtime[%s] turn stall watchdog failed for turn %s",
                self.session_id,
                turn_id,
                exc_info=True,
            )

    async def _recover_stalled_turn(self, turn_id: str, silent_s: float) -> None:
        """Close a wedged turn honestly: say what happened, then reopen the mic."""
        from dodaios.voice.action_phrases import action_phrase  # noqa: PLC0415

        # Race: the poll saw a quiet turn, then a native execute started.
        # Aborting now would cut the action the user is still waiting for.
        if self._native_tools_in_flight:
            self._note_turn_activity()
            return

        pending_update = self._external_update
        _s.log.warning(
            "realtime[%s] turn %s produced no audio, transcript, tool call or "
            "boundary for %.1fs (provider=%s, response_requested=%s, "
            "output_withheld=%s) — closing it locally so the microphone "
            "reopens; the transport stopped emitting without reporting it",
            self.session_id,
            turn_id,
            silent_s,
            self.active_provider or "unknown",
            self._response_requested_for_turn,
            self._must_withhold_provider_output(),
        )
        await self._publish_error(
            "RealtimeTurnStalled",
            (
                f"The realtime provider produced nothing for {silent_s:.0f}s "
                "on an open turn; the turn was closed locally."
            ),
            recoverable=True,
        )
        # Say something TRUE. A stalled turn is not "something went wrong" in
        # the abstract — the request was received and simply never answered,
        # which is what action_timeout states, in every supported language.
        # An out-of-band readback that never rendered is spoken verbatim
        # instead: its text is already scrubbed and is the honest content.
        if pending_update is not None and pending_update.source_text:
            spoken = pending_update.source_text
            language = pending_update.language
        else:
            language = self._language
            spoken = action_phrase("action_timeout", language)
        if not self._output_transcript:
            self._output_transcript.append(spoken)
        # _external_update is deliberately left standing: _publish_turn_completed
        # consumes it and records the readback on its own SpeechSpoken track.
        try:
            await self._send_json(self._surface_speech_message(spoken))
        except Exception:  # noqa: BLE001 — the reset below matters more
            _s.log.warning(
                "realtime[%s] could not voice the stalled-turn notice",
                self.session_id,
                exc_info=True,
            )
        # Withholding armed by this dead turn must not deafen the next one.
        self._drop_provider_output_until_new_response = False
        self._gate.drain()
        await self._complete_surface_turn()

    def _create_latency_tracker(self, trace_id: Any) -> Any | None:
        """Build optional telemetry without making it a voice dependency."""
        try:
            from dodaios.telemetry.latency import LatencyTracker

            latency_config = getattr(self._config, "latency", None)
            return LatencyTracker(
                self._bus,
                trace_id,
                enabled=bool(getattr(latency_config, "enabled", True)),
            )
        except Exception:  # noqa: BLE001 -- telemetry never breaks the hot path
            _s.log.debug(
                "realtime[%s] latency tracker unavailable",
                self.session_id,
                exc_info=True,
            )
            return None

    async def _accept_provider_response_event(self, event: Any) -> bool:
        """Pair provider audio, transcript and boundary by response identity.

        Empty ids preserve compatibility with adapters that expose only an
        ordered event stream. Once a non-empty id is present, late events from
        completed responses are dropped and an unsequenced id change fails
        closed: transcript from response B can never authorize PCM from A.
        """
        if event.type not in {
            "audio_delta",
            "output_transcript_delta",
            "turn_complete",
        }:
            return True
        response_id = str(getattr(event, "provider_turn_id", "") or "").strip()
        active_id = self._active_provider_response_id
        self._expire_provisional_retirements()
        if response_id:
            self._provider_response_identity_required = True
        elif (
            event.type != "turn_complete"
            and self._provider_response_identity_required
        ):
            self._response_identity_drops += 1
            _s.log.warning(
                "realtime[%s] dropped an untagged %s event after the provider "
                "began emitting response identities",
                self.session_id,
                event.type,
            )
            return False
        if response_id and response_id in self._completed_provider_response_ids:
            self._response_identity_drops += 1
            _s.log.warning(
                "realtime[%s] dropped a late %s event for completed provider "
                "response %s",
                self.session_id,
                event.type,
                response_id,
            )
            return False

        if event.type == "turn_complete":
            boundary_id = response_id or active_id
            if response_id and active_id and response_id != active_id:
                self._response_identity_drops += 1
                _s.log.warning(
                    "realtime[%s] dropped a terminal boundary for provider "
                    "response %s while response %s is active",
                    self.session_id,
                    response_id,
                    active_id,
                )
                return False
            if boundary_id:
                self._provisional_response_retirements.pop(boundary_id, None)
                self._completed_provider_response_ids.append(boundary_id)
            self._active_provider_response_id = ""
            return True

        if self._output_language_retry_requested:
            # The retry has begun producing.  Its transcript still has to pass
            # the same deterministic gate, but an older terminal boundary can
            # no longer be mistaken for the retry's completion.
            self._output_language_retry_pending = False

        if not response_id:
            return True
        if response_id in self._provisional_response_retirements:
            # A watchdog released this response because no AUDIBLE output had
            # arrived for long enough to reopen the microphone.  ChatGPT-Live
            # keeps its WebRTC audio track alive with silent PCM after the
            # spoken reply.  Treating one of those carrier frames (or a late
            # transcript delta) as a revived answer immediately set
            # ``_output_active`` again; the next microphone frame then entered
            # the same watchdog/re-adoption loop.  Live 2026-08-09 12:03:
            # thirteen cycles created an empty Turn 2 and swallowed every
            # follow-up until hangup.  Only energy that meets the same audible
            # threshold used by playback liveness can prove the answer resumed.
            pcm = bytes(getattr(getattr(event, "audio", None), "pcm", b"") or b"")
            if (
                event.type != "audio_delta"
                or _s._pcm16_peak(pcm) < _s._EMBEDDED_SILENCE_PEAK
            ):
                return False
        if not active_id:
            readopted = self._provisional_response_retirements.pop(response_id, None)
            if readopted is not None:
                # The watchdog guessed this response was over and released the
                # microphone; the far end simply had not delivered its audio
                # yet. Re-adopt rather than discard — this is the answer the
                # user asked for.
                self._late_response_readoptions += 1
                _s.log.info(
                    "realtime[%s] re-adopted provider response %s after a "
                    "local timeout retired it; its audio arrived late",
                    self.session_id,
                    response_id,
                )
            # Anything else still awaiting re-adoption is superseded by this
            # binding and must not surface behind the answer replacing it.
            self._complete_provisional_retirements(keep=response_id)
            self._active_provider_response_id = response_id
            self._gate.begin_response(response_id)
            return True
        if response_id == active_id:
            return True

        # A new response arrived without a boundary for the one whose PCM is
        # still in the scrub gate. Drop both the held PCM and this first
        # mismatched event, cancel the unsafe generation once, then allow
        # subsequent events of the new identity to start cleanly.
        self._response_identity_drops += 1
        if not self._turn_id:
            # A rollover after the local turn already closed has no user turn
            # to apologize inside. Surfacing a fallback here both lies when no
            # fallback TTS exists and leaks that text into the next real turn.
            # Retire the stale binding and adopt the successor silently; its
            # next event can still open a genuine turn if input races output.
            _s.log.warning(
                "realtime[%s] dropped an unsequenced provider response "
                "rollover after the local turn had already closed",
                self.session_id,
            )
            if active_id not in self._completed_provider_response_ids:
                self._completed_provider_response_ids.append(active_id)
            self._gate.drain()
            self._active_provider_response_id = response_id
            self._gate.begin_response(response_id)
            return False
        drop_before_cancel = self._drop_provider_output_until_new_response
        await self._cancel_unsafe_output(
            reason=(
                "provider response identity changed before the previous "
                "response boundary"
            )
        )
        if active_id not in self._completed_provider_response_ids:
            self._completed_provider_response_ids.append(active_id)
        self._gate.drain()
        self._active_provider_response_id = response_id
        self._gate.begin_response(response_id)
        # The cancel above armed _drop_provider_output_until_new_response for
        # the STALE identity — but this very event already carries the NEW
        # one, so on an adapter that never clears the flag it would withhold
        # the superseding response's audio and transcript, contradicting the
        # clean-start promise above. Restore the pre-cancel value: late
        # events of the cancelled id stay dropped through
        # _completed_provider_response_ids, and a withhold armed BEFORE this
        # event (e.g. by a delegation that owns the turn) is preserved.
        self._drop_provider_output_until_new_response = drop_before_cancel
        return False

    def _reset_provider_response_identity_state(self) -> None:
        """Retire response identities that belonged to the previous transport.

        Response ids and the decision to require them are adapter-session
        scoped. A rebuilt transport may restart its id sequence or fall back to
        an ordered stream without ids; carrying either ledger across that
        boundary would discard the fresh transport's first answer as stale.
        Diagnostic counters remain session-wide and are deliberately retained.
        """
        self._active_provider_response_id = ""
        self._provider_response_identity_required = False
        self._completed_provider_response_ids.clear()
        self._provisional_response_retirements.clear()

    def _retire_active_provider_response(self, *, provisional: bool = False) -> None:
        """Remember the active response id as closed and clear its owner.

        ``provisional`` marks a retirement the PROVIDER never confirmed — a
        local watchdog decided the turn looked over. On a transport that
        announces no terminal item and whose audio measurably trails the
        transcript by seconds (ChatGPT-Live: 5.0 s and 13.2 s to first audio,
        live 2026-08-09), completing such a guess outright is what silenced the
        product: the mic-release watchdog fired after 2 s of quiet, the id went
        onto the completed list, and every frame of the answer that was still
        on its way was discarded as late — 1 419 frames, 28.4 s of speech, in
        one 40 s call. A provisional retirement therefore only releases
        OWNERSHIP; the id stays re-adoptable until a real successor binds or
        its window expires, and the answer is heard instead of thrown away.
        """
        response_id = self._active_provider_response_id
        if response_id:
            if provisional:
                self._provisional_response_retirements[response_id] = (
                    time.monotonic() + self._late_response_readoption_window_s()
                )
            elif response_id not in self._completed_provider_response_ids:
                self._provisional_response_retirements.pop(response_id, None)
                self._completed_provider_response_ids.append(response_id)
        self._active_provider_response_id = ""

    def _late_response_readoption_window_s(self) -> float:
        """How long a provisionally retired response may still be re-adopted.

        Sized from the provider's own declared rendering budget (AP-21: a
        capability read, never a provider-id check) because the wait is a
        property of that transport's audio path, with a floor so a provider
        that declares nothing still gets more patience than the watchdog that
        retired it.
        """
        declared = float(
            getattr(self._provider, "readback_render_budget_s", 0.0) or 0.0
        )
        return max(_s._LATE_RESPONSE_READOPTION_MIN_S, declared)

    def _complete_provisional_retirements(self, *, keep: str = "") -> None:
        """Promote every provisional retirement except ``keep`` to completed.

        Called when a genuinely new response binds: whatever the far end was
        rendering before it is superseded, so its stragglers must not surface
        after the answer that replaced them.
        """
        for response_id in tuple(self._provisional_response_retirements):
            if response_id == keep:
                continue
            del self._provisional_response_retirements[response_id]
            if response_id not in self._completed_provider_response_ids:
                self._completed_provider_response_ids.append(response_id)

    def _expire_provisional_retirements(self) -> None:
        """Complete provisional retirements whose re-adoption window ran out."""
        now = time.monotonic()
        for response_id, deadline in tuple(
            self._provisional_response_retirements.items()
        ):
            if now < deadline:
                continue
            del self._provisional_response_retirements[response_id]
            if response_id not in self._completed_provider_response_ids:
                self._completed_provider_response_ids.append(response_id)

    def _latency_detail(self, detail: str = "") -> str:
        fields = [
            f"session_id={self.session_id}",
            f"provider={self.active_provider or 'unknown'}",
            f"model={self._active_model or 'default'}",
            f"tool_mode={self._tool_mode}",
        ]
        if detail:
            fields.append(detail)
        return ";".join(fields)

    def _mark_latency(self, phase: Any, *, detail: str = "") -> None:
        tracker = self._latency_tracker
        if tracker is not None and phase not in tracker.stages_snapshot():
            tracker.mark(phase, detail=self._latency_detail(detail))

    async def _on_action_proposed(self, event: Any) -> None:
        """Remember the tool a delegated turn is running (progress line grounding)."""
        if self._ended:
            return
        self._running_tool_name = str(getattr(event, "tool_name", "") or "")

    def _instant_ack_compose_all(self) -> bool:
        ack_cfg = getattr(self._config, "ack_brain", None)
        return bool(getattr(ack_cfg, "instant_ack_compose_all", False))

    def _agent_brand(self) -> str:
        """The wake-word-derived agent brand for spoken lines (never hardcoded)."""
        try:
            from dodaios.brain.assistant_name import agent_brand

            return agent_brand(self._config)
        except Exception:  # noqa: BLE001 -- a spoken line must not depend on config shape
            return "Assistant-Agent"

    def _mark_latency_named(self, phase_name: str, *, detail: str = "") -> Any | None:
        """Mark optional telemetry without letting enum skew break voice."""
        try:
            from dodaios.telemetry.latency import LatencyPhase

            phase = getattr(LatencyPhase, phase_name)
            self._mark_latency(phase, detail=detail)
            return phase
        except Exception:  # noqa: BLE001 -- telemetry never breaks the hot path
            _s.log.debug(
                "realtime[%s] skipped unavailable latency phase %s",
                self.session_id,
                phase_name,
                exc_info=True,
            )
            return None

    def _event_trace_kwargs(self) -> dict[str, Any]:
        return (
            {"trace_id": self._turn_trace_id}
            if self._turn_trace_id is not None
            else {}
        )

    async def _publish_live_usage(self) -> None:
        """Meter the Live channel's own tokens into the current turn.

        Audio tokens bill at 4-40x the text rate, so the split matters;
        counts the provider could not split are priced as text — a floor,
        never an overstatement. Cached input (OpenAI reports it) bills at a
        tenth of the fresh text rate. The recorder SUMS BrainTurnCompleted
        events per turn, so this adds cleanly on top of any delegate spend.
        Accumulation resets here; usage between turns folds into the next
        published turn rather than vanishing.
        """
        usage, self._turn_usage = self._turn_usage, {}
        if not usage or self._bus is None:
            return
        try:
            from dodaios.brain.cost import (
                calculate_realtime_cost_usd,
                ensure_pricing_for,
                resolve_rates,
            )
            from dodaios.core.events import BrainTurnCompleted

            await ensure_pricing_for(self._active_model)
            text_in = usage.get("input_text", 0)
            audio_in = usage.get("input_audio", 0)
            text_out = usage.get("output_text", 0)
            audio_out = usage.get("output_audio", 0)
            cached_in = usage.get("input_cached", 0)
            total_in = max(usage.get("input_total", 0), text_in + audio_in)
            total_out = max(usage.get("output_total", 0), text_out + audio_out)
            unsplit_in = max(0, total_in - text_in - audio_in)
            unsplit_out = max(0, total_out - text_out - audio_out)
            fresh_text_in = max(0, text_in + unsplit_in - cached_in)
            cost = calculate_realtime_cost_usd(
                self._active_model,
                fresh_text_in,
                text_out + unsplit_out,
                audio_in,
                audio_out,
            )
            rates = resolve_rates(self._active_model)
            if cached_in > 0 and rates is not None:
                cost += cached_in * rates[0] * 0.1 / 1_000_000
            await self._bus.publish(
                BrainTurnCompleted(
                    **self._event_trace_kwargs(),
                    source_layer=f"realtime.{self.active_provider}",
                    tokens_in=total_in,
                    tokens_out=total_out,
                    cost_usd=cost,
                    finish_reason="realtime_usage",
                    provider=self.active_provider,
                    model=self._active_model,
                )
            )
        except Exception:  # noqa: BLE001 -- metering never breaks the call
            _s.log.debug(
                "realtime[%s] failed to publish live usage", self.session_id,
                exc_info=True,
            )

    def _turn_has_activity(self) -> bool:
        return bool(
            self._input_turn_observed
            or self._last_user_text
            or self._output_transcript
            or self._output_samples_sent
            or self._gate.pending_audio_ms > 0
            or self._executed_tool_names
        )

    def _outage_notice_allowed(self) -> bool:
        """One canned outage/recovery notice per cooldown window.

        Returns True and stamps the window when speaking is allowed; False
        means the caller must stay silent AND keep the phrase out of
        ``_output_transcript`` — the audible record must never claim words
        the user did not hear (BUG-056 class).
        """
        now = time.monotonic()
        if now - self._last_outage_notice_at >= _s._OUTAGE_NOTICE_COOLDOWN_S:
            self._last_outage_notice_at = now
            return True
        return False

    def _suppress_repeated_outage_notice(
        self, turn_state: _DelegateTurnState
    ) -> bool:
        """True when this turn's reply is a repeat provider-down apology.

        One outage notice per window is honest; re-speaking it on every turn
        is the self-talk loop's fuel (BUG-089): each spoken apology can echo
        back as the next "user" turn while the chain's rate-limit cooldown
        never expires. Suppression marks the turn delivered so nothing is
        spoken and the late-result queue stays empty. A turn with pending
        native tool calls is never suppressed — the provider protocol
        requires those calls to be answered.
        """
        if turn_state.pending_tool_calls:
            return False
        if not bool(getattr(self._brain, "_last_turn_all_failed", False)):
            return False
        if self._outage_notice_allowed():
            return False
        turn_state.delivery_started = True
        _s.log.info(
            "realtime[%s] provider-down notice suppressed (repeat within %.0fs)",
            self.session_id,
            _s._OUTAGE_NOTICE_COOLDOWN_S,
        )
        return True
