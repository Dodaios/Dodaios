"""Per-app archive directory index. No file contents or database rows live here."""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
import threading
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import time_ns
from typing import Any, TypeVar

from dodaios.missions.standalone_run import MARKER_NAME

log = logging.getLogger(__name__)
_T = TypeVar("_T")


class _TreeSignal:
    """A one-shot kernel latch for namespace and access changes on a local disk.

    Install before scanning. A signalled handle invalidates the entire snapshot,
    so no event queue, reader thread, or notification replay is necessary.
    Never rely on delayed last-write notifications to validate file contents.
    """

    def __init__(self, path: Path) -> None:
        import ctypes
        from ctypes import wintypes

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        drive_type = api.GetDriveTypeW
        drive_type.argtypes = [wintypes.LPCWSTR]
        drive_type.restype = wintypes.UINT
        if not path.is_absolute() or drive_type(path.anchor) != 3:  # DRIVE_FIXED
            raise OSError("no local change signal")
        start = api.FindFirstChangeNotificationW
        start.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
        start.restype = wintypes.HANDLE
        self._wait = api.WaitForSingleObject
        self._wait.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._wait.restype = wintypes.DWORD
        close = api.FindCloseChangeNotification
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        # FILE_NAME | DIR_NAME | ATTRIBUTES | SECURITY
        handle = start(str(path), True, 0x001 | 0x002 | 0x004 | 0x100)
        if handle in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        self._handle = handle
        self.close = weakref.finalize(self, close, handle)

    def clean(self) -> bool:
        return self._wait(self._handle, 0) == 258  # WAIT_TIMEOUT only


def _identity(path: str) -> tuple[int, ...]:
    info = os.stat(path, follow_symlinks=False)
    if (
        not stat.S_ISDIR(info.st_mode)
        or not info.st_ino
        or (os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    ):
        raise OSError("untrackable directory")
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_mode


@dataclass(frozen=True)
class ArchiveEntry:
    path: Path
    prefix: str | None
    marker: dict[str, Any] | None
    mtime: float | None
    count: int


class Snapshot:
    """Only reuse counts when every directory that could affect them is unchanged."""

    def __init__(self, roots: tuple[Path, ...]) -> None:
        self.roots = roots
        self.entries: dict[str, ArchiveEntry] = {}
        self.unmarked: set[str] = set()
        self._signals: list[_TreeSignal] = []
        self._directories: dict[str, tuple[int, ...]] = {}
        self.valid = True
        self._started_ns = time_ns()
        try:
            for root in roots:
                self._directories[str(root)] = _identity(str(root))
                if os.name == "nt":
                    self._signals.append(_TreeSignal(root))
        except OSError as exc:
            log.debug("Archive index unavailable, using direct reads: %s", exc)
            self.discard()

    def discard(self) -> None:
        self.valid = False
        for signal in self._signals:
            signal.close()
        self._signals.clear()
        self.entries.clear()
        self.unmarked.clear()

    def observe(self, directory: str) -> None:
        if not self.valid or self._signals or directory in self._directories:
            return
        try:
            # POSIX directory metadata reflects child creation, removal,
            # replacement and permissions. Never store a partial watch set.
            if len(self._directories) >= 8192:
                self.discard()
                return
            self._directories[directory] = _identity(directory)
        except OSError:
            self.discard()  # A disappearing or inaccessible directory requires a new walk.

    def unchanged(self) -> bool:
        if not self.valid:
            return False
        try:
            if not self._signals:
                # A just-written directory on a coarse clock can change twice
                # in one tick. Only reuse snapshots built after that tick.
                cutoff = self._started_ns - 1_000_000_000
                if any(key[2] >= cutoff for key in self._directories.values()):
                    return False
            return all(_identity(p) == key for p, key in self._directories.items()) and all(
                signal.clean() for signal in self._signals
            )
        except OSError:
            return False  # A missing root or access change is a cache miss.

    def marker_absent(self, path: Path) -> bool:
        """Only cache absence. Existing, invalid and unreadable markers are read live."""
        if not self.valid:
            return False
        key = str(path)
        if key in self.unmarked:
            return True
        self.observe(key)
        try:
            (path / MARKER_NAME).lstat()
        except FileNotFoundError:  # Ordinary mission directories have no standalone marker.
            self.unmarked.add(key)
            return True
        except OSError:
            return False  # Use the normal best-effort marker reader.
        return False


class ArchiveIndex:
    """Serialize readers on a disk worker. Never publish a scan raced by a mutation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: Snapshot | None = None

    def read(self, roots: tuple[Path, ...], scan: Callable[[tuple[Path, ...], Snapshot], _T]) -> _T:
        with self._lock:
            for _ in range(2):
                view = self._current
                if view is None or view.roots != roots or not view.unchanged():
                    if view is not None:
                        view.discard()
                    view = Snapshot(roots)
                self._current = None
                try:
                    result = scan(roots, view)
                    if view.unchanged():
                        self._current = view
                        return result
                    if not view.valid:
                        return result
                finally:
                    if self._current is None:
                        view.discard()
            # Under continuous churn return the latest walk but never cache it.
            return result


async def database_revision(manager: Any) -> tuple[Any, ...] | None:
    """Check local writes, other connections and schema changes on one connection.

    Never save a read inside a transaction. A rollback could leave the change
    count unchanged while invalidating a result based on provisional rows.
    """
    if manager is None:
        return None
    try:
        conn = manager.store.conn
        if getattr(conn, "in_transaction", True) or not hasattr(conn, "execute_fetchall"):
            return None
        rows = await conn.execute_fetchall(
            "SELECT total_changes(), data_version, schema_version "
            "FROM pragma_data_version, pragma_schema_version"
        )
        if not conn.in_transaction and rows:
            return conn, *rows[0]
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        log.debug("Cannot check mission store revision: %s", exc)
    return None
