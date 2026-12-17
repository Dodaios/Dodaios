"""Terminals, layout, accounts, presets and the mode of the Agentic IDE."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import (
    ActiveAccountRequest,
    AddTerminalRequest,
    AddTerminalsRequest,
    ArchiveTerminalRequest,
    AutoSwitchRequest,
    CloseTerminalsRequest,
    ForkTerminalRequest,
    LaunchPresetsRequest,
    LayoutWeightsRequest,
    ModelFallbackRequest,
    ModeRequest,
    MoveTerminalRequest,
    PlaceRequest,
    ProviderFailoverRequest,
    RefoldRequest,
    RenameTerminalRequest,
    SurfaceContextRequest,
    SwitchSeatRequest,
    TerminalTextSizeRequest,
    TransferTerminalRequest,
)
from dodaios.ui.web.agentic_ide_routes.workspaces import _NOT_AN_APP_ACTION

router = APIRouter()


@router.post(
    "/terminals/close-batch",
    summary="Close several terminals",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def close_terminals(request: Request, req: CloseTerminalsRequest) -> dict:
    """Stop selected coding agents in one locked batch and return canonical state."""
    registry = _r.get_registry()
    session = registry.session
    try:
        closed, failed = await registry.close_terminals(req.names)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    # Voice and the CLI land here too: without the event, every OTHER client
    # keeps rendering panes whose agents are already gone (the same contract as
    # DELETE /terminals/agent/{agent} below).
    bus = getattr(request.app.state, "bus", None)
    if bus is not None and closed and session is not None:
        try:
            await bus.publish(
                _r.terminals_closed_event(session, closed, source_layer="agentic_ide_routes")
            )
        except Exception as exc:  # noqa: BLE001 - the panes are already closed
            _r.log.debug("AgenticIdeTerminalsClosed publish failed: %s", exc)
    return {
        "ok": not failed,
        "closed": [term.name for term in closed],
        "failed": failed,
        "state": registry.state(),
    }


@router.delete(
    "/resume",
    summary="Forget the last Agentic-IDE workspace",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def forget_resume_offer() -> dict:
    """Discard the restore point, so the IDE opens to a clean wizard.

    Nothing on disk is touched and no agent is stopped — this only throws away
    the note saying which workspace could be reopened. It cannot be undone: the
    call-signs, the grid positions and the links to each pane's conversation are
    gone with it.
    """
    removed = await asyncio.to_thread(_r.resume_store.clear)
    return {"ok": True, "removed": removed}


@router.put("/mode", summary="Toggle focused coding mode")
async def set_mode(request: Request, req: ModeRequest) -> dict:
    """Turn the focused coding mode on or off.

    While on, the assistant answers inside the open workspace — it knows the folder,
    the codebase, and what each named terminal is doing. Turning it off returns
    the assistant to its normal, whole-machine behaviour; the terminals keep
    running either way.

    The switch is announced on the bus because coding mode is NOT local to this
    view: it changes how the assistant answers on every screen, so the app-wide
    indicator has to hear about a switch made anywhere — including one made by
    voice or by the CLI while the user is looking at a different section.
    """
    registry = _r.get_registry()
    try:
        enabled = registry.set_focus_mode(req.enabled)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc

    bus = getattr(request.app.state, "bus", None)
    if bus is not None:
        try:
            await bus.publish(
                _r.coding_mode_event(registry.session, source_layer="agentic_ide_routes")
            )
        except Exception as exc:  # noqa: BLE001 - the mode is set either way
            _r.log.debug("AgenticIdeCodingModeChanged publish failed: %s", exc)

    return {"ok": True, "focus_mode": enabled}


@router.put("/surface-context", summary="Report the visible Agentic-IDE terminal")
async def set_surface_context(req: SurfaceContextRequest) -> dict:
    """Keep deictic voice/chat references aligned with the visible pane.

    The state is ephemeral and active-workspace scoped. Grid view clears it,
    because several terminals are visible there and guessing one would be less
    honest than asking for a call-sign.

    Two ways in, one meaning: `view` is the contract, `chat_view` is what an
    older bundle sends. A body carrying neither reports the grid, which is the
    view that promises the least — see `workspace_view.VIEW_DEFAULT`.
    """
    view = req.view if req.view is not None else _r.view_from_legacy_chat_flag(req.chat_view)
    registry = _r.get_registry()
    accepted = registry.set_surface_context(
        workspace_id=req.workspace_id,
        view=view,
        on_screen=req.on_screen,
        terminal=req.terminal,
        prompt_target=req.prompt_target,
    )
    if accepted and registry.take_focus_dirty():
        # The selected pane is part of what a reopened app restores (RUB-102).
        await registry.persist_resume_activity()
    return {"ok": True, "accepted": accepted}


@router.get("/ui-preferences", summary="Remembered workspace display preferences")
async def get_ui_preferences() -> dict:
    """How the workspace should look, as this machine last left it.

    Today that is one thing: the size of the terminal text. It is answered by
    the backend rather than read from the page's own storage because the desktop
    window is an embedded WebView that starts each run with an empty one — a
    preference kept only in the browser is forgotten on every restart.

    ``stored`` says whether a size was ever chosen here. A client that still
    holds an older, browser-only choice uses it to hand that choice over instead
    of letting the default overwrite it.
    """
    from dodaios.agentic_ide import ui_prefs

    return {
        "ok": True,
        "terminal_font_size": await asyncio.to_thread(ui_prefs.terminal_font_size),
        "stored": await asyncio.to_thread(ui_prefs.has_terminal_font_size),
        "min": ui_prefs.FONT_MIN,
        "max": ui_prefs.FONT_MAX,
        "default": ui_prefs.FONT_DEFAULT,
    }


@router.put("/ui-preferences", summary="Remember a workspace display preference")
async def set_ui_preferences(req: TerminalTextSizeRequest) -> dict:
    """Remember the terminal text size until it is changed again.

    Survives closing the workspace, closing the app and restarting the machine,
    and applies to every terminal in every workspace — one person reads at one
    size. Open panes are re-rendered by the UI immediately; nothing is restarted
    and no agent is interrupted by the change.
    """
    from dodaios.agentic_ide import ui_prefs

    size = await asyncio.to_thread(ui_prefs.set_terminal_font_size, req.terminal_font_size)
    return {
        "ok": True,
        "terminal_font_size": size,
        "stored": True,
        "min": ui_prefs.FONT_MIN,
        "max": ui_prefs.FONT_MAX,
        "default": ui_prefs.FONT_DEFAULT,
    }


@router.get("/launch-presets", summary="Saved workspace lineups")
async def get_launch_presets() -> dict:
    """The saved lineups offered in the New-workspace dialog.

    ``stored`` is false until presets were saved once; the dialog uses it to
    offer starter presets on a first run only.
    """
    from dodaios.agentic_ide import launch_presets

    return {
        "ok": True,
        "presets": await asyncio.to_thread(launch_presets.list_presets),
        "stored": await asyncio.to_thread(launch_presets.stored),
    }


@router.put("/launch-presets", summary="Replace the saved workspace lineups")
async def set_launch_presets(req: LaunchPresetsRequest) -> dict:
    """Store the full preset list (create, rename, reorder and delete in one call)."""
    from dodaios.agentic_ide import launch_presets

    saved = await asyncio.to_thread(
        launch_presets.save_presets, [preset.model_dump() for preset in req.presets]
    )
    return {"ok": True, "presets": saved, "stored": True}


@router.get("/accounts", summary="Which subscription new terminals use")
async def get_accounts() -> dict:
    """The active subscription of every coding CLI, with its display name.

    The workspace's own view of the account switcher: which plan the next
    terminal will spend, and how many are registered — enough for a surface to
    stay quiet for everyone holding a single login. The full list, its sign-in
    state and the CRUD around it live under ``/api/agent-accounts``.
    """
    registry = _r.get_registry()
    return {"ok": True, "accounts": await asyncio.to_thread(registry.active_accounts)}


@router.put("/accounts/active", summary="Switch which subscription new terminals use")
async def set_active_account(req: ActiveAccountRequest) -> dict:
    """Point new terminals of one coding CLI at another subscription.

    Running panes are deliberately untouched: each carries the account it was
    opened with, so this can never move an agent mid-conversation onto a plan
    whose history does not contain that conversation. The choice also becomes
    the machine's stored default, so it survives a restart.
    """
    registry = _r.get_registry()
    try:
        account = await registry.set_active_account(req.agent, req.account_id)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    display = _r.AGENT_DISPLAY.get(req.agent, req.agent)
    return {
        "ok": True,
        "agent": req.agent,
        "active_account": account.id,
        "active_label": account.label,
        "message": f"New {display} terminals will use {account.label}.",
        "state": registry.state(),
    }


@router.post(
    "/accounts/switch",
    summary="Switch a coding CLI and its running agents to another subscription",
)
async def switch_seat(req: SwitchSeatRequest) -> dict:
    """Make one subscription the active seat AND move the running agents onto it.

    Every pane of that CLI follows: an idle agent is restarted on the new seat
    at once and continues its own conversation (the conversation is carried
    into the new seat's history); an agent in the middle of a turn moves the
    moment the turn ends. Panes already signed in as the same login stay put.
    New panes, chat threads and agents start on the new seat from now on.
    """
    from dodaios import agent_accounts
    from dodaios.agentic_ide import seat_switch

    if req.agent not in agent_accounts.platforms():
        raise _r.HTTPException(
            status_code=422, detail=f"{req.agent} has no switchable subscriptions."
        )
    registry = _r.get_registry()
    try:
        event = await seat_switch.switch_seat(registry, req.agent, req.account_id)
    except agent_accounts.AccountError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    seat_switch.start(registry)
    display = _r.AGENT_DISPLAY.get(req.agent, req.agent)
    parts = [f"{display} now runs on {event.to_label}."]
    if event.moved:
        parts.append(f"{event.moved} agent(s) moved with their conversations.")
    if event.queued:
        parts.append(f"{event.queued} working agent(s) follow when their turn ends.")
    return {
        "ok": True,
        "agent": req.agent,
        "active_account": event.to_account,
        "active_label": event.to_label,
        "moved": event.moved,
        "queued": event.queued,
        "message": " ".join(parts),
    }


@router.get("/accounts/auto-switch", summary="Automatic subscription switching")
async def get_auto_switch() -> dict:
    """Whether work moves to the next subscription on its own, and what happened.

    ``at_percent`` is the spent share at which a seat's work moves on;
    ``exhausted`` lists seats out of rotation until they refill; ``events``
    the most recent switches, newest first.
    """
    from dodaios.agentic_ide import seat_switch

    return {"ok": True, **await asyncio.to_thread(seat_switch.status)}


@router.put("/accounts/auto-switch", summary="Change automatic subscription switching")
async def set_auto_switch(req: AutoSwitchRequest) -> dict:
    """Turn automatic switching on or off, or move its threshold."""
    from dodaios import agent_accounts
    from dodaios.agentic_ide import seat_switch

    await asyncio.to_thread(
        lambda: agent_accounts.set_auto_switch(enabled=req.enabled, at_percent=req.at_percent)
    )
    return {"ok": True, **await asyncio.to_thread(seat_switch.status)}


def _model_fallback_status() -> dict:
    from dodaios.agent_chat import model_fallback

    return {
        "ok": True,
        "enabled": model_fallback.enabled(),
        "chains": model_fallback.effective_chains(),
    }


@router.get("/accounts/model-fallback", summary="Automatic model fallback for coding threads")
async def get_model_fallback() -> dict:
    """Whether a thread whose model hits its limit continues on the next model.

    ``chains`` is each CLI's fallback order as it applies now, most preferred
    first (``[agentic_ide] model_fallback_chains`` over the built-in ones).
    """
    return await asyncio.to_thread(_r._model_fallback_status)


@router.put("/accounts/model-fallback", summary="Turn automatic model fallback on or off")
async def set_model_fallback(req: ModelFallbackRequest) -> dict:
    """Saved in ``[agentic_ide] model_fallback``; the next limited turn reads it."""
    from dodaios.core import config_writer

    await asyncio.to_thread(config_writer.set_agentic_ide_flag, "model_fallback", req.enabled)
    return await asyncio.to_thread(_r._model_fallback_status)


def _provider_failover_status() -> dict:
    from dodaios.agent_chat import provider_failover

    return {"ok": True, **provider_failover.status()}


@router.get(
    "/accounts/provider-failover",
    summary="Automatic cross-provider failover for coding threads",
)
async def get_provider_failover() -> dict:
    """Per-provider thresholds, routing preview, and recent cross-provider failovers."""
    return await asyncio.to_thread(_r._provider_failover_status)


@router.put(
    "/accounts/provider-failover",
    summary="Update automatic cross-provider failover settings",
)
async def set_provider_failover(req: ProviderFailoverRequest) -> dict:
    """Persist ``[agentic_ide] provider_failover*`` settings and return updated state."""
    from dodaios.core import provider_failover_config

    if req.return_policy is not None and req.return_policy not in {"stay", "return_on_reset"}:
        raise _r.HTTPException(
            status_code=422,
            detail="return_policy must be 'stay' or 'return_on_reset'.",
        )
    await asyncio.to_thread(
        lambda: provider_failover_config.set_agentic_ide_provider_failover(
            enabled=req.enabled,
            order=req.order,
            thresholds=req.thresholds,
            weekly_thresholds=req.weekly_thresholds,
            return_policy=req.return_policy,
            wait_if_reset_under_s=req.wait_if_reset_under_s,
        )
    )
    return await asyncio.to_thread(_r._provider_failover_status)


@router.post(
    "/terminals",
    summary="Open one more terminal",
    openapi_extra=_NOT_AN_APP_ACTION,  # see /session
)
async def add_terminal(req: AddTerminalRequest) -> dict:
    """Add a terminal to the running workspace, beside or below another one.

    ``direction="right"`` opens a new column beside ``anchor``; ``"down"``
    splits the anchor's own column and stacks the new pane underneath it,
    leaving every other column untouched. The agent defaults to the anchor's,
    since splitting a pane usually means "another one of these" — pass ``agent``
    to run a different coding CLI in the new pane.
    """
    try:
        term = await _r.get_registry().add_terminal(
            workspace_id=req.workspace_id,
            agent=req.agent,
            name=req.name,
            anchor=req.anchor,
            direction=req.direction,
            account=req.account,
            model=req.model,
            effort=req.effort,
            permission_mode=req.permission_mode,
            # Absent means "where its neighbours run"; an explicit null means
            # this machine — the two must not collapse into one default.
            computer_id=(
                req.computer_id if "computer_id" in req.model_fields_set else _r.INHERIT_PLACEMENT
            ),
        )
    except _r.PlacementError as exc:
        raise _r.HTTPException(status_code=502, detail=str(exc)) from exc
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "ok": True,
        "terminal": term.to_dict(),
        "message": term.notice,
        "state": _r.get_registry().state(),
    }


@router.get("/terminals/{name}/fork", summary="What a fork of a terminal would be called")
async def fork_suggestion(name: str, workspace_id: str | None = None) -> dict:
    """The worktree name the fork dialog pre-fills, and whether a fork can copy the chat.

    ``in_repo`` is false outside a git checkout — the dialog then offers only
    the chat fork. ``can_fork`` is false for a CLI without a fork of its own,
    whose "fork" is a fresh chat of the same CLI.
    """
    try:
        suggestion = await asyncio.to_thread(_r.get_registry().fork_suggestion, name, workspace_id)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **suggestion}


@router.post(
    "/terminals/{name}/place",
    summary="Run a terminal on a connected computer, or bring it back",
)
async def place_terminal(request: Request, name: str, req: PlaceRequest) -> dict:
    """Move one pane's agent to a computer (a VPS, a local VM) or back here.

    The folder travels with its uncommitted edits, the conversation is carried
    so the agent continues, and on the computer the agent runs inside tmux,
    so it keeps working while this app is closed. ``computer_id: null`` brings
    it back; the server's work returns (never overwriting local changes).
    """
    registry = _r.get_registry()
    try:
        result = await registry.place_terminal(
            name, workspace_id=req.workspace_id, computer_id=req.computer_id
        )
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    session = registry.get(req.workspace_id) if req.workspace_id else None
    if session is not None:
        await _r._announce_workspace(request, session, "updated")
    return {"ok": True, **result, "state": registry.state()}


class OffloadOnQuitRequest(BaseModel):
    computer_id: str | None = Field(
        default=None, description="Computer to move running panes to on quit; null turns it off."
    )


@router.get("/offload-on-quit", summary="Where running panes move when the app quits")
def get_offload_on_quit() -> dict:
    from dodaios.agentic_ide import offload_on_quit

    return {"computer_id": offload_on_quit.target()}


@router.put("/offload-on-quit", summary="Move running panes to a computer when the app quits")
def put_offload_on_quit(req: OffloadOnQuitRequest) -> dict:
    """Opt in (a computer id) or out (null) of keeping agents working after quit."""
    from dodaios.agentic_ide import offload_on_quit
    from dodaios.computers.service import ComputerError, get_service

    if req.computer_id:
        try:
            chosen = get_service().get(req.computer_id)
        except ComputerError as exc:
            raise _r.HTTPException(status_code=404, detail=exc.message) from exc
        if not chosen.enabled:
            raise _r.HTTPException(
                status_code=409, detail="This computer is switched off. Switch it on first."
            )
    offload_on_quit.set_target(req.computer_id)
    return {"computer_id": offload_on_quit.target()}


@router.post(
    "/workspaces/{workspace_id}/place",
    summary="Run a whole workspace on a connected computer, or bring it back",
)
async def place_workspace(request: Request, workspace_id: str, req: PlaceRequest) -> dict:
    """Every pane of the workspace, moved in one go (one folder transfer)."""
    registry = _r.get_registry()
    try:
        result = await registry.place_workspace(workspace_id, computer_id=req.computer_id)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    session = registry.get(workspace_id)
    if session is not None:
        await _r._announce_workspace(request, session, "updated")
    return {"ok": True, **result, "state": registry.state()}


@router.post("/terminals/{name}/fork", summary="Fork a terminal's chat into a new terminal")
async def fork_terminal(name: str, req: ForkTerminalRequest) -> dict:
    """Open a new pane that continues a copy of this pane's conversation.

    Same CLI, account, model, effort and permission stance, opened beside the
    original. With ``worktree`` the copy runs in a new git worktree on branch
    ``name``, so both agents can edit files without colliding.
    """
    try:
        term = await _r.get_registry().fork_terminal(
            name,
            workspace_id=req.workspace_id,
            worktree=req.worktree,
            name=req.name,
            direction=req.direction,
        )
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "terminal": term.to_dict(), "state": _r.get_registry().state()}


@router.post(
    "/terminals/batch",
    summary="Open several terminals at once",
    openapi_extra=_NOT_AN_APP_ACTION,  # see /session
)
async def add_terminals(request: Request, req: AddTerminalsRequest) -> dict:
    """Open ``count`` more terminals in the running workspace.

    The batch behind a spoken "open five more Claude Code terminals", and the
    same call the CLI makes. Oversized requests are rejected before creating a
    pane. A concurrent addition or unavailable agent can still stop a batch,
    which the response reports as a partial result.

    ``capped`` is true when fewer panes were opened than asked for. A client MUST
    surface that: five requested with three opened is not a plain success.
    """
    registry = _r.get_registry()
    selected_id = req.workspace_id or registry.active_id
    try:
        created, capped = await registry.add_terminals(
            req.count,
            agent=req.agent,
            account=req.account,
            workspace_id=selected_id,
        )
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc

    # Tell every connected client, so a workspace view that is already open shows
    # the new panes instead of a stale grid. Best-effort: the panes exist whether
    # or not a bus is attached (it is not, in tests).
    session = registry.get(selected_id) if selected_id else None
    bus = getattr(request.app.state, "bus", None)
    if session is not None and bus is not None and created:
        try:
            await bus.publish(
                _r.terminals_added_event(session, created, source_layer="agentic_ide_routes")
            )
        except Exception as exc:  # noqa: BLE001 - notification is not the work
            _r.log.debug("AgenticIdeTerminalsAdded publish failed: %s", exc)

    return {
        "ok": True,
        "requested": req.count,
        "capped": capped,
        "terminals": [t.to_dict() for t in created],
        "state": registry.state(),
    }


@router.post("/terminals/refold", summary="Re-fold the workspace into columns of a given depth")
async def refold_workspace(req: RefoldRequest) -> dict:
    """Re-deal every pane into columns ``depth`` deep, keeping their order.

    The workspace is always exactly one screenful, so a pane can only be given
    room taken from somewhere else. When a row holds so many panes that each is
    narrower than the terminal it draws, the agents' output is clipped at the
    tile edge — and the only room left to spend is height. Folding the row in
    two halves the column count and so doubles every pane's width, at the text
    size the user chose rather than a smaller one.

    Nothing is started, stopped, resized or remounted: only the two numbers
    saying where each pane is drawn change, exactly as for a move. Re-folding to
    the depth the workspace already has succeeds and changes nothing.
    """
    try:
        session = await _r.get_registry().refold(req.depth)
    except _r.SessionError as exc:
        message = str(exc)
        # A depth this grid cannot express is the caller's arithmetic; a
        # workspace that is not open is a conflict nothing here can fix.
        status = 409 if "No Agentic-IDE session" in message else 422
        raise _r.HTTPException(status_code=status, detail=message) from exc
    return {
        "ok": True,
        "depth": req.depth,
        "terminals": [t.to_dict() for t in session.terminals],
        "state": _r.get_registry().state(),
    }


@router.post("/terminals/{name}/move", summary="Move a terminal to another place in the grid")
async def move_terminal(name: str, req: MoveTerminalRequest) -> dict:
    """Rearrange the workspace: put the pane ``name`` at ``target``'s place.

    Nothing is started or stopped — this only changes where a running pane is
    drawn, which is what makes rearranging safe on a grid full of working
    agents. ``position="swap"`` exchanges the two panes and leaves the
    workspace's shape untouched; the four sides put the moved pane on that
    side OF THE TARGET, carving the target's own rectangle in half — the same
    local meaning the split buttons have.

    Dropping a pane onto itself succeeds and changes nothing.
    """
    try:
        term = await _r.get_registry().move_terminal(name, target=req.target, position=req.position)
    except _r.SessionError as exc:
        # Three different fixes on the caller's side, so three different codes:
        # a position this grid cannot express is a bad request, a workspace that
        # is not open is a conflict, and everything left is an unknown call-sign.
        message = str(exc)
        if "Position must be" in message:
            status = 422
        elif "No Agentic-IDE session" in message:
            status = 409
        else:
            status = 404
        raise _r.HTTPException(status_code=status, detail=message) from exc
    return {
        "ok": True,
        "moved": term.name,
        "target": req.target,
        "position": req.position,
        "terminal": term.to_dict(),
        "state": _r.get_registry().state(),
    }


@router.get(
    "/workspaces/{workspace_id}/layout",
    summary="Where every pane of one open workspace sits",
)
def get_workspace_layout(workspace_id: str) -> dict:
    """The split tree and the panes of ``workspace_id``, without anything else.

    ``/state`` draws only the workspace on screen. Placing a pane INTO another
    tab needs that tab's shape, and its full state (transcripts, recaps,
    prompt statistics per pane) is the wrong price for a small map.
    """
    session = _r.get_registry().get(workspace_id)
    if session is None:
        raise _r.HTTPException(status_code=404, detail="That workspace is not open.")
    return {
        "id": session.id,
        "name": session.name,
        "layout": _r.layout_tree.to_dict(session.layout) if session.layout else None,
        "terminals": [
            {
                "key": t.key,
                "name": t.name,
                "agent": t.agent,
                "display_name": t.display_name,
                "history_id": t.history_id,
                # What the pane's header shows, from memory — never a
                # scrollback walk, so a map of a dozen panes stays cheap.
                "title": _r.recap_engine.known_headline(t),
            }
            for t in session.terminals
        ],
    }


@router.post(
    "/terminals/{name}/transfer",
    summary="Move a terminal into another open workspace",
)
async def transfer_terminal(request: Request, name: str, req: TransferTerminalRequest) -> dict:
    """Move pane ``name`` out of its workspace into ``target_workspace_id``.

    The agent keeps running — same process, same conversation, same folder —
    and only changes which tab it is listed and drawn in. Its call-sign may
    change when the target tab already has a pane by that name; the answer
    says which name it carries now. Moving a pane into the tab it is already
    in succeeds and changes nothing.
    """
    registry = _r.get_registry()
    try:
        source, target, term = await registry.transfer_terminal(
            name,
            workspace_id=req.workspace_id,
            target_workspace_id=req.target_workspace_id,
            anchor=req.anchor,
            side=req.side,
        )
    except _r.SessionError as exc:
        # A pane or workspace that is not there is not found; a full or busy
        # target is a conflict the caller can resolve and retry.
        message = str(exc)
        status = 404 if message.startswith("No terminal called") else 409
        raise _r.HTTPException(status_code=status, detail=message) from exc
    if source.id != target.id:
        await _r._announce_workspace(request, source, "updated")
        await _r._announce_workspace(request, target, "updated")
    return {
        "ok": True,
        "terminal": term.to_dict(),
        "source_workspace_id": source.id,
        "target_workspace_id": target.id,
        "state": registry.state(),
    }


@router.post("/layout/weights", summary="Apply dragged pane sizes to the workspace")
async def set_layout_weights(req: LayoutWeightsRequest) -> dict:
    """Persist the pane sizes a seam drag produced.

    The client sends back the whole tree it was looking at; the server adopts
    the WEIGHTS when the shape still matches its own and quietly declines when
    the workspace was reshaped mid-drag (a voice-opened pane, another client)
    — the returned state carries the authoritative tree either way, so the
    caller redraws from the answer rather than guessing.
    """
    try:
        await _r.get_registry().set_layout_weights(req.layout)
    except _r.SessionError as exc:
        message = str(exc)
        status = 409 if "No Agentic-IDE session" in message else 422
        raise _r.HTTPException(status_code=status, detail=message) from exc
    return {"ok": True, "state": _r.get_registry().state()}


@router.delete(
    "/terminals/agent/{agent}",
    summary="Close every terminal of one coding agent",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def close_terminals_by_agent(request: Request, agent: str) -> dict:
    """Stop every pane running one thing — a coding CLI, or the plain terminal."""
    chosen = agent.casefold().strip()
    if chosen not in _r.AGENT_DISPLAY:
        known = ", ".join(f"'{name}'" for name in _r.AGENT_DISPLAY)
        raise _r.HTTPException(status_code=422, detail=f"Agent must be one of {known}.")
    registry = _r.get_registry()
    session = registry.session
    if session is None:
        raise _r.HTTPException(status_code=409, detail="No Agentic-IDE session is running.")
    closed = await _r.close_agent_terminals(registry, chosen)
    bus = getattr(request.app.state, "bus", None)
    if bus is not None and closed:
        try:
            await bus.publish(
                _r.terminals_closed_event(
                    session,
                    closed,
                    source_layer="agentic_ide_routes",
                )
            )
        except Exception as exc:  # noqa: BLE001 - the panes are already closed
            _r.log.debug("AgenticIdeTerminalsClosed publish failed: %s", exc)
    return {
        "ok": True,
        "agent": chosen,
        "closed": [term.name for term in closed],
        "state": registry.state(),
    }


@router.post(
    "/terminals/{name}/archive",
    summary="Hide or restore a chat in the session list",
)
async def archive_terminal(name: str, req: ArchiveTerminalRequest) -> dict:
    """Hide a pane from the chat-mode session list, or put it back.

    The pane keeps running — archive is a list filter, not a close. The grid
    still draws it. Closing the terminal is a separate, destructive action.
    """
    try:
        session, term = await _r.get_registry().set_terminal_archived(
            name, req.archived, workspace_id=req.workspace_id
        )
    except _r.SessionError as exc:
        message = str(exc)
        if message.startswith("No terminal called"):
            status = 404
        elif "not open" in message:
            status = 404
        else:
            status = 409
        raise _r.HTTPException(status_code=status, detail=message) from exc
    return {
        "ok": True,
        "archived": term.archived,
        "name": term.name,
        "workspace_id": session.id,
        "terminal": term.to_dict(),
    }


@router.patch("/terminals/{terminal}", summary="Rename one terminal")
async def rename_terminal(request: Request, terminal: str, req: RenameTerminalRequest) -> dict:
    """Give the pane ``terminal`` another call-sign.

    Nothing is started, stopped or restarted: the agent in the pane keeps
    working and keeps its conversation. Only the name it is addressed by
    changes — on screen, in a spoken instruction, and in every route that takes
    a ``{name}``.

    ``404`` when no pane answers to ``name``, ``409`` when another pane in the
    same workspace already carries the new one.
    """
    try:
        session, term = await _r.get_registry().rename_terminal(terminal, req.name)
    except _r.SessionError as exc:
        message = str(exc)
        if "already called" in message:
            status = 409
        elif message.startswith("No terminal called"):
            status = 404
        else:
            status = 422
        raise _r.HTTPException(status_code=status, detail=message) from exc
    # A rename made by voice or the CLI is invisible to every open view until
    # it re-fetches — and a pane the UI addresses by its OLD call-sign routes
    # prompts to a name the registry no longer answers to. Same trigger-only
    # contract as the open/close announcements.
    await _r._announce_workspace(request, session, "renamed")
    return {
        "ok": True,
        "renamed": term.name,
        "previous": terminal,
        "terminal": term.to_dict(),
        "workspace_id": session.id,
        "state": _r.get_registry().state(),
    }


@router.delete(
    "/terminals/{name}",
    summary="Close one terminal",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def close_terminal(request: Request, name: str, workspace_id: str | None = None) -> dict:
    """Stop the agent in the terminal called ``name`` and remove its pane.

    ``workspace_id`` pins the search to one tab. The session list shows every
    open workspace, and each of them has a T1 — without the id, closing T1
    from a background tab would stop the front workspace's T1 instead.
    """
    registry = _r.get_registry()
    session = registry.get(workspace_id) if workspace_id is not None else registry.session
    try:
        term = await registry.close_terminal(name, workspace_id=workspace_id)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    bus = getattr(request.app.state, "bus", None)
    if bus is not None and session is not None:
        try:
            await bus.publish(
                _r.terminals_closed_event(session, [term], source_layer="agentic_ide_routes")
            )
        except Exception as exc:  # noqa: BLE001 - the pane is already closed
            _r.log.debug("AgenticIdeTerminalsClosed publish failed: %s", exc)
    return {"ok": True, "closed": term.name, "state": registry.state()}
