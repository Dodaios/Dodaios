"""Short session lookups must not queue behind a whole transcript or a commit."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from _thread import LockType
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

log = logging.getLogger(__name__)

#: Idle read connections a reader keeps for the next caller. More callers at
#: once each open their own connection; the extra ones close when returned.
_IDLE_KEPT: Final[int] = 4



def cleared_seq(conn: sqlite3.Connection, session_id: str) -> int:
    """The seq the session's conversation starts at, 0 = its first event."""
    row = conn.execute(
        "SELECT cleared_seq FROM agent_chat_sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    return int(row[0] or 0) if row is not None else 0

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


class ReadConnection:
    """Lazy, read-only WAL connections for one class of reads, one per caller.

    Every concurrent caller takes its own connection from a small pool, so a
    reader never waits for another reader or for the writer's lock: in WAL
    mode a reader sees the last commit and the writer never blocks it. An
    in-memory database belongs to its original connection, so reads there
    still take the store's lock.
    """

    def __init__(
        self, path: str, writer: sqlite3.Connection, lock: LockType,
        fold: Callable[[Any], str] | None = None,
    ) -> None:
        self._uri = (
            Path(path).absolute().as_uri() + "?mode=ro" if path not in ("", ":memory:") else ""
        )
        self._writer_lock = lock
        self._writer = writer
        self._fold = fold
        self._pool_lock = threading.Lock()
        self._idle: list[sqlite3.Connection] = []
        self._closed = False

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Keep the connection exclusive until all rows have been fetched."""
        if not self._uri:
            with self._writer_lock:
                self._check_open()
                yield self._writer
            return
        conn = self._checkout()
        reusable = False
        try:
            # A clear may commit between two reads of one logical snapshot.
            # Both reads must observe the same version of the conversation.
            with conn:
                conn.execute("BEGIN")
                yield conn
            reusable = True
        finally:
            self._checkin(conn, reusable)

    def _check_open(self) -> None:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

    def _checkout(self) -> sqlite3.Connection:
        with self._pool_lock:
            self._check_open()
            if self._idle:
                return self._idle.pop()
        reader = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
        reader.row_factory = sqlite3.Row
        if self._fold is not None:
            reader.create_function("dodaios_fold", 1, self._fold, deterministic=True)
        return reader

    def _checkin(self, conn: sqlite3.Connection, reusable: bool) -> None:
        """Keep a healthy connection for the next caller; close the rest."""
        with self._pool_lock:
            if reusable and not self._closed and len(self._idle) < _IDLE_KEPT:
                self._idle.append(conn)
                return
        conn.close()

    def close(self) -> None:
        with self._pool_lock:
            self._closed = True
            idle, self._idle = self._idle, []
        for conn in idle:
            conn.close()


class SessionReader(ReadConnection):
    """Keep short lookups independent of both history reads and writes."""

    def __init__(self, path: str, writer: sqlite3.Connection, lock: LockType) -> None:
        super().__init__(path, writer, lock)
        self.opening_cache: dict[tuple[str, int], tuple[str, str]] = {}
        self._cache_lock = threading.Lock()
        self._generation = 0

    @property
    def generation(self) -> int:
        """Read before a read starts; :meth:`remember` refuses a value read before a forget."""
        return self._generation

    def cached(self, key: tuple[str, int]) -> tuple[str, str] | None:
        with self._cache_lock:
            return self.opening_cache.get(key)

    def remember(self, key: tuple[str, int], titles: tuple[str, str], generation: int) -> None:
        """Cache titles read in a transaction that began at ``generation``.

        Readers run in parallel, so one may still hold a row a delete has
        already removed. Its result must not outlive that delete.
        """
        with self._cache_lock:
            if generation != self._generation:
                return
            if len(self.opening_cache) >= 2048:
                self.opening_cache.clear()
            self.opening_cache[key] = titles

    def forget(self, session_id: str) -> None:
        """Called under the writer lock, after the commit. Private databases never cache titles."""
        if self._uri:
            with self._cache_lock:
                self._generation += 1
                for key in [k for k in self.opening_cache if k[0] == session_id]:
                    del self.opening_cache[key]

    def get(self, session_id: str) -> sqlite3.Row | None:
        with self.read() as conn:
            return conn.execute(
                "SELECT * FROM agent_chat_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()


class HistoryReader(ReadConnection):
    """Transcript reads get their own pool, so a long history page never
    makes a one-row session lookup wait, nor the other way around."""

    # Restores text kept in a blob file (blob_offload.py); set by the store.
    hydrate_json: Callable[[str], str] | None = None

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
                    # A row with offloaded text counts as oversized, as it was.
                    if payload is None or len(payload) > remaining or b'"_blobs"' in payload:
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
                    if self.hydrate_json is not None:
                        event = self.hydrate_json(event)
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
