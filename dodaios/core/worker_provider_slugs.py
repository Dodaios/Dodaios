"""Which worker-provider slugs route to a direct CLI worker, and the display slug of a provider.

Pure data and one pure function, shared by the config writer, the per-operation model
selection and ``dodaios.missions.worker_runtime.provider_map`` (which re-exports them).
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "ANTIGRAVITY_SUBAGENT_CANONICAL",
    "ANTIGRAVITY_SUBAGENT_SLUGS",
    "CODEX_SUBAGENT_CANONICAL",
    "CODEX_SUBAGENT_SLUGS",
    "GROK_BUILD_SUBAGENT_CANONICAL",
    "GROK_BUILD_SUBAGENT_SLUGS",
    "canonical_worker_provider",
]

# Subagent slugs that route to the DIRECT Codex CLI worker (CodexDirectWorker),
# NOT through MAPPINGS — Codex has no worker-harness provider slug. SINGLE SOURCE
# OF TRUTH shared by /api/jarvis-agent/switch (provider_routes), the brain-tool
# path (app_control._switch_subagent), the worker selector
# (init._select_subagent_worker_kind) and the worker-env builder, so the
# acceptance set can never drift across sites (BUG-008 class). The canonical
# persisted value is "openai-codex"; "chatgpt" and the bare spoken word "codex"
# are accepted aliases (the voice gate emits "codex"; forensic 2026-06-27 a
# "set the subagent to codex" answered "codex is not a valid provider" because
# the bare alias was missing here).
CODEX_SUBAGENT_SLUGS: Final[frozenset[str]] = frozenset({"openai-codex", "chatgpt", "codex"})
CODEX_SUBAGENT_CANONICAL: Final[str] = "openai-codex"


# Subagent slugs that route to the OAuth Google-CLI worker (the GeminiWorker
# driven over the "Sign in with Google" login, billed against the Google
# subscription — no API key), NOT through MAPPINGS (no worker-harness provider
# slug). Mirror of CODEX_SUBAGENT_SLUGS so the acceptance set is a SINGLE
# SOURCE OF TRUTH shared by /api/jarvis-agent/switch, the brain-tool path, and
# the worker selector (init._select_subagent_worker_kind), and can never drift
# (BUG-008).
ANTIGRAVITY_SUBAGENT_SLUGS: Final[frozenset[str]] = frozenset({"antigravity"})
ANTIGRAVITY_SUBAGENT_CANONICAL: Final[str] = "antigravity"

# Subagent slugs that route to the DIRECT Grok Build CLI worker
# (GrokBuildDirectWorker) over the SuperGrok / X Premium+ subscription —
# NOT through MAPPINGS and NOT the xAI API-key slug ``grok``. Mirror of
# CODEX_SUBAGENT_SLUGS so the acceptance set is a SINGLE SOURCE OF TRUTH
# shared by /api/jarvis-agent/switch, the brain-tool path, and the worker
# selector (init._select_subagent_worker_kind).
GROK_BUILD_SUBAGENT_SLUGS: Final[frozenset[str]] = frozenset(
    {"grok-build", "grok-cli", "grokbuild"}
)
GROK_BUILD_SUBAGENT_CANONICAL: Final[str] = "grok-build"


def canonical_worker_provider(raw_provider: str | None) -> str | None:
    """Resolve the active Jarvis-Agent worker brain provider, for DISPLAY purposes.

    The Jarvis-Agent worker runs on ``[brain.sub_jarvis].provider`` — **NOT**
    on ``brain.primary`` (which is only the lightweight router brain). This
    normalizes the configured value to the canonical brain-provider slug used
    in :data:`MAPPINGS`, so the API-Keys UI marks the brain that *actually*
    executes heavy tasks as active.

    Mirrors the worker routing in ``dodaios/missions/init.py::_worker_factory``
    so the displayed brain never drifts from the worker that runs:

      * the legacy ``"openclaw-claude"`` alias runs the worker harness subprocess
        but is still the Claude brain -> normalize to ``"claude-api"`` for display.
      * all other slugs pass through (lower-cased, stripped).

    Note: ``"chatgpt"`` / ``"openai-codex"`` (the Codex/ChatGPT-OAuth route)
    pass through unchanged and intentionally do **not** match a MAPPINGS row —
    they have no worker-harness provider slug.

    Args:
        raw_provider: the raw ``[brain.sub_jarvis].provider`` value, or None.

    Returns:
        The canonical brain-provider slug, or ``None`` when no worker provider
        is configured (the worker then falls back to its default chain — the
        caller decides what to show in that case).
    """
    if not raw_provider:
        return None
    provider = str(raw_provider).strip().lower()
    if not provider:
        return None
    if provider == "openclaw-claude":
        return "claude-api"
    return provider
