"""Wizard-declared credential slots the local secret APIs may write."""

from __future__ import annotations

from dodaios.setup.wizard import SECRETS

# Exact allowlist of credential slots declared by the setup wizard.
ALLOWED_SECRET_KEYS: frozenset[str] = frozenset(spec.key for spec in SECRETS)


def secret_env_fallback(key: str) -> str | None:
    """The wizard-declared environment variable for one secret slot."""
    return next((spec.env_fallback for spec in SECRETS if spec.key == key), None)
