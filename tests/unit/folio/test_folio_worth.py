"""Was it worth it? (#2363): at most one question a week, asked where the answer teaches
most; an unanswered question is no answer; two "not worth it" in a row rest a kind of
goal; the switch turns the question off and changes nothing else.

Time is injected: Folio's pass reads the harness's simulated clock
(``tests/folio_world/clock.py``), and the module's own functions take the moment as an
argument. No model, no network, no real clock.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import goals, loop, worth
from dodaios.folio import store as store_mod
from dodaios.folio.context import Deps
from dodaios.folio.loop import Folio
from dodaios.folio.store import FolioStore, Goal, Project, Proposal, Run
from dodaios.ui.web.folio_routes import router
from tests.folio_world.clock import EPOCH_MS, SimClock
from tests.unit.self_build.code_sandbox import sandbox

from .test_folio_learning import ended, keep, proposal
from .world import make_world

DAY = 86_400_000
HOUR = 3_600_000
KEY = "k"


# ------------------------------------------------------------------ a project on a clock


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimClock:
    """The one clock Folio's pass and its store read."""
    ticking = SimClock(EPOCH_MS)
    monkeypatch.setattr(store_mod, "now_ms", ticking)
    monkeypatch.setattr(loop, "now_ms", ticking)
    return ticking


def _store(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "folio.db")


def _folio(store: FolioStore, publish: Any = None) -> Folio:
    """Folio's loop with nothing but its store: the pass counts, it never builds.
    ``publish`` receives what Folio tells the window, as the app's event bus would."""

    def absent(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a test of the question about worth never builds")

    deps = Deps(
        store=store,
        config=lambda: SimpleNamespace(ui=SimpleNamespace(language="en")),
        thread=None,
        host=lambda: None,
        seat=absent,
        brief=absent,
        assess=absent,
        review=absent,
    )
    return Folio(
        deps, library_projects=list, library_threads=lambda project_id: [], publish=publish
    )


def _project(
    store: FolioStore,
    key: str = KEY,
    *,
    choice: str = "on",
    active: bool = True,
    blocked: str = "",
) -> None:
    store.sync_project(
        key,
        folder=f"/work/{key}",
        name=key,
        repo="",
        active=active,
        activity={},
        blocked=blocked,
        has_tests=True,
    )
    store.set_project(key, choice=choice, mode=2)


def _merge(store: FolioStore, n: int, *, key: str = KEY, kind: str = "fix") -> Run:
    """A proposal of the scouts, run and merged as built, at the clock's time."""
    added = store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind=kind,
            title=f"Work {n}",
            prompt="Do it.",
            dedupe=f"work-{n}",
        )
    )
    assert added is not None
    run = store.open_run(added, 2)
    store.update_proposal(added.id, state="merged")
    return store.save_run(run, state="merged")


def _here(key: str = KEY) -> list[Project]:
    return [Project(key=key, folder=f"/work/{key}")]


def _facts(runs: list[Run], proposals: list[Proposal]) -> Any:
    """What Folio's reader hands the pass: these runs and proposals, whatever the period
    (the pass itself keeps only what finished in it)."""
    return lambda key, since: (runs, proposals)


def _met(
    store: FolioStore, ident: str, kind: str, at: int, state: str = "met", *, key: str = KEY
) -> Goal:
    """A goal of ``kind`` in project ``key`` that ended ``state`` at ``at``."""
    opened = store.open_goal(
        Goal(
            id=ident,
            project=key,
            kind=kind,
            subject="1" if kind == "level" else "",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            opened_ms=at - DAY,
        )
    )
    return store.settle_goal(opened, state, {"counted": 5, "value": 3}, at)


def _ask_and_answer(
    store: FolioStore, ident: str, kind: str, said: str, now: int, *, key: str = KEY
) -> worth.Question:
    """A goal of ``kind`` in project ``key`` met just now, asked about at ``now`` and
    answered ``said``."""
    _met(store, ident, kind, now - HOUR, key=key)
    assert worth.step(store, _here(key), _facts([], []), now)
    (asked,) = worth.questions(store, states=("open",))
    assert asked.ref == ident
    if said:
        return worth.answer(store, asked.id, said, "", now + 1)
    return asked


@pytest.fixture
def plain(tmp_path: Path) -> Iterator[FolioStore]:
    store = _store(tmp_path)
    yield store
    store.close()


# ------------------------------------------------------------------ at most one a week


def test_never_more_than_one_question_in_seven_days(tmp_path: Path, clock: SimClock) -> None:
    """Folio's pass every three hours for nine weeks, with a new merged run each time to ask
    about, and a person who answers every other question at once: one question a week,
    never two within seven days, and not one fewer."""
    store = _store(tmp_path)
    _project(store)
    folio = _folio(store)
    tick = 3 * HOUR
    for n in range(9 * worth.WEEK_MS // tick):
        _merge(store, n, kind=("fix", "test", "chore")[n % 3])
        folio.learn()
        shown = worth.shown(store, clock(), {KEY})
        if shown is not None and len(worth.questions(store)) % 2:
            worth.answer(store, shown.id, "worth", "", clock())
        clock.advance(tick)
    asked = sorted(q.asked_ms for q in worth.questions(store))
    assert [q.asked_ms for q in worth.questions(store)] == asked[::-1], "the newest first"
    gaps = [later - earlier for earlier, later in zip(asked, asked[1:], strict=False)]
    assert len(asked) == 9, "one question in each of the nine weeks"
    assert min(gaps) >= worth.WEEK_MS, gaps
    for start in asked:
        within = [at for at in asked if start <= at < start + worth.WEEK_MS]
        assert within == [start], "never two questions in seven days"
    states = [q.state for q in worth.questions(store)]
    assert sorted(set(states)) == ["answered", "unanswered"]


def test_the_next_question_waits_the_whole_week(plain: FolioStore) -> None:
    """Seven days from the last question asked, to the millisecond, answered or not: the
    week written as docs/folio.md writes it, so a longer or a shorter one fails here."""
    runs = [ended(f"r{n}", f"p{n}", "merged", 1_000 + n) for n in range(4)]
    proposals = [proposal(f"p{n}", kind=("fix", "test", "chore", "feature")[n]) for n in range(4)]
    start = 2 * DAY
    assert worth.step(plain, _here(), _facts(runs, proposals), start)
    first = worth.questions(plain)[0]
    worth.answer(plain, first.id, "worth", "", start + HOUR)  # answering early changes nothing
    almost = start + 7 * DAY - 1
    assert worth.step(plain, _here(), _facts(runs, proposals), almost) is False
    assert len(worth.questions(plain)) == 1
    assert worth.step(plain, _here(), _facts(runs, proposals), almost + 1)
    assert len(worth.questions(plain)) == 2


def test_two_processes_that_ask_at_the_same_moment_ask_once(tmp_path: Path) -> None:
    """Two processes over one file have both read that a question is due, and both write
    theirs at the same moment, about the same piece of work and about another: one
    question is asked, and the second process asks nothing, as at most one question in 7
    days says (docs/folio.md), and no error stops its pass."""
    runs = [ended(f"r{n}", f"p{n}", "merged", 1_000 + n) for n in range(2)]
    proposals = [proposal(f"p{n}", kind=("fix", "test")[n]) for n in range(2)]
    one, two = _store(tmp_path), _store(tmp_path)
    now = 2 * DAY
    found = worth.candidates(one, KEY, runs, proposals, now)
    assert len(found) == 2 and worth.due(one, now) and worth.due(two, now)
    assert worth._ask(one, found[0], now) is not None
    assert worth._ask(two, found[0], now) is None, "the same piece of work, at once"
    assert worth._ask(two, found[1], now) is None, "another piece of work, the same week"
    assert [q.ref for q in worth.questions(two)] == [found[0].ref]
    one.close()
    two.close()


def test_each_piece_of_work_is_asked_about_once(plain: FolioStore) -> None:
    runs = [ended("r1", "p1", "merged", 1_000)]
    proposals = [proposal("p1")]
    now = DAY
    assert worth.step(plain, _here(), _facts(runs, proposals), now)
    # Unanswered, then a week later: the same run is not asked about again.
    assert worth.step(plain, _here(), _facts(runs, proposals), now + worth.WEEK_MS) is True
    assert [q.state for q in worth.questions(plain)] == ["unanswered"]
    assert worth.candidates(plain, KEY, runs, proposals, now + worth.WEEK_MS) == []
    # A goal too: answered, it is never asked about again, though it ended in the period.
    _met(plain, "g1", "level", now + 2 * worth.WEEK_MS - HOUR)
    assert worth.step(plain, _here(), _facts(runs, proposals), now + 2 * worth.WEEK_MS)
    (asked,) = worth.questions(plain, states=("open",))
    worth.answer(plain, asked.id, "worth", "", now + 2 * worth.WEEK_MS + 1)
    assert worth.candidates(plain, KEY, runs, proposals, now + 3 * worth.WEEK_MS) == []
    assert worth.step(plain, _here(), _facts(runs, proposals), now + 3 * worth.WEEK_MS) is False
    assert [(q.ref, q.state) for q in worth.questions(plain)] == [
        ("g1", "answered"),
        ("r1", "unanswered"),
    ]


def test_what_can_be_asked_about(plain: FolioStore) -> None:
    """Goals that reached their target and merged runs of the last fourteen days."""
    now = 30 * DAY
    for ident, state in (("g-met", "met"), ("g-cost", "met_at_a_cost"), ("g-missed", "missed")):
        _met(plain, ident, "nudges", now - DAY, state)
    _met(plain, "g-old", "nudges", now - worth.PERIOD_MS)
    runs = [
        ended("r-merged", "p1", "merged", now - DAY),
        ended("r-failed", "p1", "failed", now - DAY),
        ended("r-closed", "p1", "closed", now - DAY),
        ended("r-old", "p1", "merged", now - worth.PERIOD_MS),
        # A merged run whose proposal is not there any more has nothing to be named by.
        ended("r-orphan", "p-gone", "merged", now - DAY),
    ]
    found = worth.candidates(plain, KEY, runs, [proposal("p1")], now)
    assert sorted(c.ref for c in found) == ["g-cost", "g-met", "r-merged"]
    by_ref = {c.ref: c for c in found}
    assert by_ref["g-met"].topic == "goal:nudges"
    assert by_ref["r-merged"].topic == "cell:scout/fix/1"
    assert by_ref["r-merged"].facts["title"] == "Work p1"


def _goal_ended(
    store: FolioStore, ident: str, kind: str, opened: int, ended: int, state: str = "met"
) -> Goal:
    """A goal of ``kind`` for level 3 (its subject is level 2) opened at ``opened`` and
    ended ``state`` at ``ended``."""
    goal = store.open_goal(
        Goal(
            id=ident,
            project=KEY,
            kind=kind,
            subject="2",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            opened_ms=opened,
        )
    )
    return store.settle_goal(goal, state, {"counted": 5, "value": 3}, ended)


#: Every kind of goal Folio opens, each with what it is about (its subject), its target
#: and its span, none shared with another kind: a level goal for level 4 (its subject is
#: level 3), a "propose better work" goal for the issues, a "fewer follow-up orders" goal.
_GOAL_KINDS: dict[str, tuple[str, int, int, str]] = {
    "level": ("3", 4, 6, "runs"),
    "source": ("issue", 2, 8, "proposals"),
    "nudges": ("", 1, 7, "runs"),
}
#: How a goal ends when it reached its target: what can be asked about.
_REACHED = ("met", "met_at_a_cost")
#: Every other state a goal is in: never asked about.
_NOT_REACHED = ("open", "missed", "given_up", "superseded")


def test_every_kind_and_every_state_of_a_goal_is_tried_below() -> None:
    """The cases below cover every kind of goal Folio opens and every state a goal can be
    in, so a new kind or end fails here until it has a case of its own."""
    assert sorted(_GOAL_KINDS) == sorted(goals.GUARDS)
    assert sorted((*_REACHED, *_NOT_REACHED)) == sorted({*store_mod.GOAL_ENDS, "open"})


def _goal_of(store: FolioStore, ident: str, kind: str, opened: int) -> Goal:
    subject, target, span, unit = _GOAL_KINDS[kind]
    return store.open_goal(
        Goal(
            id=ident,
            project=KEY,
            kind=kind,
            subject=subject,
            metric="clean_runs",
            target=target,
            span=span,
            unit=unit,
            opened_ms=opened,
        )
    )


@pytest.mark.parametrize("state", _REACHED)
@pytest.mark.parametrize(
    ("kind", "facts"),
    [
        ("level", {"kind": "level", "subject": "3", "target": 4, "span": 6}),
        ("source", {"kind": "source", "subject": "issue", "target": 2, "span": 8}),
        ("nudges", {"kind": "nudges", "subject": "", "target": 1, "span": 7}),
    ],
)
def test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended(
    plain: FolioStore, kind: str, facts: dict[str, Any], state: str
) -> None:
    """The page names a goal by what the question carries: its kind, what it was about (the
    level, the source), its target and span, how it ended, and the day it ended, never the
    day it opened. Every kind of goal, ended either way it can reach its target. Its
    answers count under its own kind."""
    now = 60 * DAY
    ended = now - DAY - 7 * HOUR
    goal = _goal_of(plain, f"g-{kind}", kind, now - 10 * DAY)
    plain.settle_goal(goal, state, {"counted": facts["span"], "value": facts["target"]}, ended)
    carried = {**facts, "state": state}
    (found,) = worth.candidates(plain, KEY, [], [], now)
    topic = {"level": "goal:level", "source": "goal:source", "nudges": "goal:nudges"}[kind]
    assert found == worth.Candidate(KEY, "goal", f"g-{kind}", topic, carried, ended)
    # Asked, it keeps all of that, and the page gets each fact as it was asked.
    assert worth.step(plain, _here(), _facts([], []), now)
    (asked,) = worth.questions(plain)
    shown = {
        "id": f"goal-g-{kind}",
        "project": KEY,
        "about": "goal",
        "ref": f"g-{kind}",
        "topic": topic,
        "facts": carried,
        "finished_ms": ended,
        "asked_ms": now,
        "until_ms": now + 3 * DAY,
        "note_chars": 1_000,
    }
    assert worth.to_json(asked) == shown
    assert worth.page(plain, now + 1, {KEY}) == {"asking": True, "question": shown}
    worth.answer(plain, asked.id, "not_worth", "", now + 2)
    counted = worth.counts(plain, KEY, now + 3)["goals"]
    assert [(row["kind"], row["worth"], row["not_worth"]) for row in counted] == [(kind, 0, 1)]


@pytest.mark.parametrize("state", _NOT_REACHED)
@pytest.mark.parametrize("kind", sorted(_GOAL_KINDS))
def test_a_goal_still_open_or_ended_short_of_its_target_is_never_asked_about(
    plain: FolioStore, kind: str, state: str
) -> None:
    now = 60 * DAY
    goal = _goal_of(plain, f"g-{kind}", kind, now - 10 * DAY)
    if state != "open":
        plain.settle_goal(goal, state, {"counted": 1, "value": 0}, now - DAY)
    assert worth.candidates(plain, KEY, [], [], now) == []
    assert worth.step(plain, _here(), _facts([], []), now) is False
    assert worth.questions(plain) == []


def test_of_two_goals_the_one_that_ended_last_is_asked_about_not_the_one_opened_last(
    plain: FolioStore,
) -> None:
    """docs/folio.md: "then the newest piece of work", by when it finished. A goal opened
    twelve days ago that ended an hour ago is newer work than one opened three days ago
    that ended two days ago."""
    now = 60 * DAY
    _goal_ended(plain, "g-long", "nudges", now - 12 * DAY, now - HOUR)
    _goal_ended(plain, "g-short", "nudges", now - 3 * DAY, now - 2 * DAY)
    assert worth.step(plain, _here(), _facts([], []), now)
    (asked,) = worth.questions(plain)
    assert (asked.ref, asked.finished_ms) == ("g-long", now - HOUR)


@pytest.mark.parametrize(
    ("source", "kind", "level", "topic"),
    [
        ("issue", "test", 3, "cell:issue/test/3"),
        ("idea", "chore", 2, "cell:idea/chore/2"),
        ("signal", "feature", 4, "cell:signal/feature/4"),
    ],
)
def test_a_question_about_a_run_carries_its_title_and_kind_and_counts_under_its_cell(
    plain: FolioStore, source: str, kind: str, level: int, topic: str
) -> None:
    """A run's topic is its cell, source, kind of work and level: a test from an issue at
    level 3 is asked about as ``cell:issue/test/3``, and its answer is counted for that
    cell. The question carries what the page names it by, its title and kind of work, and
    the moment it was merged."""
    now = 60 * DAY
    merged_at = now - 5 * HOUR
    title = f"Work from {source} at level {level}"
    work = Proposal(
        id=f"p-{source}",
        project=KEY,
        source=source,
        kind=kind,
        title=title,
        prompt="Do it.",
        level=level,
    )
    merged = Run(
        id=f"r-{source}", proposal=work.id, project=KEY, state="merged", updated_ms=merged_at
    )
    facts = {"title": title, "kind": kind}
    (found,) = worth.candidates(plain, KEY, [merged], [work], now)
    assert found == worth.Candidate(KEY, "run", f"r-{source}", topic, facts, merged_at)
    assert worth.step(plain, _here(), _facts([merged], [work]), now)
    (asked,) = worth.questions(plain)
    assert worth.to_json(asked) == {
        "id": f"run-r-{source}",
        "project": KEY,
        "about": "run",
        "ref": f"r-{source}",
        "topic": topic,
        "facts": facts,
        "finished_ms": merged_at,
        "asked_ms": now,
        "until_ms": now + 3 * DAY,
        "note_chars": 1_000,
    }
    worth.answer(plain, asked.id, "worth", "", now + 1)
    assert worth.counts(plain, KEY, now + 2) == {
        "goals": [],
        "cells": [
            {
                "source": source,
                "kind": kind,
                "level": level,
                "worth": 1,
                "not_worth": 0,
                "answered": 1,
                "too_few": True,
                "needed": 3,
            }
        ],
    }


def test_what_finished_in_the_last_fourteen_days_can_be_asked_about_and_nothing_older(
    plain: FolioStore,
) -> None:
    """docs/folio.md: "from the last 14 days". A run merged and a goal met fourteen days
    less a millisecond ago can be asked about; fourteen days ago to the millisecond, not."""
    now = 60 * DAY
    inside, edge = now - 14 * DAY + 1, now - 14 * DAY
    _met(plain, "g-inside", "nudges", inside)
    _met(plain, "g-edge", "nudges", edge)
    runs = [ended("r-inside", "p1", "merged", inside), ended("r-edge", "p1", "merged", edge)]
    found = worth.candidates(plain, KEY, runs, [proposal("p1")], now)
    assert sorted(c.ref for c in found) == ["g-inside", "r-inside"]


@pytest.mark.parametrize(("age", "asked_about_it"), [(14 * DAY - 1, True), (14 * DAY, False)])
def test_folio_s_pass_asks_about_a_run_merged_up_to_fourteen_days_ago(
    tmp_path: Path, clock: SimClock, age: int, asked_about_it: bool
) -> None:
    """docs/folio.md: a merged run "from the last 14 days", through Folio's own pass and
    its reader of merged runs. A review held the question back since the merge; once it
    is decided, a run merged fourteen days less a millisecond ago is asked about, one
    merged fourteen days ago to the millisecond is not, and the pass asks about newer
    work instead."""
    store = _store(tmp_path)
    _project(store)
    folio = _folio(store)
    merged = _merge(store, 1)
    held = Proposal(id="held", project=KEY, source="scout", kind="test", title="t", prompt="x")
    review = store.save_run(store.open_run(held, 1), state="review")
    clock.advance(DAY)
    folio.learn()
    assert worth.questions(store) == [], "a run waits for review: nothing is asked"
    store.save_run(review, state="closed")
    clock.ms = merged.updated_ms + age - 1  # the pass reads the clock once: at ``age``
    folio.learn()
    asked = [(q.about, q.ref, q.asked_ms - q.finished_ms) for q in worth.questions(store)]
    if asked_about_it:
        assert asked == [("run", merged.id, age)]
    else:
        assert asked == []
        newer = _merge(store, 2, kind="chore")
        clock.advance(HOUR)
        folio.learn()
        assert [(q.about, q.ref) for q in worth.questions(store)] == [("run", newer.id)]
    store.close()


# ------------------------------------------------------------------ where the answer teaches most


def test_the_topic_with_the_fewest_answers_comes_first_then_the_most_even() -> None:
    def candidate(ref: str, topic: str, at: int) -> worth.Candidate:
        return worth.Candidate(KEY, "run", ref, topic, {}, at)

    found = [
        candidate("a", "cell:scout/fix/1", 50),
        candidate("b", "cell:scout/test/1", 40),
        candidate("c", "goal:level", 30),
        candidate("d", "goal:nudges", 20),
    ]
    counted = {
        (KEY, "cell:scout/fix/1"): (2, 0),
        (KEY, "cell:scout/test/1"): (1, 1),
        (KEY, "goal:level"): (2, 1),
        (KEY, "goal:nudges"): (1, 0),
    }
    # The fewest answers: nudges, with one.
    assert worth.choose(found, counted) == found[3]
    # Two each: the evenly split one (1 to 1) before the one that is all "worth it".
    counted[(KEY, "goal:nudges")] = (3, 0)
    assert worth.choose(found, counted) == found[1]
    # A topic nobody answered yet comes before everything else.
    unasked = candidate("e", "cell:idea/fix/1", 10)
    assert worth.choose([*found, unasked], counted) == unasked
    # Equal in both: the newest piece of work.
    counted = {}
    assert worth.choose(found, counted) == found[0]
    assert worth.choose([], counted) is None


def test_an_even_split_comes_before_a_lopsided_one_whichever_way_it_leans() -> None:
    """Two answers each: 1 to 1 is the most even split, so it teaches more than 0 to 2
    (all "not worth it") just as it does than 2 to 0 (all "worth it")."""
    even = worth.Candidate(KEY, "run", "even", "cell:scout/fix/1", {}, 10)
    against = worth.Candidate(KEY, "run", "against", "cell:scout/test/1", {}, 50)
    in_favour = worth.Candidate(KEY, "run", "in-favour", "cell:scout/chore/1", {}, 40)
    counted = {
        (KEY, "cell:scout/fix/1"): (1, 1),
        (KEY, "cell:scout/test/1"): (0, 2),
        (KEY, "cell:scout/chore/1"): (2, 0),
    }
    assert worth.choose([against, even], counted) == even
    assert worth.choose([in_favour, even], counted) == even
    assert worth.choose([against, in_favour, even], counted) == even
    # Between the two lopsided ones, the newer piece of work.
    assert worth.choose([in_favour, against], counted) == against


def test_answers_count_for_a_topic_in_its_own_project_only() -> None:
    """A topic is counted in its project: two answers on "fewer follow-up orders" in one
    project say nothing about that kind of goal in another, where nobody answered yet."""
    found = [
        worth.Candidate("a", "goal", "a-level", "goal:level", {}, 50),
        worth.Candidate("b", "goal", "b-nudges", "goal:nudges", {}, 40),
    ]
    counted = {("a", "goal:nudges"): (2, 0), ("a", "goal:level"): (1, 0)}
    assert worth.choose(found, counted) == found[1]
    # Answered in its own project, the same topic waits behind the less answered one.
    counted[("b", "goal:nudges")] = (2, 0)
    assert worth.choose(found, counted) == found[0]


def test_the_pass_chooses_by_the_answers_of_each_candidate_s_own_project(
    plain: FolioStore,
) -> None:
    """Through the weekly pass over two projects: project a answered twice on its
    "fewer follow-up orders" goals and once on its level goals; project b never. b's
    "fewer follow-up orders" goal is asked about, though a's level goal is newer."""
    now = 30 * DAY
    for ident in ("a1", "a2"):
        _ask_and_answer(plain, ident, "nudges", "worth", now, key="a")
        now += worth.WEEK_MS
    _ask_and_answer(plain, "a3", "level", "worth", now, key="a")
    now += worth.WEEK_MS
    _met(plain, "b1", "nudges", now - 2 * HOUR, key="b")
    _met(plain, "a4", "level", now - HOUR, key="a")
    assert worth.step(plain, [*_here("a"), *_here("b")], _facts([], []), now)
    (asked,) = worth.questions(plain, states=("open",))
    assert (asked.project, asked.topic, asked.ref) == ("b", "goal:nudges", "b1")


def test_the_counts_go_into_the_record_per_kind_of_goal_and_per_cell(plain: FolioStore) -> None:
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "level", "worth", now)
    _ask_and_answer(plain, "g2", "level", "not_worth", now + worth.WEEK_MS)
    runs = [ended("r1", "p1", "merged", now + 2 * worth.WEEK_MS - HOUR)]
    assert worth.step(plain, _here(), _facts(runs, [proposal("p1")]), now + 2 * worth.WEEK_MS)
    asked = worth.questions(plain, states=("open",))[0]
    worth.answer(plain, asked.id, "worth", "", now + 2 * worth.WEEK_MS + 1)
    counted = worth.counts(plain, KEY, now + 3 * worth.WEEK_MS)
    assert counted == {
        "goals": [
            {
                "kind": "level",
                "worth": 1,
                "not_worth": 1,
                "answered": 2,
                "too_few": True,
                "needed": worth.ANSWERS_NEEDED,
                "rest_until_ms": 0,
            }
        ],
        "cells": [
            {
                "source": "scout",
                "kind": "fix",
                "level": 1,
                "worth": 1,
                "not_worth": 0,
                "answered": 1,
                "too_few": True,
                "needed": worth.ANSWERS_NEEDED,
            }
        ],
    }


def _answer_run(
    store: FolioStore, key: str, ident: str, kind: str, said: str, now: int
) -> worth.Question:
    """A run of ``kind`` merged in project ``key`` an hour ago, asked about at ``now`` and
    answered ``said``."""
    work = Proposal(id=f"p-{ident}", project=key, source="scout", kind=kind, title="t", prompt="x")
    merged = Run(id=ident, proposal=work.id, project=key, state="merged", updated_ms=now - HOUR)
    assert worth.step(store, _here(key), _facts([merged], [work]), now)
    (asked,) = worth.questions(store, states=("open",))
    assert asked.ref == ident
    return worth.answer(store, asked.id, said, "", now + 1)


def test_the_counts_of_a_project_hold_only_its_own_answers(plain: FolioStore) -> None:
    """Two projects, each with a kind of goal and a cell of its own answered: the record of
    one holds neither the kinds nor the cells nor the numbers of the other."""
    week = worth.WEEK_MS
    _ask_and_answer(plain, "g1", "level", "worth", 2 * DAY)
    _ask_and_answer(plain, "g2", "nudges", "not_worth", 2 * DAY + week, key="other")
    _ask_and_answer(plain, "g3", "level", "not_worth", 2 * DAY + 2 * week, key="other")
    _answer_run(plain, KEY, "r1", "fix", "worth", 2 * DAY + 3 * week)
    _answer_run(plain, "other", "r2", "test", "not_worth", 2 * DAY + 4 * week)
    at = 2 * DAY + 5 * week

    def numbers(rows: list[dict[str, Any]], *names: str) -> list[tuple[Any, ...]]:
        return [tuple(row[name] for name in (*names, "worth", "not_worth")) for row in rows]

    here, there = worth.counts(plain, KEY, at), worth.counts(plain, "other", at)
    assert numbers(here["goals"], "kind") == [("level", 1, 0)]
    assert numbers(here["cells"], "source", "kind", "level") == [("scout", "fix", 1, 1, 0)]
    assert numbers(there["goals"], "kind") == [("level", 0, 1), ("nudges", 0, 1)]
    assert numbers(there["cells"], "source", "kind", "level") == [("scout", "test", 1, 0, 1)]


def test_each_project_s_record_on_the_page_holds_only_its_own_answers(
    tmp_path: Path, clock: SimClock
) -> None:
    """What ``GET /api/folio`` carries under ``record[].worth`` for two projects, each with
    a kind of work and a kind of goal answered: each record holds its own, never the
    other's."""
    store = _store(tmp_path)
    _project(store)
    _project(store, "other")
    week = worth.WEEK_MS
    _ask_and_answer(store, "g1", "level", "not_worth", 2 * DAY)
    _answer_run(store, KEY, "r1", "fix", "worth", 2 * DAY + week)
    _answer_run(store, "other", "r2", "test", "not_worth", 2 * DAY + 2 * week)
    records = {known["project"]: known["worth"] for known in _folio(store)._overview()["record"]}
    assert sorted(records) == ["k", "other"]
    assert [(c["kind"], c["worth"], c["not_worth"]) for c in records["k"]["cells"]] == [
        ("fix", 1, 0)
    ]
    assert [(g["kind"], g["not_worth"]) for g in records["k"]["goals"]] == [("level", 1)]
    assert [(c["kind"], c["worth"], c["not_worth"]) for c in records["other"]["cells"]] == [
        ("test", 0, 1)
    ]
    assert records["other"]["goals"] == []
    store.close()


def test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has(
    tmp_path: Path, clock: SimClock
) -> None:
    """``record[].worth.goals[].rest_until_ms`` as ``GET /api/folio`` carries it: the moment
    a resting kind of goal opens again while it rests, 28 days after the second "not
    worth it", and 0 once that moment has passed, as the contract says."""
    store = _store(tmp_path)
    _project(store)
    start = clock.peek()
    _ask_and_answer(store, "n1", "nudges", "not_worth", start)
    second = _ask_and_answer(store, "n2", "nudges", "not_worth", start + 7 * DAY)
    until = second.closed_ms + 28 * DAY
    folio = _folio(store)

    def rests() -> list[tuple[str, int]]:
        (known,) = folio._overview()["record"]
        return [(goal["kind"], goal["rest_until_ms"]) for goal in known["worth"]["goals"]]

    clock.ms = until - HOUR
    assert rests() == [("nudges", until)]
    clock.ms = until + HOUR
    assert rests() == [("nudges", 0)]
    store.close()


def test_three_answers_are_enough_to_say_two_are_too_few(plain: FolioStore) -> None:
    """The line the page and the API draw: fewer than three answers on a topic are too few
    to say, three are enough."""
    week = worth.WEEK_MS
    _ask_and_answer(plain, "g1", "level", "worth", 2 * DAY)
    _ask_and_answer(plain, "g2", "level", "not_worth", 2 * DAY + week)
    (two,) = worth.counts(plain, KEY, 2 * DAY + 2 * week)["goals"]
    assert (two["answered"], two["too_few"], two["needed"]) == (2, True, 3)
    _ask_and_answer(plain, "g3", "level", "worth", 2 * DAY + 2 * week)
    (three,) = worth.counts(plain, KEY, 2 * DAY + 3 * week)["goals"]
    assert (three["answered"], three["too_few"], three["needed"]) == (3, False, 3)
    assert (three["worth"], three["not_worth"]) == (2, 1)


# ------------------------------------------------------------------ unanswered is no answer


def test_an_unanswered_question_disappears_and_is_not_counted(plain: FolioStore) -> None:
    now = 2 * DAY
    asked = _ask_and_answer(plain, "g1", "nudges", "", now)
    assert worth.shown(plain, now + worth.OPEN_MS - 1, {KEY}) == asked
    # Its time is up: the next pass ends it, and the page no longer shows it.
    assert worth.step(plain, _here(), _facts([], []), now + worth.OPEN_MS)
    assert worth.shown(plain, now + worth.OPEN_MS, {KEY}) is None
    (gone,) = worth.questions(plain)
    assert (gone.state, gone.answer, gone.closed_ms) == ("unanswered", "", now + worth.OPEN_MS)
    # No answer, not "no": counted nowhere, and it cannot be answered late.
    assert worth.tally(plain) == {}
    assert worth.counts(plain, KEY, now + worth.OPEN_MS) == {"goals": [], "cells": []}
    with pytest.raises(worth.Refused):
        worth.answer(plain, gone.id, "not_worth", "", now + worth.OPEN_MS + 1)
    # A question whose time is up is neither shown nor answered, even before a pass ended
    # it: the page reads it at once, the pass comes up to two minutes later.
    later = _ask_and_answer(plain, "g2", "nudges", "", now + worth.WEEK_MS)
    assert worth.shown(plain, later.until_ms - 1, {KEY}) == later
    assert worth.shown(plain, later.until_ms, {KEY}) is None
    assert worth.page(plain, later.until_ms, {KEY}) == {"asking": True, "question": None}
    assert worth.question(plain, later.id).state == "open"  # type: ignore[union-attr]
    with pytest.raises(worth.Refused):
        worth.answer(plain, later.id, "worth", "", later.until_ms)


def test_an_open_question_stays_through_every_pass_for_three_days(
    tmp_path: Path, clock: SimClock
) -> None:
    """docs/folio.md: "the question disappears 3 days after it was asked". Folio's pass
    comes every two minutes; none of them ends the question before its time, and the
    first one from that moment does."""
    store = _store(tmp_path)
    _project(store)
    folio = _folio(store)
    _merge(store, 1)
    clock.advance(HOUR)
    assert folio.learn()
    (asked,) = worth.questions(store)
    assert asked.until_ms - asked.asked_ms == 3 * DAY
    tick = int(loop.TICK_S * 1000)
    for _ in range(3):  # the next passes, two minutes apart
        clock.advance(tick)
        assert folio.learn() is False
        assert worth.question(store, asked.id).state == "open"  # type: ignore[union-attr]
    assert folio._overview()["worth"]["question"]["id"] == asked.id
    # On the step itself: open to the last millisecond of the third day, ended at its end.
    almost = asked.asked_ms + 3 * DAY - 1
    assert worth.step(store, _here(), _facts([], []), almost) is False
    assert worth.shown(store, almost, {KEY}) == worth.question(store, asked.id)
    assert worth.step(store, _here(), _facts([], []), almost + 1)
    gone = worth.question(store, asked.id)
    assert gone is not None and (gone.state, gone.closed_ms) == ("unanswered", almost + 1)
    store.close()


def test_the_page_says_when_the_work_was_merged_and_when_it_was_asked(
    tmp_path: Path, clock: SimClock
) -> None:
    """Through Folio's pass and ``GET /api/folio``: the question about a run merged two days
    ago carries the moment it was merged, the moment it was asked and the moment it
    disappears, each its own."""
    store = _store(tmp_path)
    _project(store)
    folio = _folio(store)
    merged = _merge(store, 1)
    clock.advance(2 * DAY)
    assert folio.learn()
    (asked,) = worth.questions(store)
    shown = folio._overview()["worth"]["question"]
    assert shown == worth.to_json(asked)
    assert shown["finished_ms"] == merged.updated_ms
    assert shown["asked_ms"] - merged.updated_ms >= 2 * DAY
    assert shown["until_ms"] == shown["asked_ms"] + 3 * DAY
    store.close()


def test_the_page_stops_showing_the_question_at_its_moment_before_any_pass(
    tmp_path: Path, clock: SimClock
) -> None:
    """docs/folio.md: "from that moment the page no longer shows it and an answer is
    refused, even before Folio's next pass ends it". ``GET /api/folio`` and the answer to
    a ``POST`` read the clock: an hour before the question's moment it is there, at that
    moment it is gone and an answer is refused, though no pass ended it yet."""
    store = _store(tmp_path)
    _project(store)
    folio = _folio(store)
    _merge(store, 1)
    clock.advance(HOUR)
    assert folio.learn()
    (asked,) = worth.questions(store)
    clock.ms = asked.until_ms - HOUR
    assert folio._overview()["worth"]["question"]["id"] == asked.id
    assert asyncio.run(folio.ask_worth(True))["question"]["id"] == asked.id
    # Each reads the clock once, a millisecond on: at the question's moment.
    clock.ms = asked.until_ms - 1
    assert folio._overview()["worth"] == {"asking": True, "question": None}
    clock.ms = asked.until_ms - 1
    assert asyncio.run(folio.ask_worth(True)) == {"asking": True, "question": None}
    clock.ms = asked.until_ms - 1
    with pytest.raises(worth.Refused):
        asyncio.run(folio.answer_worth(asked.id, "worth"))
    assert worth.question(store, asked.id).state == "open"  # type: ignore[union-attr]
    store.close()


def test_unanswered_questions_neither_rest_nor_break_a_rest(plain: FolioStore) -> None:
    """Two "not worth it" in a row with a question nobody answered between them rest the
    kind; three questions nobody answered rest nothing."""
    now = 2 * DAY
    for n in range(3):
        _ask_and_answer(plain, f"u{n}", "level", "", now + n * worth.WEEK_MS)
    assert worth.resting(plain, KEY, now + 3 * worth.WEEK_MS) == {}
    start = now + 3 * worth.WEEK_MS
    _ask_and_answer(plain, "n1", "level", "not_worth", start)
    _ask_and_answer(plain, "n2", "level", "", start + worth.WEEK_MS)
    second = _ask_and_answer(plain, "n3", "level", "not_worth", start + 2 * worth.WEEK_MS)
    assert worth.resting(plain, KEY, second.closed_ms) == {
        "level": second.closed_ms + worth.REST_MS
    }


# ------------------------------------------------------------------ a kind of goal rests


def _wants_nudges() -> tuple[list[Run], list[Proposal]]:
    """A record that asks for a level goal and a "fewer follow-up orders" goal."""
    runs = [ended(f"r{n}", "p", "merged", 100 + n, nudges=4) for n in range(5)]
    return runs, [proposal("p")]


def _wants_source_and_nudges() -> tuple[list[Run], list[Proposal]]:
    """A record of a project at level 1 that asks for three goals: one for level 2, a
    "propose better work" goal for the issues (two of their last proposals declined) and a
    "fewer follow-up orders" goal. Its runs were merged after the person changed them, so
    none is clean and the project stays at level 1."""
    runs = [ended(f"r{n}", "p", "merged", 100 + n, corrected=True, nudges=4) for n in range(5)]
    proposals = [proposal("p")]
    declined = [proposal(f"i{n}", source="issue", state="declined", at=200 + n) for n in range(2)]
    for one in declined:
        one.updated_ms = one.created_ms
    return runs, [*proposals, *declined]


def _review(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal], now: int
) -> bool:
    """``goals.review`` of ``project`` once ``folio.db`` holds ``runs`` and ``proposals``, as
    its own when the project is not :data:`KEY` (each row under an id of that project)."""
    if project != KEY:
        runs = [
            replace(run, id=f"{project}-{run.id}", proposal=f"{project}-{run.proposal}")
            for run in runs
        ]
        proposals = [replace(p, id=f"{project}-{p.id}") for p in proposals]
        for row in (*runs, *proposals):
            row.project = project
    keep(store, runs, proposals)
    return goals.review(store, project, now)


def test_two_not_worth_in_a_row_rest_the_kind_of_goal(plain: FolioStore) -> None:
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "nudges", "not_worth", now)
    assert worth.resting(plain, KEY, now + DAY) == {}, "once is not twice in a row"
    second = _ask_and_answer(plain, "g2", "nudges", "not_worth", now + worth.WEEK_MS)
    until = second.closed_ms + worth.REST_MS
    assert worth.resting(plain, KEY, second.closed_ms) == {"nudges": until}
    assert worth.counts(plain, KEY, second.closed_ms)["goals"][0]["rest_until_ms"] == until

    # While it rests no goal of that kind opens; the other kinds still do.
    runs, proposals = _wants_nudges()
    _review(plain, KEY, runs, proposals, until - 1)
    assert [g.kind for g in plain.goals(KEY, states=("open",))] == ["level"]
    # Only in its own project.
    _review(plain, "other", runs, proposals, until - 1)
    assert sorted(g.kind for g in plain.goals("other", states=("open",))) == ["level", "nudges"]
    # Once the rest is over the record opens it again.
    _review(plain, KEY, runs, proposals, until)
    assert sorted(g.kind for g in plain.goals(KEY, states=("open",))) == ["level", "nudges"]


def test_not_worth_it_twice_on_a_kind_of_work_rests_no_kind_of_goal(plain: FolioStore) -> None:
    """Only a kind of goal rests: two "not worth it" in a row on runs of one kind of work
    rest nothing, and the record lists no kind of goal for them."""
    now = 2 * DAY
    _answer_run(plain, KEY, "r1", "fix", "not_worth", now)
    _answer_run(plain, KEY, "r2", "fix", "not_worth", now + worth.WEEK_MS)
    at = now + worth.WEEK_MS + 2
    assert worth.resting(plain, KEY, at) == {}
    counted = worth.counts(plain, KEY, at)
    assert counted["goals"] == []
    assert [(c["kind"], c["not_worth"]) for c in counted["cells"]] == [("fix", 2)]


def test_worth_it_between_two_not_worth_it_rests_nothing(plain: FolioStore) -> None:
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "nudges", "not_worth", now)
    _ask_and_answer(plain, "g2", "nudges", "worth", now + worth.WEEK_MS)
    third = _ask_and_answer(plain, "g3", "nudges", "not_worth", now + 2 * worth.WEEK_MS)
    assert worth.resting(plain, KEY, third.closed_ms) == {}
    # Not worth it on another kind does not count toward this one.
    _ask_and_answer(plain, "g4", "level", "not_worth", now + 3 * worth.WEEK_MS)
    assert worth.resting(plain, KEY, now + 4 * worth.WEEK_MS) == {}
    # A "worth it" on a resting kind ends its rest at once.
    _ask_and_answer(plain, "g5", "nudges", "not_worth", now + 4 * worth.WEEK_MS)
    assert "nudges" in worth.resting(plain, KEY, now + 5 * worth.WEEK_MS - 1)
    _ask_and_answer(plain, "g6", "nudges", "worth", now + 5 * worth.WEEK_MS)
    assert worth.resting(plain, KEY, now + 5 * worth.WEEK_MS + 2) == {}


def test_while_the_level_kind_rests_no_level_goal_opens(plain: FolioStore) -> None:
    """No level goal is open and the record asks for one: while the level kind rests none
    opens, the other kinds still do; once the rest is over it opens."""
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "level", "not_worth", now)
    second = _ask_and_answer(plain, "g2", "level", "not_worth", now + worth.WEEK_MS)
    until = second.closed_ms + worth.REST_MS
    assert worth.resting(plain, KEY, until - 1) == {"level": until}
    assert plain.goals(KEY, states=("open",)) == []
    runs, proposals = _wants_nudges()
    _review(plain, KEY, runs, proposals, until - 1)
    assert [g.kind for g in plain.goals(KEY, states=("open",))] == ["nudges"]
    _review(plain, KEY, runs, proposals, until)
    assert sorted(g.kind for g in plain.goals(KEY, states=("open",))) == ["level", "nudges"]


def test_a_resting_level_kind_keeps_at_most_two_goals_open(
    plain: FolioStore, tmp_path: Path
) -> None:
    """A level goal the project fell below waits while the kind rests: nothing takes its
    place, and it still counts toward the two open goals, though the record asks for two
    goals of other kinds besides."""
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "level", "not_worth", now)
    second = _ask_and_answer(plain, "g2", "level", "not_worth", now + worth.WEEK_MS)
    later = second.closed_ms + 1
    # A level-2 goal is open, but the project is at level 1 now (no level-2 run counted).
    plain.open_goal(
        Goal(
            id="lv2",
            project=KEY,
            kind="level",
            subject="2",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            after_ms=later,
            opened_ms=later,
        )
    )
    runs, proposals = _wants_source_and_nudges()
    _review(plain, KEY, runs, proposals, later + 1)
    open_now = plain.goals(KEY, states=("open",))
    assert sorted((g.kind, g.subject) for g in open_now) == [("level", "2"), ("source", "issue")]
    assert len(open_now) == goals.MAX_OPEN
    # Without the rest the same record supersedes the level-2 goal by one for level 1.
    unrested = FolioStore(tmp_path / "unrested.db")
    unrested.open_goal(
        Goal(
            id="lv2",
            project=KEY,
            kind="level",
            subject="2",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            after_ms=later,
            opened_ms=later,
        )
    )
    _review(unrested, KEY, runs, proposals, later + 1)
    kept = unrested.goals(KEY, states=("open",))
    assert sorted((g.kind, g.subject) for g in kept) == [("level", "1"), ("source", "issue")]
    assert unrested.goals(KEY, states=("superseded",))[0].id == "lv2"
    unrested.close()


def test_a_resting_kind_other_than_level_still_lets_the_level_goal_be_replaced(
    plain: FolioStore,
) -> None:
    """docs/folio.md: only while the *level* kind rests is a level goal kept when the
    project falls a level. With "fewer follow-up orders" resting, a level-2 goal the
    project fell below is superseded by one for level 1, as it is without any rest."""
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "nudges", "not_worth", now)
    second = _ask_and_answer(plain, "g2", "nudges", "not_worth", now + worth.WEEK_MS)
    later = second.closed_ms + 1
    assert worth.resting(plain, KEY, later) == {"nudges": second.closed_ms + worth.REST_MS}
    plain.open_goal(
        Goal(
            id="lv2",
            project=KEY,
            kind="level",
            subject="2",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            after_ms=later,
            opened_ms=later,
        )
    )
    runs, proposals = _wants_source_and_nudges()
    _review(plain, KEY, runs, proposals, later + 1)
    assert [g.id for g in plain.goals(KEY, states=("superseded",))] == ["lv2"]
    open_now = plain.goals(KEY, states=("open",))
    assert sorted((g.kind, g.subject) for g in open_now) == [("level", "1"), ("source", "issue")]


# ------------------------------------------------------------------ never while a review waits


def test_no_question_while_a_run_waits_for_the_persons_review(plain: FolioStore) -> None:
    runs = [ended("r1", "p1", "merged", 1_000)]
    proposals = [
        proposal("p1"),
        Proposal(id="p2", project=KEY, source="scout", kind="fix", title="t", prompt="x"),
    ]
    waiting = plain.open_run(proposals[1], 1)
    plain.save_run(waiting, state="review")
    now = 2 * DAY
    assert worth.step(plain, _here(), _facts(runs, proposals), now) is False
    assert worth.questions(plain) == []
    plain.save_run(waiting, state="merged")
    assert worth.step(plain, _here(), _facts(runs, proposals), now + 1)
    asked = worth.questions(plain)[0]
    assert worth.shown(plain, now + 2, {KEY}) == asked
    # A run that comes into review later hides the open question until it is decided.
    another = plain.open_run(proposals[1], 1)
    plain.save_run(another, state="review")
    assert worth.shown(plain, now + 3, {KEY}) is None
    assert worth.page(plain, now + 3, {KEY}) == {"asking": True, "question": None}
    plain.save_run(another, state="closed")
    assert worth.shown(plain, now + 4, {KEY}) == asked
    # A question about a project Folio no longer looks after is not shown.
    assert worth.shown(plain, now + 4, {"another"}) is None


def test_a_run_still_being_built_holds_nothing_back(plain: FolioStore) -> None:
    """Only a run that waits for the person's review keeps the question back: one still
    being built waits for nobody, so the question is asked and shown beside it."""
    runs = [ended("r1", "p1", "merged", 1_000)]
    proposals = [proposal("p1")]
    work = Proposal(id="p2", project=KEY, source="scout", kind="test", title="t", prompt="x")
    building = plain.open_run(work, 2)
    assert building.state == "building"
    now = 2 * DAY
    assert worth.step(plain, _here(), _facts(runs, proposals), now)
    (asked,) = worth.questions(plain)
    assert worth.shown(plain, now + 1, {KEY}) == asked


def test_a_review_in_a_project_folio_no_longer_looks_after_holds_nothing_back(
    plain: FolioStore,
) -> None:
    """The page shows no project that is switched off, gone or no longer active, so a run
    of one in review is a review the person can neither see nor decide: it keeps the
    question back neither from being asked nor from being shown."""
    runs = [ended("r1", "p1", "merged", 1_000)]
    proposals = [proposal("p1")]
    elsewhere = Proposal(id="q1", project="off", source="scout", kind="fix", title="t", prompt="x")
    plain.save_run(plain.open_run(elsewhere, 1), state="review")
    now = 2 * DAY
    assert worth.step(plain, _here(), _facts(runs, proposals), now)
    (asked,) = worth.questions(plain)
    assert asked.project == KEY
    assert worth.shown(plain, now + 1, {KEY}) == asked
    # Once Folio looks after that project again, its review comes first.
    assert worth.shown(plain, now + 1, {KEY, "off"}) is None


@pytest.mark.parametrize("left", ["off", "gone", "inactive"])
def test_folio_asks_while_a_project_it_left_holds_a_run_in_review(
    tmp_path: Path, clock: SimClock, left: str
) -> None:
    """Folio's own pass and page, with a second project switched off, gone, or an "auto"
    project no longer active, that holds a run in review: the question is asked in the
    project Folio looks after, and the page shows it."""
    store = _store(tmp_path)
    _project(store)
    if left == "off":
        _project(store, "elsewhere", choice="off")
    elif left == "gone":
        _project(store, "elsewhere")
        store.mark_gone({KEY})
    else:
        _project(store, "elsewhere", choice="auto", active=False)
    (there,) = [p for p in store.projects(include_gone=True) if p.key == "elsewhere"]
    assert not there.enabled
    waiting = Proposal(
        id="q1", project="elsewhere", source="scout", kind="fix", title="t", prompt="x"
    )
    store.save_run(store.open_run(waiting, 1), state="review")
    folio = _folio(store)
    _merge(store, 1)
    clock.advance(HOUR)
    assert folio.learn()
    (asked,) = worth.questions(store)
    assert asked.project == KEY
    # The page (GET /api/folio) and the answer to a POST (the switch, left on) both show it.
    assert folio._overview()["worth"]["question"]["id"] == asked.id
    assert asyncio.run(folio.ask_worth(True))["question"]["id"] == asked.id
    store.close()


def test_a_blocked_project_holds_the_question_back_in_the_pass_and_on_the_page(
    tmp_path: Path, clock: SimClock
) -> None:
    """A project whose folder lost its git repository stays switched on: it keeps its tab,
    and its run in review stays in "Needs you". Folio's pass and the page take the same
    projects, so while that review waits no question is asked, rather than one asked that
    the page never shows and that disappears unanswered, its piece of work used up."""
    store = _store(tmp_path)
    _project(store)
    _project(store, "stuck")
    waiting = Proposal(id="q1", project="stuck", source="scout", kind="fix", title="t", prompt="x")
    review = store.save_run(store.open_run(waiting, 1), state="review")
    _project(store, "stuck", blocked="Not a git repository")
    (there,) = [p for p in store.projects() if p.key == "stuck"]
    assert there.enabled and there.blocked
    folio = _folio(store)
    _merge(store, 1)
    clock.advance(HOUR)
    folio.learn()
    page = folio._overview()
    assert [p["key"] for p in page["projects"] if p["enabled"]] == [KEY, "stuck"]
    assert [r["id"] for r in page["runs"] if r["state"] == "review"] == [review.id]
    assert worth.questions(store) == []
    assert page["worth"]["question"] is None
    assert asyncio.run(folio.ask_worth(True))["question"] is None
    # The person decided the review: the next pass asks, and the page shows it.
    store.save_run(review, state="closed")
    clock.advance(HOUR)
    assert folio.learn()
    (asked,) = worth.questions(store)
    assert (asked.project, asked.state) == (KEY, "open")
    assert folio._overview()["worth"]["question"]["id"] == asked.id
    assert asyncio.run(folio.ask_worth(True))["question"]["id"] == asked.id
    store.close()


# ------------------------------------------------------------------ the answer


def test_an_answer_keeps_the_sentence_word_for_word(plain: FolioStore) -> None:
    now = 2 * DAY
    asked = _ask_and_answer(plain, "g1", "level", "", now)
    # Spaces at both ends, a line break and characters outside ASCII all stay as they were.
    said = "  Useful, but too dear:\n two days — for one naïve line.  "
    with pytest.raises(worth.Refused):
        worth.answer(plain, asked.id, "maybe", said, now + 1)
    with pytest.raises(worth.Refused):
        worth.answer(plain, asked.id, "worth", "x" * (worth.NOTE_CHARS + 1), now + 1)
    with pytest.raises(worth.Refused):
        worth.answer(plain, "no-such-question", "worth", "", now + 1)
    kept = worth.answer(plain, asked.id, "not_worth", said, now + 2)
    assert worth.question(plain, asked.id) == kept
    assert kept.note == said and kept.answer == "not_worth" and kept.state == "answered"
    # Answered once: never again, and the file itself refuses to rewrite it.
    with pytest.raises(worth.Refused):
        worth.answer(plain, asked.id, "worth", "", now + 3)
    conn, _lock = plain.database()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE worth SET answer = 'worth' WHERE id = ?", (asked.id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE worth SET topic = 'goal:nudges' WHERE id = ?", (asked.id,))
    # A sentence of nothing but blanks is no sentence.
    other = _ask_and_answer(plain, "g2", "level", "", now + worth.WEEK_MS)
    assert worth.answer(plain, other.id, "worth", " \n ", now + worth.WEEK_MS + 1).note == ""


def test_folio_db_refuses_to_rewrite_what_an_open_question_asked(plain: FolioStore) -> None:
    """docs/folio.md: "folio.db refuses an update of what a question asked". While the
    question is open, each thing it asked is refused by the file itself, whoever writes;
    what an answer writes is not among them, so the question still takes one. Once it
    ended unanswered, it stays as it ended."""
    asked = _ask_and_answer(plain, "g1", "level", "", 2 * DAY)
    conn, _lock = plain.database()
    for column, value in (
        ("id", "goal-g9"),
        ("project", "other"),
        ("about", "run"),
        ("ref", "g9"),
        ("topic", "goal:nudges"),
        ("facts", "{}"),
        ("finished_ms", 1),
        ("asked_ms", 1),
        ("until_ms", 1),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="a question keeps what it asked"):
            conn.execute(f"UPDATE worth SET {column} = ? WHERE id = ?", (value, asked.id))  # noqa: S608 - a fixed column name
    assert worth.question(plain, asked.id) == asked
    assert worth.answer(plain, asked.id, "worth", "", 2 * DAY + 1).state == "answered"
    unanswered = _ask_and_answer(plain, "g2", "level", "", 2 * DAY + worth.WEEK_MS)
    assert worth.set_asking(plain, False, unanswered.asked_ms + 1)
    with pytest.raises(sqlite3.IntegrityError, match="a question that ended stays as it ended"):
        conn.execute("UPDATE worth SET state = 'open' WHERE id = ?", (unanswered.id,))


def test_an_answer_the_file_did_not_take_is_refused(
    plain: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Folio's pass may end a question between the moment an answer reads it open and the
    moment the answer is written. The file takes no answer then, and the person is told
    so, never that it was taken."""
    asked = _ask_and_answer(plain, "g1", "level", "", 2 * DAY)
    worth.answer(plain, asked.id, "worth", "", 2 * DAY + 1)
    monkeypatch.setattr(worth, "question", lambda store, question_id: asked)  # read as open
    with pytest.raises(worth.Refused) as refused:
        worth.answer(plain, asked.id, "not_worth", "No.", 2 * DAY + 2)
    assert refused.value.code == "not_open"
    monkeypatch.undo()
    kept = worth.question(plain, asked.id)
    assert kept is not None and (kept.answer, kept.note) == ("worth", "")


def test_a_sentence_of_exactly_the_longest_length_is_kept(plain: FolioStore) -> None:
    """1,000 characters is the most the text box and the route take: kept whole. One more
    is refused, never cut, even a blank one: it would be kept word for word too."""
    asked = _ask_and_answer(plain, "g1", "level", "", 2 * DAY)
    longest = "é" * (worth.NOTE_CHARS - 1) + "."
    for longer in (longest + "x", longest + " "):
        with pytest.raises(worth.Refused):
            worth.answer(plain, asked.id, "worth", longer, 2 * DAY + 1)
    kept = worth.answer(plain, asked.id, "worth", longest, 2 * DAY + 2)
    assert kept.note == longest and len(kept.note) == worth.NOTE_CHARS
    assert worth.question(plain, asked.id).note == longest  # type: ignore[union-attr]


def test_a_refusal_says_why_with_a_code_the_page_words(plain: FolioStore) -> None:
    """Each refusal carries one of four codes, which the page puts in the person's
    language; the English sentence stays for everyone else."""
    asked = _ask_and_answer(plain, "g1", "level", "", 2 * DAY)

    def code(question: str, said: str, note: str, at: int) -> str:
        with pytest.raises(worth.Refused) as refused:
            worth.answer(plain, question, said, note, at)
        return refused.value.code

    assert code(asked.id, "maybe", "", 2 * DAY + 1) == "wrong_answer"
    assert code(asked.id, "worth", "x" * 1_001, 2 * DAY + 1) == "too_long"
    assert code("no-such-question", "worth", "", 2 * DAY + 1) == "no_question"
    worth.answer(plain, asked.id, "worth", "", 2 * DAY + 2)
    assert code(asked.id, "worth", "", 2 * DAY + 3) == "not_open"
    late = _ask_and_answer(plain, "g2", "level", "", 2 * DAY + worth.WEEK_MS)
    assert code(late.id, "worth", "", late.until_ms) == "not_open"
    assert worth.REFUSALS == ("wrong_answer", "too_long", "no_question", "not_open")


def test_the_longest_sentence_is_a_thousand_characters(plain: FolioStore) -> None:
    """docs/folio.md: "an optional sentence of up to 1,000 characters"; the page reads the
    same number from the question it shows."""
    asked = _ask_and_answer(plain, "g1", "level", "", 2 * DAY)
    assert worth.to_json(asked)["note_chars"] == 1_000
    with pytest.raises(worth.Refused):
        worth.answer(plain, asked.id, "worth", "z" * 1_001, 2 * DAY + 1)
    kept = worth.answer(plain, asked.id, "worth", "z" * 1_000, 2 * DAY + 2)
    assert len(kept.note) == 1_000


# ------------------------------------------------------------------ the switch


def test_the_switch_turns_the_question_off_and_changes_nothing_else(plain: FolioStore) -> None:
    now = 2 * DAY
    _ask_and_answer(plain, "g1", "nudges", "not_worth", now)
    second = _ask_and_answer(plain, "g2", "nudges", "not_worth", now + worth.WEEK_MS)
    open_one = _ask_and_answer(plain, "g3", "level", "", now + 2 * worth.WEEK_MS)
    at = open_one.asked_ms + 1
    rests, counted = worth.resting(plain, KEY, at), worth.counts(plain, KEY, at)

    assert worth.set_asking(plain, False, at) is True
    assert worth.asking(plain) is False
    assert plain.meta("worth.asking") == "0", "docs/folio.md: the switch lives in meta"
    assert worth.question(plain, open_one.id).state == "unanswered"  # type: ignore[union-attr]
    assert worth.page(plain, at, {KEY}) == {"asking": False, "question": None}
    # Off: nothing is asked, however long it stays off ...
    _met(plain, "g4", "level", at + worth.WEEK_MS)
    assert worth.step(plain, _here(), _facts([], []), at + 2 * worth.WEEK_MS) is False
    assert len(worth.questions(plain)) == 3
    # ... and nothing else changed: the answers, the counts and the rest stand.
    assert worth.resting(plain, KEY, at) == rests == {"nudges": second.closed_ms + worth.REST_MS}
    assert worth.counts(plain, KEY, at) == counted
    # On again: the next question when one is due.
    assert worth.set_asking(plain, True, at + 2 * worth.WEEK_MS) is False
    assert worth.step(plain, _here(), _facts([], []), at + 2 * worth.WEEK_MS)


def test_stop_asking_while_the_pass_reads_the_period_asks_nothing(plain: FolioStore) -> None:
    """The person presses "Stop asking" (the route's own thread) after Folio's pass read the
    switch, while it reads the period: the pass asks nothing. No question stands open with
    the switch off, the week is not used up, and after "Ask again" the next pass asks."""
    now = 2 * DAY
    _met(plain, "g1", "level", now - HOUR)

    def switched_off_meanwhile(key: str, since: int) -> tuple[list[Run], list[Proposal]]:
        assert worth.set_asking(plain, False, now) is False  # nothing open to end yet
        return [], []

    assert worth.step(plain, _here(), switched_off_meanwhile, now) is False
    assert worth.asking(plain) is False
    assert worth.questions(plain) == []
    assert worth.due(plain, now + DAY)
    assert worth.set_asking(plain, True, now + HOUR) is False
    assert worth.step(plain, _here(), _facts([], []), now + HOUR)
    (asked,) = worth.questions(plain, states=("open",))
    assert (asked.ref, asked.asked_ms) == ("g1", now + HOUR)


class _WatchedLock:
    """The store's lock, watched. Once a thread is armed (:meth:`arm`), the first moment it
    holds the lock no more, ``then`` runs before that thread goes on: whatever another
    thread does then, it does between two of the armed thread's locked sections, as the
    app's threads may."""

    def __init__(self, inner: threading.RLock) -> None:
        self._inner = inner
        self._held: dict[int, int] = {}
        self._armed: tuple[int, Callable[[], None]] | None = None

    def arm(self, then: Callable[[], None]) -> None:
        self._armed = (threading.get_ident(), then)

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        got = self._inner.acquire(blocking, timeout)
        if got:
            me = threading.get_ident()
            self._held[me] = self._held.get(me, 0) + 1
        return got

    def release(self) -> None:
        me = threading.get_ident()
        self._held[me] -= 1
        self._inner.release()
        armed = self._armed
        if armed is not None and armed[0] == me and not self._held[me]:
            self._armed = None
            armed[1]()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.release()


def _in_a_thread(work: Callable[[], Any]) -> list[Any]:
    """Run ``work`` in a thread of its own, as the app runs the person's switch and Folio's
    pass, and wait for it (10 s at most): what it returned, or what it raised."""
    done: list[Any] = []

    def run() -> None:
        try:
            done.append(work())
        except BaseException as exc:  # noqa: BLE001 - handed to the test, which raises it
            done.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)
    assert done, "the other thread did not finish within 10 s"
    if isinstance(done[0], BaseException):
        raise done[0]
    return done


def test_stop_asking_pressed_as_the_pass_writes_the_question_ends_it(
    plain: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person presses "Stop asking" (a thread of its own) the first moment the pass,
    writing its question, holds the store's lock no more. The pass reads the switch again
    and writes the question in one locked section, so that moment comes only once the
    question is written, and the switch ends it: none stands open with the switch off.
    Were the last look and the write two sections, or the look outside the lock, the
    switch would land between them and the pass would write a question that stays open."""
    now = 2 * DAY
    _met(plain, "g1", "level", now - HOUR)
    watched = _WatchedLock(plain.database()[1])
    monkeypatch.setattr(plain, "_lock", watched)
    write = worth._ask
    pressed: list[Any] = []

    def writing(store: FolioStore, chosen: worth.Candidate, at: int) -> worth.Question | None:
        watched.arm(
            lambda: pressed.extend(_in_a_thread(lambda: worth.set_asking(plain, False, at)))
        )
        return write(store, chosen, at)

    monkeypatch.setattr(worth, "_ask", writing)
    assert worth.step(plain, _here(), _facts([], []), now)
    assert pressed == [True], "the switch came once the question was written, and ended it"
    assert worth.asking(plain) is False
    assert [(q.ref, q.state) for q in worth.questions(plain)] == [("g1", "unanswered")]


def test_a_pass_that_comes_in_once_stop_asking_ended_the_question_asks_nothing(
    plain: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Folio's pass (a thread of its own) comes in the first moment "Stop asking" holds the
    store's lock no more after it ended the open question. The switch is written and the
    question ended in one locked section, so that moment comes only once the switch is
    off, and the pass asks nothing. Were the question ended first and the switch written
    in another section, or with no lock around both, the pass would come in between,
    read the switch still on, and ask a question that stays open with the switch off."""
    now = 2 * DAY
    _met(plain, "g1", "level", now - HOUR)
    watched = _WatchedLock(plain.database()[1])
    monkeypatch.setattr(plain, "_lock", watched)
    close = worth._close_open
    passes: list[Any] = []

    def closing(store: FolioStore, at: int, *, only_due: bool) -> bool:
        if not only_due:  # the switch ends the open question
            watched.arm(
                lambda: passes.extend(
                    _in_a_thread(lambda: worth.step(plain, _here(), _facts([], []), at))
                )
            )
        return close(store, at, only_due=only_due)

    monkeypatch.setattr(worth, "_close_open", closing)
    assert worth.set_asking(plain, False, now) is False
    assert passes == [False], "the pass came in once the switch was off, and asked nothing"
    assert worth.asking(plain) is False
    assert worth.questions(plain) == []
    assert worth.due(plain, now)


def test_stop_asking_pressed_while_folio_s_pass_asks(
    tmp_path: Path, clock: SimClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same through Folio itself, the pass and the switch each in a thread of its own as
    in the app: the pass has read the switch and reads the period when "Stop asking"
    arrives, and it goes on only once the switch is written."""
    store = _store(tmp_path)
    _project(store)
    folio = _folio(store)
    _merge(store, 1)
    clock.advance(HOUR)
    reader = folio._merged_since
    reading, switched = threading.Event(), threading.Event()

    def held(key: str, since: int) -> tuple[list[Run], list[Proposal]]:
        found = reader(key, since)
        reading.set()
        assert switched.wait(10), "the switch never came"
        return found

    monkeypatch.setattr(folio, "_merged_since", held)

    async def both() -> dict[str, Any]:
        passing = asyncio.ensure_future(asyncio.to_thread(folio.learn))
        assert await asyncio.to_thread(reading.wait, 10), "the pass never read the period"
        page = await folio.ask_worth(False)
        switched.set()
        await passing
        return page

    try:
        assert asyncio.run(both()) == {"asking": False, "question": None}
        assert worth.asking(store) is False
        assert worth.questions(store) == []
        assert worth.due(store, clock())
    finally:
        store.close()


async def test_an_answer_and_the_switch_each_tell_the_window(
    tmp_path: Path, clock: SimClock
) -> None:
    """The window reloads the page when Folio tells it something changed: after an answer
    and after the switch, each, as after every other thing the person does in Folio."""
    told: list[Any] = []

    async def publish(event: Any) -> None:
        told.append(event)

    async def notices(count: int) -> list[str]:
        """What the window was told once it was told ``count`` things, or after 5 s."""
        for _ in range(100):  # Folio gathers what changed within 0.4 s into one notice
            if len(told) >= count:
                break
            await asyncio.sleep(0.05)
        return [type(event).__name__ for event in told]

    store = _store(tmp_path)
    _project(store)
    folio = _folio(store, publish)
    _merge(store, 1)
    clock.advance(HOUR)
    assert folio.learn()
    (asked,) = worth.questions(store)
    folio.start()
    try:
        await folio.answer_worth(asked.id, "worth")
        assert await notices(1) == ["FolioChanged"]
        await folio.ask_worth(False)
        assert await notices(2) == ["FolioChanged", "FolioChanged"]
    finally:
        await folio.close()
        store.close()


# ------------------------------------------------------------------ the page and the route


@pytest.fixture
async def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: SimClock
) -> AsyncIterator[tuple[TestClient, TestClient, FolioStore]]:
    """A project Folio looks after, one merged run, and the pass that asks about it; then
    the person at the window (the app's session cookie) and an agent (none)."""
    world = make_world(tmp_path, monkeypatch)
    key = world.add(sandbox(tmp_path), threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    world.store.set_project(key, choice="on", mode=2)
    _merge(world.store, 1, key=key)
    clock.advance(HOUR)
    assert world.folio.learn()
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # an agent has no browser session
    yield person, agent, world.store
    world.store.close()


def test_the_page_carries_the_question_and_the_counts(
    client: tuple[TestClient, TestClient, FolioStore],
) -> None:
    http, _agent, store = client
    page = http.get("/api/folio").json()
    question = page["worth"]["question"]
    (known,) = page["record"]
    (run,) = store.runs()
    assert page["worth"]["asking"] is True
    assert question["project"] == known["project"] == run.project
    assert (question["about"], question["ref"]) == ("run", run.id)
    assert question["facts"] == {"title": "Work 1", "kind": "fix"}
    assert question["until_ms"] - question["asked_ms"] == worth.OPEN_MS
    assert sorted(question) == sorted(
        (
            "id",
            "project",
            "about",
            "ref",
            "topic",
            "facts",
            "finished_ms",
            "asked_ms",
            "until_ms",
            "note_chars",
        )
    )
    assert known["worth"] == {"goals": [], "cells": []}


def test_only_the_person_answers_and_the_answer_counts(
    client: tuple[TestClient, TestClient, FolioStore],
) -> None:
    http, agent, store = client
    question = http.get("/api/folio").json()["worth"]["question"]
    body = {"question": question["id"], "answer": "worth", "note": "Saved me an hour."}
    assert agent.post("/api/folio/worth", json=body).status_code == 403
    assert worth.question(store, question["id"]).state == "open"  # type: ignore[union-attr]
    answered = http.post("/api/folio/worth", json=body)
    assert answered.status_code == 200
    assert answered.json() == {"asking": True, "question": None}
    kept = worth.question(store, question["id"])
    assert kept is not None and (kept.answer, kept.note) == ("worth", "Saved me an hour.")
    (known,) = http.get("/api/folio").json()["record"]
    cells = known["worth"]["cells"]
    assert [(c["kind"], c["worth"], c["answered"]) for c in cells] == [("fix", 1, 1)]
    # Answered once only: refused with the code the page words in the person's language.
    again = http.post("/api/folio/worth", json=body)
    assert again.status_code == 409
    assert again.json()["detail"] == {
        "code": "not_open",
        "message": "this question is not open any more",
    }
    unknown = http.post("/api/folio/worth", json={**body, "question": "no-such-question"})
    assert (unknown.status_code, unknown.json()["detail"]["code"]) == (409, "no_question")


def test_get_api_folio_holds_the_question_back_for_the_projects_it_shows(
    client: tuple[TestClient, TestClient, FolioStore],
) -> None:
    """The page the frontend reads: a run in review in a project switched off, which the
    page does not show, hides nothing; one in a blocked project, which keeps its tab,
    hides the question until it is decided."""
    http, _agent, store = client
    question = http.get("/api/folio").json()["worth"]["question"]
    assert question is not None

    def waiting(key: str, choice: str, blocked: str) -> Run:
        _project(store, key, choice=choice, blocked=blocked)
        work = Proposal(
            id=f"w-{key}", project=key, source="scout", kind="fix", title="t", prompt="x"
        )
        return store.save_run(store.open_run(work, 1), state="review")

    waiting("off", "off", "")
    page = http.get("/api/folio").json()
    assert "off" not in [p["key"] for p in page["projects"] if p["enabled"]]
    assert page["worth"]["question"]["id"] == question["id"]
    stuck = waiting("stuck", "on", "Not a git repository")
    page = http.get("/api/folio").json()
    assert "stuck" in [p["key"] for p in page["projects"] if p["enabled"]]
    assert page["worth"]["question"] is None
    store.save_run(stuck, state="closed")
    assert http.get("/api/folio").json()["worth"]["question"]["id"] == question["id"]


def test_the_route_keeps_a_sentence_of_the_longest_length(
    client: tuple[TestClient, TestClient, FolioStore],
) -> None:
    http, _agent, store = client
    question = http.get("/api/folio").json()["worth"]["question"]
    longest = "y" * worth.NOTE_CHARS
    body = {"question": question["id"], "answer": "worth", "note": longest}
    assert http.post("/api/folio/worth", json=body).status_code == 200
    assert worth.question(store, question["id"]).note == longest  # type: ignore[union-attr]


def test_the_route_takes_an_answer_or_the_switch(
    client: tuple[TestClient, TestClient, FolioStore],
) -> None:
    http, agent, store = client
    question = http.get("/api/folio").json()["worth"]["question"]
    for wrong in (
        {},
        {"answer": "worth"},
        {"question": question["id"], "answer": "worth", "asking": False},
        {"question": question["id"], "answer": "perhaps"},
        {"question": question["id"], "answer": "worth", "note": "x" * (worth.NOTE_CHARS + 1)},
        {"question": "q" * 201, "answer": "worth"},
    ):
        assert http.post("/api/folio/worth", json=wrong).status_code == 422, wrong
    # A question's id of 200 characters is read, and there is no such question.
    longest = http.post("/api/folio/worth", json={"question": "q" * 200, "answer": "worth"})
    assert (longest.status_code, longest.json()["detail"]["code"]) == (409, "no_question")
    assert agent.post("/api/folio/worth", json={"asking": False}).status_code == 403
    assert worth.asking(store) is True
    off = http.post("/api/folio/worth", json={"asking": False})
    assert off.status_code == 200 and off.json() == {
        "asking": False,
        "question": None,
    }
    assert worth.asking(store) is False
    assert http.get("/api/folio").json()["worth"] == {
        "asking": False,
        "question": None,
    }
    on = http.post("/api/folio/worth", json={"asking": True})
    assert on.status_code == 200 and on.json()["asking"] is True


def test_the_page_and_the_route_take_the_same_thousand_characters(
    client: tuple[TestClient, TestClient, FolioStore],
) -> None:
    """The text box takes as many characters as the question the page shows says, and the
    route keeps exactly that many: 1,000, and one more is refused before it is read."""
    http, _agent, store = client
    question = http.get("/api/folio").json()["worth"]["question"]
    assert question["note_chars"] == 1_000
    body = {"question": question["id"], "answer": "worth"}
    too_long = http.post("/api/folio/worth", json={**body, "note": "y" * 1_001})
    assert too_long.status_code == 422
    assert worth.question(store, question["id"]).state == "open"  # type: ignore[union-attr]
    assert http.post("/api/folio/worth", json={**body, "note": "y" * 1_000}).status_code == 200
    assert worth.question(store, question["id"]).note == "y" * 1_000  # type: ignore[union-attr]


# ------------------------------------------------------------------ the pass reads what changed


def _sqlite_steps(store: FolioStore, work: Any) -> int:
    """The steps SQLite's machine takes on the store's connection while ``work`` runs: they
    grow with every row a query visits or returns, and never with the wall clock."""
    conn, _lock = store.database()
    steps = [0]

    def count() -> int:
        steps[0] += 1
        return 0

    conn.set_progress_handler(count, 1)
    try:
        work()
    finally:
        conn.set_progress_handler(None, 1)
    return steps[0]


def test_a_pass_reads_what_finished_in_the_period_never_the_whole_history(
    tmp_path: Path, clock: SimClock
) -> None:
    """docs/performance.md, "cost follows change": while a question is due and nothing
    finished in the last fourteen days, Folio's pass (every two minutes) asks nothing,
    and it takes about the same steps over ten times the history of merged runs and met
    goals, instead of reading every project's runs and proposals again."""

    def steps_with(history: int) -> int:
        store = FolioStore(tmp_path / f"history-{history}.db")
        for key in ("a", "b", "c"):
            _project(store, key)
            for n in range(history):
                _merge(store, n, key=key)
                _met(store, f"{key}-g{n}", "nudges", clock.peek(), key=key)
        clock.advance(30 * DAY)
        folio = _folio(store)
        assert worth.due(store, clock.peek())
        taken = _sqlite_steps(store, lambda: folio._ask_worth(clock()))
        assert worth.questions(store) == []
        store.close()
        return taken

    short, long = steps_with(10), steps_with(100)
    assert long < 1.2 * short, (short, long)


def test_a_folio_db_from_before_the_question_gets_the_indexes_its_pass_reads_through(
    tmp_path: Path,
) -> None:
    """The pass reads the merged runs and the met goals of the period through an index on
    each. A ``folio.db`` written before those indexes, with its runs and goals, gets both
    when the app opens it, on the columns the pass filters by, the runs' with the id they
    are ordered by among those of one millisecond; so does one whose runs index an
    earlier version wrote without it."""
    path = tmp_path / "folio.db"
    old = FolioStore(path)
    _merge(old, 1)
    _met(old, "g1", "nudges", 2 * DAY)
    old.close()
    raw = sqlite3.connect(path)  # the file as an older Folio left it
    raw.execute("DROP INDEX runs_project")
    raw.execute("DROP INDEX goals_settled")
    raw.commit()
    raw.close()
    store = FolioStore(path)
    conn, _lock = store.database()

    def columns(index: str) -> list[str]:
        return [str(row[2]) for row in conn.execute(f"PRAGMA index_info({index})")]

    assert columns("runs_project") == ["project", "state", "updated_ms", "id"]
    assert columns("goals_settled") == ["project", "state", "settled_ms"]
    assert [r.state for r in store.runs(project=KEY)] == ["merged"]
    assert [g.id for g in store.goals(KEY)] == ["g1"]
    store.close()
    raw = sqlite3.connect(path)  # the runs index as an earlier version wrote it
    raw.execute("DROP INDEX runs_project")
    raw.execute("CREATE INDEX runs_project ON runs(project, state, updated_ms)")
    raw.commit()
    raw.close()
    store = FolioStore(path)
    conn, _lock = store.database()
    assert columns("runs_project") == ["project", "state", "updated_ms", "id"]
    assert [r.state for r in store.runs(project=KEY)] == ["merged"]
    store.close()
