"""Settings routes for configuring ``[ui] chrome_profile``."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/settings", tags=["settings"])


class ChromeProfileBody(BaseModel):
    profile: str = Field(default="", max_length=120)
    persist: bool = Field(default=True, description="Persist to jarvis.toml [ui] chrome_profile")


@router.get("/chrome-profile")
def get_chrome_profile(request: Request) -> dict[str, object]:
    """Return the configured ``[ui] chrome_profile`` and discovered Chrome profiles."""
    from dodaios.platform.chromium_profile import chrome_profile_settings_payload

    return chrome_profile_settings_payload(getattr(request.app.state, "config", None))


@router.put("/chrome-profile")
def put_chrome_profile(body: ChromeProfileBody, request: Request) -> dict[str, object]:
    """Validate and persist ``[ui] chrome_profile`` across Windows, macOS, and Linux."""
    from dodaios.platform.chromium_profile import resolve_valid_chrome_profile

    resolved, error = resolve_valid_chrome_profile(body.profile)
    if error is not None or resolved is None:
        raise HTTPException(status_code=400, detail=error or "Invalid Chrome profile")

    cfg = getattr(request.app.state, "config", None)
    ui = getattr(cfg, "ui", None) if cfg is not None else None
    if ui is not None:
        try:
            ui.chrome_profile = resolved  # type: ignore[attr-defined]
        except (AttributeError, TypeError, ValueError) as exc:
            log.debug("in-memory cfg.ui.chrome_profile update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_chrome_profile(resolved, path=resolve_config_path())
            persisted = True
        except OSError as exc:
            log.warning("chrome-profile persist failed: %s", exc)

    return {"ok": True, "profile": resolved, "persisted": persisted}
