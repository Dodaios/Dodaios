"""Readback fidelity, order tracking, late delegate results and wait queries."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.brain.turn_planner import TurnPlan
    from dodaios.realtime.session import (
        _DelegateTurnState,
        _ExternalUpdateState,
        _LateDelegateResult,
    )
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _DelegateResultsMixin(_HostBase):
    """Readback fidelity, order tracking, late delegate results and wait queries."""

    async def _check_readback_fidelity(
        self,
        rendering: str,
        delegate_state: Any,
        external_update: _ExternalUpdateState | None,
    ) -> None:
        """Record it when the spoken readback renamed the pane it reported on.

        The rendering order forbids swapping in a name the result does not
        contain, and the model did it anyway twice — 2026-08-12 and 2026-08-13
        — each time substituting the pane the USER had named for the one the
        action actually touched. It is the one wrong readback nobody catches by
        ear: it reports the action the user wanted, so a wrong action and a
        right one sound identical, and the user finds out by looking at the
        screen or not at all.

        This is the boundary ``_delegate_result_prompt`` points at when it says
        the deterministic fix does not belong in more prompt wording. It only
        OBSERVES: a spoken correction has to be a same-voice provider
        re-render, because the 2026-07-21 maintainer verdict rules out claiming
        the turn for the surface TTS (it flipped the voice on every delegated
        turn), and how often a correction would fire is not yet measured. What
        this buys today is that the failure stops being invisible — it lands in
        the log and on the bus with both texts side by side, so a recurrence is
        a search rather than a reconstruction from provider rollout files.

        Never raises. An observation must not be able to end a live call.
        """
        try:
            trusted = ""
            if delegate_state is not None:
                trusted = str(getattr(delegate_state, "last_reply", "") or "")
            elif external_update is not None:
                trusted = str(external_update.source_text or "")
            if not trusted.strip() or not str(rendering or "").strip():
                return
            from dodaios.realtime.readback_check import swapped_call_signs

            swapped = swapped_call_signs(
                trusted, rendering, roster=self._workspace_call_signs()
            )
            if not swapped:
                return
            _s.log.warning(
                "realtime[%s] readback named %s, which the trusted result does "
                "not mention — spoken: %s | result: %s",
                self.session_id,
                ", ".join(swapped),
                _s.safe_preview(rendering, max_chars=200),
                _s.safe_preview(trusted, max_chars=200),
            )
            await self._publish_error(
                "readback_identifier_swap",
                f"The spoken readback named {', '.join(swapped)}, which the "
                f"action result does not mention.",
                recoverable=True,
            )
        except Exception:  # noqa: BLE001 - an observation never breaks a call
            _s.log.debug(
                "realtime[%s] readback fidelity check failed",
                self.session_id,
                exc_info=True,
            )

    def _workspace_owns_turn(self, text: str) -> bool:
        """True when THIS utterance addresses an open Agentic-IDE pane itself.

        The workspace's own precedence rule (``intent.owns_turn``), reused
        rather than re-derived, so a turn that really does name another pane
        ("Blake soll das auch machen")  # i18n-allow: quoted spoken example
        can never be mistaken for an earlier order coming back around. It is
        a regex sweep over an in-memory roster: no
        IO and no model call, so it is free on the hot path (AP-9/AP-11), and
        any fault answers "no" — the coding surface is optional and must never
        decide a live call by failing.
        """
        if not str(text or "").strip():
            return False
        try:
            from dodaios.agentic_ide.intent import owns_turn

            return owns_turn(text, names=list(self._workspace_call_signs()))
        except Exception:  # noqa: BLE001 - optional surface, never fatal
            return False

    def _order_already_executing(self, local_plan: TurnPlan) -> bool:
        """True when a provider action call can only repeat a running order.

        The live 2026-07-27 20:12 failure in one line: ONE spoken order reached
        the coding workspace twice. The orchestrator dispatched it
        deterministically at 20:12:09 because the shared planner wanted an
        action; the provider then finished its own pass over the same audio,
        opened a FRESH turn, and called ``jarvis_action`` for it at 20:12:20 —
        so pane Ellis was briefed with two different tasks 42 s apart while two
        idle panes got nothing. Pane Grace collected the same duplicate at
        11:47 that morning. This is a shape, not an accident.

        Nothing about it is workspace-specific: an order executed twice sends
        two emails or curates the Wiki twice just as readily. The existing
        de-duplication keys on the TURN (``_delegate_turns``), which is exactly
        what a provider answering one turn late steps around.

        The session instructions already forbid it (``_DELEGATE_PENDING_DIRECTIVE``)
        and the model called anyway — prompt compliance is not a correctness
        boundary. Enforced here instead, and deliberately narrow: the refusal
        needs THREE independent probes to agree that this turn asked for
        nothing of its own — the orchestrator did not claim it, the shared
        planner finds no action in the user's own words, and the utterance
        addresses no open pane. Only then can the provider's request have come
        out of the conversation rather than out of the user's mouth, and the
        only order in that conversation is the one already running.
        """
        if self._delegate_required_for_turn or local_plan.requires_orchestrator:
            return False
        if self._workspace_owns_turn(self._last_user_text):
            return False
        # A produced-but-unspoken result counts as much as a running task: the
        # action HAS happened, so calling it again is a second execution rather
        # than a retry of one that never landed.
        return bool(
            self._has_pending_delegate_from_earlier_turn()
            or self._late_delegate_results
        )

    def _executing_order_texts(self) -> tuple[str, ...]:
        """User texts of earlier-turn delegates still executing, no result yet.

        Deliberately excludes the CURRENT turn (its own delegate is what a
        provider function call coalesces with) and every turn whose result is
        already complete — a finished order that ended in a clarify question
        must keep owning the user's short answer
        (``_answers_open_delegate_question``), and a finished confirmation
        must keep owning the "yes" (``_brain_awaits_voice_confirm``).
        """
        texts: list[str] = []
        for turn_id, tasks in self._delegate_tasks_by_turn.items():
            if turn_id == self._turn_id or all(task.done() for task in tasks):
                continue
            state = self._running_delegate_state(turn_id)
            if state is None or state.result_complete:
                continue
            order = str(state.user_text or "").strip()
            if order:
                texts.append(order)
        return tuple(texts)

    def _continues_executing_order(self, turn_plan: TurnPlan) -> bool:
        """True when this final can only CONTINUE the order already executing.

        The live 2026-08-12 16:09 failure in one line: ONE spoken request
        briefed the same coding pane twice. The provider's VAD read a
        thinking pause as end-of-turn, so "…the skill system doesn't work
        properly. It doesn't really — you know, recognize the skills" became
        TWO turns. The first dispatched its deterministic delegate; the
        5-word tail then planned as an orchestrator turn of its own (the
        word "skills" is planner evidence), opened a SECOND delegate, and
        both executors briefed pane T4 with the same deep-dive three seconds
        apart. ``_order_already_executing`` never saw it: that guard is for
        a turn that asked for NOTHING of its own, and the tail carried a
        planner reason.

        Refusal therefore needs FOUR independent probes to agree that the
        fragment cannot stand alone as a new order:

        1. an earlier turn's order is still executing without a result
           (``_executing_order_texts``) — a completed order, including one
           awaiting a clarify answer or a confirmation, never captures the
           next turn;
        2. the fragment carries no self-standing order evidence: no command
           verb, no mission, no addressed pane
           (``_SELF_STANDING_ORDER_REASONS``, plus the workspace's own
           ``owns_turn`` sweep) — "and turn on the lights" stays a real
           second order;
        3. every planner reason the fragment DOES carry is already covered
           by the running order's own reasons — "what's on my calendar?"
           spoken while an email check runs brings CURRENT/PRIVATE evidence
           of its own and keeps its dispatch;
        4. the fragment is short (``_CONTINUATION_FRAGMENT_MAX_TOKENS``) — a
           long same-topic follow-up carries new content by sheer length.

        A wrongly refused turn degrades honestly (the deterministic progress
        line now, the trusted result via the late flush); a wrongly allowed
        turn executes a user order TWICE. The asymmetry decides the ties.

        A turn the clarify/confirm mechanism already owns bypasses the guard
        entirely: a bare "yes" answering an ask-tier confirmation plans with
        EMPTY reasons, and an empty set is a subset of every running order's
        reasons — probe 3 would hold vacuously and the confirmation would be
        swallowed (not delayed: dropped, no delegate ever starts for it)
        whenever any UNRELATED order happens to be in flight. The same
        vacuous-truth hole is closed generally below: refusal requires the
        fragment to carry at least ONE reason of its own.
        """
        if self._answers_open_delegate_question() or (
            self._brain_awaits_voice_confirm()
        ):
            return False
        text = str(self._last_user_text or "").strip()
        if _s.classify_interrupt(text) != _s.INTERRUPT_NONE:
            # "Stop", "warte mal", "no, I meant Rome" — every one of these is
            # SHORT and carries no planner reason of its own, so all four
            # continuation probes below hold and the fragment would be folded
            # into the running order and answered with a progress line. That
            # is the exact shape of the reported bug: speaking during an
            # action did nothing except make Jarvis say he was still working
            # on it. An explicit stop is never a continuation of the thing it
            # asks to stop.
            return False
        if not text or len(text.split()) > _s._CONTINUATION_FRAGMENT_MAX_TOKENS:
            return False
        if turn_plan.reasons & _s._SELF_STANDING_ORDER_REASONS:
            return False
        if self._workspace_owns_turn(text):
            return False
        # The running order re-plans against the CURRENT delegate history;
        # while it is still executing nothing has been appended for it, so
        # both plans see the same context.
        return bool(turn_plan.reasons) and any(
            turn_plan.reasons <= self._plan_turn(order_text).reasons
            for order_text in self._executing_order_texts()
        )

    def _queue_late_delegate_result(self, turn_state: _DelegateTurnState) -> None:
        """Keep a trusted result whose turn closed before the action finished.

        The action has already run — dropping its result would leave the user
        with the model's own promise as the only account of it, and a promise is
        not a result. The result is spoken as an explicit follow-up instead, once
        the session is at rest, so it can never contaminate the live turn.
        """
        reply = str(turn_state.last_reply or "").strip()
        if not reply or self._ended or turn_state.delivery_started:
            return
        if not turn_state.delivery_id:
            turn_state.delivery_id = f"{self.session_id}:late:{uuid4()}"
        turn_state.delivery_started = True
        self._late_delegate_results.append(
            _s._LateDelegateResult(
                text=reply,
                success=turn_state.result_success,
                language=str(turn_state.language or self._language),
                delivery_id=turn_state.delivery_id,
                request_text=str(turn_state.user_text or ""),
                queued_at=time.monotonic(),
            )
        )
        _s.log.info(
            "realtime[%s] action result outlived its turn — parked as a "
            "follow-up (request: %s)",
            self.session_id,
            _s.safe_preview(str(turn_state.user_text or ""), max_chars=80),
        )
        self._schedule_late_delegate_flush()

    def _schedule_late_delegate_flush(self) -> None:
        if self._ended or not self._late_delegate_results:
            return
        task = self._late_delegate_flush_task
        if task is not None and not task.done():
            return
        self._late_delegate_flush_task = asyncio.create_task(
            self._flush_late_delegate_results(),
            name=f"rt-late-delegate-{self.session_id}",
        )

    def _session_is_at_rest(self) -> bool:
        """Return whether a follow-up may own the next provider response.

        Mirrors ``deliver_announcement``: only an idle, healthy session can be
        given a response of its own without cutting into live speech or racing
        an in-flight response lifecycle — including the microphone probe, or
        a late result would cut into the very sentence the user is speaking.
        """
        return not (
            self._ended
            or self._session is None
            or self._failed.is_set()
            or self._external_update is not None
            or self._user_speech_active
            or self._user_is_speaking()
            or self._turn_id
            or self._turn_has_activity()
            or self._output_active
            # A discarded generation is still streaming from the provider;
            # a follow-up injected now would land inside it (BUG-143).
            or self._stale_generation_drop_active()
            # ADR-0034: rest is judged per DELIVERY, not per session. A
            # background order that is still computing (another turn's
            # delegate, no result yet) is no reason to hold a ready result;
            # only a delivery in flight — a trusted reply handed to the
            # provider whose readback has not landed — must not be raced.
            or self._delegate_delivery_in_flight()
            or self._pending_tool_events
            or self._response_requested_for_turn
        )

    def _delegate_delivery_in_flight(self) -> bool:
        """A trusted delegate reply is between injection and its readback.

        Distinct from "a delegate task exists": the task keeps running while
        the tool model still computes (harmless to a follow-up) and lingers in
        the readback verifier after delivery (that phase already stands down
        turn holds). What a follow-up must never race is the window from
        ``delivery_started`` to ``delivery_completed`` — the provider is about
        to render, or rendering, a result (BUG-143 double delivery class).
        """
        for turn_id, tasks in self._delegate_tasks_by_turn.items():
            if not any(not task.done() for task in tasks):
                continue
            state = self._running_delegate_state(turn_id)
            if state is None:
                # An untracked delegate task: nothing proves its result is not
                # mid-delivery, so keep the conservative pre-ADR-0034 answer.
                return True
            if state.delivery_started and not state.delivery_completed:
                return True
        return False

    async def _flush_late_delegate_results(self) -> None:
        """Speak every parked result as soon as the session is at rest.

        No deadline (ADR-0034): the loop polls until the queue is empty or the
        session ends; ``end()`` re-routes whatever is still parked to the
        detached completion channel, so nothing is lost silently. A result
        that waits long is logged (bounded, once per minute per item) so a
        call that never rests is visible in the log rather than mysterious.
        """
        logged_wait: dict[str, float] = {}
        while self._late_delegate_results and not self._ended:
            if self._session_is_at_rest():
                pending = self._late_delegate_results[0]
                if not await self._speak_late_delegate_result(pending):
                    # A torn-down wire; the session is ending or rebuilding.
                    # Leave the debt in the queue: the next flush (or ``end()``)
                    # owns it.
                    break
                if pending in self._late_delegate_results:
                    self._late_delegate_results.remove(pending)
                continue
            oldest = self._late_delegate_results[0]
            waited = time.monotonic() - float(oldest.queued_at or time.monotonic())
            marker = oldest.delivery_id
            if (
                waited >= _s._LATE_DELEGATE_STILL_PARKED_LOG_S
                and waited - logged_wait.get(marker, 0.0)
                >= _s._LATE_DELEGATE_STILL_PARKED_LOG_S
            ):
                logged_wait[marker] = waited
                _s.log.info(
                    "realtime[%s] parked action result still waiting for a "
                    "quiet moment after %.0f s (request: %s)",
                    self.session_id,
                    waited,
                    _s.safe_preview(oldest.request_text, max_chars=80),
                )
            await asyncio.sleep(_s._LATE_DELEGATE_POLL_S)

    async def _speak_late_delegate_result(
        self, pending: _LateDelegateResult
    ) -> bool:
        send_text = getattr(self._session, "send_text", None)
        if self._session is None or not callable(send_text):
            return False
        self._external_update = _s._ExternalUpdateState(
            source_text=pending.text,
            language=pending.language,
            spoken_kind="action_result",
        )
        self._gate = _s.ScrubHoldGate(pending.language)
        self._response_requested_for_turn = True
        # The user interrupted an unanswered turn, so provider output is still
        # being dropped. This trusted follow-up is the new response it waits for.
        drop_before_delivery = self._drop_provider_output_until_new_response
        self._drop_provider_output_until_new_response = False
        self._drop_provider_output_until_user_turn = False
        await self._ensure_turn_started()
        try:
            await send_text(
                _s._delegate_result_prompt(
                    pending.text,
                    language=pending.language,
                    success=pending.success,
                    late=True,
                    request_text=pending.request_text,
                )
            )
        except Exception:  # noqa: BLE001 — a torn-down wire must not lose the log
            self._external_update = None
            self._response_requested_for_turn = False
            self._drop_provider_output_until_new_response = drop_before_delivery
            self._reset_turn_tracking()
            _s.log.warning(
                "realtime[%s] late action result injection failed",
                self.session_id,
                exc_info=True,
            )
            return False
        return True

    async def _speak_pending_action_status(self) -> None:
        """Answer a turn deterministically while an earlier action still runs.

        Two callers, one situation: a thin are-you-there probe spoken into the
        silent wait, and a provider action call refused as a repeat of the
        order already executing. Both need exactly one honest answer — still
        working on it. The provider cannot be trusted to give it (live
        forensic 2026-07-17 09:23: it greeted like a fresh conversation
        instead) and its output is being withheld anyway while a delegate is
        in flight, so a turn left to it is a SILENT turn. The orchestrator
        speaks a progress line from the closed bridge pool through the surface
        TTS and drops the provider's freestyle response for this turn. The
        late-result flush still delivers the real answer once the session is
        at rest — both drop flags are cleared by that injection path.

        ADR-0034: the line is grounded in the tool the running order is
        actually executing when one is known (``ActionProposed`` →
        ``progress_pool``: "still searching", "still on the screen"); the
        closed bridge pool is the fallback, never a stock line for a known
        activity. A handover (a background agent took over) says nothing —
        the spawn reply already stated it — so the generic pool speaks then.
        """
        status_text = self._grounded_pending_status_text()
        self._response_requested_for_turn = True
        self._drop_provider_output_until_user_turn = True
        # Recording the line as this turn's output keeps the exported
        # transcript honest and keeps the empty-turn recovery from
        # re-dispatching the interjection as a brain turn.
        self._output_transcript.append(status_text)
        _s.log.info(
            "realtime[%s] turn spoken while an earlier action is still "
            "running — answering with the deterministic progress line",
            self.session_id,
        )
        await self._speak_interim_and_keep_thinking(status_text)

    def _grounded_pending_status_text(self) -> str:
        """One progress line for a running order: grounded when a tool is known.

        SEARCH / READ / SCREEN speak their own honest line; an unknown tool
        (OTHER) and a handover fall back to the session's closed status pool
        — the same lines BUG-070 pinned, so a probe answered before any tool
        was proposed sounds exactly as before.
        """
        activity = _s.classify_tool_activity(self._running_tool_name)
        if activity not in (_s.ToolActivity.OTHER, _s.ToolActivity.HANDOVER):
            grounded = _s.pick_progress_text(activity, self._language)
            if grounded:
                return grounded
        return _s._pick_delegate_bridge_text(self._language)

    async def _answer_wait_query(self, text: str) -> bool:
        """Answer "how far are you?" / "what came out of it?" deterministically.

        ADR-0034. Two closed vocabularies (``classify_wait_query``), one rule:
        the orchestrator owns the turn whenever the only correct answer is
        known in advance (BUG-070 lesson).

        * A RESULT request while a parked result is ready: the provider's
          freestyle answer for this turn is dropped and the late-result flush
          is nudged — it speaks the parked result the moment this probe turn
          closes, in the live voice, tied back to the request. No canned line
          in front of it: the user asked for the result, and a "still working"
          line before a ready result would be a lie.
        * A PROGRESS question, or a RESULT request while the order still
          runs: one grounded progress line (``_speak_pending_action_status``).

        Returns ``True`` when the turn was claimed. Anything the vocabulary
        does not recognise stays with the provider.
        """
        kind = _s.classify_wait_query(text)
        if not kind:
            return False
        running = self._has_pending_delegate_from_earlier_turn()
        if kind == _s.WAIT_QUERY_RESULT and self._late_delegate_results:
            wanted = _s.requested_result(self._late_delegate_results, text)
            if wanted is not None:
                self._late_delegate_results.remove(wanted)
                self._late_delegate_results.insert(0, wanted)
                _s.log.info(
                    "realtime[%s] user asked for a parked result (waited "
                    "%.0f s) — delivering it now",
                    self.session_id,
                    wanted.waited_s(),
                )
                if bool(
                    getattr(self._session, "creates_responses_automatically", False)
                ):
                    # This transport is already answering the probe on its
                    # own VAD; that freestyle answer is dropped and the flush
                    # speaks the parked result the moment the probe turn
                    # closes — injecting now would race the generation.
                    self._response_requested_for_turn = True
                    self._drop_provider_output_until_user_turn = True
                    self._schedule_late_delegate_flush()
                    return True
                # No response was requested for this turn and none will be:
                # the parked result IS this turn's response.
                self._late_delegate_results.remove(wanted)
                if await self._speak_late_delegate_result(wanted):
                    return True
                self._late_delegate_results.insert(0, wanted)
                self._schedule_late_delegate_flush()
                return True
        if kind in (_s.WAIT_QUERY_PROGRESS, _s.WAIT_QUERY_RESULT) and running:
            await self._speak_pending_action_status()
            return True
        return False

    async def _cancel_running_delegates(self, *, reason: str) -> int:
        """Abandon every still-running delegated action. Returns the count.

        The counterpart to ``_retain_detached_delegate_task``: that path keeps
        an action alive because the user moved on to something ELSE and still
        wants the result. This one runs when the user said to stop, so the
        result is not merely late — it is unwanted, and delivering it later
        would be the assistant ignoring an explicit instruction.

        Three things have to go, or the cancelled work comes back:

        1. the task itself (reaped through the heartbeat-bounded helper, never
           a bare await after ``cancel()`` — see ``_cancel_and_reap``);
        2. any result ALREADY queued for the late flush, which would otherwise
           be spoken minutes later as a follow-up nobody asked for;
        3. the turn state's delivery latch, so a delegate finishing inside the
           cancellation window cannot re-queue itself on the way out.
        """
        turn_ids = [
            turn_id
            for turn_id, tasks in self._delegate_tasks_by_turn.items()
            if any(not task.done() for task in tasks)
        ]
        pending = [
            task
            for turn_id in turn_ids
            for task in tuple(self._delegate_tasks_by_turn.get(turn_id, ()))
            if not task.done()
        ]
        # Queued results are dropped even when no task is still running: the
        # action may have completed microseconds before the user said stop,
        # and its follow-up is exactly as unwanted.
        dropped = self._drop_queued_delegate_results(turn_ids)
        if not pending and not dropped:
            return 0
        for turn_id in turn_ids:
            state = self._running_delegate_state(turn_id)
            if state is None:
                continue
            # Latch the delivery so _queue_late_delegate_result refuses this
            # turn from now on, whatever order the cancellation resolves in.
            state.delivery_started = True
            if state.delivery_id:
                self._delegate_delivery_status[state.delivery_id] = (
                    "cancelled_by_user"
                )
            # ADR-0034: a provider function call still open on the wire would
            # keep a blocking transport waiting for an answer that now never
            # comes. Close it honestly so the model can take the next turn.
            if state.pending_tool_calls and self._session is not None and (
                self._session_takes_tool_results()
            ):
                for call_id, wire_name in tuple(state.pending_tool_calls):
                    try:
                        await self._session.send_tool_result(
                            call_id,
                            wire_name,
                            {
                                "success": False,
                                "error": (
                                    "Cancelled by the user. Do not retry it "
                                    "and do not describe an outcome."
                                ),
                            },
                        )
                    except Exception:  # noqa: BLE001 — the cancel itself stands
                        _s.log.debug(
                            "realtime[%s] cancelled function call %s could not "
                            "be answered on the wire",
                            self.session_id,
                            call_id,
                            exc_info=True,
                        )
                state.pending_tool_calls.clear()
        for task in pending:
            await self._cancel_and_reap(task)
        _s.log.info(
            "realtime[%s] user interrupt (%s) cancelled %d running action(s) "
            "and dropped %d queued result(s)",
            self.session_id,
            reason,
            len(pending),
            dropped,
        )
        return len(pending) + dropped

    def _drop_queued_delegate_results(self, turn_ids: list[str]) -> int:
        """Discard late results belonging to ``turn_ids``. Returns the count.

        Keyed by delivery id rather than turn id because ``_LateDelegateResult``
        carries only the former; the turn states supply the mapping.
        """
        delivery_ids = {
            state.delivery_id
            for turn_id in turn_ids
            if (state := self._delegate_turns.get(turn_id)) is not None
            and state.delivery_id
        }
        if not delivery_ids or not self._late_delegate_results:
            return 0
        keep = [
            pending
            for pending in self._late_delegate_results
            if pending.delivery_id not in delivery_ids
        ]
        dropped = len(self._late_delegate_results) - len(keep)
        self._late_delegate_results = keep
        return dropped

    async def _acknowledge_interrupt(self) -> None:
        """Own this turn with one short confirmation that the action stopped.

        Deliberately the SAME shape as ``_speak_pending_action_status``: the
        orchestrator speaks a closed-pool line through the surface TTS and
        drops the provider's freestyle response for the turn. The provider
        cannot be trusted with it — its context still holds the order it was
        told to carry out, and left to itself it answers the cancelled request
        instead of confirming the cancellation.
        """
        ack_text = _s._pick_interrupt_ack_text(self._language)
        self._response_requested_for_turn = True
        self._drop_provider_output_until_user_turn = True
        self._output_transcript.append(ack_text)
        await self._send_json(self._surface_speech_message(ack_text))
