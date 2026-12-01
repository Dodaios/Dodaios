"""Compatibility path for the credential locks.

The code and its state (the storage lock, its thread-local, the refresh gates) live
in ``dodaios.core.credential_lock``. This module only re-exports those same objects,
so code that imports the lock from here and code that imports it from core block each
other. It holds no state of its own.
"""

from __future__ import annotations

from dodaios.core.credential_lock import (
    _REFRESH_GUARD,
    _REFRESH_LOCKS,
    _STORAGE_LOCAL,
    _STORAGE_LOCK,
    _lock_path,
    refresh_lock,
    storage_lock,
)

__all__ = [
    "_REFRESH_GUARD",
    "_REFRESH_LOCKS",
    "_STORAGE_LOCAL",
    "_STORAGE_LOCK",
    "_lock_path",
    "refresh_lock",
    "storage_lock",
]
