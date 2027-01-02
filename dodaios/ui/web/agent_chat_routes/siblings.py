"""The same first message for several models, each in a worktree of its own.

The first model's thread starts like any other. Every further one is a sibling:
it works in a worktree of its own, so the agents cannot write over each other,
with the first thread's effort and the access mode closest to its own. Not every
coding CLI has a mode as strict as the one picked (some cannot ask back in a
chat), so ``GET /sibling-access`` says beforehand which one a sibling gets.
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from anyio import CapacityLimiter
from anyio.lowlevel import RunVar
from anyio.to_thread import run_sync
from fastapi import APIRouter, HTTPException, Query, Request
from loguru import logger

from dodaios.agent_chat.catalog import offers
from dodaios.agent_chat.permissions import (
    PLAN_MODES,
    allows_more,
    ladder_key,
    mode_after_plan,
    modes_not_in_the_menu,
    normalize_permission,
    permission_modes,
)
from dodaios.agent_chat.service import access_raised, picked_access
from dodaios.agent_own_mode import thread_access
from dodaios.core.app_call import BY_AGENT
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import SiblingBody
from dodaios.ui.web.agent_chat_routes.threads import post_message

if TYPE_CHECKING:
    from dodaios.agentic_ide.git_ops import Prepared

router = APIRouter()

#: The siblings are asked for at once, but ``git worktree add`` fails while another one
#: holds the repository's config: one at a time. The project's setup can take minutes
#: and runs side by side. Neither takes any of the app's shared worker threads.
_limiters: RunVar[tuple[CapacityLimiter, CapacityLimiter]] = RunVar("sibling_limiters")


def _turns() -> tuple[CapacityLimiter, CapacityLimiter]:
    """This event loop's (worktree, setup) limiters, made on first use."""
    pair = _limiters.get(None)
    if pair is None:
        pair = (CapacityLimiter(1), CapacityLimiter(4))
        _limiters.set(pair)
    return pair


def _runner(provider: str, source: str, account: str) -> str:
    """What answers for ``provider``: the first thread's account goes along within one provider.

    An account can put a provider on its API key, whose access modes mean something else.
    """
    seat = account if provider == source else ""
    return str(_r.resolve_runner(provider, surface="agent", account_id=seat))


async def _own_worktree(folder: str, base: str) -> Prepared:
    from dodaios.ui.web.agentic_ide_git_routes import PrepareRequest, prepared_checkout

    wanted = PrepareRequest(folder=folder, mode="new_worktree", branch="", base=base)
    make = partial(prepared_checkout, wanted, run_setup=False)
    return await run_sync(make, limiter=_turns()[0])


def _drop_worktree(folder: str, branch: str) -> None:
    """Take back a worktree no agent has worked in, with what its setup left there.

    Found by the branch made for it, never by the thread's folder: a link in the
    repository can lead that one into somebody else's worktree.
    """
    from dodaios.agentic_ide.git_ops import GitError, remove_worktree, worktree_of

    try:
        made = worktree_of(folder, branch)
        if made is not None:
            remove_worktree(folder, made, force=True, delete_branch=True)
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
    build: str = "",
    account: str = "",
) -> dict[str, dict[str, Any]]:
    """Per provider the mode's own words, and whether it does ``more`` unasked than ``mode``.

    In Plan that covers both steps: the plan, and the mode it is built in (``build``).
    """
    first = ladder_key("agent", _runner(source, source, account))
    found: dict[str, dict[str, Any]] = {}
    for name in provider:
        ladder = ladder_key("agent", _runner(name, source, account))
        steps = [(normalize_permission(ladder, mode, source=first), mode)]
        if steps[0][0] in PLAN_MODES:
            then = normalize_permission(ladder, build, source=first) if build else ""
            steps.append(
                (mode_after_plan(ladder, "plan", then), mode_after_plan(first, "plan", build))
            )
        words = {m.id: m for m in (*permission_modes(ladder), *modes_not_in_the_menu(ladder))}
        found[name] = {
            "label": " · ".join(words[picked].label for picked, _ in steps),
            "description": "\n".join(words[picked].description for picked, _ in steps),
            "modes": [words[picked].to_dict() for picked, _ in steps],
            "more": any(allows_more(ladder, picked, first, than) for picked, than in steps),
        }
    return found


@router.post(
    "/sessions/{session_id}/siblings",
    status_code=201,
    summary="Give a new thread's first message to one more model, in a worktree of its own",
)
async def start_sibling(session_id: str, body: SiblingBody, request: Request) -> dict[str, Any]:
    from dodaios.agentic_ide.git_ops import setup_worktree

    svc = await _r._async_service(request)
    source = svc.store.get_session(session_id)
    if source is None:
        raise HTTPException(404, "session not found")
    if source.surface != "agent" or source.computer_id:
        raise HTTPException(400, "Only a coding thread on this computer can have siblings.")
    provider = body.provider.strip()
    if not offers("agent", provider):
        raise HTTPException(400, f"provider {provider!r} is not offered on the 'agent' chat")
    runner = _runner(provider, source.provider, source.account_id)
    try:
        access = picked_access(source, ladder_key("agent", runner), in_place=False)
        if BY_AGENT.get():  # refused before a worktree is made for it
            await asyncio.to_thread(thread_access, runner)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    made = await _own_worktree(body.folder, body.base)
    sibling = None
    try:
        if ASSISTANT_CALL_HEADER not in request.headers:
            # Only the person starts a repository's own scripts.
            await run_sync(setup_worktree, body.folder, made.branch, limiter=_turns()[1])
        sibling = await asyncio.to_thread(
            svc.create_session,
            provider=provider,
            model=body.model.strip(),
            effort=source.effort,
            cwd=made.folder,
            permission_mode=access["permission_mode"],
            build_mode=access["build_mode"],
            surface="agent",
            account_id=source.account_id if provider == source.provider else "",
            by_agent=BY_AGENT.get(),
        )
        if access["permission_picked"]:
            sibling = svc.store.update_session(
                sibling.session_id, permission_picked=access["permission_picked"]
            ) or sibling
        if raised := access_raised(source, sibling):
            await svc._emit(sibling.session_id, raised)  # noqa: SLF001 — same package boundary
        await asyncio.to_thread(svc.store.groups.join_group_of, session_id, sibling.session_id)
        sent = await post_message(sibling.session_id, body, request)
    except Exception:  # broad-except: whatever it was goes on up; no agent has seen the thread
        if sibling is not None:
            await asyncio.to_thread(svc.store.delete_session, sibling.session_id)
        await asyncio.to_thread(_drop_worktree, body.folder, made.branch)
        raise
    d: dict[str, Any] = sibling.to_dict()
    d["running"] = bool(sent["turn_id"])
    await asyncio.to_thread(_r._decorate_session_title, svc, sibling, d)
    return d
