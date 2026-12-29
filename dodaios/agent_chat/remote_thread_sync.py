"""A thread's folder on another computer, turn by turn.

A thread placed on another computer runs every turn's CLI there, in a copy of
the thread's folder. The copy is sent before a turn and the work comes back
after it, so the folder on this computer is where a thread's work ends up, as
it does for a thread that runs here. Without the way back, the next turn's
copy replaced whatever the previous turn had written.

Both steps tell the reader in the thread what happened to the work, and
neither fails a turn: work that cannot come back stays on the other computer
and the line says so.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.agent_chat.events import make_event

log = logging.getLogger(__name__)

#: ``notice.kind`` of the line that says where a remote turn's work went.
NOTICE_KIND = "remote_work"

#: The event that names each step of setting a turn up on the other computer,
#: for the "Setting up" line a thread shows until the agent's first words.
SETUP_KIND = "setup_step"

#: One exchange at a time per computer and folder: the copy on the other
#: computer is one git checkout, and two git commands in it collide.
_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}

#: The files each thread was last told stay on this computer.
_left_behind: dict[str, tuple[str, ...]] = {}


def _lock(computer_id: str, folder: Path) -> asyncio.Lock:
    return _LOCKS.setdefault((computer_id, str(folder)), asyncio.Lock())


def _computer_name(computer_id: str) -> str:
    from dodaios.computers.service import get_service

    try:
        return str(get_service().get(computer_id).name)
    except Exception as exc:  # noqa: BLE001 - a removed or unreadable record still needs a word
        log.info("agent chat: no name for computer %s (%s); using a general word", computer_id, exc)
        return "the other computer"


async def _emit_notice(handle: Any, text: str) -> None:
    await handle.emit(
        make_event("notice", {"kind": NOTICE_KIND, "turn_id": handle.turn_id, "text": text})
    )


async def emit_step(handle: Any, step: str, **details: str) -> None:
    """Tell the thread which setup step began (``connect``, ``fetch``, ``send``,
    ``unpack``, ``start``). Never fails the turn: the line is a courtesy."""
    try:
        await handle.emit(
            make_event(SETUP_KIND, {"turn_id": handle.turn_id, "step": step, **details})
        )
    except Exception as exc:  # noqa: BLE001 - a lost progress line must not stop the turn
        log.debug("agent chat %s: setup step %s not shown: %s", handle.turn_id, step, exc)


async def send_folder(handle: Any, computer_id: str, folder: Path) -> Any:
    """Copy the thread's folder to the computer for the turn about to start.

    Work an interrupted turn left there comes back first, because the copy
    resets that computer's folder to this one. Returns the placement
    (``agentic_ide.remote.Placement``); raises its ``MoveError`` when the
    folder cannot be set up there.
    """
    from dodaios.agentic_ide import remote
    from dodaios.computers.remote_terminal import pool_for

    pool = pool_for(computer_id)
    name = _computer_name(computer_id)
    await emit_step(handle, "connect", where=name)

    async def progress(step: str, details: dict[str, str]) -> None:
        await emit_step(handle, step, **details)

    thread_id = str(getattr(getattr(handle, "session", None), "session_id", "") or "")
    top = await asyncio.to_thread(remote.git_toplevel, folder)
    async with _lock(computer_id, top or folder):
        try:
            left = await remote.pull_unreturned(pool, folder, name, thread_id=thread_id)
            if left is not None and left.message:
                await _emit_notice(handle, left.message)
            placement = await remote.push_code(
                pool, folder, progress=progress, thread_id=thread_id
            )
        except remote.MoveError:
            raise
        except Exception as exc:  # noqa: BLE001 - never reset a copy after a failed read
            log.warning("agent chat %s: sync with %s failed: %s", handle.turn_id, name, exc)
            raise remote.MoveError(
                f"Could not sync with {name}. Check the connection and retry."
            ) from exc
    # Said once, and again when other files stay behind: a turn is sent many times.
    if placement.left_behind != _left_behind.get(thread_id or str(folder), ()):
        _left_behind[thread_id or str(folder)] = placement.left_behind
        if placement.left_behind:
            await _emit_notice(handle, remote.left_behind_note(placement.left_behind))
    return placement


@dataclass(frozen=True)
class DetachedCopy:
    """The host remains the writer until the background worker actually finishes."""

    placement: Any
    worker: Any


async def return_work(handle: Any, computer_id: str, folder: Path, placement: Any) -> None:
    """Bring the finished turn's work from the computer into the folder."""
    from dodaios.agentic_ide import remote
    from dodaios.computers.remote_terminal import pool_for

    if isinstance(placement, DetachedCopy):
        if placement.worker.detached or placement.worker.host_lost:
            return  # the resumed owner will return this copy after completion
        placement = placement.placement
    name = _computer_name(computer_id)
    if placement.offload_snapshot is None:
        # A folder without git history goes over as an archive: it has no way
        # back, and the next turn's archive lands on top of the work.
        await _emit_notice(
            handle,
            f"This folder has no git history, so work done on {name} does not come back, "
            "and the next turn copies this computer's files over it. In a git folder "
            "the work comes back after every turn.",
        )
        return
    try:
        top = await asyncio.to_thread(remote.git_toplevel, folder)
        async with _lock(computer_id, top or folder):
            outcome = await remote.pull_code(
                pool_for(computer_id),
                folder,
                placement.remote_folder,
                placement.offload_snapshot,
                name,
                per_turn=True,
            )
    except Exception as exc:  # noqa: BLE001 - SSH, SFTP and git failures become one line
        log.warning(
            "agent chat %s: bringing work back from %s failed: %s", handle.turn_id, name, exc
        )
        await _emit_notice(
            handle,
            f"This turn's work could not be brought back from {name} ({exc}). "
            "It is still there and comes back before the next turn.",
        )
        return
    if outcome.message:
        await _emit_notice(handle, outcome.message)
