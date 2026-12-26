"""Read task lifecycle evidence off the event loop, independently of TUI paint.

Silence is not a completion event. Records from a different process, account,
or earlier submission must never finish the current job. Unsupported or missing
records remain unknown; they do not manufacture a stop.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from . import agent_transcript

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .claude_waits import ClaudeWaits

MAX_TAIL_BYTES = 512_000
FRESH_S = 6.0
#: States a turn's timing record does not overrule.
_UNSETTLED = frozenset({"stopped", "failed", "asking"})


@dataclass(frozen=True)
class Evidence:
    state: str = "unknown"
    at: float = 0.0
    checked_at: float = 0.0
    # The last lifecycle state recorded BEFORE the current submission. Never
    # the state of the current job; it only tells a submission that started
    # no turn (an empty Enter, a slash command) after a finished one apart
    # from a pane with no history at all.
    before: str = ""
    # What the agent has open, for a CLI whose record tells (Claude Code).
    waits: ClaudeWaits | None = None


#: How long a resolved record path is trusted before it is looked up again,
#: in case the CLI started a new file for the same session.
PATH_TTL_S = 60.0
#: The agents whose record this reads, by the layout that finds it.
_LAYOUTS = frozenset({"claude", "codex"})

_readings: dict[tuple, Evidence] = {}
#: Pane key -> the transcript read so far (see :class:`_Tail`).
_files: dict[tuple, Any] = {}
#: (agent, account, session id) -> (record path, resolved at, monotonic).
_paths: dict[tuple, tuple[Path, float]] = {}
#: One read of a pane at a time: the sweep and a probe can overlap.
_lock = threading.Lock()


def _key(term: Any) -> tuple:
    return (
        getattr(term, "agent", ""), getattr(term, "account", None),
        getattr(getattr(term, "resume", None), "id", ""),
        getattr(term, "process_generation", 0), getattr(term, "pty_id", None),
        getattr(term, "last_submit_at", None), getattr(term, "computer_id", ""),
    )


def evidence(term: Any, *, now: float | None = None) -> Evidence | None:
    """Cached evidence only; None means the first observation has not run yet."""
    item = _readings.get(_key(term))
    if item is None:
        return None
    moment = time.time() if now is None else now
    return item if 0 <= moment - item.checked_at <= FRESH_S else Evidence(checked_at=moment)


def waiting_on(term: Any, activity: str, *, now: float | None = None) -> list[str]:
    """What the pane's agent waits for while it neither works nor is done.

    ``activity`` is the pane's reading. A pane at rest can have background
    tasks that wake its agent again; a pane at work can sit out one long
    command. Empty for a CLI whose record tells neither.
    """
    moment = time.time() if now is None else now
    item = evidence(term, now=moment)
    if item is None or item.waits is None:
        return []
    now_ms = int(moment * 1000)
    if activity == "waiting" and item.state == "completed":
        return item.waits.background(now_ms)
    if activity == "working" and item.state == "working":
        return item.waits.commands(now_ms)
    return []


def row_activity(term: Any) -> dict[str, Any]:
    """The part of a pane's list row that says what its agent does."""
    from .activity import has_work_behind_it

    reading = term.reading()
    return {
        "activity": reading.activity,
        "activity_since": reading.since,
        "worked": has_work_behind_it(term),
        "waiting_on": waiting_on(term, reading.activity),
    }


def transition(agent: str, row: dict) -> tuple[str, float] | None:
    """Only protocol markers change lifecycle, never words in assistant prose."""
    at = (agent_transcript._ts_ms(row.get("timestamp")) or 0) / 1000.0
    kind = row.get("type")
    payload = row.get("payload")
    if agent == "codex" and isinstance(payload, dict):
        ptype = payload.get("type")
        if kind == "event_msg":
            state = {
                "task_started": "working", "user_message": "working",
                "task_complete": "completed", "turn_aborted": "stopped",
            }.get(str(ptype))
            if ptype == "task_complete" and payload.get("error"):
                state = "failed"
            return (state, at) if state else None
        if kind == "response_item":
            if ptype in {"function_call", "custom_tool_call"}:
                name = str(payload.get("name", "")).rsplit(".", 1)[-1]
                return ("asking" if name in {"request_user_input", "AskUserQuestion"}
                        else "working", at)
            if ptype in {"function_call_output", "custom_tool_call_output", "reasoning"}:
                return "working", at
            if ptype == "message" and payload.get("role") in {"user", "assistant"}:
                return "working", at
    if agent == "claude" and not row.get("isSidechain") and not row.get("isMeta"):
        message = row.get("message")
        if kind == "system" and row.get("subtype") == "turn_duration":
            return "completed", at
        if kind not in {"user", "assistant"} or not isinstance(message, dict):
            return None
        content = message.get("content")
        if kind == "user" and row.get("queueTranscriptOnly"):
            # Claude Code records a queued notice (e.g. "background command did
            # not finish before the previous session ended") without starting a
            # turn. Reading it as work left an idle pane "working" for good.
            return None
        if kind == "user":
            texts = [content] if isinstance(content, str) else [
                b.get("text", "") for b in content or [] if isinstance(b, dict)
            ]
            interrupted = {
                "[Request interrupted by user]", "[Request interrupted by user for tool use]",
            }
            if any(t in interrupted for t in texts):
                return "stopped", at
            return "working", at
        if isinstance(content, list) and any(
            b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion"
            for b in content if isinstance(b, dict)
        ):
            return "asking", at
        if message.get("stop_reason") == "end_turn":
            return "completed", at
        return "working", at
    return None


def _rows_of(lines: Iterable[bytes]) -> Iterator[dict | None]:
    """The records in ``lines``; None for a line that is no JSON."""
    for raw in lines:
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            # a half-written last line is expected while the writer runs
            yield None
            continue
        if isinstance(row, dict):
            yield row


class _Fold:
    """The lifecycle evidence a transcript's records add up to, fed row by row."""

    def __init__(self, agent: str, submitted_at: float) -> None:
        self.agent = agent
        self.submitted_at = submitted_at
        self.change: tuple[str, float] | None = None
        self.before = ""
        self.waits: ClaudeWaits | None = None
        # A marker stamped ahead of this machine's clock was passed over. A
        # read from scratch may count it once the clock has caught up, so the
        # next change to the file is read from scratch, as before increments.
        self.ahead = False
        if agent == "claude":
            from .claude_waits import ClaudeWaits as Waits

            self.waits = Waits()

    def feed(self, row: dict | None) -> None:
        if row is None:
            # The writer may not have completed its last JSON line.
            self.change, self.before = None, ""
            return
        if self.waits is not None:
            self.waits.feed(row)
        # Timing bookkeeping must not turn a cancellation or an unanswered
        # question into a successful turn boundary.
        timing = self.agent == "claude" and row.get("subtype") == "turn_duration"
        state = self.change[0] if self.change else "unknown"
        if timing and row.get("type") == "system" and state in _UNSETTLED:
            return
        change = transition(self.agent, row)
        if not change:
            return
        if change[1] > time.time():
            self.ahead = True
        if not 0 < change[1] <= time.time():
            return
        if change[1] >= self.submitted_at:
            self.change = change
        elif not (timing and self.before in _UNSETTLED):
            self.before = change[0]

    def evidence(self, now: float) -> Evidence:
        """A snapshot that later rows fed to this fold cannot change."""
        result = Evidence(*self.change, checked_at=now) if self.change else Evidence(checked_at=now)
        return replace(result, before=self.before, waits=copy.deepcopy(self.waits))


def _fold(
    agent: str, rows: Iterable[dict | None], submitted_at: float, now: float
) -> Evidence:
    """The lifecycle evidence a transcript's records add up to."""
    fold = _Fold(agent, submitted_at)
    for row in rows:
        fold.feed(row)
    return fold.evidence(now)


class _Tail:
    """One transcript read up to ``offset``, and what its whole lines add up to.

    The first read starts :data:`MAX_TAIL_BYTES` before the end, as a bounded
    tail is enough: tool progress keeps a task working even when its start
    marker lies outside the window. Later reads feed only the lines appended
    since, so a pane that writes a line costs that line, not the whole tail.
    """

    def __init__(self, agent: str, submitted_at: float, path: Path, stat: os.stat_result) -> None:
        self.fold = _Fold(agent, submitted_at)
        self.path = str(path)
        self.identity = (stat.st_dev, stat.st_ino)
        self.offset = max(0, stat.st_size - MAX_TAIL_BYTES)
        # A tail that starts inside a line skips to the next whole one.
        self.aligned = self.offset == 0
        self.signature: tuple[str, int, int] | None = None
        self.result = Evidence()

    def continues(self, path: Path, stat: os.stat_result) -> bool:
        """Can the bytes on disk now be read on from where this read stopped?

        No for another file, a file that shrank or was replaced (rotated), one
        rewritten in place at the same size, or more new bytes than a fresh
        tail would read; each of those is read from scratch.
        """
        if self.signature is None:
            return True
        return (
            str(path) == self.path
            and (stat.st_dev, stat.st_ino) == self.identity
            and self.signature[2] < stat.st_size
            and self.offset <= stat.st_size
            and stat.st_size - self.offset <= MAX_TAIL_BYTES
            and not self.fold.ahead
        )

    def advance(self, path: Path, stat: os.stat_result, now: float) -> Evidence:
        size = stat.st_size
        with path.open("rb") as handle:
            handle.seek(self.offset)
            data = handle.read(max(0, size - self.offset))
        if not self.aligned:
            cut = data.find(b"\n")
            if cut < 0:
                self.offset += len(data)
                data = b""
            else:
                self.offset += cut + 1
                data = data[cut + 1 :]
                self.aligned = True
        end = data.rfind(b"\n") + 1
        whole, fragment = data[:end], data[end:]
        for row in _rows_of(whole.split(b"\n")[:-1]):
            self.fold.feed(row)
        self.offset += end
        if fragment:
            # The last line is not finished yet. It counts as it reads now (a
            # half-written record makes the reading unknown) but is not
            # consumed: the next read takes it whole.
            probe = copy.deepcopy(self.fold)
            for row in _rows_of([fragment]):
                probe.feed(row)
            self.result = probe.evidence(now)
        else:
            self.result = self.fold.evidence(now)
        self.signature = (str(path), stat.st_mtime_ns, size)
        return self.result


def _path(agent: str, account: Any, session_id: str, submitted_at: Any) -> Path | None:
    """The session's record, resolved once per :data:`PATH_TTL_S`, not per prompt."""
    from .session import account_home

    ident = (agent, account, session_id)
    moment = time.monotonic()
    cached = _paths.get(ident)
    if cached is not None and 0 <= moment - cached[1] < PATH_TTL_S:
        return cached[0]
    path = agent_transcript.locate(
        agent, session_id, account_home(agent, account), epoch=submitted_at
    )
    if path is None:
        _paths.pop(ident, None)
    else:
        _paths[ident] = (path, moment)
    return path


def _read(key: tuple, now: float) -> Evidence:
    agent, account, session_id, _, _, submitted_at, remote = key
    if remote or not session_id or agent not in _LAYOUTS:
        return Evidence(checked_at=now)
    with _lock:
        try:
            path = _path(agent, account, session_id, submitted_at)
            if path is None:
                _files.pop(key, None)
                return Evidence(checked_at=now)
            stat = path.stat()
            tail = _files.get(key)
            if isinstance(tail, _Tail) and tail.signature == (
                str(path), stat.st_mtime_ns, stat.st_size
            ):
                return replace(tail.result, checked_at=now)
            if not isinstance(tail, _Tail) or not tail.continues(path, stat):
                tail = _Tail(agent, float(submitted_at or 0), path, stat)
            result = tail.advance(path, stat, now)
            _files[key] = tail
            return result
        except (OSError, ValueError, TypeError):
            _files.pop(key, None)
            _paths.pop((agent, account, session_id), None)
            logger.opt(exception=True).debug("Agent task lifecycle record unavailable")
            return Evidence(checked_at=now)


async def refresh(registry: Any) -> None:
    """Read one batch in a worker thread; discard results superseded during IO."""
    keys = {_key(t) for s in registry.sessions for t in s.terminals}
    def read_batch() -> dict[tuple, Evidence]:
        now = time.time()
        return {key: _read(key, now) for key in keys}

    readings = await asyncio.to_thread(read_batch)
    alive = {_key(t) for s in registry.sessions for t in s.terminals}
    _readings.clear()
    _readings.update({key: value for key, value in readings.items() if key in alive})
    for key in list(_files):
        if key not in alive:
            _files.pop(key, None)
    sessions = {key[:3] for key in alive}
    for ident in list(_paths):
        if ident not in sessions:
            _paths.pop(ident, None)


async def probe(term: Any) -> Evidence:
    """Revalidate immediately before returning a result, including auto-resumes."""
    key = _key(term)
    result = await asyncio.to_thread(_read, key, time.time())
    if key != _key(term):
        return Evidence()
    _readings[key] = result
    return result


def reset() -> None:
    _readings.clear()
    _files.clear()
    _paths.clear()
    agent_transcript.forget_misses()
