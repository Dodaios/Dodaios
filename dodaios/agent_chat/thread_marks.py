"""What the person marked in the sidebar: pinned, archived and flagged threads, and hand order.

Kept next to the threads rather than in one browser profile, so every window
shows the same list and an agent can read and set it with no window open
(``GET /api/agent-chat/thread-marks``).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal, get_args

from dodaios.agent_chat import session_reader
from dodaios.agent_chat.events import now_ms
from dodaios.core import view_invalidation

SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS agent_chat_thread_marks (
    session_id   TEXT PRIMARY KEY,
    pinned_ms    INTEGER NOT NULL DEFAULT 0,
    archived_ms  INTEGER NOT NULL DEFAULT 0,
    flag         TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS agent_chat_thread_order (
    project_id   TEXT PRIMARY KEY,
    session_ids  TEXT NOT NULL,
    ordered_ms   INTEGER NOT NULL
);
"""

ThreadFlag = Literal["", "red", "orange", "blue"]
FLAGS: Final[tuple[str, ...]] = get_args(ThreadFlag)


class ThreadMarkStore:
    """Marks on the chat store's connection; every change tells the open windows."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        lock: threading.Lock,
        reader: session_reader.ReadConnection,
    ) -> None:
        self._conn = conn
        self._lock = lock
        self._reader = reader

    def read(self) -> dict[str, Any]:
        """``pinned`` and ``archived`` by time, ``flags`` by kind, ``order`` by project."""
        out: dict[str, Any] = {"pinned": {}, "archived": {}, "flags": {}, "order": {}}
        with self._reader.read() as conn:
            for row in conn.execute("SELECT * FROM agent_chat_thread_marks"):
                for name, value in (
                    ("pinned", row["pinned_ms"]),
                    ("archived", row["archived_ms"]),
                    ("flags", row["flag"]),
                ):
                    if value:
                        out[name][row["session_id"]] = value
            for row in conn.execute("SELECT * FROM agent_chat_thread_order"):
                out["order"][row["project_id"]] = {
                    "session_ids": json.loads(row["session_ids"]),
                    "ordered_ms": row["ordered_ms"],
                }
        return out

    def mark(
        self,
        session_id: str,
        *,
        pinned: bool | None = None,
        archived: bool | None = None,
        flag: str | None = None,
    ) -> None:
        """Set what is named, leave the rest. An archived thread is out of "Pinned" too."""
        now = now_ms()
        if archived:
            pinned = False
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO agent_chat_thread_marks (session_id) VALUES (?)",
                (session_id,),
            )
            # A mark that is already set keeps the time it was set at: Pinned is sorted by it.
            for column, wanted in (("pinned_ms", pinned), ("archived_ms", archived)):
                if wanted is not None:
                    self._conn.execute(
                        f"UPDATE agent_chat_thread_marks SET {column} = "  # noqa: S608 - fixed names
                        f"CASE WHEN ? THEN COALESCE(NULLIF({column}, 0), ?) ELSE 0 END "
                        "WHERE session_id = ?",
                        (wanted, now, session_id),
                    )
            if flag is not None:
                self._conn.execute(
                    "UPDATE agent_chat_thread_marks SET flag = ? WHERE session_id = ?",
                    (flag, session_id),
                )
        self._changed()

    def set_order(self, project_id: str, session_ids: Sequence[str]) -> None:
        """Keep a project's threads in this order; an empty one sorts by activity again.

        The order holds for what was written up to now: a thread written to
        later moves above it.
        """
        ids = list(dict.fromkeys(session_ids))
        with self._lock, self._conn:
            if not ids:
                self._conn.execute(
                    "DELETE FROM agent_chat_thread_order WHERE project_id = ?", (project_id,)
                )
            else:
                self._conn.execute(
                    "INSERT OR REPLACE INTO agent_chat_thread_order "
                    "(project_id, session_ids, ordered_ms) VALUES (?, ?, MAX(?, COALESCE("
                    "(SELECT MAX(last_message_ms) FROM agent_chat_sessions "
                    "WHERE session_id IN (SELECT value FROM json_each(?))), 0)))",
                    (project_id, json.dumps(ids), now_ms(), json.dumps(ids)),
                )
        self._changed()

    def adopt(
        self,
        *,
        pinned: Mapping[str, int],
        archived: Mapping[str, int],
        flags: Mapping[str, str],
        order: Mapping[str, tuple[Sequence[str], int]],
    ) -> None:
        """Take over what a browser profile kept before the marks lived here.

        Only what this store knows nothing about yet: a mark set here since
        wins over an old profile's copy, and so does one taken off here.
        """
        with self._lock, self._conn:
            for session_id in dict.fromkeys([*pinned, *archived, *flags]):
                self._conn.execute(
                    "INSERT OR IGNORE INTO agent_chat_thread_marks "
                    "(session_id, pinned_ms, archived_ms, flag) SELECT session_id, ?, ?, ? "
                    "FROM agent_chat_sessions WHERE session_id = ? AND surface = 'agent'",
                    (
                        pinned.get(session_id, 0),
                        archived.get(session_id, 0),
                        flags.get(session_id, ""),
                        session_id,
                    ),
                )
            for project_id, (ids, ordered_ms) in order.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO agent_chat_thread_order "
                    "(project_id, session_ids, ordered_ms) VALUES (?, ?, ?)",
                    (project_id, json.dumps(list(ids)), ordered_ms),
                )
        self._changed()

    @staticmethod
    def _changed() -> None:
        view_invalidation.invalidate(view_invalidation.TOPIC_THREAD_MARKS)
