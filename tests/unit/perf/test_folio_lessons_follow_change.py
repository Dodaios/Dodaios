"""What Folio judges its lessons by costs the lessons and cells it reads, not the history.

2,000 and 20,000 settled runs, each with the data a real run keeps, and the same 2,000
lessons: the review Folio runs on every pass, the lessons ``GET /api/folio`` carries, a
run's end and a new lesson read the counts kept as runs end (``lesson_worth.py``), never a
run's own row but for those still under way (ADR-0049). Checked deterministically: by the
statements they run and their query plans, and by the steps SQLite takes for each, the same
at ten times the history. The clocks are generous, a margin over the slowest CI runner
seen. Once after such a file is opened, every lesson takes the looks its runs allow, each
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
from dataclasses import dataclass, field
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
#: A review, a page, a run's end or a lesson holds the lock no longer than this. Holds take
#: up to 13 ms here and were seen at 37 ms on a CI runner: what scales is checked by steps.
HELD_MS = 120.0
#: And takes no longer than this in all.
TOOK_MS = 150.0
#: The pass that takes every look a file from before owes: 1.5 s here, 4.4 s seen on CI.
BURST_MS = 15_000.0
#: What SQLite steps through for one piece of work, at ten times the history, is at most this
#: many times what it is at the smaller one: a read that grew with the history would be ten.
STEPS_GROW = 1.5
#: SQLite calls the step counter once every this many of its virtual machine's steps.
STEP = 100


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


def _history(path: Path, runs: int = RUNS) -> FolioStore:
    """A ``folio.db`` with ``runs`` settled runs and :data:`LESSONS` lessons, written as an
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
    for n in range(runs):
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


@dataclass
class _Costs:
    """What each piece of work cost on one history: SQLite's steps (in :data:`STEP`), the
    milliseconds it took, the statements it ran, and every hold of the store's lock."""

    steps: dict[str, int] = field(default_factory=dict)
    took: dict[str, float] = field(default_factory=dict)
    asked: dict[str, list[str]] = field(default_factory=dict)
    held: list[float] = field(default_factory=list)


def _measured(path: Path, runs: int) -> tuple[FolioStore, _Costs]:
    """The review, the page, two runs' ends and a lesson on a history of ``runs`` runs, after
    the one pass that takes every look the file owes (``burst``), each with its cost."""
    store = _history(path, runs)
    lock = _TimedLock()
    store._lock = lock  # type: ignore[assignment]
    costs = _Costs(held=lock.held)
    counted = [0]

    def step() -> int:
        counted[0] += 1
        return 0

    def cost(name: str, work: Callable[[], object], *, stepped: bool = True) -> None:
        asked: list[str] = []
        counted[0] = 0
        store._conn.set_trace_callback(asked.append)
        store._conn.set_progress_handler(step if stepped else None, STEP)
        costs.took[name] = _timed(work)
        store._conn.set_progress_handler(None, STEP)
        store._conn.set_trace_callback(None)
        costs.steps[name], costs.asked[name] = counted[0], asked

    due = store.lesson_rows("p", limit=None, state="active", due=lesson_worth.MIN_RUNS)
    assert len(due) > 150
    # Not stepped: it takes what the file owes, so it grows with the history by design, and a
    # step counter called every hundred steps would time itself, not the pass.
    cost("burst", lambda: lesson_worth.review(store, "p", 1), stepped=False)
    cost("idle", lambda: lesson_worth.review(store, "p", 2))
    proposal = store.proposals(project="p")[0]
    store.add_lesson("p", "Parser rewrite: start from scratch", cell=CELLS[0])
    fresh = store.lesson_rows("p", limit=1)[0]
    for _ in range(lesson_worth.MIN_RUNS):
        run = store.open_run(proposal, 2)
        store.offered(run, [fresh.id])
        store.save_run(run, state="failed")
    cost("one look", lambda: lesson_worth.review(store, "p", 3))
    listed = store.lesson_rows(limit=lesson_worth.LISTED, archived=lesson_worth.ARCHIVED_LISTED)
    assert sum(not lesson.cell for lesson in listed) > 0, "a lesson of the whole project is listed"
    cost("page", lambda: lesson_worth.page(store, listed))
    cost("lesson", lambda: store.add_lesson("p", "Parser rewrite: the tokenizer", run=run.id))
    # A run's end reads the lessons it counts for by index, never the whole table: one with a
    # record of its prompt, and an earlier version's (``r10`` kept none), ending anew.
    held = store.open_run(proposal, 2)
    store.offered(held, [fresh.id])
    cost("run end", lambda: store.save_run(held, state="merged"))
    earlier = store.run("r10")
    assert earlier is not None and not earlier.keeps_record and "lessons" not in earlier.data
    as_built = earlier.state == "merged" and not earlier.data.get("corrected")
    again = {"state": "failed" if as_built else "merged", "corrected": False}
    cost("earlier run end", lambda: store.save_run(earlier, **again))
    return store, costs


def test_the_lessons_are_judged_and_shown_at_the_cost_of_the_lessons_not_the_history(
    tmp_path: Path,
) -> None:
    _, small = _measured(tmp_path / "small.db", RUNS // 10)
    store, large = _measured(tmp_path / "large.db", RUNS)

    assert store.lesson_rows("p", limit=2)[1].worth["look"] == 1
    # What a pass, the page, a lesson and a run's end cost does not grow with the history.
    grew = {
        name: (small.steps[name], large.steps[name])
        for name in large.steps
        if name != "burst" and large.steps[name] > STEPS_GROW * small.steps[name] + 10
    }
    assert grew == {}, grew
    # None of them reads a run that ended: what they count is kept as runs end.
    from_runs = [
        query
        for name in ("idle", "one look", "page")
        for query in large.asked[name]
        if re.search(r"\bruns\b", query)
    ]
    assert all("state IN" in query for query in from_runs), from_runs[:3]
    ended = large.asked["run end"] + large.asked["earlier run end"]
    plans = [
        (sql, row[3])
        for sql in ended
        if re.search(r"\bFROM lessons\b", sql)
        for row in store._conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    ]
    assert plans and not [plan for plan in plans if plan[1].startswith("SCAN lessons")], plans
    # And the clocks, with room for a slow runner.
    took = {name: ms for name, ms in large.took.items() if name != "burst" and ms >= TOOK_MS}
    assert took == {}, took
    assert large.took["burst"] < BURST_MS, large.took["burst"]
    assert max(large.held) < HELD_MS, max(large.held)
    store.close()
