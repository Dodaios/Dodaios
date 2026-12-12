"""Playback probe, half-duplex mute and the thinking-pause hold before a native reply."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _TurnPauseMixin(_HostBase):
    """Playback probe, half-duplex mute and the thinking-pause hold before a native reply."""

    def set_playback_probe(self, probe: Callable[[], bool] | None) -> None:
        """Install the surface's PHYSICAL playback probe (capability, AP-21).

        The probe answers "is provider audio audible on the output device
        right now" — e.g. the desktop pipeline's ``level_tap.playback_active``
        window, stamped by the AudioPlayer at block-write time. The mute
        release consults it because provider-frame silence only proves the
        provider stopped SENDING while the surface's jitter reserve and the
        device drain are still audibly playing; reopening the microphone into
        that tail feeds the reply's remainder back in as user speech on open
        speakers. Surfaces whose playback this process cannot observe simply
        never call this and keep the heuristic release with a drain margin.
        """
        self._playback_active_probe = probe if callable(probe) else None

    def _playback_physically_active(self) -> bool | None:
        """The probe's verdict, or ``None`` when no working probe exists.

        A probe that raises is disabled for the rest of the call (reported,
        AP-30): the heuristic drain margin then governs, which can only make
        the release LATER, never a new stuck-mute class.
        """
        probe = self._playback_active_probe
        if probe is None:
            return None
        try:
            return bool(probe())
        except Exception:  # noqa: BLE001 — degrade to the heuristic release
            self._playback_active_probe = None
            _s.log.warning(
                "realtime[%s] physical playback probe failed — falling back "
                "to the provider-frame release heuristic for this call",
                self.session_id,
                exc_info=True,
            )
            return None

    def _note_half_duplex_mute(self) -> None:
        """Release, or failing that report, a microphone held shut too long.

        A reply lasts seconds; a mute that outlives one with no audio still
        flowing is a turn that ended without ever saying so, and the user
        experiences it as "it just stopped listening to me". Every clear of
        ``_output_active`` needs an event that arrives on the provider stream,
        and a turn ended by a recoverable error or by a missing terminal item
        produces none — so the mute had no exit at all and the six-second
        warning was the only trace it ever left.

        The release is deliberately gated on SILENCE rather than on elapsed
        mute time alone: a long reply that is still playing keeps its
        microphone shut, exactly as half-duplex intends. Only a turn that is
        both overdue AND no longer producing audio is treated as over.

        "No longer producing audio" is judged PHYSICALLY where the surface
        installed a playback probe: provider-frame silence leaves ~180 ms of
        jitter reserve plus the device drain still audible, and releasing
        into that tail re-entered the reply's remainder through the open
        microphone. The probe's veto is bounded by the alert threshold so a
        latched probe can only delay the release, never remove it — the
        emergency exit semantics stay exactly as before.
        """
        now = time.monotonic()
        if self._half_duplex_muted_since is None:
            self._half_duplex_muted_since = now
            return
        muted_s = now - self._half_duplex_muted_since
        if muted_s < _s._HALF_DUPLEX_SILENT_RELEASE_S:
            return
        silent_since = self._last_output_audio_at or self._half_duplex_muted_since
        silent_s = now - silent_since
        physically_active = self._playback_physically_active()
        required_silent_s = _s._HALF_DUPLEX_SILENT_RELEASE_S
        if physically_active is None:
            # No physical probe: the provider-frame heuristic cannot see the
            # surface's prebuffer/device drain, so cover it with the margin.
            required_silent_s += _s._HALF_DUPLEX_NO_PROBE_DRAIN_MARGIN_S
        elif physically_active and muted_s < _s._HALF_DUPLEX_MUTE_ALERT_S:
            # The reply is still audibly on the device — reopening now would
            # feed its remainder back into the microphone. Bounded veto: past
            # the alert threshold the release below runs regardless.
            return
        if silent_s >= required_silent_s:
            self._mute_emergency_releases += 1
            _s.log.log(
                # The fast release is the DESIGNED boundary-of-last-resort on
                # a transport with no terminal item; only a mute that somehow
                # survived past the alert threshold is pathological enough
                # for a WARNING.
                logging.WARNING
                if muted_s >= _s._HALF_DUPLEX_MUTE_ALERT_S
                else logging.INFO,
                "realtime[%s] releasing a half-duplex mute held %.1fs with no "
                "provider audio for %.1fs (physical playback: %s) - the turn "
                "ended without a boundary, so the microphone is reopened "
                "rather than left deaf",
                self.session_id,
                muted_s,
                silent_s,
                (
                    "no probe"
                    if physically_active is None
                    else "still active, alert threshold overrides"
                    if physically_active
                    else "drained"
                ),
            )
            # PROVISIONAL: this watchdog proves the microphone should reopen,
            # never that the far end finished. Retiring the response outright
            # here discarded every frame that was still in flight.
            self._reset_output_state(
                reason="half-duplex mute outlived its turn",
                provisional=True,
            )
            self._half_duplex_muted_since = None
            self._half_duplex_mute_reported = 0.0
            return
        if now - self._half_duplex_mute_reported < _s._HALF_DUPLEX_MUTE_REPEAT_S:
            return
        self._half_duplex_mute_reported = now
        _s.log.warning(
            "realtime[%s] microphone has been muted by half-duplex for %.1fs — "
            "the assistant is still marked as speaking, so nothing the user "
            "says is reaching the provider",
            self.session_id,
            muted_s,
        )

    def _grounded_confirmation(self, transcript: str) -> bool:
        """Keep a real answer captured after playback out of fuzzy echo matching."""
        from dodaios.voice.echo_confirmation import classify_response

        bridge = self._tool_bridge
        if not (
            self._hangup_confirmation.pending_turn is not None
            or (bridge is not None and bridge.has_pending_confirmation)
        ):
            return False
        stamp = self._last_voiced_input_monotonic
        now = time.monotonic()
        horizon = self._echo_playback_horizon
        return bool(
            stamp > 0 and stamp > horizon and 0 <= now - stamp <= 8.0
            and classify_response(transcript, language=self._language) in {"confirm", "veto"}
        )

    def _user_is_speaking(self) -> bool:
        """True while the microphone still carries the user's voice.

        The provider's transcript is EVIDENCE ABOUT THE PAST — it describes
        audio the server committed seconds ago. This predicate is about the
        present, and it is the only thing that can tell a finished utterance
        from a hesitation in the middle of one (see _USER_VOICE_PEAK).

        Never consulted while Jarvis speaks: without half-duplex the mic
        hears our own output, and speaker echo must not read as the user
        holding the floor.
        """
        stamp = self._last_voiced_input_monotonic
        if not stamp or self._output_active:
            return False
        return (time.monotonic() - stamp) < _s._USER_SPEAKING_HOLD_S

    # ------------------------------------------------------------------
    # The Thinking pause: how long the user may pause before the turn is taken
    # ------------------------------------------------------------------

    def _turn_pause_ms(self) -> int | None:
        """The user's Thinking pause in ms, or None for the provider's own timing.

        The Settings → Voice slider writes ``speech.vad_silence_ms`` into the
        running config, so a manual-response transport picks a new value up on
        the very next turn; an automatic-response transport bakes it into its
        native turn detection at open and follows on the next call.

        ZERO — the default — means AUTOMATIC and returns None: no window is
        sent to the provider and none is waited out here, so the turn ends
        exactly when the provider's factory detection says it does. A window
        layered on top of a transport that already endpoints natively made
        every finished sentence wait twice, and the extra wait was audible
        (maintainer, 2026-08-23). A positive value is an explicit patience
        override and is clamped to the field's own bounds — a stray value can
        slow a call, never wedge it.
        """
        speech_cfg = getattr(self._config, "speech", None)
        raw = getattr(speech_cfg, "vad_silence_ms", None)
        try:
            ms = int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            # A non-numeric slider value is a config typo, not a fault: the
            # provider's own timing keeps the call usable and fast.
            ms = 0
        if ms <= 0:
            return None
        return max(_s._TURN_PAUSE_MIN_MS, min(_s._TURN_PAUSE_MAX_MS, ms))

    def _turn_pause_settled(self) -> bool:
        """True once the microphone has been quiet for the whole Thinking pause.

        The pause is measured from the last voiced input frame, so the time the
        provider spent committing and transcribing the audio already counts
        towards it — a finished sentence pays little or nothing extra. A
        microphone that never carried voice (below the peak gate, or a text
        surface) has no evidence to hold the turn on and reads as settled: the
        debounce can only DELAY a request while the user audibly talks on, it
        can never deafen a quiet talker. Speaker echo is excluded exactly as in
        ``_user_is_speaking`` — output frames never stamp the microphone.
        ``_user_speech_active`` is the provider's own "the user started again"
        edge, held until its transcript arrives; while it stands the pause has
        not settled either, whatever the peak gate saw.

        An old voiced stamp is trusted only while the frame stream is current:
        if the microphone stopped REPORTING (an event loop blocked by a
        first-turn import leaves the frames queued, the stamp stale, and the
        user mid-word) the pause is not settled until the stream catches up —
        bounded by ``_MIC_STREAM_GONE_S``, past which a silent microphone is
        a closed one and can hold nothing.
        """
        if self._user_speech_active:
            return False
        pause_ms = self._turn_pause_ms()
        if pause_ms is None:
            # Automatic: the provider's own end-of-turn detection is the only
            # authority, so there is nothing here to wait for.
            return True
        stamp = self._last_voiced_input_monotonic
        if not stamp:
            return True
        now = time.monotonic()
        if (now - stamp) < pause_ms / 1000.0:
            return False
        stream_age = now - self._last_input_frame_monotonic
        return not (_s._MIC_FRAME_STALL_S < stream_age < _s._MIC_STREAM_GONE_S)

    def _turn_held_for_pause(self) -> bool:
        """A final arrived, and its response waits for the user's pause to settle."""
        waiter = self._turn_pause_waiter
        return waiter is not None and not waiter.done()

    def _hold_native_response_for_pause(self, input_item_id: str) -> None:
        """Defer this turn's response request until the Thinking pause settles.

        Idempotent per turn: a later final that lands while the waiter runs
        only adds its item id — the waiter re-reads the growing turn text on
        every tick, so the ONE request it eventually makes answers the whole
        request, and every folded item is marked answered with it.
        """
        if input_item_id:
            self._turn_pause_held_input_ids.add(input_item_id)
        if self._turn_held_for_pause():
            return
        turn_id = self._turn_id
        _s.log.info(
            "realtime[%s] holding the response request — the user is still "
            "talking %.2fs after the provider closed its input turn; waiting "
            "for a %.1fs pause",
            self.session_id,
            max(0.0, time.monotonic() - self._last_voiced_input_monotonic)
            if self._last_voiced_input_monotonic
            else 0.0,
            # Unreachable with an automatic pause (a settled pause never
            # reaches this hold), but the log must not be the thing that
            # raises if that ever changes.
            (self._turn_pause_ms() or 0) / 1000.0,
        )
        self._turn_pause_waiter = asyncio.create_task(
            self._request_native_response_after_pause(turn_id),
            name=f"rt-turn-pause-{self.session_id}",
        )

    def _cancel_turn_pause_waiter(self) -> None:
        waiter = self._turn_pause_waiter
        self._turn_pause_waiter = None
        self._turn_pause_held_input_ids = set()
        if waiter is not None and not waiter.done():
            waiter.cancel()

    async def _request_native_response_after_pause(self, turn_id: str) -> None:
        """Request the deferred response the moment the user's pause settles.

        Every check is a reason NOT to request: another path answered the turn
        (a delegate, a tool call, the retry paths), the turn moved on, the
        session ended. Otherwise the request fires when ``_turn_pause_settled``
        first holds. Two bounds keep a stuck floor from muting the assistant
        (AP-30, never silent): a loud microphone that produces no new WORDS for
        ``_MIC_HOLD_STALE_TRANSCRIPT_S`` is room noise, not a talking user, and
        the absolute ceiling ends any wait. Both are logged as what they are.
        """
        started = time.monotonic()
        stale_deadline = started + _s._MIC_HOLD_STALE_TRANSCRIPT_S
        hard_deadline = started + _s._MIC_HOLD_ABSOLUTE_CAP_S
        last_text = self._last_user_text
        try:
            while True:
                # Sleep until the earliest moment the pause or a deadline could
                # fire (bounded to [poll_s, 0.25s]) instead of fixed 20 Hz ticks.
                poll_s = _s._TURN_PAUSE_POLL_S
                sleep_s = poll_s
                pause_ms = self._turn_pause_ms()
                stamp = self._last_voiced_input_monotonic
                if pause_ms is not None and stamp and not self._user_speech_active:
                    now_pre = time.monotonic()
                    remaining_pause = (stamp + pause_ms / 1000.0) - now_pre
                    remaining_cap = min(stale_deadline, hard_deadline) - now_pre
                    if remaining_pause > poll_s:
                        sleep_s = min(0.25, remaining_pause, max(poll_s, remaining_cap))
                await asyncio.sleep(sleep_s)
                if self._ended or self._failed.is_set():
                    return
                if self._response_requested_for_turn or self._turn_id != turn_id:
                    # Answered by another path, or the turn is over — the
                    # next turn's own final requests its own response.
                    return
                now = time.monotonic()
                if self._last_user_text != last_text:
                    # Words are the one thing a stuck floor cannot produce:
                    # a growing transcript renews the microphone's authority.
                    last_text = self._last_user_text
                    stale_deadline = now + _s._MIC_HOLD_STALE_TRANSCRIPT_S
                if self._turn_pause_settled():
                    _s.log.info(
                        "realtime[%s] the user's pause settled after a %.2fs "
                        "hold — requesting one response for the whole turn "
                        "(%d words)",
                        self.session_id,
                        now - started,
                        len(str(self._last_user_text or "").split()),
                    )
                    await self._request_native_response()
                    return
                if now >= stale_deadline:
                    _s.log.warning(
                        "realtime[%s] the microphone stayed loud for %.1fs "
                        "without a single new word; treating the floor as "
                        "stuck and requesting the response",
                        self.session_id,
                        _s._MIC_HOLD_STALE_TRANSCRIPT_S,
                    )
                    await self._request_native_response()
                    return
                if now >= hard_deadline:
                    _s.log.warning(
                        "realtime[%s] the pause hold reached its %.0fs "
                        "ceiling; requesting the response for the %d words "
                        "the turn has",
                        self.session_id,
                        _s._MIC_HOLD_ABSOLUTE_CAP_S,
                        len(str(self._last_user_text or "").split()),
                    )
                    await self._request_native_response()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a failed hold must never mute the turn
            _s.log.exception(
                "realtime[%s] the pause hold failed; requesting the response now",
                self.session_id,
            )
            try:
                await self._request_native_response()
            except Exception:  # noqa: BLE001 — logged above; nothing more to do
                _s.log.debug("realtime[%s] fallback request failed", self.session_id)
        finally:
            if self._turn_pause_waiter is asyncio.current_task():
                self._turn_pause_waiter = None

    async def _request_native_response(self) -> None:
        """Ask a manual-response transport for THIS turn's answer, once.

        The one place the request is made after a final input transcript —
        directly when the pause is already settled, or from the pause waiter.
        Marks the turn as requested and every folded input item as answered,
        and lifts the post-barge-in output guard on transports that isolate
        response generations (the same bookkeeping the inline path did).
        """
        if self._response_requested_for_turn:
            return
        try:
            await self._session.request_response(required_tool=None)
        except TypeError:
            # Compatibility with third-party realtime adapters built against
            # the older no-argument protocol.
            await self._session.request_response()
        if bool(getattr(self._session, "isolates_response_generations", False)):
            self._drop_provider_output_until_new_response = False
        self._response_requested_for_turn = True
        held = self._turn_pause_held_input_ids
        self._turn_pause_held_input_ids = set()
        for item_id in held:
            self._note_input_answered(item_id)

    def _note_input_answered(self, input_item_id: str) -> None:
        """Remember that a provider input item has had its response requested."""
        if not input_item_id:
            return
        self._response_requested_input_ids.add(input_item_id)
        if len(self._response_requested_input_ids) > _s._ANSWERED_INPUT_ID_MAX:
            # Bounded: a long call must not accumulate one entry per
            # utterance for its whole lifetime.
            self._response_requested_input_ids = set(
                tuple(self._response_requested_input_ids)[-_s._ANSWERED_INPUT_ID_MAX:]
            )

    def owes_the_user_a_reply(self) -> bool:
        """True while a turn is being worked on and nothing is audible yet.

        The THINKING phase, named for the one surface that needs it: the
        desktop microphone pump. Barge-in during playback is detected locally
        and fires in milliseconds; during this phase there was no local
        detector at all, because the one that exists is armed only while audio
        plays (``dodaios/speech/pipeline.py``, the ``echo_guard_active``
        branch). The only remaining signal was the provider's own VAD, which
        on a Live-API transport reports room noise and a real interruption as
        the SAME event and is therefore parked while an action runs
        (``_pending_delegate_needs_endpoint_protection``). Net effect, live
        2026-08-13 12:11:12: the user spoke into a 11.7 s silent wait, the
        edge was deferred, and Jarvis answered the original question anyway.

        Deliberately a capability question ("may the user take the floor?"),
        not a state enum: the pump must not learn the turn machinery, and
        every caller wants the same thing — is a reply owed, and is the room
        still silent enough that speech can only be the user's.
        """
        return bool(
            not self._ended
            and self._session is not None
            and not self._output_active
            and (
                self._response_requested_for_turn
                or self._turn_has_pending_delegate(self._turn_id)
                or self._has_pending_delegate_from_earlier_turn()
            )
        )
