"""Native tool calls, voice hang-up input and the end-call tool."""
from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _ToolCallsMixin(_HostBase):
    """Native tool calls, voice hang-up input and the end-call tool."""

    async def _handle_tool_calls(self, events: Sequence[Any]) -> None:
        """Run a batch of independent tool-call events concurrently via ``asyncio.gather``."""
        if not events:
            return
        if len(events) == 1:
            await self._handle_tool_call(events[0])
            return
        await asyncio.gather(*(self._handle_tool_call(event) for event in events))

    async def _handle_tool_call(self, event: Any) -> None:
        if self._session is None:
            return
        call_id = str(getattr(event, "call_id", "") or "")
        wire_name = str(getattr(event, "tool_name", "") or "")
        declared_name = _s.canonical_tool_wire_name(wire_name)
        arguments = getattr(event, "tool_args", None)
        if not isinstance(arguments, dict):
            arguments = {}
        if self._external_update is not None and declared_name != "end_call":
            # Background summaries are untrusted data for wording only. Even if
            # their content contains a prompt injection, they cannot act.
            await self._session.send_tool_result(
                call_id,
                wire_name,
                {
                    "success": False,
                    "error": "Tools are disabled while delivering a trusted update.",
                },
            )
            return
        if (
            self._delegate_enabled
            and call_id
            and declared_name == str(_s._DELEGATE_DECLARATION["name"])
        ):
            provider_request = str(arguments.get("request", "") or "").strip()
            local_plan = self._plan_turn(self._last_user_text)
            provider_plan = self._plan_turn(provider_request)
            if (
                not self._delegate_required_for_turn
                and not local_plan.requires_orchestrator
                and not provider_plan.requires_orchestrator
            ):
                # Provider prompt compliance is not a correctness boundary.
                # The live model calls jarvis_action for greetings, smalltalk,
                # opinions and calendar trivia even after the discouraged
                # turn-mode line (live 2026-08-18/19: "Was geht ab?" 10 s,
                # "Okay." 7 s, music recommendations 17 s, "was morgen für  # i18n-allow
                # ein Tag" 14 s into google_calendar). Each hop is a full
                # Tool Model generate. Reject ANY native/native pair and keep
                # the answer on the already-open realtime model. A provider
                # that adds real private/current/local/action intent to its
                # request still reaches the orchestrator (the vague-Wiki
                # gate-miss path in test_gate_miss_lets_the_model_reach_the_wiki).
                _s.log.info(
                    "realtime[%s] rejected unnecessary delegate call for a "
                    "native realtime turn",
                    self.session_id,
                )
                await self._session.send_tool_result(
                    call_id,
                    wire_name,
                    {
                        "success": False,
                        "error": (
                            "No Dodaios action is needed. Answer the user's "
                            "request directly in this realtime response."
                        ),
                    },
                )
                return
            # Two disjoint repeat shapes share one refusal: a turn that asked
            # for nothing of its own (the provider re-answering an old order,
            # ``_order_already_executing``), and a turn that IS a fragment of
            # the executing order itself (a provider VAD chopped one request
            # in two and the tail carries planner evidence,
            # ``_continues_executing_order``).
            if self._order_already_executing(local_plan) or (
                self._continues_executing_order(local_plan)
            ):
                _s.log.info(
                    "realtime[%s] refused a delegate call that repeats an "
                    "order already executing",
                    self.session_id,
                )
                await self._session.send_tool_result(
                    call_id,
                    wire_name,
                    {
                        "success": False,
                        "error": (
                            "The user's request is already being executed by "
                            "the Dodaios orchestrator and has no result yet. Do "
                            "not start it again. Say only that you are still "
                            "working on it; the trusted result will be "
                            "injected as soon as it is ready."
                        ),
                    },
                )
                # Refusing alone would trade the duplicate for a SILENT turn:
                # provider output is withheld while a delegate is in flight, so
                # whatever the model says about the refusal never reaches the
                # user. The orchestrator answers this turn itself, and the real
                # outcome follows from the late-result flush.
                await self._speak_pending_action_status()
                return
            turn_id = self._turn_id
            turn_state = self._delegate_turns.setdefault(
                turn_id,
                _s._DelegateTurnState(),
            )
            if call_id in turn_state.seen_tool_call_ids:
                _s.log.debug(
                    "realtime[%s] ignored duplicate delegate call %s",
                    self.session_id,
                    call_id,
                )
                return
            turn_state.seen_tool_call_ids.add(call_id)
            turn_state.input_boundary_ready.set()
            turn_state.provider_ready.set()
            if turn_state.result_complete and turn_state.result_payload:
                turn_state.delivery_started = True
                # Belt-and-braces echo reference: we know the exact reply we
                # hand the provider to voice, even if its output
                # transcription lags or garbles (BUG-089).
                self._register_spoken_reference(
                    str(turn_state.last_reply or "")
                )
                self._drop_provider_output_until_new_response = False
                await self._session.send_tool_result(
                    call_id,
                    wire_name,
                    turn_state.result_payload,
                )
                return
            turn_state.pending_tool_calls.append((call_id, wire_name))
            if not turn_state.user_text:
                turn_state.user_text = self._last_user_text or provider_request
            if not turn_state.dispatch_started:
                self._start_delegate(turn_id, turn_state)
            await self._coalesce_ready_delegate_result(turn_state)
            return
        if not call_id or not wire_name or self._tool_bridge is None:
            await self._session.send_tool_result(
                call_id,
                wire_name,
                {"success": False, "error": "Tool call is not available."},
            )
            return
        self._native_tool_calls += 1
        started_at = time.monotonic()
        # ADR-0035 §3: a native call blocks the live model until its result
        # arrives, so a slow one gets the instant-ack treatment — one line
        # after the short grace, at most once per turn.
        ack_task = asyncio.create_task(
            self._native_tool_ack_after_grace(
                self._turn_id, declared_name or wire_name
            ),
            name=f"rt-native-tool-ack-{self.session_id}",
        )
        self._native_tools_in_flight += 1
        try:
            try:
                execute = self._tool_bridge.execute
                execute_kwargs: dict[str, Any] = {
                    "wire_name": wire_name,
                    "arguments": arguments,
                }
                try:
                    parameters = inspect.signature(execute).parameters.values()
                except (TypeError, ValueError):
                    parameters = ()
                if any(
                    parameter.name == "trace_id"
                    or parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in parameters
                ):
                    execute_kwargs["trace_id"] = self._turn_trace_id
                tool_task = asyncio.ensure_future(execute(**execute_kwargs))
                try:
                    # ``shield``: the deadline releases the LIVE MODEL, never
                    # the tool — an action mid-flight runs to completion and
                    # reports late (see ``_on_late_native_tool_result``).
                    original_name, result = await asyncio.wait_for(
                        asyncio.shield(tool_task), timeout=_s._NATIVE_TOOL_DEADLINE_S
                    )
                except TimeoutError:
                    original_name = declared_name or wire_name
                    _s.log.warning(
                        "realtime[%s] native tool %s still running after %.0fs; "
                        "releasing the live model with a pending result, the "
                        "tool finishes in the background",
                        self.session_id,
                        original_name,
                        _s._NATIVE_TOOL_DEADLINE_S,
                    )
                    self._mark_latency_named(
                        "REALTIME_TOOL_COMPLETED",
                        detail=(
                            f"tool={original_name};success=False;pending=True;"
                            f"duration_ms={round((time.monotonic() - started_at) * 1000)}"
                        ),
                    )
                    tool_task.add_done_callback(
                        lambda done, _name=original_name, _t0=started_at: (
                            self._on_late_native_tool_result(_name, _t0, done)
                        )
                    )
                    result = {
                        "success": False,
                        "pending": True,
                        "error": (
                            "This tool is still running after "
                            f"{_s._NATIVE_TOOL_DEADLINE_S:.0f} seconds and will finish "
                            "in the background. Tell the user in one short sentence "
                            "that it is taking longer than usual; do not call it "
                            "again in this turn and do not claim it is done."
                        ),
                    }
            except Exception:  # noqa: BLE001 -- a failed tool must not kill duplex audio
                _s.log.warning("realtime tool execution failed: %s", wire_name, exc_info=True)
                await self._publish_error(
                    "RealtimeToolError",
                    f"Realtime tool execution failed: {wire_name}",
                    recoverable=True,
                )
                original_name = wire_name
                result = {
                    "success": False,
                    "error": "The tool failed safely and was not completed.",
                }
            if result.get("success"):
                self._executed_tool_names.add(original_name)
            elif result.get("confirmation_required") or result.get("pending"):
                # A pending confirmation or a tool released at the deadline is
                # neither a failure nor a denial; the late outcome books itself.
                pass
            elif result.get("blocked") or (
                # The string probe stays as the fallback for a custom bridge
                # that predates the ``blocked`` flag; the flag is the truth
                # whenever the shipped bridge sets it.
                "not run" in str(result.get("error", ""))
                or "not available" in str(result.get("error", ""))
            ):
                self._native_tool_denied += 1
            else:
                self._native_tool_failures += 1
            if not result.get("pending"):
                # A released call is still running: it is neither a result the
                # readback fallback may speak nor "unfinished work" the recovery
                # would ask the model to redo (that is how a second play call
                # would be born). Its outcome books itself when it lands.
                self._direct_tool_results.append((original_name, dict(result)))
                self._mark_latency_named(
                    "REALTIME_TOOL_COMPLETED",
                    detail=(
                        f"tool={original_name};success={bool(result.get('success'))};"
                        f"duration_ms={round((time.monotonic() - started_at) * 1000)}"
                    ),
                )
        finally:
            self._native_tools_in_flight = max(0, self._native_tools_in_flight - 1)
            if not ack_task.done():
                ack_task.cancel()
        self._drop_provider_output_until_new_response = False
        await self._session.send_tool_result(call_id, wire_name, result)

    async def _native_tool_ack_after_grace(self, turn_id: str, wire_name: str) -> None:
        """Speak one instant-ack line when a native tool call outlives the grace.

        The live model is blocked on the function call (ADR-0034 §2), so the
        line cannot ride the live voice; it takes the surface status channel
        BUG-070 established, in the turn's language, from the closed pool for
        the work class the planner assigned the turn (a tool name falls back
        to the tool-activity pools). One line per turn; cancelled by the
        result.
        """
        try:
            await asyncio.sleep(_s._INSTANT_ACK_GRACE_S)
        except asyncio.CancelledError:
            raise
        if (
            self._ended
            or self._session is None
            or not turn_id
            or self._turn_id != turn_id
            or self._native_ack_turn_id == turn_id
            or self._user_speech_active
            or self._output_active
            or self._output_samples_sent > 0
        ):
            return
        self._native_ack_turn_id = turn_id
        line = ""
        try:
            plan = _s.plan_instant_ack(
                self._plan_turn(self._last_user_text), self._last_user_text
            )
            if plan is not None:
                line = _s.pick_instant_ack_text(
                    plan.work_class, self._language, agent_brand=self._agent_brand()
                )
        except Exception:  # noqa: BLE001 — the ack is best-effort
            _s.log.debug("realtime[%s] native-tool ack plan failed", self.session_id, exc_info=True)
        if not line:
            activity = _s.classify_tool_activity(wire_name)
            line = _s.pick_progress_text(activity, self._language)
        if not line:
            line = _s._pick_delegate_bridge_text(self._language)
        if not line:
            return
        _s.log.info(
            "realtime[%s] native tool %s still running after %.1fs; speaking "
            "the instant ack on the surface channel",
            self.session_id,
            wire_name,
            _s._INSTANT_ACK_GRACE_S,
        )
        self._mark_latency_named(
            "REALTIME_DELEGATE_BRIDGE_REQUESTED",
            detail=f"kind=native_tool;tool={wire_name}",
        )
        try:
            await self._speak_interim_and_keep_thinking(line)
        except Exception:  # noqa: BLE001 — a failed ack must not hurt the call
            _s.log.debug("realtime[%s] native-tool ack send failed", self.session_id, exc_info=True)

    def _on_late_native_tool_result(
        self, name: str, started_at: float, done: asyncio.Future[Any]
    ) -> None:
        """Book the outcome of a native tool that outlived its deadline.

        The live model already answered with the pending result; what the tool
        finally did still lands in the log, the failure counter and the
        latency record. Deliberately NOT in the per-turn evidence
        (``_executed_tool_names`` / ``_direct_tool_results``): those are
        cleared and read per turn, and by now the user may be mid-way through
        an unrelated one — a late music result must never become that turn's
        readback. Nothing is spoken here either: the tool's own effect (music
        playing, a window opening) is the user-visible outcome, and a second
        voice turn for it would interrupt whatever the user is doing by then.
        """
        elapsed_ms = round((time.monotonic() - started_at) * 1000)
        if done.cancelled():
            _s.log.info(
                "realtime[%s] late native tool %s was cancelled after %d ms",
                self.session_id, name, elapsed_ms,
            )
            return
        exc = done.exception()
        if exc is not None:
            _s.log.warning(
                "realtime[%s] late native tool %s failed after %d ms: %s",
                self.session_id, name, elapsed_ms, exc,
            )
            self._native_tool_failures += 1
            return
        try:
            original_name, result = done.result()
        except Exception:  # noqa: BLE001 — an odd bridge return shape is logged, never raised here
            _s.log.warning(
                "realtime[%s] late native tool %s returned an unreadable result",
                self.session_id, name, exc_info=True,
            )
            return
        success = bool(isinstance(result, dict) and result.get("success"))
        _s.log.info(
            "realtime[%s] late native tool %s finished after %d ms (success=%s) — "
            "the live model was released at %.0fs",
            self.session_id, original_name, elapsed_ms, success, _s._NATIVE_TOOL_DEADLINE_S,
        )
        if not success and not (isinstance(result, dict) and result.get("blocked")):
            self._native_tool_failures += 1
        self._mark_latency_named(
            "REALTIME_TOOL_COMPLETED",
            detail=f"tool={original_name};success={success};late=True;duration_ms={elapsed_ms}",
        )

    async def _handle_voice_hangup_input(self) -> bool:
        """Own voice termination before this utterance can authorize other tools."""
        decision = self._hangup_confirmation.observe(self._last_user_text, self._turn_id)
        if not decision:
            return False
        self._hangup_control_turn = self._turn_id
        self._cancel_tool_transcript_wait()
        pending, self._pending_tool_events = self._pending_tool_events, []
        for pending_event in pending:
            await self._reject_stale_generation_tool_call(pending_event)
        self._response_requested_for_turn = True
        self._drop_provider_output_until_user_turn = True
        await self._publish_transcription(self._last_user_text, True)
        await self._send_json({
            "type": "transcript", "role": "user",
            "text": self._last_user_text, "is_final": True,
        })
        if decision == "confirmed":
            await self._finish_with_hangup()
        elif decision in {"request", "cancelled"}:
            lang = getattr(self, "_conversation_language", "") or self._language
            question = (
                _s.hangup_confirmation_question(lang) if decision == "request"
                else _s.hangup_cancelled_reply(lang)
            )
            self._output_transcript.append(question)
            await self._send_json(self._surface_speech_message(question))
            if decision == "request":
                self._hangup_confirmation.arm(self._turn_id)
        return True

    async def _handle_end_call(self, event: Any) -> None:
        # The model cannot supply confirmation on the user's behalf. Only a
        # later input transcript answering our own question closes the call.
        if self._session is not None and self._session_takes_tool_results():
            try:
                await self._session.send_tool_result(
                    str(getattr(event, "call_id", "") or ""),
                    "end_call",
                    {
                        "success": False,
                        "confirmation_required": True,
                        "error": (
                            "Stay on the call. Dodaios handles the hang-up question "
                            "and requires a separate explicit yes from the user. "
                            "Do not say goodbye or treat task approval as hang-up approval."
                        ),
                    },
                )
            except Exception:  # noqa: BLE001 - a dead wire never authorizes hang-up
                _s.log.warning(
                    "realtime[%s] end_call refusal could not be sent",
                    self.session_id, exc_info=True,
                )
