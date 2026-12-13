"""Short session lookups must not queue behind a whole transcript or a commit."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from _thread import LockType
from collections.abc import Sequence
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def decode_event_rows(rows: Sequence[sqlite3.Row]) -> list[dict[str, Any]]:
    """Decode ``agent_chat_events`` rows into dicts, logging corrupt JSON."""
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            payload = json.loads(r["payload"])
        except (TypeError, ValueError):
            log.warning("agent chat: corrupt event payload at seq %s", r["seq"], exc_info=True)
            payload = {}
        out.append(
            {
                "seq": int(r["seq"]),
                "ts_ms": int(r["ts_ms"]),
                "kind": r["kind"],
                "payload": payload,
            }
        )
    return out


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
