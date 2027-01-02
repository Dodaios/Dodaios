"""Lazy public exports for the brain layer.

Configuration imports the lightweight ``core.ack_brain_config`` module while
the safety layer may still be initializing. Eagerly importing the dispatcher,
manager, and tool loop here creates a safety/config/brain cycle, so public
objects are resolved only when callers request them.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "BrainDispatcher",
    "BrainManager",
    "BrainProviderRegistry",
    "CacheHeartbeat",
    "IterationBudget",
    "StreamingAggregate",
    "ToolUseLoop",
    "aggregate",
    "tee_text",
    "BackgroundDeferred",
    "DroppedItem",
    "HARNESS_NAME",
    "LOCAL_PROVIDERS",
    "ModelPresentation",
    "ModelPricingInfo",
    "UNREACHABLE",
    "agent_brand",
    "calculate_cost_usd",
    "classify_provider_error",
    "enrich_model_dict",
    "get_tier_default_model",
    "is_hidden_alias",
    "resolve_assistant_name",
    "resolve_model_presentation",
    "resolve_rates",
    "resolve_subscription_brain",
    "same_model",
    "scrub_for_voice",
    "server_root",
]

_EXPORTS: dict[str, tuple[str, str]] = {
    "BrainDispatcher": (".dispatcher", "BrainDispatcher"),
    "BrainManager": (".manager", "BrainManager"),
    "BrainProviderRegistry": (".provider_registry", "BrainProviderRegistry"),
    "CacheHeartbeat": (".cache_heartbeat", "CacheHeartbeat"),
    "IterationBudget": (".iteration_budget", "IterationBudget"),
    "StreamingAggregate": (".streaming", "StreamingAggregate"),
    "ToolUseLoop": (".tool_use_loop", "ToolUseLoop"),
    "aggregate": (".streaming", "aggregate"),
    "tee_text": (".streaming", "tee_text"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        return lazy_attr(__name__, _LAZY, name)
    module_name, attribute = target
    value = getattr(import_module(module_name, __name__), attribute)
    globals()[name] = value
    return value


if TYPE_CHECKING:
    from dodaios.brain.app_control import LOCAL_PROVIDERS
    from dodaios.brain.assistant_name import agent_brand, resolve_assistant_name
    from dodaios.brain.background_policy import BackgroundDeferred
    from dodaios.brain.cost import calculate_cost_usd, resolve_rates
    from dodaios.brain.drop_context import DroppedItem
    from dodaios.brain.local_action_gate import HARNESS_NAME
    from dodaios.brain.manager import get_tier_default_model
    from dodaios.brain.model_presentation import (
        ModelPresentation,
        ModelPricingInfo,
        enrich_model_dict,
        resolve_model_presentation,
    )
    from dodaios.brain.ollama_inventory import is_hidden_alias, same_model
    from dodaios.brain.ollama_pull import server_root
    from dodaios.brain.output_filter import scrub_for_voice
    from dodaios.brain.provider_test import UNREACHABLE, classify_provider_error
    from dodaios.brain.resolver import resolve_subscription_brain

_LAZY: dict[str, str] = {
    "BackgroundDeferred": "background_policy",
    "DroppedItem": "drop_context",
    "HARNESS_NAME": "local_action_gate",
    "LOCAL_PROVIDERS": "app_control",
    "ModelPresentation": "model_presentation",
    "ModelPricingInfo": "model_presentation",
    "UNREACHABLE": "provider_test",
    "agent_brand": "assistant_name",
    "calculate_cost_usd": "cost",
    "classify_provider_error": "provider_test",
    "enrich_model_dict": "model_presentation",
    "get_tier_default_model": "manager",
    "is_hidden_alias": "ollama_inventory",
    "resolve_assistant_name": "assistant_name",
    "resolve_model_presentation": "model_presentation",
    "resolve_rates": "cost",
    "resolve_subscription_brain": "resolver",
    "same_model": "ollama_inventory",
    "scrub_for_voice": "output_filter",
    "server_root": "ollama_pull",
}


def __dir__() -> list[str]:
    return sorted({*lazy_names(__name__, _LAZY), *_EXPORTS})
