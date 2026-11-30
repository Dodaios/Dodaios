"""The remembered way HTML links in answers open."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from dodaios.core import config_writer
from dodaios.core.config import load_config, resolve_config_path

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/settings", tags=["settings"])
_MODES: tuple[str, ...] = ("ask", "browser", "source")


class HtmlLinkOpenBody(BaseModel):
    mode: str = Field(..., min_length=1, description="ask | browser | source")


@router.get("/html-link-open")
def get_html_link_open() -> dict[str, object]:
    """The remembered choice and values this build accepts."""
    return {"mode": load_config().ui.html_link_open, "options": list(_MODES)}


@router.put("/html-link-open")
async def put_html_link_open(body: HtmlLinkOpenBody) -> dict[str, object]:
    """Validate and persist the choice through the config writer."""
    mode = body.mode.strip().lower()
    if mode not in _MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown mode {body.mode!r} (allowed: {list(_MODES)})",
        )
    try:
        await asyncio.to_thread(
            config_writer.set_ui_html_link_open, mode, path=resolve_config_path()
        )
    except OSError as exc:
        log.warning("html-link-open persist failed: %s", exc)
        raise HTTPException(status_code=500, detail="The choice was not saved.") from exc
    return {"mode": mode}
