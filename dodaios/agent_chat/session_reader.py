"""Short session lookups must not queue behind a whole transcript or a commit."""

from __future__ import annotations

import sqlite3
import threading
from _thread import LockType
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def cleared_seq(conn: sqlite3.Connection, session_id: str) -> int:
    """The first visible sequence number, or zero before the first clear."""
    row = conn.execute(
        "SELECT cleared_seq FROM agent_chat_sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    return int(row[0] or 0) if row is not None else 0


class ReadConnection:
    """One lazy, read-only WAL connection for one class of reads.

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

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Keep the connection exclusive until all rows have been fetched."""
        with self._lock:
            if self._closed:
                raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
            if self._conn is None:
                reader = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
                reader.row_factory = sqlite3.Row
                self._conn = reader
            if not self._uri:
                yield self._conn
                return
            # A clear may commit between the floor lookup and the event query.
            # Both reads must observe the same version of the conversation.
            with self._conn:
                self._conn.execute("BEGIN")
                yield self._conn

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._uri and self._conn is not None:
                self._conn.close()


class SessionReader(ReadConnection):
    """Keep short lookups independent of both history reads and writes."""

    def __init__(self, path: str, writer: sqlite3.Connection, lock: LockType) -> None:
        super().__init__(path, writer, lock)
        self.opening_cache: dict[tuple[str, int], tuple[str, str]] = {}

    def forget(self, session_id: str) -> None:
        """Called under the writer lock. Private databases never cache titles."""
        if self._uri:
            with self._lock:
                for key in [k for k in self.opening_cache if k[0] == session_id]:
                    del self.opening_cache[key]

    def get(self, session_id: str) -> sqlite3.Row | None:
        with self.read() as conn:
            return conn.execute(
                "SELECT * FROM agent_chat_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()


class HistoryReader(ReadConnection):
    """Bound speculative work and release the reader between socket frames."""

    def assistant_texts(self, session_id: str, *, limit: int = 300) -> list[tuple[int, str]]:
        """The newest ``limit`` messages the assistant wrote in a session, newest first."""
        with self.read() as conn:
            rows = conn.execute(
                "SELECT ts_ms, json_extract(payload, '$.text') AS text FROM agent_chat_events "
                "WHERE session_id = ? AND kind = 'assistant_text' ORDER BY seq DESC LIMIT ?",
                (session_id, int(limit)),
            ).fetchall()
        return [(int(r["ts_ms"]), str(r["text"] or "")) for r in rows]

    @staticmethod
    def _past(conn: sqlite3.Connection, session_id: str, limit: int) -> bool:
        # A covering index seek avoids touching even the first tool result.
        return (
            conn.execute(
                "SELECT seq FROM agent_chat_events WHERE session_id = ? AND seq >= "
                "(SELECT cleared_seq FROM agent_chat_sessions WHERE session_id = ?) "
                "ORDER BY seq LIMIT 1 OFFSET ?",
                (session_id, session_id, limit),
            ).fetchone()
            is not None
        )

    def recent(self, session_id: str) -> list[sqlite3.Row]:
        """A small display-only text window while the full history is read.

        Use the existing partial text index. A turn can have thousands of
        multi-megabyte tool records between the question and its answer.
        """
        remaining = 128 * 1024
        rows: list[sqlite3.Row] = []
        with self.read() as conn:
            if not self._past(conn, session_id, 96):
                return []
            cursor = conn.execute(
                "SELECT seq, ts_ms, kind, CASE WHEN length(CAST(payload AS BLOB)) <= ? "
                "THEN CAST(payload AS BLOB) END AS payload FROM agent_chat_events "
                "INDEXED BY idx_agent_chat_events_text_search "
                "WHERE session_id = ? AND seq >= (SELECT cleared_seq FROM agent_chat_sessions "
                "WHERE session_id = ?) AND kind IN "
                "('user_message', 'agent_message', 'assistant_text') ORDER BY seq DESC LIMIT 12",
                (remaining, session_id, session_id),
            )
            try:
                for row in cursor:
                    payload = row["payload"]
                    if payload is None or len(payload) > remaining:
                        break
                    rows.append(row)
                    remaining -= len(payload)
            finally:
                cursor.close()
            # Old voice imports lack the marker on their question and answer.
            # Only the full home snapshot can match those to archived calls.
            if rows and self._needs_archive(conn, session_id, rows[-1]["seq"]):
                return []
        rows.reverse()
        return rows

    @staticmethod
    def _needs_archive(conn: sqlite3.Connection, sid: str, first: int) -> bool:
        session = conn.execute(
            "SELECT surface FROM agent_chat_sessions WHERE session_id = ?", (sid,)
        ).fetchone()
        if not session or session[0] != "jarvis":
            return False
        # The excerpt must stay cheap even across thousands of intervening tools.
        if conn.execute(
            "SELECT seq FROM agent_chat_events WHERE session_id = ? AND seq >= ? "
            "LIMIT 1 OFFSET 512",
            (sid, first),
        ).fetchone():
            return True
        return (
            conn.execute(
                "SELECT 1 FROM agent_chat_events WHERE session_id = ? AND seq >= ? "
                "AND kind = 'turn_started' AND CASE WHEN json_valid(payload) "
                "THEN json_extract(payload, '$.runner') = 'voice' ELSE 1 END LIMIT 1",
                (sid, first),
            ).fetchone()
            is not None
        )

    def preload(self, session_id: str) -> list[sqlite3.Row] | None:
        """Accept only a complete small transcript for a speculative sidebar read.

        Stop at the first oversized row. A partial timeline cannot safely supply
        a reconnect cursor, even when it includes the most recent event.
        """
        remaining = 512 * 1024
        rows = []
        with self.read() as conn:
            if self._past(conn, session_id, 128):
                return None
            cursor = conn.execute(
                "SELECT seq, ts_ms, kind, CASE WHEN length(CAST(payload AS BLOB)) <= ? "
                "THEN CAST(payload AS BLOB) END AS payload FROM agent_chat_events "
                "WHERE session_id = ? AND seq >= (SELECT cleared_seq FROM agent_chat_sessions "
                "WHERE session_id = ?) ORDER BY seq LIMIT 128",
                (remaining, session_id, session_id),
            )
            try:
                for row in cursor:
                    payload = row["payload"]
                    if payload is None or len(payload) > remaining:
                        return None
                    remaining -= len(payload)
                    rows.append(row)
            finally:
                cursor.close()
        return rows

    def page(self, session_id: str, after: int, through: int) -> tuple[str, int]:
        """Encode stored JSON once in SQLite, retaining the normal corrupt-row fallback.

        Stop after 96 events or roughly half a MiB. A single large event stays
        intact. The query checks the clear boundary again on every page.
        """
        parts: list[str] = []
        size = 0
        with self.read() as conn:
            cursor = conn.execute(
                "SELECT seq, json_object('seq', seq, 'ts_ms', ts_ms, 'kind', kind, "
                "'payload', json(CASE WHEN json_valid(payload) THEN payload ELSE '{}' END)) "
                "FROM agent_chat_events WHERE session_id = ? AND seq > ? AND seq <= ? "
                "AND seq >= (SELECT cleared_seq FROM agent_chat_sessions WHERE session_id = ?) "
                "ORDER BY seq LIMIT 96",
                (session_id, after, through, session_id),
            )
            try:
                for seq, event in cursor:
                    parts.append(event)
                    after = seq
                    size += len(event)
                    if size >= 512 * 1024:
                        break
            finally:
                cursor.close()
        if not parts:
            return "", after
        return '{"type":"history","events":[' + ",".join(parts) + "]}", after
