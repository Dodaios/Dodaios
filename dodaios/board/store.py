"""BoardStore — read-only API facade on top of ``personal.db``.

The aggregator writes; the store reads. It is used by the FastAPI routes
(``dodaios/ui/web/board_routes.py``) to produce JSON-serialisable dicts.
No event-parsing logic here — this class only exposes aggregated data.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import date as _date
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dodaios.board.aggregator import _ensure_daily_stats_columns
from dodaios.board.categories import BOARD_CATEGORY_KEYS
from dodaios.core.sqlite_tuning import tune_connection


class BoardStore:
    """Synchronous read interface for the board DB."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._file_id: tuple[int, int] | None = None

    # ------------------------------------------------------------------
    # Connection-Handling
    # ------------------------------------------------------------------

    def _open_conn(self) -> sqlite3.Connection:
        created = not self._db_path.exists()
        if created:
            # Create an empty DB so that GET endpoints do not raise 500 errors
            # before the first aggregator run.
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            self._db_path, check_same_thread=False, isolation_level=None
        )
        tune_connection(conn)
        conn.row_factory = sqlite3.Row
        if created:
            conn.executescript(
                (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
            )
        _ensure_schema(conn)
        return conn

    def _connect(self) -> sqlite3.Connection:
        """Return a fresh tuned connection (kept for direct callers/tests)."""
        return self._open_conn()

    def _ensure_conn(self) -> sqlite3.Connection:
        """Return a reused tuned WAL connection, reopening if the file changed."""
        if self._conn is not None:
            try:
                st = self._db_path.stat()
                fid = (st.st_dev, st.st_ino)
                if fid == self._file_id:
                    return self._conn
            except OSError:
                pass  # File was deleted or moved — reopen cleanly below.
            self.close()
        conn = self._open_conn()
        try:
            st = self._db_path.stat()
            self._file_id = (st.st_dev, st.st_ino)
        except OSError:  # database removed between open and stat; next call reopens
            self._file_id = None
        self._conn = conn
        return conn

    def close(self) -> None:
        """Close the cached SQLite connection if open."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
                self._file_id = None

    def __del__(self) -> None:
        try:
            self.close()
        except (sqlite3.Error, RuntimeError):
            pass  # Interpreter shutdown — connection already finalized.

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def summary(self, *, window_days: int = 30) -> dict[str, Any]:
        """Totals and windowed stats. No PII.

        ``window_days`` controls the time range over which ``tools_recent``
        and ``voice_first_try_rate`` are averaged. Totals always cover the
        entire history.
        """
        with self._lock:
            conn = self._ensure_conn()
            cutoff = (_today() - timedelta(days=window_days)).isoformat()

            totals = conn.execute(
                """
                SELECT
                    COALESCE(SUM(tasks_completed), 0)      AS tasks_completed,
                    COALESCE(SUM(tasks_failed), 0)         AS tasks_failed,
                    COALESCE(SUM(voice_commands_count), 0) AS voice_commands,
                    COALESCE(SUM(hours_saved_estimate), 0) AS hours_saved,
                    COALESCE(SUM(active_events_count), 0)  AS activity_events,
                    COALESCE(SUM(conversation_seconds_estimate), 0)
                                                             AS conversation_seconds,
                    COALESCE(SUM(user_words_count), 0)     AS user_words,
                    COALESCE(SUM(jarvis_words_count), 0)   AS jarvis_words,
                    COALESCE(SUM(session_count), 0)        AS session_count,
                    COALESCE(SUM(CASE WHEN active_events_count > 0 THEN 1 ELSE 0 END), 0)
                                                             AS active_days,
                    MIN(date)                              AS first_day
                FROM daily_stats
                """
            ).fetchone()

            window = conn.execute(
                """
                SELECT
                    COALESCE(SUM(tasks_completed), 0)      AS tasks_completed,
                    COALESCE(SUM(tasks_failed), 0)         AS tasks_failed,
                    COALESCE(SUM(voice_commands_count), 0) AS voice_commands,
                    COALESCE(SUM(hours_saved_estimate), 0) AS hours_saved,
                    COALESCE(SUM(active_events_count), 0)  AS activity_events,
                    COALESCE(SUM(conversation_seconds_estimate), 0)
                                                             AS conversation_seconds,
                    COALESCE(SUM(user_words_count), 0)     AS user_words,
                    COALESCE(SUM(jarvis_words_count), 0)   AS jarvis_words,
                    COALESCE(SUM(session_count), 0)        AS session_count,
                    AVG(voice_first_try_rate)              AS avg_first_try
                FROM daily_stats
                WHERE date >= ?
                """,
                (cutoff,),
            ).fetchone()

            tool_rows = conn.execute(
                "SELECT tools_used FROM daily_stats WHERE date >= ?",
                (cutoff,),
            ).fetchall()
            tools_recent: set[str] = set()
            for row in tool_rows:
                try:
                    for name in json.loads(row["tools_used"] or "[]"):
                        if isinstance(name, str):
                            tools_recent.add(name)
                except (TypeError, json.JSONDecodeError):
                    continue

            streak_days = _calc_streak(conn)
            longest_streak = _calc_longest_streak(conn)

            return {
                "window_days": window_days,
                "totals": {
                    "tasks_completed": int(totals["tasks_completed"]),
                    "tasks_failed":    int(totals["tasks_failed"]),
                    "voice_commands":  int(totals["voice_commands"]),
                    "hours_saved":     float(totals["hours_saved"]),
                    "activity_events": int(totals["activity_events"]),
                    "conversation_hours": (
                        float(totals["conversation_seconds"]) / 3600.0
                    ),
                    "user_words":      int(totals["user_words"]),
                    "jarvis_words":    int(totals["jarvis_words"]),
                    "session_count":   int(totals["session_count"]),
                    "active_days":     int(totals["active_days"]),
                    "first_day":       totals["first_day"],
                },
                "window": {
                    "tasks_completed":   int(window["tasks_completed"]),
                    "tasks_failed":      int(window["tasks_failed"]),
                    "voice_commands":    int(window["voice_commands"]),
                    "hours_saved":       float(window["hours_saved"]),
                    "activity_events":   int(window["activity_events"]),
                    "conversation_hours": (
                        float(window["conversation_seconds"]) / 3600.0
                    ),
                    "user_words":      int(window["user_words"]),
                    "jarvis_words":    int(window["jarvis_words"]),
                    "session_count":   int(window["session_count"]),
                    "voice_first_try_rate": (
                        float(window["avg_first_try"])
                        if window["avg_first_try"] is not None else None
                    ),
                    "unique_tools": len(tools_recent),
                },
                "streak_days": streak_days,
                "longest_streak": longest_streak,
            }

    def heatmap(self, *, days: int = 365) -> dict[str, Any]:
        """Per-day activity for the last ``days`` days.

        Retrieves GitHub-style contribution-grid data. Each cell contains
        only the ``tasks_completed`` total — deliberately **not** a streak
        marker (plan §0: no breakable streaks).
        """
        with self._lock:
            conn = self._ensure_conn()
            end = _today()
            start = end - timedelta(days=days - 1)
            rows = conn.execute(
                "SELECT date, tasks_completed, tasks_failed, active_events_count, "
                "conversation_seconds_estimate, user_words_count, jarvis_words_count "
                "FROM daily_stats WHERE date >= ? ORDER BY date",
                (start.isoformat(),),
            ).fetchall()
            index = {
                row["date"]: (
                    int(row["tasks_completed"]),
                    int(row["tasks_failed"]),
                    int(row["active_events_count"]),
                    float(row["conversation_seconds_estimate"]) / 3600.0,
                    int(row["user_words_count"]),
                    int(row["jarvis_words_count"]),
                )
                for row in rows
            }
            cells = []
            cursor = start
            while cursor <= end:
                iso = cursor.isoformat()
                (completed, failed, activity_events, conversation_hours,
                 user_words, jarvis_words) = index.get(
                    iso,
                    (0, 0, 0, 0.0, 0, 0),
                )
                cells.append({
                    "date": iso,
                    "tasks_completed": completed,
                    "tasks_failed": failed,
                    "activity_events": activity_events,
                    "conversation_hours": conversation_hours,
                    "user_words": user_words,
                    "jarvis_words": jarvis_words,
                })
                cursor += timedelta(days=1)
            return {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "days": len(cells),
                "cells": cells,
            }

    def tools(self, *, window_days: int = 90) -> dict[str, Any]:
        """Histogram of tools used in the last ``window_days`` days."""
        with self._lock:
            conn = self._ensure_conn()
            cutoff = (_today() - timedelta(days=window_days)).isoformat()
            rows = conn.execute(
                "SELECT tools_used FROM daily_stats WHERE date >= ?",
                (cutoff,),
            ).fetchall()
            counts: dict[str, int] = {}
            for row in rows:
                try:
                    tools = json.loads(row["tools_used"] or "[]")
                except (TypeError, json.JSONDecodeError):
                    continue
                for name in tools:
                    if not isinstance(name, str):
                        continue
                    counts[name] = counts.get(name, 0) + 1
            histogram = sorted(
                ({"tool": k, "days_used": v} for k, v in counts.items()),
                key=lambda d: (-d["days_used"], d["tool"]),  # type: ignore[operator]
            )
            return {
                "window_days": window_days,
                "total_unique": len(histogram),
                "histogram": histogram,
            }

    def categories(self, *, window_days: int | None = None) -> dict[str, Any]:
        """Usage broken down by the six task categories.

        Answers "what did you use Jarvis for". Sums the per-day
        ``category_counts`` JSON across history (or the last ``window_days``).
        All six keys are always returned in their canonical order, including
        zero-count categories, so the UI can render a stable, honest bar list.
        """
        with self._lock:
            conn = self._ensure_conn()
            if window_days is None:
                rows = conn.execute(
                    "SELECT category_counts FROM daily_stats"
                ).fetchall()
            else:
                cutoff = (_today() - timedelta(days=window_days)).isoformat()
                rows = conn.execute(
                    "SELECT category_counts FROM daily_stats WHERE date >= ?",
                    (cutoff,),
                ).fetchall()

            totals: dict[str, int] = dict.fromkeys(BOARD_CATEGORY_KEYS, 0)
            for row in rows:
                try:
                    counts = json.loads(row["category_counts"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(counts, dict):
                    continue
                for key, value in counts.items():
                    if key in totals and isinstance(value, (int, float)):
                        totals[key] += int(value)

            categories = [
                {"category": key, "count": totals[key]}
                for key in BOARD_CATEGORY_KEYS
            ]
            return {
                "window_days": window_days,
                "total": sum(totals.values()),
                "categories": categories,
            }

    def records(self) -> dict[str, Any]:
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute(
                "SELECT metric, value, achieved_on, context FROM personal_records "
                "ORDER BY metric"
            ).fetchall()
            records = []
            for row in rows:
                try:
                    context = json.loads(row["context"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    context = {}
                records.append({
                    "metric": row["metric"],
                    "value": float(row["value"]),
                    "achieved_on": row["achieved_on"],
                    "context": context,
                })
            return {"records": records}

    def days_observed(self) -> int:
        """Days since the first day with activity (active_events_count > 0).

        Passed to the prompt by the BioGenerator as ``days_observed`` (a young
        install gets the shorter cold-start bio). Returns 0 for an empty DB.
        """
        with self._lock:
            conn = self._ensure_conn()
            row = conn.execute(
                "SELECT MIN(date) AS first_active FROM daily_stats "
                "WHERE active_events_count > 0"
            ).fetchone()
            first = row["first_active"] if row is not None else None
            if not first:
                return 0
            try:
                first_date = datetime.fromisoformat(first).date()
            except ValueError:
                return 0
            delta = (_today() - first_date).days
            return max(0, int(delta))


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def _today() -> _date:
    return datetime.now().astimezone().date()


def _calc_streak(conn: sqlite3.Connection) -> int:
    """Running count of consecutive days up to today with ``active_events_count > 0``.

    *Not* a streak in the Snapchat sense — no push notification, no UI nag,
    no "You lost your streak!" pop-up. Plan §0 forbids breakable streaks.
    This number is rendered in the UI only as an info badge ("5-day series").

    A quiet *today* gets grace: before the first interaction of the day the
    run ending yesterday is shown instead of a demoralising (and wrong) 0.
    The streak only reads 0 once yesterday was quiet too.
    """

    def _active(day: _date) -> bool:
        row = conn.execute(
            "SELECT active_events_count FROM daily_stats WHERE date = ?",
            (day.isoformat(),),
        ).fetchone()
        return row is not None and int(row["active_events_count"]) > 0

    cursor = _today()
    if not _active(cursor):
        cursor -= timedelta(days=1)
    streak = 0
    while _active(cursor):
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def _calc_longest_streak(conn: sqlite3.Connection) -> int:
    """Longest run of consecutive days with ``active_events_count > 0``.

    Unlike ``_calc_streak`` (which counts back from today and resets on a skip),
    this scans the whole history for the best run ever — a classic "longest
    streak" indicator. Pure read, no UI nag.
    """
    rows = conn.execute(
        "SELECT date FROM daily_stats WHERE active_events_count > 0 ORDER BY date"
    ).fetchall()
    longest = 0
    run = 0
    prev: _date | None = None
    for row in rows:
        try:
            current = datetime.fromisoformat(row["date"]).date()
        except (ValueError, TypeError):
            continue
        if prev is not None and (current - prev).days == 1:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
        prev = current
    return longest


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Bring an existing board DB up to the current ``daily_stats`` shape.

    Delegates to the single migration list in ``aggregator`` so the reader and
    writer never drift apart.
    """
    _ensure_daily_stats_columns(conn)
