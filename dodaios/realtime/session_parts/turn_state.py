"""Turn start and completion, output reset, history seed and the tool declaration budget."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _TurnStateMixin(_HostBase):
    """Turn start and completion, output reset, history seed and the tool declaration budget."""

    async def _begin_user_speech_turn(self) -> None:
        """Close an interrupted reply before the next transcript opens a turn.

        Deliberately decides NOTHING about withholding or draining: every
        caller invokes ``_barge_in`` right after this, and that method is the
        one owner of the "is there a reply to cut" decision. A second copy of
        that decision here is exactly how a conditional fix became a no-op
        (2dff5890 → independent review W1).
        """
        if self._turn_id and self._turn_has_activity():
            self._mark_latency_named(
                "REALTIME_CANCEL",
                detail="reason=barge_in",
            )
            await self._publish_turn_completed()
        # Between this boundary and the transcript there is no open turn, yet the
        # user is audibly mid-utterance: no follow-up may take the floor here.
        self._user_speech_active = True

        # Do not open the next persisted turn on VAD alone. A cancelled provider
        # response can still emit response.done after barge-in; opening here would
        # let that stale completion close an empty new turn before its transcript.
        # The next transcript/audio/tool event opens the real turn instead.

    async def _publish_turn_started(self) -> None:
        if self._bus is None:
            return
        try:
            from dodaios.core.events import VoiceTurnStarted

            await self._bus.publish(
                VoiceTurnStarted(
                    **self._event_trace_kwargs(),
                    source_layer=f"realtime.{self.active_provider}",
                    session_id=self.session_id,
                    turn_id=self._turn_id,
                    turn_index=self._current_turn_index,
                )
            )
        except Exception:  # noqa: BLE001, S110
            pass

    async def _publish_turn_completed(self) -> None:
        if not self._turn_id:
            self._reset_turn_tracking()
            return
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
                self._turn_id,
            )
            self._last_user_text = self._last_user_text_preview
            self._last_user_text_preview = ""
        answer = "".join(self._output_transcript).strip()
        await self._close_reply_delta()
        delegate_state = self._delegate_turns.pop(self._turn_id, None)
        external_update = self._external_update
        if external_update is not None and delegate_state is not None:
            # A real user turn (delegate dispatch) ran inside what began as an
            # out-of-band readback turn — the readback was superseded (BUG-103).
            # Completing on the readback track here would publish the answer
            # the surface already spoke a second time and skip the turn's
            # ResponseGenerated/VoiceTurnCompleted record entirely.
            _s.log.info(
                "realtime[%s] out-of-band readback superseded by a user turn "
                "— completing on the user track",
                self.session_id,
            )
            external_update = None
        await self._check_readback_fidelity(answer, delegate_state, external_update)
        response_text = answer or (
            delegate_state.last_reply if delegate_state is not None else ""
        )
        turn_complete_phase = self._mark_latency_named(
            "REALTIME_TURN_COMPLETE",
            detail=f"hangup_reason={self._hangup_reason or 'none'}",
        )
        latency_total_ms = 0
        if self._latency_tracker is not None and turn_complete_phase is not None:
            latency_total_ms = int(
                self._latency_tracker.stages_snapshot().get(
                    turn_complete_phase,
                    0.0,
                )
            )
        if self._bus is not None:
            try:
                from dodaios.core.events import (
                    ResponseGenerated,
                    SpeechSpoken,
                    VoiceTurnCompleted,
                )

                await self._publish_live_usage()
                if external_update is not None:
                    # This was an out-of-band status/readback, not a user turn.
                    # Preserve the existing SpeechSpoken track while recording
                    # the wording the realtime model actually delivered.
                    spoken_text = answer or (
                        external_update.source_text
                        if self._output_samples_sent > 0
                        else ""
                    )
                    if spoken_text:
                        await self._bus.publish(
                            SpeechSpoken(
                                **self._event_trace_kwargs(),
                                source_layer=f"realtime.{self.active_provider}",
                                text=spoken_text,
                                language=external_update.language,
                                spoken_kind=external_update.spoken_kind,
                                detail=external_update.detail,
                            )
                        )
                else:
                    # A delegated BrainManager reply is an internal tool result,
                    # not the response the user heard. The session therefore owns
                    # the one public event for a delegated turn. When the realtime
                    # model emits no transcript, retain the completed delegate reply
                    # as a non-empty record while VoiceTurnCompleted stays literal.
                    if answer or delegate_state is not None:
                        await self._bus.publish(
                            ResponseGenerated(
                                **self._event_trace_kwargs(),
                                source_layer=f"realtime.{self.active_provider}",
                                text=response_text,
                                language=self._language,
                            )
                        )
                    if answer and self._output_samples_sent > 0:
                        await self._bus.publish(
                            SpeechSpoken(
                                **self._event_trace_kwargs(),
                                source_layer=f"realtime.{self.active_provider}",
                                text=answer,
                                language=self._language,
                                spoken_kind=_s.SPOKEN_KIND_REPLY,
                                # The session itself rendered this audio (guard
                                # above). Native generative audio is the PIN,
                                # not evidence the heard speaker matched it
                                # (BUG-086).
                                voice=self._active_voice or None,
                                voice_provider=self.active_provider,
                                voice_verified=False,
                            )
                        )
                    await self._bus.publish(
                        VoiceTurnCompleted(
                            **self._event_trace_kwargs(),
                            source_layer=f"realtime.{self.active_provider}",
                            session_id=self.session_id,
                            turn_id=self._turn_id,
                            user_text=self._last_user_text,
                            user_lang=self._language,
                            jarvis_text=answer,
                            jarvis_lang=self._language,
                            tier="realtime",
                            provider=self.active_provider,
                            model=self._active_model,
                            latency_total_ms=latency_total_ms,
                            tool_calls=tuple(sorted(self._executed_tool_names)),
                            # Only claim the session voice when the session
                            # actually rendered audio; a surface-TTS readback
                            # (provider produced no audio) reports its own
                            # voice through SpeechSpoken, which wins in the
                            # recorder.
                            voice=(
                                (self._active_voice or None)
                                if self._output_samples_sent > 0
                                else None
                            ),
                            voice_provider=(
                                self.active_provider
                                if self._output_samples_sent > 0
                                else None
                            ),
                        )
                    )
            except Exception:  # noqa: BLE001, S110
                pass
        if external_update is None:
            self._remember_delegate_turn(self._last_user_text, response_text)
            # An out-of-band update between turns must not clear an open
            # clarify question, so the flag is only re-evaluated for real
            # user turns.
            self._delegate_reply_awaits_answer = bool(
                delegate_state is not None
                and delegate_state.result_complete
                and (
                    delegate_state.last_reply.rstrip().endswith("?")
                    or response_text.rstrip().endswith("?")
                )
            )
        self._external_update = None
        self._reset_turn_tracking()

    def _reset_output_state(self, *, reason: str, provisional: bool = False) -> None:
        """Clear every per-response duplex flag — on EVERY path that ends one.

        Half-duplex mutes the microphone while ``_output_active`` stands
        (``handle_audio_frame``), and on a transport whose speech-start edges
        are derived from that same microphone the flag is SELF-SUSTAINING:
        while it is set, none of the events that would clear it can be
        observed. So this reset must never sit behind a condition. It used to:
        ``_complete_surface_turn`` returned early when the turn id had already
        been cleared by an earlier local boundary, skipping every line below
        and leaving the call permanently deaf with only the six-second
        half-duplex warning as a trace.

        The two ``_drop_provider_output_*`` flags are deliberately NOT cleared
        here: they exist to withhold a LATE provider rendering that arrives
        after its turn closed, so a turn boundary is precisely when they must
        survive. They are released by real user input and by the delivery
        paths that own them.

        ``provisional`` says the caller INFERRED the end locally instead of
        observing it. Such a reset still frees the microphone and every duplex
        flag — that part is always right — but it leaves the response itself
        re-adoptable, because a watchdog's patience is not evidence that the
        far end stopped talking.
        """
        if self._output_active or self._output_samples_sent:
            _s.log.debug(
                "realtime[%s] output state reset (%s)", self.session_id, reason
            )
        self._retire_active_provider_response(provisional=provisional)
        if self._gate.response_id:
            # The retired response can still OWN the scrub gate when its
            # boundary never arrived (e.g. the half-duplex emergency release
            # above, a transcript that stalled fail-closed): every boundary
            # path drains the gate before reaching here, so a binding that
            # survives to this reset is dead by construction. Left standing,
            # the NEXT response's begin_response would read as a
            # response_identity_mismatch hard leak and cancel the real answer
            # into the generic fallback. drain() is the gate's end-of-response
            # reset; it keeps an unplayed direct-speech clearance.
            self._gate.drain()
        self._output_active = False
        self._output_samples_sent = 0
        self._response_requested_for_turn = False
        self._user_speech_active = False
        self._half_duplex_muted_since = None
        self._half_duplex_mute_reported = 0.0

    async def _handle_local_output_failure(self, exc: BaseException) -> None:
        """A dead speaker is not a dead provider (BUG-108).

        Zero the heard-sample counter so this turn is not reported healthy,
        ask the surface to recover onto another output device, and speak an
        honest apology. Never rebuild the realtime websocket for this.
        """
        _s.log.warning(
            "realtime[%s] local speaker died (%s) — keeping the live provider",
            self.session_id,
            _s.safe_preview(exc, max_chars=200),
        )
        self._output_samples_sent = 0
        self._output_active = False
        await self._publish_error(
            "RealtimeLocalOutputError",
            _s.safe_preview(exc, max_chars=400) or "local speaker died",
            recoverable=True,
        )
        try:
            await self._send_json({"type": "output_recover"})
        except Exception:  # noqa: BLE001, S110 — recovery is best-effort
            pass
        phrase = _s._LOCAL_OUTPUT_FAILURE.get(
            self._language, _s._LOCAL_OUTPUT_FAILURE["en"]
        )
        try:
            await self._send_json(
                self._surface_speech_message(
                    phrase,
                    spoken_kind=_s.SPOKEN_KIND_REPLY,
                    detail=_s.safe_preview(exc, max_chars=200),
                )
            )
        except Exception as speak_exc:  # noqa: BLE001
            from dodaios.audio.player import is_local_output_error

            if not is_local_output_error(speak_exc):
                _s.log.warning(
                    "realtime[%s] speaker-failure apology failed: %s",
                    self.session_id,
                    _s.safe_preview(speak_exc, max_chars=200),
                )

    async def _complete_surface_turn(self) -> None:
        """Publish one idempotent surface boundary and reset turn state.

        Publishing needs a turn id; RESETTING never does (see
        ``_reset_output_state``).
        """
        # Drop any deferred VAD edge first. On the desktop
        # ``_send_json(turn_complete)`` blocks until the speaker queue
        # drains, and that silence is exactly what the settle task used
        # to treat as "the interrupt won" — it sent ``tts_cancel``
        # mid-drain (BUG-152).
        self._clear_deferred_interruption()
        if self._turn_id:
            try:
                await self._send_json({"type": "turn_complete"})
            except Exception as exc:  # noqa: BLE001 — speaker death is not transport death
                from dodaios.audio.player import is_local_output_error

                if not is_local_output_error(exc):
                    raise
                await self._handle_local_output_failure(exc)
            await self._publish_turn_completed()
        self._reset_output_state(reason="surface turn boundary")
        self._schedule_late_delegate_flush()

    def _remember_delegate_turn(self, user_text: str, assistant_text: str) -> None:
        """Keep only this live session's bounded context for later delegation."""

        def _bounded(text: str) -> str:
            cleaned = str(text or "").strip()
            if len(cleaned) <= _s._DELEGATE_HISTORY_MAX_CHARS:
                return cleaned
            half = _s._DELEGATE_HISTORY_MAX_CHARS // 2
            return f"{cleaned[:half]} … {cleaned[-half:]}"

        user = _bounded(user_text)
        assistant = _bounded(assistant_text)
        if user:
            self._delegate_history.append(_s.BrainMessage(role="user", content=user))
        if assistant:
            self._delegate_history.append(
                _s.BrainMessage(role="assistant", content=assistant)
            )
        self._delegate_history = self._delegate_history[
            -_s._DELEGATE_HISTORY_MAX_MESSAGES:
        ]
        # Keep the provider session's rebuild seed current (BUG-088): an
        # adapter that self-heals its transport internally (openai_realtime's
        # BUG-064 stack) restores this snapshot into the fresh connection so
        # the model keeps the call context. Optional capability, probed —
        # never a wire call, never required (AP-21).
        session = self._session
        set_snapshot = getattr(session, "set_history_snapshot", None)
        if callable(set_snapshot):
            try:
                set_snapshot(self._history_seed())
            except Exception:  # noqa: BLE001 — snapshot is best-effort
                _s.log.debug(
                    "realtime[%s] history snapshot update failed",
                    self.session_id,
                    exc_info=True,
                )

    def _history_seed(self) -> tuple[dict[str, str], ...]:
        """The bounded call transcript in provider-neutral seed form.

        Derived from the same ``_delegate_history`` that grounds delegated
        Brain turns, so both the native voice model (after a transport
        rebuild) and the delegate see one consistent view of the call.
        """
        return tuple(
            {"role": message.role, "text": str(message.content or "").strip()}
            for message in self._delegate_history
            if message.role in {"user", "assistant"}
            and str(message.content or "").strip()
        )

    def _reset_turn_tracking(self) -> None:
        # The stall watchdog belongs to exactly one turn. Cancelling it here —
        # the single choke point every boundary passes through — is what keeps
        # it from surviving into the next unit of work and aborting a fresh
        # answer (AP-19 / BUG-032).
        self._cancel_turn_stall_watchdog()
        retry_task = self._output_language_retry_task
        self._output_language_retry_task = None
        if retry_task is not None and not retry_task.done():
            retry_task.cancel()
        # A response held for the Thinking pause belongs to the turn that is
        # closing; the next turn's own final requests its own response.
        self._cancel_turn_pause_waiter()
        self._turn_id = ""
        self._turn_trace_id = None
        self._latency_tracker = None
        self._current_turn_index = -1
        self._last_user_text = ""
        self._last_user_text_preview = ""
        self._turn_memory_recall = ""
        self._turn_skill_directive = ""
        self._user_transcript_parts.clear()
        self._input_turn_observed = False
        self._output_transcript.clear()
        self._provider_output_probe = ""
        self._withheld_promise_parts.clear()
        self._cancel_promise_confirm()
        self._executed_tool_names.clear()
        self._direct_tool_results.clear()
        self._output_language_blocked_reply = ""
        self._surface_spoke_this_turn = False
        self._delegate_required_for_turn = False
        self._handoff_action_seen_for_turn = False
        self._deferred_provider_speech_start = False
        self._cancel_interruption_settle()
        self._scrub_cancelled_for_turn = False
        self._output_language_retry_attempted_for_turn = False
        self._output_language_retry_pending = False
        self._output_language_retry_requested = False
        self._embedded_silence_ms = 0.0

    @property
    def _hybrid_enabled(self) -> bool:
        """ADR-0035: the live model holds the catalog AND jarvis_action.

        ``getattr`` on purpose: directive tests build bare sessions without
        ``__init__`` and read the role/mode lines, which must then mean the
        classic delegate wording.
        """
        return bool(
            getattr(self, "_tool_mode", "") == "hybrid"
            and getattr(self, "_delegate_enabled", False)
        )

    def _declaration_budget_chars(self, provider: Any | None = None) -> int:
        """The native declaration budget in characters (ADR-0035 §4).

        The smaller of the config bound and a provider's own declared budget
        (``tool_declaration_budget_tokens``, a capability — AP-21); 0 =
        unbounded. With ``provider`` given, that ONE provider's budget counts;
        without it, every candidate's — the conservative first fit at
        construction time, before the call knows which provider answers.
        The per-provider fit is applied again at connect
        (:meth:`_fit_declaration_budget`): live 2026-08-22 a ``gemini-live``
        session, which declares no budget of its own, ran the whole call on
        the OpenAI fallback's 8 000 tokens and lost every first-party
        connector to it.
        """
        configured = int(
            getattr(
                getattr(self._config, "voice", None),
                "realtime_tool_declaration_budget_tokens",
                20_000,
            )
            or 0
        )
        budgets = [configured] if configured > 0 else []
        candidates = [provider] if provider is not None else list(self._providers)
        for candidate in candidates:
            declared = int(
                getattr(candidate, "tool_declaration_budget_tokens", 0) or 0
            )
            if declared > 0:
                budgets.append(declared)
        if not budgets:
            return 0
        return min(budgets) * 4

    def _fit_declaration_budget(self, provider: Any) -> None:
        """Re-trim the native tool set to the budget of the provider about to open.

        No-op unless hybrid mode has a bridge that can re-fit. Logs the new
        shape whenever the declared set actually changed, so a session log
        always shows the set the wire really carried (AP-30: a trimmed catalog
        looks exactly like a complete one).
        """
        bridge = self._tool_bridge
        refit = getattr(bridge, "set_declaration_budget", None)
        if bridge is None or not self._hybrid_enabled or not callable(refit):
            return
        budget = self._declaration_budget_chars(provider)
        try:
            changed = bool(refit(budget))
        except Exception:  # noqa: BLE001 — the first fit still stands
            _s.log.warning(
                "realtime[%s] declaration budget re-fit failed; keeping the "
                "conservative set",
                self.session_id,
                exc_info=True,
            )
            return
        if not changed:
            return
        dropped = tuple(getattr(bridge, "dropped_names", ()) or ())
        _s.log.info(
            "realtime[%s] tool set re-fit for %s: %d native tools (~%d tokens "
            "of a %d-token budget), %d over-budget name(s) reachable via "
            "jarvis_action%s",
            self.session_id,
            str(getattr(provider, "name", "") or "provider"),
            len(bridge.declarations),
            int(getattr(bridge, "declaration_chars", 0) or 0) // 4,
            budget // 4,
            len(dropped),
            f": {', '.join(dropped)}" if dropped else "",
        )

    def _declared_tools(self) -> tuple[dict[str, Any], ...]:
        if self._hybrid_enabled:
            native = (
                self._tool_bridge.declarations
                if self._tool_bridge is not None
                else ()
            )
            return (*native, _s._DELEGATE_DECLARATION_HYBRID, _s._END_CALL_DECLARATION)
        if self._delegate_enabled:
            return (_s._DELEGATE_DECLARATION, _s._END_CALL_DECLARATION)
        if self._tool_bridge is not None:
            return (*self._tool_bridge.declarations, _s._END_CALL_DECLARATION)
        return (_s._END_CALL_DECLARATION,)

    def _role_directive(self, *, provider: Any = None) -> str:
        """The model's standing job. Session-constant, never turn-scoped.

        Capability, not provider name (AP-21): a transport that cannot receive
        tool declarations must never be promised a callable function — the
        model can only "comply" by speaking the call.
        """
        target = provider if provider is not None else self._provider
        if not bool(getattr(target, "supports_direct_tools", True)):
            return _s._DELEGATE_ROLE_DIRECTIVE_HANDOFF
        if self._hybrid_enabled:
            return _s._HYBRID_ROLE_DIRECTIVE
        return _s._DELEGATE_ROLE_DIRECTIVE

    def _turn_mode_directive(
        self,
        *,
        delegate_required: bool = False,
        action_pending: bool = False,
        delegate_discouraged: bool = False,
        tools_expected: bool = False,
        provider: Any = None,
    ) -> str:
        """The ONE turn-scoped line, prefixed so it retracts the previous one.

        This is the only part of the tool directive a turn may move, and the
        only part that travels per turn. While delegation is on it is never
        empty: on an append-only steering channel an empty directive retracts
        nothing, so the previous turn's "do not answer at all" would keep
        standing over the model (RT-08).

        ``tools_expected`` is the hybrid-mode reading of a planner
        ``requires_orchestrator`` verdict (ADR-0035 §2): the live model holds
        the functions, so the turn is steered to call them now instead of
        being handed to the delegate.
        """
        if not self._delegate_enabled:
            return ""
        target = provider if provider is not None else self._provider
        native_tools = bool(getattr(target, "supports_direct_tools", True))
        hybrid = self._hybrid_enabled and native_tools
        if delegate_required:
            body = _s._DELEGATE_REQUIRED_DIRECTIVE
        elif action_pending:
            body = _s._DELEGATE_PENDING_DIRECTIVE
        elif hybrid and tools_expected:
            body = _s._HYBRID_TOOLS_EXPECTED_DIRECTIVE
        elif delegate_discouraged:
            if hybrid:
                body = _s._HYBRID_DISCOURAGED_DIRECTIVE
            else:
                body = (
                    _s._DELEGATE_DISCOURAGED_DIRECTIVE
                    if native_tools
                    else _s._DELEGATE_DISCOURAGED_DIRECTIVE_HANDOFF
                )
        elif hybrid:
            body = _s._HYBRID_TURN_NORMAL_DIRECTIVE
        else:
            body = _s._DELEGATE_TURN_NORMAL_DIRECTIVE
        return f"{_s._TURN_MODE_PREFIX}{body}"

    def _tool_directive(
        self,
        *,
        delegate_required: bool = False,
        action_pending: bool = False,
        delegate_discouraged: bool = False,
        tools_expected: bool = False,
        provider: Any = None,
    ) -> str:
        """Role plus this turn's mode line, for the full instruction block.

        Wholesale-replace transports (OpenAI) receive the whole block every
        turn, which is correct for them: they have no standing thread that an
        older text could contradict. A delta transport receives the role once
        at connect and only ``_turn_mode_directive`` per turn.
        """
        if self._delegate_enabled:
            role = self._role_directive(provider=provider)
            mode = self._turn_mode_directive(
                delegate_required=delegate_required,
                action_pending=action_pending,
                delegate_discouraged=delegate_discouraged,
                tools_expected=tools_expected,
                provider=provider,
            )
            return f"{role}\n\n{mode}" if mode else role
        if self._tool_bridge is not None:
            return _s._TOOL_ROLE_DIRECTIVE
        return ""
