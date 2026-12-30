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
    GET    /projects/{key}/charter           The project's charter: what waits, what is in force
    POST   /projects/{key}/charter/draft     Draft it now from the project's own files
    PUT    /projects/{key}/charter           The person's own version of its lines
    POST   /projects/{key}/charter/confirm   Put what the person read in force
    POST   /projects/{key}/charter/discard   Drop what waits; what is in force stays
    GET    /projects/{key}/bets              The project's feature bets, guards and shares
    POST   /projects/{key}/bets              A case for a new capability; it starts nothing
    PUT    /projects/{key}/shares            The person's split of self-started work
    PUT    /bets/{id}                        The person's words for a case, before its trial
    POST   /bets/{id}/{step}                 The person's decision: prototype, trial, drop,
                                             shelve, end (a trial) or restore (take a
                                             removal back); a go carries the services
                                             the page showed with it
    POST   /bets/{id}/uses                   The person used a trial once
    POST   /worth                      The person's answer to "was it worth it?"
                                       (``{"question", "answer", "note"}``), or the switch
                                       for the question (``{"asking": false}``); a refused
                                       answer is 409 ``{"detail": {"code", "message"}}``

A case, an edit, a go or an undo the charter bars answers 409 ``bet_crosses_limit``
with ``barred``: the service, the line that bars it and the word of the service it
names, so the person sees why and can reword the case or the charter.

What raises how far Folio may go by itself is the person's alone: the choice
of projects, the mode, a seal and an approval need the person at the app's
window (``control_auth.person_at_window``, which also says what it cannot tell
apart). An agent that presents the control key can read the page, add an idea and
ask for changes; it cannot approve its own work.
A charter is the person's word about a project: its lines are written,
confirmed and discarded at the window only. An agent can read it and ask for a
draft, which is in force for nothing. Whether a piece of work was worth it is the
person's judgement: only the person at the window answers, or switches the question off.
A feature bet moves only by the person's word: every decision on it, its case's
words, a reported use and the shares need the person at the window. Anyone who
may read the page may write a case, which waits for the person.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.folio import Folio, bet_steps, bets, charter, worth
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


class ApproveBody(BaseModel):
    #: The commit the page showed.
    head: str = Field(default="", max_length=64)


class ChangesBody(BaseModel):
    text: str = Field(min_length=1, max_length=8_000)


class ScoutBody(BaseModel):
    project: str


class CharterLine(BaseModel):
    id: str = Field(default="", max_length=40)
    text: str = Field(max_length=2_000)


class CharterBody(BaseModel):
    #: The ``stamp`` of the charter the person read; a charter that moved since is not touched.
    seen: int = 0
    sections: dict[str, list[CharterLine]] = Field(default_factory=dict)


class SeenBody(BaseModel):
    seen: int = 0


class WorthBody(BaseModel):
    """An answer (``question`` and ``answer``, ``note`` kept word for word) or the switch
    (``asking``); one of the two."""

    question: str = Field(default="", max_length=200)
    answer: Literal["worth", "not_worth"] | None = None
    note: str = Field(default="", max_length=worth.NOTE_CHARS)
    asking: bool | None = None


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
async def approve(request: Request, run_id: str, body: ApproveBody | None = None) -> dict[str, Any]:
    _person(request)
    try:
        note = await _folio(request).approve(run_id, body.head if body else "")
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


@router.get("/projects/{key}/charter")
async def charter_page(request: Request, key: str) -> dict[str, Any]:
    try:
        return await charter.read(_folio(request), key)
    except BuildError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{key}/charter/draft")
async def charter_draft(request: Request, key: str) -> dict[str, Any]:
    try:
        return await charter.draft_now(_folio(request), key)
    except CapacityDeferred as exc:  # no subscription or local model is free: nothing was billed
        raise HTTPException(status_code=409, detail="charter_no_model") from exc
    except BuildError as exc:
        raise _refused(exc) from exc


@router.put("/projects/{key}/charter")
async def charter_edit(request: Request, key: str, body: CharterBody) -> dict[str, Any]:
    _person(request)
    lines = {name: [row.model_dump() for row in rows] for name, rows in body.sections.items()}
    try:
        return await charter.change(_folio(request), key, charter.edit, lines, body.seen)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/projects/{key}/charter/confirm")
async def charter_confirm(request: Request, key: str, body: SeenBody) -> dict[str, Any]:
    _person(request)
    try:
        return await charter.change(_folio(request), key, charter.confirm, body.seen)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/projects/{key}/charter/discard")
async def charter_discard(request: Request, key: str, body: SeenBody) -> dict[str, Any]:
    _person(request)
    try:
        return await charter.change(_folio(request), key, charter.discard, body.seen)
    except BuildError as exc:
        raise _refused(exc) from exc


class BetBody(BaseModel):
    """A case. Its fields are checked by ``bets.check_case``: a missing one is refused
    with a code that names it."""

    title: str = Field(default="", max_length=400)
    problem: str = Field(default="", max_length=4_000)
    audience: str = Field(default="", max_length=4_000)
    why_now: str = Field(default="", max_length=4_000)
    proof: str = Field(default="", max_length=4_000)
    ends: str = Field(default="", max_length=4_000)
    cost: str = Field(default="", max_length=4_000)
    services: list[str] = Field(default_factory=list, max_length=40)
    surface: str = Field(default="", max_length=4_000)
    replaces: str = Field(default="", max_length=4_000)
    new_place: bool | None = None
    switch: str = Field(default="", max_length=200)
    measure: dict[str, Any] = Field(default_factory=dict)


class GoBody(BaseModel):
    """A step. A go (``prototype``, ``trial``) names the services its case needs as the page
    showed them with it, in order: the person allows those (``bets.allow``)."""

    services: list[str] = Field(default_factory=list, max_length=40)


@router.get("/projects/{key}/bets")
async def bets_page(request: Request, key: str) -> dict[str, Any]:
    try:
        return await bet_steps.read(_folio(request), key)
    except BuildError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _barred(exc: bets.Barred) -> JSONResponse:
    """409 ``bet_crosses_limit``, with the line that bars and the word it names."""
    return JSONResponse(status_code=409, content={"detail": str(exc), "barred": exc.barred})


@router.post("/projects/{key}/bets", response_model=None)
async def bet_case(request: Request, key: str, body: BetBody) -> dict[str, Any] | JSONResponse:
    try:
        return await bet_steps.write_case(_folio(request), key, body.model_dump())
    except bets.Barred as exc:  # answered: 409 with the line and the word that bar it
        return _barred(exc)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.put("/projects/{key}/shares")
async def bet_shares(request: Request, key: str, body: dict[str, Any]) -> dict[str, Any]:
    _person(request)
    try:
        return await bet_steps.change_shares(_folio(request), key, body)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.put("/bets/{bet_id}", response_model=None)
async def bet_edit(request: Request, bet_id: str, body: BetBody) -> dict[str, Any] | JSONResponse:
    _person(request)
    try:
        return await bet_steps.change_case(_folio(request), bet_id, body.model_dump())
    except bets.Barred as exc:  # answered: 409 with the line and the word that bar it
        return _barred(exc)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/bets/{bet_id}/uses")
async def bet_use(request: Request, bet_id: str) -> dict[str, Any]:
    _person(request)
    try:
        return await bet_steps.use(_folio(request), bet_id)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/bets/{bet_id}/{step}", response_model=None)
async def bet_decide(
    request: Request,
    bet_id: str,
    step: Literal["prototype", "trial", "drop", "shelve", "end", "restore"],
    body: GoBody | None = None,
) -> dict[str, Any] | JSONResponse:
    _person(request)
    seen = body.services if body is not None else []
    try:
        return await bet_steps.decide(_folio(request), bet_id, step, seen)
    except bets.Barred as exc:  # answered: 409 with the line and the word that bar it
        return _barred(exc)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/worth")
async def worth_answer(request: Request, body: WorthBody) -> dict[str, Any]:
    _person(request)
    folio = _folio(request)
    answering = body.answer is not None
    if answering == (body.asking is not None) or (answering and not body.question):
        raise HTTPException(
            status_code=422, detail="send a question with its answer, or the switch"
        )
    if body.answer is None:
        return await folio.ask_worth(bool(body.asking))
    try:
        return await folio.answer_worth(body.question, body.answer, body.note)
    except worth.Refused as exc:
        # The code is for the page, which words it in the person's language.
        raise HTTPException(
            status_code=409, detail={"code": exc.code, "message": str(exc)}
        ) from exc
