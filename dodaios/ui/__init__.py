"""User Interface: Tray-Icon, Toast-Notifications, Admin-API."""

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "PROVIDERS",
    "project_icon_path",
]

if TYPE_CHECKING:
    from dodaios.ui.icon_utils import project_icon_path
    from dodaios.ui.web.provider_spec import PROVIDERS

_LAZY: dict[str, str] = {
    "PROVIDERS": "web.provider_spec",
    "project_icon_path": "icon_utils",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
