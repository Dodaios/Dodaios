"""REST endpoints for the active Agentic-IDE view (Chat vs Grid)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from dodaios.agentic_ide import ui_prefs
from dodaios.core.workspace_view import WORKSPACE_VIEWS

router = APIRouter(prefix="/api/agentic-ide", tags=["agentic-ide"])

_ACCEPTED_VIEWS = frozenset(WORKSPACE_VIEWS) | {"threads"}


class IdeViewUpdate(BaseModel):
    """Body of ``PUT /api/agentic-ide/ide-view``."""

    view: str
    on_screen: bool | None = None


@router.get("/ide-view", summary="Active or last-used Agentic-IDE view (chat or grid)")
def get_ide_view() -> dict[str, object]:
    """Return the IDE view that Dodaios spawns new coding agents into by default."""
    return ui_prefs.ide_view_state()


@router.put(
    "/ide-view",
    summary="Record the active Agentic-IDE view (chat or grid)",
    # The window's own report. It answers ok and moves nothing on screen.
    openapi_extra={
        "x-jarvis-exclude": True,
        "x-jarvis-instead": (
            "To switch the coding view between chat and terminal grid run the app action "
            "arrange_app_window with ide_view."
        ),
    },
)
def set_ide_view(body: IdeViewUpdate) -> dict[str, object]:
    """Persist the user's current Agentic-IDE layout so new agents open there."""
    raw = body.view.strip().casefold()
    if raw not in _ACCEPTED_VIEWS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported view {body.view!r}; expected one of: chat, grid.",
        )
    view = ui_prefs.set_ide_view(raw, on_screen=body.on_screen)
    state = ui_prefs.ide_view_state()
    return {"ok": True, "view": view, "on_screen": state["on_screen"], "source": state["source"]}
