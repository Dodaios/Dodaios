"""Native coding-CLI title tracking during and right after a turn.

Coding threads never generate their own title inside Dodaios; they only collect
native titles emitted by the CLI (ACP ``session_info_update``, Claude Code's
``generate_session_title`` control response / ``session_title_changed`` system
line, or disk-backed CLI stores) and broadcast them via ``session_updated``.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any, Final

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import _CLAUDE_CODE_RUNNERS, CliPlan, log
from dodaios.agent_chat.runner_cli.claude import (
    CLAUDE_TITLE_REQUEST_PREFIX,
    claude_reported_title,
    claude_title_request,
    clean_claude_title_description,
)
from dodaios.core.native_title import clean_native_title

#: When Claude Code answers a brand-new coding thread before its parallel
#: ``generate_session_title`` control call returns, wait up to this long before
#: closing stdin so fast turns still receive their native title.
_CLAUDE_TITLE_GRACE_S: Final[float] = 3.0

#: One delayed disk recheck after a local coding thread ends unnamed — catches
#: CLIs (e.g. Grok Build, OpenCode) that flush their native title shortly after
#: process exit.
_LATE_TITLE_RECHECK_S: Final[float] = 2.5

#: Strong references to in-flight delayed disk-title recheck tasks.
_LATE_TITLE_TASKS: set[asyncio.Task[None]] = set()


class _CliTitleTracker:
    """Per-turn coordinator for Claude Code / GLM native title requests and grace waits."""

    __slots__ = ("kept", "desc", "req_id", "sent", "pending", "grace")

    def __init__(
        self,
        handle: TurnHandle,
        session: Any,
        plan: CliPlan,
        runner: str,
        *,
        title_prompt: str,
        is_identity: bool,
    ) -> None:
        self.kept: list[str] = [clean_native_title(getattr(session, "cli_title", ""))]
        store = getattr(handle.control_service, "store", None)
        is_auto = getattr(store, "title_is_automatic", None)
        can_request = (
            runner in _CLAUDE_CODE_RUNNERS
            and plan.control_init is not None
            and plan.keep_stdin
            and plan.acp is None
            and not is_identity
            and getattr(session, "surface", "") == "agent"
            and not self.kept[0]
            and (not callable(is_auto) or bool(is_auto(session)))
        )
        self.desc: str = clean_claude_title_description(title_prompt) if can_request else ""
        self.req_id: str = f"{CLAUDE_TITLE_REQUEST_PREFIX}{handle.turn_id}"
        self.sent: bool = False
        self.pending: bool = False
        self.grace: asyncio.TimerHandle | None = None

    def cancel(self) -> None:
        if self.grace is not None:
            self.grace.cancel()
            self.grace = None

    def finish_wait(self, note_settled: Callable[[], None]) -> None:
        self.cancel()
        if self.pending:
            self.pending = False
            note_settled()

    def on_replay_control(self, obj: dict[str, Any], state: Any) -> None:
        if obj.get("type") != "control_response":
            return
        matched, reported = claude_reported_title(obj)
        if not matched:
            return
        self.sent = True
        self.pending = False
        if reported:
            state.cli_title = reported

    async def on_control_response(
        self,
        obj: dict[str, Any],
        state: Any,
        handle: TurnHandle,
        session: Any,
        note_settled: Callable[[], None],
        on_handshake: Callable[[dict[str, Any]], None] | None = None,
    ) -> bool:
        """Handle a ``control_response`` for our title request; else call ``on_handshake``."""
        matched, reported = claude_reported_title(obj, self.req_id)
        if not matched:
            if on_handshake is not None:
                on_handshake(obj)
            return False
        if reported:
            state.cli_title = reported
            await _sync_cli_title(handle, session, self.kept, reported)
        self.finish_wait(note_settled)
        return True

    async def maybe_request(
        self, obj: dict[str, Any], write_stdin: Callable[[str], Awaitable[bool]]
    ) -> None:
        if (
            self.sent
            or not self.desc
            or self.kept[0]
            or obj.get("type") not in ("system", "stream_event", "assistant")
        ):
            return
        self.sent = True
        if await write_stdin(claude_title_request(self.req_id, self.desc, persist=True)):
            self.pending = True

    def should_hold_stdin(
        self,
        *,
        stdin_outlives_result: bool,
        cancelled: bool,
        proc: Any,
        note_settled: Callable[[], None],
    ) -> bool:
        """Arm the short post-result grace timer while our Claude title call is in flight."""
        if not (
            self.pending
            and not self.kept[0]
            and stdin_outlives_result
            and _rc._CLAUDE_TITLE_GRACE_S > 0
            and not cancelled
            and proc.returncode is None
            and proc.stdin is not None
            and not proc.stdin.is_closing()
        ):
            return False
        if self.grace is None:
            self.grace = asyncio.get_running_loop().call_later(
                _rc._CLAUDE_TITLE_GRACE_S, self.finish_wait, note_settled
            )
        return True


async def _sync_cli_title(
    handle: TurnHandle, session: Any, kept_title: list[str], candidate: Any
) -> None:
    """Persist and broadcast a native CLI title once it arrives."""
    named = clean_native_title(candidate)
    if not named or named == kept_title[0]:
        return
    store = getattr(handle.control_service, "store", None)
    set_cli = getattr(store, "set_cli_title", None)
    if callable(set_cli) and not set_cli(session.session_id, named):
        return
    kept_title[0] = named
    await handle.emit(make_event("session_updated", {"cli_title": named}))


def _schedule_late_cli_title(
    control_service: Any,
    session_id: str,
    agent: str,
    vendor_session: str,
    account_id: str,
) -> None:
    """Recheck disk once shortly after a turn ends for CLIs that flush titles late."""
    store = getattr(control_service, "store", None)
    emit = getattr(control_service, "_emit", None)
    if store is None or not callable(emit):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError as exc:
        log.debug("agent chat %s: late CLI title skipped (no event loop: %s)", session_id, exc)
        return

    async def _recheck() -> None:
        try:
            await asyncio.sleep(_rc._LATE_TITLE_RECHECK_S)
            from dodaios.agentic_ide import cli_title as _cli_title

            title = await asyncio.to_thread(
                _cli_title.read_session_title_now, agent, vendor_session, account_id
            )
            if not title:
                return
            if store.set_cli_title(session_id, title):
                await emit(session_id, make_event("session_updated", {"cli_title": title}))
        except asyncio.CancelledError:
            raise
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
            log.debug("agent chat %s: late CLI title check failed: %s", session_id, exc)

    task = loop.create_task(_recheck())
    _LATE_TITLE_TASKS.add(task)
    task.add_done_callback(_LATE_TITLE_TASKS.discard)


async def _finish_cli_title(
    handle: TurnHandle,
    session: Any,
    kept_title: list[str],
    state: Any,
    vendor_session: str | None,
    *,
    local: bool,
) -> None:
    """Emit any final native title or read disk-backed native CLI titles at turn end."""
    live_title = clean_native_title(getattr(state, "cli_title", ""))
    if live_title:
        await _sync_cli_title(handle, session, kept_title, live_title)
        return
    if not vendor_session or not local or getattr(session, "surface", "") != "agent":
        return
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.agentic_ide import cli_title as _cli_title

    prow = provider_row(session.provider)
    agent = prow.agent if prow is not None else ""
    if agent not in _cli_title.THREAD_AGENTS:
        return
    disk_title = await asyncio.to_thread(
        _cli_title.read_session_title_now, agent, vendor_session, session.account_id
    )
    if disk_title:
        await _sync_cli_title(handle, session, kept_title, disk_title)
        return
    if not kept_title[0] and _rc._LATE_TITLE_RECHECK_S > 0:
        _schedule_late_cli_title(
            handle.control_service,
            session.session_id,
            agent,
            vendor_session,
            session.account_id,
        )
