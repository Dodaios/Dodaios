"""Why a goal was missed: the causes the counts name, a scripted reviewer, and what each
cause decides (``dodaios/folio/autopsy.py``). No model and no network: the reviewer is a
script, its seats are listed by the test."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import autopsy, goals
from dodaios.folio import store as store_mod
from dodaios.folio.autopsy import Case
from dodaios.folio.store import FolioStore, Goal, Proposal, Run
from dodaios.folio.supervisor import CLI_KEPT_FAILING, TURN_ERROR
from dodaios.self_build.brain import Seat
from dodaios.self_change import surfaces
from dodaios.ui.web.folio_routes import router

from .test_folio_learning import ended, proposal
from .test_folio_runs import ready
from .world import World, make_world

#: The moment the goal opened: runs before it are its baseline, runs after it its window.
OPENED = 50
#: When the goal's window is judged.
NOW = 1_000
#: What the window's failed runs left as their note.
FAILED = (
    "no progress after 3 follow-up orders: the tests in test_mul.py still fail",
    "asked more than 4 questions",
    "the change removed calc.add, which three callers still import",
    "no progress after 3 follow-up orders: the work is not finished",
    "the check of the result found something: mul(2, 3) returned 5",
)
#: A passage of the third run's note: the quote a sound reviewer gives.
QUOTE = "removed calc.add, which three callers"
#: The seat that built the runs, and the one that reviews them.
BUILDER, REVIEWER = "ollama", "second-seat"


class Reviewer:
    """A scripted reviewer: the same answer on the same seat for every case, or no seat."""

    def __init__(self, answer: dict[str, Any] | None, seat: str = REVIEWER) -> None:
        self.answer, self.seat = answer, seat
        self.cases: list[Case] = []

    async def __call__(self, case: Case) -> tuple[dict[str, Any], str] | None:
        self.cases.append(case)
        return None if self.answer is None else (self.answer, self.seat)


def _run(
    ident: str,
    state: str,
    at: int,
    *,
    note: str = "",
    summary: str = "",
    corrected: bool = False,
    nudges: int = 0,
) -> Run:
    data = {"corrected": corrected, "nudges": nudges, "provider": BUILDER, "summary": summary}
    return Run(
        id=ident, proposal="p", project="k", state=state, data=data, note=note, updated_ms=at
    )


def _before(marks: str) -> list[Run]:
    """Level-1 runs before the goal, the oldest first: ``c`` clean, ``f`` failed."""
    states = {"c": "merged", "f": "failed"}
    return [_run(f"b{n}", states[mark], 10 + n) for n, mark in enumerate(marks)]


def _failed(start: int = 100, name: str = "w", nudges: int = 0) -> list[Run]:
    """Five failed level-1 runs after the goal, each with its note."""
    return [
        _run(f"{name}{n}", "failed", start + n, note=FAILED[n], nudges=nudges) for n in range(5)
    ]


def _goal(store: FolioStore, before: list[Run]) -> Goal:
    """A level-1 goal (three clean runs of the next five) that counted ``before``."""
    clean = sum(1 for run in before if run.state == "merged")
    return store.open_goal(
        Goal(
            id="",
            project="k",
            kind="level",
            subject="1",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            baseline={"counted": len(before), "value": clean},
            after_ms=OPENED,
            opened_ms=OPENED,
            trigger={"kind": "below_top_level", "runs": [], "proposals": []},
            guardrails=[{"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}],
        )
    )


def _ended(store: FolioStore, goal: Goal) -> Goal:
    (found,) = [g for g in store.goals("k") if g.id == goal.id]
    return found


def _far_behind(store: FolioStore) -> tuple[Goal, list[Run], list[Proposal]]:
    """Ten clean runs before the goal, five failures after it: at the baseline's rate (10 of
    10) no window is this low, so the counts cannot explain the miss."""
    before = _before("c" * 10)
    return _goal(store, before), [*before, *_failed()], [proposal("p")]


async def _autopsy(
    store: FolioStore,
    runs: list[Run],
    proposals: list[Proposal],
    reviewer: Reviewer,
    now: int = NOW,
) -> tuple[Goal, Goal | None]:
    """What ``Folio.learn`` then ``Folio.autopsies`` do: the miss waits, its reviewer is asked,
    the goal ends with the cause. ``(the missed goal, the follow-up it opened)``."""
    goals.review(store, "k", runs, proposals, now, defer=True)
    (waiting,) = goals.due(store, "k", runs, proposals)
    goal, result, window = waiting
    found = autopsy.case(store, goal, result, window, {p.id: p.title for p in proposals})
    finding = await autopsy.examine(found, reviewer)
    follow = goals.settle_missed(store, goal, finding, runs, proposals, now, result=result)
    return _ended(store, goal), follow


def _answer(cause: str, run: str = "w2", quote: str = QUOTE) -> dict[str, Any]:
    return {
        "cause": cause,
        "evidence": [{"run": run, "quote": quote}],
        "why": "The proposal asked to rename a function its callers still use.",
    }


def test_a_learner_cannot_move_the_bar_a_missed_goal_is_judged_by() -> None:
    """The autopsy decides whether a miss was chance, and reads its verdict through the
    goals, the record, the capability rule and the store: all of them are kernel paths."""
    for name in ("autopsy", "capability", "goals", "record", "store"):
        assert surfaces.is_kernel_path(f"dodaios/folio/{name}.py"), name


# ------------------------------------------------------------------ by counts


def test_below_is_the_lower_tail_of_the_binomial_distribution_at_the_baselines_rate() -> None:
    # The worst window of each kind of goal against the best baseline it can open with.
    assert autopsy.below(0, 5, Fraction(3, 5)) == pytest.approx(32 / 3125), "level: 1 in 98"
    assert autopsy.below(0, 4, Fraction(2, 4)) == pytest.approx(1 / 16), "source: 1 in 16"
    assert autopsy.below(0, 5, Fraction(2, 5)) == pytest.approx(243 / 3125), "nudges: 1 in 13"
    assert autopsy.below(1, 5, Fraction(3, 5)) == pytest.approx(272 / 3125)
    assert autopsy.below(2, 5, Fraction(3, 5)) == pytest.approx(992 / 3125)
    assert autopsy.below(3, 5, Fraction(0)) == 1.0, "nothing went well before: nor now"
    assert autopsy.below(4, 5, Fraction(1)) == 0.0, "everything went well before"
    assert autopsy.below(5, 5, Fraction(1)) == 1.0


def test_a_miss_within_what_the_runs_before_explain_is_chance_and_teaches_nothing(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("cccff")
    goal = _goal(store, before)
    window = [_run("w0", "merged", 100), _run("w1", "merged", 101), *_failed(102)[:3]]
    reviewer = Reviewer(_answer("execution"))

    assert goals.review(store, "k", [*before, *window], [proposal("p")], NOW, defer=True)
    missed = _ended(store, goal)
    assert missed.state == "missed"
    # Two of five against three of five before: at that rate a window this low turns up in
    # about one window of three.
    assert missed.reason == {
        "code": "target_missed",
        "cause": "chance",
        "by": "counts",
        "counts": {
            "window": {"value": 2, "of": 5},
            "before": {"value": 3, "of": 5},
            "too_few": False,
        },
    }
    assert store.lessons("k") == [], "chance never writes a lesson"
    assert reviewer.cases == [], "chance is a matter of counts: nobody is asked"


def test_too_few_runs_before_the_goal_is_chance(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("cc")
    goal = _goal(store, before)
    goals.review(store, "k", [*before, *_failed()], [proposal("p")], NOW, defer=True)
    missed = _ended(store, goal)
    assert missed.reason["cause"] == "chance"
    assert missed.reason["counts"] == {
        "window": {"value": 0, "of": 5},
        "before": {"value": 2, "of": 2},
        "too_few": True,
    }
    assert store.lessons("k") == []


def test_a_miss_far_behind_the_runs_before_waits_for_its_reviewer(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)

    goals.review(store, "k", runs, proposals, NOW, defer=True)
    assert _ended(store, goal).state == "open", "the counts cannot tell: it waits"
    (waiting,) = goals.due(store, "k", runs, proposals)
    assert waiting[0].id == goal.id
    assert (waiting[1]["counted"], waiting[1]["value"]) == (5, 0)
    assert [run.id for run in waiting[2]] == ["w0", "w1", "w2", "w3", "w4"]
    assert [g.kind for g in store.goals("k", states=("open",))] == ["level"], "its place is held"

    # Without a reviewer the same miss ends at once, as not examined.
    goals.review(store, "k", runs, proposals, NOW + 1)
    missed = _ended(store, goal)
    assert missed.state == "missed"
    assert missed.reason == {
        "code": "target_missed",
        "cause": "not_examined",
        "missing": "no_reviewer",
    }
    (lesson,) = store.lessons("k")
    assert "0 of 5 level-1 runs merged unchanged" in lesson["text"]
    assert "Why:" not in lesson["text"], "no cause was proved"


@pytest.mark.parametrize("before", [10, 0])
def test_a_window_behind_a_coding_cli_that_kept_failing_is_the_surroundings(
    tmp_path: Path, before: int
) -> None:
    """Checked before chance: with nothing before the goal, chance would explain it too."""
    store = FolioStore(tmp_path / "f.db")
    earlier = _before("c" * before)
    goal = _goal(store, earlier)
    held = _run("h", "stopped", 99, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    goals.review(store, "k", [*earlier, held, *_failed()], [proposal("p")], NOW, defer=True)
    missed = _ended(store, goal)
    assert missed.reason == {
        "code": "target_missed",
        "cause": "surroundings",
        "by": "counts",
        "counts": {"hit": {"value": 5, "of": 5}},
        "runs": ["h"],
    }
    assert store.lessons("k") == [], "the surroundings never write a lesson"


def test_a_usage_limit_is_not_the_surroundings(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)
    held = _run("h", "stopped", 99, note="the coding CLI stopped: usage limit reached")
    goals.review(store, "k", [*runs, held], proposals, NOW, defer=True)
    assert _ended(store, goal).state == "open", "it waits for its reviewer"


def test_turns_that_ended_in_errors_of_the_coding_cli_are_the_surroundings(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    window = [
        _run("w0", "failed", 100, note=FAILED[0]),
        _run("w1", "failed", 101, note=crashed),
        _run("w2", "failed", 102, note=FAILED[2]),
        _run("w3", "merged", 103),
        _run("w4", "failed", 104, note=FAILED[4]),
    ]
    goals.review(store, "k", [*before, *window], [proposal("p")], NOW, defer=True)
    missed = _ended(store, goal)
    # The merge of w3 ends the broken stretch: three of five ended in it.
    assert missed.reason["cause"] == "surroundings"
    assert missed.reason["counts"] == {"hit": {"value": 3, "of": 5}}
    assert missed.reason["runs"] == ["w1"]


def test_less_than_half_the_window_in_a_broken_stretch_is_not_the_surroundings(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    window = [
        _run("w0", "failed", 100, note=FAILED[0]),
        _run("w1", "failed", 101, note=crashed),
        _run("w2", "merged", 102),
        _run("w3", "failed", 103, note=FAILED[3]),
        _run("w4", "failed", 104, note=FAILED[4]),
    ]
    runs = [*before, *window]
    assert autopsy.surroundings(window, runs, goal.after_ms) is None, "two of five: merge"
    goals.review(store, "k", runs, [proposal("p")], NOW, defer=True)
    assert _ended(store, goal).state == "open", "one clean of five against ten of ten"


@pytest.mark.parametrize(
    ("broken", "cause"),
    [
        ("held at 13", None),
        ("b3", None),
        ("b4", None),
        ("held at 16", "surroundings"),
    ],
    ids=[
        "held-before-the-goal",
        "turn-errors-in-the-baseline",
        "turn-errors-in-the-run-the-goal-opened-on",
        "held-after-the-goal-opened",
    ],
)
def test_a_run_that_broke_before_the_goal_opened_says_nothing_about_its_window(
    tmp_path: Path, broken: str, cause: str | None
) -> None:
    """3 clean of the last 5, the best record below a level, with a coding CLI that broke
    after the last merge: Folio opens the level goal from it itself, counted from the moment
    the fifth run settled. Five ordinary failures follow, with no merge between. A run that
    broke before the goal opened, the last one its baseline counted included, did nothing to
    that window: the miss waits for its reviewer. One that broke after it opened breaks the
    window's stretch."""
    store = FolioStore(tmp_path / "f.db")
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    held = f"{CLI_KEPT_FAILING}the process exited with code 1"
    notes = {"b3": FAILED[1], "b4": FAILED[1], broken: crashed}
    before = [*_before("ccc"), _run("b3", "failed", 14, note=notes["b3"])]
    before.append(_run("b4", "failed", 15, note=notes["b4"]))
    early = [_run("h", "stopped", 13, note=held)] if broken == "held at 13" else []
    assert goals.review(store, "k", [*before, *early], [proposal("p")], 15)
    (goal,) = store.goals("k", states=("open",))
    assert (goal.baseline, goal.after_ms) == ({"counted": 5, "value": 3}, 15)

    late = [_run("h", "stopped", 16, note=held)] if broken == "held at 16" else []
    runs = [*before, *early, *late, *_failed()]
    found = goals.diagnose(store, goal, runs, [proposal("p")])
    if cause is None:
        assert found is None, "0 of 5 after 3 of 5 is for the reviewer"
        goals.review(store, "k", runs, [proposal("p")], NOW, defer=True)
        (waiting,) = goals.due(store, "k", runs, [proposal("p")])
        assert waiting[0].id == goal.id
    else:
        assert found is not None
        assert (found.cause, found.runs) == (cause, ("h",))
        assert found.counts == {"hit": {"value": 5, "of": 5}}


def test_a_broken_stretch_follows_the_moment_runs_ended_not_their_ids(tmp_path: Path) -> None:
    """Run ids are random: they say nothing of when a run ended. A run held at 60 because its
    coding CLI kept failing ("z1"), then a merge at 61 ("a1"): the merge ends that stretch,
    and the five failures after it are ordinary. In the order of their ids the merge would
    come first and the held run last, in the stretch of the failures."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    held = _run("z1", "stopped", 60, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    runs = [*before, held, _run("a1", "merged", 61), *_failed()]
    assert autopsy.surroundings(_failed(), runs, goal.after_ms) is None
    assert goals.diagnose(store, goal, runs, [proposal("p")]) is None, "for the reviewer"

    unmerged = [run for run in runs if run.id != "a1"]
    found = autopsy.surroundings(_failed(), unmerged, goal.after_ms)
    assert found is not None
    assert (found.runs, found.counts) == (("z1",), {"hit": {"value": 5, "of": 5}})


def test_a_level_goal_folio_opened_reaches_its_reviewer_when_its_window_falls_far_below(
    tmp_path: Path,
) -> None:
    """The best record a project below a level can have is 3 clean of its last 5 (2 failed
    keep it there). Folio opens the level goal from it itself; a window of 0 of 5 turns up
    once in 98 windows at that rate, so the counts do not explain it and the reviewer is
    asked. A window of 1 of 5 turns up once in 11: chance."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("cfcfc")
    # The pass in which the fifth run settled opens the goal: that run ended at the moment
    # the goal counts from, and it is part of the baseline.
    assert goals.review(store, "k", before, [proposal("p")], before[-1].updated_ms)
    (goal,) = store.goals("k", states=("open",))
    assert (goal.kind, goal.subject, goal.baseline) == ("level", "1", {"counted": 5, "value": 3})
    assert goal.after_ms == before[-1].updated_ms

    runs = [*before, *_failed()]
    assert goals.diagnose(store, goal, runs, [proposal("p")]) is None
    goals.review(store, "k", runs, [proposal("p")], NOW, defer=True)
    (waiting,) = goals.due(store, "k", runs, [proposal("p")])
    assert waiting[0].id == goal.id, "0 of 5 after 3 of 5 waits for its reviewer"

    one = [_run("w0", "merged", 100), *_failed(101)[:4]]
    found = goals.diagnose(store, goal, [*before, *one], [proposal("p")])
    assert found is not None and found.cause == "chance"
    assert found.counts == {
        "window": {"value": 1, "of": 5},
        "before": {"value": 3, "of": 5},
        "too_few": False,
    }


def _scout(ident: str, state: str, at: int, run: str = "") -> Proposal:
    return proposal(ident, source="scout", state=state, at=at, run=run)


def test_a_source_goal_counts_the_proposals_that_were_not_declined(tmp_path: Path) -> None:
    """A source goal is missed when too many of its next proposals were declined or
    discarded; what went its way is every other end."""
    store = FolioStore(tmp_path / "f.db")
    looked = [
        _scout("a", "merged", 10),
        _scout("b", "declined", 11),
        _scout("c", "failed", 12),
        _scout("d", "discarded", 13),
    ]
    goals.review(store, "k", [], looked, 20)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "source"]
    later = [
        _scout("e", "declined", 100),
        _scout("f", "closed", 101),
        _scout("g", "discarded", 102),
        _scout("h", "declined", 103),
    ]
    goals.review(store, "k", [], [*looked, *later], NOW, defer=True)
    missed = _ended(store, goal)
    assert missed.state == "missed", "chance: it does not wait for a reviewer"
    # One of four went the goal's way, two of four before: at that rate 5 windows in 16.
    assert missed.reason["cause"] == "chance"
    assert missed.reason["counts"] == {
        "window": {"value": 1, "of": 4},
        "before": {"value": 2, "of": 4},
        "too_few": False,
    }
    assert store.lessons("k") == []


def test_a_nudges_goal_counts_the_runs_with_at_most_its_target_of_follow_ups(
    tmp_path: Path,
) -> None:
    """A nudges goal asks for a median of at most 1 follow-up order; what went its way is a
    run with at most 1."""
    store = FolioStore(tmp_path / "f.db")
    looked = [ended(f"b{n}", "q", "failed", 10 + n, nudges=n) for n in (3, 3, 3, 0, 1)]
    work = [proposal("p"), proposal("q", level=2)]
    goals.review(store, "k", looked, work, 20)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "nudges"]
    window = [ended(f"w{n}", "q", "failed", 100 + n, nudges=n) for n in (2, 2, 2, 3, 1)]
    goals.review(store, "k", [*looked, *window], work, NOW, defer=True)
    missed = _ended(store, goal)
    assert missed.state == "missed"
    # One of five had at most 1 follow-up order, two of five before: chance.
    assert missed.reason["cause"] == "chance"
    assert missed.reason["counts"] == {
        "window": {"value": 1, "of": 5},
        "before": {"value": 2, "of": 5},
        "too_few": False,
    }


def test_exactly_half_a_window_in_a_broken_stretch_is_the_surroundings(tmp_path: Path) -> None:
    """At least half: a source goal's window of 4 proposals, 2 of whose runs ended in the
    stretch a coding CLI that kept failing broke."""
    store = FolioStore(tmp_path / "f.db")
    looked = [_scout(f"l{n}", "merged" if n < 2 else "declined", 10 + n) for n in range(4)]
    goals.review(store, "k", [], looked, 20)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "source"]
    held = Run(
        id="h",
        proposal="x",
        project="k",
        state="stopped",
        updated_ms=99,
        note=f"{CLI_KEPT_FAILING}the process exited with code 1",
    )
    runs = [
        held,
        _run("r0", "declined", 100),
        _run("r1", "declined", 101),
        _run("r2", "merged", 102),
        _run("r3", "declined", 103),
    ]
    later = [
        _scout("e", "declined", 100, run="r0"),
        _scout("f", "declined", 101, run="r1"),
        _scout("g", "merged", 102, run="r2"),
        _scout("i", "declined", 103, run="r3"),
    ]
    assert autopsy.surroundings(later, runs, goal.after_ms) is not None
    goals.review(store, "k", runs, [*looked, *later], NOW, defer=True)
    missed = _ended(store, goal)
    assert missed.reason == {
        "code": "target_missed",
        "cause": "surroundings",
        "by": "counts",
        "counts": {"hit": {"value": 2, "of": 4}},
        "runs": ["h"],
    }


# ------------------------------------------------------------------ the reviewer


@pytest.mark.parametrize("cause", ["wrong_goal", "wrong_plan", "execution", "surroundings"])
async def test_each_cause_the_reviewer_proves_ends_the_goal(tmp_path: Path, cause: str) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)
    reviewer = Reviewer(_answer(cause))

    missed, _ = await _autopsy(store, runs, proposals, reviewer)

    assert missed.state == "missed"
    reason = dict(missed.reason)
    reason.pop("until_ms", None)
    assert reason == {
        "code": "target_missed",
        "cause": cause,
        "by": "review",
        "runs": ["w2"],
        "evidence": [{"run": "w2", "quote": QUOTE}],
        "why": "The proposal asked to rename a function its callers still use.",
        "seat": REVIEWER,
    }
    (case,) = reviewer.cases
    assert [run["run"] for run in case.runs] == ["w0", "w1", "w2", "w3", "w4"]
    assert case.runs[2]["note"] == FAILED[2] and case.providers == {BUILDER}
    assert case.goal["reached"] == {"value": 0, "of": 5}
    lessons = [row["text"] for row in store.lessons("k")]
    if cause == "surroundings":
        assert lessons == [], "the surroundings never write a lesson"
    else:
        (lesson,) = lessons
        assert f'Why: {goals.CAUSE_WORDS[cause]}, as run w2 shows: "{QUOTE}"' in lesson


async def test_a_wrong_goal_rests_that_kind_of_goal(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("wrong_goal")))
    until = missed.reason["until_ms"]
    assert until == NOW + autopsy.GOAL_REST_MS and follow is None
    assert autopsy.resting(store, "k", NOW) == {("level", "1")}

    goals.review(store, "k", runs, proposals, NOW + 1)
    assert store.goals("k", states=("open",)) == [], "the record asks for it, it rests"
    goals.review(store, "k", runs, proposals, until + 1)
    (again,) = store.goals("k", states=("open",))
    assert (again.kind, again.subject) == ("level", "1"), "after the rest it is set again"


def test_the_goal_above_a_level_that_rests_is_given_up_and_the_cap_holds(tmp_path: Path) -> None:
    """The project fell back to level 1, whose goal rests after a wrong goal. Nothing takes
    the place of its level-2 goal, so that goal ends as given up (Folio fills no window
    above the project's level by itself) instead of staying open beside two new goals."""
    store = FolioStore(tmp_path / "f.db")
    rested = _goal(store, [])
    store.settle_goal(
        rested,
        "missed",
        {"counted": 5, "value": 0},
        60,
        reason={"code": "target_missed", "cause": "wrong_goal", "until_ms": NOW + 1},
    )
    upper = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="level",
            subject="2",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            baseline={"counted": 5, "value": 3},
            after_ms=70,
            opened_ms=70,
            trigger={"kind": "below_top_level", "runs": [], "proposals": []},
            guardrails=[{"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}],
        )
    )
    # Five failed level-1 runs with many follow-up orders, two of four scout ideas declined.
    work = [proposal("p")] + [
        _scout(f"s{n}", "declined" if n < 2 else "merged", 100 + n) for n in range(4)
    ]
    runs = [ended(f"r{n}", "p", "failed", 200 + n, nudges=3) for n in range(5)]

    assert goals.review(store, "k", runs, work, NOW)
    gone = _ended(store, upper)
    assert (gone.state, gone.reason) == ("given_up", {"code": "level_fell"})
    opened = store.goals("k", states=("open",))
    assert sorted((g.kind, g.subject) for g in opened) == [("nudges", ""), ("source", "scout")]
    assert len(opened) <= goals.MAX_OPEN

    # Without the rest the level-1 goal opens and supersedes it, as before.
    other = FolioStore(tmp_path / "g.db")
    upper = other.open_goal(replace(upper, id=""))
    goals.review(other, "k", runs, work, NOW)
    (now_open,) = [g for g in other.goals("k", states=("open",)) if g.kind == "level"]
    gone = _ended(other, upper)
    assert (gone.state, gone.reason) == ("superseded", {"code": "level_fell", "by": now_open.id})
    assert len(other.goals("k", states=("open",))) <= goals.MAX_OPEN


async def test_a_wrong_plan_leaves_a_lesson_the_idea_step_reads(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    _, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("wrong_plan")))
    assert follow is None
    # What the idea step is given (``research.Research.discover``): the project's lessons.
    (lesson,) = [row["text"] for row in store.lessons("k", limit=12)]
    assert lesson.startswith("Folio missed its own goal for level 2: 0 of 5 level-1 runs")
    assert f'Why: the proposals behind it were badly cut, as run w2 shows: "{QUOTE}"' in lesson


async def test_a_failed_execution_opens_a_follow_up_that_names_its_parent(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("execution")))

    assert follow is not None
    (opened,) = store.goals("k", states=("open",))
    assert opened.id == follow.id
    assert opened.parents == [{"kind": "goal", "id": missed.id}]
    assert opened.trigger == {
        "kind": autopsy.FOLLOW_UP,
        "runs": ["w0", "w1", "w2", "w3", "w4"],
        "proposals": [],
    }
    assert (opened.kind, opened.subject, opened.metric, opened.target, opened.span) == (
        "level",
        "1",
        "clean_runs",
        3,
        5,
    )
    # The same bet again: it is judged against what the missed goal started from.
    assert (opened.baseline, opened.guardrails) == (missed.baseline, missed.guardrails)
    assert opened.baseline == {"counted": 10, "value": 10}
    assert opened.after_ms >= max(run.updated_ms for run in runs), "only new runs count"
    assert len(store.lessons("k")) == 1

    goals.review(store, "k", runs, proposals, NOW + 1)
    still = store.goals("k", states=("open",))
    assert [g.id for g in still] == [follow.id], "it holds the place of the level goal"
    assert len(still) <= goals.MAX_OPEN


async def test_a_follow_up_missed_again_goes_to_its_reviewer(tmp_path: Path) -> None:
    """Ten clean runs, then a window of 0 of 5 the reviewer proves was execution: the
    follow-up opens. Five more ordinary failures miss it too. Against the 10 of 10 the bet
    started from no window is this low, so the counts cannot explain it: the reviewer is
    asked again, and the cause it proves leaves its lesson and the next follow-up."""
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    _, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("execution")))
    assert follow is not None
    later = [*runs, *_failed(2 * NOW, "x")]

    goals.review(store, "k", later, proposals, 3 * NOW, defer=True)
    assert _ended(store, follow).state == "open", "the counts cannot tell: it waits"
    (waiting,) = goals.due(store, "k", later, proposals)
    assert waiting[0].id == follow.id

    reviewer = Reviewer(_answer("execution", run="x2"))
    missed, after = await _autopsy(store, later, proposals, reviewer, now=3 * NOW)
    assert missed.id == follow.id
    assert (missed.reason["cause"], missed.reason["by"]) == ("execution", "review")
    (case,) = reviewer.cases
    assert [run["run"] for run in case.runs] == ["x0", "x1", "x2", "x3", "x4"]
    assert after is not None and after.parents == [{"kind": "goal", "id": follow.id}]
    assert after.baseline == {"counted": 10, "value": 10}
    assert len(store.lessons("k")) == 2


async def test_a_follow_up_is_judged_against_the_baseline_of_the_goal_it_follows(
    tmp_path: Path,
) -> None:
    """3 clean of the last 5: Folio opens the level goal from that record. Its window of 0 of
    5, each run after 3 follow-up orders, goes to the reviewer, who proves execution. The
    follow-up keeps the 3 of 5 and the guardrail the missed goal started from, never the
    window that was missed (0 of 5, a median of 3 follow-up orders): at a rate of 0 of 5
    every window would be chance. So 1 of 5 after it is chance read against 3 of 5, 0 of 5
    goes to the reviewer, and so on down a chain of follow-ups."""
    store = FolioStore(tmp_path / "f.db")
    work = [proposal("p")]
    before = _before("cfcfc")
    assert goals.review(store, "k", before, work, before[-1].updated_ms)
    (goal,) = store.goals("k", states=("open",))
    runs = [*before, *_failed(nudges=3)]
    missed, follow = await _autopsy(store, runs, work, Reviewer(_answer("execution")))
    assert missed.id == goal.id and follow is not None
    assert (follow.baseline, follow.guardrails) == (goal.baseline, goal.guardrails)
    assert follow.guardrails == [
        {"metric": "median_nudges", "baseline": {"counted": 5, "value": 0}}
    ]

    def one_clean(name: str, start: int) -> list[Run]:
        return [_run(f"{name}0", "merged", start), *_failed(start + 1, name)[1:]]

    read_against_three_of_five = {
        "window": {"value": 1, "of": 5},
        "before": {"value": 3, "of": 5},
        "too_few": False,
    }
    found = goals.diagnose(store, follow, [*runs, *one_clean("y", 2 * NOW)], work)
    assert found is not None and found.cause == "chance"
    assert found.counts == read_against_three_of_five

    none = [*runs, *_failed(2 * NOW, "x")]
    assert goals.diagnose(store, follow, none, work) is None, "0 of 5 after 3 of 5"
    reviewer = Reviewer(_answer("execution", run="x2"))
    _, again = await _autopsy(store, none, work, reviewer, now=3 * NOW)
    assert again is not None and again.baseline == goal.baseline
    found = goals.diagnose(store, again, [*none, *one_clean("y", 4 * NOW)], work)
    assert found is not None and found.counts == read_against_three_of_five


@pytest.mark.parametrize(
    ("answer", "missing"),
    [
        (_answer("execution", quote="the agent deleted every test file"), "quote_not_found"),
        (_answer("execution", run="w1"), "quote_not_found"),
        (_answer("execution", quote="calc.add"), "quote_not_found"),
        (_answer("execution", run="b3"), "run_not_in_window"),
        ({"cause": "execution", "why": "It failed."}, "no_quote"),
        ({"cause": "execution", "evidence": ["w2"]}, "no_quote"),
        (_answer("chance"), "no_cause"),
        ({"cause": ""}, "no_cause"),
        ("execution", "no_answer"),
    ],
    ids=[
        "quote-in-no-run",
        "quote-of-another-run",
        "quote-too-short",
        "run-outside-the-window",
        "no-evidence",
        "evidence-without-a-quote",
        "chance-is-not-the-reviewers",
        "no-cause",
        "not-an-object",
    ],
)
async def test_a_cause_without_a_quote_in_the_stored_text_is_refused(
    tmp_path: Path, answer: Any, missing: str
) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, follow = await _autopsy(store, runs, proposals, Reviewer(answer))
    assert missed.state == "missed" and follow is None
    assert missed.reason == {
        "code": "target_missed",
        "cause": "not_examined",
        "seat": REVIEWER,
        "missing": missing,
    }
    (lesson,) = [row["text"] for row in store.lessons("k")]
    assert "Why:" not in lesson, "a cause that is not proved is not taught"
    assert autopsy.resting(store, "k", NOW) == set()


async def test_a_quote_may_come_from_the_journal_or_the_summary_case_and_spacing_aside(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    window = [*_failed()[:4], _run("w4", "failed", 104, summary="Renamed mul to multiply.")]
    store.write("w3", "turn", "The agent renamed the helper and left two callers behind")
    found = autopsy.case(
        store, _goal(store, []), {"value": 0, "counted": 5}, window, {"p": "Add a mul function"}
    )
    assert found.runs[0]["title"] == "Add a mul function"
    answer = {
        "cause": "execution",
        "evidence": [
            {"run": "w3", "quote": "renamed the helper and LEFT two callers"},
            {"run": "w4", "quote": "  renamed   mul to multiply. "},
            {"run": "w2", "quote": "“the change removed calc.add”"},
        ],
    }
    finding = autopsy.accept(answer, found, seat=REVIEWER)
    assert (finding.cause, finding.by, finding.runs) == ("execution", "review", ("w3", "w4", "w2"))
    assert finding.evidence[1] == {"run": "w4", "quote": "renamed mul to multiply."}


def test_every_quote_is_checked_and_the_goal_keeps_the_first_three() -> None:
    """One made-up quote refuses the cause wherever it stands, the fourth too; a cause with
    more sound quotes than the goal keeps is accepted with the first three."""
    found = Case(
        goal={},
        runs=(),
        stored={f"w{n}": note for n, note in enumerate(FAILED)},
        providers=frozenset(),
    )
    sound = [
        {"run": "w2", "quote": QUOTE},
        {"run": "w0", "quote": "the tests in test_mul.py still fail"},
        {"run": "w4", "quote": "mul(2, 3) returned 5"},
        {"run": "w3", "quote": "the work is not finished"},
    ]
    kept = autopsy.accept({"cause": "execution", "evidence": sound}, found, seat=REVIEWER)
    assert (kept.cause, kept.runs) == ("execution", ("w2", "w0", "w4"))
    assert kept.evidence == tuple(sound[: autopsy.MAX_QUOTES])

    made_up = {"run": "w1", "quote": "the agent deleted the whole repository"}
    for at in range(len(sound) + 1):
        evidence = [*sound[:at], made_up, *sound[at:]]
        refused = autopsy.accept({"cause": "execution", "evidence": evidence}, found)
        assert (refused.cause, refused.missing) == ("not_examined", "quote_not_found"), at
    for last, missing in (
        ({"run": "w9", "quote": QUOTE}, "run_not_in_window"),
        ("w1", "no_quote"),
    ):
        refused = autopsy.accept({"cause": "execution", "evidence": [*sound, last]}, found)
        assert refused.missing == missing


def test_a_quote_is_checked_whole_and_kept_cut() -> None:
    """Every character of a quote must be in the stored text; the goal keeps its first
    :data:`~autopsy.QUOTE_CHARS`, and the reviewer's why cut the same way."""
    passage = " ".join(f"line{n} of the journal" for n in range(40))
    found = Case(goal={}, runs=(), stored={"w0": passage}, providers=frozenset())
    quote = passage[: autopsy.QUOTE_CHARS + 50]
    why = "The coding agent stopped before the tests ran. " * 10
    answer = {"cause": "execution", "evidence": [{"run": "w0", "quote": quote}], "why": why}
    kept = autopsy.accept(answer, found, seat=REVIEWER)
    assert kept.evidence == ({"run": "w0", "quote": quote[: autopsy.QUOTE_CHARS]},)
    assert kept.why == why.strip()[: autopsy.WHY_CHARS]

    made_up = {"run": "w0", "quote": f"{quote} and then it deleted every test"}
    refused = autopsy.accept({"cause": "execution", "evidence": [made_up]}, found)
    assert refused.missing == "quote_not_found", "the whole quote is checked, not what is kept"


def test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut(
    tmp_path: Path,
) -> None:
    """The end of a run's journal says how it ended, which is what a cause is quoted from:
    the reviewer is shown its newest lines, the oldest of them first, each cut, and the note
    and summary cut. Its quotes are checked against everything stored."""
    store = FolioStore(tmp_path / "f.db")
    lines = [f"step {n}: " + "x" * autopsy.LINE_CHARS for n in range(autopsy.JOURNAL_LINES + 8)]
    for line in lines:
        store.write("w0", "turn", line)
    long = "y" * (autopsy.NOTE_CHARS + 1)
    run = _run("w0", "failed", 100, note=long, summary=long)
    found = autopsy.case(store, _goal(store, []), {"value": 0, "counted": 5}, [run], {})
    (shown,) = found.runs
    newest = lines[-autopsy.JOURNAL_LINES :]
    assert shown["journal"] == [line[: autopsy.LINE_CHARS] for line in newest]
    assert shown["journal"][0].startswith("step 8: ")
    assert (shown["note"], shown["summary"]) == (long[: autopsy.NOTE_CHARS],) * 2
    assert all(line in found.stored["w0"] for line in lines)


async def test_a_free_seat_that_fails_is_no_answer_and_no_free_seat_is_no_seat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``brain.ask_seat`` gives nothing when a seat fails, cannot be built or runs out of
    time. The next free seat is asked; when every free seat failed, the goal is not examined
    for want of an answer (``no_answer``), on the last seat asked. ``no_seat`` is for no free
    seat at all."""
    _builders_are_the_providers(monkeypatch)
    config = SimpleNamespace(ui=SimpleNamespace(language="en"))
    found = Case(goal={}, runs=(), stored={"w2": FAILED[2]}, providers=frozenset({BUILDER}))
    listed = [
        Seat(provider=BUILDER, model=None, billing="local"),
        Seat(provider="silent-seat", model=None, billing="subscription"),
        Seat(provider=REVIEWER, model=None, billing="subscription"),
    ]
    asked: list[str] = []

    async def failing(seat: Seat, system: str, text: str, *, max_tokens: int) -> str | None:
        asked.append(seat.provider)
        return None

    def reviewer(offered: list[Seat]) -> autopsy.Examine:
        async def seats() -> list[Any]:
            return offered

        async def examine(case: Case) -> tuple[dict[str, Any] | None, str] | None:
            return await autopsy.ask(config, case, seats=seats, answer=failing)

        return examine

    finding = await autopsy.examine(found, reviewer(listed))
    assert (finding.cause, finding.missing, finding.seat) == ("not_examined", "no_answer", REVIEWER)
    assert asked == ["silent-seat", REVIEWER], "every free seat is asked, none that built a run"

    asked.clear()
    finding = await autopsy.examine(found, reviewer(listed[:1]))
    assert (finding.cause, finding.missing, finding.seat) == ("not_examined", "no_seat", "")
    assert asked == [], "the only seat built the runs: nobody is asked"


async def test_without_a_free_seat_or_an_answer_the_goal_is_not_examined(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, _ = await _autopsy(store, runs, proposals, Reviewer(None))
    assert missed.reason == {"code": "target_missed", "cause": "not_examined", "missing": "no_seat"}

    class Broken(Reviewer):
        async def __call__(self, case: Case) -> tuple[dict[str, Any], str] | None:
            raise RuntimeError("the seat dropped the connection")

    found = Case(goal={}, runs=(), stored={"w0": FAILED[0]}, providers=frozenset())
    assert (await autopsy.examine(found, Broken(None))).missing == "no_answer"
    assert (await autopsy.examine(found, None)).missing == "no_reviewer"
    silent = Reviewer(_answer("execution"))
    empty = Case(goal={}, runs=(), stored={"w0": "\n\n"}, providers=frozenset())
    assert (await autopsy.examine(empty, silent)).missing == "nothing_to_quote"
    assert silent.cases == [], "with nothing to quote nobody is asked"


@pytest.mark.parametrize(
    ("reply", "missing"),
    [
        ("I think the agent failed the work.", "no_answer"),
        ("[1, 2]", "no_answer"),
        ("cause: execution", "no_answer"),
        ('{"cause": "execution", "evidence": [', "no_answer"),
        ("{cause: execution, evidence: w2}", "no_answer"),
        ('"execution"', "no_answer"),
        ("{}", "no_cause"),
        ('Here it is: {"cause": "bad luck"}', "no_cause"),
    ],
)
async def test_a_reply_that_holds_no_json_object_is_not_answered(
    reply: str, missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``no_answer``: the reviewer did not answer with a JSON object. ``no_cause``: it did,
    and named none of the causes it may name."""
    _builders_are_the_providers(monkeypatch)
    config = SimpleNamespace(ui=SimpleNamespace(language="en"))
    found = Case(goal={}, runs=(), stored={"w2": FAILED[2]}, providers=frozenset({BUILDER}))

    async def seats() -> list[Any]:
        return [Seat(provider=REVIEWER, model=None, billing="subscription")]

    async def answer(seat: Seat, system: str, text: str, *, max_tokens: int) -> str | None:
        return reply

    async def reviewer(case: Case) -> tuple[dict[str, Any] | None, str] | None:
        return await autopsy.ask(config, case, seats=seats, answer=answer)

    finding = await autopsy.examine(found, reviewer)
    assert (finding.cause, finding.missing, finding.seat) == ("not_examined", missing, REVIEWER)


async def test_a_goal_settled_twice_opens_one_follow_up(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    goals.review(store, "k", runs, proposals, NOW, defer=True)
    (waiting,) = goals.due(store, "k", runs, proposals)
    goal, result, window = waiting
    stale = replace(goal)
    found = autopsy.case(store, goal, result, window, {})
    finding = autopsy.accept(_answer("execution"), found, seat=REVIEWER)

    first = goals.settle_missed(store, goal, finding, runs, proposals, NOW, result=result)
    assert first is not None
    again = goals.settle_missed(store, goal, finding, runs, proposals, NOW, result=result)
    late = goals.settle_missed(store, stale, finding, runs, proposals, NOW, result=result)
    assert again is None and late is None, "it ended already: nothing follows twice"
    assert [g.id for g in store.goals("k", states=("open",))] == [first.id]
    assert len(store.lessons("k")) == 1


def _builders_are_the_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    """The seats that built the runs are their providers. The real map also asks the chat
    service which seat each provider's coding CLI answers for
    (``test_the_seat_a_provider_ran_on_is_avoided_too``); the mutation gate runs these tests
    without the chat service's packages."""
    monkeypatch.setattr(autopsy, "builders", lambda providers: frozenset(providers))


async def test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _builders_are_the_providers(monkeypatch)
    config = SimpleNamespace(ui=SimpleNamespace(language="en"))
    found = Case(goal={"kind": "level"}, runs=(), stored={}, providers=frozenset({BUILDER}))
    listed = [
        Seat(provider=BUILDER, model=None, billing="local"),
        Seat(provider="busy-seat", model=None, billing="subscription"),
        Seat(provider="silent-seat", model=None, billing="subscription"),
        Seat(provider=REVIEWER, model=None, billing="subscription"),
    ]
    asked: list[tuple[str, str, int]] = []

    async def seats() -> list[Any]:
        return listed

    async def answer(seat: Seat, system: str, text: str, *, max_tokens: int) -> str | None:
        asked.append((seat.provider, system, max_tokens))
        return None if seat.provider == "silent-seat" else '{"cause": "execution"}'

    said = await autopsy.ask(
        config, found, occupied_seats=lambda: {"busy-seat"}, seats=seats, answer=answer
    )
    assert said == ({"cause": "execution"}, REVIEWER)
    assert [seat for seat, _, _ in asked] == ["silent-seat", REVIEWER], "built, busy: skipped"
    assert asked[0][1].startswith(autopsy.REVIEWER) and asked[0][2] == autopsy.REVIEW_TOKENS

    asked.clear()
    busy = await autopsy.ask(
        config, found, occupied_seats=lambda: {"*"}, seats=seats, answer=answer
    )
    assert busy is None and asked == [], "every seat busy in the foreground: nobody is asked"


def test_the_seat_a_provider_ran_on_is_avoided_too(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.agent_chat import service

    monkeypatch.setattr(service, "resolve_runner", lambda provider, surface: "claude-cli")
    assert autopsy.builders(frozenset({"claude-api"})) == {"claude-api", "claude-cli"}


def test_a_waiting_goal_of_a_project_switched_off_is_judged_not_given_up(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)
    goals.review(store, "k", runs, proposals, NOW, defer=True)
    assert goals.give_up(store, "k", runs, proposals, "project_off", NOW + 1) is True
    missed = _ended(store, goal)
    assert (missed.state, missed.reason["missing"]) == ("missed", "no_reviewer")


# ------------------------------------------------------------------ in the loop


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


async def _a_miss_the_counts_cannot_explain(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Goal, list[Run]]:
    """A project with ten clean runs, then a level goal whose window of five failed: the
    counts cannot explain the miss. ``(the goal, its window's runs)``."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    ticks = iter(range(store_mod.now_ms() + 1, store_mod.now_ms() + 10_000))
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))
    (work,) = store.proposals(project=key)
    for _ in range(10):
        store.save_run(store.open_run(work, 1), state="merged", provider=BUILDER)
    opened = store_mod.now_ms()
    failed = [
        store.save_run(store.open_run(work, 1), state="failed", note=note, provider=BUILDER)
        for note in FAILED
    ]
    for gone in store.goals(key, states=("open",)):
        store.settle_goal(gone, "given_up", {}, opened, reason={"code": "test"})
    goal = store.open_goal(
        Goal(
            id="",
            project=key,
            kind="level",
            subject="1",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            baseline={"counted": 10, "value": 10},
            after_ms=opened,
            opened_ms=opened,
        )
    )
    return goal, failed


async def test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    store = world.store
    reviewer = Reviewer(_answer("execution", run=failed[2].id))
    world.deps.examine = reviewer

    await world.folio.pause(True)
    await world.folio.tick()
    assert _goal_of(store, goal).state == "open" and reviewer.cases == [], "paused: not asked"
    await world.folio.pause(False)

    # A project switched off or blocked is not reviewed: its goal waits, nobody is asked.
    listed = store.projects
    for change in ({"choice": "off"}, {"blocked": "the folder is not a git repository"}):

        def changed(change: dict[str, Any] = change, **kw: Any) -> list[Any]:
            return [replace(project, **change) for project in listed(**kw)]

        monkeypatch.setattr(store, "projects", changed)
        assert await world.folio.autopsies() is False
        assert reviewer.cases == [] and _goal_of(store, goal).state == "open", change
    monkeypatch.setattr(store, "projects", listed)

    world.folio.learn()
    assert _goal_of(store, goal).state == "open", "with a reviewer, the miss waits for it"
    told: list[bool] = []
    monkeypatch.setattr(world.folio, "changed", lambda: told.append(True))
    assert await world.folio.autopsies() is True
    assert told == [True], "the page is told the goal ended"
    missed = _goal_of(store, goal)
    assert (missed.state, missed.reason["cause"]) == ("missed", "execution")
    assert missed.reason["evidence"] == [{"run": failed[2].id, "quote": QUOTE}]
    (case,) = reviewer.cases
    assert [run["run"] for run in case.runs] == [run.id for run in failed]
    assert case.providers == {BUILDER}
    assert await world.folio.autopsies() is False, "nothing waits any more"
    assert told == [True], "nothing ended: the page is not told"

    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    page = TestClient(app).get("/api/folio").json()
    shown = {g["id"]: g for g in page["goals"]}
    assert shown[goal.id]["reason"]["cause"] == "execution"
    assert shown[goal.id]["reason"]["evidence"] == [{"run": failed[2].id, "quote": QUOTE}]
    (follow,) = [g for g in page["goals"] if g["state"] == "open"]
    assert follow["parents"] == [{"kind": "goal", "id": goal.id}]
    assert follow["trigger"]["kind"] == autopsy.FOLLOW_UP


async def test_a_pass_that_is_not_paused_asks_the_reviewer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live app has a reviewer, so a miss the counts cannot explain waits for it: each
    pass that is not paused asks it after learning (``Folio._tick``), and the goal ends and
    frees its place among the 2 open."""
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    reviewer = Reviewer(_answer("execution", run=failed[2].id))
    world.deps.examine = reviewer

    await world.folio.tick()
    missed = _goal_of(world.store, goal)
    assert (missed.state, missed.reason["cause"]) == ("missed", "execution")
    assert [[run["run"] for run in case.runs] for case in reviewer.cases] == [
        [run.id for run in failed]
    ]
    opened = world.store.goals(goal.project, states=("open",))
    assert [g.parents for g in opened if g.trigger.get("kind") == autopsy.FOLLOW_UP] == [
        [{"kind": "goal", "id": goal.id}]
    ]
    await world.folio.tick()
    assert len(reviewer.cases) == 1, "a goal is reviewed once"


def test_the_app_asks_a_reviewer_on_the_configured_seats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``install`` wires the reviewer: the live app asks ``autopsy.ask`` with its config and
    the seats the person is busy on, so a miss the counts cannot explain waits for it."""
    from dodaios.folio import loop

    monkeypatch.setattr(loop, "_current", None)
    config = SimpleNamespace(ui=SimpleNamespace(language="en"))
    asked: list[tuple[Any, Case, set[str]]] = []

    async def ask(
        given: Any, case: Case, *, occupied_seats: Any = None
    ) -> tuple[dict[str, Any] | None, str] | None:
        asked.append((given, case, occupied_seats()))
        return {"cause": ""}, REVIEWER

    monkeypatch.setattr(autopsy, "ask", ask)
    folio = loop.install(tmp_path, lambda: config)
    examine = folio.deps.examine
    assert examine is not None, "the live app asks a reviewer"
    found = Case(goal={}, runs=(), stored={"w0": FAILED[0]}, providers=frozenset({BUILDER}))
    finding = asyncio.run(autopsy.examine(found, examine))
    assert (finding.missing, finding.seat) == ("no_cause", REVIEWER)
    assert asked == [(config, found, set())]


def _goal_of(store: FolioStore, goal: Goal) -> Goal:
    (found,) = [g for g in store.goals(goal.project) if g.id == goal.id]
    return found
