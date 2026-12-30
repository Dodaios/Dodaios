"""REST routes for the Self-improvement page (docs/self-improvement.md).

Endpoints (all under ``/api/self-improvement``)::

    GET  ""                      What was measured, what is in effect, what the nights did,
                                 and Folio's own rules (``folio_policy``)
    POST /pause                  ``{"paused": true}`` is the person's stop; only they lift it
    POST /changes/{id}/undo      Take one learned change back (the exact earlier value)
    POST /locks                  ``{"surface", "target"}``: what is locked, the assistant leaves
    POST /locks/remove           the same body: the lock is lifted

The person has exactly these three controls: stop, undo, and lock. There is no route
that lets a change in, records a measurement or edits a result: that is the kernel's
alone.

The two lock routes are kept out of the app-action catalog (``x-jarvis-exclude`` and
``dodaios.app_actions.catalog``), so the assistant's ``app_action`` tool can neither find
nor run them, and the registry takes ``lock`` and ``unlock`` from the owner only. The
target travels in the body, not the path: a cell name holds ``|`` and ``#``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from dodaios.self_change import OWNER, NotLockable, SelfChangeError, UnknownTarget
from dodaios.ui.web.control_auth import person_at_window
from dodaios.ui.web.self_change_routes import request_actor

if TYPE_CHECKING:
    from dodaios.rsi.night import NightService

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/self-improvement", tags=["self-improvement"])

#: Not an app action: only the person locks (the catalog also refuses the path).
_NOT_AN_APP_ACTION = {"x-jarvis-exclude": True}


class PauseBody(BaseModel):
    paused: bool


class LockBody(BaseModel):
    surface: str
    target: str


def _service(request: Request) -> NightService:
    service = getattr(request.app.state, "self_improvement", None)
    if service is None:
        raise HTTPException(status_code=503, detail="self-improvement is not running")
    return service


def _folio_rules(request: Request, service: NightService) -> dict[str, Any] | None:
    """Folio's own rules: the learned values against the fixed rule, in counts
    (:func:`dodaios.folio.policy.overview`). While Folio is not running only the values,
    so the person still sees them, takes them back and locks them in one place."""
    from dodaios.folio import current as current_folio
    from dodaios.folio import policy

    folio = getattr(request.app.state, "folio", None) or current_folio()
    try:
        return policy.overview(folio.store if folio is not None else None, service.night.registry)
    except Exception:  # noqa: BLE001  # broad-except: one section unreadable must not cost the page
        log.warning("self-improvement: Folio's rules could not be read", exc_info=True)
        return None


def _overview(request: Request, service: NightService) -> dict[str, Any]:
    # Lazy, like the rest of this module: the overview pulls the night's stores.
    from dodaios.rsi import overview

    found = overview.build(service.night, chat_db=service.chat_db)
    found["folio_policy"] = _folio_rules(request, service)
    return found


@router.get("")
async def get_overview(request: Request) -> dict[str, Any]:
    service = _service(request)
    return await asyncio.to_thread(_overview, request, service)


@router.post("/pause", summary="Pause or resume self-improvement")
async def pause(body: PauseBody, request: Request) -> dict[str, Any]:
    service = _service(request)
    if not body.paused and not person_at_window(request):
        # Anyone may stop it; only the person starts it again (as with Folio).
        raise HTTPException(
            status_code=403, detail="Only the person at the app's window can do this."
        )
    await asyncio.to_thread(service.night.pause, body.paused)
    return {"ok": True, "paused": body.paused}


@router.post("/changes/{change_id}/undo")
async def undo(change_id: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    registry = service.night.registry
    try:
        done = await asyncio.to_thread(registry.rollback, change_id, request_actor(request))
    except SelfChangeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "reverted": [change.id for change in done]}


@router.post("/locks", openapi_extra=_NOT_AN_APP_ACTION)
async def lock(body: LockBody, request: Request) -> dict[str, Any]:
    """Lock a setting, a coding policy or a value of Folio's rules: the assistant stops
    changing it."""
    service = _service(request)
    registry = service.night.registry
    try:
        added = await asyncio.to_thread(registry.lock, body.surface, body.target, OWNER)
    except UnknownTarget as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NotLockable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SelfChangeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "locked": True, "changed": added}


@router.post("/locks/remove", openapi_extra={**_NOT_AN_APP_ACTION, "x-jarvis-dangerous": True})
async def unlock(body: LockBody, request: Request) -> dict[str, Any]:
    """Lift a lock. Lifting one that is not there is not an error."""
    service = _service(request)
    registry = service.night.registry
    try:
        removed = await asyncio.to_thread(registry.unlock, body.surface, body.target, OWNER)
    except UnknownTarget as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NotLockable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SelfChangeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "locked": False, "changed": removed}
