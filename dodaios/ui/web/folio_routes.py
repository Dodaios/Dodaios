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
    GET    /projects/{key}/capabilities/nearest?text=  The entries of the capability map
                                       closest to a text by words, the closest first
    PUT    /capabilities/{id}          The person's words for an entry of the map
    DELETE /capabilities/{id}          Take an entry off the map (it stays as a tombstone)
    GET    /projects/{key}/opportunities/{id}  One candidate of an opportunity round, from
                                       whichever round wrote it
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
                                             removal back); a drop keeps ``reason``
                                             word for word
    POST   /bets/{id}/uses                   The person used a trial once

What raises how far Folio may go by itself is the person's alone: the choice
of projects, the mode, a seal and an approval need the person at the app's
window (``control_auth.person_at_window``). An agent with the control key can
read the page, add an idea and ask for changes; it cannot approve its own work.
A charter is the person's word about a project: its lines are written,
confirmed and discarded at the window only. An agent can read it and ask for a
draft, which is in force for nothing.
The capability map is read by anyone who may read the page; rewording an entry
and taking one off the map need the person at the window.
A feature bet moves only by the person's word: every decision on it, its case's
words, a reported use and the shares need the person at the window. Anyone who
may read the page may write a case, which waits for the person.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.folio import Folio, bets, charter, opportunities
from dodaios.folio import current as current_folio
from dodaios.folio.capabilities import LISTED, CapabilityMap, Entry
from dodaios.folio.capabilities import Refused as CapabilityRefused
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


class CharterLine(BaseModel):
    id: str = Field(default="", max_length=40)
    text: str = Field(max_length=2_000)


class CharterBody(BaseModel):
    #: The ``stamp`` of the charter the person read; a charter that moved since is not touched.
    seen: int = 0
    sections: dict[str, list[CharterLine]] = Field(default_factory=dict)


class SeenBody(BaseModel):
    seen: int = 0


#: The most a request may carry for an entry of the capability map; the map keeps the
#: first ``capabilities.JOB_LIMIT`` and ``AREA_LIMIT`` characters of it.
CAPABILITY_JOB_SENT = 1_000
CAPABILITY_AREA_SENT = 200
#: The longest text the entries nearest to it are asked for (a bet's title, a candidate).
NEAREST_TEXT_SENT = 2_000


class CapabilityBody(BaseModel):
    """The person's words for an entry of the capability map; a field left out stays."""

    job: str | None = Field(default=None, max_length=CAPABILITY_JOB_SENT)
    area: str | None = Field(default=None, max_length=CAPABILITY_AREA_SENT)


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


# ------------------------------------------------------------------ the capability map


def _listed(cmap: CapabilityMap, entry_id: str) -> Entry:
    """An entry the map lists (current or stale); 404 for one it does not."""
    entry = cmap.get(entry_id)
    if entry is None or entry.state not in LISTED:
        raise HTTPException(status_code=404, detail="capability_unknown")
    return entry


@router.get("/projects/{key}/capabilities/nearest")
async def capability_nearest(
    request: Request, key: str, text: str = Query(default="", max_length=NEAREST_TEXT_SENT)
) -> dict[str, Any]:
    """What the map holds nearest to ``text`` (``CapabilityMap.nearest``): the entries,
    the closest first, current and stale ones. Their scores stay here: the page shows
    which entry is near, never a share."""
    folio = _folio(request)
    project = folio.store.project(key)
    if project is None or project.gone:
        raise HTTPException(status_code=404, detail="capability_no_project")
    found = await asyncio.to_thread(lambda: CapabilityMap(folio.store).nearest(key, text))
    return {"project": key, "entries": [near.entry.to_json() for near in found]}


@router.put("/capabilities/{entry_id}")
async def capability_edit(request: Request, entry_id: str, body: CapabilityBody) -> dict[str, Any]:
    _person(request)
    folio = _folio(request)
    if body.job is not None and not body.job.split():
        raise HTTPException(status_code=409, detail="capability_needs_job")

    def edit() -> Entry:
        cmap = CapabilityMap(folio.store)
        _listed(cmap, entry_id)
        return cmap.correct(entry_id, job=body.job, area=body.area)

    try:
        entry = await asyncio.to_thread(edit)
    except CapabilityRefused as exc:  # it left the map between the read and the write
        raise HTTPException(status_code=404, detail="capability_unknown") from exc
    folio.changed()
    return entry.to_json()


@router.delete("/capabilities/{entry_id}")
async def capability_remove(request: Request, entry_id: str) -> dict[str, Any]:
    _person(request)
    folio = _folio(request)

    def remove() -> None:
        cmap = CapabilityMap(folio.store)
        _listed(cmap, entry_id)
        cmap.remove(entry_id)

    try:
        await asyncio.to_thread(remove)
    except CapabilityRefused as exc:  # it left the map between the read and the write
        raise HTTPException(status_code=404, detail="capability_unknown") from exc
    folio.changed()
    return {"ok": True}


@router.get("/projects/{key}/opportunities/{opportunity_id}")
async def opportunity_one(request: Request, key: str, opportunity_id: str) -> dict[str, Any]:
    """One candidate of the project's opportunity rounds, the newest or an earlier one: a
    bet names only the candidate it was drafted from, and the page shows its source and
    move long after its round."""
    folio = _folio(request)
    project = folio.store.project(key)
    if project is None or project.gone:
        raise HTTPException(status_code=404, detail="opportunity_no_project")
    found = await asyncio.to_thread(opportunities.candidate, folio.store, key, opportunity_id)
    if found is None:
        raise HTTPException(status_code=404, detail="opportunity_unknown")
    return found.to_json()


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


class DecisionBody(BaseModel):
    """The person's reason with a "no" (drop), kept word for word by ``bets.py``, which
    refuses one longer than ``bets.MAX_REASON_CHARS``."""

    reason: str | None = Field(default=None, max_length=8_000)


@router.get("/projects/{key}/bets")
async def bets_page(request: Request, key: str) -> dict[str, Any]:
    try:
        return await bets.read(_folio(request), key)
    except BuildError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{key}/bets")
async def bet_case(request: Request, key: str, body: BetBody) -> dict[str, Any]:
    try:
        return await bets.write_case(_folio(request), key, body.model_dump())
    except BuildError as exc:
        raise _refused(exc) from exc


@router.put("/projects/{key}/shares")
async def bet_shares(request: Request, key: str, body: dict[str, Any]) -> dict[str, Any]:
    _person(request)
    try:
        return await bets.change_shares(_folio(request), key, body)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.put("/bets/{bet_id}")
async def bet_edit(request: Request, bet_id: str, body: BetBody) -> dict[str, Any]:
    _person(request)
    try:
        return await bets.change_case(_folio(request), bet_id, body.model_dump())
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/bets/{bet_id}/uses")
async def bet_use(request: Request, bet_id: str) -> dict[str, Any]:
    _person(request)
    try:
        return await bets.use(_folio(request), bet_id)
    except BuildError as exc:
        raise _refused(exc) from exc


@router.post("/bets/{bet_id}/{step}")
async def bet_decide(
    request: Request,
    bet_id: str,
    step: Literal["prototype", "trial", "drop", "shelve", "end", "restore"],
    body: DecisionBody | None = None,
) -> dict[str, Any]:
    _person(request)
    try:
        return await bets.decide(_folio(request), bet_id, step, body.reason if body else None)
    except BuildError as exc:
        raise _refused(exc) from exc
