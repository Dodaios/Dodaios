"""User Interface: Tray-Icon, Toast-Notifications, Admin-API."""

from typing import Any

from dodaios import lazy_attr, lazy_names

__all__: list[str] = []

_LAZY: dict[str, str] = {}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
