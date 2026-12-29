"""A goal as a bet: trigger, prediction, guardrails, parents and every way it can end."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import goals, record
from dodaios.folio.store import GOAL_ENDS, FolioStore, Goal, Proposal, Run
from dodaios.ui.web.folio_routes import router

from .test_folio_learning import ended, history, proposal
from .test_folio_runs import ready
from .world import World, make_world

#: Every field of a goal in ``GET /api/folio``.
GOAL_FIELDS = {
    "id",
    "project",
    "kind",
    "subject",
    "metric",
    "target",
    "span",
    "unit",
    "baseline",
    "state",
    "progress",
    "opened_ms",
    "settled_ms",
    "trigger",
    "prediction",
    "guardrails",
    "parents",
    "reason",
    # The page's own (#2352): the person's marks, what it counted, what led to it, what it left.
    "pinned",
    "locked",
    "window",
    "behind",
    "followed",
}
#: The ``goals`` table as it was before a goal held a bet.
OLD_GOALS = """
CREATE TABLE goals (
    id         TEXT PRIMARY KEY,
    project    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    subject    TEXT NOT NULL DEFAULT '',
    metric     TEXT NOT NULL,
    target     INTEGER NOT NULL,
    span       INTEGER NOT NULL,
    unit       TEXT NOT NULL,
    baseline   TEXT NOT NULL DEFAULT '{}',
    after_ms   INTEGER NOT NULL DEFAULT 0,
    state      TEXT NOT NULL DEFAULT 'open',
    result     TEXT NOT NULL DEFAULT '{}',
    opened_ms  INTEGER NOT NULL,
    settled_ms INTEGER NOT NULL DEFAULT 0
);
"""


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def _store(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "f.db")


def _open(store: FolioStore, kind: str) -> Goal:
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == kind]
    return goal


def _pushed(start: int, nudges: tuple[int, ...], state: str = "merged") -> list[Run]:
    return [ended(f"r{start + n}", "p", state, start + n, nudges=x) for n, x in enumerate(nudges)]


def _scout(ident: str, state: str, at: int, *, started: bool) -> Proposal:
    return proposal(ident, state=state, at=at, run=f"run-{ident}" if started else "")


# ------------------------------------------------------------------ opening


def test_a_level_goal_opens_with_trigger_prediction_and_guardrail(tmp_path: Path) -> None:
    store = _store(tmp_path)
    # Nine level-1 runs so far, four of them merged as built; the last five hold two.
    runs = history("p", "ccffrxcfc", start=10)
    goals.review(store, "k", runs, [proposal("p")], 1_000)
    goal = _open(store, "level")
    assert goal.baseline == {"counted": 5, "value": 2}
    assert goal.trigger == {
        "kind": "below_top_level",
        "runs": ["p-18", "p-17", "p-16", "p-15", "p-14"],
        "proposals": [],
    }
    # "Expects 2 of 5; so far here 4 of 9": 4 of 9 over a window of 5, to the nearest run.
    assert goal.prediction == {
        "value": 2,
        "span": 5,
        "so_far": {"counted": 9, "value": 4},
        "too_few": False,
        "needed": goals.PREDICT_FROM,
    }
    assert goal.guardrails == [
        {"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}
    ]
    assert goal.parents == [] and goal.reason == {}


def test_a_source_goal_opens_with_trigger_prediction_and_guardrail(tmp_path: Path) -> None:
    store = _store(tmp_path)
    decided = [
        _scout("m1", "merged", 10, started=True),
        _scout("m2", "merged", 20, started=True),
        _scout("a", "declined", 30, started=True),
        _scout("b", "discarded", 40, started=False),
        _scout("m3", "merged", 50, started=True),
    ]
    goals.review(store, "k", [], decided, 100)
    goal = _open(store, "source")
    assert goal.baseline == {"counted": 4, "value": 2}
    assert goal.trigger == {"kind": "unwanted_proposals", "runs": [], "proposals": ["b", "a"]}
    # 2 of all 5 were unwanted: 1.6 of the next 4, so 2.
    assert goal.prediction["value"] == 2 and goal.prediction["span"] == 4
    assert goal.prediction["so_far"] == {"counted": 5, "value": 2}
    assert goal.guardrails == [
        {"metric": "started_proposals", "baseline": {"counted": 4, "value": 3}}
    ]


def test_a_nudges_goal_opens_with_trigger_prediction_and_guardrail(tmp_path: Path) -> None:
    store = _store(tmp_path)
    runs = [*_pushed(10, (0, 0)), *_pushed(20, (3, 4, 3, 0, 5))]
    runs[-1].data["corrected"] = True
    goals.review(store, "k", runs, [proposal("p")], 100)
    goal = _open(store, "nudges")
    assert goal.trigger == {
        "kind": "many_follow_ups",
        "runs": ["r24", "r23", "r22", "r21", "r20"],
        "proposals": [],
    }
    # A median is expected to stay what it was over all seven runs so far.
    assert goal.prediction["value"] == 3.0 and goal.prediction["too_few"] is False
    assert goal.prediction["so_far"] == {"counted": 7, "value": 3.0}
    assert goal.guardrails == [{"metric": "clean_runs", "baseline": {"counted": 5, "value": 4}}]


def test_with_too_few_runs_the_prediction_says_so(tmp_path: Path) -> None:
    store = _store(tmp_path)
    runs = history("p", "cc", start=10)
    goals.review(store, "k", runs, [proposal("p")], 1_000)
    goal = _open(store, "level")
    assert goal.prediction == {
        "value": None,
        "span": 5,
        "so_far": {"counted": 2, "value": 2},
        "too_few": True,
        "needed": 3,
    }
    (shown,) = goals.page(store, "k", runs, [proposal("p")])
    assert shown["prediction"]["too_few"] is True and shown["prediction"]["value"] is None
    # A guardrail whose baseline is shorter than the window cannot be compared either.
    assert shown["guardrails"][0]["too_few"] is True and shown["guardrails"][0]["fell"] is False


def test_every_metric_has_a_direction_and_every_kind_a_guardrail() -> None:
    assert set(goals.GUARDS) == set(goals.TRIGGERS) == {"level", "source", "nudges"}
    assert set(goals.GUARDS.values()) <= set(goals.METRICS)
    assert set(goals.METRICS.values()) == {"at_least", "at_most"}


# ------------------------------------------------------------------ the bet is kept


def test_what_a_goal_asked_for_and_expected_cannot_be_written_again(tmp_path: Path) -> None:
    store = _store(tmp_path)
    runs = history("p", "ccffrxcfc", start=10)
    goals.review(store, "k", runs, [proposal("p")], 1_000)
    goal = _open(store, "level")

    # The store offers two calls that read, one that opens and one that ends a goal. The
    # person's pin and lock live in a table of their own and never touch the goal.
    public = [name for name in dir(store) if "goal" in name and not name.startswith("_")]
    assert sorted(public) == [
        "goal",
        "goal_marks",
        "goals",
        "mark_goal",
        "open_goal",
        "settle_goal",
    ]
    before = store.goal(goal.id)
    store.mark_goal(goal, 1_500, pinned=True, locked=True)
    assert store.goal(goal.id) == before
    # And the file itself refuses, whoever asks.
    raw = sqlite3.connect(store.path, isolation_level=None)
    for column, value in (
        ("target", "1"),
        ("prediction", "'{}'"),
        ("guardrails", "'[]'"),
        ('"trigger"', "'{}'"),
        ("parents", "'[]'"),
        ("span", "1"),
        ("metric", "'median_nudges'"),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="keeps what it asked for"):
            raw.execute(f"UPDATE goals SET {column} = {value} WHERE id = ?", (goal.id,))  # noqa: S608 - fixed test columns

    with pytest.raises(ValueError, match="not an end of a goal"):
        store.settle_goal(goal, "open", {}, 2_000)
    store.settle_goal(goal, "missed", {"counted": 5, "value": 0}, 2_000, reason={"code": "x"})
    # An end is final: a second end changes nothing, in the store or in the file.
    again = store.goals("k", states=("missed",))[0]
    store.settle_goal(again, "met", {"counted": 5, "value": 5}, 3_000)
    with pytest.raises(sqlite3.IntegrityError, match="stays as it ended"):
        raw.execute("UPDATE goals SET state = 'met' WHERE id = ?", (goal.id,))
    raw.close()
    (kept,) = [g for g in store.goals("k") if g.id == goal.id]
    assert (kept.state, kept.settled_ms, kept.reason) == ("missed", 2_000, {"code": "x"})
    assert (kept.target, kept.span, kept.prediction) == (3, 5, goal.prediction)
    assert kept.trigger == goal.trigger and kept.guardrails == goal.guardrails


# ------------------------------------------------------------------ ends


def test_fewer_follow_up_orders_bought_with_fewer_clean_merges_is_met_at_a_cost(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    before = _pushed(20, (3, 4, 3, 0, 5))
    goals.review(store, "k", before, [proposal("p")], 100)
    assert _open(store, "nudges").guardrails[0]["baseline"] == {"counted": 5, "value": 5}

    # Few follow-up orders, but only because the runs failed early.
    after = [*_pushed(200, (0, 0, 1), state="failed"), *_pushed(210, (1, 0))]
    goals.review(store, "k", before + after, [proposal("p")], 300)
    (done,) = [g for g in store.goals("k", states=("met_at_a_cost",)) if g.kind == "nudges"]
    assert done.reason == {"code": "guardrail_fell", "guardrails": ["clean_runs"]}
    assert (done.result["counted"], done.result["value"]) == (5, 0.0)
    assert done.result["guardrails"] == [
        {"metric": "clean_runs", "counted": 5, "value": 2, "fell": True, "too_few": False}
    ]
    assert [g.kind for g in store.goals("k", states=("met",))] == []
    shown = next(
        g for g in goals.page(store, "k", before + after, [proposal("p")]) if g["id"] == done.id
    )
    assert shown["state"] == "met_at_a_cost" and shown["progress"] == {"counted": 5, "value": 0.0}
    assert shown["guardrails"] == [
        {
            "metric": "clean_runs",
            "baseline": {"counted": 5, "value": 5},
            "reading": {"counted": 5, "value": 2},
            "fell": True,
            "too_few": False,
        }
    ]


def test_better_proposals_bought_with_fewer_started_ones_is_met_at_a_cost(tmp_path: Path) -> None:
    store = _store(tmp_path)
    decided = [
        _scout("m1", "merged", 10, started=True),
        _scout("a", "declined", 20, started=True),
        _scout("b", "declined", 30, started=True),
        _scout("m2", "merged", 40, started=True),
    ]
    goals.review(store, "k", [], decided, 100)
    assert _open(store, "source").guardrails[0]["baseline"] == {"counted": 4, "value": 4}

    # Nothing was declined any more, because hardly anything was started: three of the
    # four were rejected by the person before a run.
    later = [
        _scout("n1", "rejected", 200, started=False),
        _scout("n2", "rejected", 210, started=False),
        _scout("n3", "merged", 220, started=True),
        _scout("n4", "rejected", 230, started=False),
    ]
    goals.review(store, "k", [], decided + later, 300)
    (done,) = store.goals("k", states=("met_at_a_cost",))
    assert done.kind == "source"
    assert done.reason == {"code": "guardrail_fell", "guardrails": ["started_proposals"]}
    assert done.result["guardrails"][0]["value"] == 1
    assert store.lessons("k") == [], "only a missed goal leaves a lesson"


def test_a_goal_that_holds_its_guardrail_is_plainly_met(tmp_path: Path) -> None:
    store = _store(tmp_path)
    before = _pushed(20, (3, 4, 3, 0, 5))
    goals.review(store, "k", before, [proposal("p")], 100)
    after = _pushed(200, (0, 0, 1, 1, 0))
    goals.review(store, "k", before + after, [proposal("p")], 300)
    (done,) = [g for g in store.goals("k", states=("met",)) if g.kind == "nudges"]
    assert done.reason == {"code": "target_met"}
    assert done.result["guardrails"][0]["fell"] is False


def test_a_missed_goal_says_so_in_its_reason(tmp_path: Path) -> None:
    store = _store(tmp_path)
    goals.review(store, "k", [], [proposal("p")], 1_000)
    goals.review(store, "k", history("p", "cfxrc", start=2_000), [proposal("p")], 3_000)
    (missed,) = store.goals("k", states=("missed",))
    (left,) = store.lessons("k")
    # The reason names the lesson the miss left, by id.
    assert missed.reason == {"code": "target_missed", "lesson": left["id"]}


def test_a_goal_for_a_source_folio_no_longer_answers_for_is_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    decided = [
        _scout("a", "declined", 20, started=True),
        _scout("b", "discarded", 30, started=False),
    ]
    goals.review(store, "k", [], decided, 100)
    goal = _open(store, "source")
    one_more = [*decided, _scout("c", "merged", 200, started=True)]

    monkeypatch.setattr(record, "OWN_SOURCES", ("issue", "signal", "idea"))
    assert goals.review(store, "k", [], one_more, 300) is True
    (gone,) = store.goals("k", states=("given_up",))
    assert gone.id == goal.id and gone.reason == {"code": "source_off"}
    assert (gone.result["counted"], gone.result["value"], gone.settled_ms) == (1, 0, 300)
    assert store.lessons("k") == [], "a goal that was given up teaches nothing"
    assert [g.kind for g in store.goals("k", states=("open",))] == ["level"]


async def test_the_goals_of_a_project_that_was_switched_off_are_given_up(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=1)
    await world.folio.tick()
    (goal,) = world.store.goals(key, states=("open",))

    await world.folio.set_project(key, choice="off")
    assert world.folio.learn() is True
    (gone,) = world.store.goals(key)
    assert (gone.id, gone.state, gone.reason) == (goal.id, "given_up", {"code": "project_off"})
    assert gone.result["counted"] == 0 and gone.settled_ms > 0
    assert world.store.lessons(key) == []
    assert world.folio.learn() is False, "given up once, and no new goal while it is off"

    await world.folio.set_project(key, choice="on")
    assert world.folio.learn() is True
    states = sorted(g.state for g in world.store.goals(key))
    assert states == ["given_up", "open"], "switched on again, the record asks for a goal anew"


def test_a_level_goal_is_superseded_when_the_project_falls_below_its_level(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p"), proposal("big", level=2)]
    risen = history("p", "ccc", start=10)
    goals.review(store, "k", risen, proposals, 100)
    old = _open(store, "level")
    assert old.subject == "2"

    # One level-2 run is in, then three level-1 runs fail: the project is at level 1 again.
    fallen = [*risen, *history("big", "c", start=200), *history("p", "fff", start=300)]
    assert goals.review(store, "k", fallen, proposals, 400) is True
    new = _open(store, "level")
    assert new.subject == "1" and new.parents == [{"kind": "goal", "id": old.id}]
    (replaced,) = store.goals("k", states=("superseded",))
    assert replaced.id == old.id
    assert replaced.reason == {"code": "level_fell", "by": new.id}
    assert (replaced.result["counted"], replaced.result["value"]) == (1, 1)
    assert replaced.settled_ms == 400 and replaced.target == 3
    assert store.lessons("k") == [], "a goal that was replaced teaches nothing"
    assert goals.review(store, "k", fallen, proposals, 500) is False


def test_the_ends_a_goal_can_have() -> None:
    assert GOAL_ENDS == ("met", "met_at_a_cost", "missed", "given_up", "superseded")


# ------------------------------------------------------------------ an older file


def test_a_file_from_before_opens_without_loss(tmp_path: Path) -> None:
    path = tmp_path / "folio.db"
    raw = sqlite3.connect(path)
    raw.executescript(OLD_GOALS)
    none, three_of_five = '{"counted": 0, "value": 0}', '{"counted": 5, "value": 3.0}'
    one_of_five, two_of_four = '{"counted": 5, "value": 1.0}', '{"counted": 4, "value": 2}'
    three_of_four = '{"counted": 4, "value": 3}'
    asks = ("source", "scout", "bad_proposals", 1, 4, "proposals")
    rows = [
        ("old-open", "k", "level", "1", "clean_runs", 3, 5, "runs", none, 50, "open", "{}", 40, 0),
        ("old-met", "k", "nudges", "", "median_nudges", 1, 5, "runs", three_of_five, 5, "met")
        + (one_of_five, 4, 30),
        ("old-missed", "k", *asks, two_of_four, 3, "missed", three_of_four, 2, 20),
    ]
    raw.executemany("INSERT INTO goals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    raw.commit()
    raw.close()

    store = FolioStore(path)
    found = {g.id: g for g in store.goals("k")}
    assert sorted(found) == ["old-met", "old-missed", "old-open"]
    for goal in found.values():
        assert (goal.trigger, goal.prediction, goal.reason) == ({}, {}, {})
        assert (goal.guardrails, goal.parents) == ([], [])
    met = found["old-met"]
    assert (met.kind, met.metric, met.target, met.span, met.unit) == (
        "nudges",
        "median_nudges",
        1,
        5,
        "runs",
    )
    assert met.baseline == {"counted": 5, "value": 3.0} and met.after_ms == 5
    assert (met.state, met.result, met.opened_ms, met.settled_ms) == (
        "met",
        {"counted": 5, "value": 1.0},
        4,
        30,
    )
    store.close()

    # Opened a second time, the step is not taken twice and nothing is lost.
    store = FolioStore(path)
    assert len(store.goals("k")) == 3
    shown = {g["id"]: g for g in goals.page(store, "k", [], [proposal("p")])}
    assert set(shown["old-missed"]) == GOAL_FIELDS
    assert shown["old-missed"]["progress"] == {"counted": 4, "value": 3}
    assert shown["old-missed"]["guardrails"] == [] and shown["old-missed"]["prediction"] == {}

    # The goal that was open before is counted and ended like any other, with no guardrail.
    runs = history("p", "ccxcc", start=100)
    assert goals.review(store, "k", runs, [proposal("p")], 500) is True
    (ended_now,) = [g for g in store.goals("k") if g.id == "old-open"]
    assert (ended_now.state, ended_now.reason) == ("met", {"code": "target_met"})
    assert ended_now.result == {"counted": 5, "value": 4, "guardrails": []}
    store.close()


# ------------------------------------------------------------------ the page


def _goal_of(page: dict[str, Any], key: str) -> dict[str, Any]:
    (goal,) = [g for g in page["goals"] if g["project"] == key]
    return goal


async def test_the_page_carries_the_bet(world: World, tmp_path: Path) -> None:
    key = await ready(world, tmp_path, mode=1)
    await world.folio.tick()
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    answer = TestClient(app).get("/api/folio")
    assert answer.status_code == 200
    goal = _goal_of(answer.json(), key)
    assert set(goal) == GOAL_FIELDS
    assert goal["state"] == "open" and goal["progress"] == {"counted": 0, "value": 0}
    assert goal["trigger"] == {"kind": "below_top_level", "runs": [], "proposals": []}
    assert goal["prediction"] == {
        "value": None,
        "span": 5,
        "so_far": {"counted": 0, "value": 0},
        "too_few": True,
        "needed": 3,
    }
    assert goal["guardrails"] == [
        {
            "metric": "median_nudges",
            "baseline": {"counted": 0, "value": 0.0},
            "reading": {"counted": 0, "value": 0.0},
            "fell": False,
            "too_few": True,
        }
    ]
    assert goal["parents"] == [] and goal["reason"] == {}
    assert json.loads(json.dumps(goal)) == goal
