"""REST routes for the work summary: every front, grouped by front state.

Endpoints (all under ``/api/work-resume``)::

    GET    /summary          The full page: state groups, All fronts, unreadable kinds
    GET    /tile             What the rail tile shows: active count + needs-you flag
    GET    /quick?tab=       The resume tile's four tabs (recent|progress|finished|all)
    GET    /notice           The once-per-start-and-day first-open counts
    POST   /fronts/conclude  Mark a front Concluded (manual, reversible)
    POST   /fronts/reopen    Clear the Concluded mark
    POST   /fronts/resume    Continue one Interrupted front (chat/team/pane)
    GET    /resume-all       Preview: Included vs billed split, scheduled-out, refused
    POST   /resume-all       Run it; requires ``{"confirm": true}``
    GET    /settings         The AI front-lines opt-in state
    PUT    /settings         Flip the opt-in (the UI shows the disclosure first)

The service is built lazily on first use — never on the boot path (AP-26).
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from dodaios.work_resume.service import WorkResumeService

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/work-resume", tags=["work-resume"])

_QUICK_TABS = ("recent", "progress", "finished", "all")


def _focus_ids(focus: list[str] | None) -> frozenset[str]:
    """Client-local red flags; bounded so a quick-list request stays cheap."""
    return frozenset(sid for sid in (focus or [])[:50] if 0 < len(sid) <= 100)


def _service(request: Request) -> WorkResumeService:
    """The summary service for this app state, built on first use."""
    state = request.app.state
    service = getattr(state, "work_resume", None)
    if service is None:
        # The package stays below the web layer. Resolve the live chat and
        # team services here, at the route boundary, only when a front needs
        # one of those capabilities.
        def chat_service(app_state: Any) -> Any:
            from dodaios.ui.web.agent_chat_routes import _service_from_state

            return _service_from_state(app_state)

        def team_engine(app_state: Any) -> Any:
            from dodaios.ui.web.team_thread_routes import _engine_if_used

            return _engine_if_used(app_state)

        service = WorkResumeService(
            lambda: state,
            chat_service_getter=chat_service,
            team_engine_getter=team_engine,
        )
        state.work_resume = service
    return service


class FrontKeyBody(BaseModel):
    key: str = Field(min_length=1, max_length=400)
    focus: list[str] = Field(default_factory=list, max_length=50)


class ResumeAllBody(BaseModel):
    confirm: bool = False
    focus: list[str] = Field(default_factory=list, max_length=50)


class SettingsBody(BaseModel):
    ai_front_lines: bool = False
    #: Which agent writes the lines; the app picks that agent's fast model.
    ai_agent: str = Field(default="", max_length=64)


# --------------------------------------------------------------------- reads


@router.get("/summary", openapi_extra={"x-jarvis-readonly": True})
async def get_summary(
    request: Request,
    refresh: bool = Query(False),
    focus: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    """Every front grouped by state; opening the page stamps last-visit."""
    service = _service(request)
    return await service.apply_ai_lines(
        service.summary(stamp_visit=not refresh, focus_ids=_focus_ids(focus))
    )


@router.get("/tile", openapi_extra={"x-jarvis-readonly": True})
def get_tile(
    request: Request, focus: Annotated[list[str] | None, Query()] = None
) -> dict[str, Any]:
    """The rail tile: fronts not Finished, and whether any needs the person."""
    return _service(request).tile(_focus_ids(focus))


@router.get("/quick", openapi_extra={"x-jarvis-readonly": True})
async def get_quick(
    request: Request,
    tab: str = Query("recent"),
    focus: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    """The resume tile's popover, one tab at a time."""
    if tab not in _QUICK_TABS:
        raise HTTPException(status_code=400, detail=f"tab must be one of {_QUICK_TABS}")
    service = _service(request)
    return await service.apply_ai_lines(service.quick(tab, _focus_ids(focus)))


@router.get("/notice", openapi_extra={"x-jarvis-readonly": True})
def get_notice(
    request: Request, focus: Annotated[list[str] | None, Query()] = None
) -> dict[str, Any]:
    """Counts for the first-open notice; claimed once per start and per day."""
    return _service(request).notice(_focus_ids(focus))


# ------------------------------------------------------------------ actions


@router.post("/fronts/conclude", openapi_extra={"x-jarvis-dangerous": True})
def conclude_front(body: FrontKeyBody, request: Request) -> dict[str, Any]:
    """Mark one front Concluded; it returns to Finished until new activity."""
    if not _service(request).conclude(body.key):
        raise HTTPException(status_code=404, detail="front not found")
    return {"ok": True}


@router.post("/fronts/reopen", openapi_extra={"x-jarvis-dangerous": True})
def reopen_front(body: FrontKeyBody, request: Request) -> dict[str, Any]:
    """Clear the Concluded mark; the front derives its state again."""
    _service(request).reopen(body.key)
    return {"ok": True}


@router.post("/fronts/resume", openapi_extra={"x-jarvis-dangerous": True})
async def resume_front(body: FrontKeyBody, request: Request) -> dict[str, Any]:
    """Continue one Interrupted front. Refused fronts say why, plainly."""
    result = await _service(request).resume(body.key, _focus_ids(body.focus))
    if not result.get("ok"):
        detail = result.get("detail") or result.get("error") or "resume failed"
        raise HTTPException(status_code=409, detail=detail)
    return result


@router.get("/resume-all", openapi_extra={"x-jarvis-readonly": True})
def resume_all_preview(
    request: Request, focus: Annotated[list[str] | None, Query()] = None
) -> dict[str, Any]:
    """What Resume-all would do: the Included/billed split the confirm shows."""
    return _service(request).resume_all_preview(_focus_ids(focus))


@router.post("/resume-all", openapi_extra={"x-jarvis-dangerous": True})
async def resume_all(body: ResumeAllBody, request: Request) -> dict[str, Any]:
    """Resume every Interrupted front, at most three turns at once."""
    return await _service(request).resume_all(
        confirmed=body.confirm, focus_ids=_focus_ids(body.focus)
    )


# ------------------------------------------------------------------ settings


@router.get("/settings", openapi_extra={"x-jarvis-readonly": True})
def get_settings(request: Request) -> dict[str, Any]:
    return _service(request).settings()


@router.get("/ai-agents", openapi_extra={"x-jarvis-readonly": True})
def get_ai_agents(request: Request) -> dict[str, Any]:
    """Agents that can write front lines now, each with the fast model it uses.

    A plain ``def``: probing subscription logins spawns CLIs, so it runs in
    the threadpool rather than on the event loop.
    """
    return {"agents": _service(request).ai_agents()}


@router.put("/settings", openapi_extra={"x-jarvis-dangerous": True})
def put_settings(body: SettingsBody, request: Request) -> dict[str, Any]:
    """Flip the AI front-lines opt-in; the page shows the disclosure first."""
    try:
        return _service(request).set_ai_front_lines(body.ai_front_lines, body.ai_agent)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
