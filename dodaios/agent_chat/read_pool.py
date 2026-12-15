"""Reads of the chat database do not wait behind its writes.

The store had one connection behind one lock. Every streamed event takes that
lock, writes and commits, and every read took the same lock: the thread list,
a conversation's history and the "newest event" lookups of a starting window
waited behind each other and behind every running thread's writes. On a
database of about a gigabyte one history read holds the lock for seconds.

SQLite in WAL mode lets any number of readers run beside the one writer, each
on its own connection and each seeing the last committed state. This pool
keeps a few read-only connections for that. A database in memory or in a
temporary file belongs to its one connection, so there the reads still use
the writer under the store's lock.
"""

from __future__ import annotations

import sqlite3
import threading
from _thread import LockType
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from dodaios.core.sqlite_tuning import tune_connection

READERS = 4


class ReadPool:
    """Up to :data:`READERS` lazy read-only connections to one WAL database."""

    def __init__(self, path: str, writer: sqlite3.Connection, lock: LockType) -> None:
        self._uri = (
            Path(path).absolute().as_uri() + "?mode=ro" if path not in ("", ":memory:") else ""
        )
        self._writer = writer
        self._writer_lock = lock
        self._guard = threading.Lock()
        self._turns = threading.BoundedSemaphore(READERS)
        self._idle: list[sqlite3.Connection] = []
        self._all: list[sqlite3.Connection] = []
        self._closed = False

    @property
    def separate(self) -> bool:
        """Whether reads run on connections of their own."""
        return bool(self._uri)

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        """A connection to read from; the writer itself, locked, without a file."""
        if not self._uri:
            with self._writer_lock:
                yield self._writer
            return
        with self._turns:
            with self._guard:
                if self._closed:
                    raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
                conn = self._idle.pop() if self._idle else None
            if conn is None:
                conn = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                tune_connection(conn, readonly=True)
                with self._guard:
                    self._all.append(conn)
            try:
                yield conn
            finally:
                with self._guard:
                    if self._closed:
                        conn.close()
                    else:
                        self._idle.append(conn)

    def close(self) -> None:
        with self._guard:
            self._closed = True
            idle, self._idle = self._idle, []
            self._all.clear()
        for conn in idle:
            conn.close()
