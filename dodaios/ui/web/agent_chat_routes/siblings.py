"""The same first message for several models, each in a worktree of its own.

The first model's thread starts like any other. Every further one is a sibling:
it works in a worktree of its own, so the agents cannot write over each other,
with the first thread's effort and the access mode closest to its own. Not every
coding CLI has a mode as strict as the one picked (some cannot ask back in a
chat), so ``GET /sibling-access`` says beforehand which one a sibling gets.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from loguru import logger

from dodaios.agent_chat.catalog import offers
from dodaios.agent_chat.permissions import (
    allows_more,
    ladder_key,
    normalize_permission,
    permission_modes,
)
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import SiblingBody
from dodaios.ui.web.agent_chat_routes.threads import post_message

router = APIRouter()

#: ``git worktree add`` locks the repository, and the siblings are asked for at once.
_one_worktree = threading.Lock()


def _runner(provider: str, source: str, account: str) -> str:
    """What answers for ``provider``: the first thread's account goes along within one provider.

    An account can put a provider on its API key, whose access modes mean something else.
    """
    seat = account if provider == source else ""
    return str(_r.resolve_runner(provider, surface="agent", account_id=seat))


def _own_worktree(folder: str, base: str) -> str:
    from dodaios.ui.web.agentic_ide_git_routes import PrepareRequest, prepare_checkout

    with _one_worktree:
        made = prepare_checkout(
            PrepareRequest(folder=folder, mode="new_worktree", branch="", base=base)
        )
    return str(made["folder"])


def _drop_worktree(folder: str, path: str) -> None:
    """Take back a worktree no agent has worked in."""
    from dodaios.agentic_ide.git_ops import GitError, remove_worktree

    try:
        remove_worktree(folder, path, delete_branch=True)
    except GitError as exc:
        logger.warning("Sibling thread: its unused worktree stays: {}", exc)


@router.get(
    "/sibling-access",
    summary="The access mode a sibling thread gets for the one picked on the first",
    openapi_extra={"x-jarvis-readonly": True},
)
def sibling_access(
    source: str,
    mode: str,
    provider: Annotated[list[str], Query(max_length=16)],
    account: str = "",
) -> dict[str, dict[str, Any]]:
    """Per provider the mode's ``label``, and whether it does ``more`` unasked than ``mode``."""
    first = ladder_key("agent", _runner(source, source, account))
    found: dict[str, dict[str, Any]] = {}
    for name in provider:
        ladder = ladder_key("agent", _runner(name, source, account))
        picked = normalize_permission(ladder, mode, source=first)
        label = next((row.label for row in permission_modes(ladder) if row.id == picked), picked)
        found[name] = {"label": label, "more": allows_more(ladder, picked, first, mode)}
    return found


@router.post(
    "/sessions/{session_id}/siblings",
    status_code=201,
    summary="Give a new thread's first message to one more model, in a worktree of its own",
)
async def start_sibling(session_id: str, body: SiblingBody, request: Request) -> dict[str, Any]:
    from dodaios.agent_chat.mid_thread_switch import carried_permissions

    svc = await _r._async_service(request)
    source = svc.store.get_session(session_id)
    if source is None:
        raise HTTPException(404, "session not found")
    if source.surface != "agent" or source.computer_id:
        raise HTTPException(400, "Only a coding thread on this computer can have siblings.")
    provider = body.provider.strip()
    if not offers("agent", provider):
        raise HTTPException(400, f"provider {provider!r} is not offered on the 'agent' chat")
    permission, build = carried_permissions(
        source,
        _runner(source.provider, source.provider, source.account_id),
        _runner(provider, source.provider, source.account_id),
    )
    cwd = await asyncio.to_thread(_own_worktree, body.folder, body.base)
    sibling = await asyncio.to_thread(
        svc.create_session,
        provider=provider,
        model=body.model.strip(),
        effort=source.effort,
        cwd=cwd,
        permission_mode=permission,
        build_mode=build,
        surface="agent",
        account_id=source.account_id if provider == source.provider else "",
    )
    try:
        sent = await post_message(sibling.session_id, body, request)
    except HTTPException:
        # No agent has seen it, so there is nothing to keep.
        await asyncio.to_thread(svc.store.delete_session, sibling.session_id)
        await asyncio.to_thread(_drop_worktree, body.folder, cwd)
        raise
    d: dict[str, Any] = sibling.to_dict()
    d["running"] = bool(sent["turn_id"])
    await asyncio.to_thread(_r._decorate_session_title, svc, sibling, d)
    return d
