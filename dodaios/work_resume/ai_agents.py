"""Which agent writes the work summary's AI front lines, and on which model.

The person picks the agent (a subscription such as a coding CLI, an API key,
or a local model). The model is not theirs to pick: a front line is one short
sentence written for dozens of fronts a day, so it always runs on the agent's
FAST model, never its flagship (owner decision 2026-12-13). A flagship would
spend the same allowance the person's real work runs on, and a spent
allowance stops that work.

Which agents exist comes from the provider cards (``tier == "brain"``) and
the brain registry, never a hard-coded list of CLIs (AP-21). The one place
that names models is :data:`SUBSCRIPTION_FAST_MODELS`: a subscription login
publishes no model list and has no router-tier default, so its fast model is
written down here, the same way the router tier writes one down per API
provider. A subscription missing from it runs on its CLI's own default and the
disclosure says "default".
"""

from __future__ import annotations

import logging
from typing import Any, Final

log = logging.getLogger(__name__)

#: The fast model of each subscription brain that has no router-tier default.
#: ``haiku`` is the Claude CLI's alias for its newest Haiku; Luna is the small
#: tier of the GPT-6 family the Codex CLI serves.
SUBSCRIPTION_FAST_MODELS: Final[dict[str, str]] = {
    "claude-cli": "haiku",
    "codex": "gpt-6-luna",
}

#: A coding CLI spawns a process and thinks before it answers; an API call
#: does not. Same budget the Agentic IDE recaps give a subscription CLI.
SUBSCRIPTION_TIMEOUT_S: Final[float] = 35.0
API_TIMEOUT_S: Final[float] = 12.0

#: Shown when an agent runs on its own default because no fast model is known.
CLI_DEFAULT_MODEL: Final[str] = "default"

_registry: Any = None


def _brains() -> Any:
    """The brain provider registry, built once: loading it imports every plugin."""
    global _registry
    if _registry is None:
        from dodaios.brain.provider_registry import BrainProviderRegistry

        _registry = BrainProviderRegistry()
    return _registry


def _billing_class(billing: str) -> str:
    """The provider card's billing mode as the disclosure's cost class."""
    if billing.startswith("subscription") or billing == "local":
        return "included"
    if billing == "api":
        return "billed"
    return "unknown"


def fast_model(config: Any, provider: str, billing: str) -> str:
    """The model a front line runs on for ``provider``: always its fast one."""
    from dodaios.brain.manager import get_tier_default_model

    providers = getattr(getattr(config, "brain", None), "providers", {}) or {}
    picked = str(getattr(providers.get(provider), "model", "") or "").strip()
    if billing == "local":
        # A local model is the person's own choice and costs nothing to run.
        return picked or CLI_DEFAULT_MODEL
    router = (get_tier_default_model("router", provider) or "").strip()
    if router:
        return router
    return SUBSCRIPTION_FAST_MODELS.get(provider) or picked or CLI_DEFAULT_MODEL


def _usable(config: Any, provider: str, billing: str) -> bool:
    """Whether ``provider`` can answer right now: signed in, keyed, or local."""
    from dodaios.brain import resolver

    try:
        if billing.startswith("subscription"):
            return resolver._subscription_connected(provider)
        return resolver._provider_reachable(config, provider)
    except Exception:  # broad-except: an unprobeable agent is left out of the list  # noqa: BLE001
        log.info("work summary: could not probe agent %s", provider, exc_info=True)
        return False


def summary_agents(state: Any) -> list[dict[str, Any]]:
    """Every agent that can write a front line now, subscriptions first."""
    from dodaios.providers.catalog import PROVIDERS, provider_billing

    config = getattr(state, "config", None)
    try:
        available = set(_brains().available())
    except Exception:  # broad-except: no registry means no agent to offer  # noqa: BLE001
        log.warning("work summary: brain registry unavailable", exc_info=True)
        return []
    agents: list[dict[str, Any]] = []
    for spec in PROVIDERS:
        if spec.tier != "brain" or spec.id not in available:
            continue
        billing = provider_billing(spec)
        if not _usable(config, spec.id, billing):
            continue
        agents.append(
            {
                "id": spec.id,
                "label": str(getattr(spec, "label", "") or spec.id),
                "model": fast_model(config, spec.id, billing),
                "billing": _billing_class(billing),
                "subscription": billing.startswith("subscription"),
            }
        )
    agents.sort(key=lambda a: (not a["subscription"], a["billing"] != "included"))
    return agents


def _is_subscription(provider: str) -> bool:
    from dodaios.providers.catalog import PROVIDERS, provider_billing

    spec = next((s for s in PROVIDERS if s.id == provider), None)
    return spec is not None and provider_billing(spec).startswith("subscription")


def summary_brain(provider: str, model: str) -> tuple[Any, float]:
    """A brain that writes one front line on ``model``, and its time budget.

    A subscription CLI is built in structured mode, so it follows the line's
    contract instead of answering as a chat; everything else comes from the
    brain manager like any other background call.
    """
    wire_model = "" if model == CLI_DEFAULT_MODEL else model
    if _is_subscription(provider):
        kwargs: dict[str, Any] = {
            "structured_prompts": True,
            "cli_timeout_s": SUBSCRIPTION_TIMEOUT_S,
        }
        if wire_model:
            kwargs["model"] = wire_model
        return _brains().instantiate(provider, **kwargs), SUBSCRIPTION_TIMEOUT_S + 5.0
    from dodaios.agent_chat.runner_brain import brain_manager

    manager = brain_manager()
    if manager is None:
        raise RuntimeError("summary model unavailable")
    brain = manager._get_brain(provider, wire_model or None, scope="work-resume-front-lines")
    return brain, API_TIMEOUT_S
