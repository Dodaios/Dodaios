"""Factory: files an order changed with a command, read from the thread's folder.

A coding agent does not always change a file with an editing tool. It may
write it with a shell command (a here-document, a redirect, ``sed -i``); the
event log then holds the command and no edit. Counting only editing tools
would show such an order as having changed nothing.

So a second, stricter source is read here. A file counts as changed by the
order when all three hold:

* a command of this order spells out the file's name
  (:func:`~dodaios.agent_chat.factory_orders.named_files`),
* the file was written since the order began, and
* Git reports it as changed in the thread's folder.

Its lines are Git's diff of the file, not a guess. A folder that is no Git
repository has no such changes: nothing is shown that cannot be diffed.

The reading is kept per thread until the thread's log moves on, so a quiet
thread costs no Git call. A working thread is read again at most every
:data:`MIN_RESCAN_S` seconds, and once more as soon as its turn has ended.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Final

from loguru import logger

from dodaios.agentic_ide.git_changes import file_diff, workspace_changes

#: Files an order may show from this source.
MAX_DISK_FILES: Final[int] = 8
#: Lines of one file's diff that are handed on.
MAX_DIFF_LINES: Final[int] = 400
#: A file written this long before its order began still counts as the
#: order's: file systems round a time stamp down.
_MTIME_SLACK_MS: Final[int] = 2_000
_MAX_SESSIONS: Final[int] = 64
#: While a thread works, its folder is read again at most this often: a busy
#: thread writes an event every second, and each reading is a Git call in a
#: checkout that may be large and shared with other threads.
MIN_RESCAN_S: Final[float] = 15.0
_SHOWN_STATES: Final[frozenset[str]] = frozenset({"modified", "added", "untracked", "unchecked"})


def _relative(name: str, folder: Path) -> str:
    """A named file as a path inside ``folder`` (POSIX), or "" when it lies outside."""
    path = Path(name)
    if not path.is_absolute():
        return name if ".." not in Path(name).parts else ""
    try:
        return path.resolve().relative_to(folder).as_posix()
    except (OSError, RuntimeError, ValueError):
        # A full path outside the thread's folder, or one that cannot be resolved.
        return ""


def _lines_of(folder: Path, rel: str) -> tuple[list[dict[str, str]], int, int]:
    """Git's diff of one file as plain lines, with a gap between hunks."""
    diff = file_diff(folder, rel)
    lines: list[dict[str, str]] = []
    for index, hunk in enumerate(diff.hunks):
        if index:
            lines.append({"kind": "gap", "text": ""})
        lines.extend({"kind": line.kind, "text": line.text} for line in hunk.lines)
    return lines[:MAX_DIFF_LINES], diff.added, diff.removed


class _Held:
    """One thread's last reading: what it was read for, what was found, and when."""

    __slots__ = ("at", "found", "key", "settled")

    def __init__(self, key: tuple[int, int], found: list[dict[str, Any]], settled: bool) -> None:
        self.key = key
        self.found = found
        self.settled = settled
        self.at = time.monotonic()


class DiskChanges:
    """The command-written files of each thread's current order."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._read: OrderedDict[str, _Held] = OrderedDict()

    def revisions(
        self,
        session_id: str,
        folder: Path,
        named: list[dict[str, Any]],
        *,
        started_ms: int,
        seq: int,
        known_paths: set[str],
        settled: bool = True,
    ) -> list[dict[str, Any]]:
        """The order's command-written files as revisions, oldest first.

        ``named`` is the tracker's table of file names. ``known_paths`` are the
        files an editing tool already changed (resolved, lower case): those
        have their own revision. Each returned revision carries ``source:
        "disk"`` and its ``lines``; its ``number`` is set by the caller.
        ``settled`` says the order's turn has ended: its folder is then read
        at once; while the turn runs, an earlier reading is reused for a while.
        """
        if not named or not started_ms:
            return []
        key = (seq, started_ms)
        with self._lock:
            held = self._read.get(session_id)
            if held is not None and (held.key == key or self._still_fresh(held, key, settled)):
                self._read.move_to_end(session_id)
                return [dict(revision) for revision in held.found]
        found = self._scan(session_id, folder, named, started_ms, known_paths)
        with self._lock:
            self._read[session_id] = _Held(key, found, settled)
            self._read.move_to_end(session_id)
            while len(self._read) > _MAX_SESSIONS:
                self._read.popitem(last=False)
        return [dict(revision) for revision in found]

    @staticmethod
    def _still_fresh(held: _Held, key: tuple[int, int], settled: bool) -> bool:
        """Whether an earlier reading of the same, still running order may stand for now."""
        same_order = held.key[1] == key[1]
        return same_order and not settled and time.monotonic() - held.at < MIN_RESCAN_S

    def _scan(
        self,
        session_id: str,
        folder: Path,
        named: list[dict[str, Any]],
        started_ms: int,
        known_paths: set[str],
    ) -> list[dict[str, Any]]:
        by_rel: dict[str, dict[str, Any]] = {}
        for entry in named:
            rel = _relative(str(entry.get("name") or ""), folder)
            if rel:
                by_rel[rel] = entry
        if not by_rel:
            return []
        changes = workspace_changes(folder, only=set(by_rel))
        if not changes.available:
            return []
        out: list[dict[str, Any]] = []
        for changed in changes.files:
            if changed.is_directory or changed.status not in _SHOWN_STATES:
                continue
            file = folder / changed.path
            try:
                resolved = file.resolve()
                modified_ms = int(resolved.stat().st_mtime * 1000)
            except OSError as exc:
                logger.debug("factory: changed file {} could not be read: {}", changed.path, exc)
                continue
            if modified_ms < started_ms - _MTIME_SLACK_MS or str(resolved).lower() in known_paths:
                continue
            entry = by_rel[changed.path]
            lines, added, removed = _lines_of(folder, changed.path)
            digest = hashlib.sha256(
                f"{session_id}:disk:{changed.path}:{modified_ms}".encode()
            ).hexdigest()
            out.append(
                {
                    "id": f"r-{digest[:6]}",
                    "number": 0,
                    "call_id": str(entry.get("call_id") or ""),
                    "tool": str(entry.get("tool") or ""),
                    "input": {},
                    "path": changed.path,
                    "at_ms": modified_ms,
                    "by_subagent": False,
                    "source": "disk",
                    "lines": lines,
                    "added": added,
                    "removed": removed,
                    "created": changed.status in {"added", "untracked"},
                }
            )
        out.sort(key=lambda revision: revision["at_ms"])
        return out[-MAX_DISK_FILES:]


#: A file's diff lines with its counts of added and removed lines.
_Lines = tuple[list[dict[str, str]], int, int]


class GitLines:
    """Git's lines of a file an editing call named without saying what changed.

    Antigravity's ``edit_file`` and Codex's change list carry only the file's
    name. Its lines are Git's diff of the file as it is now, read once per
    version of the file: the key holds the file's size and write time.
    """

    _MAX: Final[int] = 256

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: OrderedDict[tuple[str, str, int, int], _Lines] = OrderedDict()

    def of(self, folder: Path, name: str) -> _Lines | None:
        """``(lines, added, removed)`` of a file inside ``folder``, or ``None``."""
        rel = _relative(name, folder)
        if not rel:
            return None
        try:
            info = (folder / rel).stat()
        except OSError as exc:
            # Removed again later in the turn, or never written: nothing to diff.
            logger.debug("factory: named file {} could not be read: {}", rel, exc)
            return None
        key = (str(folder), rel, int(info.st_mtime_ns), int(info.st_size))
        with self._lock:
            held = self._held.get(key)
            if held is not None:
                self._held.move_to_end(key)
                return held
        read = _lines_of(folder, rel)
        with self._lock:
            self._held[key] = read
            while len(self._held) > self._MAX:
                self._held.popitem(last=False)
        return read


__all__ = ["MAX_DISK_FILES", "DiskChanges", "GitLines"]
