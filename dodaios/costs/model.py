"""The normalised line item every cost source is reduced to.

Two vocabularies carry the whole section:

**Surface** — which part of the app spent it (voice, agent chat, a mission).
**Role** — what the model was doing in that surface. A realtime voice turn
that delegates one tool call to a text model spends on TWO roles at once, and
they bill at wildly different rates (Live-API audio tokens run 4-40x the text
rate of the same family), so a report that only knows "provider" hides the
single most useful answer: *what kind of work* the money went to.

Pricing honesty is the other half. A recorded ``cost_usd`` of 0.0 means one of
four very different things, and the UI must be able to tell them apart:

``recorded``  the source priced the call itself (realtime audio rates included)
``derived``   the source stored 0.0, we re-priced it from the rate tables
``free``      a local engine or an explicitly free model — 0.0 is the truth
``unknown``   tokens were spent, no rate exists anywhere — 0.0 is a GAP
``subscription`` a seat paid monthly — the amount is what the same work
              would have cost through the API, not money that moved

Only ``unknown`` is a hole in the accounting, and it is reported as tokens,
never quietly folded into the total as if it were free. ``subscription`` is
the opposite kind of honesty: the number is real arithmetic on real tokens,
but no invoice carries it, so it is named rather than mixed in silently.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

SURFACE_VOICE = "voice"
SURFACE_AGENT_CHAT = "agent-chat"
SURFACE_MISSION = "mission"
#: The speech layer. Its own surface because it does not bill by token:
#: hearing costs audio seconds, speaking costs characters.
SURFACE_JARVIS_VOICE = "jarvis-voice"
#: Coding agents driven by a vendor CLI, indexed from their session logs.
SURFACE_AGENTIC_IDE = "agentic-ide"
#: Every model call no surface above claims: dictation polish, the wiki
#: curator, the mission critic, computer-use planning,
#: skill authoring … — read from the usage ledger (:mod:`dodaios.costs.ledger`).
SURFACE_BACKGROUND = "background"

ROLE_REALTIME = "realtime"
"""Speech-to-speech model — audio tokens, billed per Live/Realtime API rates."""

ROLE_TOOL = "tool"
"""Text model a realtime turn delegated a tool call to (``prefer_tool_model``)."""

ROLE_PIPELINE = "pipeline"
"""Brain of a classic STT → brain → TTS turn (the ``fast`` / ``deep`` tiers)."""

ROLE_AGENT = "agent"
"""A coding-agent turn (Claude Code, Codex, …) run from the chat surface."""

ROLE_WORKER = "worker"
"""An autonomous mission worker."""
ROLE_STT = "stt"
ROLE_TTS = "tts"
ROLE_BACKGROUND = "background"
"""A model call made by a background job; the entry's label names the job."""

# Every role and surface the read model can emit, in the order a report
# should offer them. A value missing here is invisible in the facets, which
# is how the section decides what to offer as a filter — so a new reader that
# forgets to register lands rows nobody can select.
ROLES: tuple[str, ...] = (
    ROLE_REALTIME,
    ROLE_TOOL,
    ROLE_PIPELINE,
    ROLE_AGENT,
    ROLE_WORKER,
    ROLE_STT,
    ROLE_TTS,
    ROLE_BACKGROUND,
)
SURFACES: tuple[str, ...] = (
    SURFACE_VOICE,
    SURFACE_AGENT_CHAT,
    SURFACE_MISSION,
    SURFACE_AGENTIC_IDE,
    SURFACE_JARVIS_VOICE,
    SURFACE_BACKGROUND,
)

#: The lead agent's roster id (``dodaios.society.roster.LEAD_AGENT_ID``),
#: mirrored here so the read model never imports the society runtime. Every
#: entry the assistant itself spent (voice, its own chat, speech, background
#: jobs, missions it delegated) is filed under it.
LEAD_AGENT = "jarvis"
#: Prefix of every chat session a Dodaios agent runs in: ``society:<id>``,
#: ``society:<id>:routine:…`` for a routine run, ``society:<target>:with:<sender>``
#: for a direct message between two. Roster ids never contain a colon.
SOCIETY_SESSION_PREFIX = "society:"


def society_agent_of(session_id: str) -> str:
    """The agent id a ``society:`` chat session belongs to, else ``""``."""
    if not session_id.startswith(SOCIETY_SESSION_PREFIX):
        return ""
    return session_id[len(SOCIETY_SESSION_PREFIX):].split(":", 1)[0].strip()


# The ledger caller of every model call a Hermes / OpenClaw agent makes
# through Jarvis' model gateway, and the chat runners those agents run on.
# Once the gateway metered its calls, its ledger rows are the bill for those
# turns: a runtime's own usage report may be missing or approximate, and
# counting both would bill each call twice.
RUNTIME_CALLER = "agent-runtime"
RUNTIME_RUNNERS: frozenset[str] = frozenset({"hermes-cli", "openclaw-cli"})

# Runners whose usage object follows the OpenAI convention: ``input_tokens``
# INCLUDES the cached share, so the cached count is subtracted before pricing.
# Anthropic-style runners report the two disjoint and need nothing.
# Devin ACP / Cloud also reports ``cached_input_tokens`` inside ``input_tokens``.
OPENAI_CONVENTION_RUNNERS: frozenset[str] = frozenset(
    {"codex-cli", "devin-cli", "devin-cloud-cli"}
)

# Runners whose ``result`` event reports CUMULATIVE session cost in
# ``total_cost_usd`` rather than the single turn's delta. Summing those values
# across a multi-turn persistent session produces O(N^2) inflation, so the read
# model derives per-turn cost from the turn's own token counts instead.
CUMULATIVE_COST_RUNNERS: frozenset[str] = frozenset({"claude-cli"})

# Runners whose ``result`` event reports CUMULATIVE session token totals across
# turns; the read model takes per-session deltas when reading ``agent_chat.db``.
CUMULATIVE_USAGE_RUNNERS: frozenset[str] = frozenset({"agy-cli"})

# Runners whose transcripts are indexed directly from disk by
# :mod:`dodaios.costs.cli_usage_index`. When a session's ``vendor_session`` is
# present in ``cli_turns`` for the requested window, the index's per-call rows
# win over ``agent_chat.db`` so the session is never counted twice.
CLI_INDEXED_RUNNERS: frozenset[str] = frozenset(
    {"claude-cli", "codex-cli", "agy-cli", "grok-cli", "opencode-cli", "kimi-cli"}
)

# Runners whose ``result`` event reports CUMULATIVE session cost in
# ``total_cost_usd`` rather than the single turn's delta. Summing those values
# across a multi-turn persistent session produces O(N^2) inflation, so the read
# model derives per-turn cost from the turn's own token counts instead.
CUMULATIVE_COST_RUNNERS: frozenset[str] = frozenset({"claude-cli"})

# Runners whose ``result`` event reports CUMULATIVE session token totals across
# turns; the read model takes per-session deltas when reading ``agent_chat.db``.
CUMULATIVE_USAGE_RUNNERS: frozenset[str] = frozenset({"agy-cli"})

# Runners whose transcripts are indexed directly from disk by
# :mod:`dodaios.costs.cli_usage_index`. When a session's ``vendor_session`` is
# present in ``cli_turns`` for the requested window, the index's per-call rows
# win over ``agent_chat.db`` so the session is never counted twice.
CLI_INDEXED_RUNNERS: frozenset[str] = frozenset(
    {"claude-cli", "codex-cli", "agy-cli", "grok-cli", "opencode-cli", "kimi-cli"}
)

# Mission workers name their CLI in ``WorkerSpawned`` with the bare vendor
# word, not the ``-cli`` runner id the chat surface uses. Every one of these
# runs on a monthly seat; the amount the worker reports is an API-equivalent.
MISSION_SUBSCRIPTION_CLIS: frozenset[str] = frozenset(
    {"claude", "codex", "agy", "gemini", "devin"}
)

PriceSource = Literal["recorded", "derived", "free", "unknown", "subscription"]

# Providers that run on the user's own hardware: 0.00 is the correct price,
# not a missing one. Matched on the provider id as the stores record it.
LOCAL_PROVIDERS: frozenset[str] = frozenset(
    {
        "local",
        "local-realtime",
        "local-voice",
        "ollama",
        "llamacpp",
        "llama-cpp",
        "lmstudio",
        "vllm",
        "whisper-local",
        # Any OpenAI-compatible server the user points at themselves.
        "local-openai",
    }
)

# Subscription-billed runners: the seat is paid monthly, per-call metering
# does not apply. Their tokens still count, their marginal cost does not.
SUBSCRIPTION_PROVIDERS: frozenset[str] = frozenset(
    {
        "codex-subscription-realtime",
        "codex-subscription",
        "claude-subscription",
        "openai-chatgpt-subscription",
        "openai-live-subscription",
    }
)

# The other half of the same question, and the reliable one. A provider id
# cannot answer it: ``claude-api`` is one row for two billing worlds — the
# Claude Code CLI on a Max seat when it is installed, the Anthropic API
# otherwise (:mod:`dodaios.agent_chat.catalog`). Only the runner that actually
# answered the turn knows, and it is recorded on every ``turn_started``.
SUBSCRIPTION_RUNNERS: frozenset[str] = frozenset(
    {
        "claude-cli",
        "codex-cli",
        "agy-cli",
        "kimi-cli",
        "devin-cli",
        "devin-cloud-cli",
        # NOT grok-cli: Grok Build runs on the user's xAI key and records what
        # it billed per turn (costUsdTicks) — money that moved, not a seat.
    }
)


@dataclass(frozen=True, slots=True)
class CostEntry:
    """One priced unit of spend, whatever produced it.

    ``tokens_cached`` is counted separately because cache reads are billed at
    a fraction of the input rate; a source that does not report them leaves
    it at 0 rather than folding them into ``tokens_in``.
    """

    ts_ms: int
    surface: str
    role: str
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    tokens_cached: int
    cost_usd: float
    price_source: PriceSource
    ref_id: str
    """Session / mission id — the thing a user can go look at."""
    label: str
    """Short human-readable handle for ``ref_id`` (session title, prompt head)."""
    #: What a speech row actually bought, in the unit it was billed in. Zero on
    #: every token-billed row. Kept beside the tokens rather than folded into
    #: them because a character and a token are different units (BUG-177).
    chars: int = 0
    audio_ms: int = 0
    #: Which Dodaios agent spent it: a roster id, :data:`LEAD_AGENT` for the
    #: assistant itself, ``""`` for work no agent owns (coding threads, the
    #: Agentic IDE).
    agent: str = ""
    #: Of the input, what the model re-read (history, catch-up, system prompt)
    #: versus new work, in tokens; both 0 when the turn recorded no split.
    reread_tokens: int = 0
    fresh_tokens: int = 0

    @property
    def tokens_total(self) -> int:
        return self.tokens_in + self.tokens_out + self.tokens_cached

    @property
    def is_gap(self) -> bool:
        """True when tokens were spent at a price nobody knows."""
        # No token guard: both pricing functions answer ``recorded`` when
        # nothing was consumed, so ``unknown`` already means something WAS.
        # Requiring tokens hid every speech gap, which is billed in characters
        # and audio seconds and carries no tokens by design.
        return self.price_source == "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts_ms": self.ts_ms,
            "surface": self.surface,
            "role": self.role,
            "provider": self.provider,
            "model": self.model,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "tokens_cached": self.tokens_cached,
            "tokens_total": self.tokens_total,
            "cost_usd": round(self.cost_usd, 6),
            "price_source": self.price_source,
            "ref_id": self.ref_id,
            "label": self.label,
            "chars": self.chars,
            "audio_ms": self.audio_ms,
            "agent": self.agent,
        }


def price_entry(
    *,
    provider: str,
    model: str,
    tokens_in: int,
    tokens_out: int,
    recorded_usd: float,
    subscription: bool = False,
    tokens_cached: int = 0,
) -> tuple[float, PriceSource]:
    """Settle what a call actually cost and how confident that number is.

    A recorded price always wins — the source that made the call knew the
    modality (audio vs text) and we do not. Everything else is re-derived from
    the shared rate tables so a model the price table gained later stops
    showing up as free.

    ``subscription`` says a monthly seat answered the turn. The amount is still
    the API-equivalent — a seat that reports one (Claude Code does) is quoting
    exactly that, and a seat that reports nothing gets the rate tables applied
    like any other call. What changes is the label, so a report can show the
    worth of the work without claiming the money moved. A seat whose model has
    no rate anywhere is still a gap: the tokens are real and unpriced.

    ``tokens_cached`` are prompt tokens the vendor served from its cache. They
    are priced at the cache-read discount (:func:`dodaios.brain.cost.
    cache_read_fraction`), never at the full input rate and never at zero —
    for a coding agent they are nine tenths of every bill.
    """
    tokens = max(0, tokens_in) + max(0, tokens_out) + max(0, tokens_cached)
    if subscription and (tokens > 0 or recorded_usd > 0):
        if recorded_usd > 0:
            # A seat that quotes its own API-equivalent (Claude Code does)
            # is a subscription row even when it reports no token count.
            return float(recorded_usd), "subscription"
        # Lazy, like the branch below: a report of nothing but priced seats
        # never has to load the catalogue.
        from dodaios.brain.cost import calculate_cost_usd, resolve_rates

        if model and resolve_rates(model) is not None:
            return (
                calculate_cost_usd(model, tokens_in, tokens_out, tokens_cached),
                "subscription",
            )
        return 0.0, "unknown"

    if recorded_usd > 0:
        return float(recorded_usd), "recorded"

    if tokens <= 0:
        # Nothing was consumed — a 0.0 with no tokens is not a pricing gap.
        return 0.0, "recorded"

    key = (provider or "").strip().casefold()
    if key in LOCAL_PROVIDERS:
        return 0.0, "free"
    if key in SUBSCRIPTION_PROVIDERS:
        # A seat is not free: the work is worth its API-equivalent and the
        # label says a subscription covered it. "$0.00 free" for a paid seat
        # was the one thing the maintainer asked never to see (2026-08-25).
        return price_entry(
            provider=provider,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            recorded_usd=recorded_usd,
            subscription=True,
            tokens_cached=tokens_cached,
        )
    # ":free" is OpenRouter's free tier; "-free" is OpenCode's (its bundled
    # zero-cost models are named that way, e.g. nemotron-3-ultra-free).
    if model.strip().casefold().endswith((":free", "-free")):
        return 0.0, "free"

    # Lazy import: dodaios.brain.cost pulls the catalog cache and is not worth
    # loading for a request that never reaches an unpriced row.
    from dodaios.brain.cost import calculate_cost_usd, resolve_rates

    if not model or resolve_rates(model) is None:
        return 0.0, "unknown"
    return calculate_cost_usd(model, tokens_in, tokens_out, tokens_cached), "derived"


def share_in_tokens(context: Any) -> tuple[int, int]:
    """``(reread_tokens, fresh_tokens)`` of a recorded ``context``; zeros when unusable."""
    if not isinstance(context, dict):
        return 0, 0
    try:
        reread = max(0, int(context.get("reread") or 0))
        fresh = max(0, int(context.get("fresh") or 0))
    except (TypeError, ValueError):
        logging.getLogger(__name__).debug("costs: unreadable re-read split %r", context)
        return 0, 0
    if context.get("unit") == "chars":
        reread //= _CONTEXT_CHARS_PER_TOKEN
        fresh //= _CONTEXT_CHARS_PER_TOKEN
    return reread, fresh


_CONTEXT_CHARS_PER_TOKEN = 4  # keep equal to agent_chat.token_efficiency.CHARS_PER_TOKEN
