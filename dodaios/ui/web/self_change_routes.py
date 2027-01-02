"""REST routes for the self-change list ("What I changed in myself", Trust page).

Endpoints (all under ``/api/self-change``)::

    GET  ""                   Every recorded self-change, newest first, plus the counts
    GET  /{id}                One change with its diff, history and regression results
    POST /{id}/keep           Keep a change that is on trial
    POST /{id}/rollback       Restore the exact text from before the change
    POST /rollback-since      ``{"since_ms": n}`` reverts every change still in effect since n

There is no route that records a change, writes a regression result or edits the
audit, and none that approves one: the agent proposes through the skill and
self-build paths, and the owner can keep or undo what is in effect here.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from dodaios.self_change import OWNER, SelfChangeError, SelfChangeRegistry
from dodaios.self_change import current as current_registry

log = logging.getLogger(__name__)

#: Who the registry hears when the call is not the person's own click.
_ASSISTANT = "assistant"


def request_actor(request: Request) -> str:
    """The person at the window is the owner; the assistant's app action is not.

    The assistant reaches these routes through the app-action catalog, in process and
    without the window's cookie or header. A locked target is refused to it.
    """
    from .control_auth import person_at_window

    return OWNER if person_at_window(request) else _ASSISTANT


router = APIRouter(prefix="/api/self-change", tags=["self-change"])


class SinceBody(BaseModel):
    since_ms: int


def _registry(request: Request) -> SelfChangeRegistry:
    registry = getattr(request.app.state, "self_change", None) or current_registry()
    if registry is None:
        raise HTTPException(status_code=503, detail="the self-change registry is not running")
    return registry


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except SelfChangeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("")
async def list_changes(request: Request) -> dict[str, Any]:
    registry = _registry(request)
    return {
        "changes": await asyncio.to_thread(registry.list),
        "summary": await asyncio.to_thread(registry.summary),
    }


@router.post("/rollback-since", summary="Take back every learned change since a time")
async def rollback_since(body: SinceBody, request: Request) -> dict[str, Any]:
    done = await _run(_registry(request).rollback_since, body.since_ms, request_actor(request))
    return {"ok": True, "reverted": [c.public() for c in done]}


@router.get("/{change_id}")
async def get_change(change_id: str, request: Request) -> dict[str, Any]:
    return await _run(_registry(request).detail, change_id)


@router.post("/{change_id}/keep", summary="Keep a learned change that is on trial")
async def keep(change_id: str, request: Request) -> dict[str, Any]:
    kept = await _run(_registry(request).promote, change_id, request_actor(request))
    return {"ok": True, "change": kept.public()}


@router.post("/{change_id}/rollback", summary="Take back a learned change")
async def rollback(change_id: str, request: Request) -> dict[str, Any]:
    done = await _run(_registry(request).rollback, change_id, request_actor(request))
    return {"ok": True, "reverted": [c.public() for c in done]}
