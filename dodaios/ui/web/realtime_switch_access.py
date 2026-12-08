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
