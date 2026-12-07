"""The delegate bridge, the deterministic delegate and the brain turn dispatch."""
from __future__ import annotations

import asyncio
import inspect
import json
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.brain.turn_planner import TurnPlan
    from dodaios.realtime.session import _DelegateTurnState
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
    from dodaios.voice.instant_ack import InstantAckPlan
else:
    _HostBase = object


class _DelegateRunMixin(_HostBase):
    """The delegate bridge, the deterministic delegate and the brain turn dispatch."""

    def _start_deterministic_delegate(
        self,
        user_text: str,
        *,
        input_final: bool = False,
        turn_plan: TurnPlan | None = None,
    ) -> None:
        """Start one orchestrator-owned Brain turn for local-evidence input.

        ``input_final`` says the DISPATCHING path already saw the utterance
        close. On a transport whose input transcription is local there is no
        provider input boundary to wait for at all, so without this every such
        turn paid the full stability window before the Brain was even asked.
        """
        turn_id = self._turn_id
        if not turn_id:
            return
        turn_state = self._delegate_turns.setdefault(
            turn_id,
            _s._DelegateTurnState(deterministic=True),
        )
        if not turn_state.delivery_id:
            turn_state.delivery_id = f"{self.session_id}:{turn_id}"
        if not turn_state.language:
            turn_state.language = self._language
        turn_state.deterministic = True
        turn_state.input_final = turn_state.input_final or bool(input_final)
        turn_state.user_text = str(user_text or "").strip()
        if turn_state.ack_plan is None:
            # The instant-ack class is decided HERE, at dispatch, from the
            # same deterministic plan that routed the turn — never from what
            # the model says later.
            plan_for_ack = (
                turn_plan
                if turn_plan is not None
                else self._plan_turn(turn_state.user_text)
            )
            turn_state.ack_plan = _s.plan_instant_ack(plan_for_ack, turn_state.user_text)
        if turn_plan is not None and turn_plan.requires_public_fact_grounding:
            turn_state.requires_public_fact_grounding = True
            turn_state.public_fact_grounding_timeout_s = float(
                turn_plan.public_fact_grounding_timeout_s or 2.5
            )
        if turn_state.dispatch_started or turn_state.result_complete:
            return
        turn_state.dispatch_started = True
        if not self._active_provider_supports_direct_tools():
            self._handoff_delegate_dispatches += 1
        self._mark_latency_named(
            "REALTIME_DELEGATE_STARTED",
            detail="kind=deterministic",
        )
        _s.log.info(
            "realtime[%s] deterministic delegate: dispatching local-evidence turn",
            self.session_id,
        )
        task = asyncio.create_task(
            self._run_deterministic_delegate(turn_id, turn_state),
            name=f"rt-deterministic-delegate-{self.session_id}",
        )
        self._track_delegate_task(turn_id, task, turn_state)
        previous_bridge = self._delegate_bridge_task
        if previous_bridge is not None and not previous_bridge.done():
            previous_bridge.cancel()
        self._delegate_bridge_task = asyncio.create_task(
            self._run_delegate_bridge(turn_id, turn_state),
            name=f"rt-delegate-bridge-{self.session_id}",
        )

    async def _decline_provider_handoff(self, reason: str) -> None:
        """Speak an honest refusal for a handoff this session cannot execute.

        A provider whose ``supports_direct_tools`` capability is False reaches
        actions ONLY through the handoff control event, so an unavailable
        executor used to end the whole call. Say what is missing and keep
        talking instead (AP-30): the user still has a working conversation,
        and the surface leaves PROCESSING either way.
        """
        from dodaios.voice.action_phrases import action_phrase  # noqa: PLC0415

        if not self._active_provider_supports_direct_tools():
            self._handoff_declines += 1
        _s.log.warning(
            "realtime[%s] provider handoff declined: %s",
            self.session_id,
            reason,
        )
        spoken = action_phrase("actions_unavailable", self._language)
        send_speech = getattr(self._session, "send_speech", None)
        if callable(send_speech):
            try:
                # Provider-voiced text must NOT estimate its playback horizon —
                # its real audio advances the echo guard on the way out.
                self._register_spoken_reference(spoken)
                # This refusal is OUR text, already scrubbed. The withhold that
                # the user's own speech edge armed applies to model output, not
                # to it — leaving it armed made _emit_audio drop the refusal
                # silently, so the user heard nothing at all.
                self._drop_provider_output_until_new_response = False
                self._drop_provider_output_until_user_turn = False
                await send_speech(spoken)
                if getattr(self._session, "direct_speech_is_authoritative", False):
                    # Trusted verbatim speech carries no model transcript for
                    # the scrub gate to vet; without this the refusal is
                    # dropped at the turn boundary and the user hears silence.
                    self._gate.trust_direct_speech(spoken)
                    for chunk in self._gate.release_available():
                        await self._emit_audio(chunk)
                # Both branches must leave the same state behind. Returning
                # here without a boundary left the turn open with _output_active
                # standing, which on a half-duplex surface is a permanently
                # deaf microphone.
                if not self._output_transcript:
                    self._output_transcript.append(spoken)
                await self._complete_surface_turn()
                return
            except Exception:  # noqa: BLE001 — the surface still speaks it
                _s.log.warning(
                    "realtime[%s] handoff refusal could not be voiced by the "
                    "provider; falling back to the surface",
                    self.session_id,
                    exc_info=True,
                )
        self._register_spoken_reference(spoken, estimate_playback=True)
        await self._send_json(self._surface_speech_message(spoken))
        await self._complete_surface_turn()

    async def _await_provider_response_boundary(
        self, turn_state: _DelegateTurnState
    ) -> None:
        """Let a speculative native response end (or cut it) before injecting."""
        if (
            bool(getattr(self._session, "creates_responses_automatically", False))
            and not turn_state.pending_tool_calls
            and not turn_state.provider_boundary_seen
        ):
            if self._drop_provider_output_until_new_response:
                # The competing native response was already retired when the
                # delegate took the turn; a full boundary wait here would only
                # add dead air before the trusted reply. Re-assert the
                # interrupt (idempotent) so the far end is cut no matter which
                # path armed the withhold, and inject immediately.
                try:
                    try:
                        await self._session.interrupt(
                            retire_input_entitlement=True
                        )
                    except TypeError:  # adapter predates the retire flag
                        await self._session.interrupt()
                except Exception:  # noqa: BLE001, S110 — best-effort boundary
                    pass
                return
            try:
                await asyncio.wait_for(
                    turn_state.provider_ready.wait(),
                    timeout=_s._DELEGATE_NATIVE_BOUNDARY_WAIT_S,
                )
            except TimeoutError:
                try:
                    await self._session.interrupt()
                except Exception:  # noqa: BLE001, S110 — best-effort boundary
                    pass

    def _delegate_bridge_must_stand_down(
        self, turn_id: str, turn_state: _DelegateTurnState
    ) -> bool:
        """True when the interim line would be stale, unsafe, or mistimed.

        The bridge exists only for the silent middle of a still-running
        deterministic action: once the result (or its delivery) exists, once a
        native function call owns the response lifecycle, or once the user is
        speaking again, injecting a bridge response could only race or
        contradict a more authoritative event.
        """
        return bool(
            turn_state.result_complete
            or turn_state.delivery_started
            or turn_state.bridge_delivery_started
            or turn_state.pending_tool_calls
            or self._ended
            or self._session is None
            or self._failed.is_set()
            or self._user_speech_active
            or not self._delegate_turn_is_active(turn_id, turn_state)
        )

    async def _run_delegate_bridge(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> None:
        """Speak the turn's first sign of life, then one honest progress line.

        Instant acknowledgment (2026-08-17): the delay comes from the
        instant-ack plan decided at dispatch — immediately for long work
        (research, screen, mission), after a short grace for actions and
        personal lookups so a fast result stays chatter-free — capped by the
        legacy ``_DELEGATE_BRIDGE_DELAY_S`` (which alone applies to
        unclassified turns). The line names the KIND of work from a closed
        pool, or for actions is a model-composed line naming the request's
        subject; its provider output is buffered and accepted only when the
        complete transcript is a closed-pool member or passes the structural
        contextual validator. A trusted result that is ready before the line
        was released preempts it; a line already playing finishes.

        When the work outlasts the first line by ``PROGRESS_AFTER_S`` the
        same machinery speaks ONE progress line grounded in the tool the
        delegate is actually running ("still searching" / "still on the
        screen"), or the generic pool when no tool is known. At most one.
        """
        try:
            capability_limited = not bool(
                getattr(self._provider, "supports_direct_tools", True)
            )
            bridge_delay_s = (
                _s._CAPABILITY_LIMITED_DELEGATE_BRIDGE_DELAY_S
                if capability_limited
                else _s._DELEGATE_BRIDGE_DELAY_S
            )
            plan = turn_state.ack_plan
            if plan is not None:
                planned_delay_s = 0.0 if plan.immediate else _s._INSTANT_ACK_GRACE_S
                bridge_delay_s = min(bridge_delay_s, planned_delay_s)
            try:
                await asyncio.wait_for(
                    turn_state.result_ready.wait(),
                    timeout=bridge_delay_s,
                )
            except TimeoutError:
                pass
            else:
                return  # the result beat the bridge — no interim line needed
            self._running_tool_name = ""
            await self._inject_delegate_bridge_line(
                turn_id,
                turn_state,
                plan=plan,
                progress=False,
                delay_s=bridge_delay_s,
            )
            if plan is None:
                # Unclassified turn: the legacy single late line, as before.
                return
            try:
                await asyncio.wait_for(
                    turn_state.result_ready.wait(),
                    timeout=_s.PROGRESS_AFTER_S,
                )
            except TimeoutError:
                # Expected: the result is still not in after PROGRESS_AFTER_S,
                # so fall through to the spoken progress line below.
                pass
            else:
                return
            if turn_state.bridge_delivery_started and not turn_state.provider_boundary_seen:
                # The first line's response never closed in 8 s: the provider
                # is stuck, not the action — a second order would only pile up.
                return
            # Re-arm the bridge slot for the progress line (the first line's
            # response is closed; its audio was released or dropped).
            turn_state.bridge_delivery_started = False
            await self._inject_delegate_bridge_line(
                turn_id,
                turn_state,
                plan=None,
                progress=True,
                delay_s=bridge_delay_s + _s.PROGRESS_AFTER_S,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the bridge is best-effort by design
            _s.log.debug(
                "realtime[%s] delegate bridge failed",
                self.session_id,
                exc_info=True,
            )

    async def _inject_delegate_bridge_line(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
        *,
        plan: InstantAckPlan | None,
        progress: bool,
        delay_s: float,
    ) -> None:
        """Order one bridge line from the live model (or the direct-speech channel).

        ``progress=False``: the instant ack for ``plan`` (class pool line, or a
        model-composed ACTION line under the structural validator).
        ``progress=True``: one honest progress line grounded in the running
        tool. Both stay muted until the transcript validates at the response
        boundary; a broken injection resets the bridge slot and stays silent.
        """
        if self._delegate_bridge_must_stand_down(turn_id, turn_state):
            return
        await self._await_provider_response_boundary(turn_state)
        if self._delegate_bridge_must_stand_down(turn_id, turn_state):
            return
        send_text = getattr(self._session, "send_text", None)
        send_speech = getattr(self._session, "send_speech", None)
        authoritative_speech = bool(
            callable(send_speech)
            and getattr(
                self._session,
                "direct_speech_is_authoritative",
                False,
            )
        )
        if not authoritative_speech and not callable(send_text):
            return
        contextual = bool(not progress and plan is not None and plan.contextual)
        # Opt-in: request-specific lines for the pooled classes too — the
        # live model composes, the same validator decides, the pool line is
        # the whitelist fallback (a pool transcript still passes).
        compose_pooled = bool(
            not progress
            and plan is not None
            and not plan.contextual
            and not authoritative_speech
            and self._instant_ack_compose_all()
        )
        activity = _s.ToolActivity.OTHER
        if progress:
            activity = _s.classify_tool_activity(self._running_tool_name)
            if activity is _s.ToolActivity.HANDOVER:
                # A background agent took over; its reply states the handover.
                return
            bridge_line = _s.pick_progress_text(activity, self._language)
            if not bridge_line:
                return
        elif contextual and authoritative_speech:
            # A verbatim direct-speech channel cannot compose; ask the
            # flash composer the Brain already carries (bounded, breaker
            # guarded). No composer or no valid line -> stay silent: a
            # stock line is exactly what an ACTION ack must not be, and
            # the result speaks for itself.
            composed = await _s.compose_contextual_ack(
                getattr(self._brain, "_readback_composer", None),
                utterance=turn_state.user_text,
                language=self._language,
                agent_brand=self._agent_brand(),
            )
            if self._delegate_bridge_must_stand_down(turn_id, turn_state):
                return
            if not composed:
                _s.log.debug(
                    "realtime[%s] instant ack skipped: no valid contextual "
                    "action line for a verbatim-speech transport",
                    self.session_id,
                )
                return
            bridge_line = composed
        elif contextual:
            bridge_line = ""
        elif plan is not None:
            bridge_line = _s.pick_instant_ack_text(
                plan.work_class,
                self._language,
                agent_brand=self._agent_brand(),
            )
        else:
            bridge_line = _s._pick_delegate_bridge_text(self._language)
        turn_state.bridge_delivery_started = True
        turn_state.bridge_preempted = False
        turn_state.bridge_direct_speech = False
        turn_state.bridge_direct_audio_emitted = False
        turn_state.bridge_contextual = contextual or compose_pooled
        turn_state.bridge_expected_text = bridge_line
        turn_state.bridge_transcript_parts.clear()
        turn_state.bridge_audio_chunks.clear()
        # The bridge renderer starts a distinct provider response. The
        # trusted result must wait for THIS boundary, not one observed
        # before the bridge began.
        turn_state.provider_boundary_seen = False
        turn_state.provider_ready.clear()
        drop_before_bridge = self._drop_provider_output_until_new_response
        self._drop_provider_output_until_new_response = False
        try:
            if authoritative_speech:
                turn_state.bridge_direct_speech = True
                self._register_spoken_reference(
                    turn_state.bridge_expected_text,
                    slot=f"bridge:{turn_id}",
                )
                await send_speech(turn_state.bridge_expected_text)
            elif contextual or compose_pooled:
                await send_text(
                    _s._contextual_bridge_prompt(
                        language=self._language,
                        utterance=turn_state.user_text,
                    )
                )
            else:
                await send_text(
                    _s._delegate_bridge_prompt(
                        language=self._language,
                        exact_text=turn_state.bridge_expected_text,
                    )
                )
        except Exception:  # noqa: BLE001 — a broken bridge must not hurt the action
            turn_state.bridge_delivery_started = False
            self._drop_provider_output_until_new_response = drop_before_bridge
            _s.log.debug(
                "realtime[%s] delegate bridge injection failed",
                self.session_id,
                exc_info=True,
            )
            return
        kind = (
            f"progress:{activity.value}"
            if progress
            else (
                "contextual action"
                if contextual
                else (plan.work_class.value if plan is not None else "unclassified")
            )
        )
        self._mark_latency_named(
            "REALTIME_DELEGATE_BRIDGE_REQUESTED",
            detail=(
                f"kind={kind};delay_s={delay_s:.2f};"
                f"contextual={contextual or compose_pooled}"
            ),
        )
        _s.log.info(
            "realtime[%s] delegate bridge: %s line requested %.2f s after "
            "dispatch while the action is still running",
            self.session_id,
            kind,
            delay_s,
        )

    async def _preempt_delegate_bridge(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> None:
        """Cancel a realtime-only interim response once the real result exists."""
        if (
            not turn_state.bridge_delivery_started
            or turn_state.delivery_started
            or turn_state.provider_boundary_seen
            or not self._delegate_turn_is_active(turn_id, turn_state)
        ):
            return
        turn_state.bridge_preempted = True
        turn_state.bridge_audio_chunks.clear()
        _s.log.info(
            "realtime[%s] preempting delegate bridge for ready trusted result",
            self.session_id,
        )
        try:
            await self._session.interrupt()
        except Exception:  # noqa: BLE001, S110 — boundary wait retains its fallback
            pass

    async def _await_stable_input_boundary(
        self, turn_state: _DelegateTurnState
    ) -> None:
        """Delay a deterministic dispatch until the utterance is provably over.

        The provider's own boundary (its held turn_complete, native function
        call, or the dispatching path marking the input final) is the
        strongest end-of-utterance evidence. A provider that stays completely
        silent must not veto the turn, though: after a full wait window in
        which the accumulated input transcript did not grow, the utterance is
        final by local evidence and the dispatch proceeds (live forensic
        2026-07-16 10:26 — Gemini produced neither a response nor a boundary
        for a complete question, and the old veto answered it with the canned
        generic failure phrase instead of dispatching the brain). A
        transcript still growing re-arms the window: the user is audibly
        mid-utterance, and dispatching would act on a partial request.
        """
        stability_s = _s._DELEGATE_INPUT_BOUNDARY_WAIT_S
        poll_s = max(min(_s._DELEGATE_INPUT_BOUNDARY_POLL_S, stability_s / 2), 0.01)
        started = time.monotonic()
        deadline = started + stability_s * _s._DELEGATE_INPUT_BOUNDARY_MAX_ROUNDS
        # The microphone outranks every provider boundary while it still
        # carries the user's voice. Its authority is bounded by a ROLLING
        # window that every new word re-arms, never by a fixed budget from the
        # provider's commit: the budget shape is what truncated a long order
        # at its own ceiling (_MIC_HOLD_STALE_TRANSCRIPT_S).
        mic_deadline = started + _s._MIC_HOLD_STALE_TRANSCRIPT_S
        hard_deadline = started + _s._MIC_HOLD_ABSOLUTE_CAP_S
        stable_since = started
        settle_deadline = 0.0
        last_transcript = self._last_user_text
        mic_holding = False
        mic_held_ever = False
        while True:
            try:
                await asyncio.wait_for(
                    turn_state.input_boundary_ready.wait(),
                    timeout=poll_s,
                )
                if not (
                    self._user_is_speaking() and time.monotonic() < mic_deadline
                ):
                    return
            except TimeoutError:
                pass
            now = time.monotonic()
            transcript_grew = self._last_user_text != last_transcript
            if transcript_grew:
                last_transcript = self._last_user_text
                # Words are the one thing a stuck floor cannot produce, so a
                # growing transcript renews the microphone's authority over
                # the provider's boundary for another full window.
                mic_deadline = now + _s._MIC_HOLD_STALE_TRANSCRIPT_S
            if self._user_is_speaking() and now < mic_deadline and now < hard_deadline:
                # Whatever the provider committed, the user is mid-sentence.
                # Re-arm the stability window: the words already accepted are
                # a fragment, and the later finals still to arrive grow
                # ``turn_state.user_text`` into the whole request.
                if not mic_holding:
                    mic_holding = True
                    mic_held_ever = True
                    _s.log.info(
                        "realtime[%s] deterministic delegate: holding the "
                        "dispatch — the microphone still carries the user's "
                        "voice after the provider closed its input turn",
                        self.session_id,
                    )
                stable_since = now
            else:
                if mic_holding:
                    mic_holding = False
                    settle_deadline = now + _s._UTTERANCE_TAIL_SETTLE_S
                    if self._user_is_speaking():
                        # Still loud, but no new words for a full window: this
                        # is a stuck floor, not a talking user. Reporting it as
                        # "the user stopped" is what hid the truncation for a
                        # whole day of live calls.
                        _s.log.info(
                            "realtime[%s] deterministic delegate: the "
                            "microphone stayed loud for %.1fs without a single "
                            "new word; treating the floor as stuck and "
                            "settling for the tail transcript",
                            self.session_id,
                            _s._MIC_HOLD_STALE_TRANSCRIPT_S,
                        )
                    else:
                        _s.log.info(
                            "realtime[%s] deterministic delegate: user stopped "
                            "speaking after a %.2fs hold; settling for the tail "
                            "transcript",
                            self.session_id,
                            now - started,
                        )
                if transcript_grew:
                    stable_since = now
                elif (
                    turn_state.input_final and not mic_held_ever
                ) or now - stable_since >= stability_s:
                    # ``input_final`` is boundary evidence by construction (the
                    # provider already responded to this input), so it needs no
                    # further stability margin — only the poll granularity.
                    # It is NOT trusted once the microphone has contradicted
                    # it: that finality is exactly what was wrong.
                    _s.log.info(
                        "realtime[%s] deterministic delegate: provider input "
                        "boundary missing after %.2fs of stable local "
                        "transcript; dispatching",
                        self.session_id,
                        now - stable_since,
                    )
                    return
                elif mic_held_ever and now >= settle_deadline:
                    _s.log.info(
                        "realtime[%s] deterministic delegate: tail transcript "
                        "never arrived within %.1fs; dispatching the %d words "
                        "the utterance has",
                        self.session_id,
                        _s._UTTERANCE_TAIL_SETTLE_S,
                        len(str(self._last_user_text or "").split()),
                    )
                    return
            if now >= deadline and not mic_holding:
                # The provider-silence cap answers "the provider said nothing".
                # It must never fire while the MICROPHONE is actively holding
                # the floor — that is the case this function exists for, and
                # letting it through here re-truncated a long order at 9 s.
                _s.log.warning(
                    "realtime[%s] deterministic delegate: input transcript "
                    "kept growing through the %.0fs wait cap; dispatching "
                    "on the newest snapshot",
                    self.session_id,
                    stability_s * _s._DELEGATE_INPUT_BOUNDARY_MAX_ROUNDS,
                )
                return
            if now >= hard_deadline:
                _s.log.warning(
                    "realtime[%s] deterministic delegate: the microphone held "
                    "the floor for the full %.0fs ceiling; dispatching the %d "
                    "words the utterance has",
                    self.session_id,
                    _s._MIC_HOLD_ABSOLUTE_CAP_S,
                    len(str(self._last_user_text or "").split()),
                )
                return

    async def _speak_public_fact_ack(
        self,
        query: str,
        *,
        language: str,
    ) -> None:
        """Give immediate deterministic feedback before the bounded lookup."""
        try:
            from dodaios.brain.ack_generator import generate_ack

            spoken = generate_ack(
                "search_web",
                {"query": query},
                language=language,
            )
        except Exception:  # noqa: BLE001 - the search itself still proceeds
            spoken = None
        if not spoken:
            return
        try:
            await self._send_json(
                self._surface_speech_message(spoken, language=language)
            )
            await self._publish_delegate_bridge_spoken(spoken)
        except Exception:  # noqa: BLE001 - feedback is best-effort, grounding is not
            _s.log.debug(
                "realtime[%s] public-fact acknowledgement failed",
                self.session_id,
                exc_info=True,
            )

    @staticmethod
    def _grounding_output_has_evidence(output: Any) -> bool:
        """Accept only a non-empty public-search result set as evidence."""
        if not isinstance(output, dict):
            return False
        results = output.get("results")
        return bool(
            str(output.get("status", "ok") or "").strip().lower() == "ok"
            and isinstance(results, list)
            and any(isinstance(item, dict) and item for item in results)
        )

    async def _ground_public_fact(
        self,
        query: str,
        *,
        timeout_s: float,
        language: str,
        speak_ack: bool = True,
    ) -> tuple[str, bool]:
        """Execute exactly one bounded search, then synthesize without tools.

        ``speak_ack=False`` when the instant-ack bridge already owns the
        turn's first sign of life (one voice per call): the legacy surface-TTS
        line read the whole question back in a second voice.
        """
        uncertainty = _s._PUBLIC_FACT_UNCERTAINTY.get(
            language,
            _s._PUBLIC_FACT_UNCERTAINTY["en"],
        )
        if speak_ack:
            await self._speak_public_fact_ack(query, language=language)
        try:
            from dodaios.core import runtime_refs
            from dodaios.core.protocols import SupervisorToolRequest

            gateway = runtime_refs.get_supervisor_tool_gateway()
            descriptor_names = {
                str(item.name)
                for item in (gateway.catalog() if gateway is not None else ())
            }
            if gateway is None or "search_web" not in descriptor_names:
                self._public_fact_grounding_failures += 1
                return uncertainty, False
            self._public_fact_grounding_attempts += 1
            result = await asyncio.wait_for(
                gateway.execute(
                    "search_web",
                    {"query": query, "max_results": 5},
                    SupervisorToolRequest(
                        trace_id=self._turn_trace_id or uuid4(),
                        origin="realtime_grounding",
                        user_utterance=query,
                        rationale=(
                            "The active realtime model requires public-fact "
                            "grounding before answering."
                        ),
                        config_snapshot={
                            "output_language": language,
                            "voice_confirm": True,
                        },
                    ),
                ),
                timeout=max(0.05, float(timeout_s or 2.5)),
            )
        except TimeoutError:
            # Tracked via the failure counter, not logged per-call — a slow
            # grounding search is an expected outcome, not a bug to chase.
            self._public_fact_grounding_failures += 1
            return uncertainty, False
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - honest degradation, never native guess
            _s.log.warning(
                "realtime[%s] public-fact grounding failed safely",
                self.session_id,
                exc_info=True,
            )
            self._public_fact_grounding_failures += 1
            return uncertainty, False

        output = getattr(result, "output", None)
        if not bool(getattr(result, "success", False)) or not (
            self._grounding_output_has_evidence(output)
        ):
            self._public_fact_grounding_failures += 1
            return uncertainty, False

        run_task = getattr(self._brain, "run_task", None)
        if not callable(run_task):
            self._public_fact_grounding_failures += 1
            return uncertainty, False
        evidence = json.dumps(output, ensure_ascii=False, default=str)[:8_000]
        language_name = _s._LANGUAGE_NAMES.get(
            language,
            "the resolved conversation language",
        )
        prompt = (
            "Answer the user's question using only the supplied public-search "
            "evidence. Do not call tools and do not add facts absent from the "
            f"evidence. Reply concisely in {language_name}. If the evidence "
            "does not answer the question, say that honestly.\n\n"
            f"User question: {query}\n\nEvidence:\n{evidence}"
        )
        from dodaios.core.protocols import started_by_user

        try:
            # The person asked this question in a live call: it is their turn,
            # not unattended work, so it keeps the chain an asked turn runs on.
            with started_by_user():
                reply = str(
                    await asyncio.wait_for(
                        run_task(
                            prompt=prompt,
                            allowed_tools=(),
                            model_tier="fast",
                            trace_id=self._turn_trace_id,
                        ),
                        timeout=_s._DELEGATE_TIMEOUT_S,
                    )
                    or ""
                ).strip()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - evidence exists but synthesis did not
            _s.log.warning(
                "realtime[%s] grounded public-fact synthesis failed",
                self.session_id,
                exc_info=True,
            )
            self._public_fact_grounding_failures += 1
            return uncertainty, False
        verdict = _s.validate_output_language(
            reply,
            resolved_language=language,
        )
        if not reply or verdict.should_block:
            if verdict.should_block:
                self._output_language_mismatches += 1
                self._output_language_failures += 1
            self._public_fact_grounding_failures += 1
            return uncertainty, False
        self._public_fact_grounding_successes += 1
        return reply, True

    async def _run_deterministic_delegate(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> None:
        turn_language = str(turn_state.language or self._language)
        # Which known cause this turn failed for; drives the spoken line below.
        failure_key = "action_failed_generic"
        try:
            if bool(
                getattr(self._session, "creates_responses_automatically", False)
            ):
                # This transport is already answering the SAME utterance on its
                # own VAD, and it has no server-side response cancel. Retire
                # that competing native answer now — the adapter drops its
                # remaining frames — because merely withholding it lets it
                # resume MID-SENTENCE the moment the trusted delivery clears
                # the withhold (live 2026-08-04: ". It's concrete, not
                # fluffy…" played instead of the computed weather answer).
                self._drop_provider_output_until_new_response = True
                try:
                    try:
                        await self._session.interrupt(
                            retire_input_entitlement=True
                        )
                    except TypeError:  # adapter predates the retire flag
                        await self._session.interrupt()
                except Exception:  # noqa: BLE001, S110 — best-effort retire
                    pass
            if turn_state.wait_for_provider_boundary or bool(
                getattr(
                    self._session,
                    "creates_responses_automatically",
                    False,
                )
            ):
                await self._await_stable_input_boundary(turn_state)
            else:
                # A manual-response provider may already have queued a native
                # function call or cancelled output behind the final input
                # event. Let the receive pump classify that evidence before
                # injecting the trusted result response.
                await asyncio.sleep(0)
            if not self._delegate_turn_is_active(turn_id, turn_state):
                return
            user_text = turn_state.user_text
            if turn_state.requires_public_fact_grounding:
                reply, succeeded = await self._ground_public_fact(
                    user_text,
                    timeout_s=turn_state.public_fact_grounding_timeout_s,
                    language=turn_language,
                    speak_ack=turn_state.ack_plan is None,
                )
                turn_state.last_reply = reply
                result = {
                    "success": succeeded,
                    "spoken_reply": reply,
                }
                if not succeeded:
                    result["error"] = "Public fact grounding was unavailable."
            else:
                reply = (
                    await asyncio.wait_for(
                        self._dispatch_brain_turn(
                            user_text,
                            output_language=turn_language,
                        ),
                        timeout=_s._DELEGATE_TIMEOUT_S,
                    )
                    or ""
                ).strip()
                brain_chain_failed = bool(
                    getattr(self._brain, "_last_turn_all_failed", False)
                )
                if reply and not brain_chain_failed:
                    turn_state.last_reply = reply
                    result = {
                        "success": True,
                        "spoken_reply": reply,
                    }
                    succeeded = True
                else:
                    failure_key = (
                        "delegate_no_brain"
                        if brain_chain_failed
                        else "delegate_no_result"
                    )
                    result = {
                        "success": False,
                        "error": (
                            "No configured Tool Model completed the delegated turn."
                            if brain_chain_failed
                            else "The delegated action returned no grounded result."
                        ),
                    }
                    succeeded = False
        except TimeoutError:
            failure_key = "action_timeout"
            result = {
                "success": False,
                "error": "The delegated action did not finish in time.",
            }
            succeeded = False
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — deterministic delegation degrades honestly
            _s.log.warning(
                "realtime[%s] deterministic delegate failed",
                self.session_id,
                exc_info=True,
            )
            await self._publish_error(
                "RealtimeDelegateError",
                "Deterministic delegated brain turn failed",
                recoverable=True,
            )
            failure_key = "delegate_failed_internal"
            result = {
                "success": False,
                "error": "The delegated action failed safely.",
            }
            succeeded = False

        if not succeeded and not turn_state.requires_public_fact_grounding:
            # The internal ``result["error"]`` is engineering vocabulary, so the
            # KNOWN cause is spoken from its own localized phrase instead of
            # being dropped for the stock line.
            turn_state.last_reply = await self._failure_line(
                None,
                situation=_s._DELEGATE_FAILURE_SITUATIONS[failure_key],
                generic_key=failure_key,
                language=turn_language,
            )
            result["spoken_reply"] = turn_state.last_reply
        turn_state.result_complete = True
        turn_state.result_ready.set()
        turn_state.result_success = succeeded
        turn_state.result_payload = result
        if self._turn_id == turn_id:
            self._mark_latency_named(
                "REALTIME_DELEGATE_COMPLETED",
                detail=f"kind=deterministic;success={succeeded}",
            )
        if self._delegate_turn_is_active(turn_id, turn_state) and succeeded:
            self._executed_tool_names.add(str(_s._DELEGATE_DECLARATION["name"]))
        if self._ended or self._session is None:
            await self._deliver_detached_delegate_result(
                turn_id,
                turn_state,
            )
            return
        if self._suppress_repeated_outage_notice(turn_state):
            if not bool(
                getattr(
                    self._session, "creates_responses_automatically", False
                )
            ):
                # No response was requested for this turn and none will be:
                # close the turn locally so the surface leaves PROCESSING
                # (same local-boundary pattern as the held-turn_complete and
                # rebuild paths).
                self._clear_deferred_interruption()
                await self._send_json({"type": "turn_complete"})
                await self._publish_turn_completed()
            return
        if not self._delegate_turn_is_active(turn_id, turn_state):
            self._queue_late_delegate_result(turn_state)
            return

        await self._preempt_delegate_bridge(turn_id, turn_state)
        await self._await_provider_response_boundary(turn_state)

        if not self._delegate_turn_is_active(turn_id, turn_state):
            self._queue_late_delegate_result(turn_state)
            return
        turn_state.delivery_started = True
        trusted_reply = self._scrubbed_trusted_reply(turn_state)
        if not trusted_reply:
            if succeeded:
                from dodaios.voice.action_phrases import action_phrase

                trusted_reply = action_phrase("cu_done", turn_language)
            else:
                # Name the KNOWN cause instead of the stock line; the phrase is
                # curated, so it needs no second scrub pass (ADR-0010).
                trusted_reply = await self._failure_line(
                    None,
                    situation=_s._DELEGATE_FAILURE_SITUATIONS[failure_key],
                    generic_key=failure_key,
                    language=turn_language,
                )
        # From this point onward every speech and persistence fallback must use
        # the regex-scrubbed value (ADR-0010). The raw Brain answer must never
        # reach appendSpeech, which synthesizes before our audio gate can help.
        turn_state.last_reply = trusted_reply
        # Belt-and-braces echo reference: the exact reply text, independent
        # of the provider's (possibly lagging/garbled) readback
        # transcription (BUG-089).
        self._register_spoken_reference(trusted_reply)
        drop_before_delivery = self._drop_provider_output_until_new_response
        self._drop_provider_output_until_new_response = False
        try:
            if turn_state.provider_stream_ended:
                await self._send_delegate_surface_fallback(
                    turn_state,
                    trusted_reply,
                )
                return
            if turn_state.pending_tool_calls and not self._session_takes_tool_results():
                # Should be unreachable (a transport with no native tools can
                # never accumulate calls), but silence here would strand the
                # answer entirely. Drop the calls loudly and speak the result.
                _s.log.warning(
                    "realtime[%s] %d native tool result(s) cannot be delivered: "
                    "this transport has no function-call wire — speaking the "
                    "result instead",
                    self.session_id,
                    len(turn_state.pending_tool_calls),
                )
                turn_state.pending_tool_calls.clear()
            if turn_state.pending_tool_calls:
                delivery_wire = "tool result"
                for call_id, wire_name in tuple(turn_state.pending_tool_calls):
                    await self._session.send_tool_result(
                        call_id,
                        wire_name,
                        result,
                    )
                turn_state.pending_tool_calls.clear()
            else:
                send_speech = getattr(self._session, "send_speech", None)
                if callable(send_speech):
                    delivery_wire = "direct speech"
                    await send_speech(trusted_reply)
                    if getattr(
                        self._session, "direct_speech_is_authoritative", False
                    ):
                        # This audio renders text Jarvis already scrubbed, so
                        # it carries no model transcript for the gate to vet.
                        # Without this the whole answer is dropped at the turn
                        # boundary as "output transcript missing" — the action
                        # ran and the user heard nothing.
                        self._gate.trust_direct_speech(trusted_reply)
                        for chunk in self._gate.release_available():
                            await self._emit_audio(chunk)
                else:
                    delivery_wire = "text"
                    await self._session.send_text(
                        _s._delegate_result_prompt(
                            trusted_reply,
                            language=turn_language,
                            success=succeeded,
                            already_said=turn_state.bridge_spoken_text,
                        )
                    )
        except Exception:  # noqa: BLE001 — preserve an honest surface fallback
            turn_state.delivery_started = False
            self._drop_provider_output_until_new_response = drop_before_delivery
            _s.log.warning(
                "realtime[%s] trusted delegate result injection failed",
                self.session_id,
                exc_info=True,
            )
            await self._send_delegate_surface_fallback(
                turn_state,
                turn_state.last_reply,
            )
            return
        turn_state.delivered_at = time.monotonic()
        _s.log.info(
            "realtime[%s] deterministic delegate result delivered via %s "
            "(%d chars) — awaiting the provider's readback",
            self.session_id,
            delivery_wire,
            len(trusted_reply),
        )
        await self._verify_delegate_readback(turn_id, turn_state)

    async def _verify_delegate_readback(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> None:
        """Speak a delivered trusted reply locally when the provider stays mute.

        Delivery does not force a rendering: Gemini's realtime text stream
        carries no turn-end signal, so an injected result prompt may never
        start a response generation, and a transport that died mid-turn
        renders nothing either (live forensic 2026-07-16 10:26: the delivered
        reply was recorded in the transcript but never heard). When no
        readback becomes audible inside the wait window, the surface TTS
        speaks the trusted reply itself; ``surface_fallback_spoken`` then
        withholds any late provider rendering so the user never hears the
        answer twice.
        """
        turn_state.readback_verification_active = True
        # BUG-086 escalation REVERTED (maintainer live verdict 2026-07-21):
        # claiming every delegate reply for the same-family surface TTS made
        # EVERY delegated turn speak in an audibly different voice — the
        # flash-TTS rendering of the pinned voice does not sound like the
        # live model's native rendering of that same voice, so the "fix"
        # was a deterministic voice flip on every tool-model turn, worse
        # than the occasional native drift it prevented. The native realtime
        # voice is the session's ONE voice: the provider renders the
        # delegate reply natively, and the surface TTS speaks only when the
        # provider stays mute past the wait window. Do not re-add an
        # immediate surface claim keyed on a provider capability flag.
        deadline = time.monotonic() + self._delegate_readback_budget_s()
        while True:
            if (
                self._ended
                or self._session is None
                or self._user_speech_active
                or turn_state.surface_fallback_spoken
                or not self._delegate_turn_is_active(turn_id, turn_state)
            ):
                return
            if self._output_active or self._output_samples_sent > 0:
                return
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(_s._DELEGATE_READBACK_POLL_S)
        reply = self._scrubbed_trusted_reply(turn_state)
        # One reply, one voice: the turn-complete no-audio fallback may have
        # spoken it already through the same surface TTS, which never touches
        # the realtime sample counters this loop watches (live forensic
        # 2026-07-16 11:43: both nets fired and the answer was heard twice —
        # then a third time when the provider rendered it late).
        if not reply or turn_state.surface_fallback_spoken:
            return
        _s.log.warning(
            "realtime[%s] provider rendered no readback for a delivered "
            "delegate result within %.1fs; speaking it through the "
            "surface TTS fallback",
            self.session_id,
            self._delegate_readback_budget_s(),
        )
        await self._send_delegate_surface_fallback(turn_state, reply)

    def _delegate_readback_budget_s(self) -> float:
        """How long a delivered delegate result may wait for provider audio.

        The 2.5 s floor was measured against hosted providers that start
        readback audio well under one second. A SELF-HOSTED server renders
        the readback through its own LLM + TTS (4-8 s live on the dev box),
        so 2.5 s guaranteed the fallback fired first — and for a card with
        no realtime-scoped surface TTS that fallback is text-only, which
        then WITHHELD the real audio answer arriving seconds later: the
        user heard nothing at all (live 2026-08-08 15:24). A declared
        capability, never a provider-name check (AP-21).
        """
        declared = float(
            getattr(self._provider, "readback_render_budget_s", 0.0) or 0.0
        )
        return max(_s._DELEGATE_READBACK_WAIT_S, declared)

    def _start_delegate(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> None:
        """Start the single Brain dispatch owned by one realtime turn."""
        if not turn_state.delivery_id:
            turn_state.delivery_id = f"{self.session_id}:{turn_id}"
        if not turn_state.language:
            turn_state.language = self._language
        if turn_state.dispatch_started or turn_state.result_complete:
            return
        turn_state.dispatch_started = True
        self._mark_latency_named(
            "REALTIME_DELEGATE_STARTED",
            detail="kind=provider_requested",
        )
        _s.log.info(
            "realtime[%s] delegate call: dispatching user turn to the router brain",
            self.session_id,
        )
        task = asyncio.create_task(
            self._run_delegate(turn_id, turn_state),
            name=f"rt-delegate-{self.session_id}",
        )
        self._track_delegate_task(turn_id, task, turn_state)

    async def _run_delegate(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> None:
        turn_language = str(turn_state.language or self._language)
        succeeded = False
        # Which known cause this turn failed for; drives the spoken line below.
        failure_key = "action_failed_generic"
        # Before the brain answers, not after: ``note_skill_trigger`` is read by
        # the generate() call below, so a late hand-off is the same as none.
        self._note_skill_for_delegate(turn_state.user_text)
        try:
            from dodaios.core.voice_tool_context import voice_tool_scope

            with voice_tool_scope(self.session_id, request=turn_state.user_text):
                reply = (
                    await asyncio.wait_for(
                        self._dispatch_brain_turn(
                            turn_state.user_text,
                            output_language=turn_language,
                        ),
                        timeout=_s._DELEGATE_TIMEOUT_S,
                    )
                    or ""
                ).strip()
            brain_chain_failed = bool(
                getattr(self._brain, "_last_turn_all_failed", False)
            )
            if reply and not brain_chain_failed:
                turn_state.last_reply = reply
                result: dict[str, Any] = {"success": True, "spoken_reply": reply}
                succeeded = True
            else:
                failure_key = (
                    "delegate_no_brain"
                    if brain_chain_failed
                    else "delegate_no_result"
                )
                result = {
                    "success": False,
                    "error": (
                        "No configured Tool Model completed the delegated turn."
                        if brain_chain_failed
                        else "The delegated action returned no grounded result."
                    ),
                }
            if self._delegate_turns.get(turn_id) is turn_state:
                if succeeded:
                    self._executed_tool_names.add(
                        str(_s._DELEGATE_DECLARATION["name"])
                    )
        except TimeoutError:
            failure_key = "action_timeout"
            result = {
                "success": False,
                "error": (
                    "The action did not finish in time. Tell the user it may "
                    "still be running and offer to check later."
                ),
            }
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a failed delegation must not kill audio
            _s.log.warning(
                "realtime[%s] delegate turn failed", self.session_id, exc_info=True
            )
            await self._publish_error(
                "RealtimeDelegateError", "Delegated brain turn failed", recoverable=True
            )
            failure_key = "delegate_failed_internal"
            result = {
                "success": False,
                "error": "The action failed safely and was not completed.",
            }
        if not succeeded:
            # The internal ``result["error"]`` is engineering vocabulary, so the
            # KNOWN cause is spoken from its own localized phrase instead of
            # being dropped for the stock line.
            turn_state.last_reply = await self._failure_line(
                None,
                situation=_s._DELEGATE_FAILURE_SITUATIONS[failure_key],
                generic_key=failure_key,
                language=turn_language,
            )
            result["spoken_reply"] = turn_state.last_reply
        turn_state.result_complete = True
        turn_state.result_ready.set()
        turn_state.result_success = succeeded
        turn_state.result_payload = result
        if self._turn_id == turn_id:
            self._mark_latency_named(
                "REALTIME_DELEGATE_COMPLETED",
                detail=f"kind=provider_requested;success={succeeded}",
            )
        if self._ended or self._session is None:
            await self._deliver_detached_delegate_result(
                turn_id,
                turn_state,
            )
            return
        if not self._delegate_turn_is_active(turn_id, turn_state):
            # The provider's function call belongs to a response that no longer
            # exists, so the result is spoken as a follow-up instead of answering
            # a dead call id.
            self._queue_late_delegate_result(turn_state)
            return
        try:
            turn_state.delivery_started = True
            # Belt-and-braces echo reference, same rationale as the
            # deterministic delivery path (BUG-089).
            self._register_spoken_reference(str(turn_state.last_reply or ""))
            drop_before_delivery = self._drop_provider_output_until_new_response
            self._drop_provider_output_until_new_response = False
            for call_id, wire_name in tuple(turn_state.pending_tool_calls):
                await self._session.send_tool_result(call_id, wire_name, result)
            turn_state.pending_tool_calls.clear()
        except Exception:  # noqa: BLE001 — late result on a torn-down wire
            turn_state.delivery_started = False
            self._drop_provider_output_until_new_response = drop_before_delivery
            _s.log.debug(
                "realtime[%s] delegate result send failed",
                self.session_id,
                exc_info=True,
            )
            return
        turn_state.delivered_at = time.monotonic()
        _s.log.info(
            "realtime[%s] delegate result delivered via tool result "
            "(%d chars) — awaiting the provider's readback",
            self.session_id,
            len(str(turn_state.last_reply or "")),
        )
        await self._verify_delegate_readback(turn_id, turn_state)

    async def _dispatch_brain_turn(
        self,
        text: str,
        *,
        output_language: str | None = None,
    ) -> str:
        # allow_voice_confirm=True is load-bearing: without it an ask-tier
        # tool blocks on a UI approval no voice user can give (the classic
        # pipeline passes the same flag). prefer_tool_model routes the
        # delegated turn onto the Tool-Model pick. Current managers suppress
        # their internal tool-result event so the realtime session can publish
        # the one response that was actually spoken.
        generate = getattr(self._brain, "generate", None)
        if callable(generate):
            turn_language = str(output_language or self._language)
            desired_kwargs: dict[str, Any] = {
                "allow_voice_confirm": True,
                "prefer_tool_model": True,
                # The classic pipeline owns its grounded tool acknowledgement.
                # A live realtime turn has its own late, preemptible bridge; a
                # second manager-level ack only creates duplicate UI/status
                # events and is dropped by the realtime voice owner anyway.
                "emit_tool_ack": False,
                "publish_response": False,
                "use_history": False,
                "history_override": tuple(self._delegate_history),
                # This session already resolved the turn's output language
                # (self._language drives our own model reply and the recorded
                # jarvis_lang). Hand that decision to the delegate so a
                # jarvis_action turn cannot re-derive a different language from a
                # code-switched transcript and answer in the wrong one (live
                # 2026-07-23: an English conversation whose memory-save turns
                # were spoken in German). Unsupported by older managers -> the
                # signature filter below simply drops it.
                "force_output_language": turn_language,
            }
            try:
                signature = inspect.signature(generate)
            except (TypeError, ValueError):
                # Opaque callables cannot be probed safely: a TypeError may
                # occur after a tool side effect. Invoke once with the oldest
                # common contract instead of retrying the turn.
                supported_kwargs: dict[str, Any] = {}
            else:
                parameters = signature.parameters.values()
                accepts_arbitrary_kwargs = any(
                    parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in parameters
                )
                keyword_names = {
                    parameter.name
                    for parameter in parameters
                    if parameter.kind
                    in {
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        inspect.Parameter.KEYWORD_ONLY,
                    }
                }
                supported_kwargs = (
                    desired_kwargs
                    if accepts_arbitrary_kwargs
                    else {
                        name: value
                        for name, value in desired_kwargs.items()
                        if name in keyword_names
                    }
                )
            return str(await generate(text, **supported_kwargs) or "")
        return str(await self._brain(text) or "")
