"""REST routes for the host keep-awake setting (``/api/settings/keep-awake``)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])


class KeepAwakeBody(BaseModel):
    enabled: bool = Field(...)
    persist: bool = Field(default=True, description="Persist to jarvis.toml")


def _config(request: Request):
    return getattr(getattr(request.app, "state", None), "config", None)


@router.get("/keep-awake")
def get_keep_awake(request: Request) -> dict[str, object]:
    from dodaios.core.power_awake import keep_awake_manager

    cfg = _config(request)
    ide_cfg = getattr(cfg, "agentic_ide", None) if cfg is not None else None
    mgr = keep_awake_manager()
    if ide_cfg is not None:
        mgr.set_enabled(bool(getattr(ide_cfg, "keep_awake", False)))
    return mgr.status().to_dict()


@router.put("/keep-awake", summary="Keep the computer awake while the app works")
def put_keep_awake(body: KeepAwakeBody, request: Request) -> dict[str, object]:
    from dodaios.core.power_awake import keep_awake_manager

    enabled = bool(body.enabled)
    cfg = _config(request)
    if cfg is not None and getattr(cfg, "agentic_ide", None) is not None:
        try:
            cfg.agentic_ide.keep_awake = enabled  # type: ignore[attr-defined]
        except (AttributeError, TypeError, ValueError) as exc:
            log.debug("in-memory agentic_ide.keep_awake update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer

            config_writer.set_keep_awake(enabled)
            persisted = True
        except OSError as exc:
            log.warning("keep_awake persist failed (live apply still attempted): %s", exc)

    status = keep_awake_manager().set_enabled(enabled)
    return {
        "ok": True,
        "persisted": persisted,
        **status.to_dict(),
    }
