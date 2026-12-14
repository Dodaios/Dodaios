"""SQLite mixin for per-session chat topic branches and turn classification.

Topics let a long-running conversation be organized into named branches without
forking or re-running turns:

* ``agent_chat_topics`` stores named topics per session, each with an optional
  remembered ``provider`` and ``model`` so switching to a topic can restore the
  preferred model for that line of work.
* ``agent_chat_turn_topics`` maps ``(session_id, turn_id)`` to a ``topic_id`` so
  already-answered turns can be assigned or reclassified to another topic at
  any time without re-running the LLM.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from typing import Any

from dodaios.agent_chat.events import now_ms

TOPICS_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_chat_topics (
    topic_id    TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL,
    name        TEXT NOT NULL,
    provider    TEXT NOT NULL DEFAULT '',
    model       TEXT NOT NULL DEFAULT '',
    created_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_chat_topics_session
    ON agent_chat_topics(session_id, created_ms ASC);
CREATE TABLE IF NOT EXISTS agent_chat_turn_topics (
    session_id  TEXT NOT NULL,
    turn_id     TEXT NOT NULL,
    topic_id    TEXT NOT NULL,
    updated_ms  INTEGER NOT NULL,
    PRIMARY KEY (session_id, turn_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_chat_turn_topics_topic
    ON agent_chat_turn_topics(session_id, topic_id);
"""

_MAX_TOPIC_NAME_LEN = 120


def _clean_topic_name(raw: str) -> str:
    name = " ".join((raw or "").split()).strip()
    if not name:
        raise ValueError("topic name must not be empty")
    return name[:_MAX_TOPIC_NAME_LEN]


class TopicsStoreMixin:
    """Mixin on :class:`AgentChatStore` for chat topic persistence."""

    _conn: sqlite3.Connection
    _lock: threading.Lock

    @staticmethod
    def _topic_row(row: sqlite3.Row, *, turn_count: int = 0) -> dict[str, Any]:
        return {
            "topic_id": str(row["topic_id"]),
            "session_id": str(row["session_id"]),
            "name": str(row["name"]),
            "provider": str(row["provider"] or ""),
            "model": str(row["model"] or ""),
            "created_ms": int(row["created_ms"]),
            "updated_ms": int(row["updated_ms"]),
            "turn_count": int(turn_count),
        }

    def list_topics(self, session_id: str) -> list[dict[str, Any]]:
        """Return every topic of ``session_id`` with its classified turn count."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT t.*, COALESCE(c.cnt, 0) AS turn_count "
                "FROM agent_chat_topics t "
                "LEFT JOIN ("
                "  SELECT topic_id, COUNT(*) AS cnt "
                "  FROM agent_chat_turn_topics WHERE session_id = ? GROUP BY topic_id"
                ") c ON c.topic_id = t.topic_id "
                "WHERE t.session_id = ? "
                "ORDER BY t.created_ms ASC, t.topic_id ASC",
                (session_id, session_id),
            ).fetchall()
        return [self._topic_row(row, turn_count=int(row["turn_count"])) for row in rows]

    def get_topic(self, session_id: str, topic_id: str) -> dict[str, Any] | None:
        """Return one topic of ``session_id`` or ``None`` if absent."""
        with self._lock:
            row = self._conn.execute(
                "SELECT t.*, ("
                "  SELECT COUNT(*) FROM agent_chat_turn_topics tt "
                "  WHERE tt.session_id = t.session_id AND tt.topic_id = t.topic_id"
                ") AS turn_count "
                "FROM agent_chat_topics t "
                "WHERE t.session_id = ? AND t.topic_id = ?",
                (session_id, topic_id),
            ).fetchone()
        return self._topic_row(row, turn_count=int(row["turn_count"])) if row is not None else None

    def create_topic(
        self,
        session_id: str,
        name: str,
        *,
        provider: str = "",
        model: str = "",
    ) -> dict[str, Any]:
        """Create a persistent topic branch for ``session_id``."""
        clean_name = _clean_topic_name(name)
        clean_provider = (provider or "").strip()
        clean_model = (model or "").strip()
        topic_id = f"topic-{uuid.uuid4().hex[:12]}"
        ts = now_ms()
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_chat_topics "
                "(topic_id, session_id, name, provider, model, created_ms, updated_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (topic_id, session_id, clean_name, clean_provider, clean_model, ts, ts),
            )
            self._conn.commit()
        return {
            "topic_id": topic_id,
            "session_id": session_id,
            "name": clean_name,
            "provider": clean_provider,
            "model": clean_model,
            "created_ms": ts,
            "updated_ms": ts,
            "turn_count": 0,
        }

    def update_topic(
        self,
        session_id: str,
        topic_id: str,
        *,
        name: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any] | None:
        """Rename a topic or update its remembered provider/model."""
        fields: list[str] = []
        values: list[Any] = []
        if name is not None:
            fields.append("name = ?")
            values.append(_clean_topic_name(name))
        if provider is not None:
            fields.append("provider = ?")
            values.append(provider.strip())
        if model is not None:
            fields.append("model = ?")
            values.append(model.strip())
        if not fields:
            return self.get_topic(session_id, topic_id)
        ts = now_ms()
        fields.append("updated_ms = ?")
        values.append(ts)
        values.extend([session_id, topic_id])
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE agent_chat_topics SET {', '.join(fields)} "  # noqa: S608 - fixed column names
                "WHERE session_id = ? AND topic_id = ?",
                values,
            )
            self._conn.commit()
        if cur.rowcount == 0:
            return None
        return self.get_topic(session_id, topic_id)

    def delete_topic(self, session_id: str, topic_id: str) -> bool:
        """Remove a topic and unassign any turns linked to it."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM agent_chat_turn_topics WHERE session_id = ? AND topic_id = ?",
                (session_id, topic_id),
            )
            cur = self._conn.execute(
                "DELETE FROM agent_chat_topics WHERE session_id = ? AND topic_id = ?",
                (session_id, topic_id),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def assign_turn_topic(
        self,
        session_id: str,
        turn_id: str,
        topic_id: str | None,
    ) -> dict[str, Any]:
        """Assign or reclassify ``turn_id`` to ``topic_id`` (or clear when ``None``/empty)."""
        clean_turn = (turn_id or "").strip()
        if not clean_turn:
            raise ValueError("turn_id must not be empty")
        clean_topic = (topic_id or "").strip()
        ts = now_ms()
        with self._lock:
            if not clean_topic:
                self._conn.execute(
                    "DELETE FROM agent_chat_turn_topics WHERE session_id = ? AND turn_id = ?",
                    (session_id, clean_turn),
                )
                self._conn.commit()
                return {"session_id": session_id, "turn_id": clean_turn, "topic_id": None}
            exists = self._conn.execute(
                "SELECT 1 FROM agent_chat_topics WHERE session_id = ? AND topic_id = ?",
                (session_id, clean_topic),
            ).fetchone()
            if exists is None:
                raise KeyError(f"topic not found: {clean_topic}")
            self._conn.execute(
                "INSERT INTO agent_chat_turn_topics (session_id, turn_id, topic_id, updated_ms) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id, turn_id) DO UPDATE SET "
                "topic_id = excluded.topic_id, updated_ms = excluded.updated_ms",
                (session_id, clean_turn, clean_topic, ts),
            )
            self._conn.commit()
        return {"session_id": session_id, "turn_id": clean_turn, "topic_id": clean_topic}

    def list_turn_topics(self, session_id: str) -> dict[str, str]:
        """Return ``{turn_id: topic_id}`` for every classified turn in ``session_id``."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_id, topic_id FROM agent_chat_turn_topics WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        return {str(row["turn_id"]): str(row["topic_id"]) for row in rows}
