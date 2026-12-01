"""Shared cross-platform capability layer (AD-5).

`detect_platform()` is the single source of truth for which OS family Jarvis is
running on. The six platform ports (terminal, app-launch, hotkey, ui-tree,
overlay, elevation) read their platform decision and capability flags from here
instead of each re-detecting ``sys.platform`` (which guarantees drift — see the
BUG-008 multi-layer-enum-drift class). See ``capabilities.py`` for the cached
``Capabilities`` snapshot and ``probes.py`` for the individual feature probes.

Import-cleanliness contract (HN-7): nothing in this package imports a
platform-only package (``winreg``/``win32*``/``pyobjc``/``pyatspi``/``pynput``/
``ptyprocess``) at module scope. Every such import is lazy + guarded inside a
function body, mirroring ``dodaios/plugins/tool/app_resolver.py:24``.
"""

from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING, Any, Literal

import dodaios  # the lazy-export helpers; a name import would read as a layer violation

log = logging.getLogger(__name__)

PlatformName = Literal["win32", "darwin", "linux"]


def detect_platform() -> PlatformName:
    """Return the canonical OS family.

    Maps ``sys.platform`` to one of ``"win32"``, ``"darwin"``, ``"linux"``.
    Never raises (AD-6): an unrecognized platform logs a one-line warning and
    falls back to the POSIX-shaped ``"linux"`` default, since every non-Windows,
    non-macOS target Jarvis is designed for is a POSIX/Linux-family host.
    """
    plat = sys.platform
    if plat == "win32":
        return "win32"
    if plat == "darwin":
        return "darwin"
    if plat.startswith("linux"):
        return "linux"
    log.warning(
        "Unknown sys.platform %r — defaulting to POSIX/'linux' capability shape.",
        plat,
    )
    return "linux"


__all__ = [
    "PlatformName",
    "detect_platform",
    "PermissionId",
    "PermissionState",
    "agent_detail_for",
    "detect_capabilities",
    "display_present",
    "exclude_hwnd_from_capture",
    "get_permission_service",
    "has_hotkey",
    "is_wayland",
    "resolve_primary_monitor",
    "user_detail_for",
]

if TYPE_CHECKING:
    from dodaios.platform.capabilities import detect_capabilities
    from dodaios.platform.capture_exclusion import exclude_hwnd_from_capture
    from dodaios.platform.monitors import resolve_primary_monitor
    from dodaios.platform.permission_service import (
        agent_detail_for,
        get_permission_service,
        user_detail_for,
    )
    from dodaios.platform.permissions import PermissionId, PermissionState
    from dodaios.platform.probes import display_present, has_hotkey, is_wayland

_LAZY: dict[str, str] = {
    "PermissionId": "permissions",
    "PermissionState": "permissions",
    "agent_detail_for": "permission_service",
    "detect_capabilities": "capabilities",
    "display_present": "probes",
    "exclude_hwnd_from_capture": "capture_exclusion",
    "get_permission_service": "permission_service",
    "has_hotkey": "probes",
    "is_wayland": "probes",
    "resolve_primary_monitor": "monitors",
    "user_detail_for": "permission_service",
}


def __getattr__(name: str) -> Any:
    return dodaios.lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return dodaios.lazy_names(__name__, _LAZY)
