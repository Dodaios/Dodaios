"""How close Folio's predictions come to its results, and the line of its goals (#2353)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import calibration, goals
from dodaios.folio import store as store_mod
from dodaios.folio.store import FolioStore, Goal, Proposal, Run
from dodaios.self_change.surfaces import Surface, core_reasons, is_kernel_path
from dodaios.ui.web.folio_routes import router

from .test_folio_learning import ended, proposal
from .test_folio_runs import ready
from .world import World, make_world

#: The metric and the unit of each kind of goal, as goals.py opens them.
OF_KIND = {
    "level": ("clean_runs", "runs"),
    "source": ("bad_proposals", "proposals"),
    "nudges": ("median_nudges", "runs"),
}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def bet(
    ident: str,
    *,
    kind: str = "level",
    state: str = "met",
    said: float | None = 3,
    came: float | None = 3,
    span: int = 5,
    opened: int = 0,
    settled: int = 0,
    cause: str = "",
    parents: tuple[str, ...] = (),
) -> Goal:
    """A goal of ``kind`` that expected ``said`` and reached ``came`` (``None``: no result)."""
    metric, unit = OF_KIND.get(kind, ("clean_runs", "runs"))
    reason: dict[str, Any] = {"code": "target_met"}
    if cause:
        reason["cause"] = cause
    return Goal(
        id=ident,
        project="k",
        kind=kind,
        subject="1" if kind == "level" else "scout" if kind == "source" else "",
        metric=metric,
        target=3,
        span=span,
        unit=unit,
        state=state,
        result={} if came is None else {"counted": span, "value": came, "guardrails": []},
        opened_ms=opened,
        settled_ms=settled,
        prediction={"value": said, "span": span, "too_few": said is None, "needed": 3},
        parents=[{"kind": "goal", "id": parent} for parent in parents],
        reason=reason if state != "open" else {},
    )


def row_of(rows: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    (row,) = [row for row in rows if row["kind"] == kind]
    return row


# ------------------------------------------------------------------ per kind


def test_predicted_against_reached_is_summed_per_kind_of_goal() -> None:
    found = [
        bet("a", said=3, came=2, settled=10),
        bet("b", said=4, came=4, settled=30),
        bet("c", state="missed", said=3, came=1, settled=20),
        bet("d", kind="source", said=1, came=2, span=4, settled=5),
        bet("e", kind="nudges", said=2.5, came=3, settled=7),
    ]
    rows = calibration.kinds(found)
    assert [row["kind"] for row in rows] == ["level", "source", "nudges"], "the page's order"
    level = row_of(rows, "level")
    assert (level["goals"], level["predicted"], level["reached"], level["span"]) == (3, 10, 7, 15)
    assert level["right"] == 1, "only 4 against 4 was right"
    assert (level["metric"], level["unit"], level["at_ms"]) == ("clean_runs", "runs", 30)
    assert level["too_few"] is True and level["verdict"] == "too_few"
    source = row_of(rows, "source")
    assert (source["predicted"], source["reached"], source["span"]) == (1, 2, 4)
    assert (source["metric"], source["unit"]) == ("bad_proposals", "proposals")
    nudges = row_of(rows, "nudges")
    assert (nudges["predicted"], nudges["reached"], nudges["right"]) == (2.5, 3, 1)
    assert json.loads(json.dumps(rows)) == rows


def test_given_up_replaced_open_and_unmeasured_goals_do_not_count() -> None:
    counted = [bet(f"m{n}", said=3, came=3) for n in range(8)]
    left_out = [
        bet("given", state="given_up", said=3, came=0),
        bet("replaced", state="superseded", said=3, came=1),
        bet("open", state="open", said=3, came=None),
        bet("blind", state="missed", said=None, came=1),
        bet("surroundings", state="missed", said=3, came=0, cause="surroundings"),
        bet("old", state="met", said=3, came=None),
    ]
    level = row_of(calibration.kinds(counted + left_out), "level")
    assert (level["goals"], level["predicted"], level["reached"]) == (8, 24, 24)
    for goal in left_out:
        assert not calibration.scored(goal), goal.id
    assert calibration.scored(bet("chance", state="missed", said=3, came=1, cause="chance"))
    assert calibration.scored(bet("cost", state="met_at_a_cost", said=3, came=3))


def test_below_eight_goals_of_a_kind_it_says_too_few_with_the_number() -> None:
    seven = [bet(f"g{n}", said=3, came=1) for n in range(calibration.ENOUGH - 1)]
    row = row_of(calibration.kinds(seven), "level")
    assert row["goals"] == 7 and row["too_few"] is True and row["verdict"] == "too_few"
    eight = [*seven, bet("g7", said=3, came=1)]
    row = row_of(calibration.kinds(eight), "level")
    assert row["goals"] == 8 and row["too_few"] is False and row["verdict"] == "too_much"


@pytest.mark.parametrize(
    ("kind", "said", "came", "verdict"),
    [
        # More clean runs expected than came: it expects too much.
        ("level", 4, 2, "too_much"),
        ("level", 2, 4, "too_little"),
        # Fewer unwanted proposals (or follow-up orders) expected than came: too much.
        ("source", 1, 3, "too_much"),
        ("source", 3, 1, "too_little"),
        ("nudges", 1, 3, "too_much"),
        ("nudges", 3, 1, "too_little"),
        ("level", 3, 3, "right"),
    ],
)
def test_the_verdict_reads_each_goal_in_its_own_direction(
    kind: str, said: float, came: float, verdict: str
) -> None:
    found = [bet(f"g{n}", kind=kind, said=said, came=came) for n in range(calibration.ENOUGH)]
    assert row_of(calibration.kinds(found), kind)["verdict"] == verdict


def test_rounding_is_not_a_wrong_bet() -> None:
    assert calibration.right(bet("a", kind="nudges", said=2.5, came=3))
    assert calibration.right(bet("b", said=3, came=3))
    assert not calibration.right(bet("c", said=3, came=2))
    # Off by half a run per goal on the sums is still right; one more and it is not.
    close = [bet(f"g{n}", said=3, came=3) for n in range(calibration.ENOUGH)]
    close[:4] = [bet(f"o{n}", said=4, came=3) for n in range(4)]
    assert row_of(calibration.kinds(close), "level")["verdict"] == "right"
    close[4] = bet("o4", said=4, came=3)
    assert row_of(calibration.kinds(close), "level")["verdict"] == "too_much"


# ------------------------------------------------------------------ over time


def test_the_first_twenty_against_the_latest_twenty_once_there_are_forty() -> None:
    half = calibration.HALF
    # Judged in the order of their numbers, opened in the reverse order: the order counts.
    first = [
        bet(f"f{n}", said=3, came=3 if n < 5 else 1, opened=100 - n, settled=n) for n in range(half)
    ]
    latest = [
        bet(f"l{n}", said=3, came=3 if n < 12 else 1, opened=50 - n, settled=half + n)
        for n in range(half - 1)
    ]
    early = calibration.over_time(first + latest)
    assert early["goals"] == 39 and early["needed"] == 40 and early["too_few"] is True
    assert early["first"] is None and early["latest"] is None and early["verdict"] == "too_few"
    last = bet("l19", said=3, came=1, opened=1, settled=2 * half)
    both = calibration.over_time([*latest, last, *first, bet("off", state="given_up")])
    assert both["first"] == {"goals": 20, "right": 5}
    assert both["latest"] == {"goals": 20, "right": 12}
    assert both["verdict"] == "closer" and both["too_few"] is False and both["at_ms"] == 40
    newer = calibration.over_time([*first, *latest, last, bet("x", said=3, came=1, settled=99)])
    assert newer["first"] == {"goals": 20, "right": 5}
    assert newer["latest"] == {"goals": 20, "right": 11}, "the oldest of the latest moved out"
    same = [bet(f"s{n}", said=3, came=3 if n % 2 else 1, settled=n) for n in range(2 * half)]
    assert calibration.over_time(same)["verdict"] == "same"
    flipped = [bet(f"r{n}", said=3, came=3 if n < 20 else 1, settled=n) for n in range(2 * half)]
    assert calibration.over_time(flipped)["verdict"] == "further"


def test_every_goal_is_counted_however_many_the_line_shows(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    total = calibration.LINE_GOALS + calibration.HALF
    for n in range(total):
        goal = bet("", said=3, came=3 if n < 10 else 1, opened=1_000 + n, state="open")
        opened = store.open_goal(goal)
        store.settle_goal(opened, "met", {"counted": 5, "value": 3 if n < 10 else 1}, 2_000 + n)
    page = calibration.page(store, "k", [], [], now=5_000)
    assert row_of(page["kinds"], "level")["goals"] == total
    assert page["over_time"]["first"] == {"goals": 20, "right": 10}, "the first are the first"
    assert len(page["line"]) == calibration.LINE_GOALS
    assert [entry["opened_ms"] for entry in page["line"]][:2] == [1_079, 1_078], "newest first"
    assert page["needed"] == calibration.ENOUGH


# ------------------------------------------------------------------ the line


def test_the_line_holds_a_goals_runs_lessons_and_what_came_from_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = {"now": 1_000}
    monkeypatch.setattr(store_mod, "now_ms", lambda: clock["now"])
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p", at=10)]
    runs: list[Run] = [
        ended("before", "p", "merged", 50),
        ended("r1", "p", "merged", 110),
        ended("r2", "p", "failed", 120),
        ended("r3", "p", "merged", 130, corrected=True),
        ended("r4", "p", "merged", 140),
        ended("r5", "p", "closed", 150),
        ended("later", "p", "merged", 400),
    ]
    first = Goal(
        id="",
        project="k",
        kind="level",
        subject="1",
        metric="clean_runs",
        target=3,
        span=5,
        unit="runs",
        after_ms=100,
        opened_ms=100,
        prediction={"value": 3, "span": 5, "too_few": False, "needed": 3},
    )
    first = store.open_goal(first)
    clock["now"] = 125
    store.add_lesson("k", "Work p: the tests failed.", run="r2")
    clock["now"] = 90
    store.add_lesson("k", "A lesson from before the goal.")
    result = goals.measure(first, runs, proposals)
    assert result == {"counted": 5, "value": 2}
    store.settle_goal(first, "missed", result, 160, reason={"code": "target_missed"})
    clock["now"] = 161
    store.add_lesson("k", goals.lesson(first, result))
    after = Goal(
        id="",
        project="k",
        kind="level",
        subject="1",
        metric="clean_runs",
        target=3,
        span=5,
        unit="runs",
        after_ms=160,
        opened_ms=170,
        parents=[{"kind": "goal", "id": first.id}],
        prediction={"value": None, "span": 5, "too_few": True, "needed": 3},
    )
    after = store.open_goal(after)

    page = calibration.page(store, "k", runs, proposals, now=500)
    newest, oldest = page["line"]
    assert (newest["id"], oldest["id"]) == (after.id, first.id), "the newest goal first"
    assert oldest["state"] == "missed" and oldest["predicted"] == 3
    assert (oldest["counted"], oldest["value"]) == (5, 2)
    assert oldest["scored"] is True and oldest["right"] is False
    assert [item["id"] for item in oldest["window"]] == ["r1", "r2", "r3", "r4", "r5"]
    assert [item["outcome"] for item in oldest["window"]] == [
        "clean",
        "failed",
        "corrected",
        "clean",
        "closed",
    ]
    assert oldest["window"][0] == {
        "id": "r1",
        "type": "run",
        "title": "Work p",
        "outcome": "clean",
        "run": "r1",
        "at_ms": 110,
    }
    assert oldest["children"] == [after.id] and oldest["parents"] == []
    texts = [lesson["text"] for lesson in oldest["lessons"]]
    assert texts == [goals.lesson(first, result), "Work p: the tests failed."]
    assert "A lesson from before the goal." not in texts
    assert newest["parents"] == [{"kind": "goal", "id": first.id}]
    assert newest["state"] == "open" and newest["predicted"] is None
    assert newest["scored"] is False and newest["right"] is None
    assert [item["id"] for item in newest["window"]] == ["later"], "its window so far"
    assert (newest["counted"], newest["value"]) == (1, 1)
    assert [lesson["text"] for lesson in newest["lessons"]] == []
    assert json.loads(json.dumps(page)) == page


def test_a_goal_that_ended_early_shows_only_what_it_counted(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p", at=10)]
    runs = [ended("r1", "p", "merged", 110), ended("r2", "p", "failed", 120)]
    goal = store.open_goal(bet("", state="open", said=3, came=None, opened=100))
    early = goals.measure(goal, runs, proposals)
    store.settle_goal(goal, "superseded", early, 125, reason={"code": "level_fell"})
    runs.append(ended("r3", "p", "merged", 130))
    (entry,) = calibration.page(store, "k", runs, proposals, now=500)["line"]
    assert [item["id"] for item in entry["window"]] == ["r1", "r2"], "nothing after its end"
    assert (entry["counted"], entry["value"], entry["scored"]) == (2, 1, False)


def test_a_proposal_goal_counts_proposals_on_its_line(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals: list[Proposal] = [
        proposal("q1", state="discarded", at=110),
        proposal("q2", state="merged", at=120, run="run-q2"),
    ]
    goal = Goal(
        id="",
        project="k",
        kind="source",
        subject="scout",
        metric="bad_proposals",
        target=1,
        span=4,
        unit="proposals",
        after_ms=100,
        opened_ms=100,
    )
    store.open_goal(goal)
    (entry,) = calibration.page(store, "k", [], proposals, now=500)["line"]
    assert [(item["type"], item["outcome"], item["run"]) for item in entry["window"]] == [
        ("proposal", "discarded", ""),
        ("proposal", "merged", "run-q2"),
    ]
    assert (entry["counted"], entry["value"]) == (2, 1)


# ------------------------------------------------------------------ the page and the kernel


async def test_the_page_carries_the_calibration_of_each_project(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=1)
    await world.folio.tick()
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    answer = TestClient(app).get("/api/folio")
    assert answer.status_code == 200
    (part,) = [p for p in answer.json()["calibration"] if p["project"] == key]
    assert set(part) == {"project", "needed", "kinds", "over_time", "line"}
    assert part["needed"] == 8 and part["kinds"] == []
    assert part["over_time"]["too_few"] is True and part["over_time"]["goals"] == 0
    assert part["over_time"]["needed"] == 40
    (entry,) = part["line"]
    assert entry["kind"] == "level" and entry["state"] == "open" and entry["window"] == []


def test_a_learner_can_never_change_how_its_predictions_are_scored() -> None:
    assert is_kernel_path("dodaios/folio/calibration.py")
    assert is_kernel_path("./dodaios/folio/calibration.py")
    reasons = core_reasons(Surface.CODE, "dodaios/folio/calibration.py", "x\n")
    assert reasons and "protected code" in reasons[0]
