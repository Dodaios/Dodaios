"""What Folio judges its lessons by costs the lessons and cells it reads, not the history.

20,000 settled runs, each with the data a real run keeps, and 2,000 lessons: the review
Folio runs on every pass, the lessons ``GET /api/folio`` carries, a run's end and a new
lesson read the counts kept as runs end (``lesson_worth.py``), never a run's own row but
for those still under way, and hold the store's lock for a few milliseconds at most
(ADR-0049). Checked by the statements they run, which is deterministic, and by generous
clocks. Once after such a file is opened, every lesson takes the looks its runs allow, each
written on its own.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType

from dodaios.folio import lesson_worth
from dodaios.folio.store import FolioStore, Proposal

RUNS = 20_000
LESSONS = 2_000
CELLS = [f"{source}/{kind}/1" for source in ("issue", "scout", "idea") for kind in ("fix", "test")]
#: What one settled run keeps, about 1.5 KB: its branch, checks, summary and critic.
DATA = {
    "branch": "folio/" + "x" * 40,
    "worktree": "/work/" + "y" * 80,
    "summary": "z" * 700,
    "critic": {"verdict": "ok", "why": "w" * 400},
    "tests": ["pytest -q tests/unit/x.py"] * 4,
}
#: A review, a page, a run's end or a lesson holds the lock no longer than this.
HELD_MS = 25.0
#: And takes no longer than this in all.
TOOK_MS = 150.0


class _TimedLock:
    """The store's lock, noting how long each outermost hold lasted."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._depth = 0
        self._since = 0.0
        self.held: list[float] = []

    def __enter__(self) -> None:
        self._lock.acquire()
        self._depth += 1
        if self._depth == 1:
            self._since = time.perf_counter()

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._depth -= 1
        if self._depth == 0:
            self.held.append((time.perf_counter() - self._since) * 1000)
        self._lock.release()


def _history(path: Path) -> FolioStore:
    """A ``folio.db`` with :data:`RUNS` settled runs and :data:`LESSONS` lessons, written as an
    earlier version left it, so opening it counts them once."""
    store = FolioStore(path)
    proposal = store.add_proposal(
        Proposal(id="", project="p", source="issue", kind="fix", title="t", prompt="p")
    )
    assert proposal is not None
    store.close()
    rng = random.Random(2350)  # noqa: S311 - a fixed history, not a secret
    db = sqlite3.connect(path)
    db.executemany(
        "INSERT INTO lessons (project, run, ts_ms, text, cell, shown_in)"
        " VALUES ('p', '', ?, ?, ?, ?)",
        [
            (n * 10, f"Note {n}: the tokenizer", "" if n % 20 == 0 else CELLS[n % 6], "[]")
            for n in range(LESSONS)
        ],
    )
    rows = []
    for n in range(RUNS):
        held = rng.sample(range(1, 200), 2) if n % 2 else []
        data = {**DATA, "corrected": rng.random() < 0.1}
        if n % 10:  # one run in ten from before Folio wrote down what its prompts held
            data["lessons"] = held
        state = rng.choice(["merged", "merged", "failed", "closed", "declined"])
        rows.append((f"r{n}", proposal.id, state, json.dumps(data), n, n + 5, CELLS[n % 6]))
    db.executemany(
        "INSERT INTO runs (id, proposal, project, state, data, started_ms, updated_ms, cell)"
        " VALUES (?, ?, 'p', ?, ?, ?, ?, ?)",
        rows,
    )
    for table in ("cell_ends", "lesson_ends", "lesson_runs", "run_ends"):
        db.execute(f"DROP TABLE {table}")
    db.execute("DELETE FROM meta WHERE key LIKE 'lessons_counted%'")
    db.commit()
    db.close()
    return FolioStore(path)


def _timed(work: Callable[[], object]) -> float:
    began = time.perf_counter()
    work()
    return (time.perf_counter() - began) * 1000


def test_the_lessons_are_judged_and_shown_at_the_cost_of_the_lessons_not_the_history(
    tmp_path: Path,
) -> None:
    store = _history(tmp_path / "folio.db")
    lock = _TimedLock()
    store._lock = lock  # type: ignore[assignment]
    asked: list[str] = []
    store._conn.set_trace_callback(asked.append)
    # The pass after such a file was counted: every lesson in 8 prompts takes the looks its
    # runs allow at once, each written on its own, so the lock is never held for long.
    due = store.lesson_rows("p", limit=None, state="active", due=lesson_worth.MIN_RUNS)
    assert len(due) > 150
    burst = _timed(lambda: lesson_worth.review(store, "p", 1))
    # From then on: a pass with no look due, and one with a look due.
    idle = _timed(lambda: lesson_worth.review(store, "p", 2))
    proposal = store.proposals(project="p")[0]
    store.add_lesson("p", "Parser rewrite: start from scratch", cell=CELLS[0])
    fresh = store.lesson_rows("p", limit=1)[0]
    for _ in range(lesson_worth.MIN_RUNS):
        run = store.open_run(proposal, 2)
        store.offered(run, [fresh.id])
        store.save_run(run, state="failed")
    asked.clear()
    one = _timed(lambda: lesson_worth.review(store, "p", 3))
    listed = store.lesson_rows(limit=lesson_worth.LISTED, archived=lesson_worth.ARCHIVED_LISTED)
    paged = _timed(lambda: lesson_worth.page(store, listed))
    store._conn.set_trace_callback(None)

    assert store.lesson_rows("p", limit=1)[0].worth["look"] == 1
    assert sum(not lesson.cell for lesson in listed) > 0, "a lesson of the whole project is listed"
    # Neither reads a run that ended: what they count is kept as runs end.
    from_runs = [query for query in asked if re.search(r"\bruns\b", query)]
    assert asked and all("state IN" in query for query in from_runs), from_runs[:3]
    assert idle < TOOK_MS and one < TOOK_MS and paged < TOOK_MS, (idle, one, paged)
    assert burst < 20 * TOOK_MS, burst
    # Every hold of the store's lock: the looks, the page, the runs that ended, the lesson.
    store.add_lesson("p", "Parser rewrite: the tokenizer", run=run.id)
    bare = store.open_run(proposal, 2)
    store.save_run(bare, state="failed")
    # A run's end reads the lessons it counts for by index, never the whole table: one with a
    # record of its prompt, and an earlier version's (``r10`` kept none), ending anew.
    ended: list[str] = []
    store._conn.set_trace_callback(ended.append)
    held = store.open_run(proposal, 2)
    store.offered(held, [fresh.id])
    store.save_run(held, state="merged")
    earlier = store.run("r10")
    assert earlier is not None and not earlier.keeps_record and "lessons" not in earlier.data
    as_built = earlier.state == "merged" and not earlier.data.get("corrected")
    store.save_run(earlier, state="failed" if as_built else "merged", corrected=False)
    store._conn.set_trace_callback(None)
    plans = [
        (sql, row[3])
        for sql in ended
        if re.search(r"\bFROM lessons\b", sql)
        for row in store._conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    ]
    assert plans and not [plan for plan in plans if plan[1].startswith("SCAN lessons")], plans
    assert max(lock.held) < HELD_MS, max(lock.held)
    store.close()
