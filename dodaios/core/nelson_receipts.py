"""Durable operation receipts for opt-in Nelson features.

The caller must authenticate scope/session and hold the actuator lease across
claim and OS dispatch. This ledger alone cannot prevent a physical action
already dispatched during cancellation, nor does it grant authorization.
Calls are synchronous SQLite; async callers run them in a worker thread
(``asyncio.to_thread``) so the serving loop never blocks.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path


class State(StrEnum):
    RESERVED = "RESERVED"
    DISPATCHING = "DISPATCHING"
    VERIFIED = "VERIFIED"
    DENIED = "DENIED"
    CANCELLED = "CANCELLED"
    UNCERTAIN = "UNCERTAIN"


class ReceiptConflict(ValueError):
    """A receipt or generation does not match; do not dispatch."""


class ReceiptLedger:
    """Explicitly constructed local SQLite store, not initialized at app boot."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with self._write() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                scope TEXT NOT NULL, session TEXT NOT NULL,
                generation INTEGER NOT NULL CHECK(generation > 0),
                active INTEGER NOT NULL CHECK(active IN (0, 1)),
                PRIMARY KEY(scope, session))""")
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                scope TEXT NOT NULL, session TEXT NOT NULL, op TEXT NOT NULL,
                digest BLOB NOT NULL CHECK(length(digest) = 32),
                generation INTEGER NOT NULL CHECK(generation > 0),
                state TEXT NOT NULL CHECK(state IN ('RESERVED', 'DISPATCHING',
                    'VERIFIED', 'DENIED', 'CANCELLED', 'UNCERTAIN')),
                PRIMARY KEY(scope, op),
                FOREIGN KEY(scope, session) REFERENCES sessions(scope, session))""")

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:  # broad-except: roll back whatever was half written, then re-raise
            db.rollback()
            raise
        finally:
            db.close()

    def current(self, scope: str, session: str) -> tuple[int, bool] | None:
        """``(generation, active)`` of a session, or ``None`` if it never started."""
        with self._read() as db:
            row = db.execute(
                "SELECT generation, active FROM sessions WHERE scope = ? AND session = ?",
                (scope, session),
            ).fetchone()
        return None if row is None else (int(row[0]), bool(row[1]))

    def receipt(self, scope: str, op: str) -> tuple[str, int, State] | None:
        """``(session, generation, state)`` of one operation, or ``None``."""
        with self._read() as db:
            row = db.execute(
                "SELECT session, generation, state FROM receipts WHERE scope = ? AND op = ?",
                (scope, op),
            ).fetchone()
        return None if row is None else (str(row[0]), int(row[1]), State(row[2]))

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=2)
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _invalidate(db: sqlite3.Connection, scope: str, session: str) -> None:
        db.execute("""UPDATE receipts SET state = CASE state
            WHEN 'RESERVED' THEN 'CANCELLED' ELSE 'UNCERTAIN' END
            WHERE scope = ? AND session = ? AND state IN ('RESERVED', 'DISPATCHING')""",
            (scope, session))

    def activate(self, scope: str, session: str) -> int:
        """Only after explicit activation and exclusive session ownership."""
        with self._write() as db:
            self._invalidate(db, scope, session)
            db.execute("""INSERT INTO sessions VALUES (?, ?, 1, 1)
                ON CONFLICT(scope, session) DO UPDATE SET
                generation = generation + 1, active = 1""", (scope, session))
            row = db.execute(
                "SELECT generation FROM sessions WHERE scope = ? AND session = ?",
                (scope, session),
            ).fetchone()
            if row is None:
                raise ReceiptConflict("missing_session")
            return int(row[0])

    def cancel(self, scope: str, session: str, generation: int) -> bool:
        with self._write() as db:
            changed = db.execute("""UPDATE sessions SET active = 0, generation = generation + 1
                WHERE scope = ? AND session = ? AND generation = ? AND active = 1""",
                (scope, session, generation)).rowcount
            if changed:
                self._invalidate(db, scope, session)
            return changed == 1

    def reserve(self, scope: str, session: str, op: str, digest: bytes, generation: int) -> State:
        if len(digest) != 32:
            raise ReceiptConflict("invalid_digest")
        with self._write() as db:
            row = db.execute(
                "SELECT session, digest, generation, state FROM receipts"
                " WHERE scope = ? AND op = ?",
                (scope, op),
            ).fetchone()
            if row is not None:
                if row[:3] != (session, digest, generation):
                    raise ReceiptConflict("operation_conflict")
                return State(row[3])
            if db.execute("""SELECT 1 FROM sessions WHERE scope = ? AND session = ?
                AND generation = ? AND active = 1""",
                (scope, session, generation),
            ).fetchone() is None:
                raise ReceiptConflict("inactive_generation")
            db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, 'RESERVED')",
                       (scope, session, op, digest, generation))
            return State.RESERVED

    def recover(self) -> int:
        """After a crash: end active sessions, cancel queued work, mark dispatched work uncertain.

        Returns how many receipts changed. Nothing is retried.
        """
        with self._write() as db:
            changed = db.execute("""UPDATE receipts SET state = CASE state
                WHEN 'RESERVED' THEN 'CANCELLED' ELSE 'UNCERTAIN' END
                WHERE state IN ('RESERVED', 'DISPATCHING')""").rowcount
            db.execute(
                "UPDATE sessions SET active = 0, generation = generation + 1 WHERE active = 1"
            )
            return changed

    def deny(self, scope: str, session: str, op: str, generation: int) -> bool:
        """Approval denied, expired or stale: the reserved operation never dispatches."""
        with self._write() as db:
            return db.execute("""UPDATE receipts SET state = 'DENIED'
                WHERE scope = ? AND session = ? AND op = ? AND generation = ?
                AND state = 'RESERVED'""",
                (scope, session, op, generation)).rowcount == 1

    def claim(self, scope: str, session: str, op: str, generation: int) -> bool:
        """Reserve the right to dispatch once; never retry an uncertain effect."""
        with self._write() as db:
            return db.execute("""UPDATE receipts SET state = 'DISPATCHING'
                WHERE scope = ? AND session = ? AND op = ? AND generation = ? AND state = 'RESERVED'
                AND EXISTS (SELECT 1 FROM sessions WHERE scope = ? AND session = ?
                    AND generation = ? AND active = 1)""",
                (scope, session, op, generation, scope, session, generation)).rowcount == 1

    def complete(self, scope: str, session: str, op: str, generation: int, state: State) -> bool:
        if state not in (State.VERIFIED, State.UNCERTAIN):
            raise ReceiptConflict("invalid_terminal_state")
        with self._write() as db:
            return db.execute("""UPDATE receipts SET state = ? WHERE scope = ? AND session = ?
                AND op = ? AND generation = ? AND state = 'DISPATCHING'""",
                (state.value, scope, session, op, generation)).rowcount == 1
