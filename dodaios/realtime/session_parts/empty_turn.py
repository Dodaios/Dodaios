"""Empty-turn recovery, tool grounding and the spoken fallback lines."""
from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _EmptyTurnMixin(_HostBase):
    """Empty-turn recovery, tool grounding and the spoken fallback lines."""

    async def _recover_empty_provider_turn(self) -> bool:
        """Route a content-bearing turn away from a provider's empty response.

        ``turn_complete`` is only a transport boundary. It does not prove that
        the provider produced a user-visible answer: OpenAI emits the same
        boundary for failed/incomplete responses, and a nominally completed
        response can also contain no output. A direct-mode turn with no text,
        audio, or tool evidence therefore falls back once through the normal
        Brain chain instead of being persisted as a successful silent turn.

        A direct-tool turn is retried only from its retained result; the user
        request is never replayed because that could repeat a side effect.
        Delegate-owned turns already have their own result lifecycle and are
        likewise never redispatched. A second empty ``turn_complete`` while
        the re-ask watchdog is live is not a mute — Vertex Live emits that
        edge for the re-ask text itself and still speaks afterwards.
        """
        turn_id = self._turn_id
        if (
            not turn_id
            or self._external_update is not None
            or self._end_after_turn
            or self._scrub_cancelled_for_turn
            or self._output_active
            or self._output_samples_sent > 0
            or self._gate.pending_audio_ms > 0
            or "".join(self._output_transcript).strip()
            or self._native_tools_in_flight
            or turn_id in self._delegate_turns
            or self._has_pending_delegate_from_earlier_turn()
        ):
            return False

        if (
            not self._last_user_text
            and self._input_turn_observed
            and self._last_user_text_preview
        ):
            # The user audibly spoke this turn and no FINAL ever arrived; the
            # retained live caption is promoted EXPLICITLY - with its own log
            # line - instead of a partial silently posing as the final (the
            # recorded "illst.", 2026-08-06 17:03).
            _s.log.info(
                "realtime[%s] persisting a non-final preview as user_text "
                "for turn %s - no final transcript arrived",
                self.session_id,
                turn_id,
            )
            self._last_user_text = self._last_user_text_preview
            self._last_user_text_preview = ""

        if not self._last_user_text:
            if self._input_turn_observed:
                if self._outage_notice_allowed():
                    fallback_text = self._gate.fallback_phrase()
                    self._output_transcript.append(fallback_text)
                    await self._send_json(
                        self._surface_speech_message(fallback_text)
                    )
                else:
                    _s.log.info(
                        "realtime[%s] empty-turn recovery notice suppressed "
                        "(repeat within cooldown)",
                        self.session_id,
                    )
            return False

        if self._direct_tool_results:
            fallback_text, succeeded = await self._direct_tool_fallback_text()
            self._delegate_required_for_turn = True
            turn_state = _s._DelegateTurnState(
                last_reply=fallback_text,
                result_complete=True,
                result_success=succeeded,
                deterministic=True,
                delivery_started=True,
                provider_boundary_seen=True,
                user_text=self._last_user_text,
            )
            turn_state.input_boundary_ready.set()
            turn_state.provider_ready.set()
            turn_state.result_ready.set()
            self._delegate_turns[turn_id] = turn_state
            send_text = getattr(self._session, "send_text", None)
            if not callable(send_text):
                return False
            unfinished = self._turn_has_unfinished_work()
            pending_instructions = self._turn_has_pending_skill_handoff()
            if pending_instructions:
                recovery_note = (
                    "only a run-skill instruction load ran — asking the model "
                    "to carry the skill out instead of reporting it as done"
                )
            elif unfinished:
                recovery_note = (
                    "a step failed or was gated away — asking the model to "
                    "finish the remaining parts of the turn"
                )
            else:
                recovery_note = "retrying speech from the existing tool result"
            _s.log.warning(
                "realtime[%s] provider completed a direct-tool turn without "
                "output; %s",
                self.session_id,
                recovery_note,
            )
            self._drop_provider_output_until_new_response = False
            try:
                await send_text(
                    _s._direct_tool_result_retry_prompt(
                        language=self._language,
                        unfinished=unfinished,
                        pending_instructions=pending_instructions,
                        grounding=self._tool_grounding_block(),
                    )
                )
            except Exception:  # noqa: BLE001 -- local TTS fallback runs below
                _s.log.warning(
                    "realtime[%s] direct-tool result speech retry failed",
                    self.session_id,
                    exc_info=True,
                )
                return False
            return True

        # A tool may have succeeded without a retained result only through a
        # legacy/custom bridge. Never replay that side-effecting user request.
        # An instruction load is not side-effecting, so it must not block the
        # replay of a request whose real action never ran.
        if self._has_execution_evidence():
            from dodaios.voice.action_phrases import action_phrase

            if self._outage_notice_allowed():
                fallback_text = action_phrase("cu_done", self._language)
                self._output_transcript.append(fallback_text)
                await self._send_json(
                    self._surface_speech_message(fallback_text)
                )
            else:
                _s.log.info(
                    "realtime[%s] empty-turn recovery notice suppressed "
                    "(repeat within cooldown)",
                    self.session_id,
                )
            return False
        if self._brain is None:
            if self._outage_notice_allowed():
                fallback_text = self._gate.fallback_phrase()
                self._output_transcript.append(fallback_text)
                await self._send_json(
                    self._surface_speech_message(fallback_text)
                )
            else:
                _s.log.info(
                    "realtime[%s] empty-turn recovery notice suppressed "
                    "(repeat within cooldown)",
                    self.session_id,
                )
            return False

        # First net: ask the live model itself (a native turn the planner left
        # native has nothing the Brain chain could add except latency). The
        # Brain chain is the second net — when the re-ask watchdog expires
        # with the provider still mute. A second empty boundary while that
        # watchdog is live is the Gemini Live interrupt artifact of our own
        # text (live 2026-08-19: native audio arrived 0.65 s later and was
        # discarded because Brain recovery started at 0.14 s).
        if await self._reask_provider_for_empty_turn(turn_id):
            return True
        if self._empty_turn_reask_owns_turn(turn_id):
            _s.log.info(
                "realtime[%s] empty boundary after re-ask is owned by the "
                "watchdog (turn %s) — not recovering through the Brain chain yet",
                self.session_id,
                turn_id,
            )
            return True
        self._recover_empty_turn_via_brain(turn_id)
        return True

    def _empty_turn_reask_owns_turn(self, turn_id: str) -> bool:
        """True while the empty-turn re-ask watchdog still owns ``turn_id``."""
        if not turn_id or self._empty_turn_reask_turn_id != turn_id:
            return False
        task = self._empty_turn_reask_task
        return task is not None and not task.done()

    async def _reask_provider_for_empty_turn(self, turn_id: str) -> bool:
        """Ask the live model again before paying a Brain-chain recovery.

        Fires at most ONCE per turn, and only for a turn the planner routed
        natively with no grounding, no pending confirmation and no open
        delegate question — exactly the turns on which the orchestrator has
        nothing to contribute. The request travels on the provider's trusted
        text channel (the same wire as every delegate readback), so it is
        provider-neutral: a transport without ``send_text`` simply skips to
        the Brain chain. Returns True when the re-ask was sent; the watchdog
        then owns the turn until audio arrives or the readback budget runs
        out. A later empty boundary for the same turn must not short-circuit
        that wait — Vertex Live interrupts the re-ask text itself ~0.14 s
        later and still produces the spoken answer after that.
        """
        if not turn_id or self._empty_turn_reask_turn_id == turn_id:
            return False
        send_text = getattr(self._session, "send_text", None)
        if not callable(send_text):
            return False
        if self._active_requires_public_fact_grounding:
            return False
        if self._brain_awaits_voice_confirm() or self._answers_open_delegate_question():
            return False
        try:
            plan = self._plan_turn(self._last_user_text)
        except Exception:  # noqa: BLE001 — a planner fault must not block recovery
            return False
        if plan.requires_public_fact_grounding:
            return False
        if plan.requires_orchestrator and (
            not self._hybrid_enabled or _s.TurnReason.SCREEN_CONTEXT in plan.reasons
        ):
            # Delegate mode: an orchestrator turn is the delegate's. Hybrid
            # mode (ADR-0035 §2): the live model holds the functions, so only
            # what it structurally cannot do skips the re-ask.
            return False
        if self._hybrid_enabled and _s.is_explicit_computer_use_turn(self._last_user_text):
            return False
        self._empty_turn_reask_turn_id = turn_id
        self._drop_provider_output_until_new_response = False
        # The empty ``interrupted`` of the steering/re-ask text itself often
        # armed the RT-09 settle ~1s earlier. That timer must not close this
        # turn while we wait for native audio (live 2026-08-19 16:07).
        self._clear_deferred_interruption()
        try:
            await send_text(
                _s._empty_turn_reask_prompt(
                    language=self._language, user_text=self._last_user_text
                )
            )
        except Exception:  # noqa: BLE001 — the Brain chain runs instead
            _s.log.warning(
                "realtime[%s] empty-turn re-ask could not be sent; recovering "
                "through the Brain chain",
                self.session_id,
                exc_info=True,
            )
            return False
        _s.log.warning(
            "realtime[%s] provider completed turn %s without text, audio, or "
            "tool evidence; asked the live model again (Brain chain on a "
            "second miss)",
            self.session_id,
            turn_id,
        )
        self._mark_latency_named(
            "REALTIME_EMPTY_TURN_REASK",
            detail=f"turn={turn_id};budget_s={self._delegate_readback_budget_s():.1f}",
        )
        previous = self._empty_turn_reask_task
        if previous is not None and not previous.done():
            previous.cancel()
        self._empty_turn_reask_task = asyncio.create_task(
            self._watch_empty_turn_reask(turn_id)
        )
        return True

    async def _watch_empty_turn_reask(self, turn_id: str) -> None:
        """Fall back to the Brain chain when the re-asked provider stays mute."""
        deadline = time.monotonic() + self._delegate_readback_budget_s()
        try:
            while True:
                if (
                    self._ended
                    or self._session is None
                    or self._turn_id != turn_id
                    or turn_id in self._delegate_turns
                    or self._user_speech_active
                ):
                    return
                if (
                    self._output_active
                    or self._output_samples_sent > 0
                    or "".join(self._output_transcript).strip()
                    or self._native_tools_in_flight
                    or self._direct_tool_results
                    or self._executed_tool_names
                ):
                    self._clear_deferred_interruption()
                    return
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(_s._DELEGATE_READBACK_POLL_S)
        except asyncio.CancelledError:
            raise
        if (
            turn_id in self._delegate_turns
            or self._turn_id != turn_id
            or self._native_tools_in_flight
            or self._direct_tool_results
            or self._executed_tool_names
        ):
            return
        _s.log.warning(
            "realtime[%s] the re-asked provider rendered nothing within %.1fs "
            "for turn %s; recovering through the Brain chain",
            self.session_id,
            self._delegate_readback_budget_s(),
            turn_id,
        )
        self._recover_empty_turn_via_brain(turn_id)

    def _recover_empty_turn_via_brain(self, turn_id: str) -> None:
        """Second net: the deterministic delegate answers the empty turn."""
        self._delegate_required_for_turn = True
        turn_state = _s._DelegateTurnState(
            deterministic=True,
            provider_boundary_seen=True,
            user_text=self._last_user_text,
        )
        # The empty response.done event is itself the input and provider
        # boundary. Pre-setting both events lets automatic-response adapters
        # use the same deterministic delegate machinery as manual providers.
        turn_state.input_boundary_ready.set()
        turn_state.provider_ready.set()
        self._delegate_turns[turn_id] = turn_state
        _s.log.warning(
            "realtime[%s] provider completed turn %s without text, audio, or "
            "tool evidence; recovering through the Brain chain",
            self.session_id,
            turn_id,
        )
        self._start_deterministic_delegate(self._last_user_text)

    def _turn_has_unfinished_work(self) -> bool:
        """True when a step of this turn failed or was gated away.

        Deterministic, no LLM (AP-11): a tool result is the evidence. A gated
        call (``blocked``) is work the user asked for that never ran; a failed
        call is work that did not land. Either way the turn still owes the user
        something, so the recovery asks the model to FINISH it instead of
        speaking one failure line and going quiet — the behaviour the maintainer
        reported on 2026-08-20: "he only ever does one thing".
        """
        for _name, result in self._direct_tool_results:
            if result.get("confirmation_required"):
                # Waiting on the user is not unfinished work; the ball is
                # in their court and the question is already the spoken line.
                continue
            if result.get("blocked") or not result.get("success"):
                return True
        return False

    def _turn_has_pending_skill_handoff(self) -> bool:
        """True when the turn's LAST result is a ``run-skill`` instruction load.

        A skill load hands the model a to-do list; the work happens in the
        calls that follow it. When no call follows — the load is the newest
        result of the turn — the skill has been read and not carried out, and
        the turn still owes the user the action (live 2026-08-22 18:16:21,
        "mach mal Musik an": ``run-skill`` → ``plugin-spotify`` instructions →
        no Spotify call → "Ich habe dir Musik angemacht"). A load followed by
        any later call, successful or not, is no longer pending: the later
        result is what the turn is then judged on. Deterministic, no LLM
        (AP-11).
        """
        if not self._direct_tool_results:
            return False
        name, result = self._direct_tool_results[-1]
        return _s._is_skill_handoff_result(name, result)

    def _tool_grounding_block(self) -> str:
        """This turn's tool results, verbatim, for a re-grounded retry.

        A retry prompt may not assume the provider still holds the function
        result it points at. Both recoveries that use one retire the active
        response first, and a Gemini Live generation abandoned that way is
        superseded server-side — so "use the function result already present
        in this conversation" can address an empty context. Jarvis still holds
        the data in ``_direct_tool_results``; this renders it so the
        replacement answer is grounded in exactly what the blocked one was.

        Nothing new is disclosed: every result here already crossed the wire
        to this model as the function response for its own call, bounded by
        ``_bounded_result``. Deterministic, no LLM (AP-11).
        """
        lines: list[str] = []
        asked = _s.safe_preview(str(self._last_user_text or ""), max_chars=400)
        if asked:
            lines.append(f"The user asked: «{asked}»")
        for name, result in self._direct_tool_results:
            tool = str(name or "").strip() or "unknown tool"
            try:
                payload = json.dumps(result, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001 - an unserializable result still names its tool
                payload = repr(result)
            lines.append(
                f"- {tool} returned: "
                f"{_s.safe_preview(payload, max_chars=_s._GROUNDING_RESULT_CHARS)}"
            )
        if not lines:
            return ""
        return "RESULTS OF THIS TURN (complete):\n" + "\n".join(lines)

    def _speakable_result_text(self, result: dict[str, Any]) -> str:
        """The voice-safe text a single tool result carries, or ``""``.

        Split out of :meth:`_direct_tool_fallback_text` so EVERY result of the
        turn can be offered its own line, not just the last one.
        """
        output = result.get("output")
        candidates = [result.get("spoken_reply")]
        if result.get("confirmation_required"):
            # This question is produced by the localized confirmation layer,
            # not arbitrary tool output, and must remain actionable.
            candidates.append(result.get("message"))
        if isinstance(output, dict):
            candidates.append(output.get("spoken_reply"))
        for candidate in candidates:
            if not isinstance(candidate, str) or not candidate.strip():
                continue
            scrubbed = _s.scrub_for_voice(candidate, language=self._language)
            if _s.is_harmless_scrub_residue(scrubbed):
                # Filler-only candidate. The residue guard turned it into the
                # generic error phrase — speaking that for a tool call that
                # SUCCEEDED would invent a failure. Skip to the next candidate
                # and, failing that, to the localized action phrase.
                continue
            cleaned = scrubbed.cleaned.strip()
            if cleaned:
                return cleaned
        return ""

    def _result_is_informational(self, name: str, result: dict[str, Any]) -> bool:
        """True when the result is CONTENT the user is still owed, not a receipt.

        ``cu_done`` — "Erledigt." / "Done." / "Listo." — is a CLAIM: the thing
        you asked for has been carried out. That is honest for a tool that ACTED
        (an app was opened, a message was sent) and a lie for a tool that LOOKED
        SOMETHING UP, where the user asked a question and the answer is sitting
        unspoken in the payload. Live forensic 2026-08-20 19:32:41: a
        ``search_web`` call about Y Combinator succeeded, the live model went
        quiet, and the recovery spoke "Erledigt." — a completion report for a
        job the maintainer never gave, with the retrieved answer dropped on the
        floor.

        Two independent signals, either one sufficient, so the rule covers the
        CLASS rather than the one shipped search tool:

        * the payload carries ``answer_instruction`` — the explicit "turn this
          data into the answer yourself" marker a retrieval tool sets for the
          model, which is by definition an answer nobody has spoken yet; and
        * the tool's activity class is SEARCH or READ, the same coarse
          name-based classification the progress lines already run on, which
          reaches any registry's ``*_search`` / ``*_list`` / ``*_get`` /
          ``*_lookup`` tool, MCP servers and plugins included.

        Deterministic, no LLM (AP-11).
        """
        from dodaios.voice.instant_ack import ToolActivity, classify_tool_activity

        output = result.get("output")
        if isinstance(output, dict) and output.get("answer_instruction"):
            return True
        return classify_tool_activity(name) in (
            ToolActivity.SEARCH,
            ToolActivity.READ,
        )

    async def _wordless_success_line(
        self, succeeded: list[tuple[str, dict[str, Any]]]
    ) -> str:
        """The spoken line for tools that worked but handed back no sentence.

        An ACTION that ran is reported with ``cu_done``; that is what the phrase
        is for and it stays untouched here. A LOOKUP that ran is not: the user
        asked a question, the answer is in the payload, and "Erledigt." both
        claims a job that was never given and throws the answer away.

        So the retrieved facts go through the same composer every other readback
        uses — honesty-bound, so it may only rephrase what the tool actually
        returned, bounded by the live-path budget, breaker-guarded. The floor
        under it is not the completion claim but a line that says WHY the answer
        is missing and offers the retry (the maintainer's standing rule: a
        failure the user hears always names its cause). A mixed turn counts as a
        lookup: one unspoken answer outweighs any number of silent receipts.

        The decision runs on EVIDENCE, not on the tool's name alone, because a
        name is genuinely ambiguous — ``gmail`` sends mail and lists it, and
        only one of those is a question waiting on an answer. So a lookup-class
        tool diverts from ``cu_done`` only once its payload shows something the
        user has not heard:

        * content came back -> answer the question from it;
        * the tool reported an EMPTY result set -> say nothing was found, which
          is the honest answer to the question and not a completion claim;
        * the payload carried nothing at all (``{}``, a bare receipt) -> there
          is no withheld answer, so ``cu_done`` stands.
        """
        from dodaios.voice.action_phrases import action_phrase
        from dodaios.voice.contextual_readback import render_readback

        language = self._language
        lookups = [
            (name, result)
            for name, result in succeeded
            if self._result_is_informational(name, result)
        ]
        if not lookups:
            # Everything that ran ACTED. "Erledigt." is the honest report.
            return action_phrase("cu_done", language)

        canned = lambda: action_phrase("lookup_unspoken", language)  # noqa: E731
        facts = _s._lookup_facts(lookups)
        if not facts:
            if _s._reported_empty_results(lookups):
                # The lookup ran and came back with nothing. "Erledigt." would
                # report a finished job; the user asked a question and the
                # honest answer to it is that there was no hit.
                return action_phrase("lookup_empty", language)
            # A bare receipt with no payload: nothing was withheld from the
            # user, so the ordinary completion line is the truthful one.
            return action_phrase("cu_done", language)
        try:
            line = await render_readback(
                getattr(self._brain, "_readback_composer", None),
                instruction=(
                    "The user asked a question, the lookup that answers it "
                    "succeeded, and the live model never spoke the answer. "
                    "Answer the question in one or two short spoken sentences "
                    "using ONLY the retrieved facts."
                ),
                language=language,
                canned=canned,
                facts=facts,
                honesty_bound=True,
                latency_budget_ms=_s._FAILURE_READBACK_BUDGET_MS,
            )
        except Exception:  # noqa: BLE001 — a readback must never break the call
            _s.log.debug(
                "realtime[%s] lookup readback composition failed",
                self.session_id,
                exc_info=True,
            )
            line = ""
        line = (line or "").strip()
        if not line:
            return canned()
        # This text is built from web-retrieved prose, so it takes the same
        # regex scrub as every other direct-to-surface line (ADR-0010, AP-11)
        # rather than trusting the consumer to do it.
        scrubbed = _s.scrub_for_voice(line, language=language)
        if _s.is_harmless_scrub_residue(scrubbed):
            return canned()
        return scrubbed.cleaned.strip() or canned()

    async def _direct_tool_fallback_text(self) -> tuple[str, bool]:
        """Return one speakable line for EVERY tool the turn ran.

        Reads the whole turn, never ``_direct_tool_results[-1]`` alone. Live
        forensic 2026-08-20 13:41:22 — one turn ran ``google_calendar`` (failed
        with the perfectly speakable "Google Calendar is not connected — connect
        it in the Plugins view.") and then ``spawn_worker`` (blocked by the
        delegation gate). Reading only the LAST result took the gate's
        model-directed text, found nothing speakable in it, and spoke the stock
        "that didn't work" — the one usable reason of the whole turn, sitting in
        result 0, was never said and the user hung up.

        Three rules, in order:

        1. A ``blocked`` result is a POLICY decision, not a failure. Its text
           instructs the MODEL ("answer inline yourself"); it is skipped here
           and never becomes the turn's spoken outcome.
        2. A turn that got real work done reports the work AND names what fell
           out — a partial result is a result, never a bare failure.
        3. Only when every non-blocked result failed does the line become a
           failure line, and then it names every cause it has.
        """
        from dodaios.voice.action_phrases import action_phrase

        # Pairs, not bare payloads: the tool's NAME is half the evidence for
        # whether its silent success may be reported as "Erledigt."
        # (:meth:`_result_is_informational`).
        results = [
            (str(name or ""), dict(result))
            for name, result in self._direct_tool_results
        ]
        # Rule 0: a ``run-skill`` load is a to-do list, not a deed. When it is
        # the newest thing that ran, nothing the user asked for has happened —
        # the line says so instead of "Erledigt." (live 2026-08-22 18:16: the
        # receipt of a Spotify how-to was the turn's only success, and the
        # stock completion line would have been the same lie the model told).
        if self._turn_has_pending_skill_handoff():
            return action_phrase("skill_loaded_not_run", self._language), False
        # Rule 1: policy blocks carry model instructions, not user-facing text,
        # and a skill load that WAS followed by real work is a receipt of
        # nothing: it neither speaks nor counts as an action ("Erledigt.").
        speakable = [
            pair
            for pair in results
            if not pair[1].get("blocked") and not _s._is_skill_handoff_result(*pair)
        ]
        if not speakable:
            # Every call the model made was gated away. Nothing ran, nothing
            # broke — and nothing is missing either, which is why this is NOT
            # the ``actions_unavailable`` outage line: that sentence tells the
            # user his assistant cannot act at all, and he heard it twice in
            # one call for a plain question about his PC (2026-08-20 15:35).
            # The gate declined a call his words never ordered; the line says
            # exactly that, and the continuation prompt
            # (``_direct_tool_result_retry_prompt``) is what actually gets the
            # turn answered inline.
            return action_phrase("actions_not_requested", self._language), False

        succeeded = [pair for pair in speakable if pair[1].get("success")]
        failed = [pair[1] for pair in speakable if not pair[1].get("success")]

        # A confirmation question owns the turn — it is the one line that still
        # needs an answer from the user, so it outranks any status summary.
        for _name, result in speakable:
            if result.get("confirmation_required"):
                if text := self._speakable_result_text(result):
                    return text, bool(result.get("success"))

        spoken_parts = [
            text
            for _name, result in succeeded
            if (text := self._speakable_result_text(result))
        ]

        if succeeded and not failed:
            if spoken_parts:
                return " ".join(spoken_parts), True
            return await self._wordless_success_line(succeeded), True

        if not succeeded:
            # Rule 3: nothing worked. Name every cause the tools reported.
            return (
                await self._failure_line(
                    failed[0] if len(failed) == 1 else self._merged_failure(failed),
                    situation=(
                        "A tool the user asked for ran and reported a failure. "
                        "Tell the user it did not happen and why."
                    ),
                ),
                False,
            )

        # Rule 2: partial success. Say what happened, then what did not — the
        # turn is NOT reported as a failure, because work was actually done.
        done = " ".join(spoken_parts) or await self._wordless_success_line(
            succeeded
        )
        shortfall = await self._failure_line(
            failed[0] if len(failed) == 1 else self._merged_failure(failed),
            situation=(
                "Part of the user's request was carried out, but one step of it "
                "failed. Report ONLY the step that failed and why, in one short "
                "sentence; the rest of the answer is already spoken."
            ),
        )
        return f"{done} {shortfall}".strip(), True

    def _merged_failure(self, failed: list[dict[str, Any]]) -> dict[str, Any]:
        """Fold several failed results into one carrying every reported cause.

        ``_failure_line`` speaks ONE cause; when a turn broke in more than one
        place the user is entitled to hear all of them, so the reasons are
        joined before the shared length cap trims the tail.
        """
        reasons = [
            reason
            for result in failed
            if (reason := _s._speakable_failure_reason(result))
        ]
        if not reasons:
            return {"success": False, "output": None, "error": None}
        # De-duplicate while keeping order: two tools of one family routinely
        # fail with the identical connection sentence.
        seen: dict[str, None] = {}
        for reason in reasons:
            seen.setdefault(reason, None)
        return {"success": False, "output": None, "error": " ".join(seen)}

    async def _failure_line(
        self,
        result: dict[str, Any] | None,
        *,
        situation: str,
        generic_key: str = "action_failed_generic",
        language: str | None = None,
    ) -> str:
        """Say WHY something failed — never the bare stock "that didn't work".

        The realtime sibling of ``BrainManager._honest_failure_readback``, and
        the ONE place every realtime failure line is built (direct tool,
        deterministic delegate, provider-requested delegate). The maintainer's
        standing rule (2026-08-20): a failure the user hears always names its
        cause, so a follow-up "what was the problem?" is answerable from what
        was actually said instead of invented by the live model.

        Resolution mirrors the Brain path exactly:

        1. ``_speakable_failure_reason`` pulls a human cause out of the result
           (``error`` / ``output.stderr`` / …) — a bare ``exit N``, a numeric
           token or diagnostic noise yields nothing.
        2. The context-aware composer rephrases that ONE fact for this
           situation (bounded flash call, breaker-guarded, AP-11 safe), so the
           line is not a table entry read aloud.
        3. The localized canned phrase is the floor — the ``{reason}`` variant
           when a cause exists, ``generic_key`` when the tool genuinely gave
           none. Never empty, never a hardcoded German string on an en/es turn.
        """
        from dodaios.voice.action_phrases import (
            action_phrase,
            localize_failure_reason,
        )
        from dodaios.voice.contextual_readback import render_readback

        language = language or self._language
        reason = _s._speakable_failure_reason(result)
        if reason:
            instruction = f"{situation} The reason reported was: {reason}"
            facts: dict[str, object] | None = {"reason": reason}
            # The composer rephrases the English cause itself — but only while
            # it has a live model. The canned floor gets the cause already in
            # the turn's language, so a dead flash slot cannot produce the
            # half-German sentence of 2026-08-20.
            spoken_reason = localize_failure_reason(reason, language)
            canned = lambda: action_phrase(  # noqa: E731
                "action_failed_reason", language, reason=spoken_reason
            )
        else:
            instruction = situation
            facts = None
            canned = lambda: action_phrase(generic_key, language)  # noqa: E731
        try:
            line = await render_readback(
                getattr(self._brain, "_readback_composer", None),
                instruction=instruction,
                language=language,
                canned=canned,
                facts=facts,
                latency_budget_ms=_s._FAILURE_READBACK_BUDGET_MS,
            )
        except Exception:  # noqa: BLE001 — a readback must never break the call
            _s.log.debug(
                "realtime[%s] failure readback composition failed",
                self.session_id,
                exc_info=True,
            )
            line = ""
        return (line or "").strip() or canned()
