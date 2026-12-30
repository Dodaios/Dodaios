"""Folio's lessons: their scope, their use count and the place they earn (#2350).

``dodaios/folio/lesson_worth.py`` and the lessons of ``dodaios/folio/store.py``.
The world-scale property (a misleading note loses its place, a good one keeps
it) is a scenario of the simulated world (``test_folio_world_scenarios.py``);
these tests pin each rule on its own. No model, no network.
"""

from __future__ import annotations

import ast
import heapq
import importlib.util
import itertools
import json
import math
import random
import re
import shutil
import sqlite3
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dodaios.folio import capability, goals, lesson_worth, policy, record, supervisor
from dodaios.folio import investigate as inv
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
    ``held`` (``None``: no record, a run that ended before its prompt was sent, or an
    earlier version's once the file is counted again, :func:`_counted_again`)."""
    run = store.open_run(proposal, 2)
    data: dict[str, Any] = {} if held is None else {"lessons": held}
    return store.save_run(run, state="merged" if clean else "failed", **data)


def _counted_again(store: FolioStore) -> FolioStore:
    """``store``'s file opened as one from before runs kept ``keeps_record``, which this
    version counts for the first time: its runs so far are an earlier version's (those with
    no record of their prompts count by the rule for them)."""
    path = store.path
    store.close()
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE runs DROP COLUMN keeps_record")
    db.commit()
    db.close()
    return FolioStore(path)


def _lesson(store: FolioStore, text: str, *, cell: str = ISSUE_FIX) -> Lesson:
    store.add_lesson("p", text, cell=cell)
    return store.lesson_rows("p", limit=1)[0]


def _archive(store: FolioStore, lesson: int, worth: dict[str, Any], stamp: int) -> bool:
    return store.judge_lesson(lesson, worth, due=0, archive_at=stamp)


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


@pytest.mark.parametrize("kind", ["warning", "established"])
def test_a_run_is_offered_at_most_four_lessons_of_each_kind(tmp_path: Path, kind: str) -> None:
    store = _store(tmp_path)
    for n in range(6):
        store.add_lesson(
            "p", f"Parser rewrite {n}: the tokenizer tests failed", cell=ISSUE_FIX, kind=kind
        )
    assert len(store.offer("p", "the tokenizer tests", cell=ISSUE_FIX, kind=kind)) == 4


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
    assert _archive(store, first.id, Worth().to_json(), 5)
    assert not _archive(store, first.id, Worth().to_json(), 6), "archived once"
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
        assert _archive(store, lesson.id, Worth(1, 9, 6, 9).to_json(), stamp)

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
    assert store.run(run.id).data.get("lessons") == sorted([one.id, two.id])  # type: ignore[union-attr]
    # A prompt that held no lesson is written down too: the run counts as one without.
    assert store.run(other.id).data.get("lessons") == []  # type: ignore[union-attr]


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
    assert _archive(world.store, archived.id, Worth(1, 9, 6, 9).to_json(), 77)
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
    # It reads lessons and starts no run: no lesson counts a use for it.
    assert {lesson.uses for lesson in world.store.lesson_rows(key, limit=None)} == {0}
    assert archived.text not in context
    assert _uses(world, key, archived) == 0, "the idea step counts no use"


# ------------------------------------------------------------------ worth


def _definition(lesson: Lesson, runs: list[Run]) -> Worth:
    """The rule of ``docs/folio.md``, read off the runs one by one: the oracle the counts Folio
    keeps as runs end are held to. In each cell the lesson applies in, leaving out the run it
    came from: with it, the settled runs whose first prompt held it; without it, those whose
    first prompt was written down without it, and an earlier version's runs (no record, and
    no ``keeps_record``) that started before it. A run this version opened with no record
    ended before its prompt was sent: on neither side."""
    cells = set(lesson.applies_in)
    counted: dict[str, list[int]] = {}
    for run in runs:
        if run.id == lesson.run or not run.cell or run.state not in record.SETTLED:
            continue
        if cells and run.cell not in cells:
            continue
        side = _where(lesson, run)
        if side is None:
            continue
        cell = counted.setdefault(run.cell, [0, 0, 0, 0])
        cell[side + 1] += 1
        cell[side] += record.outcome(run) == "clean"
    return Worth.of(tuple((name, *c) for name, c in sorted(counted.items())))  # type: ignore[misc]


def _opened_with(lesson: Lesson, runs: list[Run]) -> list[Run]:
    """The runs whose prompts held ``lesson``, the run it came from left out, in the order
    they were opened: the order its looks take them in."""
    held = [
        run
        for run in runs
        if run.id != lesson.run
        and isinstance(run.data.get("lessons"), list)
        and lesson.id in run.data["lessons"]
    ]
    return sorted(held, key=lambda run: (run.started_ms, run.id))


def _where(lesson: Lesson, run: Run) -> int | None:
    """The side ``run`` counts on for ``lesson`` once ended: 0 with it, 2 without, ``None``."""
    held = run.data.get("lessons")
    if isinstance(held, list):
        return 0 if lesson.id in held else 2
    return 2 if not run.keeps_record and run.started_ms < lesson.ts_ms else None


def _look_definition(
    lesson: Lesson, runs: list[Run], size: int, cells: set[str], now: int
) -> tuple[Worth, int, bool] | None:
    """A look at the first ``size`` runs opened with ``lesson``, read off the runs: with it,
    those of them that ended; without it, the runs of ``cells`` opened before the last of
    them that count without it and ended. It waits while one of either is under way and
    opened less than two weeks before ``now``; one open longer counts as the lesson would
    most like it (a run whose prompt was not sent yet as a failure without it), and the
    look is short when the ended runs on a side are fewer than 8. ``None`` while it waits."""
    sample = _opened_with(lesson, runs)[:size]
    last = (sample[-1].started_ms, sample[-1].id)
    cells = cells | {run.cell for run in sample}
    before = [
        run
        for run in runs
        if run.cell in cells
        and (run.started_ms, run.id) <= last
        and run.state in store_mod.RUN_UNDER_WAY
    ]
    if any(now - run.started_ms < lesson_worth.WAIT_MS for run in before):
        return None
    counted = {cell: [0, 0, 0, 0] for cell in cells}
    ids = {run.id for run in sample}
    still_open, ended = 0, [0, 0]
    for run in runs:
        if run.cell not in cells or (run.started_ms, run.id) > last or run.id == lesson.run:
            continue
        side = 0 if run.id in ids else _where(lesson, run)
        if run.state in record.SETTLED and side is not None:
            counted[run.cell][side + 1] += 1
            counted[run.cell][side] += record.outcome(run) == "clean"
            ended[side // 2] += 1
        elif run.state in store_mod.RUN_UNDER_WAY:
            if not isinstance(run.data.get("lessons"), list) and run.keeps_record:
                side = 2  # its prompt not sent yet
            if side is not None:
                counted[run.cell][side + 1] += 1
                counted[run.cell][side] += side == 0
                still_open += 1
    found = tuple((cell, *row) for cell, row in sorted(counted.items()) if row[1] or row[3])
    return Worth.of(found), still_open, min(ended) < MIN_RUNS  # type: ignore[arg-type]


def _taken(
    store: FolioStore, lesson: Lesson, size: int, now: int
) -> tuple[Worth, int, bool] | None:
    """The look ``lesson_worth.review`` takes at ``size`` runs opened with ``lesson``."""
    found = store.look_counts(lesson.id, size)
    assert found is not None
    return lesson_worth._look(found, now)


def _order(store: FolioStore, lesson: Lesson) -> list[str]:
    """The runs in the lesson's order of runs, as the store keeps it (``lesson_runs``)."""
    rows = store._conn.execute(
        "SELECT run FROM lesson_runs WHERE lesson = ? ORDER BY started_ms, run", (lesson.id,)
    ).fetchall()
    return [str(row[0]) for row in rows]


def _counts(store: FolioStore, lesson: Lesson) -> Worth:
    """The counts Folio keeps for ``lesson``, read as the page and the review read them."""
    kept = store.lesson_ends([lesson.id]).get(lesson.id, {})
    return lesson_worth.counts(lesson, store.cell_ends(lesson.project), kept)


def _all_runs(store: FolioStore) -> list[Run]:
    return store.runs(limit=10**9)


def _ticking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each write a millisecond after the one before: "before the lesson" is exact."""
    ticks = itertools.count(store_mod.now_ms() + 1)
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))


def test_worth_counts_runs_with_it_and_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _ticking(monkeypatch)
    proposal = _proposal(store)
    # Before it, by an earlier version that kept no record of its prompts: one ended, one
    # still under way when this version first counts the file.
    store.save_run(store.open_run(proposal, 2), state="merged")
    started = store.open_run(proposal, 2)  # started before it, ends after it, no record
    store = _counted_again(store)
    # Before it, by this version: one whose prompt held no lesson, one that failed before
    # its prompt was sent (no record): on neither side.
    _shown(store, proposal, clean=False, held=[])
    store.save_run(store.open_run(proposal, 2), state="failed")
    origin = store.open_run(proposal, 2)  # the run it came from, still under way
    store.add_lesson("p", "Parser rewrite: start from scratch", run=origin.id)
    lesson = store.lesson_rows("p", limit=1)[0]
    store.offered(origin, [lesson.id])  # its own run, opened again: still left out
    store.save_run(origin, state="failed")
    store.save_run(store.run(started.id), state="merged")  # type: ignore[arg-type]
    _shown(store, proposal, clean=False, held=[lesson.id])  # with
    _shown(store, proposal, clean=True, held=[3, lesson.id])  # with
    _shown(store, proposal, clean=True, held=[3])  # not retrieved: without
    store.save_run(store.open_run(proposal, 2), state="failed")  # after it, no record: neither
    under_way = store.open_run(proposal, 2)
    store.offered(under_way, [lesson.id])  # not settled
    stopped = store.open_run(proposal, 2)
    store.offered(stopped, [lesson.id])
    store.save_run(stopped, state="stopped")  # stopped: not an end
    corrected = store.open_run(proposal, 2)
    store.offered(corrected, [lesson.id])
    store.save_run(corrected, state="merged", corrected=True)  # merged, not as built

    want = Worth(1, 3, 3, 4, cells=((ISSUE_FIX, 1, 3, 3, 4),))
    assert _counts(store, lesson) == want == _definition(lesson, _all_runs(store))
    # Opened with it: the runs its prompts were sent to, settled or not, its own run left out.
    assert store.lesson_rows("p", limit=1)[0].opened == 5
    order = _order(store, lesson)
    assert order == [run.id for run in _opened_with(lesson, _all_runs(store))] and len(order) == 5
    assert want.to_json() == {
        "with": {"clean": 1, "of": 3},
        "without": {"clean": 3, "of": 4},
        "cells": [
            {"cell": ISSUE_FIX, "with": {"clean": 1, "of": 3}, "without": {"clean": 3, "of": 4}}
        ],
    }


def test_the_counts_kept_as_runs_end_are_those_the_table_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever runs open, are shown lessons, end, end again or are written again, and
    whenever lessons are written, with a run or without, the counts Folio keeps are the
    ones the runs say (:func:`_definition`)."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    _history(store, random.Random(2350), 1500, check=True)  # noqa: S311 - fixed histories
    lessons = store.lesson_rows("p", limit=None)
    assert len(lessons) > 50 and sum(not lesson.cell for lesson in lessons) > 10
    assert sum(lesson.opened >= MIN_RUNS for lesson in lessons) > 5


def _history(store: FolioStore, rng: random.Random, steps: int, *, check: bool = False) -> None:
    """``steps`` random steps of a project's life: runs open in three cells, are shown
    lessons, end in any way, end again or are written again; lessons are written, with a run
    or without. With ``check``, every 20 steps the kept counts are held to the runs."""
    proposals = [
        _proposal(store, *of) for of in (("issue", "fix"), ("scout", "fix"), ("idea", "test"))
    ]
    runs: list[Run] = []
    for step in range(steps):
        lessons = [lesson.id for lesson in store.lesson_rows("p", limit=None)]
        roll = rng.random()
        if roll < 0.25 or not runs:
            runs.append(store.open_run(rng.choice(proposals), 2))
        elif roll < 0.45:
            run = rng.choice(runs)
            if run.state not in record.SETTLED:
                pool = sorted(lessons)[:6]  # the oldest few, so that some reach their looks
                store.offered(run, rng.sample(pool, min(len(pool), rng.randint(0, 3))))
        elif roll < 0.70:
            state = rng.choice(["merged", "failed", "closed", "declined", "stopped", "review"])
            store.save_run(rng.choice(runs), state=state, corrected=rng.random() < 0.3)
        elif roll < 0.80:
            store.save_run(rng.choice(runs), released=step)  # written again, as cleanup does
        elif roll < 0.85:
            run = rng.choice(runs)
            if run.state == "merged":  # what counts as built changes on a settled run
                store.save_run(run, corrected=not run.data.get("corrected"))
        else:
            taught = rng.choice(runs) if rng.random() < 0.7 else None
            text = f"Parser note {step}: the tokenizer"
            store.add_lesson("p", text, run=taught.id if taught else "")
        if check and step % 20 == 19:
            ran = _all_runs(store)
            now = store_mod.now_ms()
            for lesson in store.lesson_rows("p", limit=None):
                assert _counts(store, lesson) == _definition(lesson, ran), (
                    step,
                    lesson,
                )
                opened = _opened_with(lesson, ran)
                assert lesson.opened == len(opened)
                assert _order(store, lesson) == [run.id for run in opened]
                cells = set(lesson.applies_in) or set(store.cell_ends("p"))
                for size in (MIN_RUNS, 2 * MIN_RUNS):
                    for at in (now, now + lesson_worth.WAIT_MS):
                        if lesson.opened >= size:
                            want = _look_definition(lesson, ran, size, cells, at)
                            assert _taken(store, lesson, size, at) == want, (step, lesson, size)


@pytest.mark.parametrize(
    ("counts", "verdict"),
    [
        ((1, MIN_RUNS - 1, 20, 20), "too_few"),  # far worse, but too few runs with it
        ((0, 20, 7, MIN_RUNS - 1), "too_few"),  # too few runs without it
        ((1, MIN_RUNS, 6, MIN_RUNS), "worse"),  # 1 of 8 against 6 of 8: about 1 in 49
        ((1, MIN_RUNS, 5, MIN_RUNS), "unclear"),  # 1 of 8 against 5 of 8: about 1 in 17
        ((3, MIN_RUNS, 5, MIN_RUNS), "unclear"),  # 3 of 8 against 5 of 8: chance does that
        ((4, 20, 10, 20), "unclear"),  # about 1 in 21: worse at a single look, not at the first
        ((9, 20, 12, 20), "unclear"),
        ((6, MIN_RUNS, 1, MIN_RUNS), "better"),
    ],
)
def test_the_verdict_at_the_first_look(counts: tuple[int, int, int, int], verdict: str) -> None:
    assert Worth(*counts).verdict(1) == verdict


def test_a_verdict_needs_eight_settled_runs_on_each_side() -> None:
    # The stated count in numbers, not through the constant: 7 on either side is too few,
    # however lopsided; 8 on both is enough.
    assert Worth(0, 7, 8, 8).verdict(1) == "too_few"
    assert Worth(0, 8, 7, 7).verdict(1) == "too_few"
    assert Worth(0, 8, 8, 8).verdict(1) == "worse"
    assert lesson_worth._judged(Worth(0, 8, 8, 8), 1)["needed"] == 8


def test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160() -> None:
    # The schedule in numbers, not through the constants.
    looks = {runs: lesson_worth.look_at(runs) for runs in (0, 7, 8, 15, 16, 31, 32, 63, 64, 128)}
    assert looks == {0: 0, 7: 0, 8: 1, 15: 1, 16: 2, 31: 2, 32: 3, 63: 3, 64: 4, 128: 5}
    assert [lesson_worth.bar(look) for look in (1, 2, 3, 4, 5)] == [
        Fraction(1, 40),
        Fraction(1, 20),
        Fraction(1, 80),
        Fraction(1, 160),
        Fraction(1, 320),
    ]
    assert lesson_worth.CHANCE == Fraction(1, 20) == max(lesson_worth.bar(k) for k in range(1, 9))
    # Over every look of a life, however long, the bars add up to less than 1 in 10, and
    # come as close to it as the looks go on: the bound that holds whatever the runs.
    for looks_taken in (2, 3, 10, 60):
        total = sum(lesson_worth.bar(look) for look in range(1, looks_taken + 1))
        assert total < Fraction(1, 10)
        assert Fraction(1, 10) - total == Fraction(1, 20) / 2 ** (looks_taken - 1)


def test_worse_means_rarer_than_the_bar_of_its_look() -> None:
    # 3 of 12 against 8 of 12: about 1 in 20, worse at no look.
    assert lesson_worth._lower_tail(((3, 12, 8, 12),)) == pytest.approx(0.04977, abs=1e-5)
    assert Worth(3, 12, 8, 12).verdict(1) == "unclear"
    # The bar of the first look from both sides: 13 of 19 against 22 of 23 (0.0249987)
    # is worse; 5 of 24 against 9 of 16 (0.0250225) is not.
    assert lesson_worth._lower_tail(((13, 19, 22, 23),)) == pytest.approx(0.0249987, abs=1e-7)
    assert Worth(13, 19, 22, 23).verdict(1) == "worse"
    assert lesson_worth._lower_tail(((5, 24, 9, 16),)) == pytest.approx(0.0250225, abs=1e-7)
    assert Worth(5, 24, 9, 16).verdict(1) == "unclear"
    # Of the second, 1 in 20: 9 of 19 against 10 of 12 (0.0499879) is worse there, 12 of
    # 24 against 15 of 19 (0.0500072) is not; neither is at the first look.
    assert lesson_worth._lower_tail(((9, 19, 10, 12),)) == pytest.approx(0.0499879, abs=1e-7)
    assert Worth(9, 19, 10, 12).verdict(2) == "worse"
    assert Worth(9, 19, 10, 12).verdict(1) == "unclear"
    assert lesson_worth._lower_tail(((12, 24, 15, 19),)) == pytest.approx(0.0500072, abs=1e-7)
    assert Worth(12, 24, 15, 19).verdict(2) == "unclear"
    # And of the third, 1 in 80: 0 of 12 against 7 of 17 (0.012460) is worse there, 0 of 23
    # against 6 of 24 (0.012535) is not; both are worse at the first look and the second.
    assert Worth(0, 12, 7, 17).verdict(3) == "worse"
    assert Worth(0, 23, 6, 24).verdict(3) == "unclear"
    assert Worth(0, 23, 6, 24).verdict(1) == Worth(0, 23, 6, 24).verdict(2) == "worse"


def test_the_second_look_archives_what_chance_seldom_does() -> None:
    """1 of 16 against 5 of 12, as the misleading note of ``planted_lessons`` stands at its
    second look in seed 1: about 1 in 28 by chance. Worse against that look's 1 in 20; at
    the first look's 1 in 40 or the third's 1 in 80 the same split is not."""
    assert lesson_worth._lower_tail(((1, 16, 5, 12),)) == pytest.approx(0.036089, abs=1e-6)
    assert Worth(1, 16, 5, 12).verdict(2) == "worse"
    assert Worth(1, 16, 5, 12).verdict(1) == "unclear"
    assert Worth(1, 16, 5, 12).verdict(3) == "unclear"


def test_exactly_the_bar_is_not_rarer_than_it() -> None:
    # Worked out in floating point these fall a hair below the bar; in whole numbers they
    # are the bar itself, and so not worse.
    on_the_first = ((0, 10, 1, 2), (0, 7, 3, 9), (0, 1, 0, 5))
    assert lesson_worth._exact_lower_tail(on_the_first) == Fraction(1, 40)
    assert lesson_worth._lower_tail(on_the_first) < 1 / 40
    first = Worth.of(tuple((f"c{n}", *cell) for n, cell in enumerate(on_the_first)))
    assert first.verdict(1) == "unclear"
    on_the_third = ((4, 7, 9, 9), (0, 8, 1, 2))
    assert lesson_worth._exact_lower_tail(on_the_third) == Fraction(1, 80)
    assert lesson_worth._lower_tail(on_the_third) < 1 / 80
    third = Worth.of(tuple((f"c{n}", *cell) for n, cell in enumerate(on_the_third)))
    assert third.verdict(3) == "unclear"
    # The case that found it: 0 of 3 against 3 of 3 in one cell, 0 of 5 against 0 of 5 in
    # another, is exactly 1 in 20, the second look's bar.
    found = ((0, 3, 3, 3), (0, 5, 0, 5))
    assert (
        lesson_worth._lower_tail(found) == pytest.approx(0.05)
        and lesson_worth._lower_tail(found) < 0.05
    )
    assert lesson_worth._exact_lower_tail(found) == Fraction(1, 20)
    assert lesson_worth._rarer(found, Fraction(1, 20)) is False
    second = Worth.of(tuple((f"c{n}", *cell) for n, cell in enumerate(found)))
    assert (second.runs_with, second.runs_without) == (8, 8)
    assert second.verdict(2) == "unclear"
    # Away from the bar, floating point decides, and the same way.
    assert lesson_worth._rarer(((1, 8, 7, 8),), Fraction(1, 40)) is True
    assert lesson_worth._rarer(((3, 8, 5, 8),), Fraction(1, 40)) is False


def _cell_counts(cells: list[tuple[str, int, int, int, int]]) -> Worth:
    return Worth.of(tuple(cells))


def test_a_lesson_is_compared_with_its_absence_inside_each_cell_never_across_them() -> None:
    # Shown mostly where runs seldom merge, absent mostly where they usually do: added up,
    # 9 of 38 against 16 of 22 reads worse, yet in neither cell did it do worse.
    found = _cell_counts([(ISSUE_FIX, 6, 8, 16, 20), (SCOUT_TEST, 3, 30, 0, 2)])
    assert (found.clean_with, found.runs_with, found.clean_without, found.runs_without) == (
        9,
        38,
        16,
        22,
    )
    assert Worth(9, 38, 16, 22).verdict(3) == "worse", "what the counts added up would say"
    assert found.verdict(3) == "unclear"
    # And the other way: worse than its absence in both cells, the same share added up.
    found = _cell_counts([(ISSUE_FIX, 30, 40, 10, 10), (SCOUT_TEST, 0, 10, 20, 40)])
    assert (found.clean_with, found.runs_with, found.clean_without, found.runs_without) == (
        30,
        50,
        30,
        50,
    )
    assert Worth(30, 50, 30, 50).verdict(3) == "unclear"
    assert found.verdict(3) == "worse"
    assert [cell["cell"] for cell in found.to_json()["cells"]] == [ISSUE_FIX, SCOUT_TEST]


def _brute_lower_tail(cells: list[tuple[int, int, int, int]]) -> Fraction:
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
        want = _brute_lower_tail(cells)
        assert lesson_worth._exact_lower_tail(tuple(cells)) == want, cells
        assert lesson_worth._lower_tail(tuple(cells)) == pytest.approx(float(want), abs=1e-12), (
            cells
        )
    # Each cell at the least it can hold: the chance is the two cells' chances multiplied.
    both = math.comb(40, 10) / math.comb(50, 10) * math.comb(30, 10) / math.comb(50, 10)
    assert lesson_worth._lower_tail(((30, 40, 10, 10), (0, 10, 20, 40))) == pytest.approx(both)


# ------------------------------------------------------------------ the looks


def _record(
    store: FolioStore, lesson: Lesson, *, with_clean: int, with_runs: int, clean: int, runs: int
) -> None:
    """Settled runs of the lesson's cell after it existed: first those whose prompt did not
    hold it, then those whose prompt did (a look compares its runs with the runs opened
    before the last of them)."""
    for n in range(runs):
        _shown(store, _proposal(store), clean=n < clean, held=[])
    for n in range(with_runs):
        _shown(store, _proposal(store), clean=n < with_clean, held=[lesson.id])


def _review(store: FolioStore) -> bool:
    return lesson_worth.review(store, "p", 1234)


def _row(store: FolioStore, lesson: Lesson) -> Lesson:
    (row,) = [row for row in store.lesson_rows("p", limit=None) if row.id == lesson.id]
    return row


def test_a_worse_record_at_the_stated_count_archives_the_lesson(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=1, with_runs=MIN_RUNS, clean=7, runs=MIN_RUNS)

    assert _review(store) is True
    (row,) = store.lessons("p")
    assert row["state"] == "archived" and row["archived_ms"] == 1234
    assert row["worth"] == {
        "verdict": "worse",
        "look": 1,
        "judged_at": MIN_RUNS,
        "open": 0,
        "with": {"clean": 1, "of": MIN_RUNS},
        "without": {"clean": 7, "of": MIN_RUNS},
        "cells": [
            {
                "cell": ISSUE_FIX,
                "with": {"clean": 1, "of": MIN_RUNS},
                "without": {"clean": 7, "of": MIN_RUNS},
            }
        ],
        "needed": MIN_RUNS,
    }
    assert _review(store) is False, "an archived lesson is not judged again"


def test_with_too_few_runs_with_it_nothing_is_judged(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    # Every run with it failed, every run without it merged: but one run too few with it.
    _record(store, lesson, with_clean=0, with_runs=MIN_RUNS - 1, clean=20, runs=20)
    assert _review(store) is False
    row = _row(store, lesson)
    assert (row.state, row.worth, row.opened) == ("active", {}, MIN_RUNS - 1)


def test_a_worse_record_within_chance_keeps_the_lesson_with_its_verdict(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=1, with_runs=MIN_RUNS, clean=5, runs=MIN_RUNS)
    assert _review(store) is True, "the first look is taken"
    row = _row(store, lesson)
    assert row.state == "active" and row.due == 2 * MIN_RUNS
    assert (row.worth["verdict"], row.worth["look"], row.worth["judged_at"]) == ("unclear", 1, 8)
    assert _review(store) is False, "the next look waits for 16 runs with it"


def test_only_runs_of_the_lessons_cell_count(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=1, with_runs=MIN_RUNS, clean=0, runs=0)
    # Runs of another kind of work that did not read it merged: they say nothing about it.
    for _ in range(MIN_RUNS):
        _shown(store, _proposal(store, "scout"), clean=True, held=[])
    assert _review(store) is True
    row = _row(store, lesson)
    assert row.state == "active" and row.worth["verdict"] == "too_few"
    assert row.worth["without"] == {"clean": 0, "of": 0}


def test_a_lesson_is_judged_only_when_its_runs_with_it_reach_8_16_32(tmp_path: Path) -> None:
    """Looks the outcomes cannot move: whatever the runs say in between, the lesson keeps
    the verdict of its last look, taken on exactly 8, 16 and 32 runs with it."""
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=0, with_runs=0, clean=10, runs=20)  # 10 of 20 without
    # With it: half of the first 8 merge, then none.
    looked: dict[int, tuple[str, int]] = {}
    for n in range(40):
        _shown(store, _proposal(store), clean=n < 4, held=[lesson.id])
        took = _review(store)
        row = _row(store, lesson)
        if took:
            looked[n + 1] = (row.worth["verdict"], row.worth["judged_at"])
        if row.state == "archived":
            break
    assert looked == {8: ("unclear", 8), 16: ("unclear", 16), 32: ("worse", 32)}
    # 4 of 16 against 10 of 20 at the second look is about 1 in 8. By 24 runs with it,
    # 4 of 24 is about 1 in 49, rarer than the first look's bar: still kept until 32.
    assert Worth(4, 24, 10, 20).verdict(1) == "worse"
    assert row.worth["with"] == {"clean": 4, "of": 32}
    assert row.worth["without"] == {"clean": 10, "of": 20}
    assert row.state == "archived" and row.worth["look"] == 3


def _learnable_extremes() -> list[tuple[str, Any]]:
    """Every learnable value of Folio's policy at the ends of its limits (an order turned
    round), as far as the policy takes it on its own."""
    found: list[tuple[str, Any]] = []
    for setting in policy.SETTINGS:
        ends: list[Any] = (
            [tuple(reversed(setting.default))]
            if isinstance(setting.default, tuple)
            else [setting.low, setting.high]
        )
        for value in ends:
            try:
                policy.Policy.of({setting.name: value})
            except policy.PolicyError:  # outside what the others allow beside it: not learnable
                continue
            found.append((setting.name, value))
    return found


def _judged_life(tmp_path: Path) -> list[tuple[Any, ...]]:
    """A lesson's life through the store, its looks at 8 and 16 runs: what each look said."""
    store = _store(tmp_path)
    for n in range(20):
        _shown(store, _proposal(store), clean=n % 2 == 0, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    said = []
    for n in range(2 * MIN_RUNS):
        _shown(store, _proposal(store), clean=n % 8 == 0, held=[lesson.id])
        _review(store)
        worth = _row(store, lesson).worth
        said.append((worth.get("look"), worth.get("verdict"), str(worth.get("with"))))
    store.close()
    return said


@pytest.mark.parametrize(("name", "value"), _learnable_extremes())
def test_no_learnable_value_of_folios_policy_moves_how_a_lesson_is_judged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: Any
) -> None:
    """A lesson's looks, bars and counts are its yardstick (``MIN_RUNS``, ``bar``,
    ``CHANCE``, ``WAIT_MS``), written in ``lesson_worth.py`` and no value of the policy: a
    policy in effect with any learnable value at the end of its limits judges a lesson as
    the policy Folio ships with does (docs/folio.md, "A lesson earns its place")."""
    _ticking(monkeypatch)
    shipped = _judged_life(tmp_path / "shipped")
    learned = policy.Policy.of({name: value})
    monkeypatch.setattr(policy, "current", lambda: learned)
    assert _judged_life(tmp_path / "learned") == shipped
    assert shipped[-1][:2] == (2, "worse")


def test_a_lesson_owed_several_looks_takes_them_in_order_in_one_pass(tmp_path: Path) -> None:
    """When its runs allow several looks at once (a file from before, or runs that ended
    together), one pass takes each of them in order, each on its own runs."""
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=10, with_runs=20, clean=10, runs=20)
    assert _review(store) is True
    worth = _row(store, lesson).worth
    assert (worth["look"], worth["judged_at"], worth["with"]) == (2, 16, {"clean": 10, "of": 16})
    assert _row(store, lesson).due == 32 and _review(store) is False


def test_a_look_with_too_few_runs_without_it_is_spent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _record(store, lesson, with_clean=0, with_runs=MIN_RUNS, clean=5, runs=5)
    assert _review(store) is True
    row = _row(store, lesson)
    assert (row.worth["verdict"], row.worth["look"], row.due) == ("too_few", 1, 16)
    # Enough runs without it now, and the record far worse: judged only at the next look.
    _record(store, lesson, with_clean=0, with_runs=4, clean=10, runs=10)
    assert _review(store) is False
    assert _row(store, lesson).state == "active"
    _record(store, lesson, with_clean=0, with_runs=4, clean=0, runs=0)
    assert _review(store) is True
    row = _row(store, lesson)
    assert (row.state, row.worth["look"], row.worth["judged_at"]) == ("archived", 2, 16)


def _life(rng: random.Random, runs: int, q: float, p: float) -> bool:
    """One life of a lesson that makes no difference, judged as :func:`lesson_worth.review`
    judges it: 10 runs of its cell before it, then ``runs`` runs, each holding it with chance
    ``q`` and merging as built with chance ``p``. True when it was archived."""
    clean_with = runs_with = 0
    clean_without = sum(rng.random() < p for _ in range(10))
    runs_without, due = 10, 0
    for _ in range(runs):
        if rng.random() < q:
            runs_with += 1
            clean_with += rng.random() < p
        else:
            runs_without += 1
            clean_without += rng.random() < p
        if runs_with >= max(due, MIN_RUNS):
            look = lesson_worth.look_at(runs_with)
            if Worth(clean_with, runs_with, clean_without, runs_without).verdict(look) == "worse":
                return True
            due = MIN_RUNS << look
    return False


@pytest.mark.parametrize(
    ("runs", "q", "p"),
    [(150, 0.6, 0.5), (400, 0.6, 0.5), (400, 0.3, 0.8), (1000, 0.6, 0.5), (1000, 0.3, 0.8)],
)
def test_a_lesson_that_makes_no_difference_is_archived_less_than_once_in_20_in_its_life(
    runs: int, q: float, p: float
) -> None:
    rng = random.Random(runs + int(q * 10) + int(p * 100))  # noqa: S311 - fixed lives, not a secret
    archived = sum(_life(rng, runs, q, p) for _ in range(1000))
    assert archived < 1000 / 20, archived


def test_a_lesson_that_makes_no_difference_is_seldom_archived_through_folios_own_review(
    tmp_path: Path,
) -> None:
    """The same lives through the store and :func:`lesson_worth.review` after every run, the
    way Folio judges its lessons: a look at 8, 16, 32 and 64 runs with it, not one per run."""
    rng = random.Random(2350)  # noqa: S311 - fixed lives, not a secret
    archived = 0
    for life in range(40):
        store = FolioStore(tmp_path / f"life-{life}.db")
        proposal = _proposal(store)
        for _ in range(10):
            _shown(store, proposal, clean=rng.random() < 0.5, held=[])
        lesson = _lesson(store, "Parser rewrite: start from scratch")
        for _ in range(100):
            _shown(
                store,
                proposal,
                clean=rng.random() < 0.5,
                held=[lesson.id] if rng.random() < 0.6 else [],
            )
            lesson_worth.review(store, "p", 1)
        row = _row(store, lesson)
        archived += row.state == "archived"
        assert row.worth.get("judged_at") in (8, 16, 32, 64), row.worth
        store.close()
    assert archived <= 2, archived


async def test_folios_pass_takes_the_look_and_an_archive_tells_the_page(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    (proposal,) = world.store.proposals(project=key)
    _ticking(monkeypatch)  # each run opened a millisecond after the one before

    def ended(*, held: bool, clean: bool) -> None:
        run = world.store.open_run(proposal, 2)
        world.store.offered(run, [lesson.id] if held else [])
        world.store.save_run(run, state="merged" if clean else "failed")

    # 7 runs with it, none merged; 8 without, all merged: one run with it short of a look.
    for _ in range(MIN_RUNS):
        ended(held=False, clean=True)
    for _ in range(MIN_RUNS - 1):
        ended(held=True, clean=False)
    world.folio.learn()
    assert world.folio.learn() is False, "the rest of the record is up to date, no look due"
    ended(held=True, clean=False)
    # The run that brings the look can move a goal too: here only the look may say so.
    monkeypatch.setattr(goals, "review", lambda *args, **kwargs: False)
    monkeypatch.setattr(record, "sync_rests", lambda *args: False)

    assert world.folio.learn() is True, "an archived lesson changes the page"
    (row,) = [row for row in world.store.lessons(key) if row["id"] == str(lesson.id)]
    assert row["state"] == "archived" and row["worth"]["judged_at"] == MIN_RUNS
    assert row["worth"]["with"] == {"clean": 0, "of": 8}
    assert row["worth"]["without"] == {"clean": 8, "of": 8}
    assert world.folio.learn() is False


def test_a_lesson_is_judged_in_every_cell_it_was_put_in_front_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _ticking(monkeypatch)
    words = "Speed up the tokenizer"
    # Before the lesson: 20 runs of a cell that has no lesson of its own, all merged as built.
    for _ in range(20):
        _ended(store, _proposal(store, "scout", "test"), clean=True, held=[])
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
    (row,) = lesson_worth.page(store, store.lesson_rows("p"))
    assert row["cell"] == ISSUE_FIX and row["shown_in"] == [SCOUT_TEST] and row["uses"] == 20
    assert {side: row["worth"]["now"][side] for side in counts} == counts
    assert row["worth"]["now"]["cells"] == [{"cell": SCOUT_TEST, **counts}]

    # Its first look takes the first 8 runs opened with it: 2 of 8 against the 20 before.
    assert _review(store) is True
    (archived,) = store.lessons("p")
    assert archived["state"] == "archived" and archived["worth"]["look"] == 1
    first = {"with": {"clean": 2, "of": MIN_RUNS}, "without": {"clean": 20, "of": 20}}
    assert archived["worth"]["cells"] == [{"cell": SCOUT_TEST, **first}]
    assert store.offer("p", words, cell=SCOUT_TEST) == [], "no longer offered there"


#: The newest runs one reading of the record held before the record read ``folio.db``
#: (``record.RUNS_READ`` until #2424): what a lesson's counts reach past.
_PAGE_RUNS = 400


@pytest.mark.parametrize("past", ["runs", "proposals", "its own runs"])
def test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, past: str
) -> None:
    """A verdict never rests on a capped read: the overview's lists read the newest
    ``_PAGE_RUNS`` runs and ``record.PROPOSALS_READ`` proposals, a lesson's counts are
    kept from every run as it ends."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    # Before the lesson: 10 runs of its cell, 8 merged as built. After it: 1 of 8.
    for n in range(10):
        _ended(store, _proposal(store), clean=n < 8, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
    # A newer lesson due its first look too, of another cell: both are judged.
    newer = _lesson(store, "Docs: the index was stale", cell="idea/docs/1")
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store, "idea", "docs"), clean=n < 4, held=[newer.id])
    # Then the project moves on: more runs than the page reads, of another cell or of its
    # own (those did not hold it and merged), or more proposals that never ran (the
    # scouts propose far more than is run).
    if past != "proposals":
        later = _proposal(store, "scout") if past == "runs" else _proposal(store)
        for _ in range(_PAGE_RUNS + 1):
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
    runs = store.runs(project="p", limit=_PAGE_RUNS)
    cells = {
        p.id: store_mod.scope(p.source, p.kind, p.level)
        for p in store.proposals(project="p", limit=record.PROPOSALS_READ)
    }
    capped = [run for run in runs if cells.get(run.proposal) == ISSUE_FIX]
    assert _definition(lesson, capped).too_few

    more = _PAGE_RUNS + 1 if past == "its own runs" else 0
    counts = {
        "with": {"clean": 1, "of": MIN_RUNS},
        "without": {"clean": 8 + more, "of": 10 + more},
    }
    shown = {row["id"]: row["worth"] for row in lesson_worth.page(store, store.lesson_rows("p"))}
    assert {side: shown[str(lesson.id)]["now"][side] for side in counts} == counts
    # Its look compares its first 8 runs with the runs opened before the last of them.
    looked = {"with": {"clean": 1, "of": MIN_RUNS}, "without": {"clean": 8, "of": 10}}
    assert _review(store) is True
    states = {row["id"]: (row["state"], row["worth"]) for row in store.lessons("p")}
    assert states[str(lesson.id)][0] == "archived"
    assert {side: states[str(lesson.id)][1][side] for side in looked} == looked
    assert states[str(newer.id)] == ("active", _row(store, newer).worth)
    assert _row(store, newer).worth["verdict"] == "too_few", "judged too: no run without it"


def test_runs_that_end_in_the_same_millisecond_are_all_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    monkeypatch.setattr(store_mod, "now_ms", lambda: 1_000)  # every run ends in this one
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
    later = _proposal(store)
    for _ in range(_PAGE_RUNS + 1):
        _shown(store, later, clean=True, held=[])
    without = _PAGE_RUNS + 1
    counts = {"with": {"clean": 1, "of": MIN_RUNS}, "without": {"clean": without, "of": without}}
    (row,) = lesson_worth.page(store, store.lesson_rows("p"))
    assert {side: row["worth"]["now"][side] for side in counts} == counts
    assert _review(store) is True and store.lessons("p")[0]["state"] == "archived"


def test_a_lesson_is_shown_and_judged_without_reading_a_run_that_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page and the review read the counts kept as runs end (``cell_ends``,
    ``lesson_ends``, ``lesson_runs``, ``run_ends``), never a run's own row, but for the runs
    still under way a look waits for: their cost is the lessons and cells they read and what
    changed, never the history."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(200):  # a long history before the lesson
        _shown(store, _proposal(store), clean=n % 2 == 0, held=[])
    store.add_lesson("p", "Folio missed its goal: tokenizer work kept failing")  # every cell
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
    left = []
    for _ in range(2):  # opened after the last of its 8, still under way
        run = store.open_run(_proposal(store), 2)
        store.offered(run, [])
        left.append(run.id)
    read: list[str] = []
    real = FolioStore._run

    def counted(row: Any) -> Run:
        read.append(str(row[0]))
        return real(row)

    monkeypatch.setattr(FolioStore, "_run", staticmethod(counted))
    asked: list[str] = []
    store._conn.set_trace_callback(asked.append)
    assert _review(store) is True
    lesson_worth.page(store, store.lesson_rows("p", limit=40, archived=20))
    store._conn.set_trace_callback(None)
    assert _row(store, lesson).worth["look"] == 1
    assert sorted(read) == sorted(left), "only the runs under way"
    from_runs = [query for query in asked if re.search(r"\bruns\b", query)]
    assert from_runs and all("state IN" in query for query in from_runs), from_runs
    # The next pass, with no look due: no lesson's runs are looked at.
    asked.clear()
    store._conn.set_trace_callback(asked.append)
    assert _review(store) is False
    store._conn.set_trace_callback(None)
    assert asked and not [query for query in asked if "lesson_runs" in query or "run_ends" in query]


# ------------------------------------------------------------------ the order runs end in


def _merges_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FolioStore, Lesson]:
    """The verifier's case: 40 runs of the lesson's cell before it, 20 merged as built."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(40):
        _shown(store, _proposal(store), clean=n % 2 == 1, held=[])
    return store, _lesson(store, "Parser rewrite: start from scratch")


def test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure ends at once; a change that will merge waits for the person. Counted as they
    ended, the first 8 would all be failures (0 of 8 against 20 of 40, archived). A look
    takes the first 8 opened and waits until each of them has ended."""
    store, lesson = _merges_wait(tmp_path, monkeypatch)
    waiting: list[Run] = []
    for n in range(2 * MIN_RUNS):
        run = store.open_run(_proposal(store), 2)
        store.offered(run, [lesson.id])
        if n % 2:
            waiting.append(store.save_run(run, state="review"))  # waits for the person
        else:
            store.save_run(run, state="failed")  # ends at once
            assert _review(store) is False, "its first 8 have not all ended"
    assert _row(store, lesson).worth == {} and _row(store, lesson).state == "active"
    # The person merges them one by one: the first look waits for the 4 of its first 8.
    for n, run in enumerate(waiting):
        store.save_run(run, state="merged")
        took = _review(store)
        assert took is (n in (3, 7)), n
        if n == 3:
            first = _row(store, lesson).worth
            assert (first["verdict"], first["look"], first["judged_at"]) == ("unclear", 1, 8)
            assert first["with"] == {"clean": 4, "of": 8}
            assert first["without"] == {"clean": 20, "of": 40}
    second = _row(store, lesson).worth
    assert (second["verdict"], second["look"], second["judged_at"]) == ("unclear", 2, 16)
    assert second["with"] == {"clean": 8, "of": 16} and second["without"] == {"clean": 20, "of": 40}
    assert _row(store, lesson).state == "active"


def test_a_run_stopped_before_it_ended_counts_on_neither_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, lesson = _merges_wait(tmp_path, monkeypatch)
    for n in range(MIN_RUNS):
        run = store.open_run(_proposal(store), 2)
        store.offered(run, [lesson.id])
        store.save_run(run, state="stopped" if n == 0 else "merged")
    assert _review(store) is True, "a stopped run is not waited for"
    worth = _row(store, lesson).worth
    assert (worth["judged_at"], worth["open"]) == (MIN_RUNS, 0)
    assert worth["with"] == {"clean": 7, "of": 7}


def test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A change left for weeks does not hold the look back for ever: it counts as merged as
    built when the lesson was in its prompt, and as not merged when it was not. Such a look
    never reads ``better``."""
    store, lesson = _merges_wait(tmp_path, monkeypatch)
    left = store.save_run(store.open_run(_proposal(store), 2), state="review")
    store.offered(left, [])  # without it, still waiting for the person
    for _ in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=True, held=[lesson.id])
    opened = store.run(left.id)
    assert opened is not None
    almost = opened.started_ms + lesson_worth.WAIT_MS - 1
    assert lesson_worth.review(store, "p", almost) is False, "the first look still waits"
    # 8 of 8 with it against 20 of 41, the one waiting counted as not merged: would read
    # better. With a run counted that has not ended, it reads unclear.
    assert lesson_worth.review(store, "p", almost + 1) is True
    worth = _row(store, lesson).worth
    assert (worth["verdict"], worth["open"]) == ("unclear", 1)
    assert worth["with"] == {"clean": 8, "of": 8}
    assert worth["without"] == {"clean": 20, "of": 41}
    assert Worth(8, 8, 20, 41).verdict(1) == "better"


def test_a_look_whose_runs_that_ended_are_too_few_is_spent_whatever_the_open_ones_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counted as the lesson would like them, runs still open could fill a side the runs
    that end may not: one open now may yet be stopped. So a side needs 8 runs that ended,
    and a look short of them is spent, as one short of runs without the lesson is."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(40):  # 30 of 40 merged as built before it
        _shown(store, _proposal(store), clean=n % 4 != 0, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n in range(MIN_RUNS):
        run = store.open_run(_proposal(store), 2)
        store.offered(run, [lesson.id])
        store.save_run(run, state="building" if n < 2 else "failed")
    found = store.look_counts(lesson.id, MIN_RUNS)
    assert found is not None
    assert lesson_worth.review(store, "p", found.last[0] + lesson_worth.WAIT_MS) is True
    worth = _row(store, lesson).worth
    assert (worth["verdict"], worth["open"], worth["with"]) == ("too_few", 2, {"clean": 2, "of": 8})
    assert Worth(2, 8, 30, 40).verdict(1) == "worse", "counted as merged, it would archive"
    assert _row(store, lesson).state == "active" and _row(store, lesson).due == 2 * MIN_RUNS


def test_a_run_whose_prompt_was_not_sent_in_two_weeks_counts_as_a_failure_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, lesson = _merges_wait(tmp_path, monkeypatch)
    stuck = store.open_run(_proposal(store), 2)  # no prompt sent, still building
    for _ in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=True, held=[lesson.id])
    assert lesson_worth.review(store, "p", stuck.started_ms + lesson_worth.WAIT_MS - 1) is False
    assert lesson_worth.review(store, "p", stuck.started_ms + lesson_worth.WAIT_MS) is True
    worth = _row(store, lesson).worth
    assert (worth["open"], worth["without"]) == (1, {"clean": 20, "of": 41})


def test_an_earlier_versions_run_open_two_weeks_counts_as_a_failure_without_a_later_lesson(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier version's run under way at the upgrade kept no record: still open two weeks
    on, it counts at a look as not merged without a lesson written after it started, as the
    lesson would most like it; for a lesson written before it started, on neither side."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(40):
        _shown(store, _proposal(store), clean=n % 2 == 1, held=[])
    before = _lesson(store, "Parser rewrite: an older note")
    carried = store.open_run(_proposal(store), 2)
    store = _counted_again(store)  # an earlier version's run, under way at the upgrade
    after = _lesson(store, "Parser rewrite: start from scratch")
    for _ in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=True, held=[after.id, before.id])
    two_weeks = carried.started_ms + lesson_worth.WAIT_MS
    assert lesson_worth.review(store, "p", two_weeks - 1) is False
    assert lesson_worth.review(store, "p", two_weeks) is True
    assert (_row(store, after).worth["open"], _row(store, after).worth["without"]) == (
        1,
        {"clean": 20, "of": 41},
    )
    assert _row(store, before).worth["open"] == 0


def _before_prompt(store: FolioStore, proposal: Proposal) -> Run:
    """A run that failed before its prompt was sent (its worktree could not be made)."""
    run = store.open_run(proposal, 2)
    return store.save_run(run, state="failed", note="could not make the worktree")


@pytest.mark.parametrize("when", ["before the lesson", "among its runs", "after its runs"])
def test_a_run_that_failed_before_its_prompt_was_sent_counts_on_neither_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """It never reached a coding agent, so it held no lesson: like a stopped run, it counts
    for none, whenever it opened. Its look is the look of the same runs without it."""
    looked = []
    for failing in (False, True):
        store = _store(tmp_path / f"{when}-{failing}")
        _ticking(monkeypatch)
        for n in range(12):
            _shown(store, _proposal(store), clean=n < 6, held=[])
        if failing and when == "before the lesson":
            _before_prompt(store, _proposal(store))
        lesson = _lesson(store, "Parser rewrite: start from scratch")
        for n in range(MIN_RUNS):
            if failing and when == "among its runs" and n == 4:
                _before_prompt(store, _proposal(store))
            _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
        if failing and when == "after its runs":
            _before_prompt(store, _proposal(store))
        assert _review(store) is True
        looked.append((_counts(store, lesson), _row(store, lesson).worth))
        assert store._conn.execute("SELECT COUNT(*) FROM run_ends").fetchone() == (20,)
    assert looked[0] == looked[1]
    assert looked[1][1]["without"] == {"clean": 6, "of": 12}


def test_runs_that_failed_before_their_prompt_do_not_hide_a_worse_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verifier's case: 40 runs before the lesson, 10 of them failed before their prompt
    was sent and 15 of the other 30 merged as built; then 3 of 16 runs with it merge. Held
    to the 30 that reached a coding agent, the second look reads worse."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(40):
        if n < 10:
            _before_prompt(store, _proposal(store))
        else:
            _shown(store, _proposal(store), clean=n % 2 == 1, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n in range(2 * MIN_RUNS):
        _shown(store, _proposal(store), clean=n in (1, 5, 12), held=[lesson.id])
        _review(store)
    worth = _row(store, lesson).worth
    assert (worth["verdict"], worth["look"]) == ("worse", 2)
    assert (worth["with"], worth["without"]) == ({"clean": 3, "of": 16}, {"clean": 15, "of": 30})
    assert _row(store, lesson).state == "archived"


def _life_failing_before_prompts(
    store: FolioStore, rng: random.Random, *, fails: float, merged_with: float
) -> list[str]:
    """One life of a lesson through the store and the review after every run end, as the
    verifier's ``preprompt.py``: 40 runs of its cell before it, then 150; each fails before
    its prompt with chance ``fails``; the others hold the lesson 9 times in 10 and merge as
    built with chance ``merged_with`` with it, 1 in 2 without. The verdicts of its looks."""
    proposal = _proposal(store)
    for _ in range(40):
        if rng.random() < fails:
            _before_prompt(store, proposal)
        else:
            _shown(store, proposal, clean=rng.random() < 0.5, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    verdicts: list[str] = []
    for _ in range(150):
        if rng.random() < fails:
            _before_prompt(store, proposal)
        else:
            held = rng.random() < 0.9
            merged = rng.random() < (merged_with if held else 0.5)
            _shown(store, proposal, clean=merged, held=[lesson.id] if held else [])
        if lesson_worth.review(store, "p", store_mod.now_ms()):
            row = _row(store, lesson)
            verdicts.append(row.worth["verdict"])
            if row.state == "archived":
                break
    return verdicts


@pytest.mark.parametrize("merged_with", [0.5, 0.35])
def test_runs_that_fail_before_their_prompt_neither_hide_a_lesson_nor_flatter_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, merged_with: float
) -> None:
    """One run in five fails before its prompt is sent. Counted without the lesson when
    they came before it, as they were, a lesson that changes nothing read better in 12
    lives of these 100 and a harmful one, 1 in 2 down to 0.35, was archived in 6. Counted
    on neither side: 1 and 23, as when no run fails so (the verifier's 27 and 302 in 1000)."""
    _ticking(monkeypatch)
    rng = random.Random(merged_with * 100)  # noqa: S311 - fixed lives, not a secret
    lives, verdict, found = 100, "better" if merged_with == 0.5 else "worse", 0
    for life in range(lives):
        store = FolioStore(tmp_path / f"life-{life}.db")
        store._conn.execute("PRAGMA synchronous = OFF")  # a life thrown away: no disk syncs
        found += verdict in _life_failing_before_prompts(
            store, rng, fails=0.2, merged_with=merged_with
        )
        store.close()
    if verdict == "better":
        assert found < lives / 10, found
    else:
        assert found >= lives / 10, found


def _ends_meanwhile(store: FolioStore, pending: list[Run]) -> None:
    """The event loop ending runs while Folio's pass reads, as it may between two holds of
    the store's lock: before each read the pass makes, outside a read already under way, the
    next of ``pending`` ends, not merged."""
    depth = [0]
    names = ("lesson_rows", "look_counts", "kept_counts", "cell_ends", "lesson_ends")
    for name in (*names, "runs_under_way", "judge_lesson"):
        real = getattr(store, name)

        def read(*args: Any, _real: Any = real, **kwargs: Any) -> Any:
            if not depth[0] and pending:
                depth[0] += 1
                ended = store.run(pending.pop(0).id)
                assert ended is not None
                store.save_run(ended, state="failed")
                depth[0] -= 1
            depth[0] += 1
            try:
                return _real(*args, **kwargs)
            finally:
                depth[0] -= 1

        setattr(store, name, read)


def _race(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FolioStore, Lesson, list[Run]]:
    """The verifier's race: 6 of 12 runs merged as built before the lesson, 1 of its 8; then
    runs opened after the last of them, with it and without it, still under way."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(12):
        _shown(store, _proposal(store), clean=n < 6, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n in range(MIN_RUNS):
        _shown(store, _proposal(store), clean=n < 1, held=[lesson.id])
    late = []
    for n in range(6):
        run = store.open_run(_proposal(store), 2)
        store.offered(run, [lesson.id] if n in (1, 2, 4) else [])
        late.append(store.save_run(run, state="review"))
    return store, lesson, late


def test_a_look_reads_its_counts_at_one_moment_while_runs_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Folio's pass runs in a worker thread while the event loop ends runs. Read at several
    moments, a run that ended in between was taken from counts that never held it (the
    verifier's "1 of 8 against 6 of 8", archived). Read at one moment, the look is the one
    its runs say: 1 of 8 against 6 of 12, unclear, whatever ends meanwhile."""
    store, lesson, late = _race(tmp_path, monkeypatch)
    _ends_meanwhile(store, late)
    assert _review(store) is True
    assert len(late) < 6, "late runs ended during the pass"
    late.clear()
    worth = _row(store, lesson).worth
    assert (worth["verdict"], worth["with"], worth["without"]) == (
        "unclear",
        {"clean": 1, "of": 8},
        {"clean": 6, "of": 12},
    )
    assert _row(store, lesson).state == "active"


def test_the_page_reads_a_lessons_counts_at_one_moment_while_runs_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, lesson, late = _race(tmp_path, monkeypatch)
    _ends_meanwhile(store, late)
    (row,) = lesson_worth.page(store, [lesson])
    reads, late[:] = 6 - len(late), []
    assert row["worth"]["now"] == _counts(store, lesson).to_json()
    assert reads == 1, "one run ended before the page's one read"


def test_a_run_counts_for_the_lessons_of_its_first_prompt_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run whose chat was lost starts its coding agent again with the lessons of now. That
    prompt is a use of each, not a run with the lessons it adds: which lessons a run counts
    for is fixed by its first prompt, before anything is known of how it goes."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    first = _lesson(store, "Parser rewrite: start from scratch")
    added = _lesson(store, "Parser rewrite: the tokenizer tests failed")
    run = store.open_run(_proposal(store), 2)
    store.offered(run, [first.id])
    store.save_run(run, state="review")
    again = store.run(run.id)
    assert again is not None
    store.offered(again, [added.id])  # its chat was lost: a new prompt, other lessons
    ended = store.save_run(again, state="merged")
    assert ended.data["lessons"] == [first.id]
    assert (_row(store, added).uses, _row(store, added).opened, _order(store, added)) == (1, 0, [])
    assert _counts(store, first) == Worth(1, 1, 0, 0, cells=((ISSUE_FIX, 1, 1, 0, 0),))
    assert _counts(store, added) == Worth(0, 0, 1, 1, cells=((ISSUE_FIX, 0, 0, 1, 1),))
    assert _counts(store, added) == _definition(added, _all_runs(store))


def test_runs_an_earlier_version_wrote_since_are_counted_when_this_one_opens_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opened again after a downgrade, the file has runs an earlier version wrote without
    counting them: the count of writes to ``runs`` (kept by triggers, whatever version
    writes) has moved past the one the counts were kept through, so the file is counted
    again, in the same transaction, whatever its clock said. Opened again with nothing new,
    it is not. An earlier version's runs are read anew, this version's never."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    waiting = store.open_run(_proposal(store), 2)
    store.offered(waiting, [lesson.id])
    store.save_run(waiting, state="review")
    _shown(store, _proposal(store), clean=True, held=[])
    path = store.path
    store.close()
    recounts: list[str] = []
    real = FolioStore._count_ends

    def counted(self: FolioStore) -> None:
        recounts.append(str(self.path))
        real(self)

    monkeypatch.setattr(FolioStore, "_count_ends", counted)
    FolioStore(path).close()
    assert recounts == [], "nothing new: not counted again"
    old = sqlite3.connect(path)  # an earlier version, its clock behind, keeps no counts:
    old.execute(  # it ends this version's run, with the note of a crash
        "UPDATE runs SET state = 'failed', note = ?, updated_ms = 0 WHERE id = ?",
        (_STANDSTILL, waiting.id),
    )
    old.commit()
    old.close()
    again = FolioStore(path)
    assert len(recounts) == 1
    assert again.run(waiting.id).state == "failed", "only its own runs read anew"  # type: ignore[union-attr]
    assert _counts(again, lesson) == Worth(0, 1, 1, 1, cells=((ISSUE_FIX, 0, 1, 1, 1),))
    assert _counts(again, lesson) == _definition(lesson, _all_runs(again))
    again.close()
    old = sqlite3.connect(path)  # then it runs ones of its own: one fails as a crash, one merges
    for name, state, note in (("crashed", "failed", _STANDSTILL), ("merged", "merged", "")):
        old.execute(
            "INSERT INTO runs (id, proposal, project, state, note, started_ms, updated_ms, cell)"
            " SELECT ?, proposal, project, ?, ?, 0, 0, cell FROM runs WHERE id = ?",
            (name, state, note, waiting.id),
        )
    old.commit()
    old.close()
    again = FolioStore(path)
    assert len(recounts) == 2
    assert again.run("crashed").state == "stopped", "an earlier version's crash"  # type: ignore[union-attr]
    assert _counts(again, lesson) == Worth(0, 1, 2, 2, cells=((ISSUE_FIX, 0, 1, 2, 2),))
    assert _counts(again, lesson) == _definition(lesson, _all_runs(again))
    again.close()
    FolioStore(path).close()
    assert len(recounts) == 2


def test_a_run_that_started_as_its_lesson_was_written_counts_the_same_kept_and_counted_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One order: a lesson written in the millisecond a run started counts as written first,
    when the run ends (``_add_end``), when the lesson is written (``add_lesson``) and when a
    file from before is counted (``old_counts``). An earlier version's runs with no record,
    one started that millisecond and one the millisecond before, both under way when this
    version first counts the file and ended after."""
    clock = [store_mod.now_ms()]
    monkeypatch.setattr(store_mod, "now_ms", lambda: clock[0])
    store = _store(tmp_path)
    clock[0] += 10
    proposal = _proposal(store)
    before = store.open_run(proposal, 2)  # a millisecond before the lesson
    clock[0] += 1
    tied = store.open_run(proposal, 2)  # the millisecond the lesson is written
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    assert tied.started_ms == lesson.ts_ms
    clock[0] += 5
    again = _counted_again(store)
    assert not any(run.keeps_record for run in _all_runs(again)), "an earlier version's runs"
    for run in (before, tied):
        now = again.run(run.id)
        assert now is not None
        again.save_run(now, state="failed")
    kept = _counts(again, lesson)
    assert kept == Worth(0, 0, 0, 1, cells=((ISSUE_FIX, 0, 0, 0, 1),))
    assert kept == _definition(lesson, _all_runs(again))
    assert _counts(_counted_again(again), lesson) == kept


def _life_with_waits(store: FolioStore, rng: random.Random, *, wait: float) -> bool:
    """One life of a lesson that makes no difference, through the store and the review after
    every run end: 40 runs of its cell before it, then 100 runs, 9 in 10 of them holding it,
    each merging as built with chance 1/2. A failure ends at once; a run that will merge
    waits for the person, ``wait`` runs on average. True when it was archived."""
    proposal = _proposal(store)
    for _ in range(40):
        _shown(store, proposal, clean=rng.random() < 0.5, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    pending: list[tuple[float, int, Run, str]] = []
    for slot in itertools.count():
        if slot < 100:
            run = store.open_run(proposal, 2)
            store.offered(run, [lesson.id] if rng.random() < 0.9 else [])
            merged = rng.random() < 0.5
            waits = rng.expovariate(1 / wait) if merged else 0.0
            heapq.heappush(pending, (slot + waits, slot, run, "merged" if merged else "failed"))
        elif not pending:
            return False
        while pending and (pending[0][0] <= slot or slot >= 100):
            _, _, ended, state = heapq.heappop(pending)
            store.save_run(ended, state=state)
            lesson_worth.review(store, "p", store_mod.now_ms())
            if _row(store, lesson).state == "archived":
                return True
    return False


@pytest.mark.parametrize("wait", [8.0, 20.0])
def test_a_harmless_lesson_stays_under_the_bound_when_merges_wait_for_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wait: float
) -> None:
    """Merges wait 8 or 20 runs for the person while failures end at once: counted as runs
    ended, a lesson that makes no difference was archived in about 12 and 31 lives of 100.
    Taken in the order its runs opened, its lives stay under the 1 in 10 a life's bars add
    up to."""
    _ticking(monkeypatch)
    rng = random.Random(int(wait))  # noqa: S311 - fixed lives, not a secret
    lives, archived = 200, 0
    for life in range(lives):
        store = FolioStore(tmp_path / f"life-{life}.db")
        store._conn.execute("PRAGMA synchronous = OFF")  # a life thrown away: no disk syncs
        archived += _life_with_waits(store, rng, wait=wait)
        store.close()
    assert archived < lives / 10, archived


# ------------------------------------------------------------------ one cell per run


def test_a_run_keeps_the_cell_it_was_started_in(tmp_path: Path) -> None:
    """A run's cell is written when it opens and never moves: the lessons it is counted for,
    the record of its kind of work, the choice and the level all read it, also after the
    counter-check changed its proposal's kind and level."""
    store = _store(tmp_path)
    proposal = _proposal(store)  # issue/fix/1
    lesson = _lesson(store, "Parser rewrite: start from scratch", cell=SCOUT_FIX)
    run = store.open_run(proposal, 2)
    # The counter-check of an idea can come back after its run started, with another kind
    # and level (``loop._critique``): the proposal changes, the run does not.
    store.update_proposal(proposal.id, level=3, kind="feature")
    store.offered(run, [lesson.id])
    store.save_run(run, state="merged")
    store.add_lesson("p", "Parser: the person changed it before merging", run=run.id)
    moved = store.proposal(proposal.id)
    assert moved is not None and (moved.kind, moved.level) == ("feature", 3)

    kept = store.run(run.id)
    assert kept is not None and kept.cell == ISSUE_FIX
    taught, shown = store.lesson_rows("p", limit=2)
    assert shown.shown_in == (ISSUE_FIX,) and taught.cell == ISSUE_FIX
    (row,) = [
        r for r in lesson_worth.page(store, store.lesson_rows("p")) if r["id"] == str(shown.id)
    ]
    assert row["worth"]["now"]["cells"] == [
        {"cell": ISSUE_FIX, "with": {"clean": 1, "of": 1}, "without": {"clean": 0, "of": 0}}
    ]
    # The record and the choice file it in the cell it was started in, the level reads that
    # cell's level, and the record GET /api/folio carries says the same.
    found = record.cells(store, "p")
    assert list(found) == [("issue", "fix", 1)]
    (cell,) = record.to_json(found, store.proposals(project="p"), {}, store_mod.now_ms())["cells"]
    assert (cell["source"], cell["kind"], cell["level"], cell["clean"]) == ("issue", "fix", 1, 1)
    assert kept.level == 1
    assert capability.level(capability.last_runs(store, "p"))["clean"] == 1
    assert found.get(record.cell_of(moved)) is None, "nothing ran in its new cell"
    # A run the proposal starts now is of its new cell.
    again = store.open_run(moved, 2)
    assert again.cell == "issue/feature/3" and again.level == 3


async def test_get_api_folio_files_a_run_in_the_cell_it_was_started_in(
    world: World, tmp_path: Path
) -> None:
    key = await _project(world, tmp_path)
    (proposal,) = world.store.proposals(project=key)
    run = world.store.open_run(proposal, 2)
    world.store.update_proposal(proposal.id, level=2, kind="fix")  # after the run opened
    world.store.save_run(run, state="merged")

    page = await world.folio.overview()
    (known,) = [known for known in page["record"] if known["project"] == key]
    (cell,) = known["cells"]
    assert (cell["source"], cell["kind"], cell["level"]) == ("scout", "feature", 1)
    assert [entry["id"] for entry in cell["last"]] == [run.id]
    (shown,) = [entry for entry in page["runs"] if entry["id"] == run.id]
    assert shown["state"] == "merged"


async def test_the_record_names_a_run_whose_proposal_is_older_than_the_proposals_it_reads(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await _project(world, tmp_path)
    (proposal,) = world.store.proposals(project=key)
    _ticking(monkeypatch)  # every later proposal is newer than it
    run = world.store.save_run(world.store.open_run(proposal, 2), state="merged")
    for n in range(record.PROPOSALS_READ):  # the scouts propose far more than is run
        world.store.add_proposal(
            Proposal(
                id="",
                project=key,
                source="scout",
                kind="test",
                title=f"Cover branch {n}",
                prompt="Add a test.",
                dedupe=f"branch-{n}",
            )
        )
    project = world.store.project(key)
    assert project is not None
    known = world.folio._learned(project, store_mod.now_ms())  # noqa: SLF001 - what the page reads
    (cell,) = known["record"]["cells"]
    assert [entry["id"] for entry in cell["last"]] == [run.id]
    assert [(named.id, title) for named, title in known["named_runs"]] == [
        (run.id, "Add a mul function")
    ]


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


# ------------------------------------------------------------------ GET /api/folio


async def test_get_api_folio_shows_an_archived_lesson_with_its_counts(
    world: World, tmp_path: Path
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    world.store.add_lesson(key, "Add a mul function: write the tests last", cell="scout/feature/1")
    _archive(world.store, lesson.id, lesson_worth._judged(Worth(1, 9, 6, 9), 1), 77)

    page = await world.folio.overview()
    shown = {row["id"]: row for row in page["lessons"]}
    assert str(lesson.id) in shown, "the archived lesson is listed"
    archived = shown[str(lesson.id)]
    assert archived["state"] == "archived" and archived["archived_ms"] == 77
    assert (archived["worth"]["verdict"], archived["worth"]["look"]) == ("worse", 1)
    assert archived["worth"]["with"] == {"clean": 1, "of": 9}
    assert archived["worth"]["without"] == {"clean": 6, "of": 9}
    assert archived["worth"]["next"] == 0, "an archived lesson is never judged again"
    (active,) = [row for row in page["lessons"] if row["state"] == "active"]
    # An active one before its first look: too few runs to say, its counts as they stand.
    nothing = {"with": {"clean": 0, "of": 0}, "without": {"clean": 0, "of": 0}, "cells": []}
    assert active["worth"] == {
        "verdict": "too_few",
        "look": 0,
        "judged_at": 0,
        "open": 0,
        **nothing,
        "needed": MIN_RUNS,
        "now": nothing,
        "next": MIN_RUNS,
    }
    assert active["uses"] == 0 and active["cell"] == "scout/feature/1"


async def test_get_api_folio_shows_an_archived_lesson_behind_more_newer_lessons_than_it_lists(
    world: World, tmp_path: Path
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    _archive(world.store, lesson.id, lesson_worth._judged(Worth(1, 9, 6, 9), 1), 77)
    # A lesson is archived only after many runs with it: by then many newer lessons exist.
    for n in range(lesson_worth.LISTED + 5):
        world.store.add_lesson(key, f"Note {n}: the calc tests were slow", cell="scout/feature/1")

    page = await world.folio.overview()
    shown = {row["id"]: row for row in page["lessons"]}
    assert str(lesson.id) in shown, "the archived lesson is listed"
    archived = shown[str(lesson.id)]
    assert archived["state"] == "archived" and archived["archived_ms"] == 77
    assert archived["worth"]["with"] == {"clean": 1, "of": 9}
    assert archived["worth"]["without"] == {"clean": 6, "of": 9}
    # The newest are listed as before, and the active lessons older than them are not.
    active = [row for row in page["lessons"] if row["state"] == "active"]
    assert len(active) == lesson_worth.LISTED
    assert "Note 4: the calc tests were slow" not in {row["text"] for row in active}


async def test_get_api_folio_names_the_last_look_and_keeps_its_verdict_until_the_next(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, lesson = await _one_run(world, tmp_path)
    _ticking(monkeypatch)  # each run opened a millisecond after the one before
    (proposal,) = world.store.proposals(project=key)

    def ended(*, held: bool, clean: bool) -> None:
        run = world.store.open_run(proposal, 2)
        world.store.offered(run, [lesson.id] if held else [])
        world.store.save_run(run, state="merged" if clean else "failed")

    for n in range(MIN_RUNS):
        ended(held=False, clean=n < 4)
        ended(held=True, clean=n < 3)
    world.folio.learn()  # the first look: 3 of 8 against 4 of 8, unclear
    for _ in range(5):
        ended(held=True, clean=False)  # 3 of 13 now; the next look waits for 16

    async def shown() -> dict[str, Any]:
        page = await world.folio.overview()
        (row,) = [row for row in page["lessons"] if row["id"] == str(lesson.id)]
        return dict(row["worth"])

    worth = await shown()
    assert (worth["verdict"], worth["look"], worth["judged_at"], worth["next"]) == (
        "unclear",
        1,
        8,
        16,
    )
    assert worth["with"] == {"clean": 3, "of": 8} and worth["without"] == {"clean": 4, "of": 8}
    assert worth["now"]["with"] == {"clean": 3, "of": 13}
    assert worth["now"]["without"] == {"clean": 4, "of": 8}
    # A project Folio no longer looks after keeps its lessons' counts on the page.
    world.store.set_project(key, choice="off")
    assert await shown() == worth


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

    shown = {row["text"][:6]: row for row in lesson_worth.page(store, store.lesson_rows("p"))}
    assert shown["Parser"]["shown_in"] == [ISSUE_FIX, SCOUT_FIX]
    parser = shown["Parser"]["worth"]["now"]
    assert parser["with"] == {"clean": 3, "of": 5}
    assert parser["without"] == {"clean": 2, "of": 5}
    assert parser["cells"] == [
        {"cell": ISSUE_FIX, "with": {"clean": 1, "of": 3}, "without": {"clean": 2, "of": 2}},
        {"cell": SCOUT_FIX, "with": {"clean": 2, "of": 2}, "without": {"clean": 0, "of": 3}},
    ]
    # A lesson of the whole project counts every cell, the failed run it never came from too.
    assert shown["Folio "]["worth"]["now"]["with"] == {"clean": 3, "of": 9}
    assert shown["Folio "]["worth"]["now"]["without"] == {"clean": 2, "of": 6}
    assert [cell["cell"] for cell in shown["Folio "]["worth"]["now"]["cells"]] == [
        "idea/fix/1",
        ISSUE_FIX,
        SCOUT_FIX,
    ]


def _is_module(name: str) -> bool:
    """Is ``name`` a module of ``dodaios`` (``from x import name``), not a name in one?"""
    try:
        return name.startswith("dodaios.") and importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:  # a name inside a module that is no package: not a module
        return False


def _imports(node: ast.AST, package: str) -> list[str]:
    """The ``dodaios`` modules one import statement names."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
        return [
            f"{base}.{alias.name}" if _is_module(f"{base}.{alias.name}") else base
            for alias in node.names
        ]
    return []


def _reads_through(name: str) -> set[str]:
    """The ``dodaios`` modules ``name`` imports as it loads, and for a Folio module also those
    it imports inside a function (the store reads the record only when a run is written).
    Read from the module's source as the import system finds it, so a mutated copy of
    ``dodaios/folio`` is read as planted, and nothing is imported to find out."""
    spec = importlib.util.find_spec(name)
    assert spec is not None and spec.origin, name
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    package = name if spec.submodule_search_locations is not None else name.rpartition(".")[0]
    nodes = ast.walk(tree) if name.startswith("dodaios.folio.") else _loaded(tree.body)
    found = {n for node in nodes for n in _imports(node, package)}
    return {n for n in found if n.startswith("dodaios.") and n != name}


def _loaded(body: list[ast.stmt]) -> list[ast.stmt]:
    """The statements of a module that run as it loads: its top level, and the blocks of its
    ``try`` and ``if`` there, but for ``if TYPE_CHECKING``."""
    found: list[ast.stmt] = []
    for node in body:
        found.append(node)
        if isinstance(node, ast.Try):
            found += _loaded([*node.body, *node.orelse, *node.finalbody])
            for handler in node.handlers:
                found += _loaded(handler.body)
        elif isinstance(node, ast.If) and "TYPE_CHECKING" not in ast.unparse(node.test):
            found += _loaded([*node.body, *node.orelse])
    return found


def test_no_self_change_can_edit_anything_a_lesson_is_measured_with() -> None:
    seen: set[str] = set()
    todo = [lesson_worth.__name__]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(_reads_through(name))
    # By module name, not by file: the same wherever the package was loaded from.
    specs = {name: importlib.util.find_spec(name) for name in seen}
    paths = {
        name.replace(".", "/")
        + ("/__init__.py" if spec is not None and spec.submodule_search_locations else ".py")
        for name, spec in specs.items()
    }
    # What a prompt held and what the counts are, read through the store; what a settled
    # and a clean end are, which the store counts by, through the record; and the policy
    # the record reads its spans by (a lesson's yardstick reads none of it).
    assert {"dodaios/folio/record.py", "dodaios/folio/store.py", "dodaios/folio/policy.py"} <= paths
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


def _forget_the_counts(path: Path) -> None:
    """Make ``path`` a file from before lessons were counted as runs end."""
    old = sqlite3.connect(path)
    for table in ("cell_ends", "lesson_ends", "lesson_runs", "run_ends"):
        old.execute(f"DROP TABLE {table}")
    old.execute("DELETE FROM meta WHERE key LIKE 'lessons_counted%'")
    old.execute("ALTER TABLE runs DROP COLUMN keeps_record")
    old.execute("UPDATE lessons SET opened = 0")
    old.commit()
    old.close()


def test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "folio.db"
    store = FolioStore(path)
    _ticking(monkeypatch)
    _history(store, random.Random(48), 300)  # noqa: S311 - fixed histories, not a secret
    store.close()
    _forget_the_counts(path)

    for _ in range(2):  # and the second time it opens, nothing more happens
        again = FolioStore(path)
        history = _all_runs(again)
        lessons = again.lesson_rows("p", limit=None)
        assert len(lessons) > 10 and any(lesson.opened >= MIN_RUNS for lesson in lessons)
        now, looked = store_mod.now_ms(), 0
        WAIT = lesson_worth.WAIT_MS  # noqa: N806 - the constant, for short
        for lesson in lessons:
            assert _counts(again, lesson) == _definition(lesson, history), lesson
            assert _order(again, lesson) == [run.id for run in _opened_with(lesson, history)]
            assert lesson.opened == len(_opened_with(lesson, history))
            # Its looks too, on an earlier version's runs: those with no record count by it.
            cells = set(lesson.applies_in) or set(again.cell_ends("p"))
            for size, at in itertools.product((MIN_RUNS, 2 * MIN_RUNS), (now, now + WAIT)):
                if lesson.opened >= size:
                    want = _look_definition(lesson, history, size, cells, at)
                    assert _taken(again, lesson, size, at) == want, (lesson, size)
                    looked += want is not None
        assert looked >= 3
        again.close()


def test_a_file_from_before_lessons_had_a_cell_takes_it_from_their_runs(tmp_path: Path) -> None:
    path = tmp_path / "folio.db"
    store = FolioStore(path)
    run = store.save_run(store.open_run(_proposal(store, "scout", "docs"), 2), state="merged")
    later = store.open_run(_proposal(store, "scout", "docs"), 2)
    store.close()
    # As main wrote it: runs without their cell, lessons without cell, uses, state and
    # counts, and no table of counts.
    old = sqlite3.connect(path)
    for table in ("cell_ends", "lesson_ends", "lesson_runs", "run_ends"):
        old.execute(f"DROP TABLE {table}")
    old.execute("DELETE FROM meta WHERE key LIKE 'lessons_counted%'")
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
        "INSERT INTO lessons (project, run, ts_ms, text) VALUES ('p', ?, ?, 'Docs: it failed')",
        (run.id, later.started_ms + 1),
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
        # Its runs are counted: the run it came from left out, the one without a cell and
        # the one still under way nowhere.
        assert again.cell_ends("p") == {"scout/docs/1": (1, 1, 0, 0)}
        history = _all_runs(again)
        for lesson in again.lesson_rows("p", limit=None):
            assert _counts(again, lesson) == _definition(lesson, history)
        again.close()
    # The run still under way ends later: counted for both as it ends.
    again = FolioStore(path)
    again.save_run(again.run(later.id), state="merged")  # type: ignore[arg-type]
    assert again.cell_ends("p") == {"scout/docs/1": (2, 2, 0, 0)}
    docs, goal = sorted(again.lesson_rows("p"), key=lambda lesson: lesson.cell, reverse=True)
    # It started before the lesson and no record of its prompt was kept: without it. The
    # lesson of the missed goal is older than every run, so they count for it on no side.
    assert _counts(again, docs) == Worth(0, 0, 1, 1, cells=(("scout/docs/1", 0, 0, 1, 1),))
    assert _counts(again, goal) == Worth()


#: The run columns each earlier version kept: ``main`` before both #2418 and #2424, and
#: ``#2424`` (the cell, the level and how a run ended, but no ``keeps_record``).
_RUN_COLUMNS_LACKED: dict[str, tuple[str, ...]] = {
    "main": ("keeps_record", "cell", "level", "corrected", "nudges"),
    "#2424": ("keeps_record",),
}


def _drop_run_columns(old: sqlite3.Connection, version: str) -> None:
    """Take from ``runs`` the columns ``version`` did not keep, with the indexes over them."""
    have = {str(row[1]) for row in old.execute("PRAGMA table_info(runs)")}
    lacked = [column for column in _RUN_COLUMNS_LACKED[version] if column in have]
    for (name,) in old.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'runs'"
        " AND sql IS NOT NULL"
    ).fetchall():
        sql = old.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
        if any(re.search(rf"\b{column}\b", sql.split("(", 1)[1]) for column in lacked):
            old.execute(f"DROP INDEX {name}")
    for column in lacked:
        old.execute(f"ALTER TABLE runs DROP COLUMN {column}")


def _old_file(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``folio.db`` as ``origin/main`` writes it: runs without their cell, lessons with
    only the columns main has, no counts, and runs whose notes an earlier version wrote."""
    store = FolioStore(path)
    _ticking(monkeypatch)
    _history(store, random.Random(7), 250)  # noqa: S311 - a fixed history, not a secret
    proposal = _proposal(store)
    for note in (
        "the coding agent changed nothing: it was done",
        "no progress after 2 follow-up orders: the turn ended with an error: 500",
    ):
        store.save_run(store.open_run(proposal, 2), state="failed", note=note)
    store.close()
    old = sqlite3.connect(path)
    for table in ("cell_ends", "lesson_ends", "lesson_runs", "run_ends"):
        old.execute(f"DROP TABLE {table}")
    old.execute("DELETE FROM meta WHERE key LIKE 'lessons_counted%' OR key = 'runs_written'")
    for name in ("runs_written_by_insert", "runs_written_by_update"):
        old.execute(f"DROP TRIGGER {name}")
    for name in ("lessons_run", "lessons_written"):
        old.execute(f"DROP INDEX {name}")
    _drop_run_columns(old, "main")
    old.execute("ALTER TABLE lessons RENAME TO lessons_now")
    old.execute(
        "CREATE TABLE lessons (id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,"
        " run TEXT NOT NULL DEFAULT '', ts_ms INTEGER NOT NULL, text TEXT NOT NULL,"
        " kind TEXT NOT NULL DEFAULT 'warning', finding TEXT NOT NULL DEFAULT '')"
    )
    old.execute(
        "INSERT INTO lessons SELECT id, project, run, ts_ms, text, kind, finding FROM lessons_now"
    )
    old.execute("DROP TABLE lessons_now")
    old.commit()
    old.close()


def _dump(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Everything the migration writes, as it stands in ``path``."""
    db = sqlite3.connect(path)
    queries = {
        "runs": "SELECT id, state, note, cell, level, corrected, nudges FROM runs ORDER BY id",
        "lessons": "SELECT * FROM lessons ORDER BY id",
        "cell_ends": "SELECT * FROM cell_ends ORDER BY project, cell",
        "lesson_ends": "SELECT * FROM lesson_ends ORDER BY lesson, cell",
        "lesson_runs": "SELECT * FROM lesson_runs ORDER BY lesson, started_ms, run",
        "run_ends": "SELECT * FROM run_ends ORDER BY project, started_ms, run",
        "meta": "SELECT * FROM meta ORDER BY key",
        "triggers": "SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name",
    }
    found = {name: db.execute(query).fetchall() for name, query in queries.items()}
    db.close()
    return found


class _BrokenOff:
    """A connection that fails the first statement holding ``at``, as a full disk, a lock
    or a crash would at that point of the migration."""

    def __init__(self, conn: sqlite3.Connection, at: str) -> None:
        self._conn, self._at = conn, at

    def _check(self, sql: str) -> None:
        if self._at and self._at in sql:
            self._at = ""
            raise sqlite3.OperationalError("disk I/O error (broken off on purpose)")

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        self._check(sql)
        return self._conn.execute(sql, *args)

    def executemany(self, sql: str, rows: Any) -> sqlite3.Cursor:
        self._check(sql)
        return self._conn.executemany(sql, rows)

    def commit(self) -> None:
        self._check("COMMIT")
        self._conn.commit()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@pytest.mark.parametrize(
    "at",
    [
        "ALTER TABLE runs ADD COLUMN cell",
        "UPDATE runs SET cell",
        "ALTER TABLE runs ADD COLUMN level",
        "UPDATE runs SET level",
        "CREATE INDEX IF NOT EXISTS runs_level",
        "ALTER TABLE runs ADD COLUMN corrected",
        "UPDATE runs SET corrected",
        "CREATE INDEX IF NOT EXISTS runs_ends",
        "ALTER TABLE runs ADD COLUMN keeps_record",
        "ALTER TABLE lessons ADD COLUMN",
        "UPDATE lessons SET cell",
        "UPDATE runs SET state = 'declined'",
        "UPDATE runs SET state = 'stopped'",
        "CREATE TRIGGER IF NOT EXISTS goals_keep_their_end",
        "DELETE FROM cell_ends",
        "INSERT INTO cell_ends",
        "INSERT INTO lesson_ends",
        "INSERT OR IGNORE INTO lesson_runs",
        "UPDATE lessons SET opened",
        "INSERT INTO meta",
        "COMMIT",
    ],
)
def test_a_migration_broken_off_anywhere_is_done_whole_on_the_next_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at: str
) -> None:
    old = tmp_path / "old.db"
    _old_file(old, monkeypatch)
    clean, broken = tmp_path / "clean.db", tmp_path / "broken.db"
    shutil.copy(old, clean)
    shutil.copy(old, broken)
    opened = store_mod.now_ms() + 1
    monkeypatch.setattr(store_mod, "now_ms", lambda: opened)  # both first counted then
    FolioStore(clean).close()
    connect = sqlite3.connect
    monkeypatch.setattr(
        store_mod.sqlite3, "connect", lambda *args, **kw: _BrokenOff(connect(*args, **kw), at)
    )
    with pytest.raises(sqlite3.OperationalError, match="broken off on purpose"):
        FolioStore(broken)
    monkeypatch.setattr(store_mod.sqlite3, "connect", connect)
    # Nothing of it was kept: no column it adds, no count, no mark that it is done.
    db = sqlite3.connect(broken)
    assert "cell" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    assert "opened" not in {row[1] for row in db.execute("PRAGMA table_info(lessons)")}
    assert db.execute("SELECT COUNT(*) FROM cell_ends").fetchone() == (0,)
    assert db.execute("SELECT 1 FROM meta WHERE key = 'lessons_counted_through'").fetchone() is None
    assert "keeps_record" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    db.close()

    reopened = FolioStore(broken)
    reopened.close()
    assert _dump(broken) == _dump(clean)
    again = FolioStore(broken)
    history = _all_runs(again)
    assert sum(bool(run.cell) for run in history) > 50
    for lesson in again.lesson_rows("p", limit=None):
        assert _counts(again, lesson) == _definition(lesson, history), lesson
        assert _order(again, lesson) == [run.id for run in _opened_with(lesson, history)]
    again.close()


# ------------------------------------------------------------------ the counts follow the table

#: The note this version's supervisor writes when a standstill's last turn ended in an error of
#: the coding CLI but not all of them did: a failure, not a crash (``supervisor._spent``).
_STANDSTILL = (
    f"no progress after {supervisor.MAX_STALE} follow-up orders: "
    f"{supervisor.TURN_ERROR}connection reset"
)


def _kept_tables(conn: sqlite3.Connection) -> dict[str, list[tuple[Any, ...]]]:
    """The counts a file keeps, rows of nothing but zeros left out (a count taken back)."""
    queries = {
        "cell_ends": "SELECT * FROM cell_ends ORDER BY project, cell",
        "lesson_ends": "SELECT * FROM lesson_ends ORDER BY lesson, cell",
        "run_ends": "SELECT * FROM run_ends ORDER BY project, started_ms, run",
        "lesson_runs": "SELECT * FROM lesson_runs ORDER BY lesson, started_ms, run",
        "opened": "SELECT id, opened FROM lessons ORDER BY id",
    }
    found = {}
    for name, query in queries.items():
        rows = conn.execute(query).fetchall()
        found[name] = [
            row
            for row in rows
            if name in ("run_ends", "lesson_runs", "opened")
            or any(v for v in row if isinstance(v, int) and not isinstance(v, bool))
        ]
    return found


def _recounted(store: FolioStore, tmp_path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """The counts a recount of the table ``store`` holds now gives: a copy of the file whose
    mark of kept counts is taken away, opened by this version."""
    copy = tmp_path / f"recount-{len(list(tmp_path.glob('recount-*')))}.db"
    conn = sqlite3.connect(copy)
    store._conn.backup(conn)
    conn.execute("DELETE FROM meta WHERE key = 'lessons_counted_through'")
    conn.commit()
    conn.close()
    again = FolioStore(copy)
    counted = _kept_tables(again._conn)
    again.close()
    return counted


def test_a_failure_this_version_saved_with_a_crash_like_note_stays_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verifier's case: a standstill whose last turn ended in an error of the coding CLI
    fails with a note an earlier version wrote for a crash. Reading it as a crash, each open
    made it stopped behind the kept counts, and a look archived a lesson on 1 of 8 against 9
    of 12 where its own runs said too few. This version's failure stays a failure; only an
    earlier version's runs are read anew, once, as the file is counted."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    for n in range(12):
        _shown(store, _proposal(store), clean=n < 9, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    crashed = []
    for n in range(MIN_RUNS):
        run = store.open_run(_proposal(store), 2)
        store.offered(run, [lesson.id])
        if n < 3:
            crashed.append(store.save_run(run, state="failed", note=_STANDSTILL).id)
        else:
            store.save_run(run, state="merged" if n == 3 else "failed")
    before = _kept_tables(store._conn)
    path = store.path
    store.close()
    again = FolioStore(path)  # the app starts again
    assert {again.run(run).state for run in crashed} == {"failed"}  # type: ignore[union-attr]
    assert _kept_tables(again._conn) == before == _recounted(again, tmp_path)
    assert _review(again) is True
    worth = _row(again, lesson).worth
    assert (worth["verdict"], worth["with"]) == ("worse", {"clean": 1, "of": 8})


@pytest.mark.parametrize("skew", [1_000_000_000, -1_000_000_000])
def test_which_runs_are_an_earlier_versions_needs_no_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skew: int
) -> None:
    """Whether a run is this version's is written on it as it opens (``keeps_record``), not
    read off a clock: a clock ahead or behind when the file is first counted changes
    nothing. A run that failed before its prompt stays on neither side."""
    real = store_mod.now_ms
    monkeypatch.setattr(store_mod, "now_ms", lambda: real() + skew)
    store = _store(tmp_path)  # first counted with the clock off
    monkeypatch.setattr(store_mod, "now_ms", real)
    _ticking(monkeypatch)
    _before_prompt(store, _proposal(store))
    _shown(store, _proposal(store), clean=True, held=[])
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    assert _counts(store, lesson) == Worth(0, 0, 1, 1, cells=((ISSUE_FIX, 0, 0, 1, 1),))
    assert _kept_tables(store._conn) == _recounted(store, tmp_path)


#: The ends a run of the property below comes to, as ``save_run`` writes them.
_ENDS: dict[str, dict[str, Any]] = {
    "merged": {"state": "merged"},
    "corrected": {"state": "merged", "corrected": True},
    "failed": {"state": "failed"},
    "standstill": {"state": "failed", "note": _STANDSTILL},
    "closed": {"state": "closed"},
    "declined": {"state": "declined"},
    "stopped": {"state": "stopped"},
    "review": {"state": "review"},
}
_STEP = st.one_of(
    st.tuples(st.just("lesson"), st.integers(0, 1)),
    st.tuples(
        st.just("run"), st.integers(0, 1), st.sampled_from(["none", "without", "with", "both"])
    ),
    st.tuples(st.just("end"), st.integers(0, 9), st.sampled_from(sorted(_ENDS))),
    st.tuples(st.just("reopen")),
    st.tuples(st.just("recount")),
    st.tuples(
        st.just("earlier"),
        st.sampled_from(["merges", "fails", "crashes", "ends"]),
        st.integers(0, 9),
        st.sampled_from(["main", "#2424"]),
    ),
)


def _earlier_version_writes(path: Path, what: str, which: int, version: str) -> None:
    """An earlier version (a downgrade, ``version`` as in :data:`_RUN_COLUMNS_LACKED`)
    writes ``runs`` with its clock behind and keeps no counts, and none of the columns it
    did not have: it opens a run of its own that merges (corrected when ``which`` is even),
    fails, or fails as a crash, or it ends a run that was under way, as a crash after two
    follow-up orders."""
    old = sqlite3.connect(path)
    kept = version != "main"  # #2424 keeps the cell, the level and how a run ended
    if what == "ends":
        open_ = old.execute(
            "SELECT id FROM runs WHERE state IN ('building', 'review') ORDER BY id"
        ).fetchall()
        if open_:
            ending = open_[which % len(open_)][0]
            old.execute(
                "UPDATE runs SET state = 'failed', note = ?, updated_ms = 1,"
                " data = json_set(data, '$.nudges', 2) WHERE id = ?",
                (_STANDSTILL, ending),
            )
            if kept:
                old.execute("UPDATE runs SET nudges = 2 WHERE id = ?", (ending,))
    else:
        state, note = {"merges": ("merged", ""), "fails": ("failed", "")}.get(
            what, ("failed", _STANDSTILL)
        )
        data = {"corrected": what == "merges" and which % 2 == 0, "nudges": which % 3}
        ident = f"old{which}-{store_mod.new_id()}"
        old.execute(
            "INSERT INTO runs (id, proposal, project, state, note, data, started_ms, updated_ms)"
            " SELECT ?, id, project, ?, ?, ?, 1, 1 FROM proposals ORDER BY id LIMIT 1",
            (ident, state, note, json.dumps(data)),
        )
        if kept:
            old.execute(
                "UPDATE runs SET cell = (SELECT source || '/' || kind || '/' || level FROM"
                " proposals WHERE id = runs.proposal), level = (SELECT level FROM proposals"
                " WHERE id = runs.proposal), corrected = ?, nudges = ? WHERE id = ?",
                (int(data["corrected"]), data["nudges"], ident),
            )
    old.commit()
    old.close()


def _runs_as_kept(store: FolioStore) -> list[tuple[Any, ...]]:
    """Every run's cell, level and how it ended as its columns hold them, beside what they
    should be: its proposal's cell (when it has a proposal), that cell's level, and its data
    read as ``store_mod.corrected`` and ``store_mod.nudges`` read it."""
    found = []
    for row in store._conn.execute(
        "SELECT runs.id, runs.cell, runs.level, runs.corrected, runs.nudges, runs.data,"
        " p.source || '/' || p.kind || '/' || p.level FROM runs"
        " LEFT JOIN proposals p ON p.id = runs.proposal ORDER BY runs.id"
    ):
        data = json.loads(row[5])
        cell = row[6] or ""
        level = store_mod.cell_parts(cell)
        wanted = (
            cell,
            level[2] if level else 1,
            int(store_mod.corrected(data)),
            store_mod.nudges(data),
        )
        found.append((row[0], tuple(row[1:5]), wanted))
    return found


@settings(max_examples=60, derandomize=True, database=None, deadline=None)
@given(
    from_main=st.sampled_from(["", *sorted(_RUN_COLUMNS_LACKED)]),
    steps=st.lists(_STEP, min_size=4, max_size=22),
    seed=st.integers(),
)
def test_the_kept_counts_are_a_recount_of_the_table_after_every_step(
    tmp_path_factory: pytest.TempPathFactory, from_main: str, steps: list[Any], seed: int
) -> None:
    """Whatever this version, an earlier one and the restarts between them do, the counts
    kept as runs end are those a recount of the table gives, and each run's cell, level and
    how it ended are kept in its columns, after every step: runs of every end (the
    supervisor's standstill note too), the app opening the file again, a recount, an earlier
    version (main before #2418 and #2424, or #2424) writing runs after the first count, and
    a file such a version wrote."""
    tmp_path = tmp_path_factory.mktemp("steps")
    clock = itertools.count(store_mod.now_ms())
    real = store_mod.now_ms
    store_mod.now_ms = lambda: next(clock)
    try:
        store = FolioStore(tmp_path / "folio.db")
        cells = [ISSUE_FIX, SCOUT_TEST]
        rng = random.Random(seed)  # noqa: S311 - a fixed history, not a secret
        if from_main:
            for n in range(6):
                _shown(store, _proposal(store), clean=n % 2 == 0, held=[])
            _lesson(store, "Parser rewrite: an old note")
            path = store.path
            store.close()
            _old_file_from(path, from_main)
            store = FolioStore(path)
        opened: list[str] = []
        for step in steps:
            kind = step[0]
            if kind == "lesson":
                store.add_lesson("p", f"Parser note {rng.random()}", cell=cells[step[1]])
            elif kind == "run":
                source, kind_of = cells[step[1]].split("/")[:2]
                run = store.open_run(_proposal(store, source, kind_of), 2)
                lessons = [lesson.id for lesson in store.lesson_rows("p", limit=None)]
                if step[2] != "none" and lessons:
                    held = {"without": [], "with": lessons[:1], "both": lessons}[step[2]]
                    store.offered(run, held)
                opened.append(run.id)
            elif kind == "end" and opened:
                ending = store.run(opened[step[1] % len(opened)])
                if ending is not None and ending.state in store_mod.RUN_UNDER_WAY:
                    store.save_run(ending, **_ENDS[step[2]])
            elif kind in ("reopen", "recount", "earlier"):
                path = store.path
                store.close()
                if kind == "recount":
                    db = sqlite3.connect(path)
                    db.execute("DELETE FROM meta WHERE key = 'lessons_counted_through'")
                    db.commit()
                    db.close()
                elif kind == "earlier":
                    _earlier_version_writes(path, step[1], step[2], step[3])
                store = FolioStore(path)
            assert _kept_tables(store._conn) == _recounted(store, tmp_path), step
            assert [(ident, kept) for ident, kept, _ in _runs_as_kept(store)] == [
                (ident, wanted) for ident, _, wanted in _runs_as_kept(store)
            ], step
        store.close()
    finally:
        store_mod.now_ms = real


def _old_file_from(path: Path, version: str) -> None:
    """Make ``path`` a file as an earlier version's store writes it (``version``, as in
    :data:`_RUN_COLUMNS_LACKED`): no counts, no marks."""
    old = sqlite3.connect(path)
    for table in ("cell_ends", "lesson_ends", "lesson_runs", "run_ends"):
        old.execute(f"DROP TABLE IF EXISTS {table}")
    old.execute("DELETE FROM meta WHERE key LIKE 'lessons_counted%' OR key = 'runs_written'")
    for name in ("runs_written_by_insert", "runs_written_by_update"):
        old.execute(f"DROP TRIGGER IF EXISTS {name}")
    _drop_run_columns(old, version)
    old.execute("ALTER TABLE lessons RENAME TO lessons_now")
    old.execute(
        "CREATE TABLE lessons (id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,"
        " run TEXT NOT NULL DEFAULT '', ts_ms INTEGER NOT NULL, text TEXT NOT NULL,"
        " kind TEXT NOT NULL DEFAULT 'warning', finding TEXT NOT NULL DEFAULT '')"
    )
    old.execute(
        "INSERT INTO lessons SELECT id, project, run, ts_ms, text, kind, finding FROM lessons_now"
    )
    old.execute("DROP TABLE lessons_now")
    old.commit()
    old.close()


class _Statements:
    """A connection that writes down every statement it runs."""

    def __init__(self, conn: sqlite3.Connection, ran: list[str]) -> None:
        self._conn, self._ran = conn, ran

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        self._ran.append(sql)
        return self._conn.execute(sql, *args)

    def executemany(self, sql: str, rows: Any) -> sqlite3.Cursor:
        self._ran.append(sql)
        return self._conn.executemany(sql, rows)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_opening_a_file_this_version_counted_writes_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What an earlier version wrote down is read anew once, as the file is counted, not on
    every start: opened again with nothing new, no run is rewritten and nothing is counted."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    _shown(store, _proposal(store), clean=False, held=[lesson.id])
    store.save_run(store.open_run(_proposal(store), 2), state="failed", note=_STANDSTILL)
    path = store.path
    store.close()
    ran: list[str] = []
    connect = sqlite3.connect
    monkeypatch.setattr(
        store_mod.sqlite3, "connect", lambda *args, **kw: _Statements(connect(*args, **kw), ran)
    )
    FolioStore(path).close()
    writes = [sql for sql in ran if re.match(r"\s*(UPDATE runs|DELETE FROM|INSERT INTO)", sql)]
    assert ran and writes == [], writes


def test_an_earlier_versions_run_keeps_no_record_of_a_prompt_this_version_sends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run an earlier version opened and this one carries on (its chat was lost) wrote its
    first prompt down nowhere: a prompt this version sends is a use of what it holds, and the
    run stays an earlier version's, counted without a lesson written after it started."""
    store = _store(tmp_path)
    _ticking(monkeypatch)
    carried = store.open_run(_proposal(store), 2)
    store = _counted_again(store)  # an earlier version's run, under way at the upgrade
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    run = store.run(carried.id)
    assert run is not None and not run.keeps_record
    store.offered(run, [lesson.id])
    ended = store.save_run(run, state="merged")
    assert "lessons" not in ended.data and _order(store, lesson) == []
    assert (_row(store, lesson).uses, _row(store, lesson).opened) == (1, 0)
    without = Worth(0, 0, 1, 1, cells=((ISSUE_FIX, 0, 0, 1, 1),))
    assert _counts(store, lesson) == without == _definition(lesson, _all_runs(store))


def test_a_lesson_written_as_an_earlier_versions_run_started_counts_it_on_neither_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``add_lesson`` takes the runs from before it at once: an earlier version's runs that
    ended count without it, but one that started in its millisecond, or after it on a clock
    behind, does not, as when the file is counted again."""
    clock = [store_mod.now_ms()]
    monkeypatch.setattr(store_mod, "now_ms", lambda: clock[0])
    store = _store(tmp_path)
    proposal = _proposal(store)
    runs = []
    for _ in range(3):
        clock[0] += 10
        runs.append(store.open_run(proposal, 2))
    store = _counted_again(store)
    for run in runs:
        ended = store.run(run.id)
        assert ended is not None
        store.save_run(ended, state="failed")
    clock[0] = runs[1].started_ms  # the clock is behind: the second started as it is written
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    kept = _counts(store, lesson)
    assert kept == Worth(0, 0, 0, 1, cells=((ISSUE_FIX, 0, 0, 0, 1),))
    assert kept == _definition(lesson, _all_runs(store)) == _counts(_counted_again(store), lesson)


def test_a_look_counts_an_earlier_versions_run_of_its_lessons_millisecond_on_neither_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A look's runs can open before their lesson is written (its prompt is sent after). An
    earlier version's run that started in the lesson's millisecond is opened after the last
    of them, and is on neither side: not taken back from the runs without it."""
    clock = [store_mod.now_ms()]
    monkeypatch.setattr(store_mod, "now_ms", lambda: clock[0])
    store = _store(tmp_path)
    for n in range(10):
        clock[0] += 10
        _shown(store, _proposal(store), clean=n < 5, held=[])
    looked = []
    for _ in range(MIN_RUNS):
        clock[0] += 10
        looked.append(store.open_run(_proposal(store), 2))
    clock[0] += 10
    lesson = _lesson(store, "Parser rewrite: start from scratch")
    for n, run in enumerate(looked):
        store.offered(run, [lesson.id])
        store.save_run(run, state="merged" if n < 1 else "failed")
    path = store.path
    store.close()
    old = sqlite3.connect(path)  # an earlier version's run, opened in the lesson's millisecond
    old.execute(
        "INSERT INTO runs (id, proposal, project, state, started_ms, updated_ms, cell)"
        " SELECT 'tied', proposal, project, 'failed', ?, ?, cell FROM runs LIMIT 1",
        (lesson.ts_ms, lesson.ts_ms + 1),
    )
    old.commit()
    old.close()
    store = FolioStore(path)
    assert _review(store) is True
    worth = _row(store, lesson).worth
    assert (worth["with"], worth["without"]) == ({"clean": 1, "of": 8}, {"clean": 5, "of": 10})
