"""Shared live token-usage normalization and per-turn telemetry tracking.

Every coding-agent runner (CLI streams, ACP runtimes, API loops, and plain-text
CLIs) reports tokens in slightly different shapes and cadences:

* Some emit exact usage per step/message (Claude Code, GLM, Grok Build, OpenCode,
  ACP runtimes with ``usage_update``, API providers).
* Some write per-step usage to their local session store during the turn while
  only reporting totals at the end (Codex, Antigravity ``agy acp``, Kimi).
* Some print plain text only (DeepSeek Harness, custom CLIs).

This module provides one canonical normalization vocabulary and one
:class:`LiveUsageTracker` so every runner emits honest live ``usage_delta``
updates (with streamed-character output floor while text/reasoning streams) and
persisted ``context_usage`` readings without ever leaking character estimates
into ``turn_finished.usage`` (which feeds cost reporting).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.agent_chat.events import make_event

#: Streamed characters per estimated output token (English and code average).
CHARS_PER_TOKEN: Final[int] = 4

#: Minimum estimated output-token growth between live ``usage_delta`` frames.
LIVE_OUTPUT_STEP: Final[int] = 20

_INPUT_KEYS: Final[tuple[str, ...]] = (
    "input_tokens",
    "inputTokens",
    "prompt_tokens",
    "promptTokens",
    "input",
    "input_other",
    "inputOther",
)
_OUTPUT_KEYS: Final[tuple[str, ...]] = (
    "output_tokens",
    "outputTokens",
    "completion_tokens",
    "completionTokens",
    "output",
)
_CACHE_READ_INCLUDED_KEYS: Final[tuple[str, ...]] = (
    "cached_input_tokens",
    "cachedInputTokens",
)
_CACHE_READ_SEPARATE_KEYS: Final[tuple[str, ...]] = (
    "cache_read_input_tokens",
    "cacheReadInputTokens",
    "cache_read_tokens",
    "cachedReadTokens",
    "input_cache_read",
    "inputCacheRead",
    "cache_hit_tokens",
)
_CACHE_WRITE_KEYS: Final[tuple[str, ...]] = (
    "cache_creation_input_tokens",
    "cacheCreationInputTokens",
    "cache_write_input_tokens",
    "cacheWriteInputTokens",
    "cachedWriteTokens",
    "cacheCreationTokens",
    "input_cache_creation",
    "inputCacheCreation",
)
_THINKING_KEYS: Final[tuple[str, ...]] = (
    "thinking_tokens",
    "reasoning_output_tokens",
    "thoughtTokens",
    "reasoningTokens",
    "reasoning",
)


def _pos_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    n = int(value)
    return n if n >= 0 else None


def _first_int(raw: Mapping[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        if key in raw:
            val = _pos_int(raw.get(key))
            if val is not None:
                return val
    return None


def normalize_usage(
    raw: Any,
    *,
    input_includes_cache: bool = False,
) -> dict[str, int]:
    """Translate any vendor usage dict into canonical agent-chat token keys.

    Canonical keys:
    * ``input_tokens`` — uncached input (unless ``cached_input_tokens`` is set,
      meaning ``input_tokens`` follows the OpenAI convention and includes it).
    * ``output_tokens`` — generated output tokens.
    * ``cache_read_input_tokens`` — cache hits separate from ``input_tokens``.
    * ``cached_input_tokens`` — cache hits already included in ``input_tokens``.
    * ``cache_creation_input_tokens`` — tokens written into the prompt cache.
    * ``thinking_tokens`` — reasoning/thought token breakdown when reported.
    """
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, int] = {}
    inp = _first_int(raw, _INPUT_KEYS)
    if inp is not None:
        out["input_tokens"] = inp
    out_tok = _first_int(raw, _OUTPUT_KEYS)
    if out_tok is not None:
        out["output_tokens"] = out_tok

    cached_incl = _first_int(raw, _CACHE_READ_INCLUDED_KEYS)
    cached_sep = _first_int(raw, _CACHE_READ_SEPARATE_KEYS)
    cache_block = raw.get("cache")
    if isinstance(cache_block, Mapping):
        if cached_sep is None:
            cached_sep = _pos_int(cache_block.get("read"))
        cache_write_nested = _pos_int(cache_block.get("write"))
    else:
        cache_write_nested = None

    if cached_incl is not None:
        out["cached_input_tokens"] = cached_incl
    elif cached_sep is not None:
        target = "cached_input_tokens" if input_includes_cache else "cache_read_input_tokens"
        out[target] = cached_sep

    cache_write = _first_int(raw, _CACHE_WRITE_KEYS)
    if cache_write is None:
        cache_write = cache_write_nested
    if cache_write is not None:
        out["cache_creation_input_tokens"] = cache_write

    thinking = _first_int(raw, _THINKING_KEYS)
    if thinking is None:
        details = raw.get("output_tokens_details")
        if isinstance(details, Mapping):
            thinking = _first_int(details, ("thinking_tokens", "reasoning_tokens"))
    if thinking is not None:
        out["thinking_tokens"] = thinking

    return {k: v for k, v in out.items() if v > 0 or k in ("input_tokens", "output_tokens")}


def usage_context_tokens(usage: Mapping[str, Any], *, explicit_total: Any = None) -> int:
    """Tokens occupying the context window for one model call."""
    total = _pos_int(explicit_total)
    if total is not None and total > 0:
        return total
    inp = _pos_int(usage.get("input_tokens")) or 0
    out = _pos_int(usage.get("output_tokens")) or 0
    write = (
        _pos_int(usage.get("cache_creation_input_tokens"))
        or _pos_int(usage.get("cache_write_input_tokens"))
        or 0
    )
    if "cached_input_tokens" in usage:
        # OpenAI convention: input_tokens already includes cached reads.
        return inp + write + out
    read = (
        _pos_int(usage.get("cache_read_input_tokens"))
        or _pos_int(usage.get("cache_read_tokens"))
        or 0
    )
    return inp + read + write + out


#: Maximum plausible ratio of single-step context occupancy to context window.
#: Allows a slight overshoot right before auto-compaction (e.g. 516k / 512k),
#: while rejecting multi-step cumulative turn sums (e.g. 2.3M / 1.05M).
MAX_PLAUSIBLE_CONTEXT_RATIO: Final[float] = 1.15


def is_plausible_context(used: int, window: int | None) -> bool:
    """True when ``used`` is a plausible single-step context occupancy."""
    if used <= 0:
        return False
    if window and window > 0 and used > int(window * MAX_PLAUSIBLE_CONTEXT_RATIO):
        return False
    return True


def has_meaningful_usage(usage: Mapping[str, Any]) -> bool:
    return any(
        isinstance(v, int | float) and not isinstance(v, bool) and v > 0
        for v in usage.values()
    )


@dataclass(slots=True)
class LiveUsageTracker:
    """Per-turn live token & context-window tracker shared across runners.

    ``real_usage`` holds ONLY actual vendor-reported token counts (safe for
    ``turn_finished.usage`` and cost reporting). Streamed-character estimates
    are applied strictly to transient ``usage_delta`` events as a live floor.
    """

    turn_id: str
    runner: str = ""
    real_usage: dict[str, int] = field(default_factory=dict)
    step_usage: dict[str, dict[str, int]] = field(default_factory=dict)
    stream_chars: int = 0
    last_sent: dict[str, int] = field(default_factory=dict)
    context_used: int = 0
    context_window: int | None = None
    context_model: str = ""
    _last_ctx_sent: tuple[int, int | None, str] = (0, None, "")
    emitted_context_event: bool = False
    #: When True, local session-record ``UsageWatch`` owns context_used/window
    #: and emits the final persisted ``context_usage`` at turn end.
    prefer_watcher_context: bool = False

    def _effective_totals(self) -> dict[str, int]:
        totals = dict(self.real_usage)
        estimate = self.stream_chars // CHARS_PER_TOKEN
        if estimate > totals.get("output_tokens", 0):
            totals["output_tokens"] = estimate
        return {k: v for k, v in totals.items() if v > 0}

    def _resolved_window(self, model: str) -> int | None:
        if self.context_window and self.context_window > 0:
            return self.context_window
        if not model:
            return None
        from dodaios.agent_chat.context_window import known_window
        from dodaios.agent_chat.context_window_readers import window_for_model

        return known_window(model) or window_for_model(self.runner, model)

    def _context_payload(self) -> dict[str, Any] | None:
        if self.context_used <= 0:
            return None
        window = self._resolved_window(self.context_model)
        if window and not self.context_window:
            self.context_window = window
        return {
            "used": int(self.context_used),
            "window": window,
            "model": self.context_model,
        }

    def _build_delta(self, *, min_output_step: int = 0) -> dict[str, Any] | None:
        totals = self._effective_totals()
        ctx = self._context_payload()
        ctx_sig = (
            (ctx["used"], ctx["window"], ctx["model"]) if ctx is not None else (0, None, "")
        )
        ctx_changed = ctx is not None and ctx_sig != self._last_ctx_sent
        usage_changed = bool(totals) and totals != self.last_sent
        if not usage_changed and not ctx_changed:
            return None
        if usage_changed and not ctx_changed and min_output_step:
            grown = totals.get("output_tokens", 0) - self.last_sent.get("output_tokens", 0)
            other_same = {k: v for k, v in totals.items() if k != "output_tokens"} == {
                k: v for k, v in self.last_sent.items() if k != "output_tokens"
            }
            if other_same and grown < min_output_step:
                return None
        if totals:
            self.last_sent = totals
        if ctx is not None:
            self._last_ctx_sent = ctx_sig
        payload: dict[str, Any] = {"turn_id": self.turn_id, "usage": totals}
        if ctx is not None:
            payload["context"] = ctx
        return make_event("usage_delta", payload)

    def note_stream_chars(self, count: int) -> dict[str, Any] | None:
        """Record streamed output characters; emit a throttled ``usage_delta``."""
        if count <= 0:
            return None
        self.stream_chars += count
        return self._build_delta(min_output_step=LIVE_OUTPUT_STEP)

    def note_stream_text(self, text: Any) -> dict[str, Any] | None:
        if not isinstance(text, str) or not text:
            return None
        return self.note_stream_chars(len(text))

    def _apply_context(
        self,
        *,
        model: str = "",
        context_used: int | None = None,
        context_window: int | None = None,
        authoritative: bool = False,
    ) -> None:
        if model:
            self.context_model = model
        if self.prefer_watcher_context and not authoritative:
            return
        if context_window and context_window > 0:
            self.context_window = int(context_window)
            if self.context_model:
                from dodaios.agent_chat.context_window import learn_window

                learn_window(self.context_model, int(context_window))
        if context_used and context_used > 0:
            effective_win = context_window or self.context_window
            if is_plausible_context(int(context_used), effective_win):
                self.context_used = int(context_used)

    def note_context(
        self,
        used: int,
        window: int | None = None,
        model: str = "",
        *,
        authoritative: bool = False,
    ) -> dict[str, Any] | None:
        """Update the context-window reading and emit ``usage_delta`` when it moved."""
        self._apply_context(
            model=model,
            context_used=used,
            context_window=window,
            authoritative=authoritative,
        )
        return self._build_delta()

    def note_step_usage(
        self,
        step_id: str,
        usage: Mapping[str, int],
        *,
        model: str = "",
        context_used: int | None = None,
        context_window: int | None = None,
        authoritative: bool = False,
    ) -> dict[str, Any] | None:
        """Fold one step's usage into cumulative turn totals (idempotent per ``step_id``)."""
        ctx = context_used
        if usage:
            prev = self.step_usage.get(step_id)
            merged = (
                {k: max(usage.get(k, 0), prev.get(k, 0)) for k in (*usage, *prev)}
                if prev
                else dict(usage)
            )
            self.step_usage[step_id] = merged
            summed: dict[str, int] = {}
            for row in self.step_usage.values():
                for k, v in row.items():
                    summed[k] = summed.get(k, 0) + v
            for k, v in summed.items():
                if v > self.real_usage.get(k, 0):
                    self.real_usage[k] = v
            if not (ctx and ctx > 0):
                ctx = usage_context_tokens(merged)
        self._apply_context(
            model=model,
            context_used=ctx,
            context_window=context_window,
            authoritative=authoritative,
        )
        return self._build_delta()

    def note_cumulative_usage(
        self,
        usage: Mapping[str, int],
        *,
        model: str = "",
        context_used: int | None = None,
        context_window: int | None = None,
        authoritative: bool = False,
    ) -> dict[str, Any] | None:
        """Update monotonic turn-cumulative usage (e.g. from ``result`` or a watcher)."""
        for k, v in usage.items():
            if v > self.real_usage.get(k, 0):
                self.real_usage[k] = int(v)
        self._apply_context(
            model=model,
            context_used=context_used,
            context_window=context_window,
            authoritative=authoritative,
        )
        return self._build_delta()

    def finish_context_event(self) -> dict[str, Any] | None:
        """Emit one persisted ``context_usage`` event at turn end when context is known."""
        if self.emitted_context_event:
            return None
        ctx = self._context_payload()
        if ctx is None:
            return None
        self.emitted_context_event = True
        return make_event("context_usage", {"turn_id": self.turn_id, **ctx})
