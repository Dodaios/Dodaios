"""The desktop file log moved to :mod:`dodaios.desktop_shell.desktop_log`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.desktop_shell.desktop_log import desktop_log_path, install_desktop_log_sink

__all__ = [
    "desktop_log_path",
    "install_desktop_log_sink",
]
