"""Persist the active Agentic-IDE view (chat or grid) for agent spawn routing."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter
from pydantic import BaseModel, Field

from dodaios.core.workspace_view import VIEW_CHAT, VIEW_GRID

router = APIRouter(prefix="/api/agentic-ide", tags=["agentic-ide"])


class IdeViewRequest(BaseModel):
    """Which Agentic-IDE view the user is currently working in (chat or grid)."""

    view: str = Field(
        pattern=f"^({VIEW_CHAT}|{VIEW_GRID})$",
        description="Active Agentic-IDE layout: 'chat' for threads, 'grid' for the terminal wall.",
    )


@router.get("/ide-view", summary="Read the active or last-used Agentic-IDE view")
async def get_ide_view() -> dict:
    """Return whichever Agentic-IDE view (chat or grid) is active or was used last."""
    from dodaios.agentic_ide import ui_prefs

    return {"ok": True, "view": await asyncio.to_thread(ui_prefs.ide_view)}


@router.put("/ide-view", summary="Remember which Agentic-IDE view (chat or grid) is active")
async def set_ide_view(req: IdeViewRequest) -> dict:
    """Record the active or most recently used Agentic-IDE view."""
    from dodaios.agentic_ide import ui_prefs

    saved = await asyncio.to_thread(ui_prefs.set_ide_view, req.view)
    return {"ok": True, "view": saved}
