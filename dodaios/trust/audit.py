"""The owner's audit log: every action that went through the tool gateway.

One append-only list. The ``ToolExecutor`` writes a row for every call that
reaches it, whatever became of it: ran, failed, was blocked, refused, timed
out, was cancelled, or waits for a spoken "yes". A row says when, which tool,
who or what started it (the owner's own turn, a routine, a trigger, an agent),
how it was approved, how it ended, and the receipt of what it did.

Tamper-proof against the agent, in three layers:

* the only writer is the executor (code, never a tool); no tool, no route and
  no MCP surface exposes a write, edit or delete;
* the table refuses ``UPDATE``, ``DELETE`` and ``REPLACE`` (triggers), so a
  stray statement cannot change history;
* rows form a hash chain (``row_hash`` covers the row and ``prev_hash``), and a
  seal says how many rows there are and what the last hash is, signed with a key
  from the credential store: :meth:`AuditLog.verify` reports rows that were
  changed, removed (the newest ones too) or added behind the log's back,
  including after the triggers were dropped or the chain was computed anew.
  Rows added while nobody could seal (an earlier version of the app, a locked
  credential store) are named as such for good; what follows is sealed again.

What it cannot show: a file that was deleted whole or swapped for an older copy
of itself, a change by someone who can read the credential store, and, where no
credential store can be written, a change at the end of the log.

The log never raises into a call: a log that cannot write is a warning, not a
failed action.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import logging
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Final

from dodaios.core.redact import (
    hold_secret,
    redact_data,
    redact_json,
    redact_link,
    redact_secrets,
)

log = logging.getLogger(__name__)

OUTCOMES: Final[tuple[str, ...]] = (
    "executed",
    "failed",
    "blocked",
    "denied",
    "timeout",
    "unavailable",
    "cancelled",
    "awaiting_confirmation",
)

ORIGINS: Final[tuple[str, ...]] = ("owner", "routine", "trigger", "agent")

APPROVAL_MODES: Final[tuple[str, ...]] = (
    "auto_tier",
    "always_rule",
    "owner_click",
    "explicit_intent",
    "stance",
    "grant",
    "none",
    "other",
)

_COLUMNS: Final[tuple[str, ...]] = (
    "id",
    "ts_ms",
    "day",
    "trace_id",
    "tool",
    "action",
    "origin",
    "origin_detail",
    "session_id",
    "approval",
    "approval_by",
    "tier",
    "effect",
    "outcome",
    "error",
    "duration_ms",
    "args_preview",
    "receipt_state",
    "receipt",
    "prediction",
)

#: Columns added after the first release. They join the row hash only when they
#: hold something, so rows written before the column existed still verify.
_OPTIONAL_HASHED: Final[tuple[str, ...]] = ("prediction",)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    ts_ms INTEGER NOT NULL,
    day TEXT NOT NULL,
    trace_id TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL,
    origin_detail TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    approval TEXT NOT NULL DEFAULT 'none',
    approval_by TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '',
    effect TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    args_preview TEXT NOT NULL DEFAULT '',
    receipt_state TEXT NOT NULL DEFAULT '',
    receipt TEXT NOT NULL DEFAULT '',
    prediction TEXT NOT NULL DEFAULT '',
    prev_hash TEXT NOT NULL,
    row_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_day ON audit(day);
CREATE INDEX IF NOT EXISTS audit_tool ON audit(tool);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_replace BEFORE INSERT ON audit
WHEN EXISTS (SELECT 1 FROM audit WHERE seq = NEW.seq OR id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TABLE IF NOT EXISTS audit_seal (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    rows INTEGER NOT NULL,
    last_hash TEXT NOT NULL,
    gaps TEXT NOT NULL,
    signature TEXT NOT NULL
);
"""

_GENESIS = "0" * 64

#: The credential slot of the seal keys: JSON, one key per log file.
SEAL_KEY_SLOT: Final[str] = "trust_audit_seal"

_INSERT = (
    "INSERT INTO audit ("  # noqa: S608 — column names are constants, values are bound
    + ", ".join(_COLUMNS)
    + ", prev_hash, row_hash) VALUES ("
    + ", ".join("?" for _ in _COLUMNS)
    + ", ?, ?)"
)


# ----------------------------------------------------------------- derivation


def origin_of(config_snapshot: dict[str, Any] | None) -> tuple[str, str]:
    """Who or what started this call: ``(origin, detail)``.

    Read from the trusted run context, never from tool arguments: a scheduled
    or chained task sets ``current_trigger_path`` before its run, so the
    ancestry is there for every call the run makes.
    """
    cfg = config_snapshot or {}
    session = str(cfg.get("approval_ref") or "").removeprefix("agent-chat:")
    try:
        from dodaios.core.protocols import current_started_by_user, current_trigger_path

        path = tuple(current_trigger_path.get())
        by_user = bool(current_started_by_user.get())
    except Exception:  # noqa: BLE001 — an unreadable context is an unknown origin, not an error
        path, by_user = (), False
    if path:
        detail = " > ".join(path)
        if by_user:
            detail += " (run now)"
        return ("trigger" if len(path) > 1 else "routine"), detail[:200]
    # A turn nobody typed, or work marked as running without the owner. Over the
    # MCP server of a CLI seat only the turn still says so.
    from dodaios.core.chat_turn import current_chat_turn
    from dodaios.core.chat_turn import origin_of as turn_origin
    from dodaios.safety.reversibility import unattended_origin

    turn = current_chat_turn.get()
    kind = unattended_origin(cfg) or (turn_origin(turn) if turn is not None else "")
    if kind in ("routine", "trigger", "agent", "watchdog", "system"):
        origin = kind if kind in ORIGINS else "agent"
        return origin, (f"{kind} {session}".strip())[:200]
    source = str(cfg.get("tool_origin") or "").strip()
    if source in ("", "agent-chat", "realtime", "trust-undo", "brain"):
        detail = {"realtime": "voice", "trust-undo": "undo"}.get(source, "chat")
        return "owner", (f"{detail} {session}".strip())[:200]
    parts = [source]
    for key in ("mission_id", "worker_id"):
        if cfg.get(key):
            parts.append(f"{key}={cfg[key]}")
    return "agent", " ".join(parts)[:200]


def approval_of(
    *, needs_confirm: bool, approved_by: str | None, decision_by: str | None, tier: str
) -> tuple[str, str]:
    """How the call was cleared: ``(mode, raw label)``."""
    by = (approved_by or "").strip()
    if not needs_confirm:
        if (decision_by or "") == "whitelist":
            return "always_rule", "whitelist"
        return "auto_tier", tier
    if by == "explicit-intent":
        return "explicit_intent", by
    if by == "user":
        return "owner_click", by
    if by in ("bypass", "chat-bypass", "chat-accept-edits"):
        return "stance", by
    if by.startswith(("scheduled-task:", "skill-runner:")):
        return "grant", by
    if by == "auto":
        return "auto_tier", by
    return "other", by


# ---------------------------------------------------------------------- store


#: The fields of a receipt that prove something: like its links they stay usable.
_PROOF: Final = ("sha256", "path", "event_id")


def _masked_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    """``receipt`` without credentials, for a row that can never be repaired.

    Its free text (summary, command, error) is masked like a log line. A checksum or a
    link looks like a secret to the rules for that, so in the proof only a key or a held
    value is, and in a link what its query names as one.
    """
    proof = {name: receipt[name] for name in _PROOF if name in receipt}
    masked = {**redact_data(receipt), **redact_data(proof, labels=False)}
    if isinstance(receipt.get("links"), list):
        masked["links"] = [redact_link(str(link)) for link in receipt["links"]]
    if isinstance(receipt.get("evidence"), dict):
        masked["evidence"] = _masked_receipt(receipt["evidence"])
    return masked


def _row_hash(prev: str, fields: dict[str, Any]) -> str:
    fields = {k: v for k, v in fields.items() if k not in _OPTIONAL_HASHED or v}
    body = json.dumps(
        fields, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")
    )
    return hashlib.sha256((prev + body).encode("utf-8")).hexdigest()


def _seal_key(path: Path, *, create: bool) -> str:
    """The key that signs the seal of the log at ``path``, or ``""`` for none.

    Kept per file, so a second data folder never reads as a log whose seal was
    taken away.
    """
    from dodaios.core.config import get_secret, set_secret

    name = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:16]
    try:
        keys = json.loads(get_secret(SEAL_KEY_SLOT) or "{}")
        if create:
            keys[name] = secrets.token_hex(32)
        key = str(keys.get(name) or "")
        hold_secret(f"{SEAL_KEY_SLOT}#{name}", key)  # the slot is a document, which no log repeats
        return key if not create or set_secret(SEAL_KEY_SLOT, json.dumps(keys)) else ""
    except Exception:  # broad-except: without a key the log still writes and chains
        log.warning("audit: no key for the seal of %s", path, exc_info=True)
        return ""


def _signature(key: str, rows: int, last_hash: str, gaps: str) -> str:
    said = f"{rows}:{last_hash}:{gaps}".encode()
    return hmac.new(key.encode(), said, hashlib.sha256).hexdigest()


class AuditLog:
    """Append-only audit store (SQLite). Only the executor appends."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._last_hash = _GENESIS
        self._rows = 0
        self._key = ""
        #: False once the seal did not fit: it is left as it is, for good.
        self._sealed = False
        #: ``[first, last]`` of the rows that were added without a seal.
        self._gaps: list[list[int]] = []

    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._path), check_same_thread=False)
            from dodaios.core.sqlite_tuning import tune_connection

            tune_connection(conn)
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            have = {r[1] for r in conn.execute("PRAGMA table_info(audit)")}
            if "prediction" not in have:  # a log written before predictions existed
                conn.execute("ALTER TABLE audit ADD COLUMN prediction TEXT NOT NULL DEFAULT ''")
                conn.commit()
            row = conn.execute("SELECT row_hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            self._last_hash = row["row_hash"] if row else _GENESIS
            self._rows = conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            self._key = _seal_key(self._path, create=False)
            if self._key and (self._rows or self._seal(conn)):
                self._sealed = self._seal_fits(
                    conn, self._rows, self._last_hash
                ) or self._seal_behind_a_gap(conn)
            else:  # a new log, one from before the seal, or one that was moved here
                self._key = self._key or _seal_key(self._path, create=True)
                self._sealed = bool(self._key)
                self._write_seal(conn, self._rows, self._last_hash)
                conn.commit()
            self._conn = conn
        return self._conn

    @staticmethod
    def _seal(conn: sqlite3.Connection) -> sqlite3.Row | None:
        found: sqlite3.Row | None = conn.execute("SELECT * FROM audit_seal").fetchone()
        return found

    def _seal_fits(self, conn: sqlite3.Connection, rows: int, last_hash: str) -> bool:
        seal = self._seal(conn)
        if seal is None or (seal["rows"], seal["last_hash"]) != (rows, last_hash):
            return False
        self._gaps = json.loads(seal["gaps"])
        wanted = _signature(self._key, rows, last_hash, seal["gaps"])
        return hmac.compare_digest(str(seal["signature"]), wanted)

    def _seal_behind_a_gap(self, conn: sqlite3.Connection) -> bool:
        """Every sealed row is there, more follow: name those and seal from here on."""
        seal = self._seal(conn)
        if seal is None or not 0 < seal["rows"] < self._rows:
            return False
        last = conn.execute(
            "SELECT row_hash FROM audit ORDER BY seq LIMIT 1 OFFSET ?", (seal["rows"] - 1,)
        ).fetchone()[0]
        if not self._seal_fits(conn, seal["rows"], last):
            return False
        self._gaps.append([seal["rows"] + 1, self._rows])
        self._sealed = True
        self._write_seal(conn, self._rows, self._last_hash)
        conn.commit()
        return True

    def _write_seal(self, conn: sqlite3.Connection, rows: int, last_hash: str) -> None:
        if self._sealed:
            gaps = json.dumps(self._gaps)
            signature = _signature(self._key, rows, last_hash, gaps)
            conn.execute(
                "INSERT OR REPLACE INTO audit_seal VALUES (1, ?, ?, ?, ?)",
                (rows, last_hash, gaps, signature),
            )

    def new_id(self) -> str:
        return uuid.uuid4().hex[:16]

    def record(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Append one row. Returns the stored row, or ``None`` when it could not be written."""
        now = int(time.time() * 1000)
        ts_ms = int(entry.get("ts_ms") or now)
        fields: dict[str, Any] = {
            "id": str(entry.get("id") or self.new_id()),
            "ts_ms": ts_ms,
            "day": time.strftime("%Y-%m-%d", time.localtime(ts_ms / 1000)),
            "trace_id": str(entry.get("trace_id") or ""),
            "tool": str(entry.get("tool") or "")[:200],
            "action": str(entry.get("action") or "")[:80],
            "origin": str(entry.get("origin") or "owner"),
            "origin_detail": redact_secrets(str(entry.get("origin_detail") or ""))[:200],
            "session_id": str(entry.get("session_id") or "")[:80],
            "approval": str(entry.get("approval") or "none"),
            "approval_by": str(entry.get("approval_by") or "")[:120],
            "tier": str(entry.get("tier") or ""),
            "effect": str(entry.get("effect") or ""),
            "outcome": str(entry.get("outcome") or "failed"),
            "error": redact_secrets(str(entry.get("error") or ""))[:500],
            "duration_ms": int(entry.get("duration_ms") or 0),
            "args_preview": redact_secrets(str(entry.get("args_preview") or ""))[:500],
            "receipt_state": str((entry.get("receipt") or {}).get("state") or ""),
            "receipt": json.dumps(
                _masked_receipt(json.loads(json.dumps(entry["receipt"], default=str))),
                ensure_ascii=False,
            )
            if entry.get("receipt")
            else "",
            "prediction": redact_json(entry["prediction"], ensure_ascii=False)
            if entry.get("prediction")
            else "",
        }
        try:
            self._append(fields)
        except Exception:  # noqa: BLE001 — a log that cannot write never costs the action
            log.warning("audit: could not record %s", fields["tool"], exc_info=True)
            return None
        return self._public(fields)

    def _append(self, fields: dict[str, Any]) -> None:
        with self._lock:
            conn = self._db()
            prev = self._last_hash
            digest = _row_hash(prev, fields)
            try:
                conn.execute(_INSERT, [*(fields[c] for c in _COLUMNS), prev, digest])
                self._write_seal(conn, self._rows + 1, digest)
                conn.commit()
            except sqlite3.Error:
                conn.rollback()  # a row and its seal, or neither
                raise
            self._last_hash = digest
            self._rows += 1

    @staticmethod
    def _public(fields: dict[str, Any]) -> dict[str, Any]:
        row = {k: v for k, v in fields.items() if k not in ("receipt", "prediction")}
        for column in ("receipt", "prediction"):
            raw = fields.get(column) or ""
            try:
                row[column] = json.loads(raw) if raw else None
            except ValueError:  # a damaged column reads as "none"; the row still lists
                row[column] = None
        return row

    def query(
        self,
        *,
        day: str = "",
        tool: str = "",
        origin: str = "",
        outcome: str = "",
        limit: int = 200,
        before_seq: int = 0,
    ) -> dict[str, Any]:
        """Newest first. ``next_before`` pages further back."""
        where, params = self._where(day, tool, origin, outcome)
        if before_seq:
            where.append("seq < ?")
            params.append(int(before_seq))
        limit = max(1, min(int(limit), 5000))
        sql = "SELECT * FROM audit"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY seq DESC LIMIT ?"
        with self._lock:
            rows = self._db().execute(sql, [*params, limit + 1]).fetchall()
        page = rows[:limit]
        items = [{**self._public(dict(r)), "seq": r["seq"]} for r in page]
        return {
            "entries": items,
            "next_before": page[-1]["seq"] if len(rows) > limit and page else None,
        }

    def get(self, row_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db().execute("SELECT * FROM audit WHERE id = ?", (row_id,)).fetchone()
        return {**self._public(dict(row)), "seq": row["seq"]} if row else None

    @staticmethod
    def _where(day: str, tool: str, origin: str, outcome: str) -> tuple[list[str], list[Any]]:
        where: list[str] = []
        params: list[Any] = []
        for column, value in (("day", day), ("origin", origin), ("outcome", outcome)):
            if value:
                where.append(f"{column} = ?")
                params.append(value)
        if tool:
            where.append("lower(tool) = ?")
            params.append(tool.lower())
        return where, params

    def facets(self) -> dict[str, list[str]]:
        """The days and tools present, for the filter menus."""
        with self._lock:
            conn = self._db()
            days = [
                r[0]
                for r in conn.execute("SELECT DISTINCT day FROM audit ORDER BY day DESC LIMIT 90")
            ]
            tools = [r[0] for r in conn.execute("SELECT DISTINCT tool FROM audit ORDER BY tool")]
        return {"days": days, "tools": tools}

    def export(self, fmt: str = "json", **filters: Any) -> tuple[str, str]:
        """``(media_type, body)`` for every row matching the filters, oldest first."""
        where, params = self._where(
            str(filters.get("day") or ""),
            str(filters.get("tool") or ""),
            str(filters.get("origin") or ""),
            str(filters.get("outcome") or ""),
        )
        sql = "SELECT * FROM audit" + (  # noqa: S608 — fixed clauses, values are bound
            " WHERE " + " AND ".join(where) if where else ""
        )
        with self._lock:
            cursor = self._db().execute(sql + " ORDER BY seq", params)
            rows = [self._public(dict(r)) for r in cursor]
        if fmt == "csv":
            buf = io.StringIO()
            columns = [c for c in _COLUMNS if c not in ("receipt", "prediction")] + [
                "receipt_summary",
                "receipt_links",
                "prediction_verdict",
                "prediction_confidence",
            ]
            writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                receipt = row.get("receipt") or {}
                writer.writerow(
                    {
                        **row,
                        "receipt_summary": receipt.get("summary", ""),
                        "receipt_links": " ".join(receipt.get("links") or []),
                        "prediction_verdict": (row.get("prediction") or {}).get("verdict", ""),
                        "prediction_confidence": (row.get("prediction") or {}).get(
                            "confidence", ""
                        ),
                    }
                )
            return "text/csv; charset=utf-8", buf.getvalue()
        return "application/json", json.dumps(rows, ensure_ascii=False, indent=1)

    def predictions(self, since_ms: int = 0, limit: int = 100_000) -> list[dict[str, Any]]:
        """Rows that carry a prediction (oldest first): ``ts_ms``, ``tool``, and the prediction."""
        with self._lock:
            rows = (
                self._db()
                .execute(
                    "SELECT ts_ms, tool, prediction FROM audit "
                    "WHERE prediction != '' AND ts_ms >= ? ORDER BY seq LIMIT ?",
                    (int(since_ms), int(limit)),
                )
                .fetchall()
            )
        found: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["prediction"])
            except ValueError:
                log.warning("audit: unreadable prediction on a %s row skipped", row["tool"])
                continue
            if isinstance(data, dict):
                found.append({**data, "ts_ms": row["ts_ms"], "tool": row["tool"]})
        return found

    def verify(self) -> dict[str, Any]:
        """Walk the chain, then compare its end with the seal.

        ``ok`` is false at the first row that does not match; for a missing or
        added end that is the row behind the shorter of the two. ``unsealed``
        names the added rows when nothing else is wrong.
        """
        prev = _GENESIS
        count = 0
        with self._lock:
            conn = self._db()
            rows = conn.execute("SELECT * FROM audit ORDER BY seq").fetchall()
            seal = self._seal(conn)
            last = rows[-1]["row_hash"] if rows else _GENESIS
            sealed = not self._key or (self._sealed and self._seal_fits(conn, len(rows), last))
        for row in rows:
            fields = {c: row[c] for c in _COLUMNS}
            if row["prev_hash"] != prev or _row_hash(prev, fields) != row["row_hash"]:
                return {"ok": False, "rows": count, "broken_at": row["seq"]}
            prev = row["row_hash"]
            count += 1
        if sealed and self._gaps:
            unsealed = [list(gap) for gap in self._gaps]
            first = unsealed[0][0]
            return {"ok": False, "rows": count, "broken_at": first, "unsealed": unsealed}
        if sealed:
            return {"ok": True, "rows": count, "broken_at": None}
        # As many rows as sealed, but others: the chain was computed anew, from
        # which row on nobody can tell.
        rows_sealed = seal["rows"] if seal is not None else count
        broken_at = 1 if rows_sealed == count else min(count, rows_sealed) + 1
        return {"ok": False, "rows": count, "broken_at": broken_at}

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


_DEFAULT: list[AuditLog] = []


def audit_log() -> AuditLog:
    """The process-wide log under the data dir (built on first use)."""
    if not _DEFAULT:
        from dodaios.core.config import DATA_DIR

        _DEFAULT.append(AuditLog(Path(DATA_DIR) / "trust" / "audit.db"))
    return _DEFAULT[0]


def set_audit_log(log_: AuditLog | None) -> None:
    """Swap the process-wide log (tests, a custom data dir)."""
    _DEFAULT.clear()
    if log_ is not None:
        _DEFAULT.append(log_)


__all__ = [
    "APPROVAL_MODES",
    "ORIGINS",
    "OUTCOMES",
    "AuditLog",
    "approval_of",
    "audit_log",
    "origin_of",
    "set_audit_log",
]
