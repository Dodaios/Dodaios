"""One plugin's stored auth state, read from one token load.

The plugins view and the privacy overview both show whether a connector is
connected, needs a new sign-in, or failed its capability check. This module holds
that reading so code below ``dodaios.ui`` can use it; the marketplace routes import
it from here.
"""

from __future__ import annotations

from dataclasses import dataclass

from dodaios.marketplace.token_store import TokenStore

#: Keys in ``Tokens.extra`` that hold the connect-time capability check.
CAPABILITY_STATE_KEY = "capability_state"
CAPABILITY_REASON_KEY = "capability_reason"


@dataclass(frozen=True, slots=True)
class PluginStatusMeta:
    """Everything the plugins view needs about one grant, from ONE token load."""

    status: str
    expires_at: str | None = None
    last_refreshed: str | None = None
    # Why the connection is flagged, and since when. Both stay ``None`` on a
    # healthy grant and on one flagged before these fields existed — the view
    # then says "unknown" rather than inventing a cause.
    reauth_reason: str | None = None
    reauth_at: str | None = None
    # When the provider itself ends the refresh grant (Google: an OAuth app in
    # Testing status). ``None`` when the provider stated no fixed lifetime.
    refresh_expires_at: str | None = None
    # Capability health, separate from auth health: "verified" when the
    # connect-time resource check passed, "degraded" when the grant is valid
    # but the check failed (``capability_reason`` says why, as one of the
    # CAPABILITY_* codes). ``None`` for a grant that was never checked.
    capability_state: str | None = None
    capability_reason: str | None = None


def plugin_status_meta(plugin_id: str, store: TokenStore) -> PluginStatusMeta:
    """Return the plugin's stored auth state from ONE token load.

    ``expires_at`` / ``last_refreshed`` are surfaced so the UI can show an honest
    "auto-refreshing / expiring soon" hint without re-deriving it. Both are
    ``None`` for a token that carries no expiry (e.g. a PAT) or was never
    refreshed — never a fabricated timestamp.

    ``reauth_reason`` is one of the ``REAUTH_*`` codes and is the ONLY failure
    detail that leaves this layer: a provider's raw error body can echo a token
    back, so it is never stored and never served.
    """
    try:
        tokens = store.load(plugin_id)
    except RuntimeError:
        return PluginStatusMeta("error")
    if tokens is None:
        return PluginStatusMeta("not_connected")
    return PluginStatusMeta(
        status="needs_reauth" if tokens.needs_reauth else "connected",
        expires_at=tokens.expires_at.isoformat() if tokens.expires_at else None,
        last_refreshed=tokens.extra.get("last_refreshed") or None,
        reauth_reason=tokens.reauth_reason if tokens.needs_reauth else None,
        reauth_at=(
            tokens.reauth_at.isoformat() if tokens.needs_reauth and tokens.reauth_at else None
        ),
        refresh_expires_at=tokens.extra.get("refresh_expires_at") or None,
        capability_state=tokens.extra.get(CAPABILITY_STATE_KEY) or None,
        capability_reason=tokens.extra.get(CAPABILITY_REASON_KEY) or None,
    )
