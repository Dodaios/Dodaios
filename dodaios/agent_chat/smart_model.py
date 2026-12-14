"""Smart model selection modes (``intelligent``, ``balanced``, ``fastest``).

Pure, runner-agnostic selector that picks the best available model for any
configured provider/runner from the live or cached catalog without hardcoding
any single CLI. Scoring derives exclusively from model capabilities, tier
signals, use-case classification, effort ladders, and pricing hints.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from dodaios.agent_chat.catalog import ProviderRow, claude_code_models, provider_row
from dodaios.agent_chat.model_fallback import tier_of
from dodaios.brain.curated_models import CURATED_MODELS, ModelInfo
from dodaios.brain.model_presentation import (
    classify_cost_tier,
    classify_use_case,
    resolve_model_presentation,
)

log = logging.getLogger(__name__)

SmartModelMode = Literal["intelligent", "balanced", "fastest"]

SMART_MODEL_MODES: Final[tuple[SmartModelMode, ...]] = ("intelligent", "balanced", "fastest")

#: Meta-alias ids that delegate model choice internally; skipped whenever
#: concrete models are available so each mode picks a deterministic model.
_ALIAS_IDS: Final[frozenset[str]] = frozenset({"best", "opusplan", "auto", "adaptive"})


@dataclass(frozen=True, slots=True)
class SmartModelPick:
    """Result of selecting a model for a provider/runner under a smart mode."""

    provider: str
    runner: str
    mode: SmartModelMode
    model: str
    label: str
    reason: str
    source: str
    candidates_considered: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "runner": self.runner,
            "mode": self.mode,
            "model": self.model,
            "label": self.label,
            "reason": self.reason,
            "source": self.source,
            "candidates_considered": self.candidates_considered,
        }


@dataclass(frozen=True, slots=True)
class _Candidate:
    id: str
    label: str
    efforts: tuple[str, ...]
    note: str
    rates: tuple[float, float] | None
    index: int


def is_valid_mode(mode: str | None) -> bool:
    """Return True when ``mode`` is one of :data:`SMART_MODEL_MODES`."""
    return (mode or "").strip().lower() in SMART_MODEL_MODES


def normalize_mode(mode: str | None, *, default: SmartModelMode | None = None) -> SmartModelMode:
    """Normalize a smart-model mode or raise ``ValueError`` when invalid."""
    cleaned = (mode or "").strip().lower()
    if not cleaned and default is not None:
        return default
    if cleaned in SMART_MODEL_MODES:
        return cleaned  # type: ignore[return-value]
    allowed = ", ".join(SMART_MODEL_MODES)
    raise ValueError(f"Unknown smart model mode {mode!r}; expected one of: {allowed}")


def _to_candidate(entry: Any, index: int) -> _Candidate | None:
    """Normalize a dict, ``ModelInfo``, or ``CuratedModel`` into a candidate."""
    if isinstance(entry, Mapping):
        mid = str(entry.get("id") or "").strip()
        if not mid:
            return None
        label = str(entry.get("label") or mid).strip()
        raw_efforts = entry.get("efforts") or ()
        efforts = tuple(str(e).strip() for e in raw_efforts if str(e).strip())
        note = str(entry.get("note") or "").strip()
        rates = _extract_rates(entry)
        return _Candidate(mid, label, efforts, note, rates, index)

    mid = str(getattr(entry, "id", "") or "").strip()
    if not mid:
        return None
    label = str(getattr(entry, "label", "") or mid).strip()
    raw_efforts = getattr(entry, "efforts", None) or ()
    efforts = tuple(str(e).strip() for e in raw_efforts if str(e).strip())
    note = str(getattr(entry, "note", "") or "").strip()
    pricing = getattr(entry, "pricing", None)
    rates = pricing if isinstance(pricing, tuple) and len(pricing) == 2 else None
    return _Candidate(mid, label, efforts, note, rates, index)


def _extract_rates(entry: Mapping[str, Any]) -> tuple[float, float] | None:
    pricing = entry.get("pricing")
    if isinstance(pricing, Mapping):
        in_val = pricing.get("input_per_mtok")
        out_val = pricing.get("output_per_mtok")
        if isinstance(in_val, int | float) and isinstance(out_val, int | float):
            return (float(in_val), float(out_val))
    in_val = entry.get("input_per_mtok")
    out_val = entry.get("output_per_mtok")
    if isinstance(in_val, int | float) and isinstance(out_val, int | float):
        return (float(in_val), float(out_val))
    return None


def _is_alias(candidate: _Candidate) -> bool:
    return candidate.note.lower() == "alias" or candidate.id.lower() in _ALIAS_IDS


def _load_provider_candidates(
    provider: str,
    row: ProviderRow | None,
    runner: str,
) -> tuple[list[_Candidate], str]:
    """Resolve available candidates from live caches, falling back to curated rosters."""
    if runner not in ("api", "brain", "unknown", ""):
        cli_candidates = _load_cli_candidates(provider, row, runner)
        if cli_candidates[0]:
            return cli_candidates

    api_candidates = _load_api_candidates(provider, row)
    if api_candidates[0]:
        return api_candidates

    if row is not None and row.curated_models:
        return _normalize_list(row.curated_models), "curated"
    return [], "default"


def _load_cli_candidates(
    provider: str,
    row: ProviderRow | None,
    runner: str,
) -> tuple[list[_Candidate], str]:
    from dodaios.agent_chat import model_lists

    try:
        recalled = model_lists.recall(runner)
    except Exception as exc:  # noqa: BLE001 — unreadable cache falls back to curated roster
        log.debug("smart_model: recalled CLI models unreadable for %s: %s", runner, exc)
        recalled = None
    if recalled:
        return _normalize_list(recalled), "catalog"
    if provider == "claude-api" and runner == "claude-cli":
        return _normalize_list(claude_code_models()), "curated"
    if row is not None and row.curated_models:
        return _normalize_list(row.curated_models), "curated"
    return [], "default"


def _load_api_candidates(
    provider: str,
    row: ProviderRow | None,
) -> tuple[list[_Candidate], str]:
    from dodaios.brain.model_catalog import shared_catalog

    try:
        cached = shared_catalog().cached_models(provider)
    except Exception as exc:  # noqa: BLE001 — unreadable cache falls back to curated roster
        log.debug("smart_model: cached API catalog unreadable for %s: %s", provider, exc)
        cached = ()
    if cached:
        return _normalize_list(cached), "catalog"
    curated: Sequence[ModelInfo] = CURATED_MODELS.get(provider, ())
    if curated:
        return _normalize_list(curated), "curated"
    if row is not None and row.curated_models:
        return _normalize_list(row.curated_models), "curated"
    return [], "default"


def _normalize_list(raw: Sequence[Any]) -> list[_Candidate]:
    out: list[_Candidate] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw):
        cand = _to_candidate(item, idx)
        if cand is None or cand.id in seen:
            continue
        seen.add(cand.id)
        out.append(cand)
    return out


def _score_intelligent(
    use_case: str | None,
    tier: int | None,
    cost_tier: str | None,
    effort_count: int,
) -> float:
    score = 0.0
    score += {0: 45.0, 1: 36.0, 2: 18.0, 3: -18.0}.get(tier if tier is not None else -1, 0.0)
    score += {"thinking": 32.0, "coding": 20.0, "everyday": 6.0, "fast": -22.0}.get(
        use_case or "", 0.0
    )
    score += {"premium": 8.0, "high": 6.0, "medium": 2.0, "low": -4.0, "free": -4.0}.get(
        cost_tier or "", 0.0
    )
    score += min(effort_count * 2.0, 10.0)
    return score


def _score_balanced(
    use_case: str | None,
    tier: int | None,
    cost_tier: str | None,
    effort_count: int,
) -> float:
    score = 0.0
    score += {2: 36.0, 1: 18.0, 3: 6.0, 0: 2.0}.get(tier if tier is not None else -1, 0.0)
    score += {"coding": 34.0, "everyday": 32.0, "thinking": 10.0, "fast": 4.0}.get(
        use_case or "", 0.0
    )
    score += {"medium": 18.0, "low": 12.0, "free": 8.0, "high": 4.0, "premium": -10.0}.get(
        cost_tier or "", 0.0
    )
    score += min(effort_count, 4) * 1.0
    return score


def _score_fastest(
    use_case: str | None,
    tier: int | None,
    cost_tier: str | None,
    effort_count: int,
) -> float:
    score = 0.0
    score += {3: 40.0, 2: 12.0, 1: -20.0, 0: -28.0}.get(tier if tier is not None else -1, 0.0)
    score += {"fast": 42.0, "everyday": 22.0, "coding": -4.0, "thinking": -26.0}.get(
        use_case or "", 0.0
    )
    score += {"free": 20.0, "low": 22.0, "medium": 6.0, "high": -12.0, "premium": -20.0}.get(
        cost_tier or "", 0.0
    )
    if effort_count == 0:
        score += 4.0
    return score


def _score_candidate(
    cand: _Candidate,
    *,
    mode: SmartModelMode,
    provider: str,
    runner: str,
    keyless: bool,
) -> tuple[float, int]:
    """Return ``(score, -index)`` so higher scores win and earlier catalog rows break ties."""
    pres = resolve_model_presentation(
        model_id=cand.id,
        label=cand.label,
        provider_id=provider,
        runner=runner,
        keyless=keyless,
        rates=cand.rates,
    )
    use_case = pres.use_case or classify_use_case(cand.id, cand.label)
    tier = tier_of(cand.id)
    cost_tier = (
        pres.pricing.cost_tier
        if pres.pricing is not None
        else classify_cost_tier(cand.rates, "local" if keyless else "api")
    )
    effort_count = sum(1 for e in cand.efforts if e.lower() != "none")
    if mode == "intelligent":
        score = _score_intelligent(use_case, tier, cost_tier, effort_count)
    elif mode == "fastest":
        score = _score_fastest(use_case, tier, cost_tier, effort_count)
    else:
        score = _score_balanced(use_case, tier, cost_tier, effort_count)
    return (score, -cand.index)


def _reason_for(mode: SmartModelMode, cand: _Candidate) -> str:
    use_case = classify_use_case(cand.id, cand.label)
    if mode == "intelligent":
        return f"Highest capability model available ({use_case or 'frontier'})."
    if mode == "fastest":
        return f"Fastest low-latency model available ({use_case or 'lightweight'})."
    return f"Best quality-to-speed balance available ({use_case or 'everyday'})."


def select_smart_model(
    provider: str,
    mode: SmartModelMode | str = "balanced",
    *,
    models: Sequence[Any] | None = None,
    runner: str = "",
    surface: str = "agent",
    excluded: Collection[str] = (),
    respect_prefs: bool = True,
) -> SmartModelPick:
    """Select the optimal available model for ``provider`` under ``mode``.

    Works across every configured provider and runner (coding CLIs, ACP
    runtimes, direct API providers, local servers) using live/cached catalog
    entries and capability/tier signals rather than hardcoded CLI branches.
    """
    pid = (provider or "").strip().lower()
    if not pid:
        raise ValueError("Provider must not be empty")
    normalized_mode = normalize_mode(mode)
    row = provider_row(pid)
    effective_runner = runner.strip() if runner else _resolve_runner_safe(pid, surface)
    keyless = bool(row.keyless) if row is not None else pid in {"ollama", "local-openai"}

    if models is not None:
        candidates = _normalize_list(models)
        source = "catalog"
    else:
        candidates, source = _load_provider_candidates(pid, row, effective_runner)

    blocked = {m.strip() for m in excluded if m and m.strip()}
    if respect_prefs:
        blocked |= _hidden_models(pid)

    usable = [c for c in candidates if c.id not in blocked]
    concrete = [c for c in usable if not _is_alias(c)]
    pool = concrete if concrete else usable

    if not pool:
        default_id = row.default_model if row is not None else ""
        return SmartModelPick(
            provider=pid,
            runner=effective_runner,
            mode=normalized_mode,
            model=default_id,
            label=default_id or "Default",
            reason="Runner manages its own default model.",
            source="default",
            candidates_considered=0,
        )

    winner = max(
        pool,
        key=lambda cand: _score_candidate(
            cand,
            mode=normalized_mode,
            provider=pid,
            runner=effective_runner,
            keyless=keyless,
        ),
    )
    return SmartModelPick(
        provider=pid,
        runner=effective_runner,
        mode=normalized_mode,
        model=winner.id,
        label=winner.label,
        reason=_reason_for(normalized_mode, winner),
        source=source,
        candidates_considered=len(pool),
    )


def _resolve_runner_safe(provider: str, surface: str) -> str:
    try:
        from dodaios.agent_chat.service import resolve_runner

        return resolve_runner(provider, surface=surface)
    except Exception as exc:  # noqa: BLE001 — fallback to static row runner
        log.debug("smart_model: resolve_runner failed for %s: %s", provider, exc)
        row = provider_row(provider)
        return row.runner if row is not None else "unknown"


def _hidden_models(provider: str) -> set[str]:
    try:
        from dodaios.agent_chat import agent_provider_prefs

        return set(agent_provider_prefs.load().hidden(provider))
    except Exception as exc:  # noqa: BLE001 — unreadable prefs mean nothing hidden
        log.debug("smart_model: hidden models unreadable for %s: %s", provider, exc)
        return set()


__all__ = [
    "SMART_MODEL_MODES",
    "SmartModelMode",
    "SmartModelPick",
    "is_valid_mode",
    "normalize_mode",
    "select_smart_model",
]
