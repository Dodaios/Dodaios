"""The work summary's own small state: Concluded marks and app-level stamps.

One SQLite file (``work_resume.db`` next to the other per-install stores)
holds two tables:

``front_marks``
    ``front_key -> concluded_ms``: the person's "Concluir". New activity on
    the front clears the mark (the service compares timestamps), so a stale
    row is harmless — but ``reopen`` deletes it outright.

``kv``
    Single-key values: ``last_visit_ms`` (when the summary was last opened),
    ``notice_marker`` (the app start + local day the first-open notice was
    last claimed), and ``settings`` (the AI front-lines choice as JSON).

Same lock/commit discipline as ``AgentChatStore``: one connection, WAL on
real files, ``:memory:`` for tests.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Final

_SCHEMA = """
CREATE TABLE IF NOT EXISTS front_marks (
    front_key     TEXT PRIMARY KEY,
    concluded_ms  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""

KV_LAST_VISIT: Final = "last_visit_ms"
KV_NOTICE_MARKER: Final = "notice_marker"
KV_SETTINGS: Final = "settings"
log = logging.getLogger(__name__)


class WorkResumeStore:
    """Concluded marks plus the summary's key/value stamps."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._path = str(db_path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            if self._path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------- marks

    def conclude(self, front_key: str, at_ms: int) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO front_marks (front_key, concluded_ms) VALUES (?, ?) "
                "ON CONFLICT(front_key) DO UPDATE SET concluded_ms = excluded.concluded_ms",
                (front_key, int(at_ms)),
            )
            self._conn.commit()

    def reopen(self, front_key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM front_marks WHERE front_key = ?", (front_key,))
            self._conn.commit()

    def concluded_map(self) -> dict[str, int]:
        """Every mark, ``front_key -> concluded_ms``."""
        with self._lock:
            rows = self._conn.execute("SELECT front_key, concluded_ms FROM front_marks").fetchall()
        return {str(r["front_key"]): int(r["concluded_ms"]) for r in rows}

    # ----------------------------------------------------------------- kv

    def get_kv(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else None

    def set_kv(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    def get_int(self, key: str) -> int:
        raw = self.get_kv(key)
        try:
            return int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            log.warning("work resume store: invalid integer setting %s", key)
            return 0

    def set_int(self, key: str, value: int) -> None:
        self.set_kv(key, str(int(value)))

    def get_json(self, key: str) -> dict[str, Any]:
        raw = self.get_kv(key)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            log.warning("work resume store: invalid JSON setting %s", key)
            return {}
        return data if isinstance(data, dict) else {}

    def set_json(self, key: str, value: dict[str, Any]) -> None:
        self.set_kv(key, json.dumps(value, ensure_ascii=False))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
