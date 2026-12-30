"""Make a coding thread show up in its vendor's own desktop app.

The app of some vendors leaves out conversations their CLI made headless. Where
the vendor has a supported way around that, it stands in one of the two tables
below. A runner in neither table is listed anyway, or its vendor offers no way.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli import codex_threads, kimi_desktop
from dodaios.agent_chat.runner_cli.base import CliPlan
from dodaios.agent_chat.runner_cli.claude import opens_with_command

#: The conversation is opened in a listed place before its first turn:
#: ``(open, finish that turn's plan)``.
_OPENED: Final[dict[str, Any]] = {
    "codex-cli": (codex_threads.open_thread, codex_threads.use_opened),
}
#: The app takes the conversation in once it exists: ``(environment, id)``.
_IMPORTED: Final[dict[str, Any]] = {
    "kimi-cli": kimi_desktop.list_in_desktop,
}
_tasks: set[asyncio.Task[Any]] = set()


def wants_listing(handle: TurnHandle, prompt: str) -> bool:
    """Only a coding thread of the person: a task without tools, a plain chat
    and a slash command are not conversations anyone looks for in another app."""
    return (
        getattr(handle.session, "surface", "") == "agent"
        and not getattr(handle, "tools_disabled", False)
        and not getattr(handle, "gateway_only", False)
        and not getattr(handle, "plain_system", "")
        and not opens_with_command(prompt)
    )


class VendorListing:
    """One turn's part in it; does nothing unless the turn starts the conversation."""

    def __init__(self, handle: TurnHandle, runner: str, prompt: str, *, fresh: bool) -> None:
        self._handle = handle
        self._runner = runner
        self._wanted = fresh and wants_listing(handle, prompt)
        self._opened: Any = None

    async def conversation(self, cwd: Path, resume: str | None) -> str | None:
        """The id the turn continues: ``resume``, or a conversation opened for it."""
        if not self._wanted or self._runner not in _OPENED:
            return resume
        store = getattr(self._handle.control_service, "store", None)
        if store is None:
            return resume
        session = self._handle.session
        stored = await asyncio.to_thread(store.get_session, session.session_id)
        title = str(getattr(stored, "title", "") or "")
        self._opened = await _OPENED[self._runner][0](cwd, title, model=session.model)
        return self._opened.id if self._opened is not None else resume

    def finish_plan(self, plan: CliPlan) -> None:
        if self._opened is not None:
            _OPENED[self._runner][1](plan, self._opened)

    def turn_ended(self, plan: CliPlan, conversation: str | None) -> None:
        """Hand the new conversation to the app, beside the turn's end."""
        if self._wanted and conversation and self._runner in _IMPORTED:
            work = _IMPORTED[self._runner](dict(plan.env), conversation)
            task = asyncio.create_task(work, name=f"vendor-listing-{self._runner}")
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)
