"""Access verification helper for ``POST /api/realtime/switch``."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request

log = logging.getLogger(__name__)


async def verify_google_subscription_switch(
    provider: str,
    gemini_access: str | None,
    cfg: Any,
    request: Request,
) -> str | None:
    """Validate a Gemini Live subscription switch.

    Returns the entitlement status string when subscription mode applies, or
    ``None`` when the caller should proceed with standard API-key verification.
    """
    from dodaios.core.google_access import PROVIDER, access_mode
    from dodaios.live.google_access import check_subscription

    if gemini_access is not None and provider != PROVIDER:
        raise HTTPException(status_code=400, detail="Invalid access mode for this provider.")
    chosen_access = gemini_access or access_mode(cfg)
    if provider != PROVIDER or chosen_access != "subscription":
        return None
    from dodaios.ui.web.surface_security import is_loopback_request

    if not is_loopback_request(request.scope):
        raise HTTPException(status_code=403, detail={"code": "local_only"})
    try:
        return await check_subscription()
    except (OSError, RuntimeError) as exc:
        log.warning("Google subscription check unavailable (%s)", type(exc).__name__)
        return "unavailable"


def google_live_subscription_ready(cfg: Any) -> bool | None:
    """Whether Gemini Live uses Google-subscription mode and its client exists.

    Returns ``None`` in API-key mode so callers fall back to normal key checks.
    """
    from dodaios.core.google_access import access_mode, client_path

    if access_mode(cfg) != "subscription":
        return None
    return bool(client_path())


def spec_configured_override(
    spec_id: str,
    *,
    antigravity_status: dict[str, Any] | None,
    grok_build_status: dict[str, Any] | None,
    codex_status: dict[str, Any] | None,
    has_secret_keys: bool,
    google_live_subscription_ready: bool | None,
) -> bool | None:
    """Return a non-key readiness override for login/subscription-backed cards."""
    if antigravity_status is not None:
        return bool(antigravity_status["connected"])
    if grok_build_status is not None:
        return bool(
            grok_build_status["connected"] and grok_build_status["mode"] == "subscription"
        )
    if codex_status is not None and not has_secret_keys:
        return bool(codex_status["connected"] and codex_status["mode"] == "chatgpt")
    if google_live_subscription_ready is not None and spec_id == "gemini-live":
        return bool(google_live_subscription_ready)
    return None


def realtime_health_fingerprint_entries(cfg: Any) -> tuple[tuple[str, str], ...]:
    """Secret-free realtime/live access-mode entries for section-health caching."""
    google = getattr(cfg, "google", None) if cfg is not None else None
    live = getattr(cfg, "live", None) if cfg is not None else None
    return (
        ("google-live-access", str(getattr(google, "live_access", None) or "")),
        ("live-auth-mode", str(getattr(live, "auth_mode", None) or "")),
        ("live-account-id", str(getattr(live, "subscription_account_id", None) or "")),
    )


def apply_realtime_switch_state(
    cfg: Any,
    *,
    provider: str,
    gemini_access: str | None,
) -> None:
    """Update in-memory realtime selection and clear stale health ledger entries."""
    from dodaios.brain import provider_health_ledger as health_ledger

    old_google_access = str(getattr(getattr(cfg, "google", None), "live_access", "") or "")
    old_realtime_provider = str(
        getattr(getattr(getattr(cfg, "brain", None), "realtime", None), "provider", "") or ""
    )
    if cfg is not None and getattr(cfg, "brain", None) is not None:
        try:
            if gemini_access is not None:
                cfg.google.live_access = gemini_access
            realtime_cfg = getattr(cfg.brain, "realtime", None)
            if realtime_cfg is None:
                from dodaios.core.config import BrainTierConfig

                cfg.brain.realtime = BrainTierConfig(provider=provider)
            else:
                if getattr(realtime_cfg, "provider", None) != provider:
                    realtime_cfg.model = ""
                realtime_cfg.provider = provider
        except (AttributeError, TypeError, ValueError) as exc:
            log.debug("In-memory realtime.provider update skipped: %s", exc)
    if gemini_access is not None and gemini_access != old_google_access:
        health_ledger.forget_providers([provider], modality=health_ledger.MODALITY_REALTIME)
    elif old_realtime_provider != provider:
        health_ledger.forget_providers(
            [provider],
            modality=health_ledger.MODALITY_REALTIME,
            keep_credential_failures=True,
        )


def persist_realtime_switch(provider: str, gemini_access: str | None) -> None:
    """Persist a realtime provider or Gemini access choice, mapping errors to HTTP 500."""
    try:
        from dodaios.core.config_writer import set_realtime_provider
        from dodaios.core.google_access import set_google_live_access

        if gemini_access is not None:
            set_google_live_access(gemini_access)
        else:
            set_realtime_provider(provider)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001  # broad-except: map writer failure to 500
        raise HTTPException(status_code=500, detail=f"TOML write failed: {exc}") from exc
