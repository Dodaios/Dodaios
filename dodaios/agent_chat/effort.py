"""Reasoning-effort levels per agent-chat provider.

Every provider exposes its own ladder: Claude Code takes ``--effort low |
medium | high | xhigh | max`` (and ``ultracode``), the Codex CLI ``low .. ultra`` (per model), the
OpenAI API ``none .. max`` (per model), Gemini 3 has three ``thinking_level``
steps, Antigravity's ``agy`` takes ``low .. max`` (per model, none on its
Orchestrators). The picker in the
composer shows exactly the ladder of the provider in use, and
:func:`normalize_effort` folds a picked level onto the nearest one a provider
accepts when the two disagree (a session that moves from Codex to Gemini
keeps "high"; "xhigh" becomes Gemini's "high").

Single source of truth: the frontend receives these lists through
``GET /api/agent-chat/catalog`` and never mirrors them (AP-4).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

# The universal ordering — every provider ladder is a sub-sequence of this.
ORDER: Final[tuple[str, ...]] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    # Keep delegation modes opt-in when changing models.
    "persistent",
    "ultra",
    "ultracode",
)

# Provider id -> (offered levels in ascending order, default level).
# ``""`` as default means "leave it to the provider" and is shown as
# "Default" in the picker; it is only used for providers whose models vary
# too much to pick one honest default (OpenRouter, NVIDIA NIM, local servers).
_LADDERS: Final[dict[str, tuple[tuple[str, ...], str]]] = {
    # Anthropic low/medium/high/xhigh/max — one ladder for both runners.
    # Claude Code takes it as ``--effort``; the API takes it as
    # ``output_config.effort`` plus adaptive thinking on the models that
    # have it (``_anthropic_base.reasoning_kwargs``, which snaps a level a
    # model does not offer down to its nearest one). So the pick means the
    # same thing on the front page's chat, where the API always answers, as
    # it does on a Claude Code seat in the IDE's.
    # ``ultracode`` is Claude Code's own top step: ``--effort max`` plus the
    # session-scoped ``ultracode`` setting (standing multi-agent workflow
    # orchestration). The catalog offers it only where Claude Code answers;
    # the API runner treats it as ``max``.
    "claude-api": (("low", "medium", "high", "xhigh", "max", "ultracode"), "high"),
    # OpenAI reasoning.effort for the GPT-5 family (``max`` since GPT-5.6;
    # ``minimal`` only on the older 5.x — the plugin retries without a level
    # the model rejects).
    "openai": (("none", "minimal", "low", "medium", "high", "xhigh", "max"), "medium"),
    # Codex CLI ``model_reasoning_effort`` (codex 0.149: low..xhigh on every
    # current model, ``max`` on the 5.6 family, ``ultra`` = max + automatic
    # task delegation on terra/sol). The catalog narrows it per model.
    "openai-codex": (("low", "medium", "high", "xhigh", "max", "persistent", "ultra"), "medium"),
    # Gemini 3 thinking_level. MINIMAL exists on some 3.x models but 400s on
    # others (3.7-flash), and the plugin maps nothing onto it — so it is not
    # offered here; 2.5 maps onto budgets, the plugin handles both.
    "gemini": (("low", "medium", "high"), "medium"),
    "vertex": (("low", "medium", "high"), "medium"),
    # agy --effort (agy 1.5). The catalog narrows it per model.
    "antigravity": (("low", "medium", "high", "xhigh", "max"), "medium"),
    # OpenRouter forwards reasoning.effort to whatever sits behind the slug.
    "openrouter": (("", "none", "low", "medium", "high", "xhigh"), ""),
    # Same gateway shape as OpenRouter: the model behind the alias decides.
    "litellm": (("", "none", "low", "medium", "high", "xhigh"), ""),
    "omniroute": (("", "none", "low", "medium", "high", "xhigh"), ""),
    # xAI reasoning_effort: grok-4.7 and grok-4.6 take low..xhigh (their own
    # default is high). grok-4.5 stops at high and treats xhigh as high.
    # "" leaves the model's own default alone.
    "grok": (("", "low", "medium", "high", "xhigh"), ""),
    "grok-build": (("", "low", "medium", "high", "xhigh"), ""),
    # No knob to offer: OpenCode's ``--variant`` names are the model's own
    # and differ per provider, Kimi sets effort in its config, GLM's endpoint
    # takes no effort flag and the DeepSeek harness has none — so the pick
    # disappears, exactly as it does on a pane of the same CLI
    # (``dodaios.workspace.agents`` launch picks).
    "opencode": (("",), ""),
    "kimi": (("",), ""),
    "glm": (("",), ""),
    "deepseek-harness": (("",), ""),
    "deepseek": (("",), ""),
    "cursor": (("",), ""),
    # Devin models encode reasoning effort in variant UIDs (low..max, none on
    # GPT-6 Sol/5.x); ``read_devin_models`` narrows the ladder per family and
    # leaves single-variant families (Adaptive) empty.
    "devin": (("", "none", "low", "medium", "high", "xhigh", "max"), ""),
    "nvidia": (("", "none", "low", "medium", "high"), ""),
    "ollama": (("", "none", "low", "medium", "high", "max"), ""),
    "local-openai": (("", "none", "low", "medium", "high"), ""),
}

_FALLBACK_LADDER: Final[tuple[tuple[str, ...], str]] = (("", "low", "medium", "high"), "")


def effort_levels(provider: str) -> tuple[str, ...]:
    """The ladder the composer offers for ``provider`` (ascending)."""
    return _LADDERS.get((provider or "").strip().lower(), _FALLBACK_LADDER)[0]


def default_effort(provider: str) -> str:
    """The level a fresh session on ``provider`` starts with."""
    return _LADDERS.get((provider or "").strip().lower(), _FALLBACK_LADDER)[1]


_CLAUDE_OPUS_GEN_RE: Final[re.Pattern[str]] = re.compile(r"\bclaude-opus-(\d+)\b")


def model_family_default_effort(model: str) -> str:
    """Family-level default effort for vendors whose discovery omits per-model defaults.

    Matches by model family rather than exact version so newer releases in the
    same line (e.g. ``claude-fable-5-3``, ``claude-opus-6``) inherit the right
    default automatically without a table update. Returns ``""`` when no family
    override applies (caller falls back to the provider's default).
    """
    slug = (model or "").strip().lower()
    if not slug:
        return ""
    if "claude-fable" in slug:
        return "medium"
    opus_match = _CLAUDE_OPUS_GEN_RE.search(slug)
    if opus_match and int(opus_match.group(1)) >= 5:
        return "xhigh"
    return ""


def default_effort_for_model(
    provider: str,
    model: str,
    ladder: Sequence[str] | None = None,
    *,
    explicit: str = "",
) -> str:
    """Resolve the concrete default effort for ``(provider, model)``.

    Priority order:
    1. ``explicit`` — live per-model default from a CLI catalog (Codex
       ``defaultReasoningEffort``, Grok ``reasoning_effort`` / ``default: true``)
       or a curated model override.
    2. :func:`model_family_default_effort` — family default for vendors whose
       discovery omits per-model defaults (e.g. Claude Opus 5+ -> ``xhigh``,
       Claude Fable -> ``medium``).
    3. :func:`default_effort` — the provider's own default level.

    The winning candidate is snapped onto ``ladder`` (or the provider ladder
    when ``ladder`` is ``None``) so an unsupported level never leaks into the
    UI. Returns ``""`` when the model has no effort knob or when the provider
    is an aggregator whose default genuinely varies by upstream model
    (OpenRouter, LiteLLM, local servers).
    """
    effective = effort_levels(provider) if ladder is None else ladder
    offered = [lvl for lvl in effective if lvl]
    if not offered:
        return ""
    candidate = (
        (explicit or "").strip().lower()
        or model_family_default_effort(model)
        or default_effort(provider)
    )
    if not candidate:
        return ""
    return candidate if candidate in offered else snap_to_ladder(candidate, offered)


def effort_note(
    provider: str, effort: str, model_ladder: tuple[str, ...] | list[str] | None = None
) -> str:
    """Tell the model the reasoning effort its turn really runs on.

    A model does not see the level's name — only how long it may think — so
    asked "which effort are you on?" it guesses, and a guess like "low" on a
    seat the person set to medium reads as a broken picker. ``effort`` is the
    level the runner actually passes on; the CLI runners put this block in
    front of the message, the API runner in the system prompt. ``""`` when
    the provider — or the picked model (an empty ``model_ladder``) — has no
    effort knob at all.
    """
    if not any(effort_levels(provider)):
        return ""
    if model_ladder is not None and not any(model_ladder):
        return ""
    level = effort or "the provider's own default"
    return (
        "<jarvis_turn_settings>\n"
        f"Reasoning effort for this turn: {level} (as selected in the Dodaios composer). "
        "If asked about your effort level, report exactly this.\n"
        "</jarvis_turn_settings>\n\n"
    )


def snap_to_ladder(level: str | None, ladder: tuple[str, ...] | list[str]) -> str:
    """Fold ``level`` onto ``ladder`` (a model's own levels), lower neighbour first.

    ``""``/``None`` passes through (provider default); an empty ladder means
    the model has no knob and returns ``""``.
    """
    picked = (level or "").strip().lower()
    offered = [lvl for lvl in ladder if lvl]
    if not picked or not offered:
        return "" if not offered else picked if picked in offered else ""
    if picked in offered:
        return picked
    if picked not in ORDER:
        return offered[0]
    idx = ORDER.index(picked)
    lower = [lvl for lvl in offered if lvl in ORDER and ORDER.index(lvl) <= idx]
    return lower[-1] if lower else offered[0]


def effort_for_model(
    provider: str, level: str | None, model_ladder: tuple[str, ...] | list[str] | None
) -> str:
    """The level a turn really runs on: the provider fold, then the model's own.

    ``model_ladder`` is the picked model's ``efforts`` from the catalog
    (``None`` = the provider ladder applies unchanged; empty = the model has
    no effort knob). The CLIs fold an unsupported level silently — Claude
    Code sends ``high`` for ``--effort xhigh`` on Opus 4.6 — so the runner
    must pass, and tell the model, the folded level rather than the pick.
    The composer applies the same rule (``snapEffort`` in the frontend).
    """
    picked = (level or "").strip().lower()
    if model_ladder is not None and picked and picked in model_ladder:
        # The model's own list is the newer word (a level a CLI added after
        # this table was written): it wins over the provider ladder.
        return picked
    effort = normalize_effort(provider, level)
    if not effort and "" not in effort_levels(provider):
        # The picker cannot offer "Default" on this ladder, so it shows the
        # provider's default level — run that, not whatever the CLI's own
        # settings file happens to say.
        effort = default_effort(provider)
    if model_ladder is None:
        return effort
    return snap_to_ladder(effort, model_ladder)


def normalize_effort(provider: str, level: str | None) -> str:
    """Fold ``level`` onto the nearest level ``provider`` accepts.

    ``""``/``None`` means "provider default" and passes through. A level the
    provider offers passes through unchanged. Anything else snaps to the
    closest offered level on the universal ladder, preferring the lower
    neighbour (a stronger model that cannot go higher should not silently
    cost more): ``xhigh`` on Gemini -> ``high``; ``none`` on Claude Code ->
    ``low``; ``max`` on Codex -> ``xhigh``.
    """
    picked = (level or "").strip().lower()
    if not picked:
        return ""
    offered = [lvl for lvl in effort_levels(provider) if lvl]
    if picked in offered:
        return picked
    if picked not in ORDER or not offered:
        return default_effort(provider)
    idx = ORDER.index(picked)
    lower = [lvl for lvl in offered if ORDER.index(lvl) <= idx]
    if lower:
        return lower[-1]
    return offered[0]
