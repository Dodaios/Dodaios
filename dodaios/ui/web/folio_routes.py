"""REST routes for Folio (docs/folio.md), all under ``/api/folio``::

    GET    ""                          The whole page: projects, proposals, runs, checks, lessons,
                                       and what Folio counted about its own work (record, goals)
                                       and what each project can do today (capabilities)
    PUT    /projects/{key}             Switch a project on or off, or set its mode (1, 2, 3)
    POST   /confirm                    The person confirmed which projects Folio looks after
    POST   /pause                      ``{"paused": true}`` starts nothing new
    POST   /proposals                  An idea the person typed in
    POST   /proposals/{id}/seal        Approve a proposal: its run is queued
    POST   /proposals/{id}/discard     Drop a proposal
    POST   /runs/{id}/approve          Merge a run that waits for review
    POST   /runs/{id}/changes          A follow-up order to the coding agent
    POST   /runs/{id}/reject           Close the pull request, delete the branch
    POST   /runs/{id}/stop             Stop a run that is working
    GET    /runs/{id}/diff             The run's change as files and a unified diff
    POST   /scout                      Look for new work in a project now

What raises how far Folio may go by itself is the person's alone: the choice
of projects, the mode, a seal and an approval need the person at the app's
window (``control_auth.person_at_window``). An agent with the control key can
read the page, add an idea and ask for changes; it cannot approve its own work.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.folio import Folio
from dodaios.folio import current as current_folio
from dodaios.folio.context import BuildError

from .control_auth import person_at_window

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/folio", tags=["folio"])


class ProjectBody(BaseModel):
    choice: Literal["auto", "on", "off"] | None = None
    mode: Literal[1, 2, 3] | None = None


class PauseBody(BaseModel):
    paused: bool


class IdeaBody(BaseModel):
    project: str
    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=8_000)


class NoteBody(BaseModel):
    note: str = ""


class ChangesBody(BaseModel):
    text: str = Field(min_length=1, max_length=8_000)


class ScoutBody(BaseModel):
    project: str


def _folio(request: Request) -> Folio:
    folio = getattr(request.app.state, "folio", None) or current_folio()
    if folio is None:
        raise HTTPException(status_code=503, detail="Folio is not running")
    return folio


def _person(request: Request) -> None:
    if not person_at_window(request):
        raise HTTPException(
            status_code=403, detail="Only the person at the app's window can do this."
        )


def _refused(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc) or "refused")


@router.get("")
async def overview(request: Request) -> dict[str, Any]:
    return await _folio(request).overview()


@router.put("/projects/{key}")
async def set_project(request: Request, key: str, body: ProjectBody) -> dict[str, Any]:
    _person(request)
    try:
        return await _folio(request).set_project(key, choice=body.choice, mode=body.mode)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/confirm")
async def confirm(request: Request) -> dict[str, Any]:
    _person(request)
    await _folio(request).confirm()
    return {"ok": True}


@router.post("/pause")
async def pause(request: Request, body: PauseBody) -> dict[str, Any]:
    if not body.paused:
        _person(request)  # anyone may stop the loop; only the person starts it again
    await _folio(request).pause(body.paused)
    return {"paused": body.paused}


@router.post("/proposals")
async def add_proposal(request: Request, body: IdeaBody) -> dict[str, Any]:
    try:
        return await _folio(request).add_proposal(body.project, body.title, body.prompt)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/proposals/{proposal_id}/seal")
async def seal(request: Request, proposal_id: str) -> dict[str, Any]:
    _person(request)
    try:
        await _folio(request).seal(proposal_id)
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.post("/proposals/{proposal_id}/discard")
async def discard(
    request: Request, proposal_id: str, body: NoteBody | None = None
) -> dict[str, Any]:
    try:
        await _folio(request).discard(proposal_id, body.note if body else "")
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.post("/runs/{run_id}/approve")
async def approve(request: Request, run_id: str) -> dict[str, Any]:
    _person(request)
    try:
        note = await _folio(request).approve(run_id)
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"ok": True, "note": note}


@router.post("/runs/{run_id}/changes")
async def changes(request: Request, run_id: str, body: ChangesBody) -> dict[str, Any]:
    try:
        await _folio(request).changes(run_id, body.text)
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.post("/runs/{run_id}/reject")
async def reject(request: Request, run_id: str) -> dict[str, Any]:
    try:
        await _folio(request).reject(run_id)
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.post("/runs/{run_id}/stop")
async def stop(request: Request, run_id: str) -> dict[str, Any]:
    try:
        await _folio(request).stop(run_id)
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.get("/runs/{run_id}/diff")
async def diff(request: Request, run_id: str) -> dict[str, Any]:
    try:
        return await _folio(request).diff(run_id)
    except BuildError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/scout")
async def scout(request: Request, body: ScoutBody) -> dict[str, Any]:
    try:
        added = await _folio(request).scout_now(body.project)
    except BuildError as exc:
        raise _refused(exc) from exc
    return {"added": added}
