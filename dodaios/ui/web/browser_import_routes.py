"""REST routes for IDE browser profile discovery and import.

Endpoints (under ``/api/agentic-ide/browser``)::

    GET    /external-profiles      Discover installed Chrome/Edge/Brave/Firefox/Safari profiles
    GET    /profiles               List imported IDE browser profiles
    POST   /profiles/import        Import a profile snapshot into an isolated folder
    DELETE /profiles/{profile_id}  Delete an imported profile snapshot

All handlers are plain ``def`` so filesystem and SQLite work runs in FastAPI's
worker threadpool rather than blocking the event loop.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from dodaios.agentic_ide.browser_profile_import import (
    delete_imported_profile,
    discover_external_profiles,
    import_browser_profile,
    list_imported_profiles,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agentic-ide/browser", tags=["agentic-ide-browser"])


class ImportProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    browser: str = Field(min_length=1, max_length=32)
    source_path: str = Field(min_length=1, max_length=4096)
    name: str | None = Field(default=None, max_length=120)


@router.get("/external-profiles", operation_id="list_external_browser_profiles")
def get_external_browser_profiles() -> dict[str, Any]:
    """List locally discovered external browser profiles across installed browsers."""
    profiles = discover_external_profiles()
    return {"ok": True, "profiles": [profile.as_dict() for profile in profiles]}


@router.get("/profiles", operation_id="list_ide_browser_profiles")
def get_imported_browser_profiles() -> dict[str, Any]:
    """List isolated browser profiles imported into Dodaios."""
    profiles = list_imported_profiles()
    return {"ok": True, "profiles": [profile.as_dict() for profile in profiles]}


@router.post("/profiles/import", operation_id="import_ide_browser_profile")
def post_import_browser_profile(body: ImportProfileBody) -> dict[str, Any]:
    """Import an external browser profile snapshot into an isolated Dodaios folder.

    It copies cookies, so only the person starts it, at the app's window
    (``route_classes.AT_THE_WINDOW``).
    """
    profile = next(
        (
            item for item in discover_external_profiles()
            if item.browser == body.browser and item.path == body.source_path
        ),
        None,
    )
    if profile is None:
        raise HTTPException(status_code=400, detail="Choose a discovered browser profile.")
    try:
        imported = import_browser_profile(
            browser=profile.browser,
            source_path=profile.path,
            name=body.name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Profile no longer available.") from exc
    except PermissionError as exc:
        logger.warning("Permission denied importing browser profile: %s", exc)
        raise HTTPException(
            status_code=403,
            detail="Permission denied reading the selected browser profile.",
        ) from exc
    return {"ok": True, "profile": imported.as_dict()}


@router.delete("/profiles/{profile_id}", operation_id="delete_ide_browser_profile")
def delete_ide_browser_profile(profile_id: str) -> dict[str, Any]:
    """Delete an imported IDE browser profile by ID."""
    try:
        removed = delete_imported_profile(profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="Browser profile not found.")
    return {"ok": True, "deleted": profile_id}
