"""Override fallback chain construction and lazy credential probing for BrainManager."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dodaios.brain.manager import BrainManager
    from dodaios.brain.turn_override import TurnOverride

log = logging.getLogger(__name__)


def override_spare_credential_ready(provider: str) -> bool:
    """Whether one non-picked override fallback has a usable key, login, or local runtime.

    This probe runs lazily from the provider-chain worker only after the pick
    has failed; building a chain must never wait on keyring or CLI-status I/O.
    """
    try:
        from dodaios.brain.app_control import get_spec, is_credential_present
        from dodaios.core.config import get_jarvis_agent_secret, get_provider_secret

        spec = get_spec(provider)
        if spec is None:
            return bool(get_jarvis_agent_secret(provider) or get_provider_secret(provider))
        if spec.auth_mode == "none":
            return True
        if spec.auth_mode == "api_key":
            return bool(
                get_jarvis_agent_secret(provider)
                or get_provider_secret(provider)
                or is_credential_present(spec)
            )
        return bool(is_credential_present(spec))
    except (ImportError, OSError, ValueError, RuntimeError):
        log.debug("override fallback credential probe failed for %s", provider, exc_info=True)
        return False


def build_override_chain(
    mgr: BrainManager, override: TurnOverride, level: str
) -> list[tuple[str, str | None]]:
    """The chain for a caller-picked turn: the pick first, then spare seats.

    The person's pick always gets the first attempt. When that seat is
    quota-refused or rate-limited, the turn walks the other registered
    brain providers instead of converting a recoverable seat exhaustion
    into a chat error. Deterministic faults (schema, auth, prompt) still
    surface honestly. The receipt records the provider that actually
    answered; the live voice brain and its dead-lists stay untouched.
    """
    pick: tuple[str, str | None] = (override.provider, override.model)
    chain: list[tuple[str, str | None]] = [pick]
    available = set(mgr._registry.available())

    def add(provider: str, model: str | None) -> None:
        item = (provider, model)
        if provider not in available or item in chain:
            return
        chain.append(item)

    def preferred(provider: str) -> str | None:
        fast = mgr._fast_model(provider)
        deep = mgr._deep_model(provider)
        if level in ("deep", "code"):
            return deep or fast
        return fast or deep

    # A same-family model can have a separate rate window (most visibly
    # Gemini's per-model free tier), so it is the closest recovery first.
    if override.provider in available:
        fast = mgr._fast_model(override.provider)
        deep = mgr._deep_model(override.provider)
        models = (deep, fast) if level in ("deep", "code") else (fast, deep)
        for model in models:
            if model and model != override.model:
                add(override.provider, model)

    # Explicit tier fallbacks are the owner's own priority and come before
    # generic cross-provider probing, as they do in the voice chain.
    for provider, configured_model in mgr._configured_fallbacks:
        if provider == override.provider and configured_model == override.model:
            continue
        add(provider, configured_model or preferred(provider))

    # The generic tail is spec-derived rather than another provider-name
    # list. Start with the pick's own billing shape: a subscription quota
    # is recovered through other signed-in subscriptions before metered API
    # keys, while an API pick keeps fast API recovery first. Keyless local
    # servers remain the last resort.
    from dodaios.providers.catalog import PROVIDERS

    def spec_group(spec: Any) -> str:
        return spec.auth_mode if spec.auth_mode in {"api_key", "none"} else "subscription"

    pick_group = "api_key"
    for spec in PROVIDERS:
        if spec.tier == "brain" and spec.id == override.provider:
            pick_group = spec_group(spec)
            break
    base_groups = ("api_key", "subscription", "none")
    groups = (pick_group,) + tuple(group for group in base_groups if group != pick_group)

    for group in groups:
        for spec in PROVIDERS:
            if spec.tier != "brain" or spec.id == override.provider:
                continue
            if spec_group(spec) == group:
                add(spec.id, preferred(spec.id))

    # The realtime call's key stays reserved while another family can take
    # the turn. The pick itself is never dropped: it is the person's choice.
    return mgr._keep_off_voice_key(
        chain,
        keep=[pick],
        needs_tools=bool(getattr(mgr, "_turn_needs_tools", False)),
    )
