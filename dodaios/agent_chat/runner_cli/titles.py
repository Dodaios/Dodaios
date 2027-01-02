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
from dodaios.agent_chat.events import make_event, shown_text
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import _CLAUDE_CODE_RUNNERS, CliPlan, log
from dodaios.agent_chat.runner_cli.claude import (
    CLAUDE_TITLE_REQUEST_PREFIX,
    claude_reported_title,
    claude_title_request,
    clean_claude_title_description,
)
from dodaios.agent_chat.runner_cli.title_writes import persist_title
from dodaios.core.native_title import clean_native_title

#: Coding agents whose CLI (or native title hook) generates a native session
#: title automatically during a headless turn. Runners outside this set (e.g.
#: DeepSeek Harness, Kimi headless, Antigravity print mode, custom CLIs, API
#: providers) still pick up disk titles if written, without showing a prolonged
#: pending-title skeleton while running.
AUTO_NATIVE_TITLE_AGENTS: Final[frozenset[str]] = frozenset(
    {"claude", "glm", "codex", "grok-build", "opencode", "cursor", "devin"}
)

#: Maximum time (seconds) an opening turn keeps the title skeleton active while
#: waiting for a native title. After this window, the stored title becomes
#: visible while background watchers keep listening quietly for late titles.
_TITLE_PENDING_TIMEOUT_S: Final[float] = 20.0

#: When Claude Code answers a brand-new coding thread before its parallel
#: ``generate_session_title`` control call returns, wait up to this long before
#: closing stdin so fast turns still receive their native title.
_CLAUDE_TITLE_GRACE_S: Final[float] = 3.0

#: One delayed disk recheck after a local coding thread ends unnamed — catches
#: CLIs (e.g. Grok Build, OpenCode) that flush their native title shortly after
#: process exit.
_LATE_TITLE_RECHECK_S: Final[float] = 2.5

#: Strong references to in-flight delayed disk-title / native-title tasks.
_LATE_TITLE_TASKS: set[asyncio.Task[None]] = set()

#: In-flight background native-title / late-disk-recheck refcounts per session.
_PENDING_TITLE_COUNTS: dict[str, int] = {}

#: Sessions whose native title attempt for the current turn already settled empty.
_TITLE_SETTLED_SESSIONS: set[str] = set()

#: Mid-turn disk-title polling cadence (seconds) for disk-backed coding CLIs.
_MID_TURN_DISK_POLL_DELAYS_S: Final[tuple[float, ...]] = (1.0, 2.0, 3.0, 5.0, 8.0, 12.0)
_MID_TURN_DISK_POLL_STEADY_S: Final[float] = 15.0
#: Reads after which a mid-turn watcher that has kept no title gives up: the
#: ramp above plus about five minutes at the steady cadence. A CLI that has
#: named nothing by then names its session rarely, and the turn-end read
#: (:func:`_finish_cli_title`) and the thread list's own reader still pick a
#: later title up; polling every thread's record for a whole long turn made
#: background work grow with the number of agents (ADR-0049).
_MID_TURN_DISK_MAX_READS: Final[int] = len(_MID_TURN_DISK_POLL_DELAYS_S) + 18


def is_title_pending(session_id: str) -> bool:
    """Return True while an async native-title or late disk-recheck task is in flight."""
    return _PENDING_TITLE_COUNTS.get(session_id, 0) > 0


def is_title_settled(session_id: str) -> bool:
    """Return True when the active turn's native title attempt already finished empty."""
    return session_id in _TITLE_SETTLED_SESSIONS


def mark_title_settled(session_id: str) -> None:
    _TITLE_SETTLED_SESSIONS.add(session_id)


def clear_title_settled(session_id: str) -> None:
    _TITLE_SETTLED_SESSIONS.discard(session_id)


def _mark_title_pending(session_id: str) -> None:
    _TITLE_SETTLED_SESSIONS.discard(session_id)
    _PENDING_TITLE_COUNTS[session_id] = _PENDING_TITLE_COUNTS.get(session_id, 0) + 1


def _clear_title_pending(session_id: str) -> None:
    remaining = _PENDING_TITLE_COUNTS.get(session_id, 0) - 1
    if remaining <= 0:
        _PENDING_TITLE_COUNTS.pop(session_id, None)
    else:
        _PENDING_TITLE_COUNTS[session_id] = remaining


def _opening_title_prompt(handle: TurnHandle, session: Any, fallback: str) -> str:
    """Resolve the topic prompt for naming an unnamed coding thread.

    On a resumed unnamed thread whose latest turn is a short follow-up (e.g.
    ``"continue"``), prefer the thread's opening user message so the generated
    native title reflects the thread's actual topic.
    """
    msg_count = int(getattr(session, "message_count", 0) or 0)
    if msg_count > 1:
        for ev in getattr(handle, "history", None) or ():
            if isinstance(ev, dict) and ev.get("kind") == "user_message":
                first = clean_claude_title_description(shown_text(ev.get("payload") or {}))
                if first:
                    return first
                break
        stored_opener = clean_claude_title_description(str(getattr(session, "title", "") or ""))
        if stored_opener:
            return stored_opener
    return clean_claude_title_description(fallback)


def _resolve_disk_agent(session: Any, *, base_eligible: bool, local: bool) -> str:
    if not (base_eligible and local):
        return ""
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.agentic_ide import cli_title as _cli_title

    prow = provider_row(getattr(session, "provider", ""))
    agent = prow.agent if prow is not None else ""
    return agent if agent in _cli_title.THREAD_AGENTS else ""


def _is_pending_eligible(
    session: Any, *, base_eligible: bool, disk_agent: str, can_claude: bool, can_native: bool
) -> bool:
    if not base_eligible or int(getattr(session, "message_count", 0) or 0) > 1:
        return False
    return disk_agent in AUTO_NATIVE_TITLE_AGENTS or can_claude or can_native


class _CliTitleTracker:
    """Per-turn coordinator for Claude Code / GLM and native CLI title requests."""

    __slots__ = (
        "kept",
        "desc",
        "req_id",
        "sent",
        "pending",
        "grace",
        "native_fn",
        "record_fn",
        "async_sent",
        "handle",
        "session",
        "vendor_session",
        "generated_title",
        "recorded_vendor",
        "disk_agent",
        "disk_task",
        "pending_eligible",
        "pending_timer",
    )

    def __init__(
        self,
        handle: TurnHandle,
        session: Any,
        plan: CliPlan,
        runner: str,
        *,
        title_prompt: str,
        is_identity: bool,
        local: bool = True,
    ) -> None:
        self.kept: list[str] = [clean_native_title(getattr(session, "cli_title", ""))]
        self.handle = handle
        self.session = session
        self.vendor_session: str = str(
            getattr(session, "vendor_session", "") or plan.vendor_session or ""
        )
        self.generated_title: str = ""
        self.recorded_vendor: bool = False
        store = getattr(handle.control_service, "store", None)
        is_auto = getattr(store, "title_is_automatic", None)
        base_eligible = (
            not is_identity
            and getattr(session, "surface", "") == "agent"
            and not self.kept[0]
            and (not callable(is_auto) or bool(is_auto(session)))
        )
        eligible = plan.acp is None and base_eligible
        can_claude = (
            eligible
            and runner in _CLAUDE_CODE_RUNNERS
            and plan.control_init is not None
            and plan.keep_stdin
        )
        can_native = eligible and callable(plan.native_title)
        self.desc: str = (
            _opening_title_prompt(handle, session, title_prompt)
            if (can_claude or can_native)
            else ""
        )
        self.req_id: str = f"{CLAUDE_TITLE_REQUEST_PREFIX}{handle.turn_id}"
        self.sent: bool = not can_claude
        self.pending: bool = False
        self.grace: asyncio.TimerHandle | None = None
        self.native_fn = plan.native_title if can_native else None
        self.record_fn = plan.record_title if callable(plan.record_title) else None
        self.async_sent: bool = False
        self.disk_agent: str = _resolve_disk_agent(
            session, base_eligible=base_eligible, local=local
        )
        self.disk_task: asyncio.Task[None] | None = None
        self.pending_eligible: bool = _is_pending_eligible(
            session,
            base_eligible=base_eligible,
            disk_agent=self.disk_agent,
            can_claude=can_claude,
            can_native=can_native,
        )
        self.pending_timer: asyncio.TimerHandle | None = None

    def start(self) -> None:
        """Start any immediate native title call and disk watcher as soon as the turn opens."""
        clear_title_settled(str(self.session.session_id))
        if self.pending_eligible and _TITLE_PENDING_TIMEOUT_S > 0:
            self._arm_pending_timer()
        if self.native_fn is not None and not self.async_sent:
            self._spawn_native_title()
        if self.vendor_session:
            self._ensure_disk_watcher()

    def _arm_pending_timer(self) -> None:
        if self.pending_timer is not None or self.kept[0]:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            log.debug(
                "agent chat %s: pending-title timeout skipped (no loop: %s)",
                self.session.session_id,
                exc,
            )
            return
        self.pending_timer = loop.call_later(_TITLE_PENDING_TIMEOUT_S, self._on_pending_timeout)

    def _on_pending_timeout(self) -> None:
        self.pending_timer = None
        if self.kept[0]:
            return
        session_id = str(self.session.session_id)
        if is_title_settled(session_id):
            return
        mark_title_settled(session_id)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            log.debug(
                "agent chat %s: pending-title timeout emit skipped (no loop: %s)",
                session_id,
                exc,
            )
            return
        task = loop.create_task(self._emit_pending_cleared(session_id))
        _LATE_TITLE_TASKS.add(task)
        task.add_done_callback(_LATE_TITLE_TASKS.discard)

    async def _emit_pending_cleared(self, session_id: str) -> None:
        if self.kept[0]:
            return
        try:
            await self.handle.emit(make_event("session_updated", {"title_pending": False}))
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("agent chat %s: title_pending clear failed: %s", session_id, exc)

    def note_vendor_session(self, vendor_session: str | None) -> None:
        """Record a newly observed vendor session id and start mid-turn disk watching."""
        sid = (vendor_session or "").strip()
        if not sid:
            return
        self.vendor_session = sid
        self._ensure_disk_watcher()

    def _ensure_disk_watcher(self) -> None:
        if (
            self.disk_task is not None
            or not self.disk_agent
            or not self.vendor_session
            or self.kept[0]
        ):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            log.debug(
                "agent chat %s: mid-turn disk title watch skipped (no loop: %s)",
                self.session.session_id,
                exc,
            )
            return
        agent = self.disk_agent
        account_id = str(getattr(self.session, "account_id", "") or "")

        async def _watch() -> None:
            from dodaios.agentic_ide import cli_title as _cli_title

            step = 0
            try:
                while not self.kept[0] and step < _MID_TURN_DISK_MAX_READS:
                    delay = (
                        _MID_TURN_DISK_POLL_DELAYS_S[step]
                        if step < len(_MID_TURN_DISK_POLL_DELAYS_S)
                        else _MID_TURN_DISK_POLL_STEADY_S
                    )
                    step += 1
                    await asyncio.sleep(delay)
                    if self.kept[0] or not self.vendor_session:
                        return
                    title = await asyncio.to_thread(
                        _cli_title.read_session_title_now,
                        agent,
                        self.vendor_session,
                        account_id,
                    )
                    if title:
                        await _sync_cli_title(self.handle, self.session, self.kept, title)
                        if self.kept[0]:
                            return
                if not self.kept[0]:
                    log.debug(
                        "agent chat %s: mid-turn disk title watch stopped after %d reads; "
                        "the turn-end read takes over",
                        self.session.session_id,
                        step,
                    )
                    session_id = str(self.session.session_id)
                    if self.pending_eligible and not is_title_settled(session_id):
                        mark_title_settled(session_id)
                        await self._emit_pending_cleared(session_id)
            except asyncio.CancelledError:
                raise
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                log.debug(
                    "agent chat %s: mid-turn disk title watch failed: %s",
                    self.session.session_id,
                    exc,
                )

        self.disk_task = loop.create_task(_watch())

    def cancel(self) -> None:
        if self.grace is not None:
            self.grace.cancel()
            self.grace = None
        if self.pending_timer is not None:
            self.pending_timer.cancel()
            self.pending_timer = None
        if self.disk_task is not None:
            self.disk_task.cancel()
            self.disk_task = None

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
        elif not self.kept[0]:
            session_id = str(session.session_id)
            if not is_title_settled(session_id):
                mark_title_settled(session_id)
                await self._emit_pending_cleared(session_id)
        self.finish_wait(note_settled)
        return True

    def _spawn_native_title(self) -> None:
        if self.async_sent or self.native_fn is None or not self.desc or self.kept[0]:
            return
        self.async_sent = True
        native_fn = self.native_fn
        prompt = self.desc

        session_id = str(self.session.session_id)

        async def _run() -> None:
            found = False
            try:
                title = clean_native_title(await asyncio.to_thread(native_fn, prompt))
                if not title:
                    return
                self.generated_title = title
                await _sync_cli_title(self.handle, self.session, self.kept, title)
                found = bool(self.kept[0])
                await self.record_if_ready(self.vendor_session)
            except asyncio.CancelledError:
                raise
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                log.debug(
                    "agent chat %s: native CLI title failed: %s", self.session.session_id, exc
                )
            finally:
                _clear_title_pending(session_id)
                if not found and not self.kept[0] and not is_title_pending(session_id):
                    mark_title_settled(session_id)
                    try:
                        await self.handle.emit(
                            make_event("session_updated", {"title_pending": False})
                        )
                    except (OSError, RuntimeError, ValueError) as exc:
                        log.debug(
                            "agent chat %s: title_pending clear failed: %s", session_id, exc
                        )

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            log.debug(
                "agent chat %s: native title skipped (no loop: %s)", self.session.session_id, exc
            )
            return
        _mark_title_pending(session_id)
        task = loop.create_task(_run())
        _LATE_TITLE_TASKS.add(task)
        task.add_done_callback(_LATE_TITLE_TASKS.discard)

    async def record_if_ready(self, vendor_session: str | None) -> None:
        """Persist a generated native title into the CLI index once the session id is known."""
        sid = (vendor_session or "").strip()
        if sid:
            self.vendor_session = sid
        if (
            self.recorded_vendor
            or self.record_fn is None
            or not self.vendor_session
            or not self.generated_title
        ):
            return
        self.recorded_vendor = True
        try:
            await asyncio.to_thread(self.record_fn, self.vendor_session, self.generated_title)
        except (OSError, ValueError, RuntimeError) as exc:
            log.debug("agent chat %s: record native title failed: %s", self.session.session_id, exc)

    async def maybe_request(
        self, obj: dict[str, Any], write_stdin: Callable[[str], Awaitable[bool]]
    ) -> None:
        for key in ("thread_id", "session_id", "sessionID", "conversation_id"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                self.note_vendor_session(val)
                break
        if self.native_fn is not None and not self.async_sent:
            self._spawn_native_title()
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
    if callable(set_cli) and not await persist_title(set_cli, session.session_id, named):
        return
    kept_title[0] = named
    clear_title_settled(str(session.session_id))
    await handle.emit(make_event("session_updated", {"cli_title": named, "title_pending": False}))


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
        updated = False
        try:
            await asyncio.sleep(_rc._LATE_TITLE_RECHECK_S)
            from dodaios.agentic_ide import cli_title as _cli_title

            title = await asyncio.to_thread(
                _cli_title.read_session_title_now, agent, vendor_session, account_id
            )
            if title and await persist_title(store.set_cli_title, session_id, title):
                updated = True
                await emit(
                    session_id,
                    make_event("session_updated", {"cli_title": title, "title_pending": False}),
                )
        except asyncio.CancelledError:
            raise
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
            log.debug("agent chat %s: late CLI title check failed: %s", session_id, exc)
        finally:
            _clear_title_pending(session_id)
            if not updated and not is_title_pending(session_id):
                mark_title_settled(session_id)
                try:
                    await emit(session_id, make_event("session_updated", {"title_pending": False}))
                except (OSError, RuntimeError, ValueError) as exc:
                    log.debug("agent chat %s: title_pending clear failed: %s", session_id, exc)

    _mark_title_pending(session_id)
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
    tracker: _CliTitleTracker | None = None,
) -> None:
    """Emit any final native title or read disk-backed native CLI titles at turn end."""
    if tracker is not None:
        await tracker.record_if_ready(vendor_session)
    live_title = clean_native_title(getattr(state, "cli_title", ""))
    if live_title:
        await _sync_cli_title(handle, session, kept_title, live_title)
        return
    if tracker is not None and tracker.generated_title:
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
    if (
        not kept_title[0]
        and agent in AUTO_NATIVE_TITLE_AGENTS
        and int(getattr(session, "message_count", 0) or 0) <= 1
        and not (tracker is not None and tracker.async_sent)
        and _rc._LATE_TITLE_RECHECK_S > 0
    ):
        _schedule_late_cli_title(
            handle.control_service,
            session.session_id,
            agent,
            vendor_session,
            session.account_id,
        )
