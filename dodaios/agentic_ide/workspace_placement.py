"""Move a group of live panes after checking all runner prerequisites together."""

from __future__ import annotations

from typing import Any

from dodaios.agentic_ide import pane_launch, remote
from dodaios.agentic_ide.session import PlacementError, Registry, Session, SessionError, Terminal


def _select(
    registry: Registry,
    session: Session,
    target: str,
    running_only: bool,
) -> tuple[list[Terminal], list[str]]:
    messages: list[str] = []
    terms: list[Terminal] = []
    for term in list(session.terminals):
        if term.computer_id == target or term.placing or (running_only and not term.pty_id):
            continue
        if term.computer_id:
            messages.append(
                f"{term.name} stays on {registry._computer_label(term.computer_id)}; "
                "bring it back first to move it."
            )
        else:
            terms.append(term)
    return terms, messages


async def move_out(
    registry: Registry,
    session: Session,
    term: Terminal,
    target: str,
    placements: dict[str, tuple[remote.Placement, str]],
    *,
    checked: bool = False,
) -> str:
    """Caller holds attach_lock. Save the new owner even if the viewer fails."""
    mode = await pane_launch.mode_there(term, target)
    was_live = bool(term.pty_id)
    term.placing = registry._placing_note(target)
    try:
        message = await registry._offload_locked(session, term, target, placements, checked=checked)
    finally:
        term.placing = ""
    term.permission_mode = mode
    if was_live:
        term.was_running = True
        term.status = "pending"
        await registry._persist()
        await registry._restart_in_place(session, term)
        if not term.pty_id:
            raise PlacementError(
                f"{term.name} moved to {registry._computer_label(target)} but could not start. "
                f"Open the pane to retry. {term.error}"
            )
    return message


async def place_workspace(
    registry: Registry, workspace_id: str, computer_id: str | None, running_only: bool
) -> dict[str, Any]:
    """Preflight the whole group before moving the first pane. Keep partial progress."""
    session = registry.get(workspace_id)
    if session is None:
        raise SessionError("Unknown workspace.")
    target = computer_id or ""
    if not target:
        return await registry._bring_workspace_back(session)
    placements: dict[str, tuple[remote.Placement, str]] = {}
    moved: list[str] = []
    terms, messages = _select(registry, session, target, running_only)
    if not terms:
        return {"moved": moved, "messages": messages}
    import asyncssh

    from dodaios.computers.remote_terminal import pool_for
    from dodaios.computers.service import ComputerError
    from dodaios.computers.ssh import SshError

    pool = pool_for(target)
    try:
        if running_only and (await pool.host()).windows:
            raise PlacementError("Windows panes cannot stay attached after quit.")
        await remote.preflight(
            pool,
            pane_launch.remote_commands([t.agent for t in terms]),
            registry._computer_label(target),
        )
    except (remote.MoveError, ComputerError, SshError, OSError, asyncssh.Error) as exc:
        raise PlacementError(str(exc)) from exc
    try:
        for term in terms:
            async with term.attach_lock:
                if term.computer_id or term.placing or registry._owner_of(term) is not session:
                    continue
                if running_only and not term.pty_id:
                    continue
                message = await move_out(registry, session, term, target, placements, checked=True)
                if running_only and term.pty_id:
                    await pool.confirm_running(term.pty_id)
            moved.append(term.key)
            if message and message not in messages:
                messages.append(message)
    finally:
        await registry._persist()
    return {"moved": moved, "messages": messages}
