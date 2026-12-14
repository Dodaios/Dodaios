"""Lightweight local SQLite WAL ledger for skill execution and invocation stats.

Records ``skill_name``, ``surface``, ``outcome``, ``duration_ms``, and ``ts_ms``
in a bounded local SQLite database (no cloud export, no prompt or payload text)
so users and routes (``GET /api/skills/usage``) can inspect which skills are
used, how reliably they succeed, and how fast they run.

Initialises lazily on first read or write so importing this module touches no
disk on the boot critical path.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Final

from dodaios.core.paths import user_data_dir

log = logging.getLogger(__name__)

MAX_ROWS: Final[int] = 10_000
RETENTION_DAYS: Final[int] = 90
_PRUNE_EVERY: Final[int] = 100
_DAY_MS: Final[int] = 86_400_000
VALID_OUTCOMES: Final[frozenset[str]] = frozenset({"ok", "error", "denied", "rendered"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name TEXT NOT NULL,
    surface TEXT NOT NULL DEFAULT 'unknown',
    outcome TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    ts_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_usage_ts ON skill_usage(ts_ms);
CREATE INDEX IF NOT EXISTS idx_skill_usage_name_ts ON skill_usage(skill_name, ts_ms);
"""


def default_ledger_path() -> Path:
    """Default SQLite file path under the user data directory."""
    return user_data_dir() / "skill_usage.db"


class SkillUsageLedger:
    """Thread-safe SQLite WAL ledger with bounded retention and 30-day summaries."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        max_rows: int = MAX_ROWS,
        retention_days: int = RETENTION_DAYS,
    ) -> None:
        if max_rows < 1:
            raise ValueError("max_rows must be >= 1")
        if retention_days < 1:
            raise ValueError("retention_days must be >= 1")
        self._path = db_path or default_ledger_path()
        self._max_rows = max_rows
        self._retention_days = retention_days
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._writes_since_prune = 0

    @property
    def db_path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), check_same_thread=False, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(_SCHEMA)
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def record(
        self,
        skill_name: str,
        *,
        surface: str = "unknown",
        outcome: str = "ok",
        duration_ms: int = 0,
        ts_ms: int | None = None,
    ) -> None:
        """Append one skill invocation event and enforce bounded retention."""
        name = (skill_name or "").strip()
        if not name:
            return
        surf = (surface or "unknown").strip()[:64] or "unknown"
        norm_outcome = (outcome or "ok").strip().lower()
        if norm_outcome not in VALID_OUTCOMES:
            norm_outcome = "error"
        clamped_ms = max(0, int(duration_ms))
        stamp = int(ts_ms) if ts_ms is not None else int(time.time() * 1000)

        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO skill_usage (skill_name, surface, outcome, duration_ms, ts_ms) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, surf, norm_outcome, clamped_ms, stamp),
            )
            self._writes_since_prune += 1
            if self._writes_since_prune >= _PRUNE_EVERY:
                self._prune_locked(conn, now_ms=stamp)
                self._writes_since_prune = 0
            conn.commit()

    def prune(self, *, now_ms: int | None = None) -> int:
        """Remove rows older than ``retention_days`` or above ``max_rows``."""
        stamp = int(now_ms) if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            removed = self._prune_locked(conn, now_ms=stamp)
            conn.commit()
            return removed

    def _prune_locked(self, conn: sqlite3.Connection, *, now_ms: int) -> int:
        cutoff = now_ms - self._retention_days * _DAY_MS
        cur_age = conn.execute("DELETE FROM skill_usage WHERE ts_ms < ?", (cutoff,))
        removed = int(cur_age.rowcount or 0)
        row = conn.execute("SELECT COUNT(*) AS cnt FROM skill_usage").fetchone()
        total = int(row["cnt"]) if row is not None else 0
        if total > self._max_rows:
            excess = total - self._max_rows
            cur_cap = conn.execute(
                "DELETE FROM skill_usage WHERE id IN ("
                "SELECT id FROM skill_usage ORDER BY ts_ms ASC, id ASC LIMIT ?"
                ")",
                (excess,),
            )
            removed += int(cur_cap.rowcount or 0)
        return removed

    def summary(
        self,
        *,
        days: int = 30,
        limit: int = 50,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Return aggregate usage metrics over the last ``days`` days."""
        bounded_days = max(1, min(int(days), 365))
        bounded_limit = max(1, min(int(limit), 200))
        stamp = int(now_ms) if now_ms is not None else int(time.time() * 1000)
        since_ms = stamp - bounded_days * _DAY_MS

        with self._lock:
            conn = self._connect()
            outcome_rows = conn.execute(
                "SELECT outcome, COUNT(*) AS cnt FROM skill_usage "
                "WHERE ts_ms >= ? GROUP BY outcome",
                (since_ms,),
            ).fetchall()
            outcomes = {str(r["outcome"]): int(r["cnt"]) for r in outcome_rows}
            total_invocations = sum(outcomes.values())

            unique_row = conn.execute(
                "SELECT COUNT(DISTINCT skill_name) AS cnt FROM skill_usage WHERE ts_ms >= ?",
                (since_ms,),
            ).fetchone()
            unique_skills = int(unique_row["cnt"]) if unique_row is not None else 0

            skill_rows = conn.execute(
                "SELECT "
                "  skill_name, "
                "  COUNT(*) AS invocations, "
                "  SUM(CASE WHEN outcome IN ('ok', 'rendered') THEN 1 ELSE 0 END) AS ok_count, "
                "  SUM(CASE WHEN outcome = 'error' THEN 1 ELSE 0 END) AS error_count, "
                "  SUM(CASE WHEN outcome = 'denied' THEN 1 ELSE 0 END) AS denied_count, "
                "  AVG(duration_ms) AS avg_duration_ms, "
                "  MAX(ts_ms) AS last_used_ts_ms, "
                "  GROUP_CONCAT(DISTINCT surface) AS surfaces "
                "FROM skill_usage "
                "WHERE ts_ms >= ? "
                "GROUP BY skill_name "
                "ORDER BY invocations DESC, last_used_ts_ms DESC "
                "LIMIT ?",
                (since_ms, bounded_limit),
            ).fetchall()

        skills: list[dict[str, Any]] = []
        for row in skill_rows:
            invocations = int(row["invocations"])
            ok_count = int(row["ok_count"] or 0)
            surfaces_raw = str(row["surfaces"] or "")
            surfaces = sorted(s for s in surfaces_raw.split(",") if s)
            skills.append(
                {
                    "skill_name": str(row["skill_name"]),
                    "invocations": invocations,
                    "ok_count": ok_count,
                    "error_count": int(row["error_count"] or 0),
                    "denied_count": int(row["denied_count"] or 0),
                    "success_rate": round(ok_count / invocations, 4) if invocations else 0.0,
                    "avg_duration_ms": round(float(row["avg_duration_ms"] or 0.0), 2),
                    "last_used_ts_ms": int(row["last_used_ts_ms"] or 0),
                    "surfaces": surfaces,
                }
            )

        return {
            "days": bounded_days,
            "total_invocations": total_invocations,
            "unique_skills": unique_skills,
            "outcomes": outcomes,
            "skills": skills,
        }

    def recent(self, *, limit: int = 50, skill_name: str = "") -> list[dict[str, Any]]:
        """Return the most recent usage rows, newest first."""
        bounded = max(1, min(int(limit), 200))
        with self._lock:
            conn = self._connect()
            if skill_name.strip():
                rows = conn.execute(
                    "SELECT skill_name, surface, outcome, duration_ms, ts_ms "
                    "FROM skill_usage WHERE skill_name = ? "
                    "ORDER BY ts_ms DESC, id DESC LIMIT ?",
                    (skill_name.strip(), bounded),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT skill_name, surface, outcome, duration_ms, ts_ms "
                    "FROM skill_usage ORDER BY ts_ms DESC, id DESC LIMIT ?",
                    (bounded,),
                ).fetchall()
        return [
            {
                "skill_name": str(r["skill_name"]),
                "surface": str(r["surface"]),
                "outcome": str(r["outcome"]),
                "duration_ms": int(r["duration_ms"]),
                "ts_ms": int(r["ts_ms"]),
            }
            for r in rows
        ]


_SINGLETON_LOCK = threading.Lock()
_LEDGER: SkillUsageLedger | None = None


def get_usage_ledger() -> SkillUsageLedger:
    """Return the process-wide :class:`SkillUsageLedger` singleton."""
    global _LEDGER
    with _SINGLETON_LOCK:
        if _LEDGER is None:
            _LEDGER = SkillUsageLedger()
        return _LEDGER


def set_usage_ledger(ledger: SkillUsageLedger | None) -> None:
    """Replace or reset the process-wide usage ledger (for tests)."""
    global _LEDGER
    with _SINGLETON_LOCK:
        _LEDGER = ledger


def record_skill_usage(
    skill_name: str,
    *,
    surface: str = "unknown",
    outcome: str = "ok",
    duration_ms: int = 0,
    ts_ms: int | None = None,
) -> None:
    """Best-effort helper that records skill usage without breaking execution."""
    try:
        get_usage_ledger().record(
            skill_name,
            surface=surface,
            outcome=outcome,
            duration_ms=duration_ms,
            ts_ms=ts_ms,
        )
    except (sqlite3.Error, OSError) as exc:
        log.warning("skill usage ledger write failed for %s: %s", skill_name, exc)


__all__ = [
    "MAX_ROWS",
    "RETENTION_DAYS",
    "VALID_OUTCOMES",
    "SkillUsageLedger",
    "default_ledger_path",
    "get_usage_ledger",
    "record_skill_usage",
    "set_usage_ledger",
]
