"""How close Folio's predictions come to its results, and the line of its goals (#2353)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import calibration, goals, record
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


def test_the_line_is_ordered_by_the_time_each_row_shows(tmp_path: Path) -> None:
    """Two goals open at once: the one opened first may be judged last."""
    store = FolioStore(tmp_path / "f.db")
    long = store.open_goal(bet("", state="open", said=3, came=None, opened=100))
    short = store.open_goal(bet("", state="open", said=3, came=None, opened=200))
    store.settle_goal(short, "met", {"counted": 5, "value": 3}, 300, reason={})
    store.settle_goal(long, "missed", {"counted": 5, "value": 1}, 900, reason={})
    still = store.open_goal(bet("", state="open", said=3, came=None, opened=400))
    found = calibration.page(store, "k", [], [], now=1_000)["line"]
    assert [entry["id"] for entry in found] == [long.id, still.id, short.id]
    assert [entry["at_ms"] for entry in found] == [900, 400, 300], "newest first, as shown"
    assert calibration.shown_at(store.goals("k", states=("open",))[0]) == 400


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


def test_the_lessons_of_a_goals_time_hold_both_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opened at 100 and met at 160: a lesson at 100 or at 160 is of its time, one at 99 or
    161 is not (a met goal leaves no lesson of its own)."""
    clock = {"now": 0}
    monkeypatch.setattr(store_mod, "now_ms", lambda: clock["now"])
    store = FolioStore(tmp_path / "f.db")
    goal = store.open_goal(bet("", state="open", said=3, came=None, opened=100))
    for at in (99, 100, 160, 161):
        clock["now"] = at
        store.add_lesson("k", f"A lesson written at {at}.")
    store.settle_goal(goal, "met", {"counted": 5, "value": 3}, 160, reason={})
    (entry,) = calibration.page(store, "k", [], [], now=500)["line"]
    assert [lesson["ts_ms"] for lesson in entry["lessons"]] == [160, 100]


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


def level_bet(after: int) -> Goal:
    """An open level goal whose window starts after ``after``, with a prediction."""
    return Goal(
        id="",
        project="k",
        kind="level",
        subject="1",
        metric="clean_runs",
        target=3,
        span=5,
        unit="runs",
        after_ms=after,
        opened_ms=after,
        prediction={"value": 3, "span": 5, "too_few": False, "needed": 3},
    )


def window_of(store: FolioStore, runs: list[Run], proposals: list[Proposal]) -> list[str]:
    (entry,) = calibration.page(store, "k", runs, proposals, now=99_999)["line"]
    assert all(item["type"] == "run" for item in entry["window"])
    return [item["id"] for item in entry["window"]]


def test_a_judged_goal_lists_what_it_counted_whatever_the_record_holds_now(
    tmp_path: Path,
) -> None:
    """Judged at 200 over r0..r4; r5 ended before the judgement, outside the window."""
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p", at=10)]
    own = [ended(f"r{n}", "p", "merged", 110 + n) for n in range(5)]
    sixth = ended("r5", "p", "merged", 150)
    goal = store.open_goal(level_bet(100))
    result = goals._end(goal, [*own, sixth], proposals)
    assert result["window"] == ["r0", "r1", "r2", "r3", "r4"], "the judged window, by id"
    goals._judge(store, goal, result, 200)
    later = [ended(f"late{n}", "p", "merged", 10_000 + n) for n in range(record.RUNS_READ)]
    everything = sorted([*own, sixth, *later], key=lambda run: run.updated_ms, reverse=True)

    # The record the loop reads now holds the newest runs only: none of its own is left.
    assert window_of(store, everything[: record.RUNS_READ], proposals) == []
    # Its first three fell out of the read: the two left, never the run after its window.
    assert window_of(store, [own[3], own[4], sixth, *later[:10]], proposals) == ["r3", "r4"]
    # A run of its window was written again later: it is still the run it counted.
    moved = ended("r0", "p", "merged", 20_000)
    assert window_of(store, [moved, *own[1:], sixth], proposals) == ["r0", "r1", "r2", "r3", "r4"]
    (entry,) = calibration.page(store, "k", [*own, sixth], proposals, now=99_999)["line"]
    assert (entry["counted"], entry["value"], entry["state"]) == (5, 5, "met")


def test_a_goal_judged_before_its_window_was_kept_never_lists_what_ended_later(
    tmp_path: Path,
) -> None:
    """A goal whose result holds no window ids: what ended after its judgement is not its."""
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p", at=10)]
    own = [ended(f"r{n}", "p", "merged", 110 + n) for n in range(5)]
    sixth = ended("r5", "p", "merged", 150)
    goal = store.open_goal(level_bet(100))
    store.settle_goal(goal, "met", goals.measure(goal, own, proposals), 200, reason={})
    assert "window" not in store.goals("k")[0].result
    later = [ended(f"late{n}", "p", "merged", 10_000 + n) for n in range(record.RUNS_READ)]
    everything = sorted([*own, *later], key=lambda run: run.updated_ms, reverse=True)

    assert window_of(store, [*own, sixth, *later], proposals) == ["r0", "r1", "r2", "r3", "r4"]
    assert window_of(store, everything[: record.RUNS_READ], proposals) == []
    assert window_of(store, [own[3], own[4], *later], proposals) == ["r3", "r4"]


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


#: The repository, for the files the kernel rules name.
ROOT = Path(__file__).resolve().parents[3]
#: What calibration reads its verdicts through, besides itself: the direction of each
#: metric, the window and the result (goals), a run's end and a clean run (record,
#: capability), and where every prediction and result is kept (store).
READS_THROUGH = ("goals", "record", "capability", "store")


def folio_imports(name: str) -> set[str]:
    """The Folio modules ``dodaios/folio/<name>.py`` imports, by name."""
    tree = ast.parse((ROOT / "dodaios" / "folio" / f"{name}.py").read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            names = [a.name for a in node.names]
            found.update([node.module.split(".")[0]] if node.module else names)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("dodaios.folio"):
            rest = (node.module or "").removeprefix("dodaios.folio").lstrip(".")
            found.update([rest.split(".")[0]] if rest else [a.name for a in node.names])
        elif isinstance(node, ast.Import):
            dotted = [a.name.split(".") for a in node.names]
            found.update(p[2] for p in dotted if len(p) > 2 and p[:2] == ["dodaios", "folio"])
    folio = ROOT / "dodaios" / "folio"
    return {module for module in found if (folio / f"{module}.py").is_file()}


def read_through(name: str) -> set[str]:
    """Every Folio module ``name`` reads through, however far down: what it imports, what
    those import, and so on."""
    seen: set[str] = set()
    todo = [name]
    while todo:
        module = todo.pop()
        if module not in seen:
            seen.add(module)
            todo.extend(folio_imports(module))
    return seen - {name}


def test_a_learner_can_never_change_how_its_predictions_are_scored() -> None:
    for name in ("calibration", *READS_THROUGH):
        path = f"dodaios/folio/{name}.py"
        assert is_kernel_path(path) and is_kernel_path(f"./{path}"), path
        reasons = core_reasons(Surface.CODE, path, "x\n")
        assert reasons and "protected code" in reasons[0], path
    # goals.py says which way each metric must go: flipped there, every verdict would flip.
    flipped = 'METRICS = {"clean_runs": "at_most"}\n'
    assert core_reasons(Surface.CODE, "dodaios/folio/goals.py", flipped)
    assert calibration.lean(bet("g", said=4, came=2)) == 2, "it reads goals.METRICS"
    assert goals.METRICS["clean_runs"] == "at_least"
    # Every Folio module calibration reads through, however far down, is one of them and is
    # protected: a module goals.py starts to read its metrics from must be protected too.
    assert read_through("calibration") == set(READS_THROUGH)
    for name in read_through("calibration"):
        assert is_kernel_path(f"dodaios/folio/{name}.py"), name


def test_the_import_walk_finds_what_calibration_reads_however_far_down() -> None:
    """The walk the kernel test relies on: goals.py reads capability.py, which calibration.py
    never imports itself."""
    assert "capability" not in folio_imports("calibration")
    assert "capability" in folio_imports("goals")
    assert "capability" in read_through("calibration")
