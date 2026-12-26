"""Local, numeric history of work actually observed by Canopy.

One completed lead turn or delegate counts once. Checks are successful test
receipts; failures are separate. Files are the sum of each agent-turn's
highest observed distinct-file count. An edit to the same file in another
turn counts again. Bounded feed windows can omit work between observations.

Daily changes are credited to the row's local update day, falling back to
the observation day if the timestamp is absent or invalid. Days count local
dates with observed work or an open station. Visits count History instances
that receive a first sample. Even an empty guest opening adds a visit and
a day, never a fictional task. Series ends today, with the oldest day first.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import stat
import threading
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
_APP_ID = 0x434E5948
_PENDING_LIMIT = 4096
_ZERO = (0, 0, 0, 0)
Counts = tuple[int, int, int, int]
Batch = dict[tuple[bytes, int], Counts]


def _day() -> int:
    return date.today().toordinal()


def _event_day(value: Any, today: int) -> int:
    if type(value) is int and 0 < value < 253402300800000:
        try:
            return min(today, date.fromtimestamp(value / 1000).toordinal())
        except (OverflowError, OSError, ValueError):
            return today  # Some platforms cannot represent the earliest local dates.
    return today


def _count(value: Any) -> int:
    return value if type(value) is int and 0 <= value <= 1_000_000 else 0


def _union(a: Counts, b: Counts) -> Counts:
    return max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _events(snapshot: Any, today: int) -> Batch:
    events: Batch = {}
    if not isinstance(snapshot, dict) or snapshot.get("online") is False:
        return events
    rows = snapshot.get("agents")
    if not isinstance(rows, (tuple, list)):
        return events
    for row in rows[:38]:
        if not isinstance(row, dict):
            continue
        receipt = row.get("receipt")
        if not isinstance(receipt, str) or not receipt or len(receipt) > 128:
            continue
        values = (
            int(row.get("state") == "done"),
            _count(row.get("checks_passed")),
            _count(row.get("checks_failed")),
            _count(row.get("files")),
        )
        if not any(values):
            continue
        # A domain-specific digest keeps even the HUD receipt out of storage.
        digest = hashlib.blake2b(
            receipt.encode("utf-8", "surrogatepass"),
            digest_size=16,
            person=b"CanopyHistory",
        ).digest()
        key = digest, _event_day(row.get("updated_ms"), today)
        events[key] = _union(events.get(key, _ZERO), values)
    return events


def _local_file(path: Path) -> None:
    if str(path).startswith(("\\\\", "//")):
        raise OSError("History requires a local file")
    for candidate in (path.parent, path):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue  # First visit, before creating the archive.
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise OSError("Linked history path")
        if candidate == path and (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1):
            raise OSError("History requires an independent regular file")


def _schema(db: sqlite3.Connection) -> None:
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if app_id == _APP_ID and version == 1:
        return
    if (
        app_id
        or version
        or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    ):
        raise sqlite3.DatabaseError("Unrecognized history format")
    db.execute(
        """CREATE TABLE work (
        receipt BLOB PRIMARY KEY CHECK(length(receipt)=16),
        completed INTEGER NOT NULL, checks INTEGER NOT NULL,
        failed INTEGER NOT NULL, files INTEGER NOT NULL
        ) WITHOUT ROWID"""
    )
    db.execute(
        """CREATE TABLE days (
        day INTEGER PRIMARY KEY, visits INTEGER NOT NULL DEFAULT 0,
        completed INTEGER NOT NULL DEFAULT 0, checks INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0, files INTEGER NOT NULL DEFAULT 0
        )"""
    )
    db.execute(f"PRAGMA application_id={_APP_ID}")
    db.execute("PRAGMA user_version=1")


def _transaction(
    db: sqlite3.Connection,
    today: int,
    pending: Batch,
    opened: set[int],
    visit: int | None,
) -> dict[str, Any]:
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA temp_store=MEMORY")
    # Serialize the comparison and day increments across station instances.
    db.execute("BEGIN IMMEDIATE")
    _schema(db)
    for day in opened:
        db.execute("INSERT OR IGNORE INTO days(day) VALUES(?)", (day,))
    if visit is not None:
        db.execute("UPDATE days SET visits=visits+1 WHERE day=?", (visit,))
    for (receipt, day), values in pending.items():
        old = (
            db.execute(
                "SELECT completed,checks,failed,files FROM work WHERE receipt=?",
                (receipt,),
            ).fetchone()
            or _ZERO
        )
        high = _union(old, values)
        if high == old:
            continue
        delta = tuple(n - previous for n, previous in zip(high, old))
        db.execute(
            """INSERT INTO work VALUES(?,?,?,?,?)
               ON CONFLICT(receipt) DO UPDATE SET completed=excluded.completed,
               checks=excluded.checks, failed=excluded.failed, files=excluded.files""",
            (receipt, *high),
        )
        db.execute(
            """INSERT INTO days(day,completed,checks,failed,files) VALUES(?,?,?,?,?)
               ON CONFLICT(day) DO UPDATE SET completed=completed+excluded.completed,
               checks=checks+excluded.checks, failed=failed+excluded.failed, files=files+excluded.files""",
            (day, *delta),
        )
    totals = db.execute(
        "SELECT count(*),sum(visits),sum(completed),sum(checks),sum(failed),sum(files) FROM days"
    ).fetchone()
    if any(type(n) is not int or n < 0 for n in totals):
        raise sqlite3.DatabaseError("Invalid history totals")
    series = [0] * 7
    for day, completed in db.execute(
        "SELECT day,completed FROM days WHERE day BETWEEN ? AND ?", (today - 6, today)
    ):
        if type(day) is not int or type(completed) is not int or completed < 0:
            raise sqlite3.DatabaseError("Invalid history day")
        series[day - today + 6] = completed
    db.commit()
    return {
        "days": totals[0],
        "visits": totals[1],
        "completed": totals[2],
        "checks": totals[3],
        "failed": totals[4],
        "files": totals[5],
        "today": series[-1],
        "series": series,
        "guest": not any(totals[2:]),
    }


class History:
    """Synchronous station-owned archive. Call sample() from a worker.

    A lock or damaged archive never resets history or blocks observation.
    While unavailable, return the last committed totals (or the current
    guest session's observations) with saved=False. Retry the bounded batch
    on a later call. A full pending queue is explicitly flagged as partial.
    """

    def __init__(self, base: Path):
        self._file = Path(base) / "History.sqlite"
        self._lock = threading.Lock()
        self._pending: Batch = {}
        self._opened: set[int] = set()
        self._visit: int | None = None
        self._last: dict[str, Any] | None = None
        self._last_day = 0
        self._partial = False
        self._unavailable = False

    def _apply(self, path: Path | str, today: int) -> dict[str, Any]:
        with closing(sqlite3.connect(path, isolation_level=None, timeout=0.04)) as db:
            return _transaction(db, today, self._pending, self._opened, self._visit)

    def _fallback(self, today: int) -> dict[str, Any]:
        if self._last is not None:
            shift = min(max(today - self._last_day, 0), 7)
            series = self._last["series"][shift:] + [0] * shift
            return {**self._last, "series": series, "today": series[-1]}
        try:
            return self._apply(":memory:", today)
        except (sqlite3.Error, OverflowError, TypeError, ValueError):
            # Even the in-memory SQLite engine may be unavailable.
            return {
                "days": 1,
                "visits": 1,
                "completed": 0,
                "checks": 0,
                "failed": 0,
                "files": 0,
                "today": 0,
                "series": [0] * 7,
                "guest": True,
            }

    def sample(self, snapshot: dict) -> dict[str, Any]:
        with self._lock:
            today = _day()
            self._opened.add(today)
            if self._last is None and self._visit is None:
                self._visit = today
            for key, counts in _events(snapshot, today).items():
                if key not in self._pending and len(self._pending) >= _PENDING_LIMIT:
                    self._partial = True
                    continue
                self._pending[key] = _union(self._pending.get(key, _ZERO), counts)
            try:
                _local_file(self._file)
                self._file.parent.mkdir(parents=True, exist_ok=True)
                result = self._apply(self._file, today)
            except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
                if not self._unavailable:
                    log.warning(
                        "History is unavailable. Keeping pending counters in memory."
                    )
                self._unavailable = True
                result = self._fallback(today)
            else:
                self._last = result
                self._last_day = today
                self._visit = None
                self._opened.clear()
                self._pending.clear()
                self._unavailable = False
            return {
                **result,
                "series": result["series"].copy(),
                "saved": not self._unavailable,
                "partial": self._partial,
            }
