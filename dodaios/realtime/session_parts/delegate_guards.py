"""Withhold rules, stale-generation guards and the detached delegate tasks."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session import _DelegateTurnState
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _DelegateGuardsMixin(_HostBase):
    """Withhold rules, stale-generation guards and the detached delegate tasks."""

    def _answers_open_delegate_question(self) -> bool:
        """True when a short reply answers the last delegated clarify question.

        A delegated Brain turn that ended in a question owns the next short
        answer: "the readme one" carries no planner-visible category, and
        relying on the provider to call ``jarvis_action`` with it would make
        prompt compliance the correctness boundary again. A long follow-up is
        treated as a topic change and stays native.
        """
        if not self._delegate_reply_awaits_answer:
            return False
        return (
            len(self._last_user_text.split()) <= _s._DELEGATE_ANSWER_MAX_TOKENS
        )

    def _brain_awaits_voice_confirm(self) -> bool:
        """True while the classic brain holds a two-turn ask-tier confirmation.

        The pending yes/no answer must reach the brain's confirmation resume
        deterministically: a bare answer ("yes", "no") never matches the
        planner's action vocabulary, so without this probe the confirmed
        ask-tier action would depend on the provider voluntarily calling
        ``jarvis_action`` — prompt compliance is not a correctness boundary
        (BUG-047 class rule).
        """
        probe = getattr(self._brain, "has_pending_voice_confirm", None)
        if not callable(probe):
            return False
        try:
            return bool(probe())
        except Exception:  # noqa: BLE001 — a probe failure must not stall the turn
            return False

    def _delegate_delivery_started(self) -> bool:
        state = self._delegate_turns.get(self._turn_id)
        return bool(
            state is not None
            and state.result_complete
            and state.delivery_started
        )

    def _must_withhold_delegate_output(self) -> bool:
        if not self._delegate_required_for_turn:
            return False
        if self._delegate_delivery_started():
            return False
        # BUG-051: the bridge line is the one sanctioned response inside the
        # withheld window — its (instruction-bounded) output must be audible,
        # or the dead air it exists to cover would swallow it too.
        state = self._delegate_turns.get(self._turn_id)
        return not (state is not None and state.bridge_delivery_started)

    def _delegate_surface_fallback_spoken(self) -> bool:
        """True while a non-provider channel owns this turn's delivery."""
        state = self._delegate_turns.get(self._turn_id)
        if state is None:
            return False
        status = self._delegate_delivery_status.get(state.delivery_id, "")
        return bool(
            state.surface_fallback_spoken
            or status in {"surface_pending", "detached_pending"}
            or (
                state.delivery_completed
                and state.delivery_channel in {"surface", "detached"}
            )
        )

    def _arm_stale_readback_guard(self, reply: str) -> None:
        """Remember one surface-delivered delegate reply for repeat detection.

        Armed only on the surface-TTS fallback paths: those are exactly the
        turns whose injected rendering order the provider never honored, so
        the order — with the full reply text — is still live in its context.
        Short texts never arm (canned phrases are too generic to match on).
        """
        normalized = _s._normalize_for_repeat_match(reply)
        if len(normalized) < _s._STALE_READBACK_MIN_MATCH_CHARS:
            return
        if normalized in self._stale_readback_refs:
            return
        self._stale_readback_refs.append(normalized)
        del self._stale_readback_refs[:-_s._STALE_READBACK_MAX_REFS]

    def _match_stale_readback(self, accumulated: str) -> str | None:
        """Return the armed reply this turn's output is re-rendering, if any."""
        normalized = _s._normalize_for_repeat_match(accumulated)
        if len(normalized) < _s._STALE_READBACK_MIN_MATCH_CHARS:
            return None
        for ref in self._stale_readback_refs:
            if ref.startswith(normalized) or normalized.startswith(ref):
                return ref
        return None

    # --- Stale-generation guard (BUG-143) --------------------------------

    def _arm_stale_generation_guard(self, reply: str) -> None:
        """Arm the guard as a provider-rendered delegate readback turn closes.

        Only a transport that creates responses on its own server VAD can
        answer a second boundary for the same request; a manual-response
        transport generates nothing Jarvis did not ask for, so the guard
        stays inert there (capability, never a provider name — AP-21).
        """
        if not bool(
            getattr(self._session, "creates_responses_automatically", False)
        ):
            return
        self._stale_generation_guard_armed_at = time.monotonic()
        self._stale_generation_guard_reply = str(reply or "")
        _s.log.info(
            "realtime[%s] stale-generation guard armed for %.1fs after the "
            "rendered readback",
            self.session_id,
            _s._STALE_GENERATION_WINDOW_S,
        )

    def _may_arm_stale_generation_guard(self, boundary_at: float) -> bool:
        """Whether the readback turn closed quietly enough to arm the guard.

        ``boundary_at`` is when the provider's boundary was received; the
        surface boundary that follows it can take seconds (the desktop drains
        its speaker queue inside ``send_json``). Anything the user did in
        that span — a confirmed barge-in, local voice, a transcript that
        opened the next turn — is fresh evidence that whatever the provider
        says next was asked for, so the guard must not arm at all.
        """
        return bool(
            not self._turn_id
            and not self._user_speech_active
            and self._last_voiced_input_monotonic <= boundary_at
        )

    def _disarm_stale_generation_guard(self) -> None:
        self._stale_generation_guard_armed_at = 0.0
        self._stale_generation_guard_reply = ""

    def _stale_generation_guard_reason(self) -> str:
        """Why a generation beginning NOW would be discarded, or ``""``.

        Every ``""`` below is fresh evidence that whatever the provider is
        about to say was asked for: a turn is open (a transcript or a
        deliberate injection opened it), the microphone carried the user's
        voice after the readback ended, a server speech edge was confirmed,
        or the bounded window simply ran out. Each of them disarms the guard
        for good. A discarded generation's own boundary does NOT — that
        would let the next unprompted generation through (BUG-149).
        """
        armed_at = self._stale_generation_guard_armed_at
        if not armed_at:
            return ""
        if (
            self._turn_id
            or self._external_update is not None
            or self._user_speech_active
            or self._last_voiced_input_monotonic > armed_at
            or time.monotonic() - armed_at > _s._STALE_GENERATION_WINDOW_S
        ):
            self._disarm_stale_generation_guard()
            return ""
        return (
            "a provider generation started after a delivered readback with no "
            "new user input"
        )

    def _stale_generation_drop_active(self) -> bool:
        """Whether a discarded generation is still being withheld.

        Bounded: past ``_STALE_GENERATION_DROP_MAX_S`` without the boundary
        that normally ends it, the drop is released with a warning — an
        unbounded withhold would keep every later reply, announcement and
        late result inaudible for the rest of the call.
        """
        if not self._stale_generation_dropping:
            return False
        held_for = time.monotonic() - self._stale_generation_dropping_since
        if held_for > _s._STALE_GENERATION_DROP_MAX_S:
            _s.log.warning(
                "realtime[%s] the discarded stale generation sent no boundary "
                "for %.0fs; releasing the withhold so the call stays audible",
                self.session_id,
                held_for,
            )
            self._finish_stale_generation_drop()
            return False
        return True

    def _judge_stale_generation_event(self, event: Any) -> None:
        """Classify one provider output event against the armed guard.

        Called for every audio/transcript/tool event BEFORE its branch, so a
        generation that starts under the armed guard is marked as being
        discarded — and ``_output_withhold_reason`` plus the tool-call and
        handoff branches then keep every event of it out of the gate, the
        surface, the executor and the turn record until its own boundary
        arrives.
        """
        text = str(getattr(event, "text", "") or "") if (
            event.type == "output_transcript_delta"
        ) else ""
        if self._stale_generation_drop_active():
            if text:
                self._append_stale_generation_transcript(text)
            return
        if not self._stale_generation_guard_armed_at:
            return
        reason = self._stale_generation_guard_reason()
        if not reason:
            return
        self._stale_generation_dropping = True
        self._stale_generation_dropping_since = time.monotonic()
        self._stale_generations_dropped += 1
        self._stale_generation_transcript.clear()
        if text:
            self._append_stale_generation_transcript(text)
        _s.log.warning(
            "realtime[%s] discarding a provider generation that started %.2fs "
            "after the delivered readback with no new user input — the "
            "provider answered a second boundary for the same request "
            "(delivered reply: %s)",
            self.session_id,
            time.monotonic() - self._stale_generation_guard_armed_at,
            _s.safe_preview(self._stale_generation_guard_reply, max_chars=120),
        )

    def _append_stale_generation_transcript(self, text: str) -> None:
        kept = "".join(self._stale_generation_transcript)
        if len(kept) >= _s._STALE_GENERATION_TRANSCRIPT_MAX_CHARS:
            return
        self._stale_generation_transcript.append(
            text[: _s._STALE_GENERATION_TRANSCRIPT_MAX_CHARS - len(kept)]
        )

    def _finish_stale_generation_drop(self) -> None:
        """The discarded generation reached its boundary: release the withhold.

        The watch stays armed. Standing it down here was BUG-149: Vertex Live
        started a second unprompted generation the moment the first phantom
        closed, and that one played as a user-less turn. Fresh evidence
        (user speech, an open turn, a deliberate injection, the window)
        still disarms via ``_stale_generation_guard_reason``.
        """
        discarded = "".join(self._stale_generation_transcript).strip()
        heard = _s._normalize_for_repeat_match(discarded)
        delivered = _s._normalize_for_repeat_match(self._stale_generation_guard_reply)
        matched = bool(
            heard
            and delivered
            and (heard.startswith(delivered) or delivered.startswith(heard))
        )
        _s.log.info(
            "realtime[%s] discarded stale provider generation ended "
            "(%s the delivered reply): %s",
            self.session_id,
            "re-rendered" if matched else "did not match",
            _s.safe_preview(discarded, max_chars=160) or "<no transcript>",
        )
        self._stale_generation_dropping = False
        self._stale_generation_dropping_since = 0.0
        self._stale_generation_transcript.clear()

    async def _reject_stale_generation_tool_call(self, event: Any) -> None:
        """Answer a stale generation's function call without executing it.

        The refusal text is for the model, never for the user: the rendering
        it provokes is still part of the discarded generation and stays
        withheld, and its boundary is what ends the drop.
        """
        if self._session is None or not self._session_takes_tool_results():
            return
        try:
            await self._session.send_tool_result(
                str(getattr(event, "call_id", "") or ""),
                str(getattr(event, "tool_name", "") or ""),
                {
                    "success": False,
                    "error": (
                        "This request was already answered; the action was "
                        "not executed. Wait for the user's next request."
                    ),
                },
            )
        except Exception:  # noqa: BLE001 — the drop ceiling still bounds this
            _s.log.warning(
                "realtime[%s] could not answer a stale generation's tool call; "
                "the drop ceiling will release the withhold",
                self.session_id,
                exc_info=True,
            )

    def _session_takes_tool_results(self) -> bool:
        """Whether this transport can carry a tool result back to the model.

        Capability, never a provider name (AP-21). A transport with no native
        function calling has no ``function_call_output`` wire either, so
        ``send_tool_result`` on it can only raise — and a raise caught and
        logged at DEBUG is how a dropped result becomes invisible (AP-30).
        """
        session = self._session
        if session is None:
            return False
        explicit = getattr(session, "supports_tool_results", None)
        if explicit is not None:
            return bool(explicit)
        return bool(getattr(session, "supports_direct_tools", True))

    def _must_withhold_provider_output(self) -> bool:
        """Drop untrusted output during delegation and after barge-in."""
        return bool(self._output_withhold_reason())

    def _output_withhold_reason(self) -> str:
        """Name the guard currently withholding provider output, or ``""``.

        Each of these is individually correct, but together they can silence a
        whole turn — and until now they did it without leaving a single trace,
        so a silent call and a healthy one looked identical in the log.
        """
        if self._drop_provider_output_until_new_response:
            return "awaiting a new response after a barge-in or delegation"
        if self._stale_generation_drop_active():
            return (
                "discarding a stale provider generation that started after a "
                "delivered readback"
            )
        if self._drop_provider_output_until_user_turn:
            return "awaiting the user's next turn after a surface fallback"
        if self._must_withhold_delegate_output():
            return "a delegated action owns this turn"
        if self._delegate_surface_fallback_spoken():
            return "a non-provider channel already owns this turn's reply"
        return ""

    def _note_output_withheld(self, kind: str) -> None:
        """Report, bounded, that provider output is being dropped (AP-30)."""
        self._output_drop_count += 1
        now = time.monotonic()
        if now - self._output_drop_reported < _s._OUTPUT_DROP_LOG_INTERVAL_S:
            return
        self._output_drop_reported = now
        _s.log.info(
            "realtime[%s] withholding provider %s (%d event(s) so far this "
            "window): %s",
            self.session_id,
            kind,
            self._output_drop_count,
            self._output_withhold_reason() or "unknown",
        )
        self._output_drop_count = 0

    def _track_delegate_task(
        self,
        turn_id: str,
        task: asyncio.Task[None],
        state: _DelegateTurnState | None = None,
    ) -> None:
        self._delegate_tasks.add(task)
        turn_tasks = self._delegate_tasks_by_turn.setdefault(turn_id, set())
        turn_tasks.add(task)
        if state is not None:
            # ``_delegate_turns`` is popped when the TURN completes, while the
            # order keeps running; everything that must still reach a running
            # order's state after that (ADR-0034: the interim wire answer, the
            # per-delivery rest gate, the executing-order texts) reads it here.
            self._delegate_states_by_turn[turn_id] = state

        def _discard(done: asyncio.Task[None]) -> None:
            self._delegate_tasks.discard(done)
            tracked = self._delegate_tasks_by_turn.get(turn_id)
            if tracked is None:
                self._delegate_states_by_turn.pop(turn_id, None)
                return
            tracked.discard(done)
            if not tracked:
                self._delegate_tasks_by_turn.pop(turn_id, None)
                self._delegate_states_by_turn.pop(turn_id, None)

        task.add_done_callback(_discard)

    def _running_delegate_state(self, turn_id: str) -> _DelegateTurnState | None:
        """The delegate state of ``turn_id`` while its order runs — open turn or not."""
        state = self._delegate_turns.get(turn_id)
        if state is None:
            state = self._delegate_states_by_turn.get(turn_id)
        return state

    def _retain_detached_delegate_task(
        self,
        turn_id: str,
        task: asyncio.Task[None],
    ) -> None:
        """Transfer an unfinished delegate from the socket to process scope."""
        if task.done() or task in _s._DETACHED_DELEGATE_TASKS:
            return
        _s._DETACHED_DELEGATE_TASKS.add(task)
        delivery_id = f"{self.session_id}:{turn_id}"
        if self._delegate_delivery_status.get(delivery_id) != "running_detached":
            self._delegate_delivery_status[delivery_id] = "running_detached"
            self._delegate_deliveries_detached += 1

        def _reap(done: asyncio.Task[None]) -> None:
            _s._DETACHED_DELEGATE_TASKS.discard(done)
            if done.cancelled():
                _s.log.warning(
                    "realtime[%s] detached delegate was cancelled",
                    self.session_id,
                )
                return
            try:
                error = done.exception()
            except asyncio.CancelledError:
                # Race with the cancelled() check above — already covered by
                # the log call there, nothing new to report here.
                return
            if error is not None:
                _s.log.warning(
                    "realtime[%s] detached delegate failed",
                    self.session_id,
                    exc_info=(type(error), error, error.__traceback__),
                )

        task.add_done_callback(_reap)

    def _mark_delegate_delivery_complete(
        self,
        turn_state: _DelegateTurnState,
        *,
        channel: str = "",
    ) -> None:
        delivery_id = turn_state.delivery_id
        if not delivery_id or turn_state.delivery_completed:
            return
        turn_state.delivery_completed = True
        if channel:
            turn_state.delivery_channel = channel
        self._delegate_delivery_status[delivery_id] = "delivered"
        self._delegate_deliveries_completed += 1

    async def _deliver_detached_delegate_result(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
    ) -> bool:
        """Publish one completed result after its realtime socket is gone."""
        if turn_state.surface_fallback_confirmed:
            self._mark_delegate_delivery_complete(turn_state, channel="surface")
            return True
        if not turn_state.delivery_id:
            turn_state.delivery_id = f"{self.session_id}:{turn_id}"
        delivery_id = turn_state.delivery_id
        status = self._delegate_delivery_status.get(delivery_id, "")
        if status == "surface_pending":
            # The live surface send owns delivery until it either confirms or
            # releases the claim on failure.  Its task is retained across
            # teardown and performs detached recovery in the latter case.
            return False
        if turn_state.delivery_completed or status in {"detached_pending", "delivered"}:
            self._delegate_delivery_duplicates_suppressed += 1
            return False
        text = self._scrubbed_trusted_reply(turn_state)
        if not text:
            return False
        language = str(turn_state.language or self._language)
        verdict = _s.validate_output_language(
            text,
            resolved_language=language,
        )
        if verdict.should_block:
            self._output_language_mismatches += 1
            self._output_language_failures += 1
            text = self._output_language_failure_phrase(language)
        if self._bus is None:
            _s.log.warning(
                "realtime[%s] completed delegate result has no delivery bus",
                self.session_id,
            )
            return False
        self._delegate_delivery_status[delivery_id] = "detached_pending"
        self._delegate_delivery_claims += 1
        self._delegate_delivery_recoveries += 1
        from dodaios.core.voice_handoff import InflightVoiceWork, record_post_hangup_result

        record_post_hangup_result(
            self.session_id,
            InflightVoiceWork(
                work_id=f"rt:{delivery_id}",
                tool="realtime_delegate",
                request_text=str(getattr(turn_state, "user_text", "") or ""),
                language=language,
                settled=True,
                status="done" if turn_state.result_success else "failed",
                reply_text=text,
                requires_followup=False,
            ),
        )
        try:
            from dodaios.core.events import AnnouncementRequested

            await self._bus.publish(
                AnnouncementRequested(
                    source_layer="realtime.delegate",
                    text=text,
                    priority="normal",
                    language=language,
                    kind="completion",
                    detail=f"delivery_id={delivery_id}",
                )
            )
        except Exception:  # noqa: BLE001 - retain the debt for diagnosis
            self._delegate_delivery_status.pop(delivery_id, None)
            _s.log.warning(
                "realtime[%s] detached delegate delivery failed",
                self.session_id,
                exc_info=True,
            )
            return False
        self._mark_delegate_delivery_complete(turn_state, channel="detached")
        return True

    def _turn_has_pending_delegate(self, turn_id: str) -> bool:
        return any(
            not task.done()
            for task in self._delegate_tasks_by_turn.get(turn_id, ())
        )

    def _pending_delegate_needs_endpoint_protection(self) -> bool:
        """Keep an unconfirmed VAD edge from abandoning a running action."""
        return bool(
            self._turn_id
            and self._delegate_required_for_turn
            and not self._output_active
            and not self._delegate_delivery_started()
            and self._turn_has_pending_delegate(self._turn_id)
        )

    def _delegate_readback_awaits_first_audio(self) -> bool:
        """Protect a delivered-but-not-yet-audible trusted delegate result.

        Between the injection of a delegate result (``send_text`` /
        ``send_tool_result``) and the first audible PCM of the provider's
        readback the session is completely silent, so a provider VAD edge in
        this window is indistinguishable from room noise. Closing the turn
        here records a reply the user never heard and arms the barge-in drop
        flag against the very response that would have spoken it (live
        forensic 2026-07-16 10:26).
        """
        state = self._delegate_turns.get(self._turn_id)
        return bool(
            self._turn_id
            and state is not None
            and state.result_complete
            and state.delivery_started
            and not self._output_active
            and self._output_samples_sent == 0
        )

    @staticmethod
    async def _coalesce_ready_delegate_result(
        turn_state: _DelegateTurnState,
    ) -> None:
        """Let an already-ready Brain result settle without waiting on I/O.

        Delegate work stays in a background task so provider audio cannot be
        blocked by a slow model. A cached/local result may nevertheless need a
        few scheduler hand-offs through ``asyncio.wait_for`` before it becomes
        visible. This bounded zero-delay grace coalesces a provider function
        call with that same dispatch; it never waits for remote work.
        """
        for _ in range(4):
            if turn_state.result_complete:
                return
            await asyncio.sleep(0)

    def _delegate_turn_is_active(
        self, turn_id: str, turn_state: _DelegateTurnState
    ) -> bool:
        """Return whether a late delegate result still belongs to this turn."""
        return bool(
            turn_id
            and self._turn_id == turn_id
            and self._delegate_turns.get(turn_id) is turn_state
        )

    def _has_pending_delegate_from_earlier_turn(self) -> bool:
        """Return whether an action of a previous turn is still executing."""
        return any(
            turn_id != self._turn_id
            and any(not task.done() for task in tasks)
            for turn_id, tasks in self._delegate_tasks_by_turn.items()
        )

    def _unblock_pending_tool_calls_enabled(self) -> bool:
        voice_cfg = getattr(self._config, "voice", None)
        return bool(
            getattr(voice_cfg, "realtime_unblock_pending_tool_calls", True)
        )

    async def _unblock_pending_provider_calls(self) -> int:
        """Answer an EARLIER turn's still-pending function calls with the interim payload.

        ADR-0034 §2.1. Function calls are blocking by default on the Live API
        (and ``NON_BLOCKING`` is unsupported on Vertex and on the 3.1 Live
        model), so a ``jarvis_action`` the provider requested for a slow order
        held the whole transport: the user spoke a new turn into that wait and
        the model could not answer it. When the user opens a new turn, every
        earlier order whose calls are still unanswered gets the closed
        interim payload — "still executing, do not invent an outcome, answer
        the new request" — on the wire, and its eventual result is delivered
        as a parked follow-up (``_queue_late_delegate_result``), never as a
        late tool result. Fast orders that finish inside their own turn are
        untouched: their result still answers the call directly.

        Returns the number of calls answered. Never raises: a torn wire is
        logged and the order keeps running.
        """
        if not self._unblock_pending_tool_calls_enabled():
            return 0
        if self._session is None or not self._session_takes_tool_results():
            return 0
        answered = 0
        for turn_id in tuple(self._delegate_tasks_by_turn):
            if turn_id == self._turn_id or not self._turn_has_pending_delegate(turn_id):
                continue
            state = self._running_delegate_state(turn_id)
            if state is None or not state.pending_tool_calls or state.result_complete:
                continue
            calls = tuple(state.pending_tool_calls)
            for call_id, wire_name in calls:
                try:
                    await self._session.send_tool_result(
                        call_id, wire_name, dict(_s._PENDING_TOOL_CALL_INTERIM_RESULT)
                    )
                except Exception:  # noqa: BLE001 — the order keeps running either way
                    _s.log.warning(
                        "realtime[%s] could not answer pending function call %s "
                        "with the interim payload",
                        self.session_id,
                        call_id,
                        exc_info=True,
                    )
                    continue
                answered += 1
            state.pending_tool_calls.clear()
            state.interim_tool_reply_sent = True
            _s.log.info(
                "realtime[%s] user opened a new turn while an order still runs "
                "— answered %d pending function call(s) with the interim "
                "payload; the result will follow as a parked follow-up "
                "(request: %s)",
                self.session_id,
                len(calls),
                _s.safe_preview(state.user_text, max_chars=80),
            )
        return answered
