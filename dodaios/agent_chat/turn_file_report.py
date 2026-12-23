"""Tell a coding thread which files its finished turn changed (``turn_files``).

Hooked to the one place every ``turn_finished`` passes, so it holds for every
runner and also for a turn carried on after a restart. Git is asked on a
worker thread after the turn has ended: nothing waits for it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.agent_chat.events import make_event

log = logging.getLogger(__name__)

KIND = "turn_files"
_tasks: set[asyncio.Task[None]] = set()


def schedule(service: Any, session_id: str, turn_id: str) -> None:
    """Read the finished turn's files in the background and post them."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # a turn sealed while the service is built: no agent ran in this process
        return
    if turn_id:
        task = loop.create_task(_report(service, session_id, turn_id), name="turn-files")
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)


def _busy_folders(service: Any, session_id: str) -> list[str]:
    """The folders other coding threads work in right now."""
    folders: list[str] = []
    for other in list(service._running):
        session = service.store.get_session(other) if other != session_id else None
        if session is not None and session.surface == "agent" and session.cwd:
            folders.append(session.cwd)
    return folders


def _read(service: Any, session_id: str, turn_id: str) -> dict[str, Any] | None:
    session = service.store.get_session(session_id)
    if session is None or session.surface != "agent" or not session.cwd or session.computer_id:
        return None
    events = service.store.list_events_matching(
        session_id, ("tool_call", "tool_result"), field="turn_id", value=turn_id
    )
    if not events:
        return None
    from dodaios.agentic_ide.turn_files import turn_files

    earlier = [
        item
        for event in service.store.list_events_of(session_id, (KIND,))
        for item in event["payload"].get("files") or []
    ]
    found = turn_files(
        session.cwd, events, earlier=earlier, busy=_busy_folders(service, session_id)
    )
    return found.to_dict() if found.files or found.undone else None


async def _report(service: Any, session_id: str, turn_id: str) -> None:
    try:
        found = await asyncio.to_thread(_read, service, session_id, turn_id)
        if found is not None:
            await service._emit(session_id, make_event(KIND, {"turn_id": turn_id, **found}))
    except Exception:  # noqa: BLE001 - the answer stands; the card then shows the editing calls
        log.warning("agent chat: files of turn %s not read", turn_id, exc_info=True)


__all__ = ["KIND", "schedule"]
