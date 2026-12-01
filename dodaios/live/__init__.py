"""Continuous voice orchestration, independent of turn-based realtime adapters."""

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "SubscriptionAuth",
    "active",
]

if TYPE_CHECKING:
    from dodaios.live.runtime import active
    from dodaios.live.subscription_auth import SubscriptionAuth

_LAZY: dict[str, str] = {
    "SubscriptionAuth": "subscription_auth",
    "active": "runtime",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
