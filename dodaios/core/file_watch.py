"""Tell a change of a watched file from a read of it.

A registry that reloads when its files change also reads those files to
reload, and an observer reports reads: inotify as ``opened`` and
``closed_no_write``, macOS as ``modified``, and Windows as ``modified``
wherever the volume records access times. A handler that reloads on every
event therefore triggers itself. The skill registry did, about 1.8 times a
second for as long as the app ran: 14 to 17 % of a processor core at rest
against 2 % without it, and two events a second sent to every window
(measured 2026-12-15).

A read leaves a file's modification time and size alone. :class:`ChangeFilter`
remembers both per file and lets an event through only when one of them
differs from what it last saw, or when the file is gone.
"""

from __future__ import annotations

import os
import threading
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

#: Event kinds that can only come from a read.
READ_ONLY_EVENTS = frozenset({"opened", "closed_no_write"})


def watch_key(path: str) -> str:
    """One key for a path found by a walk and for the path an observer reports.

    FSEvents normalizes to NFC, and a Windows event can differ in slash and
    case from the path a directory walk returned.
    """
    return os.path.normcase(os.path.normpath(unicodedata.normalize("NFC", path)))


class ChangeFilter:
    """Which observer events mean that a watched file's bytes changed."""

    def __init__(self, is_watched: Callable[[str], bool]) -> None:
        self._is_watched = is_watched
        self._lock = threading.Lock()
        self._signatures: dict[str, tuple[int, int]] = {}

    def remember(self, roots: Iterable[Path]) -> None:
        """Record every watched file under ``roots`` as seen in its current state.

        Called before the observer starts, so the read a reload is about to do
        compares equal and does not schedule the next reload.
        """
        signatures: dict[str, tuple[int, int]] = {}
        for root in roots:
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if not self._is_watched(path.name) or not path.is_file():
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue  # removed during the walk; its event reports it
                signatures[watch_key(str(path))] = (st.st_mtime_ns, st.st_size)
        with self._lock:
            self._signatures = signatures

    def is_change(self, event: Any) -> bool:
        """Whether ``event`` reports new bytes, a new file or a removed one."""
        if getattr(event, "is_directory", False):
            return False
        if getattr(event, "event_type", "") in READ_ONLY_EVENTS:
            return False
        changed = False
        # A move reports the old path and the new one; either may be watched.
        for attribute in ("src_path", "dest_path"):
            path = str(getattr(event, attribute, "") or "")
            if path and self._is_watched(path) and self._bytes_changed(path):
                changed = True
        return changed

    def _bytes_changed(self, path: str) -> bool:
        key = watch_key(path)
        try:
            st = os.stat(path)
        except OSError:
            # Gone, or gone again before it could be looked at: a change either
            # way, unless it was never there for this filter to begin with.
            with self._lock:
                return self._signatures.pop(key, None) is not None
        signature = (st.st_mtime_ns, st.st_size)
        with self._lock:
            previous = self._signatures.get(key)
            self._signatures[key] = signature
        return previous != signature


__all__ = ["READ_ONLY_EVENTS", "ChangeFilter", "watch_key"]
