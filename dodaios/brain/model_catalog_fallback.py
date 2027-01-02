"""Static model-catalog fallback when a provider cannot be reached."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dodaios.brain.curated_models import ModelInfo


def static_fallback(
    provider: str,
    curated: Mapping[str, list[ModelInfo]],
    model_type: type[ModelInfo],
) -> list[ModelInfo]:
    models = curated.get(provider)
    if models:
        return list(models)
    try:
        from dodaios.brain.manager import TIER_DEFAULTS_BY_PROVIDER
    except ImportError:  # During manager bootstrap, no tier defaults are available yet.
        return []
    found: dict[str, ModelInfo] = {}
    for tier in ("router", "deep"):
        model_id = TIER_DEFAULTS_BY_PROVIDER.get(tier, {}).get(provider)
        if model_id:
            found.setdefault(model_id, model_type(id=model_id, label=model_id))
    return list(found.values())
