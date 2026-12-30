"""Observe the normalized chat stream only while a delegated turn owns the seat.

One listener per chat service. A send arms exactly its own turn_started, before
the runner starts, without claiming a racing interactive send. Nothing is read
from disk by the listener. Only a new alert schedules work.
"""

from __future__ import annotations

import asyncio
import logging
import ntpath
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import cache
from itertools import islice
from typing import Any

from .scope_guard import normalize_path
from .self_checks import SHELL_TOOLS
from .senior_contracts import DriftAlert, DriftResolved, notice

log = logging.getLogger(__name__)
_sending: ContextVar[object | None] = ContextVar("delegated_send", default=None)
_MAX_CALLS = 128


@dataclass(frozen=True, slots=True)
class _Signals:
    command_of: Callable[[Any], str]
    diff_paths: Callable[[str, Any], list[str]]
    is_diff_tool: Callable[[str], bool]
    protected: Callable[[str], object]


@cache
def signals() -> _Signals:
    """Load runner adapters on the preflight worker, never on a startup path."""
    from dodaios.agent_chat.factory_orders import command_of, diff_paths, is_diff_tool
    from dodaios.self_build.code.judge import PROTECTED

    return _Signals(command_of, diff_paths, is_diff_tool, PROTECTED.search)


@dataclass(frozen=True)
class _Call:
    command: int | None = None
    loop: int | None = None
    edits: tuple[str, ...] = ()


def _edit_paths(name: str, args: Any) -> tuple[str, ...]:
    """Bound even a multi-file patch. No reason to copy edit contents."""
    if isinstance(args, dict):
        fields: dict[str, Any] = {
            k: v[:12000] for k, v in islice(args.items(), 64) if isinstance(v, str)
        }
        changes = args.get("changes")
        if isinstance(changes, list):
            fields["changes"] = [
                {"path": row["path"][:1024]} for row in changes[:24]
                if isinstance(row, dict) and isinstance(row.get("path"), str)
            ]
        args = fields
    elif isinstance(args, str):
        args = args[:12000]
    return tuple(signals().diff_paths(name, args)[:24])


def _small(args: Any) -> bool:
    """Only fingerprint a bounded amount of structured input on the chat loop."""
    remaining, chars = 128, 12000
    pending = [args]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            chars -= len(item)
            if chars < 0:
                return False
        elif isinstance(item, (list, dict)):
            remaining -= len(item)
            if remaining < 0:
                return False
            if isinstance(item, dict):
                pending.extend(item.keys())
                pending.extend(item.values())
            else:
                pending.extend(item)
    return True


def _call(agent: str, payload: dict[str, Any]) -> _Call:
    """Keep local fingerprints, never raw arguments, command lines or output."""
    name = str(payload.get("name") or "").rsplit("__", 1)[-1].lower()
    args = payload.get("input")
    tools = signals()
    if tools.is_diff_tool(name):
        return _Call(edits=_edit_paths(name, args))
    if not name or not args or not _small(args):
        return _Call()
    command = tools.command_of(args)
    if isinstance(args, dict):
        if not command and name in SHELL_TOOLS:
            command = tools.command_of({"command": args.get("CommandLine") or args.get("input")})
        if command:
            cwd = args.get("cwd") or args.get("workdir") or args.get("Cwd")
            return _Call(command=hash((agent, str(cwd), command)))
    # A wait or status check can quite legitimately repeat the same answer.
    if any(key in name for key in ("wait", "status", "poll", "stdin")):
        return _Call()
    return _Call(loop=hash((agent, name, repr(args))))


def _matches(path: str, paths: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in paths)


@dataclass
class _Turn:
    run_id: str
    session_id: str
    lead: str
    folder: str
    paths: tuple[str, ...]
    excluded: tuple[str, ...]
    turn_id: str = ""
    subdir: str = ""
    completed: bool = False
    calls: dict[tuple[str, str], _Call | None] = field(default_factory=dict)
    failure: int | None = None
    failures: int = 0
    loop: int | None = None
    repeats: int = 0
    outside: int = 0
    examples: list[str] = field(default_factory=list)
    reported: set[str] = field(default_factory=set)
    latest: DriftAlert | None = None

    def _outside(self, raw: str) -> bool:
        if self.subdir and not ntpath.isabs(raw):
            raw = f"{self.subdir}/{raw}"
        if not self.folder and ntpath.isabs(raw):
            return False
        path = normalize_path(raw, self.folder)
        if not path:
            # Unknown syntax (e.g. a dynamic route) is not evidence of
            # drift. Never include a path from outside the checkout.
            parts = raw.replace("\\", "/").split("/")
            return ntpath.isabs(raw) or any(p in {"..", ".git", ".worktrees"} for p in parts)
        windows = os.name == "nt" or bool(ntpath.splitdrive(self.folder)[0])
        key = path.casefold() if windows else path
        if _matches(key, self.excluded) or _matches(key, (".ssh",)):
            outside = True
        elif self.paths:
            outside = not _matches(key, self.paths)
        else:
            outside = bool(signals().protected(path))
        if outside and len(self.examples) < 3 and path not in self.examples:
            self.examples.append(path[:240])
        return outside

    def _result(self, call: _Call, payload: dict[str, Any]) -> DriftAlert | None:
        code = payload.get("exit_code")
        failed = bool(payload.get("is_error")) or (type(code) is int and code != 0)
        if call.command is not None and failed:
            self.failures = self.failures + 1 if call.command == self.failure else 1
            self.failure = call.command
            if self.failures == 3:
                return DriftAlert(
                    self.run_id, self.session_id, self.turn_id, "repeated_failure", self.failures
                )
        elif not failed and (call.edits or call.command is not None):
            self.failure = None
        output = payload.get("output")
        if call.loop is not None and isinstance(output, str) and len(output) <= 20000:
            signature = hash((call.loop, failed, output))
            self.repeats = self.repeats + 1 if signature == self.loop else 1
            self.loop = signature
            if self.repeats == 6:
                return DriftAlert(
                    self.run_id, self.session_id, self.turn_id, "stalled_tool", self.repeats
                )
        else:
            self.loop = None
        if not failed and any(self._outside(path) for path in call.edits):
            self.outside += 1
            if self.outside == 2:
                return DriftAlert(
                    self.run_id, self.session_id, self.turn_id,
                    "outside_scope", self.outside, tuple(self.examples),
                )
        return None

    def observe(self, kind: str, payload: dict[str, Any]) -> DriftAlert | None:
        call_id = str(payload.get("call_id") or "")
        if not call_id:
            return None
        agent = str(payload.get("agent_id") or "")
        key = (agent, call_id)
        if kind == "tool_call" and key not in self.calls:
            if len(self.calls) >= _MAX_CALLS:
                del self.calls[next(iter(self.calls))]
            self.calls[key] = _call(agent, payload)
        elif kind == "tool_result" and (call := self.calls.get(key)) is not None:
            self.calls[key] = None  # duplicate call or result for the same id
            return self._result(call, payload)
        return None


class _Supervisor:
    def __init__(self, service: Any) -> None:
        self.service = service
        self.pending: dict[object, _Turn] = {}
        self.active: dict[str, _Turn] = {}
        self.runs: dict[str, _Turn] = {}
        self.tasks: set[asyncio.Task[None]] = set()
        service.add_event_listener(self.on_event)

    def drop(self, turn: _Turn) -> None:
        if self.active.get(turn.session_id) is turn:
            del self.active[turn.session_id]
            del self.runs[turn.run_id]
            if turn.latest and turn.latest.actions:
                resolved = DriftResolved(turn.run_id, turn.session_id, turn.turn_id)
                task = asyncio.create_task(self._post(turn.lead, notice(resolved)))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

    async def _post(self, lead: str, payload: dict[str, Any]) -> None:
        try:
            await self.service.post_notice(lead, payload)
        except Exception:  # broad-except: a delivery error cannot abort a worker
            log.warning("Could not post a delegated run alert", exc_info=True)

    def _start(self, sid: str, tid: str, cwd: str) -> None:
        turn = self.active.get(sid)
        if turn and turn.turn_id != tid:
            self.drop(turn)
        new = self.pending.get(_sending.get())
        if new and new.session_id == sid and tid and not new.turn_id:
            new.turn_id = tid
            new.folder = new.folder or cwd
            new.subdir = normalize_path(cwd, new.folder)
            self.active[sid] = self.runs[new.run_id] = new

    def on_event(self, sid: str, event: dict[str, Any]) -> None:
        kind = event.get("kind")
        turn = self.active.get(sid)
        if not turn and kind != "turn_started":
            return
        payload = event.get("payload") or {}
        tid = payload.get("turn_id")
        if kind == "turn_started":
            self._start(sid, str(tid or ""), str(payload.get("cwd") or ""))
            return
        if not turn or (tid and tid != turn.turn_id):
            return
        if kind in {"conversation_cleared", "turn_finished", "error"} or (
            kind == "user_message" and not payload.get("author")
        ):
            turn.completed = kind == "turn_finished"
            self.drop(turn)
        elif tid and kind in {"tool_call", "tool_result"}:
            alert = turn.observe(kind, payload)
            if alert and alert.reason not in turn.reported:
                turn.reported.add(alert.reason)
                task = asyncio.create_task(self._notify(turn, alert))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

    async def _notify(self, turn: _Turn, alert: DriftAlert) -> None:
        actions = []
        sid = turn.session_id
        if callable(getattr(self.service, "cancel", None)):
            actions.append("pause")
        can_steer = getattr(self.service, "can_steer", None)
        if callable(can_steer):
            try:
                if await asyncio.to_thread(can_steer, sid):
                    actions.append("steer")
            except Exception:  # broad-except: a runner may not expose steering
                log.warning("Could not check steering capability", exc_info=True)
        if self.active.get(sid) is not turn:
            if turn.completed:
                await self._post(turn.lead, notice(alert))
            return
        # Open the worker's existing picker. A manual switch itself
        # requires the turn to stop and remains subject to access checks.
        running = getattr(self.service, "running_turn_id", None)
        if callable(running) and running(sid) == turn.turn_id:
            actions.append("switch_model")
        else:
            actions.clear()
        turn.latest = replace(alert, actions=tuple(actions))
        await self._post(turn.lead, notice(turn.latest))


@contextmanager
def watching(
    service: Any,
    *,
    run_id: str,
    session_id: str,
    lead_session_id: str,
    folder: str,
    paths: tuple[str, ...] = (),
    excluded: tuple[str, ...] = (),
) -> Iterator[None]:
    """Wrap one service.send. Failed and cancelled sends leave no observer."""
    if (
        not run_id or not lead_session_id or session_id == lead_session_id
        or not callable(getattr(service, "add_event_listener", None))
    ):
        yield
        return
    supervisor = getattr(service, "_live_watch", None)
    if supervisor is None:
        supervisor = service._live_watch = _Supervisor(service)
    if os.name == "nt" or ntpath.splitdrive(folder)[0]:
        paths = tuple(p.casefold() for p in paths)
        excluded = tuple(p.casefold() for p in excluded)
    turn = _Turn(run_id, session_id, lead_session_id, folder, paths, excluded)
    key = object()
    supervisor.pending[key] = turn
    token = _sending.set(key)
    try:
        yield
    except BaseException:  # broad-except: clean up even on cancelled sends and propagate
        supervisor.drop(turn)
        raise
    finally:
        _sending.reset(token)
        del supervisor.pending[key]


def release(service: Any, run_id: str) -> None:
    """Optional early release, called on the chat loop on a verdict or supersession."""
    supervisor = getattr(service, "_live_watch", None)
    if supervisor and (turn := supervisor.runs.get(run_id)):
        supervisor.drop(turn)


def latest(service: Any, run_id: str) -> DriftAlert | None:
    """A read-only snapshot for job status, available until this turn closes."""
    supervisor = getattr(service, "_live_watch", None)
    turn = supervisor.runs.get(run_id) if supervisor else None
    return turn.latest if turn else None


def allows(
    service: Any, run_id: str, session_id: str, turn_id: str, action: str, lead_session_id: str
) -> bool:
    """Check a live notice action on the chat loop immediately before dispatch."""
    supervisor = getattr(service, "_live_watch", None)
    turn = supervisor.runs.get(run_id) if supervisor else None
    return bool(
        turn and turn.latest and turn.session_id == session_id and turn.turn_id == turn_id
        and turn.lead == lead_session_id and action in turn.latest.actions
        and service.running_turn_id(session_id) == turn_id
    )
