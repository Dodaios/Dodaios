"""The native modal dialogs moved to :mod:`dodaios.desktop_shell.native_dialog`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.desktop_shell.native_dialog import ask_yes_no, show_error_dialog

__all__ = [
    "ask_yes_no",
    "show_error_dialog",
]
