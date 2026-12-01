"""Compatibility path for the plugin token store.

The code lives in ``dodaios.core.plugin_token_store``. This module only re-exports
those same classes, functions and constants, so the old import path keeps working
for outside plugins and older code. It holds no state of its own. ``storage_lock`` comes
from the old lock path (the same object core uses), so importing this module loads the
same modules it did before the move.
"""

from __future__ import annotations

from dodaios.core.plugin_token_store import (
    _BANK_SENTINEL,
    _CHUNK_SENTINEL,
    _CLEANUP_EXTENT_SUFFIX,
    _HISTORIC_CHUNK_SIZE,
    _LEGACY_SPARSE_SCAN_SLOTS,
    _LEGACY_TOKEN_SCAN_BUDGET_CHARS,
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
    _keyring_key,
    _parse_utc,
    _transaction,
    log,
)
from dodaios.marketplace.credential_lock import storage_lock

__all__ = [
    "_BANK_SENTINEL",
    "_CHUNK_SENTINEL",
    "_CLEANUP_EXTENT_SUFFIX",
    "_HISTORIC_CHUNK_SIZE",
    "_LEGACY_SPARSE_SCAN_SLOTS",
    "_LEGACY_TOKEN_SCAN_BUDGET_CHARS",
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
    "_keyring_key",
    "_parse_utc",
    "_transaction",
    "log",
    "storage_lock",
]
