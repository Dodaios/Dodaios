"""One session: fork, read, patch, delete, post a message, side questions."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
)

from dodaios.agent_chat.archived_speech import mark_archived_speech
from dodaios.agent_chat.catalog import offers
from dodaios.agent_chat.effort import normalize_effort
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.media import has_preview_image, restore_preview_images
from dodaios.agent_chat.permissions import (
    PLAN_MODES,
    allows_more,
    ladder_key,
    normalize_permission,
    permission_ids,
    permission_modes,
    society_mode_supported,
)
from dodaios.agent_chat.service import (
    NoSuchSession,
    SessionBusy,
    access_raised,
    by_the_person,
    mode_ladder,
    no_more_than_own,
    picked_access,
)
from dodaios.agent_chat.speed import normalize_speed
from dodaios.agent_chat.surface_kits import kit_for
from dodaios.agent_chat.thread_moves import HERE, target_of
from dodaios.agent_own_mode import OWN_SETTINGS, thread_access
from dodaios.core.app_call import BY_AGENT
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import (
    ForkSessionBody,
    FromTerminalBody,
    HandoverSessionBody,
    MessageBody,
    PatchSessionBody,
    SwitchBody,
)

router = APIRouter()


@router.get("/account-connectors", summary="Whether coding threads get the account connectors")
async def get_account_connectors() -> dict[str, bool]:
    """Whether Claude Code coding threads load the connectors of the Claude account."""
    from dodaios.agent_chat import account_connectors

    return {"enabled": await asyncio.to_thread(account_connectors.enabled)}


@router.put("/account-connectors", summary="Give coding threads the account connectors, or not")
async def set_account_connectors(body: SwitchBody) -> dict[str, bool]:
    """Saved in ``[agentic_ide] thread_account_connectors``; new conversations follow it."""
    from dodaios.agent_chat import account_connectors
    from dodaios.core import config_writer

    await asyncio.to_thread(
        config_writer.set_agentic_ide_flag, account_connectors.CONFIG_KEY, body.enabled
    )
    return {"enabled": await asyncio.to_thread(account_connectors.enabled)}




def _picked_access(session: Any, ladder: str, *, in_place: bool = True) -> dict[str, str]:
    try:
        return picked_access(session, ladder, in_place=in_place)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc


async def _keep_to_own(current: Any, ladder: str, fields: dict[str, Any]) -> None:
    """A coding thread an agent puts on another coding agent or another computer does no more
    there than one the agent opens there, whatever mode the change names. From now on when the
    move still waits for the running turn."""
    target = fields.get("computer_id") or target_of(fields.get("pending_move") or HERE)
    source = mode_ladder(current)
    moves = bool(target) or "provider" in fields and ladder != source
    if not moves or current.surface != "agent" or by_the_person():
        return
    mode, build = fields.get("permission_mode", current.permission_mode), fields.get("build_mode")
    if mode in PLAN_MODES and not build:
        # What it goes back to once the plan is approved (``store.update_session``).
        before = current.build_mode or current.permission_mode
        build = normalize_permission(ladder, before, source=source)
    access = {"permission_mode": str(mode), "build_mode": build or ""}
    place = target or fields.get("computer_id", current.computer_id)
    try:
        kept = await asyncio.to_thread(
            no_more_than_own, current, ladder, access, computer_id=place
        )
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    if kept != access:
        fields |= {**kept, "permission_ladder": ladder}


async def _check_own_mode(runner: str, *, account_id: str = "", computer_id: str = "") -> None:
    """Refuse a copy an agent cannot make in its own default mode, before a worktree is made."""
    if not BY_AGENT.get():
        return
    try:
        await asyncio.to_thread(
            thread_access, runner, account_id=account_id, computer_id=computer_id
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/sessions/from-terminal", status_code=201)
async def thread_from_terminal(body: FromTerminalBody, request: Request) -> dict[str, Any]:
    """A thread that continues the conversation a grid pane is having."""
    from dodaios.agent_chat.catalog import PROVIDER_ROWS
    from dodaios.agent_chat.thread_sessions import clean_vendor_session
    from dodaios.agentic_ide.session import get_registry

    svc = await _r._async_service(request)
    registry = get_registry()
    found = registry._locate(body.name, body.workspace_id)  # noqa: SLF001 — the grid's own lookup
    if found is None:
        raise HTTPException(404, "terminal not found")
    workspace, term = found
    row = next(
        (r for r in PROVIDER_ROWS if r.agent == term.agent and r.runner.endswith("-cli")), None
    )
    handle = term.resume
    if row is None or handle is None:
        raise HTTPException(409, "This terminal has no conversation a thread can continue yet.")
    try:
        vendor = clean_vendor_session(row.runner, handle.id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    session = svc.create_session(
        provider=row.id,
        model=term.model or "",
        effort=term.effort or None,
        cwd=_r._validate_cwd(term.cwd(workspace.folder)),
        permission_mode=normalize_permission(
            ladder_key("agent", row.runner), term.permission_mode or ""
        ),
        account_id=term.account or "",
        surface="agent",
    )
    session = svc.store.update_session(session.session_id, vendor_session=vendor) or session
    d = session.to_dict()
    d["running"] = False
    return d


@router.post("/sessions/{session_id}/fork", status_code=201)
async def fork_session(session_id: str, body: ForkSessionBody, request: Request) -> dict[str, Any]:
    """Copy a thread into a new one, optionally in a fresh git worktree."""
    from dodaios.agent_chat.thread_sessions import fork_session as make_fork
    from dodaios.agent_chat.thread_sessions import select_fork_events
    from dodaios.agentic_ide import fork as worktree_fork
    from dodaios.agentic_ide.turn_checkpoints import resolve_checkpoint_for_turn

    svc = await _r._async_service(request)
    source = svc.store.get_session(session_id)
    if source is None:
        raise HTTPException(404, "session not found")
    if source.surface != "agent":
        raise HTTPException(400, "Only coding threads can be forked.")
    up_to_turn = body.up_to_turn_id.strip()
    source_running = svc.is_running(session_id)
    if source_running and not up_to_turn:
        raise HTTPException(409, "Wait for the thread to finish its turn before forking it.")
    if up_to_turn:
        try:
            await asyncio.to_thread(
                lambda: select_fork_events(
                    svc.store.list_events(session_id), up_to_turn_id=up_to_turn
                )
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    cwd = source.cwd
    checkpoint_restored = False
    not_restored: tuple[str, ...] = ()
    worktree_branch = ""
    if body.worktree:
        name = body.name.strip() or await asyncio.to_thread(
            worktree_fork.suggest_name, cwd, source.title or "thread"
        )
        checkpoint_ref = ""
        checkpoint_head = ""
        if up_to_turn:
            resolved = await asyncio.to_thread(
                resolve_checkpoint_for_turn, cwd, source.session_id, up_to_turn
            )
            if resolved is not None:
                checkpoint_ref, checkpoint_head = resolved
        try:
            created = await asyncio.to_thread(
                worktree_fork.create_worktree,
                cwd,
                name,
                start_point=checkpoint_head,
                checkpoint_ref=checkpoint_ref,
                run_setup=ASSISTANT_CALL_HEADER not in request.headers,
            )
        except worktree_fork.ForkError as exc:
            raise HTTPException(409, str(exc)) from exc
        cwd = str(created.folder)
        worktree_branch = created.branch
        checkpoint_restored = bool(checkpoint_ref)
        not_restored = created.not_restored
    try:
        copy = await asyncio.to_thread(
            make_fork,
            svc,
            source,
            cwd=cwd,
            title=body.title.strip() or source.title,
            up_to_turn_id=up_to_turn,
            by_agent=BY_AGENT.get(),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    d = copy.to_dict()
    d["running"] = False
    if worktree_branch:
        d["worktree_branch"] = worktree_branch
        d["checkpoint_restored"] = checkpoint_restored
        d["not_restored"] = list(not_restored)
    await asyncio.to_thread(_r._decorate_session_title, svc, copy, d)
    return d


async def _check_fork_root(cwd: str) -> None:
    from dodaios.agentic_ide import fork as worktree_fork

    root = await asyncio.to_thread(worktree_fork.repo_root, cwd)
    if root is not None:
        await asyncio.to_thread(_r._validate_cwd, str(root))


async def _handover_worktree_cwd(cwd: str, title: str, name: str, *, run_setup: bool = True) -> str:
    from dodaios.agentic_ide import fork as worktree_fork

    chosen = name.strip() or await asyncio.to_thread(
        worktree_fork.suggest_name, cwd, title or "thread"
    )
    try:
        created = await asyncio.to_thread(
            worktree_fork.create_worktree, cwd, chosen, run_setup=run_setup
        )
    except worktree_fork.ForkError as exc:
        raise HTTPException(409, str(exc)) from exc
    return str(created.folder)


async def _apply_in_place_handover(
    svc: Any,
    source: Any,
    *,
    provider: str,
    model: str,
    effort: str,
    speed: str,
    access: dict[str, str],
    computer_id: str,
    cwd: str,
) -> Any:
    fields: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "effort": effort,
        "speed": speed,
        "permission_mode": access["permission_mode"],
        "build_mode": access["build_mode"],
        "vendor_session": "",
    }
    if computer_id != source.computer_id:
        fields["computer_id"] = computer_id
    if cwd != source.cwd:
        fields["cwd"] = cwd
    if provider != source.provider:
        fields["account_id"] = ""
        await svc.controls._clear_saved_native(source.session_id)
    updated = svc.store.update_session(source.session_id, **{**access, **fields})
    assert updated is not None
    changed = {key: getattr(updated, key) for key in fields}
    changed["vendor_session"] = ""
    await svc._emit(source.session_id, make_event("session_updated", changed))  # noqa: SLF001 — same package boundary
    return updated


@router.post(
    "/sessions/{session_id}/handover",
    status_code=201,
    summary="Hand a coding thread's context over to another agent, model, or fresh session",
)
async def handover_session(
    session_id: str, body: HandoverSessionBody, request: Request
) -> dict[str, Any]:
    """Transfer conversation context in place or into a new thread on a target agent/model."""
    from dodaios.agent_chat import context_handover
    from dodaios.agent_chat.thread_sessions import handover_session as make_handover

    svc = await _r._async_service(request)
    source = svc.store.get_session(session_id)
    if source is None:
        raise HTTPException(404, "session not found")
    if source.surface != "agent":
        raise HTTPException(400, "Only coding threads support context handover.")
    if svc.is_running(session_id):
        raise HTTPException(409, "Stop the running turn before handing over this thread.")
    picked = body.provider.strip().lower()
    if not offers("agent", picked):
        raise HTTPException(400, f"provider {picked!r} is not offered on the 'agent' chat")

    source_runner = _r.resolve_runner(
        source.provider, surface=source.surface, account_id=source.account_id
    )
    target_runner = _r.resolve_runner(picked, surface="agent")
    access = await asyncio.to_thread(
        _picked_access,
        source, ladder_key("agent", target_runner), in_place=body.mode != "new_thread",
    )
    effort = normalize_effort(picked, body.effort) if body.effort is not None else ""
    speed = normalize_speed(body.speed)
    model = body.model.strip()
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target
    from dodaios.agent_chat.thread_sessions import handover_placement

    computer_id, base_cwd = await asyncio.to_thread(
        handover_placement, source, source_runner, target_runner
    )
    if not is_cloud_target(computer_id):
        base_cwd = await asyncio.to_thread(
            _r.chat_working_folder, svc, source.surface, base_cwd
        )

    if body.mode == "new_thread":
        await _check_own_mode(target_runner, computer_id=computer_id)
        cwd = (
            await _handover_worktree_cwd(
                base_cwd,
                source.title,
                body.name,
                run_setup=ASSISTANT_CALL_HEADER not in request.headers,
            )
            if body.worktree and not is_cloud_target(computer_id)
            else base_cwd
        )
        target = await asyncio.to_thread(
            make_handover,
            svc,
            source,
            provider=picked,
            model=model,
            effort=effort,
            speed=speed,
            permission_mode=access["permission_mode"],
            build_mode=access["build_mode"],
            permission_picked=access["permission_picked"],
            cwd=cwd,
            title=body.title.strip() or source.title,
            computer_id=computer_id,
            by_agent=BY_AGENT.get(),
        )
    else:
        target = await _apply_in_place_handover(
            svc,
            source,
            provider=picked,
            model=model,
            effort=effort,
            speed=speed,
            access=access,
            computer_id=computer_id,
            cwd=base_cwd,
        )
    if raised := access_raised(source, target):
        await svc._emit(target.session_id, raised)  # noqa: SLF001 — same package boundary

    turn_id = ""
    if body.send_now:
        follow_up = body.prompt.strip() or context_handover.DEFAULT_CONTINUE_PROMPT
        try:
            turn_id = await svc.send(target.session_id, follow_up)
        except (SessionBusy, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    d = target.to_dict()
    d["running"] = bool(turn_id) or svc.is_running(target.session_id)
    d["turn_id"] = turn_id
    d["source_session_id"] = source.session_id
    return d


@router.get(
    "/sessions/{session_id}/preload",
    summary="Read a small coding thread ahead of opening it",
    openapi_extra={"x-jarvis-readonly": True},
)
async def preload_session(session_id: str, request: Request) -> dict[str, Any] | None:
    svc = await _r._async_service(request)
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None or session.surface != "agent":
        return None
    events = await asyncio.to_thread(svc.store.preload_events, session_id)
    # A sidebar hover must not import files. Defer legacy images to the snapshot.
    if not events or any(has_preview_image(event) for event in events):
        return None
    d = session.to_dict()
    d["running"] = svc.is_running(session_id)
    parked = getattr(svc, "parked_work", None)
    d["parked_waiting"] = parked.active_agents(session_id) if parked is not None else {}
    return {"session": d, "events": events}


@router.get("/sessions/{session_id}")
async def get_session(
    session_id: str,
    request: Request,
    tail: int | None = Query(
        None, ge=1, le=500, description="Only the newest N events (e.g. a live preview)."
    ),
    before_seq: int | None = Query(
        None, ge=1, description="Only events before this sequence number (for paging backwards)."
    ),
) -> dict[str, Any]:
    svc = await _r._async_service(request)
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    if session.surface in ("jarvis", "society"):
        from dodaios.agent_chat.send_queue import close_orphans

        await close_orphans(svc, session_id)
    ensure = getattr(svc, "ensure_remote_reattach", None)
    if callable(ensure):
        await ensure(session_id)
    d = session.to_dict()
    d["running"] = svc.is_running(session_id)
    parked = getattr(svc, "parked_work", None)
    d["parked_waiting"] = parked.active_agents(session_id) if parked is not None else {}
    fetch_tail = tail + 1 if tail is not None else None
    if before_seq is not None:
        events = await asyncio.to_thread(
            svc.store.list_events, session_id, through_seq=before_seq - 1, tail=fetch_tail
        )
    else:
        events = await asyncio.to_thread(svc.store.list_events, session_id, tail=fetch_tail)
    has_older = False
    if tail is not None and len(events) > tail:
        has_older = True
        events = events[-tail:]
    if session.surface == "agent":
        await asyncio.to_thread(restore_preview_images, session, events)
    if session.surface == "jarvis":
        events = await asyncio.to_thread(
            mark_archived_speech, events, getattr(request.app.state, "session_store", None)
        )
    return {"session": d, "events": events, "has_older": has_older}


_SUBAGENT_DISCOVERY_INFLIGHT: dict[
    tuple[str, str, str, str, bool, str, tuple[str, ...]], asyncio.Task[list[dict[str, Any]]]
] = {}


@router.get(
    "/sessions/{session_id}/subagents",
    summary="The sub-agents a coding agent spawned, read from the CLI's own session files",
    openapi_extra={"x-jarvis-readonly": True},
)
async def list_subagents(
    session_id: str, request: Request, summary: bool = False, thread_id: str | None = None,
    known: str = "",
) -> dict[str, Any]:
    """A thread's sub-agents whose steps the CLI files on disk (Codex, Antigravity, OpenCode, Grok).

    CLIs that stream sub-agent steps inline (Claude Code) return an empty list;
    every runner registered in ``SUBAGENT_DISCOVERY_RUNNERS`` reads its own
    sub-agent transcripts off the event loop. Concurrent polls for the same
    session and projection share one in-flight read. The summary carries no
    step payloads. A detail request may only name a descendant of this session.
    """
    from dodaios.agent_chat.subagent_transcripts import (
        discover_subagents,
        supports_subagent_discovery,
    )

    svc = await _r._async_service(request)
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    runner = _r.resolve_runner(session.provider, surface=session.surface)
    if not supports_subagent_discovery(runner) or not session.vendor_session:
        return {"agents": []}
    parent, since, account = session.vendor_session, session.created_ms, session.account_id or ""
    target = (thread_id or "").strip()
    # Optional fast path while the normal summary is still reading older turns.
    launches = tuple(dict.fromkeys(known.split(","))) if known else ()
    if launches and (not summary or target or len(launches) > 32 or len(known) > 4096):
        raise HTTPException(status_code=400, detail="invalid sub-agent summary selection")
    key = (session_id, runner, parent, account, summary, target, launches)
    task = _SUBAGENT_DISCOVERY_INFLIGHT.get(key)
    if task is None or task.done():

        def _run_discovery() -> list[dict[str, Any]]:
            discovered = discover_subagents(
                runner, parent, since_ms=since, account_id=account or None,
                include_events=not summary, thread_id=target or None, known_threads=launches,
            )
            return [agent.to_dict() for agent in discovered]

        task = asyncio.create_task(asyncio.to_thread(_run_discovery))
        _SUBAGENT_DISCOVERY_INFLIGHT[key] = task

        def _cleanup(done_task: asyncio.Task[list[dict[str, Any]]]) -> None:
            if _SUBAGENT_DISCOVERY_INFLIGHT.get(key) is done_task:
                _SUBAGENT_DISCOVERY_INFLIGHT.pop(key, None)

        task.add_done_callback(_cleanup)
    agents = await asyncio.shield(task)
    return {"agents": agents}


async def _recorded_context(
    store: Any, session: Any, session_id: str, runner: str, vendor: str
) -> dict[str, Any] | None:
    from dodaios.agent_chat import context_window

    recorded = await asyncio.to_thread(
        context_window.read_recorded_for_runner,
        runner,
        vendor,
        account_id=session.account_id,
        model=session.model,
    )
    if recorded is None:
        recorded = await asyncio.to_thread(
            context_window.read_latest_event,
            store,
            session_id,
            fallback_model=session.model,
        )
    return recorded


@router.get(
    "/sessions/{session_id}/context",
    summary="How full the thread's context window is, and what fills it",
    openapi_extra={"x-jarvis-readonly": True},
)
async def get_context_window(
    session_id: str,
    request: Request,
    detail: bool = Query(False, description="Also ask the CLI what fills the window."),
) -> dict[str, Any]:
    """A coding thread's latest context reading and optional category breakdown."""
    from dodaios.agent_chat import context_window
    from dodaios.agent_chat.thread_sessions import split_fork

    svc = await _r._async_service(request)
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    runner = _r.resolve_runner(session.provider, surface=session.surface)
    cap = context_window.capability_for_runner(runner)
    if not cap["supported"] or session.computer_id:
        return {
            "supported": False, "breakdown_supported": False,
            "reading": None, "breakdown": None,
        }
    resume_id, fork_source = split_fork(session.vendor_session)
    vendor = resume_id or fork_source or ""
    recorded = await _recorded_context(svc.store, session, session_id, runner, vendor)
    breakdown = None
    if cap["breakdown"] and vendor and (detail or (recorded and not recorded.get("window"))):
        found = await asyncio.to_thread(
            context_window.find_session_file, vendor, session.account_id
        )
        if found:
            breakdown = await context_window.probe_breakdown(
                vendor_session=session.vendor_session or "",
                cwd=session.cwd,
                model=(recorded or {}).get("model") or session.model,
                account_id=session.account_id,
            )
            if recorded is not None and not recorded.get("window"):
                recorded["window"] = context_window.known_window(recorded["model"]) or (
                    breakdown.window if breakdown else None
                )
    return {
        "supported": True,
        "breakdown_supported": bool(cap["breakdown"]),
        "reading": recorded,
        "breakdown": breakdown.to_dict() if breakdown and detail else None,
    }


async def _leave_provider(svc: Any, session_id: str) -> None:
    """Clear the way for a provider change, or refuse it while a turn runs.

    That turn would write its own CLI's conversation id onto the new provider.
    """
    from dodaios.agent_chat.lead import SEAT_BUSY

    await svc._await_finishing(session_id)  # noqa: SLF001 — same package boundary
    if not svc.is_running(session_id):
        await svc.controls._clear_saved_native(session_id)
    if svc.is_running(session_id):  # one that ran, or arrived while that waited
        raise HTTPException(status_code=409, detail=SEAT_BUSY)


#: The chats whose agents take up their own conversation again after a switch.
#: A society seat is re-bound by its roster and starts from its briefing.
_RESUMING_SURFACES = ("agent", "jarvis")


def _carry_conversations(
    svc: Any,
    before: Any,
    fields: dict[str, Any],
    *,
    explicit_account: str | None = None,
) -> None:
    """Settle which CLI/ACP conversation the patched session holds.

    A move to another provider or subscription account takes up the
    conversation that ``(provider, account)`` slot had here; a new folder or
    computer leaves them all behind.
    """
    if fields.get("cwd", before.cwd) != before.cwd or "computer_id" in fields:
        svc.store.forget_conversations(before.session_id)
    elif (
        fields.get("provider", before.provider) != before.provider
        or fields.get("account_id", before.account_id) != before.account_id
    ) and before.surface in _RESUMING_SURFACES:
        target_provider = fields.get("provider", before.provider)
        fields["vendor_session"], fields["account_id"] = svc.store.switch_conversation(
            before.session_id, target_provider, account_id=explicit_account
        )
        existing_cli_title = str(getattr(before, "cli_title", "") or "")
        if not fields["vendor_session"] and existing_cli_title and "title" not in fields:
            fields["cli_title"] = existing_cli_title


def _apply_computer_patch(
    svc: Any,
    session_id: str,
    current: Any,
    computer_id: str | None,
    runner: str,
    fields: dict[str, Any],
) -> None:
    """Validate and apply a thread's machine/cloud placement change.

    A move asked for while a turn runs waits for that turn's end
    (``pending_move``); picking where the thread already is drops it.
    """
    if computer_id is not None:
        from dodaios.agent_chat import thread_moves

        new_computer = _r._validate_computer(computer_id, current.surface, runner=runner)
        if svc.is_running(session_id):
            waiting = (
                thread_moves.place_of(new_computer)
                if new_computer != current.computer_id
                else ""
            )
            if waiting != current.pending_move:
                fields["pending_move"] = waiting
            return
        fields.update(thread_moves.move_fields(current, new_computer, runner))
        return
    from dodaios.agent_chat.runner_cli.cloud import (
        CLOUD_TARGET,
        is_cloud_target,
        supports_cloud,
    )

    if is_cloud_target(current.computer_id):
        if not supports_cloud(runner):
            fields["computer_id"] = ""
            fields["vendor_session"] = ""
        elif fields.get("provider") and fields["provider"] != current.provider:
            fields["computer_id"] = CLOUD_TARGET
            fields["vendor_session"] = ""


def _apply_cloud_fields_patch(
    current: Any,
    body: PatchSessionBody,
    fields: dict[str, Any],
) -> None:
    """Validate and apply optional cloud_repo / cloud_branch updates."""
    if body.cloud_repo is not None:
        from dodaios.agent_chat.runner_cli.cloud import validate_cloud_repo

        try:
            clean_repo = validate_cloud_repo(body.cloud_repo)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if clean_repo != current.cloud_repo:
            fields["cloud_repo"] = clean_repo
            fields["vendor_session"] = ""
    if body.cloud_branch is not None:
        clean_branch = body.cloud_branch.strip()
        if clean_branch != current.cloud_branch:
            fields["cloud_branch"] = clean_branch
            fields["vendor_session"] = ""


def _session_updated_payload(session: Any, fields: dict[str, Any]) -> dict[str, Any]:
    internal = ("vendor_session", "permission_ladder", "permission_picked")
    changed = {key: getattr(session, key) for key in fields if key not in internal}
    if "vendor_session" in fields:
        changed["vendor_session"] = session.vendor_session or ""
    if "permission_mode" in changed:
        # Entering Plan records the mode to return to, leaving it drops that.
        changed["build_mode"] = session.build_mode
    return changed


def _reset_acp_vendor_on_model_change(
    runner: str, current: Any, fields: dict[str, Any]
) -> None:
    """Clear vendor_session when an ACP runtime's model changes mid-thread."""
    if "model" in fields and fields["model"] != current.model:
        from dodaios.agent_chat.runner_acp import supports_runner as supports_acp_runner

        if supports_acp_runner(runner):
            fields["vendor_session"] = ""
            existing_cli_title = str(getattr(current, "cli_title", "") or "")
            if existing_cli_title and "title" not in fields:
                fields["cli_title"] = existing_cli_title


async def _announce_move(
    svc: Any, session_id: str, session: Any, current: Any, fields: dict[str, Any], runner: str
) -> None:
    """A thread that changed machine says so in its timeline (``thread_moved``)."""
    if "computer_id" not in fields or fields["computer_id"] == current.computer_id:
        return
    from dodaios.agent_chat import thread_moves

    await svc._emit(  # noqa: SLF001 — same package boundary
        session_id,
        thread_moves.moved_notice(
            session,
            to=session.computer_id,
            conversation=thread_moves.conversation_after(fields, current),
            runner=runner,
        ),
    )


def _check_session_edit(svc: Any, session_id: str, existing: Any) -> None:
    if existing.surface == "agent" and svc.store.handoffs.get(session_id):
        raise HTTPException(status_code=409, detail="handoff_active")
    if existing.surface == "society" and ":routine:" in session_id:
        raise HTTPException(status_code=403, detail="Routine chat is owned by its schedule")
    if existing.surface == "society" and svc.is_running(session_id):
        raise HTTPException(status_code=409, detail="Agent chat is working")


def _only_the_person_raises(current: Any, ladder: str, *modes: str | None) -> None:
    """An agent does not pick the mode of a coding agent, so it gives no thread more access."""
    if current.surface != "agent" or not BY_AGENT.get():
        return
    before = mode_ladder(current), current.build_mode or current.permission_mode
    # In the words the thread gets it in: "ask" is another mode of each coding agent.
    given = [normalize_permission(ladder, mode, source=ladder) for mode in modes if mode]
    if any(allows_more(ladder, mode, *before) for mode in given):
        raise HTTPException(403, "Only the person gives a coding thread more access.")


@router.patch(
    "/sessions/{session_id}",
    summary="Switch a chat's model, reasoning effort, speed, folder or access mode",
)
async def patch_session(
    session_id: str, body: PatchSessionBody, request: Request
) -> dict[str, Any]:
    svc = await _r._async_service(request)
    existing = svc.store.get_session(session_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="session not found")
    _check_session_edit(svc, session_id, existing)
    fields: dict[str, Any] = {}
    provider_moves = False
    account_moves = False
    explicit_account: str | None = None
    if body.title is not None:
        fields["title"] = body.title.strip()[:120]
    if body.provider is not None:
        picked = body.provider.strip().lower()
        if not offers(existing.surface, picked):
            raise HTTPException(
                status_code=400,
                detail=f"provider {picked!r} is not offered on the {existing.surface!r} chat",
            )
        fields["provider"] = picked
        provider_moves = picked != existing.provider
        if provider_moves:
            fields["account_id"] = ""
            # A provider change resets the vendor conversation: the new CLI
            # cannot resume the old one's id.
            fields["vendor_session"] = ""
    if body.account_id is not None:
        picked_account = body.account_id.strip()
        target_provider = fields.get("provider") or existing.provider
        if picked_account:
            from dodaios import agent_accounts
            from dodaios.agent_chat.catalog import provider_row

            account = agent_accounts.resolve(picked_account)
            row = provider_row(target_provider)
            if account is None or row is None or account.platform != row.agent:
                raise HTTPException(
                    status_code=400,
                    detail="This subscription account does not belong to the provider",
                )
        explicit_account = picked_account
        if picked_account != existing.account_id or provider_moves:
            fields["account_id"] = picked_account
            account_moves = picked_account != existing.account_id
            fields["vendor_session"] = ""
    if body.model is not None:
        fields["model"] = body.model.strip()
    if body.effort is not None:
        provider = fields.get("provider") or svc.store.get_session(session_id).provider  # type: ignore[union-attr]
        fields["effort"] = normalize_effort(provider, body.effort)
    if body.speed is not None:
        fields["speed"] = normalize_speed(body.speed)
    current = svc.store.get_session(session_id)
    assert current is not None
    if body.cwd is not None and not kit_for(current.surface).plain:
        fields["cwd"] = _r._validate_cwd(body.cwd) or svc.default_cwd(current.surface)
        if fields["cwd"] != current.cwd:
            # A CLI keeps its conversations per folder: the old id cannot be
            # resumed from the new one.
            fields["vendor_session"] = ""
    _apply_cloud_fields_patch(current, body, fields)
    effective_account = fields.get("account_id", current.account_id)
    runner = _r.resolve_runner(
        fields.get("provider") or current.provider,
        surface=current.surface,
        account_id=effective_account,
    )
    _apply_computer_patch(svc, session_id, current, body.computer_id, runner, fields)
    ladder = ladder_key(current.surface, runner)
    _only_the_person_raises(current, ladder, body.permission_mode, body.build_mode)
    if body.permission_mode is not None:
        # Plan switched off: the thread goes back to its own mode, in the menu or not.
        if body.permission_mode not in {*permission_ids(ladder), current.build_mode} - {""}:
            raise HTTPException(
                status_code=400,
                detail=(
                    "permission_mode must be one of "
                    + ", ".join(m.id for m in permission_modes(ladder))
                ),
            )
        if current.surface == "society" and not society_mode_supported(
            runner, body.permission_mode
        ):
            raise HTTPException(
                status_code=422,
                detail=f"{runner} cannot provide an actionable approval for {body.permission_mode}",
            )
        fields["permission_mode"] = body.permission_mode
        if (
            body.permission_mode == current.permission_mode
            and body.permission_mode not in PLAN_MODES
            and "provider" not in fields
            and by_the_person()
        ):
            fields["permission_picked"] = ""  # the person picks what a change of agent gave it
        if body.build_mode or body.permission_mode not in PLAN_MODES:
            fields["permission_ladder"] = ladder
    elif "provider" in fields:
        # A provider change folds the old mode onto the new runner's ladder
        # (a no-op on the Jarvis surface, whose ladder is the same for all),
        # read in the old ladder's words: Claude Code's "auto" is not
        # OpenCode's "auto" (full access).
        fields |= await asyncio.to_thread(_picked_access, current, ladder)
    if body.build_mode and fields.get("permission_mode", current.permission_mode) in PLAN_MODES:
        # The pill while Plan is on: where an approved plan goes on.
        build = normalize_permission(ladder, body.build_mode, source=ladder)
        if build not in PLAN_MODES:
            fields |= {"build_mode": build, "permission_ladder": ladder}
    await _keep_to_own(current, ladder, fields)
    if any(key in fields for key in ("provider", "model", "permission_mode", "account_id")):
        if fields.get("permission_mode") == "plan" and current.permission_mode not in (
            "plan",
            "read-only",
        ):
            control = svc.controls.state(session_id)
            control.previous_permission = current.permission_mode
            svc.controls.store.save(control)
        control = svc.controls.state(session_id)
        if (
            control.goal
            and control.goal.status == "active"
            or fields.get("permission_mode") == "plan"
        ):
            await svc.controls.pause(session_id, "Model or permission settings changed")
    if provider_moves or account_moves:
        # After the pause above, which stops a goal's turn.
        await _leave_provider(svc, session_id)
    if current.surface == "society" and svc.is_running(session_id):
        raise HTTPException(status_code=409, detail="Agent chat is working")
    _carry_conversations(svc, current, fields, explicit_account=explicit_account)
    session = svc.store.update_session(session_id, **fields)
    assert session is not None
    if session.surface == "agent" and (
        body.provider is not None or body.model is not None or account_moves
    ):
        from dodaios.agent_chat import provider_failover

        await asyncio.to_thread(provider_failover.clear_exhausted, runner)
    if session.surface == "jarvis" and {"provider", "model", "effort"}.intersection(fields):
        from dodaios.agent_chat.store import ChatSelection

        svc.store.save_chat_selection(
            ChatSelection(session.provider, session.model, session.effort, session.account_id)
        )
    if current.surface == "society" and body.permission_mode is not None:
        svc.store.set_permission_override(session_id, session.permission_mode)
    if current.surface == "society":
        binder = getattr(svc, "bind_society_session", None)
        if binder is not None:
            session = await binder(session_id)
            if body.permission_mode is not None:
                # Persist the effective choice, not a requested escalation that
                # the roster narrowed during binding.
                svc.store.set_permission_override(session_id, session.permission_mode)
    changed = _session_updated_payload(session, fields)
    if changed:
        await svc._emit(session_id, make_event("session_updated", changed))  # noqa: SLF001 — same package boundary
    if raised := access_raised(current, session):
        await svc._emit(session_id, raised)  # noqa: SLF001 — same package boundary
    await _announce_move(svc, session_id, session, current, fields, runner)
    d = session.to_dict()
    d["running"] = svc.is_running(session_id)
    parked = getattr(svc, "parked_work", None)
    d["parked_waiting"] = parked.active_agents(session_id) if parked is not None else {}
    return d


@router.delete("/sessions/{session_id}", summary="Delete a chat for good")
async def delete_session(session_id: str, request: Request) -> dict[str, Any]:
    svc = await _r._async_service(request)
    if svc.store.handoffs.get(session_id):
        raise HTTPException(status_code=409, detail="handoff_active")
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    from dodaios.agent_chat.lead import is_lead

    if is_lead(svc, session_id):
        raise HTTPException(
            status_code=409, detail="The main Dodaios conversation cannot be deleted"
        )
    from dodaios.agent_chat import send_queue
    from dodaios.agent_chat.thread_loop import loop_id

    state = request.app.state
    if getattr(state, "task_scheduler", None) is not None:
        key = str(loop_id(session_id))
        if await state.task_store.schedule_summary(key):
            await state.task_scheduler.cancel_task(key)
            await state.task_store.delete(key)

    # Drop queued follow-ups before stopping the turn so cancellation never wakes them.
    await send_queue.clear(svc, session_id, reason="closed")
    await svc.controls.pause(session_id, "Session deleted")
    # No request of a deleted chat may come back as a turn.
    svc.parked_work.stop(session_id)
    from dodaios.agent_chat import devin_watch

    devin_watch.close(session_id)
    await svc.controls._clear_saved_native(session_id)
    await svc.discard_credential_requests(session_id)
    if not svc.store.delete_session(session_id):
        raise HTTPException(status_code=404, detail="session not found")
    svc.controls.store.delete(session_id)
    return {"ok": True, "session_id": session_id}


# ------------------------------------------------------------------ turns


def _message_dispatch_kwargs(body: MessageBody) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"tool_choices": body.tool_choices}
    if body.reply_to is not None:
        kwargs["reply_to"] = body.reply_to.model_dump()
    return kwargs


@router.post("/sessions/{session_id}/messages", summary="Send a message to a chat", status_code=202)
async def post_message(session_id: str, body: MessageBody, request: Request) -> dict[str, Any]:
    from dodaios.tasks.calendar import calendar_zone
    from dodaios.tasks.context import client_timezone

    if body.timezone is not None:
        try:
            calendar_zone(body.timezone)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    from dodaios.agent_chat.send_queue import QueueFull, send_or_queue, try_steer

    svc = await _r._async_service(request)
    if body.attachments:
        await asyncio.to_thread(_bring_files_along, svc, session_id, body.attachments)
    author: dict[str, str] | None = None
    if ASSISTANT_CALL_HEADER in request.headers:
        # Not the person's words: they answer nothing that waits for the person's own.
        from dodaios.society.roster import LEAD_AGENT_ID

        author = {"agent_id": LEAD_AGENT_ID, "name": svc._assistant_name()}
    token = client_timezone.set(body.timezone)
    try:
        # A ritual's phrase typed into the assistant's conversation starts the
        # sequence the person wrote beforehand; its card is the answer, no turn.
        from dodaios.rituals import said as ritual_said

        ritual_id = author is None and await ritual_said.typed(
            svc, session_id, body.text, has_attachments=bool(body.attachments)
        )
        if ritual_id:
            return {"turn_id": "", "session_id": session_id, "ritual": ritual_id}
        # "/btw <question>" in a Claude Code thread: answered beside the work
        # from a copy of the conversation; the running turn is not touched.
        aside_id = await _r._ask_aside(svc, session_id, body.text, has_files=bool(body.attachments))
        if aside_id:
            return {"turn_id": "", "session_id": session_id, "aside": aside_id}
        # A coding thread whose running CLI takes a message mid-turn is steered:
        # the text goes into the turn like typing into a terminal.
        # The person may ask for the other way: wait for the agent to finish.
        dispatch_kwargs = _message_dispatch_kwargs(body)
        if body.delivery != "after" and await try_steer(
            svc,
            session_id,
            body.text,
            body.attachments,
            overtake=body.delivery == "now",
            author=author,
            **dispatch_kwargs,
        ):
            return {"turn_id": "", "session_id": session_id, "steered": True}
        from dodaios.agent_chat import side_threads

        # The lead's conversation answers a message beside a turn that is
        # still working, in a side thread. A turn that only waits hands its
        # seat over instead, and the message is answered in the main thread.
        if body.delivery != "after" and author is None:
            side_id = await side_threads.start(
                svc, session_id, body.text, body.attachments, check_running=True, **dispatch_kwargs
            )
            if side_id:
                return {"turn_id": "", "session_id": session_id, "side_thread": side_id}
        # A created agent's chat queues a message behind its running turn
        # instead of refusing it; every other chat answers 409 as before.
        turn_id, queue_id = await send_or_queue(
            svc, session_id, body.text, body.attachments, author=author, **dispatch_kwargs
        )
    except NoSuchSession as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except QueueFull as exc:
        raise HTTPException(status_code=409, detail="too many messages are waiting") from exc
    except SessionBusy as exc:
        raise HTTPException(status_code=409, detail="a turn is already running") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        client_timezone.reset(token)
    if queue_id:
        return {"turn_id": "", "session_id": session_id, "queued": True, "queue_id": queue_id}
    if not turn_id:
        # "/clear" in a coding thread: the conversation started over, no turn runs.
        return {"turn_id": "", "session_id": session_id, "cleared": True}
    return {"turn_id": turn_id, "session_id": session_id}


def _bring_files_along(svc: Any, session_id: str, attachments: list[dict[str, Any]]) -> None:
    """A thread in a fresh worktree gets the files that were attached before it existed."""
    from dodaios.agentic_ide.drops import DropError, bring_along

    session = svc.store.get_session(session_id)
    if session is None or session.surface != "agent" or session.computer_id or not session.cwd:
        return
    try:
        bring_along(session.cwd, attachments)
    except (DropError, OSError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _ask_aside(svc: Any, session_id: str, text: str, *, has_files: bool) -> str:
    """Start a ``/btw`` side question; ``""`` when the message is not one."""
    from dodaios.agent_chat import aside
    from dodaios.agent_chat.service import session_runner

    question = aside.parse(text)
    if question is None:
        return ""
    session = svc.store.get_session(session_id)
    if session is None:
        raise NoSuchSession(session_id)
    if not aside.takes(session, session_runner(session)):
        return ""
    if has_files:
        raise ValueError("A side question takes text only; send the files as a normal message.")
    return await aside.ask(svc, session_id, question, runner=session_runner(session))


@router.delete(
    "/sessions/{session_id}/asides/{aside_id}",
    summary="Close a side question's card (and stop it if it is still being answered)",
)
async def dismiss_aside(session_id: str, aside_id: str, request: Request) -> dict[str, Any]:
    from dodaios.agent_chat import aside

    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    await aside.dismiss(svc, session_id, aside_id)
    return {"dismissed": True, "session_id": session_id, "aside_id": aside_id}
