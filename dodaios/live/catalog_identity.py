"""Opaque process-local cache keys for Live metadata, never login verifiers."""

from __future__ import annotations

import hmac
import secrets

# Authenticate a service-specific random challenge with the API key. The
# credential is never the message or a cache entry. A new process generates
# a new challenge, so cache tags are not reusable across runs.
_CHALLENGE = secrets.token_bytes(32)


def credential_tag(service: str, credential: str) -> bytes:
    """Bind the in-memory model list to the same API credential and service."""
    message = _CHALLENGE + service.encode("utf-8")
    return hmac.digest(credential.encode("utf-8"), message, "sha256")
