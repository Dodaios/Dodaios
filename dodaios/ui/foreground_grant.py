"""The foreground-right helper moved to :mod:`dodaios.platform.foreground_grant`.

This module only re-exports the same object, so every existing import keeps working.
"""

from __future__ import annotations

from dodaios.platform.foreground_grant import allow_foreground

__all__ = ["allow_foreground"]
