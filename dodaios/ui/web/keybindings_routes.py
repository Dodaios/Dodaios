"""REST routes for user UI keybinding overrides (``/api/settings/keybindings``)."""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])

_ACTION_KEY_RE = re.compile(r"^[a-z0-9_.-]{1,64}$")
_MAX_COMBO_LEN = 64


class KeybindingsBody(BaseModel):
    overrides: dict[str, str] = Field(default_factory=dict)


def _validate_overrides(raw: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise HTTPException(
                status_code=422, detail="Keybinding overrides must map strings to strings."
            )
        norm_key = key.strip()
        norm_val = value.strip()
        if not _ACTION_KEY_RE.match(norm_key):
            raise HTTPException(status_code=422, detail=f"Invalid keybinding action key: {key!r}")
        if len(norm_val) > _MAX_COMBO_LEN:
            raise HTTPException(
                status_code=422, detail=f"Keybinding combo too long for {norm_key!r}"
            )
        if norm_val:
            cleaned[norm_key] = norm_val
    return cleaned


@router.get("/keybindings")
def get_keybindings() -> dict[str, object]:
    from dodaios.core import config_writer

    try:
        overrides = config_writer.get_keybindings()
    except OSError as exc:
        log.warning("Failed to read [ui.keybindings] from jarvis.toml: %s", exc)
        return {"overrides": {}}
    return {"overrides": overrides}


@router.put(
    "/keybindings",
    summary="Change keyboard shortcuts of the app window (new chat, settings, command palette)",
)
def put_keybindings(body: KeybindingsBody) -> dict[str, object]:
    from dodaios.core import config_writer

    cleaned = _validate_overrides(body.overrides)
    try:
        saved = config_writer.set_keybindings(cleaned)
    except OSError as exc:
        log.warning("Failed to persist [ui.keybindings] to jarvis.toml: %s", exc)
        raise HTTPException(status_code=500, detail="Could not persist keybindings.") from exc
    return {"ok": True, "overrides": saved}
