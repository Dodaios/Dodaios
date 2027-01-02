"""Presentation-only pricing and usage-hint metadata for chat model pickers.

Single source of truth shared by ``GET /api/agent-chat/catalog`` and
``GET /api/providers/{provider_id}/models``. Every field here is advisory UI
data and must never gate model routing, fallback, or execution (AP-21).

Billing honesty rules (matching ``dodaios/costs/model.py``):
- Subscription seats are labelled ``"subscription"`` (never ``"free"``) and
  still carry their API reference rates when known so the UI can show
  relative quota weight alongside inclusion.
- Local hardware providers are labelled ``"local"``.
- Explicit zero-cost cloud models (``:free``, ``-free``, verified ``(0, 0)``)
  are labelled ``"free"``.
- Unknown metered API rates return ``pricing=None`` — never fabricated ``$0``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Final, Literal

from dodaios.brain.cost import resolve_rates

BillingKind = Literal["api", "subscription", "free", "local"]
CostTier = Literal["free", "low", "medium", "high", "premium"]
UseCase = Literal["thinking", "coding", "everyday", "fast"]

_LOCAL_PROVIDERS: Final[frozenset[str]] = frozenset(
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
        "local-openai",
    }
)

_SUBSCRIPTION_PROVIDERS: Final[frozenset[str]] = frozenset(
    {
        "codex-subscription-realtime",
        "codex-subscription",
        "claude-subscription",
        "devin",
        "devin-cloud",
    }
)

_SUBSCRIPTION_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "claude-cli",
        "codex-cli",
        "agy-cli",
        "kimi-cli",
        "devin-cli",
        "devin-cloud-cli",
    }
)

#: Verified zero-cost model ids that carry no ``:free`` / ``-free`` suffix.
_EXPLICIT_FREE_IDS: Final[frozenset[str]] = frozenset({"opencode/big-pickle"})

_BRACKET_SUFFIX_RE = re.compile(r"\[[^\]]*\]$")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

_EXACT_USE_CASE: Final[dict[str, UseCase]] = {
    "opusplan": "thinking",
    "opus": "thinking",
    "sonnet": "coding",
    "haiku": "fast",
    "deepseek-reasoner": "thinking",
    "deepseek-r1": "thinking",
    "deepseek-v4-pro": "coding",
    "deepseek-v4-flash": "fast",
    "deepseek-flash": "fast",
    "deepseek-chat": "everyday",
    "gpt-4o": "everyday",
    "gpt-4o-mini": "fast",
    "gemini-3-flash": "fast",
    "gemini-3-flash-preview": "fast",
}

_THINKING_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "fable",
        "mythos",
        "opus",
        "astra",
        "neon",
        "reasoner",
        "thinking",
        "heavy",
        "qwq",
        "orchestrator",
        "o1",
        "o3",
        "o4",
        "r1",
    }
)

_CODING_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "sonnet",
        "sol",
        "terra",
        "codex",
        "coder",
        "codestral",
        "devstral",
        "carbon",
        "argon",
        "build",
        "swe",
    }
)

_FAST_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "haiku",
        "mini",
        "nano",
        "luna",
        "lite",
        "air",
        "small",
        "fast",
    }
)

_EVERYDAY_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "hydrogen",
        "flash",
        "chat",
        "grok",
        "mistral",
        "oss",
    }
)


@dataclass(frozen=True, slots=True)
class ModelPricingInfo:
    """Resolved presentation pricing for one model."""

    billing: BillingKind
    input_per_mtok: float | None = None
    output_per_mtok: float | None = None
    cost_tier: CostTier | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"billing": self.billing}
        if self.input_per_mtok is not None:
            out["input_per_mtok"] = self.input_per_mtok
        if self.output_per_mtok is not None:
            out["output_per_mtok"] = self.output_per_mtok
        if self.cost_tier is not None:
            out["cost_tier"] = self.cost_tier
        return out


@dataclass(frozen=True, slots=True)
class ModelPresentation:
    """Presentation metadata attached to a chat picker model entry."""

    pricing: ModelPricingInfo | None = None
    use_case: UseCase | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.pricing is not None:
            out["pricing"] = self.pricing.to_dict()
        if self.use_case is not None:
            out["use_case"] = self.use_case
        return out


def classify_cost_tier(
    rates: tuple[float, float] | None,
    billing: BillingKind,
) -> CostTier | None:
    """Map per-1M token rates to a coarse cost tier for visual styling."""
    if billing in ("local", "free"):
        return "free"
    if rates is None:
        return None
    in_usd, out_usd = rates
    if in_usd == 0.0 and out_usd == 0.0:
        return "free"
    if out_usd <= 2.0:
        return "low"
    if out_usd <= 12.0:
        return "medium"
    if out_usd <= 30.0:
        return "high"
    return "premium"


def _resolve_model_rates(
    model_id: str,
    rates: tuple[float, float] | None,
) -> tuple[float, float] | None:
    if rates is not None:
        return rates
    cleaned = (model_id or "").strip()
    if not cleaned:
        return None
    direct = resolve_rates(cleaned)
    if direct is not None:
        return direct
    if "[" in cleaned:
        stripped = _BRACKET_SUFFIX_RE.sub("", cleaned).strip()
        if stripped and stripped != cleaned:
            return resolve_rates(stripped)
    return None


def _is_explicit_free(
    model_id: str,
    label: str,
    rates: tuple[float, float] | None,
) -> bool:
    low_id = (model_id or "").strip().casefold()
    low_label = (label or "").strip().casefold()
    if low_id in _EXPLICIT_FREE_IDS or low_id.endswith((":free", "-free")):
        return True
    if "(free)" in low_label:
        return True
    return rates is not None and rates[0] == 0.0 and rates[1] == 0.0


def _normalized_stem(model_id: str) -> str:
    cleaned = (model_id or "").strip().casefold()
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    cleaned = cleaned.partition(":")[0]
    return _BRACKET_SUFFIX_RE.sub("", cleaned).strip()


def classify_use_case(model_id: str, label: str = "") -> UseCase | None:
    """Infer an advisory usage hint from a model's family/tier naming.

    Returns ``None`` for unrecognized custom models rather than guessing.
    """
    stem = _normalized_stem(model_id)
    if not stem and not label.strip():
        return None
    if stem in _EXACT_USE_CASE:
        return _EXACT_USE_CASE[stem]

    tokens = set(_TOKEN_SPLIT_RE.split(f"{stem} {label.casefold()}")) - {""}
    if not tokens:
        return None

    # Explicit coding/build variants keep "coding" even when paired with "-fast"
    # (e.g. grok-4.7-build-fast) or "pro" (e.g. gpt-6.2-sol-pro).
    if "build" in tokens:
        return "coding"
    if tokens & _THINKING_TOKENS:
        return "thinking"
    if "lite" in tokens or "mini" in tokens or "nano" in tokens:
        return "fast"
    if tokens & _CODING_TOKENS:
        return "coding"
    if "pro" in tokens and ("gemini" in tokens or "gpt" in tokens):
        return "thinking"
    if "glm" in tokens:
        return "fast" if ("flash" in tokens or "flashx" in tokens or "air" in tokens) else "coding"
    if "kimi" in tokens and any(t.startswith("k2") for t in tokens):
        return "coding"
    if "grok" in tokens and ("6" in tokens or "7" in tokens):
        return "coding"
    if tokens & _FAST_TOKENS:
        return "fast"
    if "gpt" in tokens and "5" in tokens:
        return "thinking" if "5" in tokens and stem.startswith("gpt-5.5") else "coding"
    if tokens & _EVERYDAY_TOKENS:
        return "everyday"
    return None


def resolve_model_presentation(
    *,
    model_id: str,
    label: str = "",
    provider_id: str = "",
    runner: str = "",
    keyless: bool = False,
    rates: tuple[float, float] | None = None,
) -> ModelPresentation:
    """Compute honest presentation pricing and usage hint for one model."""
    provider_key = (provider_id or "").strip().casefold()
    runner_key = (runner or "").strip().casefold()
    use_case = classify_use_case(model_id, label)

    if keyless or provider_key in _LOCAL_PROVIDERS:
        return ModelPresentation(
            pricing=ModelPricingInfo(billing="local", cost_tier="free"),
            use_case=use_case,
        )

    resolved = _resolve_model_rates(model_id, rates)

    if runner_key in _SUBSCRIPTION_RUNNERS or provider_key in _SUBSCRIPTION_PROVIDERS:
        pricing = ModelPricingInfo(
            billing="subscription",
            input_per_mtok=resolved[0] if resolved is not None else None,
            output_per_mtok=resolved[1] if resolved is not None else None,
            cost_tier=classify_cost_tier(resolved, "subscription"),
        )
        return ModelPresentation(pricing=pricing, use_case=use_case)

    if _is_explicit_free(model_id, label, resolved):
        return ModelPresentation(
            pricing=ModelPricingInfo(
                billing="free",
                input_per_mtok=0.0,
                output_per_mtok=0.0,
                cost_tier="free",
            ),
            use_case=use_case,
        )

    if resolved is not None:
        return ModelPresentation(
            pricing=ModelPricingInfo(
                billing="api",
                input_per_mtok=resolved[0],
                output_per_mtok=resolved[1],
                cost_tier=classify_cost_tier(resolved, "api"),
            ),
            use_case=use_case,
        )

    return ModelPresentation(pricing=None, use_case=use_case)


def _entry_rates(entry: dict[str, Any]) -> tuple[float, float] | None:
    """Read optional ``(input_per_mtok, output_per_mtok)`` hints embedded in a catalog row."""
    raw_in = entry.get("input_per_mtok")
    raw_out = entry.get("output_per_mtok")
    if isinstance(raw_in, bool) or isinstance(raw_out, bool):
        return None
    if not isinstance(raw_in, (int, float)) or not isinstance(raw_out, (int, float)):
        return None
    in_usd, out_usd = float(raw_in), float(raw_out)
    if not (math.isfinite(in_usd) and math.isfinite(out_usd)) or in_usd < 0 or out_usd < 0:
        return None
    return (in_usd, out_usd)


def enrich_model_dict(
    entry: dict[str, Any],
    *,
    provider_id: str = "",
    runner: str = "",
    keyless: bool = False,
    rates: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Return a shallow copy of ``entry`` with ``pricing`` and ``use_case`` attached."""
    model_id = str(entry.get("id") or "")
    label = str(entry.get("label") or "")
    effective_rates = rates if rates is not None else _entry_rates(entry)
    pres = resolve_model_presentation(
        model_id=model_id,
        label=label,
        provider_id=provider_id,
        runner=runner,
        keyless=keyless,
        rates=effective_rates,
    )
    extra = pres.to_dict()
    base = {k: v for k, v in entry.items() if k not in ("input_per_mtok", "output_per_mtok")}
    return {**base, **extra} if extra else base
