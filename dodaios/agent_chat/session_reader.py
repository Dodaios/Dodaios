"""Short session lookups must not queue behind a whole transcript or a commit."""

from __future__ import annotations

import sqlite3
import threading
from _thread import LockType
from pathlib import Path


class SessionReader:
    """One lazy, read-only WAL connection for the latest committed session row.

    An in-memory or temporary database belongs to its original connection,
    so in those cases reads still take the store's lock.
    """

    def __init__(self, path: str, writer: sqlite3.Connection, lock: LockType) -> None:
        self._uri = (
            Path(path).absolute().as_uri() + "?mode=ro" if path not in ("", ":memory:") else ""
        )
        self._lock = threading.Lock() if self._uri else lock
        self._conn: sqlite3.Connection | None = None if self._uri else writer
        self._closed = False

    def get(self, session_id: str) -> sqlite3.Row | None:
        with self._lock:
            if self._closed:
                raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
            if self._conn is None:
                reader = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
                reader.row_factory = sqlite3.Row
                self._conn = reader
            return self._conn.execute(
                "SELECT * FROM agent_chat_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._uri and self._conn is not None:
                self._conn.close()
