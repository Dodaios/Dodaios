"""Reattach and recover remotely running turns (provider clouds and detached SSH).

Turns that execute off the local machine — in Claude Cloud, Codex Cloud, or a
detached POSIX session on a connected SSH computer — keep running when the
Dodaios desktop app closes or the main computer shuts down. This module
provides:

* :func:`has_remote_turns_in_db`: cheap read-only SQLite check at app boot so
  reattachment wakes up after a cold reboot even with no local turn host.
* :func:`is_recoverable_cloud_session` / :func:`build_fallback_cloud_record`:
  capability-gated recovery for cloud turns whose tracker row is absent.
* :func:`resume_remote_turn`: dispatches ``claude_cloud``, ``codex_cloud``,
  and ``ssh_detached`` turns through the shared runner/translator pipeline.
* :func:`probe_legacy_restarted_cloud_turn`: checks whether a cloud thread
  previously sealed with ``APP_RESTARTED`` actually progressed or is still
  running in the cloud so opening the thread recovers it seamlessly.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import ACCOUNT_OVERRIDE, CliPlan
from dodaios.agent_chat.runner_cli.cloud import (
    cloud_capability,
    cloud_session_url,
    is_cloud_target,
)

log = logging.getLogger(__name__)


def has_remote_turns_in_db(db_path: str | Path) -> bool:
    """Cheap read-only check for pending remote/cloud turns in ``db_path``."""
    path = Path(db_path)
    if not path.is_file():
        return False
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "agent_chat_remote_turns" in tables:
            row = conn.execute("SELECT 1 FROM agent_chat_remote_turns LIMIT 1").fetchone()
            if row is not None:
                return True
        if {"agent_chat_sessions", "agent_chat_events"} <= tables:
            row = conn.execute(
                """
                SELECT 1
                FROM agent_chat_events e
                JOIN agent_chat_sessions s ON s.session_id = e.session_id
                WHERE e.kind = 'turn_started'
                  AND (s.computer_id = 'cloud' OR s.computer_id LIKE 'cloud:%')
                  AND COALESCE(s.vendor_session, '') != ''
                  AND NOT EXISTS (
                      SELECT 1
                      FROM agent_chat_events f
                      WHERE f.session_id = e.session_id
                        AND f.kind = 'turn_finished'
                        AND f.seq > e.seq
                  )
                LIMIT 1
                """
            ).fetchone()
            return row is not None
        return False
    except sqlite3.Error as exc:
        log.debug("agent chat: read-only remote turn probe skipped for %s: %s", path, exc)
        return False
    finally:
        if conn is not None:
            conn.close()


def is_recoverable_cloud_session(session: Any, runner: str) -> bool:
    """True when ``session`` targets a provider cloud with live reattachment."""
    if session is None:
        return False
    if not is_cloud_target(str(getattr(session, "computer_id", "") or "")):
        return False
    if not str(getattr(session, "vendor_session", "") or "").strip():
        return False
    cap = cloud_capability(runner)
    return bool(cap is not None and cap.supports_live_reattach)


def _turn_started_count(history: list[dict[str, Any]], target_turn_id: str) -> int:
    """Number of earlier ``turn_started`` events before ``target_turn_id``."""
    prior = 0
    for ev in history:
        if ev.get("kind") != "turn_started":
            continue
        tid = str((ev.get("payload") or {}).get("turn_id") or "")
        if tid == target_turn_id:
            break
        prior += 1
    return prior


def build_fallback_cloud_record(
    session: Any,
    runner: str,
    turn_id: str,
    started_ms: int,
    history: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Construct a best-effort remote-turn record when no tracker row was saved."""
    if not is_recoverable_cloud_session(session, runner):
        return None
    sid = str(session.vendor_session or "").strip()
    started_at = started_ms / 1000.0 if started_ms > 0 else time.time()
    if runner == "claude-cli":
        return {
            "kind": "claude_cloud",
            "state": {
                "runner": "claude-cli",
                "vendor_session": sid,
                "session_url": cloud_session_url("claude-cli", sid),
                "start_seq": 0,
                "last_seq": 0,
                "new_session": _turn_started_count(history, turn_id) == 0,
                "started_at": started_at,
                "fallback_locate": True,
            },
        }
    if runner == "codex-cli":
        return {
            "kind": "codex_cloud",
            "state": {
                "runner": "codex-cli",
                "vendor_session": sid,
                "used_wham": True,
                "parent_id": "",
                "submitted_id": "",
                "seen_worklog": 0,
                "language": "en",
                "cwd": str(getattr(session, "cwd", "") or ""),
                "started_at": started_at,
            },
        }
    return None


async def _locate_claude_fallback_state(
    handle: TurnHandle, state: dict[str, Any]
) -> dict[str, Any]:
    """Resolve ``start_seq`` when resuming a Claude Cloud turn without a tracker row."""
    from dodaios.agent_chat.runner_cli.claude_cloud_stream import (
        fetch_all_claude_events,
        load_claude_cloud_auth,
        locate_claude_turn_window,
    )

    sid = str(state.get("vendor_session") or "").strip()
    env = _rc._account_env("claude")
    auth = await asyncio.to_thread(load_claude_cloud_auth, env)
    if auth is None or not sid:
        return state
    envelopes = await fetch_all_claude_events(sid, auth, cancel=handle.cancel)
    if not envelopes:
        return state
    window = locate_claude_turn_window(envelopes, list(handle.history or ()), handle.turn_id)
    if window is None:
        return state
    start_seq, _matched = window
    return {
        **state,
        "start_seq": start_seq,
        "last_seq": start_seq,
        "fallback_locate": False,
    }


async def _emit_finished(
    handle: TurnHandle,
    *,
    status: str,
    started_at: float,
    usage: dict[str, int],
    cost_usd: float | None,
    error: str | None,
) -> None:
    await handle.emit(
        make_event(
            "turn_finished",
            {
                "turn_id": handle.turn_id,
                "status": status,
                "duration_ms": max(0, int((time.time() - started_at) * 1000)),
                "usage": usage,
                "error": error,
                "cost_usd": cost_usd,
            },
        )
    )


async def _resume_ssh_detached(
    handle: TurnHandle,
    state: dict[str, Any],
    *,
    wake: asyncio.Event | None = None,
) -> str | None:
    from dodaios.agent_chat import remote_thread_sync
    from dodaios.agent_chat.remote_cli_detached import attach_detached
    from dodaios.agent_chat.runner_cli.drive import _SHAPES, _TURN_TIMEOUT_S
    from dodaios.agent_chat.runner_cli.kimi import _kimi_session_after
    from dodaios.agentic_ide.remote import Placement

    runner = str(state.get("runner") or "")
    shape = str(state.get("shape") or "text")
    started_at = float(state.get("started_at") or time.time())
    computer_id = str(state.get("computer_id") or "")
    agent_id = str(state.get("placement_agent_id") or handle.session.session_id)
    cwd = Path(str(state.get("cwd") or handle.session.cwd or Path.home()))
    mutable = dict(state)

    def _on_ack(seq: int) -> None:
        if seq > int(mutable.get("acked_lines") or 0):
            mutable["acked_lines"] = seq
            hook = getattr(handle, "on_remote_turn", None)
            if callable(hook):
                try:
                    hook("ssh_detached", dict(mutable))
                except (OSError, RuntimeError, ValueError) as exc:
                    log.debug("remote detached resume ack failed: %s", exc)

    proc = attach_detached(mutable, on_ack=_on_ack, wake=wake)
    plan = CliPlan(
        argv=[],
        env={},
        stdin_text=None,
        shape=shape if shape in _SHAPES else "text",
        vendor_session=str(state.get("vendor_session") or "") or None,
        keep_stdin=bool(state.get("keep_stdin")),
        control_init="" if state.get("control") else None,
        discover=_kimi_session_after if state.get("discover") else None,
    )
    log.info(
        "agent chat %s: reattaching detached %s turn on %s (%.0f s old)",
        handle.turn_id,
        runner,
        computer_id,
        max(0.0, time.time() - started_at),
    )
    outcome = await _rc._drive_cli(
        handle,
        proc,
        plan,
        runner,
        cwd=cwd,
        started_at=started_at,
        placement=(computer_id, agent_id),
        tree=None,
        bridge=None,
        timeout_s=_TURN_TIMEOUT_S,
    )
    remote_folder = str(state.get("remote_folder") or "")
    if remote_folder and computer_id and not proc.detached and not proc.host_lost:
        moved = Placement(
            remote_folder=remote_folder,
            offload_snapshot=state.get("offload_snapshot"),
        )
        await remote_thread_sync.return_work(handle, computer_id, cwd, moved)
    await _emit_finished(
        handle,
        status=outcome.status,
        started_at=started_at,
        usage=outcome.usage,
        cost_usd=outcome.cost_usd,
        error=outcome.error,
    )
    return outcome.vendor_session


async def resume_remote_turn(
    handle: TurnHandle,
    record: dict[str, Any],
    *,
    wake: asyncio.Event | None = None,
) -> str | None:
    """Carry on a remotely running turn (cloud or detached SSH) to completion."""
    from dodaios.agent_chat.runner_cli.cloud_runner import (
        resume_claude_cloud_turn,
        resume_codex_cloud_turn,
    )

    kind = str(record.get("kind") or "")
    state = dict(record.get("state") or {})
    started_at = float(state.get("started_at") or time.time())
    token = ACCOUNT_OVERRIDE.set(str(getattr(handle.session, "account_id", "") or ""))
    try:
        if kind == "claude_cloud":
            if state.get("fallback_locate"):
                state = await _locate_claude_fallback_state(handle, state)
            res = await resume_claude_cloud_turn(handle, state, wake=wake)
            status, err, sid = res
            await _emit_finished(
                handle,
                status=status,
                started_at=started_at,
                usage=dict(getattr(res, "usage", ())),
                cost_usd=getattr(res, "cost_usd", None),
                error=err,
            )
            return sid
        if kind == "codex_cloud":
            res = await resume_codex_cloud_turn(handle, state, wake=wake)
            status, err, sid = res
            await _emit_finished(
                handle,
                status=status,
                started_at=started_at,
                usage=dict(getattr(res, "usage", ())),
                cost_usd=getattr(res, "cost_usd", None),
                error=err,
            )
            return sid
        if kind == "ssh_detached":
            return await _resume_ssh_detached(handle, state, wake=wake)
    finally:
        ACCOUNT_OVERRIDE.reset(token)
    raise ValueError(f"Unsupported remote turn kind: {kind!r}")


async def _probe_legacy_claude(
    session: Any,
    turn_id: str,
    started_at: float,
    history: list[dict[str, Any]],
) -> dict[str, Any] | None:
    from dodaios.agent_chat.runner_cli.claude_cloud_stream import (
        _parse_seq,
        fetch_all_claude_events,
        fetch_claude_cloud_status,
        load_claude_cloud_auth,
        locate_claude_turn_window,
    )

    sid = str(session.vendor_session or "").strip()
    env = _rc._account_env("claude")
    auth = await asyncio.to_thread(load_claude_cloud_auth, env)
    if auth is None or not sid:
        return None
    status_info = await asyncio.to_thread(fetch_claude_cloud_status, sid, env)
    status = status_info[0] if status_info is not None else ""
    envelopes = await fetch_all_claude_events(sid, auth)
    if envelopes is None:
        return None
    window = locate_claude_turn_window(envelopes, history, turn_id)
    if window is None:
        return None
    start_seq, last_matched_seq = window
    max_seq = max((_parse_seq(item.get("sequence_num")) for item in envelopes), default=0)
    has_unseen = max_seq > max(start_seq, last_matched_seq)
    still_active = status in ("running", "starting", "requires_action")
    if not (has_unseen or still_active):
        return None
    return {
        "kind": "claude_cloud",
        "state": {
            "runner": "claude-cli",
            "vendor_session": sid,
            "session_url": cloud_session_url("claude-cli", sid),
            "start_seq": start_seq,
            # Keep replay_upto at start_seq so _EventDedup skips already-stored
            # events while recovering any reasoning blocks an older build missed.
            "last_seq": start_seq,
            "new_session": _turn_started_count(history, turn_id) == 0,
            "started_at": started_at,
        },
    }


def _turn_already_has_answer(history: list[dict[str, Any]], turn_id: str) -> bool:
    for ev in history:
        if ev.get("kind") != "assistant_text":
            continue
        p = ev.get("payload") or {}
        if str(p.get("turn_id") or "") == turn_id and str(p.get("text") or "").strip():
            return True
    return False


async def _probe_legacy_codex(
    session: Any,
    turn_id: str,
    started_at: float,
    history: list[dict[str, Any]],
) -> dict[str, Any] | None:
    from dodaios.agent_chat.runner_cli.codex_cloud_wham import get_wham_task_details

    task_id = str(session.vendor_session or "").strip()
    if not task_id:
        return None
    env = _rc._account_env("codex")
    details = await asyncio.to_thread(
        get_wham_task_details, task_id, env=env, current_turn_only=True
    )
    if details is None:
        return None
    if details.state == "pending":
        recoverable = True
    elif details.state in ("ready", "applied", "failed"):
        recoverable = not _turn_already_has_answer(history, turn_id)
    else:
        recoverable = False
    if not recoverable:
        return None
    return {
        "kind": "codex_cloud",
        "state": {
            "runner": "codex-cli",
            "vendor_session": task_id,
            "used_wham": True,
            "parent_id": "",
            "submitted_id": "",
            "seen_worklog": 0,
            "language": "en",
            "cwd": str(getattr(session, "cwd", "") or ""),
            "started_at": started_at,
        },
    }


async def probe_legacy_restarted_cloud_turn(
    session: Any,
    runner: str,
    turn_id: str,
    started_ms: int,
    history: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return a resume record if a previously ``APP_RESTARTED`` cloud turn progressed."""
    if not is_recoverable_cloud_session(session, runner):
        return None
    started_at = started_ms / 1000.0 if started_ms > 0 else time.time()
    token = ACCOUNT_OVERRIDE.set(str(getattr(session, "account_id", "") or ""))
    try:
        if runner == "claude-cli":
            return await _probe_legacy_claude(session, turn_id, started_at, history)
        if runner == "codex-cli":
            return await _probe_legacy_codex(session, turn_id, started_at, history)
    finally:
        ACCOUNT_OVERRIDE.reset(token)
    return None
