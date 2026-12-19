"""Durable leases and idempotency receipts on the chat store connection."""

import json
import sqlite3
import threading
from typing import Any

SCHEMA = """
-- Provider-cloud and detached SSH turns. Removed on a real terminal outcome.
CREATE TABLE IF NOT EXISTS agent_chat_remote_turns (
    session_id  TEXT NOT NULL,
    turn_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    state_json  TEXT NOT NULL DEFAULT '{}',
    started_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL,
    PRIMARY KEY (session_id, turn_id)
);
-- One local owner per thread until the person has checked the remote result.
CREATE TABLE IF NOT EXISTS agent_chat_handoffs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    receipt TEXT NOT NULL,
    released INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_chat_one_handoff
    ON agent_chat_handoffs(session_id) WHERE released = 0;
"""


class HandoffStore:
    def __init__(self, conn: sqlite3.Connection, lock: threading.Lock) -> None:
        self._conn = conn
        self._lock = lock

    def get(self, session_id: str) -> dict[str, Any]:
        """Only routing data and acknowledgements survive, never the exported files or prompt."""
        with self._lock:
            row = self._conn.execute(
                "SELECT receipt FROM agent_chat_handoffs WHERE session_id=? AND released=0",
                (session_id,),
            ).fetchone()
        return dict(json.loads(row[0])) if row else {}

    def claim(self, session_id: str, receipt: dict[str, Any], seq: int) -> bool:
        """A tombstone also fences a delayed duplicate POST after a release."""
        with self._lock, self._conn:
            return (
                self._conn.execute(
                    "INSERT OR IGNORE INTO agent_chat_handoffs(id,session_id,receipt) "
                    "SELECT ?,session_id,? FROM agent_chat_sessions WHERE session_id=? "
                    "AND (SELECT MAX(seq) FROM agent_chat_events WHERE session_id=?)=?",
                    (receipt["id"], json.dumps(receipt), session_id, session_id, seq),
                ).rowcount
                == 1
            )

    def update(self, session_id: str, receipt: dict[str, Any], *, release: bool = False) -> bool:
        with self._lock, self._conn:
            return (
                self._conn.execute(
                    "UPDATE agent_chat_handoffs SET receipt=?, released=? "
                    "WHERE id=? AND session_id=? AND released=0",
                    (json.dumps(receipt), int(release), receipt["id"], session_id),
                ).rowcount
                == 1
            )
