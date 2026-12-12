"""Typing-only view of the host class for the mixins in this package.

The mixins read attributes that `RealtimeVoiceSession.__init__` sets and call methods
their sibling mixins define. This class declares them so the type checker sees them.
It is imported under `TYPE_CHECKING` only; at run time the mixins derive from
`object` and nothing here exists.
"""

from __future__ import annotations

import asyncio
from collections import Counter, deque
from collections.abc import Callable
from typing import Any

from dodaios.brain.turn_planner import TurnPlan
from dodaios.core.protocols import BrainMessage
from dodaios.realtime.audio import StreamingPcm16Resampler
from dodaios.realtime.scrub_gate import ScrubHoldGate
from dodaios.realtime.session import (
    _DelegateTurnState,
    _ExternalUpdateState,
    _LateDelegateResult,
    _LoopLagProbe,
    _PumpInputState,
    _PumpSignal,
)
from dodaios.speech.echo_guard import SelfEchoGuard
from dodaios.speech.hangup import HangupConfirmation
from dodaios.voice.instant_ack import InstantAckPlan
from dodaios.voice.parked_results import ParkedResult


class RealtimeHostState:
    """Attributes and cross-mixin methods of the host, typed for checking only."""

    is_realtime: bool
    _action_proposed_subscribed: bool
    _active_model: str
    _active_provider_response_id: str
    _active_requires_public_fact_grounding: bool
    _active_voice: str
    _adapter_diag_accum: Counter[str]
    _advised_reconnect_detail: str | None
    _announcement_context_signatures: list[tuple[str, str, str]]
    _audio_start_monotonic: float
    _blocked_credential_families: set[str]
    _blocked_provider_ids: set[str]
    _brain: Any
    _browser_session_started: bool
    _bus: Any
    _call_brief: str
    _call_had_semantic_turn: bool
    _close_timed_out: bool
    _compact_instructions: bool
    _completed_provider_response_ids: deque[str]
    _config: Any
    _conversation_established: bool
    _created_monotonic: float
    _current_turn_index: int
    _deferred_provider_speech_start: bool
    _delegate_bridge_task: asyncio.Task[None] | None
    _delegate_cu_dispatches: int
    _delegate_deliveries_completed: int
    _delegate_deliveries_detached: int
    _delegate_delivery_claims: int
    _delegate_delivery_duplicates_suppressed: int
    _delegate_delivery_recoveries: int
    _delegate_delivery_status: dict[str, str]
    _delegate_enabled: bool
    _delegate_forced_by_provider: bool
    _delegate_history: list[BrainMessage]
    _delegate_reply_awaits_answer: bool
    _delegate_required_for_turn: bool
    _delegate_states_by_turn: dict[str, _DelegateTurnState]
    _delegate_tasks: set[asyncio.Task[None]]
    _delegate_tasks_by_turn: dict[str, set[asyncio.Task[None]]]
    _delegate_turns: dict[str, _DelegateTurnState]
    _direct_tool_results: list[tuple[str, dict[str, Any]]]
    _drop_provider_output_until_new_response: bool
    _drop_provider_output_until_user_turn: bool
    _echo_guard: SelfEchoGuard
    _echo_playback_horizon: float
    _embedded_silence_ms: float
    _empty_turn_reask_task: asyncio.Task[None] | None
    _empty_turn_reask_turn_id: str
    _end_after_turn: bool
    _end_call_timer: asyncio.Task[None] | None
    _ended: bool
    _executed_tool_names: set[str]
    _external_update: _ExternalUpdateState | None
    _failed: asyncio.Event
    _failure_already_spoken: bool
    _failure_detail: str
    _first_audio_emit_monotonic: float
    _first_final_monotonic: float
    _first_final_to_first_audio_ms: int
    _gate: ScrubHoldGate
    _half_duplex: bool
    _half_duplex_mute_reported: float
    _half_duplex_muted_since: float | None
    _handoff_action_seen_for_turn: bool
    _handoff_action_turns: int
    _handoff_ambiguous_delegations: int
    _handoff_declines: int
    _handoff_delegate_dispatches: int
    _handoff_requests: int
    _hangup_confirmation: HangupConfirmation
    _hangup_control_turn: str
    _hangup_reason: str
    _in_resampler: StreamingPcm16Resampler
    _initial_conversation_language: str
    _input_language: str
    _input_sample_rate: int
    _input_turn_observed: bool
    _interruption_deferred_at: float
    _interruption_settle_task: asyncio.Task[None] | None
    _language: str
    _language_flips: int
    _language_is_pinned: bool
    _last_advised_reconnect_detail: str | None
    _last_audio_emit_monotonic: float
    _last_audio_emit_turn: str
    _last_input_frame_monotonic: float
    _last_outage_notice_at: float
    _last_output_audio_at: float
    _last_user_text: str
    _last_user_text_preview: str
    _last_voiced_input_monotonic: float
    _late_delegate_flush_task: asyncio.Task[None] | None
    _late_delegate_results: list[ParkedResult]
    _late_response_readoptions: int
    _latency_tracker: Any
    _local_barge_short_echo_until: float
    _loop_lag: _LoopLagProbe
    _mute_emergency_releases: int
    _native_ack_turn_id: str
    _native_tool_calls: int
    _native_tool_denied: int
    _native_tool_failures: int
    _native_tools_in_flight: int
    _output_active: bool
    _output_drop_count: int
    _output_drop_reported: float
    _output_language_blocked_reply: str
    _output_language_failures: int
    _output_language_mismatches: int
    _output_language_retries: int
    _output_language_retry_attempted_for_turn: bool
    _output_language_retry_pending: bool
    _output_language_retry_requested: bool
    _output_language_retry_task: asyncio.Task[None] | None
    _output_samples_sent: int
    _output_transcript: list[str]
    _pending_tool_events: list[Any]
    _playback_active_probe: Any
    _promise_confirm_task: asyncio.Task[None] | None
    _provider: Any
    _provider_errors: list[str]
    _provider_output_probe: str
    _provider_response_identity_required: bool
    _providers: list[Any]
    _provisional_response_retirements: dict[str, float]
    _public_fact_grounding_attempts: int
    _public_fact_grounding_failures: int
    _public_fact_grounding_successes: int
    _pump_task: asyncio.Task[None] | None
    _ready_monotonic: float
    _rebuild_count: int
    _rebuild_drop_reported: float
    _reply_delta: Any
    _reply_delta_turn: str | None
    _response_identity_drops: int
    _response_requested_for_turn: bool
    _response_requested_input_ids: set[str]
    _resume_history_loaded: bool
    _running_tool_name: str
    _scrub_cancelled_for_turn: bool
    _send_binary: Any
    _send_json: Any
    _session: Any
    _skill_decision_cache: tuple[str, Any] | None
    _skill_inlined_for: tuple[str, str] | None
    _stale_generation_dropping: bool
    _stale_generation_dropping_since: float
    _stale_generation_guard_armed_at: float
    _stale_generation_guard_reply: str
    _stale_generation_transcript: list[str]
    _stale_generations_dropped: int
    _stale_readback_refs: list[str]
    _stt_language: Any | str
    _superseded_generations: int
    _suppress_history_seed: bool
    _surface: str
    _surface_spoke_this_turn: bool
    _tool_bridge: Any
    _tool_mode: str
    _tool_transcript_task: asyncio.Task[None] | None
    _transport_offer_sdp: str
    _transport_rebuild_pending: Any | None
    _transport_rebuild_requests: asyncio.Queue[tuple[Any, str]]
    _transport_rebuild_times: list[float]
    _turn_activity_at: float
    _turn_id: str
    _turn_index: int
    _turn_pause_held_input_ids: set[str]
    _turn_pause_waiter: asyncio.Task[None] | None
    _turn_stall_task: asyncio.Task[None] | None
    _turn_trace_id: Any
    _turn_usage: dict[str, int]
    _unconfirmed_interruptions: int
    _unsafe_output_cancellations: int
    _user_speech_active: bool
    _user_transcript_parts: list[tuple[str, str]]
    _withheld_promise_parts: list[str]
    browser_sample_rate: int
    session_id: str

    def _note_user_final(self, item_id: str, text: str) -> None:
        raise NotImplementedError

    def _resolve_lang(self, *, text: str, voiced_ms: int = ...) -> str:
        raise NotImplementedError

    def _plan_turn(self, text: str) -> TurnPlan:
        raise NotImplementedError

    @staticmethod
    def _workspace_call_signs() -> tuple[str, ...]:
        raise NotImplementedError

    @staticmethod
    def _society_agent_names() -> tuple[str, ...]:
        raise NotImplementedError

    def _society_directive(self) -> str:
        raise NotImplementedError

    def _workspace_directive(self) -> str:
        raise NotImplementedError

    def _note_skill_for_delegate(self, text: str) -> None:
        raise NotImplementedError

    def _skill_candidates_directive(self, text: str) -> str:
        raise NotImplementedError

    def _skills_cfg(self) -> Any:
        raise NotImplementedError

    def _skill_decision(self, text: str) -> Any | None:
        raise NotImplementedError

    def _skills_directive(self, *, compact: bool | None = ...) -> str:
        raise NotImplementedError

    def _skill_directive(self, text: str) -> str:
        raise NotImplementedError

    def _skill_match_index(self) -> Any | None:
        raise NotImplementedError

    async def handle_control(self, msg: dict[str, Any]) -> None:
        raise NotImplementedError

    def _declared_handshake_budget_s(self) -> float:
        raise NotImplementedError

    async def _announce_language(self) -> None:
        raise NotImplementedError

    def _active_provider_selection(self, provider: Any) -> tuple[str, str]:
        raise NotImplementedError

    @staticmethod
    def _provider_id(provider: Any) -> str:
        raise NotImplementedError

    def _credential_family(self, provider: Any) -> str:
        raise NotImplementedError

    def _provider_is_available(self, provider: Any) -> bool:
        raise NotImplementedError

    def _has_viable_alternate(self, current: Any) -> bool:
        raise NotImplementedError

    def _prepare_cross_provider_fallback(
        self, provider: Any, message: str, *, terminal: bool
    ) -> tuple[str, bool]:
        raise NotImplementedError

    async def _open(self) -> None:
        raise NotImplementedError

    async def _announce_handshake_failure(self, summary: str) -> None:
        raise NotImplementedError

    async def _announce_live_call_failure(self, status: str) -> None:
        raise NotImplementedError

    def _start_pump(self) -> None:
        raise NotImplementedError

    def set_playback_probe(self, probe: Callable[[], bool] | None) -> None:
        raise NotImplementedError

    def _playback_physically_active(self) -> bool | None:
        raise NotImplementedError

    def _note_half_duplex_mute(self) -> None:
        raise NotImplementedError

    def _grounded_confirmation(self, transcript: str) -> bool:
        raise NotImplementedError

    def _user_is_speaking(self) -> bool:
        raise NotImplementedError

    def _turn_pause_ms(self) -> int | None:
        raise NotImplementedError

    def _turn_pause_settled(self) -> bool:
        raise NotImplementedError

    def _turn_held_for_pause(self) -> bool:
        raise NotImplementedError

    def _hold_native_response_for_pause(self, input_item_id: str) -> None:
        raise NotImplementedError

    def _cancel_turn_pause_waiter(self) -> None:
        raise NotImplementedError

    async def _request_native_response_after_pause(self, turn_id: str) -> None:
        raise NotImplementedError

    async def _request_native_response(self) -> None:
        raise NotImplementedError

    def _note_input_answered(self, input_item_id: str) -> None:
        raise NotImplementedError

    def owes_the_user_a_reply(self) -> bool:
        raise NotImplementedError

    async def handle_audio_frame(self, pcm_native: bytes) -> None:
        raise NotImplementedError

    @property
    def is_active(self) -> bool:
        raise NotImplementedError

    def remember_announcement_context(
        self, *, text: str, spoken_kind: str, detail: str | None = ..., report: str | None = ...
    ) -> bool:
        raise NotImplementedError

    def _wants_desk_history(self) -> bool:
        raise NotImplementedError

    def _with_call_brief(self, instructions: str) -> str:
        raise NotImplementedError

    async def speak_line(self, text: str, *, kind: str = ...) -> bool:
        raise NotImplementedError

    async def deliver_announcement(
        self,
        *,
        text: str,
        language: str,
        spoken_kind: str,
        detail: str | None = ...,
        report: str | None = ...,
    ) -> bool:
        raise NotImplementedError

    async def _pump(self) -> None:
        raise NotImplementedError

    @staticmethod
    async def _cancel_and_reap(task: asyncio.Task[Any]) -> None:
        raise NotImplementedError

    async def _pump_transport_or_rebuild_request(self) -> str | None:
        raise NotImplementedError

    async def _pump_transport_once(self) -> str | None:
        raise NotImplementedError

    async def _pump_on_stream_end(self) -> str | None:
        raise NotImplementedError

    async def _pump_on_transport_error(self, exc: Exception) -> str | None:
        raise NotImplementedError

    async def _pump_on_input_transcript(self, event: Any) -> str | _PumpSignal | None:
        raise NotImplementedError

    async def _pump_input_open(self, event: Any, st: _PumpInputState) -> str | _PumpSignal | None:
        raise NotImplementedError

    async def _pump_input_dedupe(self, event: Any, st: _PumpInputState) -> str | _PumpSignal | None:
        raise NotImplementedError

    async def _pump_input_language(
        self, event: Any, st: _PumpInputState
    ) -> str | _PumpSignal | None:
        raise NotImplementedError

    async def _pump_input_plan(self, event: Any, st: _PumpInputState) -> None:
        raise NotImplementedError

    async def _pump_input_update_session(self, event: Any, st: _PumpInputState) -> None:
        raise NotImplementedError

    async def _pump_input_finish(self, event: Any, st: _PumpInputState) -> None:
        raise NotImplementedError

    async def _pump_on_handoff_requested(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_on_output_transcript_delta(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_shadow_transcript(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_live_transcript(self, event: Any) -> None:
        raise NotImplementedError

    def _pump_edge_is_deferrable(self) -> bool:
        raise NotImplementedError

    def _pump_defer_unconfirmed_edge(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_on_interrupted(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_on_speech_started(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_on_tool_call(self, event: Any) -> None:
        raise NotImplementedError

    async def _pump_on_turn_complete(self, event: Any) -> str | _PumpSignal | None:
        raise NotImplementedError

    async def _pump_hold_turn_for_delegate(self, delegate_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    async def _pump_on_error(self, event: Any) -> str | _PumpSignal | None:
        raise NotImplementedError

    async def _schedule_advised_reconnect(self, detail: str) -> None:
        raise NotImplementedError

    def _advised_rebuild_relapsed(self, detail: str) -> bool:
        raise NotImplementedError

    def _request_advised_rebuild(self) -> None:
        raise NotImplementedError

    def _transport_death_is_rebuildable(self, *, session: Any | None = ...) -> bool:
        raise NotImplementedError

    async def _rebuild_transport(self, *, detail: str) -> bool:
        raise NotImplementedError

    async def _fail_terminally(self, message: str) -> None:
        raise NotImplementedError

    def _scrubbed_trusted_reply(self, delegate_state: Any) -> str:
        raise NotImplementedError

    def _advance_echo_horizon(self, duration_s: float) -> None:
        raise NotImplementedError

    def _reset_echo_horizon(self) -> None:
        raise NotImplementedError

    def _register_spoken_reference(
        self, text: str, *, slot: str | None = ..., estimate_playback: bool = ...
    ) -> None:
        raise NotImplementedError

    async def _speak_interim_and_keep_thinking(self, text: str) -> None:
        raise NotImplementedError

    def _surface_speech_message(
        self,
        text: str,
        *,
        language: str | None = ...,
        spoken_kind: str = ...,
        detail: str | None = ...,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def _output_language_failure_phrase(self, language: str | None = ...) -> str:
        raise NotImplementedError

    async def _send_delegate_surface_fallback(
        self, turn_state: _DelegateTurnState, text: str
    ) -> bool:
        raise NotImplementedError

    def _output_language_validation_is_active(self) -> bool:
        raise NotImplementedError

    async def _request_output_language_retry(self) -> None:
        raise NotImplementedError

    async def _request_output_language_retry_after_grace(self, turn_id: str) -> None:
        raise NotImplementedError

    async def _handle_output_language_mismatch(self) -> None:
        raise NotImplementedError

    async def _cancel_unsafe_output(
        self,
        *,
        reason: str,
        interrupt_provider: bool = ...,
        fallback_text: str | None = ...,
        delegate_state: _DelegateTurnState | None = ...,
    ) -> None:
        raise NotImplementedError

    async def _render_fallback_through_provider(self, text: str) -> bool:
        raise NotImplementedError

    def _has_execution_evidence(self) -> bool:
        raise NotImplementedError

    async def _recover_unbacked_action_claim(self) -> bool:
        raise NotImplementedError

    def _reply_is_in_flight(self) -> bool:
        raise NotImplementedError

    def _clear_deferred_interruption(self) -> None:
        raise NotImplementedError

    def _cancel_interruption_settle(self) -> None:
        raise NotImplementedError

    def _arm_interruption_settle(self) -> None:
        raise NotImplementedError

    async def _commit_interruption_after_silence(self, turn_id: str) -> None:
        raise NotImplementedError

    def _cancel_promise_confirm(self) -> None:
        raise NotImplementedError

    def _arm_promise_confirm(self) -> None:
        raise NotImplementedError

    async def _confirm_promise_after_silence(self, turn_id: str) -> None:
        raise NotImplementedError

    async def _release_withheld_promise_text(self, response_id: str) -> None:
        raise NotImplementedError

    async def _publish_error(self, error_type: str, message: str, *, recoverable: bool) -> None:
        raise NotImplementedError

    async def _publish_ready(self) -> None:
        raise NotImplementedError

    async def _publish_browser_session_started(self) -> None:
        raise NotImplementedError

    def _attach_browser_timing_ready(self, ready: dict[str, Any], *, reset: bool = False) -> None:
        raise NotImplementedError

    async def _deliver_audio_pcm(self, pcm: bytes, rate: int) -> None:
        raise NotImplementedError

    async def _flush_browser_turn_cues(self) -> None:
        raise NotImplementedError

    async def _emit_tts_cancel(self) -> None:
        raise NotImplementedError

    def _note_reply_delta(self) -> None:
        raise NotImplementedError

    async def _close_reply_delta(self) -> None:
        raise NotImplementedError

    async def _publish_transcription(self, text: str, is_final: bool) -> None:
        raise NotImplementedError

    async def _publish_delegate_bridge_spoken(self, text: str) -> None:
        raise NotImplementedError

    async def _ensure_turn_started(self) -> None:
        raise NotImplementedError

    def _note_turn_activity(self) -> None:
        raise NotImplementedError

    def _cancel_turn_stall_watchdog(self) -> None:
        raise NotImplementedError

    def _arm_turn_stall_watchdog(self) -> None:
        raise NotImplementedError

    def _turn_stall_is_excusable(self, turn_id: str) -> bool:
        raise NotImplementedError

    async def _watch_turn_for_stall(self, turn_id: str) -> None:
        raise NotImplementedError

    async def _recover_stalled_turn(self, turn_id: str, silent_s: float) -> None:
        raise NotImplementedError

    def _create_latency_tracker(self, trace_id: Any) -> Any | None:
        raise NotImplementedError

    async def _accept_provider_response_event(self, event: Any) -> bool:
        raise NotImplementedError

    def _reset_provider_response_identity_state(self) -> None:
        raise NotImplementedError

    def _retire_active_provider_response(self, *, provisional: bool = ...) -> None:
        raise NotImplementedError

    def _late_response_readoption_window_s(self) -> float:
        raise NotImplementedError

    def _complete_provisional_retirements(self, *, keep: str = ...) -> None:
        raise NotImplementedError

    def _expire_provisional_retirements(self) -> None:
        raise NotImplementedError

    def _latency_detail(self, detail: str = ...) -> str:
        raise NotImplementedError

    def _mark_latency(self, phase: Any, *, detail: str = ...) -> None:
        raise NotImplementedError

    async def _on_action_proposed(self, event: Any) -> None:
        raise NotImplementedError

    def _instant_ack_compose_all(self) -> bool:
        raise NotImplementedError

    def _agent_brand(self) -> str:
        raise NotImplementedError

    def _mark_latency_named(self, phase_name: str, *, detail: str = ...) -> Any | None:
        raise NotImplementedError

    def _event_trace_kwargs(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _publish_live_usage(self) -> None:
        raise NotImplementedError

    def _turn_has_activity(self) -> bool:
        raise NotImplementedError

    def _outage_notice_allowed(self) -> bool:
        raise NotImplementedError

    def _suppress_repeated_outage_notice(self, turn_state: _DelegateTurnState) -> bool:
        raise NotImplementedError

    async def _recover_empty_provider_turn(self) -> bool:
        raise NotImplementedError

    def _empty_turn_reask_owns_turn(self, turn_id: str) -> bool:
        raise NotImplementedError

    async def _reask_provider_for_empty_turn(self, turn_id: str) -> bool:
        raise NotImplementedError

    async def _watch_empty_turn_reask(self, turn_id: str) -> None:
        raise NotImplementedError

    def _recover_empty_turn_via_brain(self, turn_id: str) -> None:
        raise NotImplementedError

    def _turn_has_unfinished_work(self) -> bool:
        raise NotImplementedError

    def _turn_has_pending_skill_handoff(self) -> bool:
        raise NotImplementedError

    def _tool_grounding_block(self) -> str:
        raise NotImplementedError

    def _speakable_result_text(self, result: dict[str, Any]) -> str:
        raise NotImplementedError

    def _result_is_informational(self, name: str, result: dict[str, Any]) -> bool:
        raise NotImplementedError

    async def _wordless_success_line(self, succeeded: list[tuple[str, dict[str, Any]]]) -> str:
        raise NotImplementedError

    async def _direct_tool_fallback_text(self) -> tuple[str, bool]:
        raise NotImplementedError

    def _merged_failure(self, failed: list[dict[str, Any]]) -> dict[str, Any]:
        raise NotImplementedError

    async def _failure_line(
        self,
        result: dict[str, Any] | None,
        *,
        situation: str,
        generic_key: str = ...,
        language: str | None = ...,
    ) -> str:
        raise NotImplementedError

    async def _begin_user_speech_turn(self) -> None:
        raise NotImplementedError

    async def _publish_turn_started(self) -> None:
        raise NotImplementedError

    async def _publish_turn_completed(self) -> None:
        raise NotImplementedError

    def _reset_output_state(self, *, reason: str, provisional: bool = ...) -> None:
        raise NotImplementedError

    async def _handle_local_output_failure(self, exc: BaseException) -> None:
        raise NotImplementedError

    async def _complete_surface_turn(self) -> None:
        raise NotImplementedError

    def _remember_delegate_turn(self, user_text: str, assistant_text: str) -> None:
        raise NotImplementedError

    def _history_seed(self) -> tuple[dict[str, str], ...]:
        raise NotImplementedError

    def _reset_turn_tracking(self) -> None:
        raise NotImplementedError

    @property
    def _hybrid_enabled(self) -> bool:
        raise NotImplementedError

    def _declaration_budget_chars(self, provider: Any | None = ...) -> int:
        raise NotImplementedError

    def _fit_declaration_budget(self, provider: Any) -> None:
        raise NotImplementedError

    def _declared_tools(self) -> tuple[dict[str, Any], ...]:
        raise NotImplementedError

    def _role_directive(self, *, provider: Any = ...) -> str:
        raise NotImplementedError

    def _turn_mode_directive(
        self,
        *,
        delegate_required: bool = ...,
        action_pending: bool = ...,
        delegate_discouraged: bool = ...,
        tools_expected: bool = ...,
        provider: Any = ...,
    ) -> str:
        raise NotImplementedError

    def _tool_directive(
        self,
        *,
        delegate_required: bool = ...,
        action_pending: bool = ...,
        delegate_discouraged: bool = ...,
        tools_expected: bool = ...,
        provider: Any = ...,
    ) -> str:
        raise NotImplementedError

    def _answers_open_delegate_question(self) -> bool:
        raise NotImplementedError

    def _brain_awaits_voice_confirm(self) -> bool:
        raise NotImplementedError

    def _delegate_delivery_started(self) -> bool:
        raise NotImplementedError

    def _must_withhold_delegate_output(self) -> bool:
        raise NotImplementedError

    def _delegate_surface_fallback_spoken(self) -> bool:
        raise NotImplementedError

    def _arm_stale_readback_guard(self, reply: str) -> None:
        raise NotImplementedError

    def _match_stale_readback(self, accumulated: str) -> str | None:
        raise NotImplementedError

    def _arm_stale_generation_guard(self, reply: str) -> None:
        raise NotImplementedError

    def _may_arm_stale_generation_guard(self, boundary_at: float) -> bool:
        raise NotImplementedError

    def _disarm_stale_generation_guard(self) -> None:
        raise NotImplementedError

    def _stale_generation_guard_reason(self) -> str:
        raise NotImplementedError

    def _stale_generation_drop_active(self) -> bool:
        raise NotImplementedError

    def _judge_stale_generation_event(self, event: Any) -> None:
        raise NotImplementedError

    def _append_stale_generation_transcript(self, text: str) -> None:
        raise NotImplementedError

    def _finish_stale_generation_drop(self) -> None:
        raise NotImplementedError

    async def _reject_stale_generation_tool_call(self, event: Any) -> None:
        raise NotImplementedError

    def _session_takes_tool_results(self) -> bool:
        raise NotImplementedError

    def _must_withhold_provider_output(self) -> bool:
        raise NotImplementedError

    def _output_withhold_reason(self) -> str:
        raise NotImplementedError

    def _note_output_withheld(self, kind: str) -> None:
        raise NotImplementedError

    def _track_delegate_task(
        self, turn_id: str, task: asyncio.Task[None], state: _DelegateTurnState | None = ...
    ) -> None:
        raise NotImplementedError

    def _running_delegate_state(self, turn_id: str) -> _DelegateTurnState | None:
        raise NotImplementedError

    def _retain_detached_delegate_task(self, turn_id: str, task: asyncio.Task[None]) -> None:
        raise NotImplementedError

    def _mark_delegate_delivery_complete(
        self, turn_state: _DelegateTurnState, *, channel: str = ...
    ) -> None:
        raise NotImplementedError

    async def _deliver_detached_delegate_result(
        self, turn_id: str, turn_state: _DelegateTurnState
    ) -> bool:
        raise NotImplementedError

    def _turn_has_pending_delegate(self, turn_id: str) -> bool:
        raise NotImplementedError

    def _pending_delegate_needs_endpoint_protection(self) -> bool:
        raise NotImplementedError

    def _delegate_readback_awaits_first_audio(self) -> bool:
        raise NotImplementedError

    @staticmethod
    async def _coalesce_ready_delegate_result(turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    def _delegate_turn_is_active(self, turn_id: str, turn_state: _DelegateTurnState) -> bool:
        raise NotImplementedError

    def _has_pending_delegate_from_earlier_turn(self) -> bool:
        raise NotImplementedError

    def _unblock_pending_tool_calls_enabled(self) -> bool:
        raise NotImplementedError

    async def _unblock_pending_provider_calls(self) -> int:
        raise NotImplementedError

    async def _check_readback_fidelity(
        self, rendering: str, delegate_state: Any, external_update: _ExternalUpdateState | None
    ) -> None:
        raise NotImplementedError

    def _workspace_owns_turn(self, text: str) -> bool:
        raise NotImplementedError

    def _order_already_executing(self, local_plan: TurnPlan) -> bool:
        raise NotImplementedError

    def _executing_order_texts(self) -> tuple[str, ...]:
        raise NotImplementedError

    def _continues_executing_order(self, turn_plan: TurnPlan) -> bool:
        raise NotImplementedError

    def _queue_late_delegate_result(self, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    def _schedule_late_delegate_flush(self) -> None:
        raise NotImplementedError

    def _session_is_at_rest(self) -> bool:
        raise NotImplementedError

    def _delegate_delivery_in_flight(self) -> bool:
        raise NotImplementedError

    async def _flush_late_delegate_results(self) -> None:
        raise NotImplementedError

    async def _speak_late_delegate_result(self, pending: _LateDelegateResult) -> bool:
        raise NotImplementedError

    async def _speak_pending_action_status(self) -> None:
        raise NotImplementedError

    def _grounded_pending_status_text(self) -> str:
        raise NotImplementedError

    async def _answer_wait_query(self, text: str) -> bool:
        raise NotImplementedError

    async def _cancel_running_delegates(self, *, reason: str) -> int:
        raise NotImplementedError

    def _drop_queued_delegate_results(self, turn_ids: list[str]) -> int:
        raise NotImplementedError

    async def _acknowledge_interrupt(self) -> None:
        raise NotImplementedError

    async def _handle_tool_call(self, event: Any) -> None:
        raise NotImplementedError

    async def _native_tool_ack_after_grace(self, turn_id: str, wire_name: str) -> None:
        raise NotImplementedError

    def _on_late_native_tool_result(
        self, name: str, started_at: float, done: asyncio.Future[Any]
    ) -> None:
        raise NotImplementedError

    async def _handle_voice_hangup_input(self) -> bool:
        raise NotImplementedError

    async def _handle_end_call(self, event: Any) -> None:
        raise NotImplementedError

    def _start_deterministic_delegate(
        self, user_text: str, *, input_final: bool = ..., turn_plan: TurnPlan | None = ...
    ) -> None:
        raise NotImplementedError

    async def _decline_provider_handoff(self, reason: str) -> None:
        raise NotImplementedError

    async def _await_provider_response_boundary(self, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    def _delegate_bridge_must_stand_down(
        self, turn_id: str, turn_state: _DelegateTurnState
    ) -> bool:
        raise NotImplementedError

    async def _run_delegate_bridge(self, turn_id: str, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    async def _inject_delegate_bridge_line(
        self,
        turn_id: str,
        turn_state: _DelegateTurnState,
        *,
        plan: InstantAckPlan | None,
        progress: bool,
        delay_s: float,
    ) -> None:
        raise NotImplementedError

    async def _preempt_delegate_bridge(self, turn_id: str, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    async def _await_stable_input_boundary(self, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    async def _speak_public_fact_ack(self, query: str, *, language: str) -> None:
        raise NotImplementedError

    @staticmethod
    def _grounding_output_has_evidence(output: Any) -> bool:
        raise NotImplementedError

    async def _ground_public_fact(
        self, query: str, *, timeout_s: float, language: str, speak_ack: bool = ...
    ) -> tuple[str, bool]:
        raise NotImplementedError

    async def _run_deterministic_delegate(
        self, turn_id: str, turn_state: _DelegateTurnState
    ) -> None:
        raise NotImplementedError

    async def _verify_delegate_readback(self, turn_id: str, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    def _delegate_readback_budget_s(self) -> float:
        raise NotImplementedError

    def _start_delegate(self, turn_id: str, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    async def _run_delegate(self, turn_id: str, turn_state: _DelegateTurnState) -> None:
        raise NotImplementedError

    async def _dispatch_brain_turn(self, text: str, *, output_language: str | None = ...) -> str:
        raise NotImplementedError

    async def _finish_with_hangup(self) -> None:
        raise NotImplementedError

    async def _finish_hangup_after_grace(self) -> None:
        raise NotImplementedError

    async def _reject_untranscribed_tool_call(self, event: Any) -> None:
        raise NotImplementedError

    async def _reject_pending_tools_after_timeout(self) -> None:
        raise NotImplementedError

    def _cancel_tool_transcript_wait(self) -> None:
        raise NotImplementedError

    async def _emit_audio(self, chunk: Any) -> None:
        raise NotImplementedError

    def _note_audio_flow(self, pcm: bytes, chunk: Any) -> None:
        raise NotImplementedError

    async def _barge_in(self, *, interrupt_provider: bool = ...) -> None:
        raise NotImplementedError

    async def _drop_superseded_generation(self) -> None:
        raise NotImplementedError

    def _harvest_adapter_diagnostics(self, session: Any) -> None:
        raise NotImplementedError

    def _active_provider_supports_direct_tools(self) -> bool:
        raise NotImplementedError

    def _log_handoff_observability(self) -> None:
        raise NotImplementedError

    def _build_postmortem(self, reason: str) -> Any:
        raise NotImplementedError

    async def end(self, *, reason: str = ...) -> None:
        raise NotImplementedError

    @property
    def active_provider(self) -> str:
        raise NotImplementedError

    @property
    def hangup_reason(self) -> str:
        raise NotImplementedError

    @property
    def failed(self) -> bool:
        raise NotImplementedError

    @property
    def failure_detail(self) -> str:
        raise NotImplementedError

    async def wait_finished(self) -> None:
        raise NotImplementedError
