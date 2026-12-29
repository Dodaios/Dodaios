"""Folio's lessons: their scope, their use count and the place they earn (#2350).

``dodaios/folio/lesson_worth.py`` and the lessons of ``dodaios/folio/store.py``.
The world-scale property (a misleading note loses its place, a good one keeps
it) is a scenario of the simulated world (``test_folio_world_scenarios.py``);
these tests pin each rule on its own. No model, no network.
"""

from __future__ import annotations

import inspect
import itertools
import math
import random
import sqlite3
import sys
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from dodaios.folio import investigate as inv
from dodaios.folio import lesson_worth, record
from dodaios.folio import store as store_mod
from dodaios.folio.lesson_worth import MIN_RUNS, Worth
from dodaios.folio.store import FolioStore, Lesson, Proposal, Run
from dodaios.learning_book import loops
from dodaios.self_change import surfaces
from tests.unit.self_build.code_sandbox import sandbox

from .world import World, make_world

ISSUE_FIX = "issue/fix/1"
SCOUT_FIX = "scout/fix/1"
SCOUT_TEST = "scout/test/1"
ROOT = Path(__file__).resolve().parents[3]


def _store(tmp_path: Path, *, fts: bool = True) -> FolioStore:
    store = FolioStore(tmp_path / "folio.db")
    if not fts:
        store._fts = False  # a SQLite without FTS5 matches by LIKE
    elif not store._fts:
        pytest.skip("this SQLite has no FTS5")
    return store


def _proposal(store: FolioStore, source: str = "issue", kind: str = "fix") -> Proposal:
    added = store.add_proposal(
        Proposal(
            id="",
            project="p",
            source=source,
            kind=kind,
            title=f"{source} {kind} {len(store.proposals(limit=10_000))}",
            prompt="Make the parser handle empty input.",
            level=1,
        )
    )
    assert added is not None
    return added


def _ended(store: FolioStore, proposal: Proposal, *, clean: bool, held: list[int] | None) -> Run:
    """A run of ``proposal`` that merged as built (``clean``) or failed, whose prompts held
    ``held`` (``None``: a run from before Folio wrote that down)."""
    run = store.open_run(proposal, 2)
    data: dict[str, Any] = {} if held is None else {"lessons": held}
    return store.save_run(run, state="merged" if clean else "failed", **data)


def _lesson(store: FolioStore, text: str, *, cell: str = ISSUE_FIX) -> Lesson:
    store.add_lesson("p", text, cell=cell)
    return store.lesson_rows("p", limit=1)[0]


# ------------------------------------------------------------------ scope


def test_a_lesson_takes_the_cell_of_the_run_it_came_from(tmp_path: Path) -> None:
    store = _store(tmp_path)
    run = store.open_run(_proposal(store, "scout", "test"), 2)
    store.add_lesson("p", "Parser: the tests of the tokenizer failed", run=run.id)
    store.add_lesson("p", "Folio missed its own goal for level 2")
    store.add_lesson("p", "Parser: a run from a run that is gone", run="gone")
    cells = {row["text"][:12]: (row["cell"], row["runs"]) for row in store.lessons("p")}
    assert cells["Parser: the "] == ("scout/test/1", [run.id])
    assert cells["Folio missed"] == ("", []), "no run taught it: it applies to the project"
    assert cells["Parser: a ru"] == ("", ["gone"])


@pytest.mark.parametrize("fts", [True, False])
def test_a_lesson_is_preferred_inside_its_cell(tmp_path: Path, fts: bool) -> None:
    store = _store(tmp_path, fts=fts)
    store.add_lesson("p", "Parser rewrite: the tokenizer tests failed", cell=ISSUE_FIX)
    store.add_lesson("p", "Parser speed: the tokenizer cache was stale", cell=SCOUT_FIX)
    store.add_lesson("p", "Folio missed its goal: tokenizer work kept failing", cell="")
    words = "Speed up the tokenizer"

    # Its own cell's lesson, and nothing from elsewhere while one of its own matches.
    assert store.recall("p", words, cell=ISSUE_FIX) == [
        "Parser rewrite: the tokenizer tests failed"
    ]
    assert store.recall("p", words, cell=SCOUT_FIX) == [
        "Parser speed: the tokenizer cache was stale"
    ]
    # A cell with no lesson of its own that matches is offered the rest of the project.
    assert sorted(store.recall("p", words, cell="idea/fix/1")) == [
        "Folio missed its goal: tokenizer work kept failing",
        "Parser rewrite: the tokenizer tests failed",
        "Parser speed: the tokenizer cache was stale",
    ]
    # A lesson of the project (no cell) is outside every cell.
    assert store.recall("p", "tokenizer work", cell=ISSUE_FIX) == [
        "Parser rewrite: the tokenizer tests failed"
    ]


@pytest.mark.parametrize("fts", [True, False])
def test_an_archived_lesson_is_not_offered(tmp_path: Path, fts: bool) -> None:
    store = _store(tmp_path, fts=fts)
    first = _lesson(store, "Parser rewrite: the tokenizer tests failed")
    _lesson(store, "Parser rewrite: the tokenizer was rewritten from scratch")
    assert store.archive_lesson(first.id, Worth().to_json(), 5)
    assert not store.archive_lesson(first.id, Worth().to_json(), 6), "archived once"
    assert store.recall("p", "tokenizer", cell=ISSUE_FIX) == [
        "Parser rewrite: the tokenizer was rewritten from scratch"
    ]
    # Never deleted: it stays, with when it was archived.
    (kept,) = [row for row in store.lessons("p") if row["id"] == str(first.id)]
    assert kept["state"] == "archived" and kept["archived_ms"] == 5
    assert [row["text"] for row in store.lessons("p", state="active")] == [
        "Parser rewrite: the tokenizer was rewritten from scratch"
    ]


def test_the_lessons_archived_last_are_listed_however_old(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first, second, third = (_lesson(store, f"old note {n}") for n in range(3))
    newest = [_lesson(store, f"new note {n}") for n in range(3)]
    # Archived in another order than written: the third, then the first, the second long ago.
    for lesson, stamp in ((second, 100), (first, 200), (third, 300)):
        assert store.archive_lesson(lesson.id, Worth(1, 9, 6, 9).to_json(), stamp)

    listed = store.lessons("p", limit=2, archived=2)
    # The 2 newest, and apart from them the 2 archived last, newest first; never one twice.
    assert [row["id"] for row in listed] == [
        str(newest[2].id),
        str(newest[1].id),
        str(third.id),
        str(first.id),
    ]
    assert {row["state"] for row in listed[2:]} == {"archived"}
    assert listed[2]["worth"]["with"] == {"clean": 1, "of": 9}
    assert [row["id"] for row in store.lessons("p", limit=4, archived=1)] == [
        str(newest[2].id),
        str(newest[1].id),
        str(newest[0].id),
        str(third.id),  # the newest 4 hold it already: listed once
    ]
    # Asked for the active ones only, no archived one is added.
    assert {row["state"] for row in store.lessons("p", state="active", archived=2)} == {"active"}


# ------------------------------------------------------------------ uses


def test_offered_counts_each_prompt_and_the_run_keeps_what_it_held(tmp_path: Path) -> None:
    store = _store(tmp_path)
    one, two = _lesson(store, "first"), _lesson(store, "second")
    run = store.open_run(_proposal(store), 2)
    store.offered(run, [one.id, two.id])
    store.offered(run, [one.id])  # the run's coding thread was opened again
    other = store.open_run(_proposal(store), 2)
    store.offered(other, [])

    uses = {row["text"]: (row["uses"], row["shown_in"]) for row in store.lessons("p")}
    # Each keeps the cell of the run it was shown to, once however many prompts held it.
    assert uses == {"first": (2, [ISSUE_FIX]), "second": (1, [ISSUE_FIX])}
    store.offered(store.open_run(_proposal(store, "scout"), 2), [two.id])
    assert store.lesson_rows("p", limit=1)[0].shown_in == (ISSUE_FIX, SCOUT_FIX)
    assert store.run(run.id).data["lessons"] == sorted([one.id, two.id])  # type: ignore[union-attr]
    # A prompt that held no lesson is written down too: the run counts as one without.
    assert store.run(other.id).data["lessons"] == []  # type: ignore[union-attr]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


async def _project(world: World, tmp_path: Path) -> str:
    """A confirmed project in mode 2 with one proposal, of the cell ``scout/feature/1``."""
    key = world.add(sandbox(tmp_path), threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    await world.folio.set_project(key, mode=2)
    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="feature",
            title="Add a mul function",
            prompt="Add mul(a, b) next to add in calc.py, with a test.",
            dedupe="mul",
        )
    )
    for project in world.store.projects():
        world.store.set_project(project.key, scouted_ms=10**15)  # the scouts stay out of it
    return key


async def _one_run(world: World, tmp_path: Path) -> tuple[str, Lesson]:
    """A confirmed project in mode 2 with one proposal and a lesson of its cell."""
    key = await _project(world, tmp_path)
    world.store.add_lesson(
        key, "Add a mul function: the calc tests were not run", cell="scout/feature/1"
    )
    return key, world.store.lesson_rows(key, limit=1)[0]


def _uses(world: World, key: str, lesson: Lesson) -> int:
    return next(row.uses for row in world.store.lesson_rows(key) if row.id == lesson.id)


async def test_a_use_is_counted_once_the_prompt_was_sent(world: World, tmp_path: Path) -> None:
    key, lesson = await _one_run(world, tmp_path)
    await world.folio.tick()
    await world.finish_runs()

    (run,) = world.store.runs()
    assert lesson.text in world.thread.sent[0]
    assert run.data["lessons"] == [lesson.id]
    assert _uses(world, key, lesson) == 1


async def test_what_earlier_runs_established_is_offered_inside_its_cell_too(
    world: World, tmp_path: Path
) -> None:
    key, warning = await _one_run(world, tmp_path)
    own = "Add a mul function: calc.py keeps its helpers in one place"
    other = "Add a div function: calc.py keeps its helpers sorted"
    world.store.add_lesson(key, own, kind="established", cell="scout/feature/1")
    world.store.add_lesson(key, other, kind="established", cell="issue/fix/1")
    found = {row.text: row.id for row in world.store.lesson_rows(key, kind="established")}
    await world.folio.tick()
    await world.finish_runs()

    (run,) = world.store.runs()
    assert own in world.thread.sent[0]
    assert other not in world.thread.sent[0], "its own cell has one that matches"
    assert run.data["lessons"] == sorted([warning.id, found[own]])
    assert _uses(world, key, warning) == 1


async def test_no_use_is_counted_when_the_prompt_never_reached_the_agent(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, lesson = await _one_run(world, tmp_path)

    async def unreachable(session_id: str, text: str) -> str:
        raise ConnectionError("the coding CLI is not there")

    monkeypatch.setattr(world.thread, "send", unreachable)
    await world.folio.tick()
    await world.finish_runs()

    (run,) = world.store.runs()
    assert "lessons" not in run.data, "the prompt never reached an agent"
    assert _uses(world, key, lesson) == 0


async def test_the_idea_step_is_never_given_an_archived_lesson(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, archived = await _one_run(world, tmp_path)
    world.store.add_lesson(key, "Add a mul function: write the tests last", cell="scout/feature/1")
    assert world.store.archive_lesson(archived.id, Worth(1, 9, 6, 9).to_json(), 77)
    engine = world.folio._research  # noqa: SLF001 - the idea step Folio itself runs
    asked: dict[str, Any] = {}

    async def model(instruction: str, data: Any) -> dict[str, Any]:
        asked[instruction] = data
        return {}  # no question: the step ends without a model or the network

    monkeypatch.setattr(engine, "ask", model)
    project = world.store.project(key)
    assert project is not None
    await engine.discover(project, "rev", [], [])

    # What the model is asked to find a question from: the active lesson, not the archived one.
    context = asked[inv.QUESTION]["context"]
    assert "write the tests last" in context
    assert archived.text not in context
    assert _uses(world, key, archived) == 0, "the idea step counts no use"


# ------------------------------------------------------------------ worth


def _run(
    rid: str,
    *,
    at: int,
    clean: bool,
    held: list[int] | None,
    state: str = "",
    cell: str = ISSUE_FIX,
) -> Run:
    data: dict[str, Any] = {} if held is None else {"lessons": held}
    ended = state or ("merged" if clean else "failed")
    return Run(id=rid, proposal="x", project="p", state=ended, data=data, started_ms=at, cell=cell)


def test_worth_counts_runs_with_it_and_without_it() -> None:
    lesson = Lesson(id=7, project="p", text="t", ts_ms=100, run="origin", cell=ISSUE_FIX)
    runs = [
        _run("origin", at=90, clean=False, held=None),  # the run it came from: left out
        _run("before-1", at=10, clean=True, held=None),  # before it existed: without
        _run("before-2", at=20, clean=False, held=[]),
        _run("with-1", at=110, clean=False, held=[7]),
        _run("with-2", at=120, clean=True, held=[3, 7]),
        _run("not-shown", at=130, clean=True, held=[3]),  # not retrieved: without
        _run("unknown", at=140, clean=True, held=None),  # after it, nothing written: neither
        _run("open", at=150, clean=True, held=[7], state="building"),  # not settled
        _run("held", at=160, clean=True, held=[7], state="stopped"),  # stopped: not an end
    ]
    found = lesson_worth.worth(lesson, runs)
    assert found == Worth(1, 2, 2, 3, cells=((ISSUE_FIX, 1, 2, 2, 3),))
    assert found.to_json() == {
        "verdict": "too_few",
        "with": {"clean": 1, "of": 2},
        "without": {"clean": 2, "of": 3},
        "needed": MIN_RUNS,
        "cells": [
            {"cell": ISSUE_FIX, "with": {"clean": 1, "of": 2}, "without": {"clean": 2, "of": 3}}
        ],
    }
    # A merge the person changed first is not "as built".
    corrected = _run("corrected", at=170, clean=True, held=[7])
    corrected.data["corrected"] = True
    assert lesson_worth.worth(lesson, [corrected]).clean_with == 0


@pytest.mark.parametrize(
    ("counts", "verdict"),
    [
        ((1, MIN_RUNS - 1, 20, 20), "too_few"),  # far worse, but too few runs with it
        ((0, 20, 7, MIN_RUNS - 1), "too_few"),  # too few runs without it
        ((1, MIN_RUNS, 6, MIN_RUNS), "worse"),  # 1 of 8 against 6 of 8
        ((3, MIN_RUNS, 5, MIN_RUNS), "unclear"),  # 3 of 8 against 5 of 8: chance does that
        ((9, 20, 12, 20), "unclear"),
        ((6, MIN_RUNS, 1, MIN_RUNS), "better"),
        ((4, 20, 10, 20), "worse"),
    ],
)
def test_the_verdict(counts: tuple[int, int, int, int], verdict: str) -> None:
    assert Worth(*counts).verdict == verdict


def test_a_verdict_needs_eight_settled_runs_on_each_side() -> None:
    # The stated count in numbers, not through the constant: 7 on either side is too few,
    # however lopsided; 8 on both is enough.
    assert Worth(0, 7, 8, 8).verdict == "too_few"
    assert Worth(0, 8, 7, 7).verdict == "too_few"
    assert Worth(0, 8, 8, 8).verdict == "worse"
    assert Worth(0, 8, 8, 8).to_json()["needed"] == 8


def test_worse_means_rarer_than_once_in_20_by_chance() -> None:
    # 1 of 8 against 5 of 8: by chance about once in 20 (0.0594): not yet.
    assert Worth(1, 8, 5, 8).verdict == "unclear"
    assert lesson_worth._lower_tail(((1, 8, 5, 8),)) == pytest.approx(0.0594, abs=1e-4)
    # 1 of 9 against 6 of 9: about once in 40 (0.0249): worse.
    assert Worth(1, 9, 6, 9).verdict == "worse"
    assert lesson_worth._lower_tail(((1, 9, 6, 9),)) == pytest.approx(0.0249, abs=1e-4)
    # The bar itself, from both sides: 3 of 12 against 8 of 12 (0.04977) is worse;
    # 1 of 15 against 6 of 16 (0.05003) is not.
    assert Worth(3, 12, 8, 12).verdict == "worse"
    assert lesson_worth._lower_tail(((3, 12, 8, 12),)) == pytest.approx(0.04977, abs=1e-5)
    assert Worth(1, 15, 6, 16).verdict == "unclear"
    assert lesson_worth._lower_tail(((1, 15, 6, 16),)) == pytest.approx(0.05003, abs=1e-5)


def _record(
    store: FolioStore, lesson: Lesson, *, with_clean: int, with_runs: int, clean: int, runs: int
) -> None:
    """Settled runs of the lesson's cell after it existed: some whose prompt held it, the
    others whose prompt did not."""
    for n in range(with_runs):
        _ended(store, _proposal(store), clean=n < with_clean, held=[lesson.id])
    for n in range(runs):
        _ended(store, _proposal(store), clean=n < clean, held=[])


def _review(store: FolioStore) -> bool:
    return lesson_worth.review(store, "p", 1234)


def _used(store: FolioStore, lesson: Lesson, times: int) -> None:
    for _ in range(times):
        store.offered(store.open_run(_proposal(store, "idea"), 2), [lesson.id])


def test_a_worse_record_at_the_stated_count_archives_the_lesson(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=1, with_runs=MIN_RUNS, clean=7, runs=MIN_RUNS)
    _used(store, lesson, MIN_RUNS)

    assert _review(store) is True
    (row,) = store.lessons("p")
    assert row["state"] == "archived" and row["archived_ms"] == 1234
    assert row["worth"] == {
        "verdict": "worse",
        "with": {"clean": 1, "of": MIN_RUNS},
        "without": {"clean": 7, "of": MIN_RUNS},
        "needed": MIN_RUNS,
        "cells": [
            {
                "cell": ISSUE_FIX,
                "with": {"clean": 1, "of": MIN_RUNS},
                "without": {"clean": 7, "of": MIN_RUNS},
            }
        ],
    }
    assert _review(store) is False, "an archived lesson is not judged again"


async def test_folios_pass_archives_a_lesson_and_tells_the_page(
    world: World, tmp_path: Path
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    (proposal,) = world.store.proposals(project=key)
    # Its record is worse (1 of 8 with it, 7 of 8 without), but no prompt was counted yet.
    for clean, held in [(n < 1, [lesson.id]) for n in range(8)] + [(n < 7, []) for n in range(8)]:
        run = world.store.open_run(proposal, 2)
        world.store.save_run(run, state="merged" if clean else "failed", lessons=held)
    world.folio.learn()
    assert world.folio.learn() is False, "the rest of the record is up to date"
    assert _uses(world, key, lesson) == 0
    # Eight prompts held it (runs still under way): now it is judged, and archived.
    for _ in range(MIN_RUNS):
        world.store.offered(world.store.open_run(proposal, 2), [lesson.id])

    assert world.folio.learn() is True, "an archived lesson changes the page"
    (row,) = [row for row in world.store.lessons(key) if row["id"] == str(lesson.id)]
    assert row["state"] == "archived"
    assert row["worth"]["with"] == {"clean": 1, "of": 8}
    assert row["worth"]["without"] == {"clean": 7, "of": 8}
    assert world.folio.learn() is False


def test_with_too_few_runs_nothing_is_archived(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    # Every run with it failed, every run without it merged: but one run too few with it.
    _record(store, lesson, with_clean=0, with_runs=MIN_RUNS - 1, clean=20, runs=20)
    _used(store, lesson, MIN_RUNS)
    assert _review(store) is False
    assert store.lessons("p")[0]["state"] == "active"


def test_a_worse_record_within_chance_keeps_the_lesson(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=3, with_runs=MIN_RUNS, clean=5, runs=MIN_RUNS)
    _used(store, lesson, MIN_RUNS)
    assert _review(store) is False
    assert store.lessons("p")[0]["state"] == "active"


def test_only_runs_of_the_lessons_cell_count(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=1, with_runs=MIN_RUNS, clean=0, runs=0)
    # Runs of another kind of work that did not read it merged: they say nothing about it.
    for _ in range(MIN_RUNS):
        _ended(store, _proposal(store, "scout"), clean=True, held=[])
    _used(store, lesson, MIN_RUNS)
    assert _review(store) is False
    assert store.lessons("p")[0]["state"] == "active"


def _ticking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each write a millisecond after the one before: "before the lesson" is exact."""
    ticks = itertools.count(store_mod.now_ms() + 1)
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))


def test_a_lesson_is_judged_in_every_cell_it_was_put_in_front_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _ticking(monkeypatch)
    words = "Speed up the tokenizer"
    # Before the lesson: 20 runs of a cell that has no lesson of its own, all merged as built.
    for _ in range(20):
        _ended(store, _proposal(store, "scout", "test"), clean=True, held=None)
    lesson = _lesson(store, "Parser rewrite: the tokenizer tests failed")  # issue/fix/1
    # No lesson of that cell matches, so its runs are shown the issue cell's: 2 of 20 merge.
    for n in range(20):
        offered = [found.id for found in store.offer("p", words, cell=SCOUT_TEST)]
        assert offered == [lesson.id]
        _shown(store, _proposal(store, "scout", "test"), clean=n < 2, held=offered)
    # A cell it was never put in front of says nothing about it.
    for _ in range(MIN_RUNS):
        _shown(store, _proposal(store, "idea"), clean=False, held=[])

    counts = {"with": {"clean": 2, "of": 20}, "without": {"clean": 20, "of": 20}}
    (row,) = lesson_worth.page(store, store.lessons("p"))
    assert row["cell"] == ISSUE_FIX and row["shown_in"] == [SCOUT_TEST] and row["uses"] == 20
    assert row["worth"]["verdict"] == "worse"
    assert {side: row["worth"][side] for side in counts} == counts
    assert row["worth"]["cells"] == [{"cell": SCOUT_TEST, **counts}]

    assert _review(store) is True
    (archived,) = store.lessons("p")
    assert archived["state"] == "archived"
    assert archived["worth"]["cells"] == [{"cell": SCOUT_TEST, **counts}]
    assert store.offer("p", words, cell=SCOUT_TEST) == [], "no longer offered there"


@pytest.mark.parametrize("past", ["runs", "proposals", "its own runs"])
def test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, past: str
) -> None:
    """A verdict never rests on a capped read: the overview's lists read the newest
    ``record.RUNS_READ`` runs and ``record.PROPOSALS_READ`` proposals, a lesson's counts
    read every settled run of its cells."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    # Before the lesson: 10 runs of its cell, 8 merged as built. After it: 1 of 8.
    for n in range(10):
        _ended(store, _proposal(store), clean=n < 8, held=None)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
    # A newer lesson in as many prompts, of a cell whose runs are still under way.
    newer = _lesson(store, "Docs: the index was stale", cell="idea/docs/1")
    for _ in range(MIN_RUNS):
        store.offered(store.open_run(_proposal(store, "idea", "docs"), 2), [newer.id])
    # Then the project moves on: more runs than the page reads, of another cell or of its
    # own (those did not hold it and merged), or more proposals that never ran (the
    # scouts propose far more than is run).
    if past != "proposals":
        later = _proposal(store, "scout") if past == "runs" else _proposal(store)
        for _ in range(record.RUNS_READ + 1):
            _ended(store, later, clean=True, held=[])
    for n in range(record.PROPOSALS_READ + 1 if past == "proposals" else 0):
        added = store.add_proposal(
            Proposal(
                id="",
                project="p",
                source="scout",
                kind="test",
                title=f"Cover branch {n} of the tokenizer",
                prompt="Add a test.",
                dedupe=f"branch-{n}",
            )
        )
        assert added is not None
    # Read through the newest pages, its runs with it are gone: too few runs to say.
    runs = store.runs(project="p", limit=record.RUNS_READ)
    cells = {
        p.id: store_mod.scope(p.source, p.kind, p.level)
        for p in store.proposals(project="p", limit=record.PROPOSALS_READ)
    }
    capped = [run for run in runs if cells.get(run.proposal) == ISSUE_FIX]
    assert lesson_worth.worth(lesson, capped).verdict == "too_few"

    more = record.RUNS_READ + 1 if past == "its own runs" else 0
    counts = {
        "with": {"clean": 1, "of": MIN_RUNS},
        "without": {"clean": 8 + more, "of": 10 + more},
    }
    shown = {row["id"]: row["worth"] for row in lesson_worth.page(store, store.lessons("p"))}
    assert shown[str(lesson.id)]["verdict"] == "worse"
    assert {side: shown[str(lesson.id)][side] for side in counts} == counts
    assert _review(store) is True
    states = {row["id"]: (row["state"], row["worth"]) for row in store.lessons("p")}
    assert states[str(lesson.id)][0] == "archived"
    assert {side: states[str(lesson.id)][1][side] for side in counts} == counts
    assert states[str(newer.id)][0] == "active", "judged too, and too few runs to say"


def test_the_settled_runs_of_a_cell_are_read_by_an_index(tmp_path: Path) -> None:
    store = _store(tmp_path)
    run = _ended(store, _proposal(store), clean=True, held=[])
    _ended(store, _proposal(store, "scout"), clean=True, held=[])
    store.open_run(_proposal(store), 2)  # under way: not settled
    asked: list[str] = []
    store._conn.set_trace_callback(asked.append)
    found = store.settled_runs("p", sorted(record.SETTLED), cells=[ISSUE_FIX])
    store._conn.set_trace_callback(None)
    assert [r.id for r in found] == [run.id] and found[0].cell == ISSUE_FIX
    (query,) = asked
    plan = " ".join(str(row[3]) for row in store._conn.execute(f"EXPLAIN QUERY PLAN {query}"))
    assert "runs_cell" in plan, plan


def test_a_run_keeps_the_cell_it_was_started_in(tmp_path: Path) -> None:
    store = _store(tmp_path)
    proposal = _proposal(store)  # issue/fix/1
    lesson = _lesson(store, "Parser rewrite: start from scratch", cell=SCOUT_FIX)
    run = store.open_run(proposal, 2)
    # The counter-check of an idea can come back after its run started, with another level.
    store.update_proposal(proposal.id, level=2)
    store.offered(run, [lesson.id])
    store.save_run(run, state="failed")
    store.add_lesson("p", "Parser: the tests of the tokenizer failed", run=run.id)

    # The run, where the lesson was shown and the lesson it taught: all the cell it was
    # started in, the one every lesson rule reads.
    assert store.run(run.id).cell == ISSUE_FIX  # type: ignore[union-attr]
    taught, shown = store.lesson_rows("p", limit=2)
    assert shown.shown_in == (ISSUE_FIX,) and taught.cell == ISSUE_FIX
    assert [r.id for r in store.settled_runs("p", ["failed"], cells=[ISSUE_FIX])] == [run.id]
    (row,) = [r for r in lesson_worth.page(store, store.lessons("p")) if r["id"] == str(shown.id)]
    assert row["worth"]["cells"] == [
        {"cell": ISSUE_FIX, "with": {"clean": 0, "of": 1}, "without": {"clean": 0, "of": 0}}
    ]
    # A run the proposal starts now is of its new cell.
    moved = store.proposal(proposal.id)
    assert moved is not None
    assert store.run(store.open_run(moved, 2).id).cell == "issue/fix/2"  # type: ignore[union-attr]


async def test_a_run_is_offered_the_lessons_of_the_cell_it_was_started_in(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, lesson = await _one_run(world, tmp_path)  # a lesson of scout/feature/1
    other = "Add a mul function: the calc tests of the next level were slow"
    world.store.add_lesson(key, other, cell="scout/feature/2")
    opened = world.store.open_run

    def checked_late(proposal: Proposal, mode: int) -> Run:
        run = opened(proposal, mode)
        world.store.update_proposal(proposal.id, level=2)  # the counter-check came back late
        return run

    monkeypatch.setattr(world.store, "open_run", checked_late)
    await world.folio.tick()
    await world.finish_runs()

    (run,) = world.store.runs()
    assert run.cell == "scout/feature/1"
    assert lesson.text in world.thread.sent[0]
    assert other not in world.thread.sent[0], "the cell it was started in has one that matches"
    shown = {row.text: row.shown_in for row in world.store.lesson_rows(key)}
    assert shown[lesson.text] == ("scout/feature/1",) and shown[other] == ()


@pytest.mark.parametrize("without", [MIN_RUNS, record.RUNS_READ + 1])
def test_runs_that_end_in_the_same_millisecond_are_read_whole_in_one_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, without: int
) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    monkeypatch.setattr(store_mod, "now_ms", lambda: 1_000)  # every run ends in this one
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
    later = _proposal(store)
    for _ in range(without):
        _shown(store, later, clean=True, held=[])

    found = store.settled_runs("p", sorted(record.SETTLED), cells=[ISSUE_FIX])
    assert len(found) == MIN_RUNS + without
    # Ended in the same millisecond, the greater id first: the key SQL and Python share.
    by_key = sorted(found, key=lambda run: (run.updated_ms, run.id), reverse=True)
    assert [run.id for run in found] == [run.id for run in by_key]
    counts = {"with": {"clean": 1, "of": MIN_RUNS}, "without": {"clean": without, "of": without}}
    (row,) = lesson_worth.page(store, store.lessons("p"))
    assert row["worth"]["verdict"] == "worse"
    assert {side: row["worth"][side] for side in counts} == counts
    assert _review(store) is True


def _cell_runs(cell: str, with_clean: int, with_runs: int, clean: int, without: int) -> list[Run]:
    """Settled runs of ``cell``: ``with_runs`` that held lesson 7 (``with_clean`` merged as
    built), ``without`` from before it existed (``clean`` merged as built)."""
    held = [
        _run(f"{cell}-with-{n}", at=200, clean=n < with_clean, held=[7], cell=cell)
        for n in range(with_runs)
    ]
    return held + [
        _run(f"{cell}-before-{n}", at=50, clean=n < clean, held=None, cell=cell)
        for n in range(without)
    ]


def test_a_lesson_is_compared_with_its_absence_inside_each_cell_never_across_them() -> None:
    lesson = Lesson(
        id=7, project="p", text="t", ts_ms=100, run="origin", cell=ISSUE_FIX, shown_in=(SCOUT_TEST,)
    )
    # Shown mostly where runs seldom merge, absent mostly where they usually do: added up,
    # 9 of 38 against 16 of 22 reads worse, yet in neither cell did it do worse.
    found = lesson_worth.worth(
        lesson, _cell_runs(ISSUE_FIX, 6, 8, 16, 20) + _cell_runs(SCOUT_TEST, 3, 30, 0, 2)
    )
    assert (found.clean_with, found.runs_with, found.clean_without, found.runs_without) == (
        9,
        38,
        16,
        22,
    )
    assert Worth(9, 38, 16, 22).verdict == "worse", "what the counts added up would say"
    assert found.verdict == "unclear"
    # And the other way: worse than its absence in both cells, the same share added up.
    found = lesson_worth.worth(
        lesson, _cell_runs(ISSUE_FIX, 30, 40, 10, 10) + _cell_runs(SCOUT_TEST, 0, 10, 20, 40)
    )
    assert (found.clean_with, found.runs_with, found.clean_without, found.runs_without) == (
        30,
        50,
        30,
        50,
    )
    assert Worth(30, 50, 30, 50).verdict == "unclear"
    assert found.verdict == "worse"
    assert [cell["cell"] for cell in found.to_json()["cells"]] == [ISSUE_FIX, SCOUT_TEST]


def _exact_lower_tail(cells: list[tuple[int, int, int, int]]) -> Fraction:
    """The same chance by brute force, in fractions: every way each cell's clean runs could
    fall on its two sides, kept when the runs with the lesson hold as few or fewer."""
    ways = [
        [
            (
                k,
                Fraction(
                    math.comb(x + y, k) * math.comb(n + m - x - y, n - k), math.comb(n + m, n)
                ),
            )
            for k in range(max(0, x + y - m), min(n, x + y) + 1)
        ]
        for x, n, y, m in cells
    ]
    observed = sum(x for x, _, _, _ in cells)
    total = Fraction(0)
    for way in itertools.product(*ways):
        if sum(k for k, _ in way) <= observed:
            total += math.prod((p for _, p in way), start=Fraction(1))
    return total


def test_the_chance_over_several_cells_is_worked_out_exactly() -> None:
    rng = random.Random(2350)  # noqa: S311 - a fixed sample of cases, not a secret
    for _ in range(300):
        cells = []
        for _ in range(rng.randint(1, 3)):
            n, m = rng.randint(0, 8), rng.randint(0, 8)
            cells.append((rng.randint(0, n), n, rng.randint(0, m), m))
        want = float(_exact_lower_tail(cells))
        assert lesson_worth._lower_tail(tuple(cells)) == pytest.approx(want, abs=1e-12), cells
    # Each cell at the least it can hold: the chance is the two cells' chances multiplied.
    both = math.comb(40, 10) / math.comb(50, 10) * math.comb(30, 10) / math.comb(50, 10)
    assert lesson_worth._lower_tail(((30, 40, 10, 10), (0, 10, 20, 40))) == pytest.approx(both)


async def test_get_api_folio_shows_an_archived_lesson_with_its_counts(
    world: World, tmp_path: Path
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    world.store.add_lesson(key, "Add a mul function: write the tests last", cell="scout/feature/1")
    world.store.archive_lesson(lesson.id, Worth(1, 9, 6, 9).to_json(), 77)

    page = await world.folio.overview()
    shown = {row["id"]: row for row in page["lessons"]}
    archived = shown[str(lesson.id)]
    assert archived["state"] == "archived" and archived["archived_ms"] == 77
    assert archived["worth"]["verdict"] == "worse"
    assert archived["worth"]["with"] == {"clean": 1, "of": 9}
    assert archived["worth"]["without"] == {"clean": 6, "of": 9}
    (active,) = [row for row in page["lessons"] if row["state"] == "active"]
    # An active one carries its worth as it stands: too few runs to say yet.
    assert active["worth"] == {
        "verdict": "too_few",
        "with": {"clean": 0, "of": 0},
        "without": {"clean": 0, "of": 0},
        "needed": MIN_RUNS,
        "cells": [],
    }
    assert active["uses"] == 0 and active["cell"] == "scout/feature/1"


async def test_get_api_folio_shows_an_archived_lesson_behind_more_newer_lessons_than_it_lists(
    world: World, tmp_path: Path
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    world.store.archive_lesson(lesson.id, Worth(1, 9, 6, 9).to_json(), 77)
    # A lesson is archived only after many runs with it: by then many newer lessons exist.
    for n in range(lesson_worth.LISTED + 5):
        world.store.add_lesson(key, f"Note {n}: the calc tests were slow", cell="scout/feature/1")

    page = await world.folio.overview()
    shown = {row["id"]: row for row in page["lessons"]}
    archived = shown[str(lesson.id)]
    assert archived["state"] == "archived" and archived["archived_ms"] == 77
    assert archived["worth"]["with"] == {"clean": 1, "of": 9}
    assert archived["worth"]["without"] == {"clean": 6, "of": 9}
    # The newest are listed as before, and the active lessons older than them are not.
    active = [row for row in page["lessons"] if row["state"] == "active"]
    assert len(active) == lesson_worth.LISTED
    assert "Note 4: the calc tests were slow" not in {row["text"] for row in active}


async def test_get_api_folio_counts_an_active_lessons_runs_from_the_projects_record(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await _project(world, tmp_path)
    (proposal,) = world.store.proposals(project=key)
    # Each write a millisecond after the one before: "before the lesson" is exact.
    ticks = itertools.count(store_mod.now_ms() + 1)
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))
    # Before the lesson: a run that merged (without it), and the failed run it came from.
    world.store.save_run(world.store.open_run(proposal, 2), state="merged")
    origin = world.store.save_run(world.store.open_run(proposal, 2), state="failed")
    world.store.add_lesson(key, "Add a mul function: the calc tests were not run", run=origin.id)
    lesson = world.store.lesson_rows(key, limit=1)[0]
    assert lesson.cell == "scout/feature/1"
    # After it: three prompts held it (one merged), one did not (it merged).
    for clean, held in ((True, True), (False, True), (False, True), (True, False)):
        run = world.store.open_run(proposal, 2)
        world.store.offered(run, [lesson.id] if held else [])
        world.store.save_run(run, state="merged" if clean else "failed")
    counted = {
        "verdict": "too_few",
        "with": {"clean": 1, "of": 3},
        "without": {"clean": 2, "of": 2},
        "needed": MIN_RUNS,
        "cells": [
            {
                "cell": "scout/feature/1",
                "with": {"clean": 1, "of": 3},
                "without": {"clean": 2, "of": 2},
            }
        ],
    }

    async def shown() -> dict[str, Any]:
        page = await world.folio.overview()
        (row,) = [row for row in page["lessons"] if row["id"] == str(lesson.id)]
        return dict(row["worth"])

    assert await shown() == counted
    # A project Folio no longer looks after keeps its lessons' counts on the page.
    world.store.set_project(key, choice="off")
    assert await shown() == counted


def _shown(store: FolioStore, proposal: Proposal, *, clean: bool, held: list[int]) -> Run:
    """A run of ``proposal`` whose prompt held ``held`` (:meth:`FolioStore.offered`), then
    merged as built (``clean``) or failed."""
    run = store.open_run(proposal, 2)
    store.offered(run, held)
    return store.save_run(run, state="merged" if clean else "failed")


def test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    origin = store.open_run(_proposal(store), 2)  # issue/fix/1
    store.add_lesson("p", "Parser rewrite: the tokenizer tests failed", run=origin.id)
    store.add_lesson("p", "Folio missed its goal: tokenizer work kept failing")  # the project's
    lesson, everywhere = store.lesson_rows("p", limit=2)[::-1]
    assert lesson.cell == ISSUE_FIX and not everywhere.cell
    held = [lesson.id, everywhere.id]
    store.save_run(origin, state="failed", lessons=[])  # where it came from: not counted
    # Its own cell: with it 1 of 3 merged as built, without it 2 of 2.
    for clean in (True, False, False):
        _shown(store, _proposal(store), clean=clean, held=held)
    for _ in range(2):
        _shown(store, _proposal(store), clean=True, held=[])
    # Another cell, shown it because no lesson of its own matched: counted there too, its
    # runs that held it (2 of 2) and those that did not (0 of 3).
    for _ in range(2):
        _shown(store, _proposal(store, "scout"), clean=True, held=held)
    for _ in range(3):
        _shown(store, _proposal(store, "scout"), clean=False, held=[])
    # A cell it was never shown in says nothing about it.
    for _ in range(4):
        _shown(store, _proposal(store, "idea"), clean=False, held=[everywhere.id])

    shown = {row["text"][:6]: row for row in lesson_worth.page(store, store.lessons("p"))}
    assert shown["Parser"]["shown_in"] == [ISSUE_FIX, SCOUT_FIX]
    parser = shown["Parser"]["worth"]
    assert parser["with"] == {"clean": 3, "of": 5}
    assert parser["without"] == {"clean": 2, "of": 5}
    assert parser["cells"] == [
        {"cell": ISSUE_FIX, "with": {"clean": 1, "of": 3}, "without": {"clean": 2, "of": 2}},
        {"cell": SCOUT_FIX, "with": {"clean": 2, "of": 2}, "without": {"clean": 0, "of": 3}},
    ]
    # A lesson of the whole project counts every cell, the failed run it never came from too.
    assert shown["Folio "]["worth"]["with"] == {"clean": 3, "of": 9}
    assert shown["Folio "]["worth"]["without"] == {"clean": 2, "of": 6}
    assert [cell["cell"] for cell in shown["Folio "]["worth"]["cells"]] == [
        "idea/fix/1",
        ISSUE_FIX,
        SCOUT_FIX,
    ]


def _reads_through(module: ModuleType) -> set[str]:
    """The ``dodaios`` modules ``module`` holds: those it imported, and those of the
    classes and functions it imported from them."""
    found: set[str] = set()
    for value in vars(module).values():
        held = value if isinstance(value, ModuleType) else inspect.getmodule(value)
        name = getattr(held, "__name__", "")
        if name.startswith("dodaios.") and name != module.__name__:
            found.add(name)
    return found


def test_no_self_change_can_edit_anything_a_lesson_is_measured_with() -> None:
    seen: set[str] = set()
    todo = [lesson_worth.__name__]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(_reads_through(sys.modules[name]))
    # By module name, not by file: the same wherever the package was loaded from.
    paths = {
        n.replace(".", "/") + ("/__init__.py" if hasattr(sys.modules[n], "__path__") else ".py")
        for n in seen
    }
    # What a settled and a clean end are, and what a prompt held, are read through these.
    assert {"dodaios/folio/record.py", "dodaios/folio/store.py"} <= paths
    assert sorted(p for p in paths if not surfaces.is_kernel_path(p)) == []


@pytest.mark.parametrize(
    "path",
    [
        # What the verdict reads: the rule, a settled and a clean end, what a prompt held.
        "dodaios/folio/lesson_worth.py",
        "dodaios/folio/record.py",
        "dodaios/folio/capability.py",
        "dodaios/folio/store.py",
        # What writes the facts it counts (a run's end, "corrected", what a prompt held,
        # whether a run was held or failed) and runs the review.
        "dodaios/folio/builder.py",
        "dodaios/folio/review.py",
        "dodaios/folio/supervisor.py",
        "dodaios/folio/loop.py",
    ],
)
def test_no_self_change_can_edit_what_writes_or_reads_a_lessons_counts(path: str) -> None:
    assert (ROOT / path).is_file(), "named as it is in the repository"
    assert surfaces.is_kernel_path(path)
    assert surfaces.core_reasons(surfaces.Surface.CODE, "x", "text", (path,))


def test_the_learning_book_reads_an_archived_lesson_as_archived() -> None:
    rows = [
        {"id": "1", "project": "p", "text": "kept", "ts_ms": 1, "state": "active"},
        {"id": "2", "project": "p", "text": "gone", "ts_ms": 2, "state": "archived"},
    ]
    read = loops.folio({"lessons": rows})
    states = {entry["what"]: entry["state"] for entry in read.entries}
    assert states == {"kept": "in_effect", "gone": "archived"}


# ------------------------------------------------------------------ a file from before


def test_a_file_from_before_lessons_had_a_cell_takes_it_from_their_runs(tmp_path: Path) -> None:
    path = tmp_path / "folio.db"
    store = FolioStore(path)
    run = store.save_run(store.open_run(_proposal(store, "scout", "docs"), 2), state="merged")
    store.close()
    # As main wrote it: runs without their cell, lessons without cell, uses and state.
    old = sqlite3.connect(path)
    old.execute("DROP INDEX runs_cell")
    old.execute("ALTER TABLE runs RENAME TO runs_now")
    old.execute(
        "CREATE TABLE runs (id TEXT PRIMARY KEY, proposal TEXT NOT NULL, project TEXT NOT NULL,"
        " mode INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'building',"
        " stage TEXT NOT NULL DEFAULT 'worktree', data TEXT NOT NULL DEFAULT '{}',"
        " note TEXT NOT NULL DEFAULT '', started_ms INTEGER NOT NULL,"
        " updated_ms INTEGER NOT NULL)"
    )
    old.execute(
        "INSERT INTO runs SELECT id, proposal, project, mode, state, stage, data, note,"
        " started_ms, updated_ms FROM runs_now"
    )
    old.execute("DROP TABLE runs_now")
    old.execute(
        "INSERT INTO runs (id, proposal, project, state, started_ms, updated_ms)"
        " VALUES ('orphan', 'gone', 'p', 'merged', 1, 1)"
    )
    old.execute("DROP TABLE lessons")
    old.execute(
        "CREATE TABLE lessons (id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,"
        " run TEXT NOT NULL DEFAULT '', ts_ms INTEGER NOT NULL, text TEXT NOT NULL,"
        " kind TEXT NOT NULL DEFAULT 'warning', finding TEXT NOT NULL DEFAULT '')"
    )
    old.execute(
        "INSERT INTO lessons (project, run, ts_ms, text) VALUES ('p', ?, 1, 'Docs: it failed')",
        (run.id,),
    )
    old.execute("INSERT INTO lessons (project, ts_ms, text) VALUES ('p', 2, 'A goal missed')")
    old.commit()
    old.close()

    for _ in range(2):  # and the second time it opens, nothing more happens
        again = FolioStore(path)
        rows = {row["text"]: row for row in again.lessons("p")}
        assert rows["Docs: it failed"]["cell"] == "scout/docs/1"
        assert rows["A goal missed"]["cell"] == ""
        assert {row["state"] for row in rows.values()} == {"active"}
        assert {row["uses"] for row in rows.values()} == {0}
        assert {tuple(row["shown_in"]) for row in rows.values()} == {()}
        # Each run takes the cell of its proposal; one whose proposal is gone has none.
        assert again.run(run.id).cell == "scout/docs/1"  # type: ignore[union-attr]
        assert again.run("orphan").cell == ""  # type: ignore[union-attr]
        found = again.settled_runs("p", ["merged"], cells=["scout/docs/1"])
        assert [r.id for r in found] == [run.id]
        indexes = {str(row[1]) for row in again._conn.execute("PRAGMA index_list(runs)")}
        assert "runs_cell" in indexes
        again.close()
