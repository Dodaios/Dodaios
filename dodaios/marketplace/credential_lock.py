"""Compatibility path for the credential locks.

The code and its state (the storage lock, its thread-local, the refresh gates) live
in ``dodaios.core.credential_lock``. This module only re-exports the two public lock
functions, so code that imports the lock from here and code that imports it from core
block each other. It holds no state of its own. Private names are not available here.
"""

from __future__ import annotations

from dodaios.core.credential_lock import refresh_lock, storage_lock

__all__ = [
    "refresh_lock",
    "storage_lock",
]
