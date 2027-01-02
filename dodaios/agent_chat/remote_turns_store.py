"""SQLite mixin for durable remote/cloud turn tracking across restarts."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from typing import Any

from dodaios.agent_chat import session_reader
from dodaios.agent_chat.events import now_ms

log = logging.getLogger(__name__)

REMOTE_TURNS_SCHEMA = """
-- Provider-cloud and detached SSH turns that outlive app shutdown and PC reboot.
-- Removed once the turn reaches a real terminal outcome (turn_finished).
CREATE TABLE IF NOT EXISTS agent_chat_remote_turns (
    session_id  TEXT NOT NULL,
    turn_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    state_json  TEXT NOT NULL DEFAULT '{}',
    started_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL,
    PRIMARY KEY (session_id, turn_id)
);
"""


class RemoteTurnsStoreMixin:
    """Mixin on :class:`AgentChatStore` for ``agent_chat_remote_turns``."""

    _conn: sqlite3.Connection
    _lock: threading.Lock
    _sessions: session_reader.SessionReader

    def _migrate_move_columns(self, have: set[str]) -> None:
        pc_cols = {
            row["name"]
            for row in self._conn.execute(
                "PRAGMA table_info(agent_chat_provider_conversations)"
            ).fetchall()
        }
        if pc_cols and "synced_seq" not in pc_cols:
            # Upgrade older (session_id, provider) rows to the per-account
            # registry keyed on (session_id, provider, account_id) + synced_seq.
            self._conn.executescript(
                """
                CREATE TABLE agent_chat_provider_conversations_v2 (
                    session_id      TEXT NOT NULL,
                    provider        TEXT NOT NULL,
                    account_id      TEXT NOT NULL DEFAULT '',
                    vendor_session  TEXT NOT NULL,
                    synced_seq      INTEGER NOT NULL DEFAULT 0,
                    updated_ms      INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (session_id, provider, account_id)
                );
                INSERT OR REPLACE INTO agent_chat_provider_conversations_v2
                    (session_id, provider, account_id, vendor_session, synced_seq, updated_ms)
                SELECT session_id, provider, COALESCE(account_id, ''), vendor_session, 0, 0
                FROM agent_chat_provider_conversations;
                DROP TABLE agent_chat_provider_conversations;
                ALTER TABLE agent_chat_provider_conversations_v2
                    RENAME TO agent_chat_provider_conversations;
                """
            )
        if "pending_move" not in have:
            self._conn.execute(
                "ALTER TABLE agent_chat_sessions ADD COLUMN pending_move TEXT NOT NULL DEFAULT ''"
            )
        if "conversation_on" not in have:
            self._conn.execute(
                "ALTER TABLE agent_chat_sessions ADD COLUMN conversation_on TEXT NOT NULL "
                "DEFAULT ''"
            )

    @staticmethod
    def _remote_turn_row(row: sqlite3.Row) -> dict[str, Any]:
        try:
            state = json.loads(row["state_json"] or "{}")
        except ValueError as exc:
            log.warning("agent chat: remote turn %s state damaged: %s", row["turn_id"], exc)
            state = {}
        return {
            "session_id": str(row["session_id"]),
            "turn_id": str(row["turn_id"]),
            "kind": str(row["kind"]),
            "state": state if isinstance(state, dict) else {},
            "started_ms": int(row["started_ms"]),
            "updated_ms": int(row["updated_ms"]),
        }

    def save_remote_turn(
        self,
        session_id: str,
        turn_id: str,
        kind: str,
        state: dict[str, Any],
        *,
        started_ms: int | None = None,
    ) -> None:
        """Persist or merge durable reattach metadata for a remote/cloud turn."""
        ts = now_ms()
        with self._lock:
            existing = self._conn.execute(
                "SELECT state_json, started_ms FROM agent_chat_remote_turns "
                "WHERE session_id = ? AND turn_id = ?",
                (session_id, turn_id),
            ).fetchone()
            merged: dict[str, Any] = {}
            kept_started = int(started_ms if started_ms is not None else ts)
            if existing is not None:
                kept_started = int(existing["started_ms"])
                try:
                    prev = json.loads(existing["state_json"] or "{}")
                    if isinstance(prev, dict):
                        merged.update(prev)
                except ValueError as exc:
                    log.debug("agent chat: resetting unreadable remote turn state: %s", exc)
            merged.update(state)
            self._conn.execute(
                "INSERT INTO agent_chat_remote_turns "
                "(session_id, turn_id, kind, state_json, started_ms, updated_ms) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id, turn_id) DO UPDATE SET "
                "kind = excluded.kind, state_json = excluded.state_json, "
                "updated_ms = excluded.updated_ms",
                (
                    session_id,
                    turn_id,
                    kind,
                    json.dumps(merged, ensure_ascii=False),
                    kept_started,
                    ts,
                ),
            )
            self._conn.commit()

    def get_remote_turn(self, session_id: str, turn_id: str) -> dict[str, Any] | None:
        """Return durable remote-turn metadata for ``(session_id, turn_id)`` or ``None``."""
        with self._sessions.read() as conn:
            row = conn.execute(
                "SELECT * FROM agent_chat_remote_turns WHERE session_id = ? AND turn_id = ?",
                (session_id, turn_id),
            ).fetchone()
        return self._remote_turn_row(row) if row is not None else None

    def list_remote_turns(self) -> list[dict[str, Any]]:
        """Every tracked remote/cloud turn still awaiting completion, oldest first."""
        with self._sessions.read() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_chat_remote_turns ORDER BY started_ms ASC"
            ).fetchall()
        return [self._remote_turn_row(r) for r in rows]

    def delete_remote_turn(self, session_id: str, turn_id: str) -> None:
        """Remove remote-turn tracking once the turn reaches a real terminal state."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM agent_chat_remote_turns WHERE session_id = ? AND turn_id = ?",
                (session_id, turn_id),
            )
            self._conn.commit()

    def reopen_restarted_turn(self, session_id: str, turn_id: str) -> bool:
        """Remove a synthetic ``APP_RESTARTED`` terminal on the latest turn so cloud can resume."""
        from dodaios.agent_chat.turn_errors import _RESTARTED

        with self._lock:
            latest = self._conn.execute(
                "SELECT seq, json_extract(payload, '$.turn_id') AS tid "
                "FROM agent_chat_events WHERE session_id = ? AND kind = 'turn_started' "
                "ORDER BY seq DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if latest is None or str(latest["tid"] or "") != turn_id:
                return False
            fin = self._conn.execute(
                "SELECT seq, payload FROM agent_chat_events "
                "WHERE session_id = ? AND seq > ? AND kind = 'turn_finished' "
                "AND json_extract(payload, '$.turn_id') = ? ORDER BY seq ASC LIMIT 1",
                (session_id, int(latest["seq"]), turn_id),
            ).fetchone()
            if fin is None:
                return False
            try:
                payload = json.loads(fin["payload"] or "{}")
            except ValueError as exc:
                log.debug("agent chat: unreadable turn_finished payload for %s: %s", turn_id, exc)
                return False
            if payload.get("status") != "error":
                return False
            if not _RESTARTED.match(str(payload.get("error") or "")):
                return False
            self._conn.execute(
                "DELETE FROM agent_chat_events WHERE session_id = ? AND seq = ?",
                (session_id, int(fin["seq"])),
            )
            self._conn.commit()
            self._forget_counters(session_id)
        return True
