"""Echo horizon, output-language retry, unsafe-output cancel and settle timers."""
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


class _OutputGuardsMixin(_HostBase):
    """Echo horizon, output-language retry, unsafe-output cancel and settle timers."""

    def _scrubbed_trusted_reply(self, delegate_state: Any) -> str:
        """Scrub-clean the delegate's trusted reply for direct surface speech.

        The stored ``last_reply`` is raw Brain output; the normal path only
        speaks it after the provider re-renders it through the scrub gate.
        Every direct-to-surface fallback must apply the same regex scrub
        (ADR-0010, AP-11) before the text reaches TTS — the sibling
        ``_direct_tool_fallback_text`` already follows this contract.
        """
        raw = str(getattr(delegate_state, "last_reply", "") or "").strip()
        if not raw:
            return ""
        language = str(getattr(delegate_state, "language", "") or self._language)
        scrubbed = _s.scrub_for_voice(raw, language=language)
        if _s.is_harmless_scrub_residue(scrubbed):
            # Filler-only reply: the post-scrub residue guard emptied it and
            # handed back the generic error phrase. The delegate did not fail,
            # so returning "" keeps the surface quiet instead of announcing an
            # incident that never happened.
            _s.log.info(
                "Trusted delegate reply carried no substance (%s) — dropping "
                "it instead of speaking the error phrase",
                scrubbed.actions,
            )
            return ""
        return scrubbed.cleaned.strip()

    def _advance_echo_horizon(self, duration_s: float) -> None:
        """Date the echo guard's activity forward to the estimated drain.

        The surface never reports physical playback drain back to the
        session, and providers send audio faster than realtime — a plain
        "recently active" wall-clock stamp would lapse mid-playback on long
        replies. Estimating the drain from emitted audio keeps the guard
        armed exactly as long as the user can still hear us (BUG-089).
        """
        now = time.monotonic()
        horizon = max(self._echo_playback_horizon, now) + max(0.0, duration_s)
        horizon = min(horizon, now + _s._ECHO_HORIZON_MAX_S)
        self._echo_playback_horizon = horizon
        self._echo_guard.touch(time.time_ns() + int((horizon - now) * 1e9))

    def _reset_echo_horizon(self) -> None:
        """Playback stopped early (barge-in/cancel) — pull the horizon back.

        ``force=True`` re-stamps activity to "now": the guard stays armed for
        its short trailing window (audible reverb of what DID play) but no
        longer claims the cancelled remainder as active playback.
        """
        self._echo_playback_horizon = time.monotonic()
        self._echo_guard.touch(force=True)

    def _register_spoken_reference(
        self,
        text: str,
        *,
        slot: str | None = None,
        estimate_playback: bool = False,
    ) -> None:
        """Feed one about-to-be-audible text to the self-echo guard.

        ``estimate_playback`` is for surface-spoken phrases whose PCM never
        flows through this session: their horizon is estimated from word
        count (~2.5 words/s plus a one-second lead-out). Provider-voiced
        text must NOT estimate — its real audio advances the horizon in
        ``_emit_audio`` and estimating twice would over-arm the guard.
        """
        cleaned = str(text or "").strip()
        if not cleaned:
            return
        self._echo_guard.register(cleaned, slot=slot)
        if estimate_playback:
            words = len(cleaned.split())
            self._advance_echo_horizon(words * 0.4 + 1.0)

    async def _speak_interim_and_keep_thinking(self, text: str) -> None:
        """Speak a progress line and put the bar back on thinking.

        Surfaces drain the canned line then return to THINKING so the
        Jarvis Bar / orb keep showing work in flight until the result
        is spoken (live 2026-08-19: native-tool ack went SPEAKING then
        LISTENING while YouTube Music was still running).
        """
        await self._send_json(
            self._surface_speech_message(text, spoken_kind=_s.SPOKEN_KIND_PROGRESS)
        )
        await self._send_json({"type": "thinking"})

    def _surface_speech_message(
        self,
        text: str,
        *,
        language: str | None = None,
        spoken_kind: str = _s.SPOKEN_KIND_REPLY,
        detail: str | None = None,
    ) -> dict[str, Any]:
        """Build one ``error_spoken`` payload for the surface's classic TTS.

        The session's active realtime voice rides along as a hint so the
        classic last mile can keep the call's voice identity (live forensic
        2026-07-17 10:04: Fenrir's aborted readback was re-spoken by Charon).
        The pipeline capability-gates the hint against the configured TTS's
        ``list_voices()``, so a foreign voice name never reaches a provider
        that would reject it.
        """
        # Every surface-spoken phrase is an echo-guard reference: the canned
        # apologies are exactly what the Mac loop transcribed back as "user"
        # input (BUG-089).
        self._register_spoken_reference(text, estimate_playback=True)
        # This turn is no longer silent. The no-audio rescue at ``turn_complete``
        # reads ``_output_transcript``, which a surface line joins to keep the
        # exported transcript honest — so without this the rescue speaks the
        # same sentence a second time.
        self._surface_spoke_this_turn = True
        output_language = str(language or self._language)
        message: dict[str, Any] = {
            "type": "error_spoken",
            "text": text,
            "language": output_language,
            # Queueing is not proof of playback. The desktop surface carries
            # these fields onto SpeechSpoken only after AudioPlayer confirms
            # that it accepted audible frames.
            "spoken_kind": spoken_kind,
            "detail": detail,
            # Which realtime engine this line belongs to. The desktop surface
            # resolves its realtime-scoped TTS from ambient state that is only
            # set once a handshake SUCCEEDED, so a notice about a handshake
            # that failed had no provider to resolve against and stayed
            # text-only — silent on exactly the path that needs to be heard.
            # Naming it here keeps strict mode separation intact (it is still
            # the realtime provider's own TTS family, never the pipeline's).
            "provider": self.active_provider,
        }
        if self._active_voice:
            message["voice"] = self._active_voice
        return message

    def _output_language_failure_phrase(self, language: str | None = None) -> str:
        output_language = str(language or self._language)
        return _s._OUTPUT_LANGUAGE_FAILURE.get(
            output_language,
            _s._OUTPUT_LANGUAGE_FAILURE["en"],
        )

    async def _send_delegate_surface_fallback(
        self,
        turn_state: _DelegateTurnState,
        text: str,
    ) -> bool:
        """Claim and confirm one surface delivery for an executed action.

        The pre-await claim prevents two live fallback paths from racing.  It
        is deliberately not completion evidence: if the surface send fails,
        teardown may still recover the same result through the process-scoped
        announcement channel.
        """
        if not turn_state.delivery_id:
            turn_state.delivery_id = f"{self.session_id}:{self._turn_id or uuid4()}"
        delivery_id = turn_state.delivery_id
        status = self._delegate_delivery_status.get(delivery_id, "")
        if turn_state.delivery_completed or status in {
            "surface_pending",
            "detached_pending",
            "delivered",
        }:
            self._delegate_delivery_duplicates_suppressed += 1
            return False
        language = str(turn_state.language or self._language)
        turn_state.surface_fallback_spoken = True
        turn_state.surface_fallback_confirmed = False
        self._delegate_delivery_status[delivery_id] = "surface_pending"
        self._drop_provider_output_until_user_turn = True
        self._arm_stale_readback_guard(text)
        try:
            await self._send_json(
                self._surface_speech_message(text, language=language)
            )
        except Exception:  # noqa: BLE001 - leave a recoverable delivery debt
            if self._delegate_delivery_status.get(delivery_id) == "surface_pending":
                self._delegate_delivery_status.pop(delivery_id, None)
            turn_state.surface_fallback_spoken = False
            self._drop_provider_output_until_user_turn = False
            _s.log.warning(
                "realtime[%s] delegate surface fallback delivery failed",
                self.session_id,
                exc_info=True,
            )
            if turn_state.result_complete:
                await self._deliver_detached_delegate_result(
                    self._turn_id or f"detached:{delivery_id}",
                    turn_state,
                )
            return False
        turn_state.surface_fallback_confirmed = True
        self._mark_delegate_delivery_complete(turn_state, channel="surface")
        return True

    def _output_language_validation_is_active(self) -> bool:
        """Whether this output has a resolved turn language to enforce.

        In auto mode, the initial English fallback is only a bootstrap value;
        before any substantive user turn it is not evidence that an opening
        provider greeting must be English. Explicit pins, established calls,
        user-owned turns, and trusted external updates all have a real target
        and are validated fail-closed.
        """
        return bool(
            self._language_is_pinned
            or self._conversation_established
            or self._input_turn_observed
            or self._external_update is not None
        )

    async def _request_output_language_retry(self) -> None:
        """Request the one provider retry with the resolved language pinned."""
        if (
            self._output_language_retry_requested
            or self._ended
            or self._session is None
            or not self._turn_id
        ):
            return
        self._output_language_retry_requested = True
        task = self._output_language_retry_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        self._output_language_retry_task = None
        language_name = _s._LANGUAGE_NAMES.get(
            self._language,
            "the conversation language",
        )
        try:
            await self._session.update_session(
                instructions=self._with_call_brief(_s._session_instructions(
                    self._language,
                    proactivity_level=_s._proactivity_level(self._config),
                    identity=_s._identity_block(
                        self._config,
                        compact=getattr(self, "_compact_instructions", False),
                    ),
                    input_language=self._input_language,
                    provider=self.active_provider,
                    model=self._active_model,
                    language_is_pinned=True,
                    tool_directive=self._tool_directive(
                        delegate_required=False,
                        delegate_discouraged=True,
                    ),
                    preferences=_s._preferences_block(
                        self._config,
                        compact=getattr(self, "_compact_instructions", False),
                    ),
                    skill_directive=getattr(self, "_turn_skill_directive", ""),
                    memory_recall=getattr(self, "_turn_memory_recall", ""),
                    workspace_directive=self._workspace_directive(),
                    society_directive=self._society_directive(),
                    skills_directive=self._skills_directive(),
                    compact=getattr(self, "_compact_instructions", False),
                    history_lost=self._suppress_history_seed,
                )),
                language=self._language,
            )
            if self._executed_tool_names:
                send_text = getattr(self._session, "send_text", None)
                if not callable(send_text):
                    raise RuntimeError(
                        "provider cannot retry an already-executed tool result"
                    )
                grounding = self._tool_grounding_block()
                if not grounding:
                    # Tools ran, but nothing of theirs survived to hand back
                    # (a legacy bridge that retains no result). Asking for an
                    # answer "from the function result" with no result in
                    # reach is the exact prompt that invents one, so the turn
                    # takes the deterministic local line instead of a retry.
                    raise RuntimeError(
                        "no retained tool result to ground the retry in"
                    )
                await send_text(
                    _s._direct_tool_result_retry_prompt(
                        language=self._language,
                        grounding=grounding,
                    )
                )
            elif bool(
                getattr(
                    self._session,
                    "supports_prompted_response_retry",
                    False,
                )
            ):
                # Some server-VAD transports create only the original response
                # automatically; their ordinary request_response() is a no-op.
                # A trusted developer append is the capability they expose for
                # an explicit replacement after the original was blocked.
                send_text = getattr(self._session, "send_text", None)
                if not callable(send_text):
                    raise RuntimeError(
                        "provider advertises prompted retries without send_text"
                    )
                await send_text(
                    _s._output_language_retry_prompt(
                        language=self._language,
                        user_text=self._last_user_text,
                        blocked_reply=self._output_language_blocked_reply,
                    )
                )
            else:
                try:
                    await self._session.request_response(required_tool=None)
                except TypeError:
                    # Older transport signature without required_tool — retry
                    # with the plain call, not a failure to report.
                    await self._session.request_response()
            _s.log.info(
                "realtime[%s] retrying one blocked output in %s",
                self.session_id,
                language_name,
            )
        except Exception:  # noqa: BLE001 - retry failure gets a canned safe answer
            self._output_language_retry_pending = False
            self._output_language_failures += 1
            await self._cancel_unsafe_output(
                reason="output language retry failed",
                interrupt_provider=False,
                fallback_text=self._output_language_failure_phrase(),
            )

    async def _request_output_language_retry_after_grace(
        self,
        turn_id: str,
    ) -> None:
        try:
            await asyncio.sleep(_s._OUTPUT_LANGUAGE_RETRY_BOUNDARY_GRACE_S)
            if self._turn_id == turn_id and self._output_language_retry_pending:
                await self._request_output_language_retry()
        except asyncio.CancelledError:
            raise
        finally:
            if self._output_language_retry_task is asyncio.current_task():
                self._output_language_retry_task = None

    async def _handle_output_language_mismatch(self) -> None:
        """Suppress a gross mismatch, retry once, then fail locally."""
        self._output_language_mismatches += 1
        delegate_state = self._delegate_turns.get(self._turn_id)
        if delegate_state is not None and delegate_state.last_reply:
            trusted = self._scrubbed_trusted_reply(delegate_state)
            trusted_verdict = _s.validate_output_language(
                trusted,
                resolved_language=self._language,
            )
            if trusted and not trusted_verdict.should_block:
                await self._cancel_unsafe_output(
                    reason="provider changed a trusted result's language",
                    fallback_text=trusted,
                    delegate_state=delegate_state,
                )
                return

        if not self._output_language_retry_attempted_for_turn:
            self._output_language_retry_attempted_for_turn = True
            self._output_language_retry_pending = True
            self._output_language_retry_requested = False
            self._output_language_retries += 1
            # Capture BEFORE the teardown below erases it: this is the only
            # copy of the blocked answer that survives, and the retry prompt
            # needs it to ask for a translation instead of an invention.
            self._output_language_blocked_reply = " ".join(
                "".join(self._output_transcript).split()
            )
            self._retire_active_provider_response()
            self._gate.drain()
            self._output_transcript.clear()
            self._provider_output_probe = ""
            self._withheld_promise_parts.clear()
            self._cancel_promise_confirm()
            self._output_active = False
            self._output_samples_sent = 0
            self._reset_echo_horizon()
            try:
                await self._send_json({"type": "tts_cancel"})
            except Exception:  # noqa: BLE001, S110 - surface may be gone
                pass
            try:
                if self._session is not None:
                    await self._session.interrupt()
            except Exception:  # noqa: BLE001, S110 - boundary timer still retries
                pass
            self._output_language_retry_task = asyncio.create_task(
                self._request_output_language_retry_after_grace(self._turn_id),
                name=f"rt-language-retry-{self.session_id}",
            )
            return

        self._output_language_retry_pending = False
        self._output_language_failures += 1
        await self._cancel_unsafe_output(
            reason="provider output language mismatched after one retry",
            fallback_text=self._output_language_failure_phrase(),
        )

    async def _cancel_unsafe_output(
        self,
        *,
        reason: str,
        interrupt_provider: bool = True,
        fallback_text: str | None = None,
        delegate_state: _DelegateTurnState | None = None,
    ) -> None:
        """Cancel one unsafe provider response and emit one honest fallback."""
        if self._scrub_cancelled_for_turn:
            # A second cancel in the same turn is a silent no-op by design
            # (one fallback per turn) — but it must be diagnosable, or a
            # caller that staged a trusted reply here loses it without a
            # trace (BUG-069 review; BUG-056 pattern).
            _s.log.debug(
                "realtime[%s] suppressed a second scrub cancel this turn "
                "(reason: %s, staged fallback dropped: %s)",
                self.session_id,
                reason,
                bool(fallback_text),
            )
            return
        self._scrub_cancelled_for_turn = True
        self._unsafe_output_cancellations += 1
        self._retire_active_provider_response()
        self._drop_provider_output_until_new_response = True
        self._mark_latency_named(
            "REALTIME_SCRUB_CANCEL",
            detail=f"reason={reason}",
        )
        _s.log.warning("realtime[%s] scrub gate cancelled output: %s", self.session_id, reason)
        try:
            # Unsafe output is a terminal local playback boundary even when
            # the provider never acknowledges response.cancel. Every surface
            # consumes tts_cancel to flush audio and leave SPEAKING.
            await self._send_json({"type": "tts_cancel"})
        except Exception:  # noqa: BLE001, S110 -- surface may already be gone
            pass
        should_interrupt = bool(
            interrupt_provider
            and self._session is not None
            and (self._output_active or self._response_requested_for_turn)
        )
        if should_interrupt:
            try:
                await self._session.interrupt()
            except Exception:  # noqa: BLE001, S110 — provider may already be done
                pass
        self._output_active = False
        self._output_samples_sent = 0
        self._reset_echo_horizon()
        spoken_fallback = fallback_text or self._gate.fallback_phrase()
        # The turn's answer is what the user actually hears. Keeping the
        # aborted partial provider transcript here poisoned the NEXT turn:
        # ResponseGenerated / VoiceTurnCompleted / the delegate history all
        # carried a half sentence ("…Im Kalender"), so the follow-up turn no
        # longer knew what was really said and contradicted it (live forensic
        # 2026-07-17 10:04). Late provider output cannot re-append after this:
        # _drop_provider_output_until_new_response withholds it upstream.
        self._output_transcript.clear()
        self._output_transcript.append(spoken_fallback)
        try:
            if delegate_state is not None:
                await self._send_delegate_surface_fallback(
                    delegate_state,
                    spoken_fallback,
                )
            elif not await self._render_fallback_through_provider(
                spoken_fallback
            ):
                await self._send_json(
                    self._surface_speech_message(
                        spoken_fallback,
                        spoken_kind=_s.SPOKEN_KIND_WITHHELD,
                        detail=reason,
                    )
                )
        except Exception:  # noqa: BLE001, S110 — surface may already be gone
            pass
        # Keep the diagnostic honest without claiming playback. The surface
        # publishes SpeechSpoken only after its AudioPlayer confirms audible
        # frames; a text-only fallback remains an ErrorOccurred record.
        if self._bus is not None:
            try:
                await self._publish_error(
                    "RealtimeOutputWithheld",
                    reason,
                    recoverable=True,
                )
            except Exception:  # noqa: BLE001, S110 — recording never breaks the turn
                pass

    async def _render_fallback_through_provider(self, text: str) -> bool:
        """Speak one safety-net phrase through the live session voice.

        Only a transport that opted in (``renders_surface_fallback``) takes
        this path. The self-hosted card's voice exists ONLY behind its live
        session — one pipeline slot, no sibling TTS endpoint — so the surface
        can never re-render a cancelled turn on its own; under strict mode
        separation every scrub cancel there ended as total silence (live
        2026-08-10 17:04/17:08). Hosted cards keep their surface re-render.
        ``True`` means the provider accepted the render request; the caller
        must then keep the surface quiet for this turn.
        """
        if (
            self._session is None
            or not bool(
                getattr(self._session, "renders_surface_fallback", False)
            )
            or self._ended
            or self._failed.is_set()
        ):
            return False
        send_text = getattr(self._session, "send_text", None)
        if not callable(send_text):
            return False
        # The cancel above armed the new-response guard; this render IS the
        # new response, so the guard must not deafen it (same pattern as the
        # direct-tool speech retry).
        self._drop_provider_output_until_new_response = False
        try:
            await send_text(
                _s._surface_fallback_readback_prompt(text, language=self._language)
            )
        except Exception:  # noqa: BLE001 — the surface path remains the net
            self._drop_provider_output_until_new_response = True
            _s.log.warning(
                "realtime[%s] provider-rendered fallback failed",
                self.session_id,
                exc_info=True,
            )
            return False
        _s.log.info(
            "realtime[%s] rendering the fallback through the session voice",
            self.session_id,
        )
        return True

    def _has_execution_evidence(self) -> bool:
        """Whether anything this turn actually DID something.

        A tool that only hands instructions back to the model (``run-skill``)
        succeeds without touching the world, so counting it here is what let
        a fabricated "it is playing now" through on 2026-08-22: the skill
        loader ran, the music tool never did, and the guard below read the
        loader's success as proof the promise was kept.
        """
        if not self._executed_tool_names:
            return False
        bridge = self._tool_bridge
        instruction_only = getattr(bridge, "instruction_only_tool_names", frozenset())
        if not instruction_only:
            return True
        return bool(self._executed_tool_names - set(instruction_only))

    async def _recover_unbacked_action_claim(self) -> bool:
        """Turn a provider's unsupported action promise into a real outcome.

        TERMINAL ONLY. ``has_unbacked_action_claim`` asks whether a
        commitment or a false completion ("I'm playing you a playlist") was
        left without a delivered result, which a still-growing stream can
        never answer. Call this from a closed response (``turn_complete``) or
        from the settled-silence backstop in the turn stall watchdog — never
        from a transcript delta.
        """
        if (
            self._external_update is not None
            or self._has_execution_evidence()
            or self._native_tools_in_flight
            or self._delegate_delivery_started()
            or not _s.has_unbacked_action_claim(self._provider_output_probe)
        ):
            return False

        # One judgement per accumulated text: a delegate hold keeps this turn
        # open past the boundary, and a later boundary (the bridge line's, for
        # example) must not re-dispatch the same recovery. The held text is
        # exactly what this recovery replaces, so it is dropped, not released.
        self._provider_output_probe = ""
        self._withheld_promise_parts.clear()
        self._cancel_promise_confirm()
        self._gate.drain()
        self._output_transcript.clear()
        self._output_active = False
        self._output_samples_sent = 0
        self._mark_latency_named(
            "REALTIME_SCRUB_CANCEL",
            detail="reason=unbacked_action_claim",
        )
        _s.log.warning(
            "realtime[%s] blocked an action promise with no execution evidence",
            self.session_id,
        )

        if self._delegate_enabled and self._last_user_text:
            self._delegate_required_for_turn = True
            self._drop_provider_output_until_new_response = True
            turn_state = self._delegate_turns.setdefault(
                self._turn_id,
                _s._DelegateTurnState(deterministic=True),
            )
            turn_state.wait_for_provider_boundary = True
            # The provider already produced a response for this input, so the
            # transcript is final by construction. When the interrupt lands on
            # an already-completed response, no further turn_complete arrives
            # and the boundary wait times out — that must delay the dispatch,
            # never veto it (live forensic 2026-07-15 07:59: the recovery
            # spoke a canned failure without ever dispatching the action).
            turn_state.input_final = True
            try:
                await self._session.interrupt()
            except Exception:  # noqa: BLE001, S110 — provider may already be done
                pass
            self._start_deterministic_delegate(self._last_user_text)
            return True

        await self._cancel_unsafe_output(
            reason="unbacked action promise",
            fallback_text=_s.action_not_started_phrase(self._language),
        )
        return True

    def _reply_is_in_flight(self) -> bool:
        """True when an assistant reply is audible, buffered, or transcribing."""
        return bool(
            self._output_active
            or self._output_samples_sent > 0
            or self._gate.pending_audio_ms > 0
            or "".join(self._output_transcript).strip()
        )

    def _clear_deferred_interruption(self) -> None:
        """Drop a deferred VAD edge: it did not cut this generation."""
        self._deferred_provider_speech_start = False
        self._cancel_interruption_settle()

    def _cancel_interruption_settle(self) -> None:
        self._interruption_deferred_at = 0.0
        task = self._interruption_settle_task
        self._interruption_settle_task = None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    def _arm_interruption_settle(self) -> None:
        """Bound one deferred ``interrupted`` edge (RT-09).

        Deferring is free while the answer keeps arriving — the edge cut
        nothing and the reply runs on. It is not free when the generation
        really did end there with no later boundary: the gate's held PCM
        makes the 20 s stall watchdog excuse the silence forever, so the
        turn would wait for a boundary that is never coming. This task
        closes exactly that gap by committing the interruption unchanged
        once the provider has been silent for
        ``_INTERRUPTION_CONFIRM_WINDOW_S``. Continued production and any
        ``turn_complete`` cancel it instead, so expected silence after a
        finished reply cannot cut the speaker drain (BUG-152). Re-armed
        per deferral and cancelled with the turn (AP-19).
        """
        self._interruption_deferred_at = time.monotonic()
        task = self._interruption_settle_task
        if task is not None and not task.done():
            return
        turn_id = self._turn_id
        self._interruption_settle_task = asyncio.create_task(
            self._commit_interruption_after_silence(turn_id),
            name=f"rt-interrupt-settle-{self.session_id}",
        )

    async def _commit_interruption_after_silence(self, turn_id: str) -> None:
        """Cut the reply a deferred edge spared once the provider goes quiet."""
        try:
            while True:
                await asyncio.sleep(_s._INTERRUPTION_SETTLE_POLL_S)
                if (
                    self._ended
                    or self._failed.is_set()
                    or self._session is None
                    or self._turn_id != turn_id
                    or not self._deferred_provider_speech_start
                    or not self._interruption_deferred_at
                ):
                    return
                if (
                    self._turn_has_pending_delegate(turn_id)
                    or self._pending_delegate_needs_endpoint_protection()
                    or self._delegate_readback_awaits_first_audio()
                ):
                    # A delegated action took the turn over after the edge. Its
                    # own budget and readback watchdog own the silence from
                    # here; committing into it would close a turn whose trusted
                    # reply is recorded but not yet spoken — the 2026-07-16
                    # forensic the delegate-window branch above exists for.
                    return
                if self._empty_turn_reask_owns_turn(turn_id):
                    # The re-ask is still waiting for native audio. Provider
                    # silence here is the interrupt artifact of our own text,
                    # not proof the generation ended.
                    continue
                if time.monotonic() - self._interruption_deferred_at < (
                    _s._INTERRUPTION_CONFIRM_WINDOW_S
                ):
                    # The provider is still producing, so the edge demonstrably
                    # cut nothing. Real barge-in words confirm themselves on the
                    # input path long before this.
                    continue
                _s.log.info(
                    "realtime[%s] committing a deferred provider interruption: "
                    "no user words confirmed it and the provider has been "
                    "silent for %.1fs",
                    self.session_id,
                    _s._INTERRUPTION_CONFIRM_WINDOW_S,
                )
                self._deferred_provider_speech_start = False
                self._interruption_deferred_at = 0.0
                await self._begin_user_speech_turn()
                await self._barge_in(interrupt_provider=False)
                return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a backstop must never end the call
            _s.log.warning(
                "realtime[%s] interruption settle failed for turn %s",
                self.session_id,
                turn_id,
                exc_info=True,
            )

    def _cancel_promise_confirm(self) -> None:
        task = self._promise_confirm_task
        self._promise_confirm_task = None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    def _arm_promise_confirm(self) -> None:
        """Watch for the response close a silent transport never announces.

        ``turn_complete`` decides an armed promise everywhere it arrives. This
        is the bounded backstop for the transport that finishes a response
        without one (the live forensic in ``_recover_unbacked_action_claim``):
        without it the held text would sit in the gate until the 20 s stall
        watchdog, and the promised action would never run. Re-armed per turn
        and cancelled with the turn (AP-19).
        """
        task = self._promise_confirm_task
        if task is not None and not task.done():
            return
        turn_id = self._turn_id
        if not turn_id:
            return
        self._promise_confirm_task = asyncio.create_task(
            self._confirm_promise_after_silence(turn_id),
            name=f"rt-promise-confirm-{self.session_id}",
        )

    async def _confirm_promise_after_silence(self, turn_id: str) -> None:
        """Run the terminal judgement once the provider has gone fully quiet."""
        try:
            while True:
                await asyncio.sleep(_s._UNBACKED_CLAIM_SETTLE_POLL_S)
                if (
                    self._turn_id != turn_id
                    or self._ended
                    or self._failed.is_set()
                    or not self._withheld_promise_parts
                ):
                    return
                if (
                    self._output_active
                    or self._output_samples_sent > 0
                    or self._gate.pending_audio_ms > 0
                ):
                    # Audio exists for this response, so it is still being
                    # rendered or its boundary is still owed. Only the real
                    # boundary may judge it.
                    return
                if (
                    time.monotonic() - self._turn_activity_at
                    < _s._UNBACKED_CLAIM_SETTLE_S
                ):
                    continue
                _s.log.info(
                    "realtime[%s] judging an armed action promise on settled "
                    "silence; the transport closed the response without a "
                    "boundary",
                    self.session_id,
                )
                await self._recover_unbacked_action_claim()
                return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a backstop must never end the call
            _s.log.warning(
                "realtime[%s] promise confirmation failed for turn %s",
                self.session_id,
                turn_id,
                exc_info=True,
            )

    async def _release_withheld_promise_text(self, response_id: str) -> None:
        """Feed text held for an armed promise judgement that did not confirm.

        The gate holds this response's audio behind its transcript, so nothing
        of the answer is lost by waiting — but nothing may be silently dropped
        either. Any hard leak this raises is handled by the caller's own
        ``finalize()`` check, which runs right after.
        """
        self._cancel_promise_confirm()
        if not self._withheld_promise_parts:
            return
        held = "".join(self._withheld_promise_parts)
        self._withheld_promise_parts.clear()
        display = await self._gate.feed_transcript(
            held,
            response_id=response_id,
            enforce_output_language=(
                self._output_language_validation_is_active()
            ),
        )
        if display:
            self._output_transcript.append(display)
