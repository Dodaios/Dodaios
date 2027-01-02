"""Folder resolving, workspaces, sessions, the resume offer and notifications."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, Request

from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import (
    ActivateWorkspaceRequest,
    NotificationsChangedResponse,
    PaneNotificationsResponse,
    ReadNotificationsRequest,
    RenameWorkspaceRequest,
    ResolveRequest,
    ResolveResponse,
    ResumeOffer,
    StartSessionRequest,
    TerminalOrderRequest,
    WorkspaceOrderRequest,
    WorkspacesResponse,
)

router = APIRouter()


@router.post("/folders/resolve", response_model=ResolveResponse, summary="Resolve a dropped folder")
async def resolve_folder(req: ResolveRequest) -> ResolveResponse:
    """Turn a drag-and-drop payload into a usable folder path.

    Browsers do not hand a web page the real path of a dropped folder, so the
    frontend sends whatever it managed to extract and this route does the rest:

    * a ``file://`` URI or a plain path is unwrapped and used directly,
    * a path pointing at a FILE resolves to the folder containing it (dropping a
      file from inside a project is a normal way to mean "that project"),
    * with only a folder NAME available, the name is searched for — one hit is
      taken, several are returned for the user to pick from.
    """
    raw = (req.path or "").strip()
    if raw:
        candidate = _r._unwrap_file_uri(raw)
        try:
            # expanduser() is string/env work; the stats below run in threads.
            resolved_path = Path(candidate).expanduser()  # noqa: ASYNC240
            if await asyncio.to_thread(resolved_path.is_dir):
                return _r.ResolveResponse(resolved=str(resolved_path))
            if await asyncio.to_thread(resolved_path.is_file):
                return _r.ResolveResponse(
                    resolved=str(resolved_path.parent),
                    detail=f"Used the folder containing {resolved_path.name}.",
                )
        except OSError as exc:
            return _r.ResolveResponse(detail=f"Could not read that path: {exc}")

    wanted = (req.name or "").strip()
    if not wanted:
        return _r.ResolveResponse(
            detail="That was not a folder. Drop a folder here, or pick one from the list."
        )

    hits = await asyncio.to_thread(_r.search_folders, wanted, limit=12)
    items = [_r.FolderItem(**asdict(e)) for e in hits]
    # A dropped folder is CALLED exactly that, so a folder that merely contains
    # the name (a "C--Users-x-Desktop-shop" cache dir next to a real "shop")
    # is not a rival for it: one exact match wins outright, and only several
    # exact matches are a real ambiguity.
    exact = [item for item in items if item.name.lower() == wanted.lower()]
    if len(exact) == 1:
        return _r.ResolveResponse(resolved=exact[0].path, candidates=items)
    if len(exact) > 1:
        items = exact
    if len(items) == 1:
        return _r.ResolveResponse(resolved=items[0].path, candidates=items)
    if not items:
        return _r.ResolveResponse(
            detail=(
                f'No folder called "{wanted}" was found on this computer. Pick one from the list.'
            )
        )
    return _r.ResolveResponse(
        candidates=items,
        detail=f'Several folders are called "{wanted}" — pick the right one.',
    )


def _unwrap_file_uri(value: str) -> str:
    """``file:///C:/x`` / ``file:///home/x`` -> a native path; anything else as-is."""
    if not value.lower().startswith("file:"):
        return value
    from urllib.parse import unquote, urlparse

    parsed = urlparse(value)
    path = unquote(parsed.path)
    # Windows URIs carry a leading slash before the drive letter.
    if len(path) > 2 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return path


@router.get("/projects", summary="Projects with open and saved coding workspaces")
def get_project_workspaces() -> dict:
    """Return the sidebar hierarchy without starting any coding session."""
    return _r.workspace_catalog.project_graph(_r.get_registry())


@router.put("/workspaces/order", summary="Reorder workspace tabs")
async def reorder_workspaces(request: Request, req: WorkspaceOrderRequest) -> dict:
    """Persist a drag-and-drop tab order without touching panes or agents."""
    registry = _r.get_registry()
    try:
        await registry.reorder_workspaces(req.workspace_ids)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=422, detail=str(exc)) from exc
    await _r._announce_workspace(request, registry.session, "reordered")
    return {"ok": True, "state": registry.state()}


@router.put("/workspaces/{workspace_id}/terminal-order", summary="Reorder workspace terminals")
async def reorder_workspace_terminals(
    request: Request,
    workspace_id: str,
    req: TerminalOrderRequest,
) -> dict:
    registry = _r.get_registry()
    try:
        session = await registry.reorder_terminals(workspace_id, req.terminal_ids)
    except _r.SessionError as exc:
        status = 404 if registry.get(workspace_id) is None else 422
        raise _r.HTTPException(status_code=status, detail=str(exc)) from exc
    await _r._announce_workspace(request, session, "reordered")
    return {"ok": True, "workspace": session.to_dict(), "state": registry.state()}


@router.post("/workspaces/{workspace_id}/restore", summary="Reopen one saved workspace")
async def restore_saved_workspace(request: Request, workspace_id: str) -> dict:
    registry = _r.get_registry()
    try:
        session = await registry.restore_workspace(workspace_id)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=422, detail=str(exc)) from exc
    await _r._announce_workspace(request, session, "restored")
    return {"ok": True, "session": session.to_dict(), "state": registry.state()}


@router.get(
    "/workspaces",
    response_model=WorkspacesResponse,
    summary="Open Agentic-IDE workspaces",
)
def get_workspaces() -> WorkspacesResponse:
    """Every open workspace, in tab order, with the front one marked.

    Several can be open at once — a workspace is a folder plus its running
    coding agents, and switching between them neither stops nor restarts
    anything. This is the list the workspace bar renders; the full contents of
    the front one come from ``GET /state``.
    """
    registry = _r.get_registry()
    return _r.WorkspacesResponse(
        workspaces=[_r.WorkspaceCard(**card) for card in registry.workspaces()],
        active_id=registry.active_id,
        max_workspaces=_r.MAX_WORKSPACES,
    )


@router.put("/workspaces/active", summary="Switch to another workspace")
async def activate_workspace(request: Request, req: ActivateWorkspaceRequest) -> dict:
    """Bring one workspace to the front, or clear the front entirely.

    Nothing starts, stops or restarts: the agents in every open workspace keep
    working, and the one that comes forward reconnects its panes to the
    processes that were running all along.

    ``id: null`` means "show no workspace" — the state the UI is in while the
    wizard opens an ADDITIONAL one. It is not a close, and the workspaces stay
    in the bar.

    ``404`` when that workspace is not open (any more).
    """
    try:
        session = await _r.get_registry().activate(req.id)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    # Each workspace carries its own coding mode, so bringing a different one to
    # the front can change the answer without anyone touching the toggle.
    await _r._announce_coding_mode(request)
    await _r._announce_workspace(request, session, "activated")
    return {
        "ok": True,
        "active_id": session.id if session else None,
        "state": _r.get_registry().state(),
    }


@router.patch("/workspaces/{workspace_id}", summary="Rename a workspace")
async def rename_workspace(
    request: Request, workspace_id: str, req: RenameWorkspaceRequest
) -> dict:
    """Change only a workspace's tab label; its folder and agents keep running."""
    registry = _r.get_registry()
    try:
        session = await registry.rename(workspace_id, req.name)
    except _r.SessionError as exc:
        status = 404 if registry.get(workspace_id) is None else 409
        raise _r.HTTPException(status_code=status, detail=str(exc)) from exc
    # Other windows keep showing the old tab label until they re-fetch.
    await _r._announce_workspace(request, session, "renamed")
    return {
        "ok": True,
        "workspace": session.to_card(active=session.id == registry.active_id),
        "state": registry.state(),
    }


# Not an app action (``x-jarvis-exclude``), like /fanout below: a model that
# starts coding agents goes through workspace-orchestrate, which opens them as
# chat threads unless the person asked for the grid. Offered as an app action,
# this route let it open a grid workspace for "a new Fable 5.2 agent" instead
# (live 2026-11-12). The same holds for the two terminal routes further down.
# A search for what these routes do answers with the tool (``x-jarvis-instead``):
# with nothing to find, the model built the agent from other raw routes.
_NEW_CODING_AGENT_INSTEAD = (
    "To start a new coding agent (Claude Code, Codex, ...) call the workspace-orchestrate "
    "tool with action create: cli, model, effort, count, folder or project or workspace, "
    "and the task as prompt. Or delegate with target coding_agent. It opens as a chat "
    "thread; pass mode grid ONLY when the person asked for a terminal, a pane or the grid."
)
_NOT_AN_APP_ACTION = {"x-jarvis-exclude": True, "x-jarvis-instead": _NEW_CODING_AGENT_INSTEAD}


@router.post(
    "/session",
    summary="Open an Agentic-IDE workspace",
    openapi_extra=_NOT_AN_APP_ACTION,
)
async def start_session(request: Request, req: StartSessionRequest) -> dict:
    """Open ``folder`` as another workspace, with one terminal per request entry.

    Whatever is already open STAYS open with its agents running — this adds a
    workspace and brings it to the front. The same folder may be opened more
    than once; each workspace keeps its own panes, conversations, and tab name.

    The recent-folder history is updated here, at the user-facing open action,
    rather than inside ``Registry.start``. Internal callers (especially unit
    tests using temporary directories) therefore cannot pollute the user's real
    history with folders the user never selected.
    """
    try:
        # With a computer, the panes are created gated and set up THERE before
        # this returns; a viewer that attaches meanwhile is told "not yet".
        session = await _r.get_registry().start(
            req.folder,
            [t.model_dump() for t in req.terminals],
            project_id=req.project_id,
            name=req.name,
            computer_id=req.computer_id or None,
        )
    except _r.PlacementError as exc:
        raise _r.HTTPException(status_code=502, detail=str(exc)) from exc
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=422, detail=str(exc)) from exc

    split: dict[str, int] = {}
    for terminal in session.terminals:
        split[terminal.agent] = split.get(terminal.agent, 0) + 1
    try:
        await asyncio.to_thread(
            _r.recents.remember,
            session.folder,
            terminals=len(session.terminals),
            agents=split,
        )
    except Exception:  # noqa: BLE001 - history must never block opening a folder
        _r.log.warning("Agentic IDE recent-folder history was not updated", exc_info=True)
    # Every other window has to hear this. One of them may be showing the grid
    # of a workspace this one just replaced at the front, and a grid nobody
    # corrects is a grid whose panes attach to the wrong workspace.
    await _r._announce_workspace(request, session, "opened")
    notices = [t.notice for t in session.terminals if t.notice]
    return {
        "ok": True,
        "session": session.to_dict(),
        "message": notices[0] if notices else "",
        "state": _r.get_registry().state(),
    }


@router.delete(
    "/session",
    summary="Close the Agentic-IDE workspace",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def end_session(request: Request) -> dict:
    """Close the workspace on screen and stop every agent running in it.

    Other open workspaces are untouched; the most recently used of them takes
    the front. Use ``DELETE /workspaces/{workspace_id}`` to close a specific
    one instead of whichever is showing.
    """
    closed = await _r.get_registry().end()
    # Closing the front workspace ends its coding mode — or hands it to whichever
    # workspace takes the front, which may have a different one.
    await _r._announce_coding_mode(request)
    await _r._announce_workspace(request, _r.get_registry().session, "closed")
    return {"ok": True, "closed": closed, "state": _r.get_registry().state()}


@router.delete(
    "/workspaces/{workspace_id}",
    summary="Close one Agentic-IDE workspace",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def close_workspace(request: Request, workspace_id: str) -> dict:
    """Close the workspace with this id and stop every agent inside it.

    The only action that stops an agent on the user's behalf. Switching away
    from a workspace, reloading the page or closing the browser do NOT — an
    agent runs until its workspace is closed, which is what makes the panes
    still be there (still working) when you come back.

    ``404`` when no workspace has that id.
    """
    registry = _r.get_registry()
    if registry.get(workspace_id) is None:
        raise _r.HTTPException(status_code=404, detail="That workspace is not open.")
    await registry.end(workspace_id)
    await _r._announce_coding_mode(request)
    await _r._announce_workspace(request, registry.session, "closed")
    return {"ok": True, "closed": workspace_id, "state": registry.state()}


@router.delete(
    "/workspaces/{workspace_id}/record",
    summary="Remove one workspace from the sidebar",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def remove_workspace(request: Request, workspace_id: str) -> dict:
    """Stop the workspace's agents if it is open and forget it for good.

    Unlike ``DELETE /workspaces/{workspace_id}``, which keeps a closed,
    restorable row, this makes the row disappear. Works on open and remembered
    (closed) workspaces. The folder on disk is never touched.

    ``404`` when the id is neither open nor remembered.
    """
    registry = _r.get_registry()
    if not await registry.remove_workspace(workspace_id):
        raise _r.HTTPException(status_code=404, detail="That workspace no longer exists.")
    await _r._announce_coding_mode(request)
    await _r._announce_workspace(request, registry.session, "closed")
    return {"ok": True, "removed": workspace_id, "state": registry.state()}


async def _installed_agents() -> set[str]:
    """Coding CLIs this machine can actually launch, right now.

    The same two-step check ``GET /agents`` makes: detected AND resolvable the
    way the terminal will resolve it, because a GUI process starts with a
    minimal PATH and "installed" is not the same question as "launchable from
    here". A probe that fails answers "none installed" rather than raising —
    an offer screen must never 500.
    """
    try:
        from dodaios.workspace.agents import detect_agents

        return {
            info.name
            for info in await detect_agents()
            if info.installed and _r.agent_argv(info.name) is not None
        }
    except Exception:  # noqa: BLE001 - the offer is more useful than an error
        _r.log.warning("Agentic IDE: could not detect coding agents", exc_info=True)
        return set()


@router.get(
    "/resume",
    response_model=ResumeOffer,
    summary="The last Agentic-IDE workspace, offered back",
)
async def get_resume_offer() -> ResumeOffer:
    """What reopening the last workspace would bring back.

    Answered against the machine as it is NOW, not as it was when the workspace
    was saved: the folder may have been deleted, a coding CLI uninstalled, a
    pane may never have been given a prompt. Each pane therefore reports two
    different things — whether it can be opened at all, and whether its
    conversation comes back with it. Both belong on screen before the user
    clicks, because the alternative is finding out by asking a resumed agent a
    follow-up question and getting a blank stare.

    ``available: false`` is a normal answer, not an error: a fresh install has
    nothing to resume.
    """
    snapshot = await asyncio.to_thread(_r.resume_store.load)
    installed = await _r._installed_agents()
    return _r.ResumeOffer(**_r.resume_store.offer(snapshot, installed=installed))


@router.post("/resume", summary="Reopen the last Agentic-IDE workspace")
async def resume_workspace(request: Request) -> dict:
    """Reopen everything that was open: same panes, same places, same coding CLIs.

    Every workspace in the restore point, not just whichever was on screen —
    somebody who had four folders open had four. Wherever the coding CLI supports
    it, each pane also continues the conversation it was having.

    No agent is started here. The panes connect the way they always do, and that
    connection is what continues them, so a resumed workspace takes exactly the
    same path as a freshly opened one — and restoring five workspaces launches
    nothing until their panes are looked at.

    ``409`` when there is nothing to resume, ``422`` when nothing could be
    reopened at all. A workspace that individually could not come back (for
    example, its folder was deleted) does not fail the request: it is reported
    in ``skipped`` so the caller can say which ones are missing.
    """
    registry = _r.get_registry()
    snapshot = await asyncio.to_thread(_r.resume_store.load)
    if snapshot is None:
        raise _r.HTTPException(status_code=409, detail="There is no previous workspace to reopen.")
    try:
        result = await registry.restore(snapshot)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=422, detail=str(exc)) from exc

    for session in result.sessions:
        split: dict[str, int] = {}
        for terminal in session.terminals:
            split[terminal.agent] = split.get(terminal.agent, 0) + 1
        try:
            await asyncio.to_thread(
                _r.recents.remember,
                session.folder,
                terminals=len(session.terminals),
                agents=split,
            )
        except Exception:  # noqa: BLE001 - history must never block reopening
            _r.log.warning("Agentic IDE recent-folder history was not updated", exc_info=True)

    # Counted by asking the coding CLI's history, not by counting handles a pane
    # happens to hold: a pane that was opened and never used holds an id that
    # points at nothing, and reporting it as continued would be the same lie the
    # offer screen exists to prevent. One thread hop for the whole list, since
    # each check is a filename lookup.
    def _count_conversations(panes: list[tuple[str, object, object]]) -> int:
        # The history to ask is the PANE's account, not the machine default:
        # each subscription keeps its conversations in its own directory.
        return sum(1 for agent, handle, home in panes if _r.has_conversation(agent, handle, home))

    resumable = await asyncio.to_thread(
        _count_conversations,
        [
            (t.agent, t.resume, _r.account_home(t.agent, t.account))
            for session in result.sessions
            for t in session.terminals
        ],
    )
    total_panes = result.terminal_count
    # A restore is the transition most likely to happen while nobody is looking
    # — it is what follows an app restart — so it is also the one a client is
    # most likely to miss. Reopened workspaces carry NEW ids, which means a view
    # that keeps the old ones has panes addressing workspaces that no longer
    # exist; saying so here is what turns that into a re-fetch.
    await _r._announce_workspace(request, registry.session, "restored")
    return {
        "ok": True,
        "state": registry.state(),
        "workspace_count": len(result.sessions),
        "terminal_count": total_panes,
        # The honest part: the rest of the panes reopen empty, and a caller that
        # reports "everything is back" without checking this is lying.
        "resumable_count": resumable,
        "started_fresh": total_panes - resumable,
        # Workspaces that could not come back, with the reason for each.
        "skipped": [{"folder": folder, "detail": detail} for folder, detail in result.skipped],
    }


@router.get(
    "/notifications",
    response_model=PaneNotificationsResponse,
    summary="Terminals that finished, asked something, or stopped",
)
def get_notifications() -> PaneNotificationsResponse:
    """What the bell in the Agentic-IDE header is showing.

    Newest first, across EVERY open workspace — a pane in a background tab is
    exactly the one whose finishing nobody would otherwise notice. Each entry
    names its workspace and its call-sign, which is what the client's "jump to
    pane" needs to switch tabs before it scrolls.

    A ``completed`` entry means the pane stopped drawing the interrupt hint its
    CLI draws while it is busy. That is a claim about the terminal, not about
    the work: nothing here reads the agent's output to decide whether the job
    went well.

    Entries live in memory and go with the workspace they belong to. A restart
    empties the list on purpose — the panes it pointed at are gone.
    """
    return _r.PaneNotificationsResponse(**_r.notifications.state())


@router.post(
    "/notifications/read",
    response_model=NotificationsChangedResponse,
    summary="Mark terminal notifications as read",
)
def read_notifications(req: ReadNotificationsRequest) -> NotificationsChangedResponse:
    """Clear the unread count, for the given entries or for all of them.

    The entries stay in the list — this only stops the bell from counting them.
    ``changed`` is how many were actually unread, so "there was nothing to do"
    is distinguishable from "four were cleared".
    """
    center = _r.notifications.center()
    changed = center.mark_read(req.ids or None)
    return _r.NotificationsChangedResponse(changed=changed, unread=center.unread)


@router.delete(
    "/notifications",
    response_model=NotificationsChangedResponse,
    summary="Discard every terminal notification",
)
def clear_notifications() -> NotificationsChangedResponse:
    """Throw the whole list away.

    Nothing about a pane changes: an entry is a note that something happened,
    and discarding it stops the note being shown. Every agent it came from
    keeps running exactly as it was.
    """
    center = _r.notifications.center()
    dropped = center.clear()
    return _r.NotificationsChangedResponse(changed=dropped, unread=center.unread)


@router.delete(
    "/notifications/{notification_id}",
    response_model=NotificationsChangedResponse,
    summary="Discard one terminal notification",
)
def clear_notification(notification_id: str) -> NotificationsChangedResponse:
    """Throw one entry away. An id that is not in the list is a quiet no-op.

    Not a 404: the entry may have gone with its workspace between the client
    reading the list and pressing the button, and the outcome the caller wanted
    — that entry is not there — is the one they got.
    """
    center = _r.notifications.center()
    dropped = center.clear([notification_id])
    return _r.NotificationsChangedResponse(changed=dropped, unread=center.unread)
