"""The self-change registry's storage: ``self_changes.db``.

Three tables, all written by code in this package only (no tool, route or MCP
surface writes them from the agent's side):

``changes``      one row per versioned change: what, who, why, the exact text
                 before and after, the diff, the state.
``history``      every state move, append-only (triggers refuse UPDATE/DELETE).
``evaluations``  every regression result a gate produced, append-only. The agent
                 cannot edit its own grade: nothing here updates or deletes one.
``evidence``     what a measurement found about a change (the numbers that let it
                 in, kept it, or took it back), append-only.

The file is older than the kernel's versioned storage, so it grows the way it
always did: new tables with ``IF NOT EXISTS``, new columns added when missing.
An app update never rebuilds it.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.core.redact import redact_secrets

from .surfaces import State, Surface

log = logging.getLogger(__name__)

DB_NAME: Final = "self_changes.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    surface TEXT NOT NULL,
    target TEXT NOT NULL,
    version INTEGER NOT NULL,
    before_text TEXT,
    after_text TEXT,
    diff TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    turn TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    core INTEGER NOT NULL DEFAULT 0,
    core_reasons TEXT NOT NULL DEFAULT '[]',
    gate TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '',
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS changes_target ON changes(surface, target);
CREATE INDEX IF NOT EXISTS changes_ref ON changes(ref);
CREATE TABLE IF NOT EXISTS history (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS evaluations (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    suite TEXT NOT NULL,
    status TEXT NOT NULL,
    score REAL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS history_no_update BEFORE UPDATE ON history
BEGIN SELECT RAISE(ABORT, 'the self-change history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS history_no_delete BEFORE DELETE ON history
BEGIN SELECT RAISE(ABORT, 'the self-change history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS evaluations_no_update BEFORE UPDATE ON evaluations
BEGIN SELECT RAISE(ABORT, 'evaluation results are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evaluations_no_delete BEFORE DELETE ON evaluations
BEGIN SELECT RAISE(ABORT, 'evaluation results are append-only'); END;
CREATE TRIGGER IF NOT EXISTS changes_no_delete BEFORE DELETE ON changes
BEGIN SELECT RAISE(ABORT, 'a recorded self-change is never deleted'); END;
CREATE TABLE IF NOT EXISTS evidence (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    step TEXT NOT NULL,
    verdict TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS evidence_change ON evidence(change_id, seq);
CREATE TRIGGER IF NOT EXISTS evidence_no_update BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT, 'measurement evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS evidence_no_delete BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT, 'measurement evidence is append-only'); END;
"""

#: The person's locks (docs/self-improvement.md, "Locks"): one row per locked target.
#: Made on its own, after the schema above, so that a file whose locks cannot be made
#: still opens and its changes stay readable. An older app never reads this table and
#: ignores it; a lock is not enforced by an app that does not know it. ``target`` is the
#: lock key (``surfaces.lock_key``).
_LOCKS = """
CREATE TABLE IF NOT EXISTS locks (
    surface TEXT NOT NULL,
    target TEXT NOT NULL,
    set_ms INTEGER NOT NULL,
    PRIMARY KEY (surface, target)
);
"""

#: Columns added after the first release of the file: ``name -> declaration``.
_ADDED_COLUMNS: Final[dict[str, str]] = {
    # What a proposed change waits for: "measurement", "check" or "" (an older one).
    "waits": "TEXT NOT NULL DEFAULT ''",
}


_READ_LOCKS: Final = "SELECT surface, target, set_ms FROM locks"
LOCKS_OK: Final = "ok"
LOCKS_BUSY: Final = "busy"
LOCKS_DAMAGED: Final = "damaged"
_BUSY_TRIES: Final = 3
_BUSY_WAIT_S: Final = 0.05


def _is_busy(exc: sqlite3.Error) -> bool:
    """A file or table another connection holds for a moment (not a format problem)."""
    text = str(exc).lower()
    return "locked" in text or "busy" in text


# The class below defines a method called ``list``, which would shadow the builtin
# inside its annotations; ``_List`` is the builtin for those.
_List = list


@dataclass(slots=True)
class Change:
    id: str
    surface: Surface
    target: str
    version: int
    before: str | None
    after: str | None
    diff: str
    author: str
    turn: str
    reason: str
    state: State
    core: bool
    core_reasons: _List[str]
    gate: dict[str, Any]
    note: str
    ref: str
    created_ms: int
    updated_ms: int
    seq: int = 0
    #: What a proposed change waits for: "measurement", "check" or "" (an older one).
    waits: str = ""

    def public(self, *, with_text: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "surface": self.surface.value,
            "target": self.target,
            "version": self.version,
            "diff": self.diff,
            "author": self.author,
            "turn": self.turn,
            "reason": self.reason,
            "state": self.state.value,
            "core": self.core,
            "core_reasons": self.core_reasons,
            "gate": self.gate,
            "note": self.note,
            "waits": self.waits,
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
        }
        if with_text:
            out["before"], out["after"] = self.before, self.after
        return out


def _now() -> int:
    return int(time.time() * 1000)


class ChangeStore:
    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        #: How the lock record read last (to log a change of state once, not every call).
        self._lock_state = ""

    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path, check_same_thread=False)
            from dodaios.core.sqlite_tuning import tune_connection

            tune_connection(conn)
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            have = {row[1] for row in conn.execute("PRAGMA table_info(changes)")}
            for name, declaration in _ADDED_COLUMNS.items():
                if name not in have:
                    conn.execute(f"ALTER TABLE changes ADD COLUMN {name} {declaration}")
            conn.commit()
            try:
                conn.executescript(_LOCKS)
            except sqlite3.Error:  # the changes stay usable; the locks then read as unreadable
                log.warning("self_change: the lock table could not be made", exc_info=True)
            self._conn = conn
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @staticmethod
    def _change(row: sqlite3.Row) -> Change:
        return Change(
            id=row["id"],
            surface=Surface(row["surface"]),
            target=row["target"],
            version=row["version"],
            before=row["before_text"],
            after=row["after_text"],
            diff=row["diff"],
            author=row["author"],
            turn=row["turn"],
            reason=row["reason"],
            state=State(row["state"]),
            core=bool(row["core"]),
            core_reasons=json.loads(row["core_reasons"] or "[]"),
            gate=json.loads(row["gate"] or "{}"),
            note=row["note"],
            ref=row["ref"],
            created_ms=row["created_ms"],
            updated_ms=row["updated_ms"],
            seq=row["seq"],
            waits=row["waits"],
        )

    # ------------------------------------------------------------- writes

    def add(
        self,
        *,
        surface: Surface,
        target: str,
        before: str | None,
        after: str | None,
        diff: str,
        author: str,
        turn: str,
        reason: str,
        state: State,
        core: bool,
        core_reasons: _List[str],
        gate: dict[str, Any],
        ref: str = "",
        waits: str = "",
    ) -> Change:
        with self._lock:
            conn = self._db()
            version = (
                conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM changes WHERE surface=? AND target=?",
                    (surface.value, target),
                ).fetchone()[0]
                + 1
            )
            now = _now()
            change_id = uuid.uuid4().hex[:16]
            conn.execute(
                "INSERT INTO changes (id, surface, target, version, before_text, after_text, diff,"
                " author, turn, reason, state, core, core_reasons, gate, ref,"
                " created_ms, updated_ms, waits)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    change_id,
                    surface.value,
                    target,
                    version,
                    before,
                    after,
                    diff,
                    author[:120],
                    turn[:120],
                    reason[:500],
                    state.value,
                    int(core),
                    json.dumps(core_reasons),
                    json.dumps(gate, default=str),
                    ref,
                    now,
                    now,
                    waits,
                ),
            )
            conn.execute(
                "INSERT INTO history (change_id, ts_ms, src, dst, actor, note)"
                " VALUES (?,?,?,?,?,?)",
                (change_id, now, "", state.value, author[:120], "recorded"),
            )
            conn.commit()
        return self.get(change_id)  # type: ignore[return-value]

    def move(self, change_id: str, state: State, *, actor: str, note: str = "") -> Change:
        note = redact_secrets(note)
        with self._lock:
            conn = self._db()
            row = conn.execute("SELECT state FROM changes WHERE id=?", (change_id,)).fetchone()
            if row is None:
                raise KeyError(change_id)
            now = _now()
            conn.execute(
                "UPDATE changes SET state=?, note=?, updated_ms=? WHERE id=?",
                (state.value, note[:500], now, change_id),
            )
            conn.execute(
                "INSERT INTO history (change_id, ts_ms, src, dst, actor, note)"
                " VALUES (?,?,?,?,?,?)",
                (change_id, now, row["state"], state.value, actor[:120], note[:500]),
            )
            conn.commit()
        return self.get(change_id)  # type: ignore[return-value]

    def set_note(self, change_id: str, note: str) -> None:
        """Replace the note of a change (why it stands where it stands)."""
        with self._lock:
            conn = self._db()
            conn.execute(
                "UPDATE changes SET note=? WHERE id=?", (redact_secrets(note)[:500], change_id)
            )
            conn.commit()

    def set_gate(self, change_id: str, gate: dict[str, Any]) -> None:
        with self._lock:
            conn = self._db()
            conn.execute(
                "UPDATE changes SET gate=? WHERE id=?", (json.dumps(gate, default=str), change_id)
            )
            conn.commit()

    def record_evaluation(
        self, change_id: str, suite: str, status: str, score: float | None, detail: str
    ) -> None:
        """Gate code only. Nothing else in the app writes an evaluation."""
        with self._lock:
            conn = self._db()
            conn.execute(
                "INSERT INTO evaluations (change_id, ts_ms, suite, status, score, detail)"
                " VALUES (?,?,?,?,?,?)",
                (change_id, _now(), suite, status, score, redact_secrets(detail)[:1000]),
            )
            conn.commit()

    def record_evidence(self, change_id: str, step: str, verdict: str, body: str) -> None:
        """Kernel code only: what a measurement found, as canonical JSON."""
        with self._lock:
            conn = self._db()
            conn.execute(
                "INSERT INTO evidence (change_id, ts_ms, step, verdict, body) VALUES (?,?,?,?,?)",
                (change_id, _now(), step, verdict, body),
            )
            conn.commit()

    # -------------------------------------------------------------- locks

    def locks(self) -> tuple[_List[tuple[str, str, int]], bool]:
        """Every lock as ``(surface, key, set_ms)``, and whether the record could be read."""
        rows, status = self.locks_state()
        return rows, status == LOCKS_OK

    def locks_state(self) -> tuple[_List[tuple[str, str, int]], str]:
        """The locks and how the read went: ``ok``, ``busy`` or ``damaged``.

        Anything but ``ok`` answers no rows, and the caller must then treat every lockable
        target as locked. ``busy`` is a file another connection holds for a moment (retried
        a few times first). ``damaged`` is a table that cannot be read, or one that holds a
        row naming no target: nobody can tell what that row locked, so nothing is skipped.
        A table that is missing is made again once (the first attempt may have failed for
        a moment). A row with a surface and a key is a lock, whatever else is wrong with it
        (a time that is no number reads as 0). The first reading that differs from the one
        before is logged; the same state is not logged on every call.
        """
        with self._lock:
            rows, state = self._read_locks()
        self._note_lock_state(state)
        return rows, state

    def _read_locks(self) -> tuple[_List[tuple[str, str, int]], str]:
        found = None
        healed = False
        for attempt in range(_BUSY_TRIES + 1):
            try:
                found = self._db().execute(_READ_LOCKS).fetchall()
                break
            except sqlite3.OperationalError as exc:  # the state is logged once, by _note_lock_state
                if _is_busy(exc):
                    if attempt + 1 < _BUSY_TRIES:
                        time.sleep(_BUSY_WAIT_S)
                        continue
                    return [], LOCKS_BUSY
                if "no such table" in str(exc).lower() and not healed:
                    healed = True
                    try:
                        self._db().executescript(_LOCKS)
                    except sqlite3.Error:
                        log.info("self_change: the lock table is not made again", exc_info=True)
                    continue
                return [], LOCKS_DAMAGED
            except sqlite3.Error:  # the state is logged once, by _note_lock_state
                return [], LOCKS_DAMAGED
        if found is None:
            return [], LOCKS_BUSY
        out: _List[tuple[str, str, int]] = []
        for row in found:
            surface, key, set_ms = row[0], row[1], row[2]
            if not (isinstance(surface, str) and isinstance(key, str) and key):
                return [], LOCKS_DAMAGED
            out.append((surface, key, set_ms if isinstance(set_ms, int) else 0))
        return out, LOCKS_OK

    def _note_lock_state(self, state: str) -> None:
        if state == self._lock_state:
            return
        before, self._lock_state = self._lock_state, state
        if state != LOCKS_OK:
            log.warning("self_change: the lock record cannot be read (%s)", state)
        elif before:
            log.info("self_change: the lock record can be read again")

    def add_lock(self, surface: str, key: str) -> bool:
        """Record a lock; ``False`` when it was there already. Raises ``sqlite3.Error``."""
        with self._lock:
            conn = self._db()
            cur = conn.execute(
                "INSERT OR IGNORE INTO locks (surface, target, set_ms) VALUES (?,?,?)",
                (surface, key, _now()),
            )
            conn.commit()
            return cur.rowcount > 0

    def remove_locks(self, surface: str, keys: _List[str]) -> int:
        """Delete the locks of ``surface`` kept under any of ``keys``. Raises ``sqlite3.Error``."""
        with self._lock:
            conn = self._db()
            removed = 0
            for key in keys:
                removed += conn.execute(
                    "DELETE FROM locks WHERE surface=? AND target=?", (surface, key)
                ).rowcount
            conn.commit()
            return removed

    # -------------------------------------------------------------- reads

    def evidence(self, change_id: str) -> _List[dict[str, Any]]:
        """Every measurement recorded for a change, oldest first."""
        with self._lock:
            rows = (
                self._db()
                .execute(
                    "SELECT ts_ms, step, verdict, body FROM evidence"
                    " WHERE change_id=? ORDER BY seq",
                    (change_id,),
                )
                .fetchall()
            )
        return [
            {
                "ts_ms": r["ts_ms"],
                "step": r["step"],
                "verdict": r["verdict"],
                "evidence": json.loads(r["body"]),
            }
            for r in rows
        ]

    def applied_ms(self, change_id: str) -> int:
        """When the change went into effect (its first move to trial or live); 0 if never."""
        return self.first_application(change_id)[0]

    def first_application(self, change_id: str) -> tuple[int, int]:
        """Timestamp and history sequence of the first activation, or zeros if missing."""
        with self._lock:
            row = (
                self._db()
                .execute(
                    "SELECT ts_ms, seq FROM history"
                    " WHERE change_id=? AND dst IN ('trial', 'live') ORDER BY seq LIMIT 1",
                    (change_id,),
                )
                .fetchone()
            )
        return (int(row[0]), int(row[1])) if row else (0, 0)

    def get(self, change_id: str) -> Change | None:
        with self._lock:
            row = self._db().execute("SELECT * FROM changes WHERE id=?", (change_id,)).fetchone()
        return self._change(row) if row else None

    def by_ref(self, ref: str) -> Change | None:
        with self._lock:
            row = (
                self._db()
                .execute("SELECT * FROM changes WHERE ref=? ORDER BY seq DESC LIMIT 1", (ref,))
                .fetchone()
            )
        return self._change(row) if row else None

    def list(
        self,
        *,
        since_ms: int = 0,
        states: tuple[State, ...] = (),
        limit: int = 200,
        by_move: bool = False,
    ) -> _List[Change]:
        """Changes made since ``since_ms``, the newest made first.

        ``by_move`` puts the one that moved last first instead (``updated_ms``):
        with ``states``, the changes that reached one of them most recently.
        """
        sql, args = "SELECT * FROM changes WHERE created_ms >= ?", [since_ms]
        if states:
            sql += f" AND state IN ({','.join('?' for _ in states)})"  # noqa: S608
            args += [s.value for s in states]  # type: ignore[misc]
        sql += (
            " ORDER BY updated_ms DESC, seq DESC LIMIT ?"
            if by_move
            else " ORDER BY seq DESC LIMIT ?"
        )
        args.append(limit)
        with self._lock:
            rows = self._db().execute(sql, args).fetchall()
        return [self._change(r) for r in rows]

    def history(self, change_id: str) -> _List[dict[str, Any]]:
        with self._lock:
            rows = (
                self._db()
                .execute(
                    "SELECT ts_ms, src, dst, actor, note FROM history"
                    " WHERE change_id=? ORDER BY seq",
                    (change_id,),
                )
                .fetchall()
            )
        return [dict(r) for r in rows]

    def evaluations(
        self, change_id: str = "", suite: str = "", limit: int = 100
    ) -> _List[dict[str, Any]]:
        sql, args = "SELECT * FROM evaluations WHERE 1=1", []
        if change_id:
            sql += " AND change_id=?"
            args.append(change_id)
        if suite:
            sql += " AND suite=?"
            args.append(suite)
        sql += " ORDER BY seq DESC LIMIT ?"
        args.append(limit)  # type: ignore[arg-type]
        with self._lock:
            rows = self._db().execute(sql, args).fetchall()
        return [dict(r) for r in rows]
