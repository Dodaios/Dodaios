"""Opaque process-local cache keys for Live metadata, never login verifiers."""

from __future__ import annotations

import hmac
import secrets

# Neither the key nor the cache survives this process. Two installations (or
# successive runs) cannot correlate the same credential through a cache tag.
_PROCESS_KEY = secrets.token_bytes(32)


def credential_tag(service: str, credential: str) -> bytes:
    """Separate services and credentials without retaining a raw API key."""
    return hmac.digest(_PROCESS_KEY, f"{service}\0{credential}".encode(), "sha256")
