"""Compatibility path for the plugin token store.

The code lives in ``dodaios.core.plugin_token_store``. This module only re-exports
its public classes, constants and functions, so the old import path keeps working for
outside plugins and older code. It holds no state of its own. Private names are not
available here. ``storage_lock`` comes from the old lock path (the same object core
uses), so importing this module loads the same modules it did before the move.
"""

from __future__ import annotations

from dodaios.core.plugin_token_store import (
    REAUTH_CLIENT_MISSING,
    REAUTH_CLIENT_REJECTED,
    REAUTH_PROVIDER_REJECTED,
    REAUTH_REFRESH_MISSING,
    REAUTH_ROTATION_LOST,
    ChunkedBackend,
    InMemoryBackend,
    KeyringBackend,
    TokenBackend,
    Tokens,
    TokenStore,
    log,
)
from dodaios.marketplace.credential_lock import storage_lock

__all__ = [
    "REAUTH_CLIENT_MISSING",
    "REAUTH_CLIENT_REJECTED",
    "REAUTH_PROVIDER_REJECTED",
    "REAUTH_REFRESH_MISSING",
    "REAUTH_ROTATION_LOST",
    "ChunkedBackend",
    "InMemoryBackend",
    "KeyringBackend",
    "TokenBackend",
    "TokenStore",
    "Tokens",
    "log",
    "storage_lock",
]
