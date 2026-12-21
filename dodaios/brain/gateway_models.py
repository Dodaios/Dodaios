"""Pick an enabled model for an unconfigured gateway without authorizing spend."""

from __future__ import annotations

import asyncio
from typing import Any

from dodaios.brain.model_catalog import CatalogResult, ModelCatalog, shared_catalog
from dodaios.core.model_selection import GATEWAY_DEFAULTS


def provider_pin(config: Any, provider: str) -> str:
    """Read the provider's own model, including older configuration shapes."""
    brain = getattr(config, "brain", None)
    providers = getattr(brain, "providers", None) or {}
    pc = (
        providers.get(provider)
        if isinstance(providers, dict)
        else getattr(providers, provider, None)
    )
    pin = pc.get("model") if isinstance(pc, dict) else getattr(pc, "model", None)
    router = getattr(brain, "router", None)
    if not pin and getattr(router, "provider", None) == provider:
        pin = getattr(router, "model", None)
    return pin.strip() if isinstance(pin, str) else ""


async def gateway_model(
    config: Any,
    provider: str,
    *,
    catalog: ModelCatalog | None = None,
    result: CatalogResult | None = None,
) -> str:
    """Resolve an unpinned chat or provider test without guessing a paid model.

    An explicit pin can be a private alias, absent from a public list. Hidden
    models are picker preferences, not a revocation of a saved selection.
    """
    from dodaios.agent_chat import agent_provider_prefs

    pin = provider_pin(config, provider)
    if pin:
        return pin

    catalog = catalog or shared_catalog()
    result = result or await catalog.list_models(provider)
    if result.source not in {"live", "cache"} or result.stale:
        return ""
    hidden = set((await asyncio.to_thread(agent_provider_prefs.load)).hidden(provider))
    # The UI's "free" label is only a search hint. Never auto-select a
    # paid id, an unknown NIM price, or a conflicting price on a :free id.
    eligible = [
        m.id
        for m in result.models
        if m.id not in hidden
        and (
            (provider == "openrouter" and m.id.endswith(":free") and m.pricing in (None, (0, 0)))
            or (provider == "nvidia" and m.pricing == (0, 0))
        )
    ]
    preferred = GATEWAY_DEFAULTS[provider]
    return preferred if preferred in eligible else next(iter(eligible), "")
