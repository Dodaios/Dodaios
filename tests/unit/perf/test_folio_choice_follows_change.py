"""What Folio's choice of the next run costs follows the rules it decides by, not the history.

20,000 settled runs in one kind of work, 2,000 in another and 2,000 decided proposals, each
with the data a real run keeps: the choice (``Folio._next``: the waiting proposals, the
level, the rests and, of each kind of work among them, its counts and newest runs, all read
from ``folio.db``) and the page's kinds of work hold the store's lock for a few milliseconds
at most, over the indexes they read by: a kind of work's runs are counted over one that
holds what each run's end is counted by (ADR-0049). Checked by the statements they run, which
is deterministic, and by generous clocks.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace, TracebackType
from typing import Any

from dodaios.folio import record
from dodaios.folio.context import Deps
from dodaios.folio.loop import Folio
from dodaios.folio.store import FolioStore, Proposal, corrected, nudges, scope

RUNS = 20_000
#: What one settled run keeps, about 1.5 KB: its branch, checks, summary and critic.
DATA = {
    "branch": "folio/" + "x" * 40,
    "worktree": "/work/" + "y" * 80,
    "summary": "z" * 700,
    "critic": {"verdict": "ok", "why": "w" * 400},
    "tests": ["pytest -q tests/unit/x.py"] * 4,
}
#: The choice or the page holds the lock no longer than this at a time ...
HELD_MS = 25.0
#: ... and takes no longer than this in all.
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


def _history(path: Path) -> tuple[FolioStore, int]:
    """A ``folio.db`` with :data:`RUNS` settled fixes, 2,000 settled tests, 2,000 decided
    proposals and four waiting ones; when its newest run ended."""
    store = FolioStore(path)
    store.sync_project(
        "p", folder="/p", name="p", repo="", active=True, activity={}, blocked="", has_tests=True
    )
    store.set_project("p", choice="on", mode=2)
    made = Proposal(id="", project="p", source="scout", kind="fix", title="t", prompt="p")
    kinds = {
        "fix": store.add_proposal(made),
        "test": store.add_proposal(
            Proposal(id="", project="p", source="scout", kind="test", title="u", prompt="p")
        ),
    }
    conn, lock = store.database()
    rows = []
    for n in range(RUNS + 2_000):
        kind = "fix" if n < RUNS else "test"
        work = kinds[kind]
        assert work is not None
        state = ("merged", "merged", "failed", "closed", "declined")[n % 5]
        data = {**DATA, "corrected": n % 7 == 0, "nudges": n % 3}
        cell = scope("scout", kind, 1)
        ended = (int(corrected(data)), nudges(data))
        rows.append((f"r{n:05d}", work.id, state, json.dumps(data), n, n + 5, cell, *ended))
    with lock, conn:
        conn.executemany(
            "INSERT INTO runs (id, proposal, project, state, data, started_ms, updated_ms, cell,"
            " level, corrected, nudges) VALUES (?, ?, 'p', ?, ?, ?, ?, ?, 1, ?, ?)",
            rows,
        )
        conn.executemany(
            "INSERT INTO proposals (id, project, source, kind, title, prompt, state, dedupe,"
            " created_ms, updated_ms) VALUES (?, 'p', 'idea', 'feature', 't', 'p', ?, ?, ?, ?)",
            [
                (f"d{n:04d}", ("discarded", "merged")[n % 2], f"d{n:04d}", n, RUNS + n)
                for n in range(2_000)
            ],
        )
    for kind in ("fix", "fix", "test", "chore"):
        store.add_proposal(
            Proposal(id="", project="p", source="scout", kind=kind, title=kind, prompt="p")
        )
    return store, RUNS + 2_005


def _folio(store: FolioStore) -> Folio:
    deps = Deps(
        store=store,
        config=lambda: SimpleNamespace(ui=SimpleNamespace(language="en")),
        thread=None,
        host=lambda: None,
        seat=None,  # type: ignore[arg-type]
        brief=None,  # type: ignore[arg-type]
        assess=None,  # type: ignore[arg-type]
        review=None,  # type: ignore[arg-type]
    )
    return Folio(deps, library_projects=list, library_threads=lambda project: [])


def _timed(work: Any) -> tuple[float, Any]:
    began = time.perf_counter()
    found = work()
    return (time.perf_counter() - began) * 1000, found


def test_the_choice_and_the_page_read_what_their_rules_read_not_the_history(
    tmp_path: Path,
) -> None:
    store, newest = _history(tmp_path / "folio.db")
    folio = _folio(store)
    lock = _TimedLock()
    store._lock = lock  # type: ignore[assignment]
    conn, _ = store.database()
    asked: list[str] = []
    conn.set_trace_callback(asked.append)
    chose, chosen = _timed(folio._next)
    conn.set_trace_callback(None)
    assert chosen is not None and chosen.proposal.kind in ("fix", "test", "chore")
    held = max(lock.held)

    plans = [
        " ".join(str(r[3]) for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}")) for sql in asked
    ]
    read = list(zip(plans, asked, strict=True))
    cells = [plan for plan, sql in read if "cell IN" in sql and "GROUP BY" in sql]
    newest_runs = [plan for plan, sql in read if "cell IN" in sql and "ORDER BY" in sql]
    assert cells and all("USING COVERING INDEX runs_ends" in plan for plan in cells), cells
    assert newest_runs and all(
        "USING INDEX runs_cell" in plan and "TEMP B-TREE" not in plan for plan in newest_runs
    ), newest_runs
    scans = [sql for plan, sql in read if re.search(r"\bSCAN (runs|proposals)\b", plan)]
    # Only the lot's seed (#2346) counts every run Folio opened: one count over an index.
    assert scans == ["SELECT COUNT(*) FROM runs WHERE started_ms >= 0"], scans

    lock.held.clear()
    project = store.project("p")
    assert project is not None
    paged, page = _timed(lambda: folio._learned(project, newest))
    fixes = {(c["kind"], c["settled"]) for c in page["record"]["cells"]}
    assert fixes == {("fix", RUNS), ("test", 2_000)}, "every run counted"
    assert chose < TOOK_MS and paged < TOOK_MS, (chose, paged)
    assert held < HELD_MS and max(lock.held) < HELD_MS, (held, max(lock.held))
    assert len(record.cells(store, "p", {("scout", "fix", 1)})[("scout", "fix", 1)].outcomes) == 10
