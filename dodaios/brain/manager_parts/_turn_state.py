"""The per-turn state the phases of one brain turn share.

`_generate_untagged` used to keep all of this in local variables. Each phase now
reads what it needs from here and writes back what a later phase reads. Values
only one phase uses stay local to that phase.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from dodaios.core.protocols import ImageBlock


@dataclass
class _TurnState:
    """Arguments of the turn plus the values its phases hand to each other."""

    # Arguments of `_generate_untagged`, never reassigned.
    user_text: str
    use_history: bool
    trace_id: UUID | None
    text_consumer: Callable[[str], None] | None
    on_progress: Callable[[], None] | None
    source_layer: str | None
    conversation_id: str | None
    allow_voice_confirm: bool
    prefer_tool_model: bool
    emit_tool_ack: bool
    force_output_language: str | None
    consume_pending_voice_attachments: bool
    language_text: str | None
    # `trace_id` or a fresh id: the id every record and event of this turn carries.
    turn_trace_id: UUID

    # Written by the routing phases.
    screen_context: Any = None
    routing_text: str = ""
    contextual_tool_names: tuple[str, ...] = ()
    is_smalltalk_turn: bool = False
    decision: Any = None
    chain: list[tuple[str, str | None]] = field(default_factory=list)

    # Written by `_turn_prepare_inputs`, read by every provider attempt.
    turn_override: Any = None
    history: list[Any] = field(default_factory=list)
    images: tuple[ImageBlock, ...] = ()
    turn_context: str = ""
    pointing_turn: bool = False
    tool_ack_emitter: Any = None
    screen_turn_t0: float | None = None

    # Written by the provider attempts.
    # Per-provider error aggregation for a meaningful user message when the
    # whole chain fails: (provider, model, kind, detail), kind one of
    # "rate_limit", "missing_key", "skipped_cooldown", "init_fail", "call_fail".
    provider_errors: list[tuple[str, str, str, str]] = field(default_factory=list)
    last_exc: Exception | None = None
    response_text: str = ""
    used_provider: str | None = None
    used_model: str | None = None
    # Tools that REALLY ran this turn.
    turn_executed: set[str] = field(default_factory=set)
    vision_capable_seen: bool = False
    # Lazy per-provider credential probes for override fallbacks.
    credential_ready: dict[str, bool] = field(default_factory=dict)
    stop_chain: bool = False
    # The aggregate of the winning attempt.
    agg: Any = None
