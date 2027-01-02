"""The desktop file log moved to :mod:`dodaios.desktop_shell.desktop_log`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.desktop_shell import desktop_log as _impl
from dodaios.desktop_shell.desktop_log import (
    desktop_log_path,
    install_desktop_log_sink,
)

# The desktop app, the launcher and the tests still import these under their old
# private names; they are looked up on the module rather than imported by name.
_AsyncLogWriter = _impl._AsyncLogWriter  # noqa: SLF001 - compatibility alias
_install_desktop_log_sink = install_desktop_log_sink

__all__ = [
    "_AsyncLogWriter",
    "_install_desktop_log_sink",
    "desktop_log_path",
    "install_desktop_log_sink",
]
