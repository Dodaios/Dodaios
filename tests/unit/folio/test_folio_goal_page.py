"""A goal on the page (#2352): what it counted, what led to it, what it left, and the
person's pin, lock and "not this one"."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import goals, loop
from dodaios.folio import store as store_mod
from dodaios.folio.store import FolioStore, Goal, Proposal
from dodaios.ui.web.folio_routes import router

from .test_folio_learning import history, proposal
from .test_folio_runs import ready
from .world import World, make_world


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def _store(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "f.db")


def _open(store: FolioStore, kind: str) -> Goal:
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == kind]
    return goal


def _scout(ident: str, state: str, at: int, *, started: bool) -> Proposal:
    return proposal(ident, state=state, at=at, run=f"run-{ident}" if started else "")


def _shown(store: FolioStore, goal: Goal, runs: list, proposals: list) -> dict:
    (found,) = [g for g in goals.page(store, "k", runs, proposals) if g["id"] == goal.id]
    return found


def _bare(ident: str, at: int = 100, kind: str = "nudges", subject: str = "") -> Goal:
    """A goal of ``kind`` with nothing but what it asks, opened at ``at``."""
    metric = {"nudges": "median_nudges", "level": "clean_runs", "source": "bad_proposals"}
    return Goal(
        id=ident,
        project="k",
        kind=kind,
        subject=subject,
        metric=metric[kind],
        target=1,
        span=4 if kind == "source" else 5,
        unit="proposals" if kind == "source" else "runs",
        opened_ms=at,
    )


def _settled_goals(store: FolioStore, count: int, *, pinned: bool) -> list[Goal]:
    made = []
    for n in range(count):
        goal = store.open_goal(_bare(f"g{n:02d}", 100 + n))
        store.settle_goal(goal, "met", {"counted": 5, "value": 1}, 1_000 + n)
        if pinned:
            store.mark_goal(goal, 2_000, pinned=True)
        made.append(goal)
    return made


# ------------------------------------------------------------------ not this one


def test_not_this_one_gives_a_goal_up_with_the_reason_and_teaches_nothing(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p")]
    goals.review(store, "k", [], proposals, 1_000)
    goal = _open(store, "level")
    runs = history("p", "cf", start=2_000)

    said = "  Level two is not\nwhat this project needs.  "
    ended = goals.not_this_one(store, goal, said, runs, proposals, 3_000)
    assert ended.state == "given_up" and ended.settled_ms == 3_000
    assert ended.reason == {
        "code": "not_this_one",
        "text": "Level two is not what this project needs.",
        "until_ms": 3_000 + goals.NOT_THIS_ONE_MS,
    }
    assert (ended.result["counted"], ended.result["value"]) == (2, 1), "it keeps how far it got"
    assert store.lessons("k") == [], "a goal the person gave up teaches nothing"
    assert goals.not_this_one(store, ended, "Twice.", runs, proposals, 3_500).reason == ended.reason

    # While the person's no holds, the same rule does not ask for the same goal again ...
    assert goals.review(store, "k", runs, proposals, 4_000) is False
    assert store.goals("k", states=("open",)) == []
    # ... and once it ran out, it may.
    later = 3_000 + goals.NOT_THIS_ONE_MS + 1
    assert goals.review(store, "k", runs, proposals, later) is True
    again = _open(store, "level")
    assert again.id != goal.id and again.subject == goal.subject


def test_not_this_one_needs_a_reason(tmp_path: Path) -> None:
    store = _store(tmp_path)
    goals.review(store, "k", [], [proposal("p")], 1_000)
    goal = _open(store, "level")
    assert goals.not_this_one(store, goal, " \n ", [], [proposal("p")], 2_000).state == "open"
    assert store.goal(goal.id) is not None and store.goal(goal.id).state == "open"  # type: ignore[union-attr]


def test_the_persons_reason_is_kept_on_one_line_and_to_its_length(tmp_path: Path) -> None:
    store = _store(tmp_path)
    goals.review(store, "k", [], [proposal("p")], 1_000)
    said = "\n" + "word\t " * 100  # 100 words, 500 characters once folded
    ended = goals.not_this_one(store, _open(store, "level"), said, [], [proposal("p")], 2_000)
    assert ended.reason["text"] == " ".join(said.split())[: goals.REASON_CHARS]
    assert len(ended.reason["text"]) == goals.REASON_CHARS == 300


def test_a_refusal_covers_only_its_own_kind_and_subject(tmp_path: Path) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p")]
    goals.review(store, "k", [], proposals, 1_000)
    goals.not_this_one(store, _open(store, "level"), "Not the level.", [], proposals, 1_100)
    # Two scout proposals were discarded: the source goal opens beside the refused level goal.
    scouted = [
        *proposals,
        proposal("s1", state="discarded", at=1_200),
        proposal("s2", state="discarded", at=1_201),
    ]
    assert goals.review(store, "k", [], scouted, 1_300) is True
    scout = _open(store, "source")
    assert scout.subject == "scout"
    assert [g.kind for g in store.goals("k", states=("open",))] == ["source"]

    # "Not this one" to the scout goal leaves a goal for another source free to open.
    goals.not_this_one(store, scout, "Scouting is fine.", [], scouted, 1_400)
    ideas = [
        *scouted,
        proposal("i1", source="idea", state="discarded", at=1_500),
        proposal("i2", source="idea", state="discarded", at=1_501),
    ]
    assert goals.review(store, "k", [], ideas, 1_600) is True
    (idea,) = store.goals("k", states=("open",))
    assert (idea.kind, idea.subject) == ("source", "idea")


def test_a_refused_level_goal_leaves_no_goal_above_the_level_open(tmp_path: Path) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p"), proposal("big", level=2)]
    goals.review(store, "k", [], proposals, 100)
    goals.not_this_one(store, _open(store, "level"), "Not level one.", [], proposals, 150)
    # The project rises: the level-2 goal is not the one the person refused, so it opens.
    risen = history("p", "ccc", start=200)
    goals.review(store, "k", risen, proposals, 300)
    high = _open(store, "level")
    assert high.subject == "2"

    # It falls back to level 1 while two sources have two discarded proposals each. The
    # level-1 goal that would replace the level-2 one is refused: the level-2 goal can no
    # longer be filled and ends, and two source goals take the two places.
    fallen = [*risen, *history("big", "c", start=400), *history("p", "fff", start=410)]
    bad = [
        proposal("s1", state="discarded", at=420),
        proposal("s2", state="discarded", at=421),
        proposal("i1", source="idea", state="discarded", at=422),
        proposal("i2", source="idea", state="discarded", at=423),
    ]
    assert goals.review(store, "k", fallen, [*proposals, *bad], 500) is True
    now_open = store.goals("k", states=("open",))
    assert len(now_open) <= goals.MAX_OPEN
    assert sorted((g.kind, g.subject) for g in now_open) == [
        ("source", "idea"),
        ("source", "scout"),
    ]
    ended = store.goal(high.id)
    assert ended is not None and ended.state == "given_up"
    assert ended.reason == {"code": "level_fell"}
    assert (ended.result["counted"], ended.result["value"]) == (1, 1), "how far it got"
    assert store.goals("k", states=("superseded",)) == []
    assert store.lessons("k") == [], "nothing was measured to the end"


# ------------------------------------------------------------------ lock


def test_a_locked_level_goal_is_not_replaced_when_the_project_falls(tmp_path: Path) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p"), proposal("big", level=2)]
    risen = history("p", "ccc", start=10)
    goals.review(store, "k", risen, proposals, 100)
    old = _open(store, "level")
    assert old.subject == "2"
    assert store.mark_goal(old, 150, locked=True) == {"pinned": False, "locked": True}

    # One level-2 run is in, then three level-1 runs fail: the project is at level 1 again.
    fallen = [*risen, *history("big", "c", start=200), *history("p", "fff", start=300)]
    assert goals.review(store, "k", fallen, proposals, 400) is False
    (still,) = store.goals("k", states=("open",))
    assert still.id == old.id, "the person locked it: Folio does not replace it"
    assert store.goals("k", states=("superseded",)) == []

    # Its level-2 runs still count while it stays open.
    more = [*fallen, *history("big", "cc", start=500)]
    assert goals.review(store, "k", more, proposals, 600) is False
    assert goals.measure(still, more, proposals) == {"counted": 3, "value": 3}

    # Unlocked, Folio replaces it as before.
    assert store.mark_goal(old, 650, locked=False) == {"pinned": False, "locked": False}
    assert goals.review(store, "k", more, proposals, 700) is True
    (replaced,) = store.goals("k", states=("superseded",))
    assert replaced.id == old.id and _open(store, "level").subject == "1"


# ------------------------------------------------------------------ the page


def test_the_page_names_what_a_goal_counted_what_led_to_it_and_its_lesson(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p")]
    before = history("p", "ff", start=10)
    goals.review(store, "k", before, proposals, 100)
    goal = _open(store, "level")
    assert goal.trigger["runs"] == ["p-11", "p-10"]
    window = history("p", "cfxrc", start=200)
    runs = [*before, *window]
    open_now = _shown(store, goal, runs[:4], proposals)
    assert [slot["id"] for slot in open_now["window"]] == ["p-200", "p-201"]
    assert open_now["followed"] == {"lesson": None}

    goals.review(store, "k", runs, proposals, 300)  # 2 of 5 merged unchanged: missed
    (missed,) = store.goals("k", states=("missed",))
    shown = _shown(store, missed, runs, proposals)
    assert [slot["id"] for slot in shown["window"]] == [run.id for run in window]
    assert [slot["outcome"] for slot in shown["window"]] == [
        "clean",
        "failed",
        "corrected",
        "closed",
        "clean",
    ]
    assert shown["window"][0] == {
        "id": "p-200",
        "kind": "run",
        "title": "Work p",
        "outcome": "clean",
        "run": "p-200",
        "at_ms": 200,
    }
    assert [item["id"] for item in shown["behind"]] == ["p-11", "p-10"]
    assert {item["outcome"] for item in shown["behind"]} == {"failed"}
    (left,) = store.lessons("k")
    assert shown["followed"] == {
        "lesson": {"id": left["id"], "text": left["text"], "ts_ms": left["ts_ms"]}
    }
    assert (shown["pinned"], shown["locked"]) == (False, False)
    assert _shown(store, _open(store, "level"), runs, proposals)["followed"] == {"lesson": None}


def test_the_goal_that_follows_a_judged_goal_names_it_as_its_parent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p")]
    goals.review(store, "k", [], proposals, 100)
    first = _open(store, "level")
    assert first.parents == []
    runs = history("p", "cffff", start=200)
    goals.review(store, "k", runs, proposals, 300)  # 1 of 5 merged unchanged: missed
    missed = store.goal(first.id)
    assert missed is not None and missed.state == "missed"
    follow = _open(store, "level")
    assert follow.opened_ms == missed.settled_ms == 300
    assert follow.parents == [{"kind": "goal", "id": first.id}]

    # A goal that was met is followed the same way, by the goal for the next level.
    met = [*runs, *history("p", "ccccc", start=400)]
    goals.review(store, "k", met, proposals, 500)
    reached = store.goal(follow.id)
    assert reached is not None and reached.state == "met"
    after = _open(store, "level")
    assert after.subject == "2" and after.parents == [{"kind": "goal", "id": follow.id}]
    shown = {g["id"]: g for g in goals.page(store, "k", met, proposals)}
    assert shown[after.id]["parents"] == [{"kind": "goal", "id": follow.id}]


def test_a_missed_goal_names_its_lesson_by_id(tmp_path: Path) -> None:
    store = _store(tmp_path)
    proposals = [proposal("p")]
    goals.review(store, "k", [], proposals, 100)
    goal = _open(store, "level")
    runs = history("p", "cffff", start=200)
    goals.review(store, "k", runs, proposals, 300)
    (left,) = store.lessons("k")
    missed = store.goal(goal.id)
    assert missed is not None
    assert missed.reason == {"code": "target_missed", "lesson": left["id"]}
    assert _shown(store, missed, runs, proposals)["followed"]["lesson"]["id"] == left["id"]

    # Whatever its words, the lesson a goal names is the one the page shows ...
    other = store.open_goal(_bare("other", kind="level", subject="1"))
    said = "Folio missed its own goal for level 2: worded another way."
    store.settle_goal(other, "missed", {"counted": 5, "value": 0}, 400, lesson=said)
    shown = _shown(store, other, runs, proposals)["followed"]["lesson"]
    assert shown["text"] == said and shown["id"] == other.reason["lesson"]
    # ... and a goal that ended already leaves no second lesson.
    store.settle_goal(other, "missed", {"counted": 5, "value": 0}, 450, lesson="Twice.")
    assert len(store.lessons("k")) == 2

    # A goal missed before its reason named its lesson is found by the words the lesson
    # begins with, even when more was said after them.
    old = store.open_goal(_bare("old", kind="level", subject="1"))
    numbers = {"counted": 5, "value": 1}
    store.settle_goal(old, "missed", numbers, 500, reason={"code": "target_missed"})
    store.add_lesson("k", f"{goals.lesson(old, numbers)} Why: the plan was badly cut.")
    found = _shown(store, old, runs, proposals)["followed"]["lesson"]
    assert found is not None and found["text"].endswith("Why: the plan was badly cut.")


def test_an_end_that_cannot_be_written_keeps_neither_the_end_nor_its_lesson(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    goal = store.open_goal(_bare("g", kind="level", subject="1"))
    with pytest.raises(TypeError):
        store.settle_goal(
            goal, "missed", {"counted": 5, "value": 0}, 400, reason={"x": {1, 2}}, lesson="Kept?"
        )
    assert store.goal(goal.id).state == "open"  # type: ignore[union-attr]
    assert store.lessons("k") == [], "the lesson goes with the end it belonged to"
    # The next write on the connection does not carry the refused lesson along.
    store.add_lesson("k", "Another lesson.")
    assert [known["text"] for known in store.lessons("k")] == ["Another lesson."]


def test_a_source_goal_counts_proposals_and_opens_their_runs(tmp_path: Path) -> None:
    store = _store(tmp_path)
    decided = [
        _scout("a", "declined", 20, started=True),
        _scout("b", "discarded", 30, started=False),
    ]
    goals.review(store, "k", [], decided, 100)
    goal = _open(store, "source")
    later = [
        *decided,
        _scout("c", "merged", 200, started=True),
        _scout("d", "discarded", 210, started=False),
    ]
    shown = _shown(store, goal, [], later)
    assert shown["window"] == [
        {"id": "c", "kind": "proposal", "title": "Work c", "outcome": "merged", "run": "run-c"}
        | {"at_ms": 200},
        {"id": "d", "kind": "proposal", "title": "Work d", "outcome": "discarded", "run": ""}
        | {"at_ms": 210},
    ]
    assert [(item["id"], item["run"]) for item in shown["behind"]] == [("b", ""), ("a", "run-a")]


def test_a_goal_that_ended_keeps_the_window_it_had(tmp_path: Path) -> None:
    store = _store(tmp_path)
    goals.review(store, "k", [], [proposal("p")], 1_000)
    goal = _open(store, "level")
    first = history("p", "cf", start=2_000)
    goals.not_this_one(store, goal, "Not now.", first, [proposal("p")], 3_000)
    later = [*first, *history("p", "ccc", start=4_000)]
    shown = _shown(store, store.goal(goal.id), later, [proposal("p")])  # type: ignore[arg-type]
    assert [slot["id"] for slot in shown["window"]] == ["p-2000", "p-2001"]
    assert shown["progress"] == {"counted": 2, "value": 1}


def test_an_end_that_kept_no_count_shows_what_was_in_when_it_ended(tmp_path: Path) -> None:
    store = _store(tmp_path)
    goals.review(store, "k", [], [proposal("p")], 1_000)
    goal = _open(store, "level")
    first = history("p", "cf", start=2_000)
    # An end whose numbers hold no count (an older record): what ended after it is not its.
    store.settle_goal(goal, "given_up", {}, 3_000, reason={"code": "project_off"})
    later = [*first, *history("p", "ccc", start=4_000)]
    shown = _shown(store, store.goal(goal.id), later, [proposal("p")])  # type: ignore[arg-type]
    assert [slot["id"] for slot in shown["window"]] == ["p-2000", "p-2001"]


def test_a_pinned_goal_stands_first_and_is_never_cut_from_the_page(tmp_path: Path) -> None:
    store = _store(tmp_path)
    made = []
    for n in range(62):
        goal = store.open_goal(
            Goal(
                id=f"g{n:02d}",
                project="k",
                kind="nudges",
                subject="",
                metric="median_nudges",
                target=1,
                span=5,
                unit="runs",
                opened_ms=100 + n,
            )
        )
        store.settle_goal(goal, "met", {"counted": 5, "value": 1}, 1_000 + n)
        made.append(goal)
    oldest = made[0]
    assert oldest.id not in [g["id"] for g in goals.page(store, "k", [], [])]

    store.mark_goal(oldest, 5_000, pinned=True)
    shown = goals.page(store, "k", [], [])
    assert len(shown) == goals.PAGE_GOALS
    assert (shown[0]["id"], shown[0]["pinned"]) == (oldest.id, True)
    assert [g["id"] for g in shown[1:3]] == ["g61", "g60"], "then the newest, as before"
    assert store.goal(oldest.id).state == "met"  # type: ignore[union-attr]


def test_pins_never_push_an_open_goal_off_the_page(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pins = _settled_goals(store, 11, pinned=True)
    goals.review(store, "k", [], [proposal("p")], 5_000)  # opens a level goal
    level = _open(store, "level")
    scout = store.open_goal(_bare("s1", 6_000, kind="source", subject="scout"))
    shown = [g["id"] for g in goals.page(store, "k", [], [proposal("p")])]
    assert set(shown) == {*(g.id for g in pins), level.id, scout.id}
    assert shown[11:] == [scout.id, level.id], "the pinned first, then the open, newest first"


def test_more_pins_than_the_page_holds_are_all_shown_and_nothing_else_settled(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    pins = _settled_goals(store, goals.PAGE_GOALS + 2, pinned=True)
    later = store.open_goal(_bare("late", 9_000))
    store.settle_goal(later, "met", {"counted": 5, "value": 1}, 9_500)
    shown = goals.page(store, "k", [], [])
    assert [g["id"] for g in shown] == [g.id for g in reversed(pins)]
    assert all(g["pinned"] for g in shown)

    # With two pins, the newest settled fill the page up to its size.
    store2 = FolioStore(tmp_path / "g.db")
    made = _settled_goals(store2, 20, pinned=False)
    for goal in made[:2]:
        store2.mark_goal(goal, 3_000, pinned=True)
    ids = [g["id"] for g in goals.page(store2, "k", [], [])]
    assert len(ids) == goals.PAGE_GOALS
    assert ids[:2] == ["g01", "g00"] and ids[2:] == [f"g{n:02d}" for n in range(19, 9, -1)]


def test_the_page_says_which_goal_the_person_locked(tmp_path: Path) -> None:
    store = _store(tmp_path)
    goals.review(store, "k", [], [proposal("p")], 100)
    goal = _open(store, "level")
    assert (_shown(store, goal, [], [proposal("p")])["locked"]) is False
    store.mark_goal(goal, 200, locked=True)
    shown = _shown(store, goal, [], [proposal("p")])
    assert (shown["locked"], shown["pinned"]) == (True, False)
    store.mark_goal(goal, 300, pinned=True, locked=False)
    shown = _shown(store, goal, [], [proposal("p")])
    assert (shown["locked"], shown["pinned"]) == (False, True)


# ------------------------------------------------------------------ the routes


async def test_only_the_person_at_the_window_gives_up_pins_and_locks_a_goal(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=1)
    await world.folio.tick()
    (goal,) = world.store.goals(key, states=("open",))
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # an agent has no browser session
    base = f"/api/folio/goals/{goal.id}"

    assert agent.put(base, json={"pinned": True}).status_code == 403
    assert agent.put(base, json={"locked": True}).status_code == 403
    assert agent.post(f"{base}/give-up", json={"reason": "No."}).status_code == 403
    assert world.store.goal_marks(key) == {}

    assert person.put(base, json={"pinned": True}).json() == {"pinned": True, "locked": False}
    assert person.put(base, json={"locked": True}).json() == {"pinned": True, "locked": True}
    assert person.post(f"{base}/give-up", json={"reason": ""}).status_code == 422
    assert person.post(f"{base}/give-up", json={"reason": "  "}).status_code == 409
    nope = person.post("/api/folio/goals/nope/give-up", json={"reason": "Not this one."})
    assert nope.status_code == 409
    assert world.store.goal(goal.id).state == "open"  # type: ignore[union-attr]

    why = "The project stays small on purpose."
    assert person.post(f"{base}/give-up", json={"reason": why}).status_code == 200
    ended = world.store.goal(goal.id)
    assert ended is not None and ended.state == "given_up"
    assert (ended.reason["code"], ended.reason["text"]) == ("not_this_one", why)
    assert world.store.lessons(key) == []
    assert person.post(f"{base}/give-up", json={"reason": why}).status_code == 409
    assert person.put(base, json={"locked": True}).status_code == 409, "only an open goal"
    assert person.put(base, json={"pinned": False}).json() == {"pinned": False, "locked": True}

    world.folio.learn()
    assert world.store.goals(key, states=("open",)) == [], "the same goal is not asked again"
    shown = [g for g in person.get("/api/folio").json()["goals"] if g["id"] == goal.id]
    assert shown[0]["state"] == "given_up" and shown[0]["reason"]["text"] == why
    assert shown[0]["pinned"] is False


async def test_the_page_holds_every_run_a_goal_names(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    ticks = iter(range(store_mod.now_ms() + 1, store_mod.now_ms() + 10_000))

    def tick() -> int:
        return next(ticks)

    monkeypatch.setattr(store_mod, "now_ms", tick)
    monkeypatch.setattr(loop, "now_ms", tick)
    monkeypatch.setattr(loop, "PAGE_RUNS", 2)
    added = store.add_proposal(
        Proposal(id="", project=key, source="scout", kind="fix", title="Sort by day", prompt="p")
    )
    assert added is not None
    behind = [store.save_run(store.open_run(added, 1), state="failed") for _ in range(2)]
    world.folio.learn()
    (goal,) = store.goals(key, states=("open",))
    assert set(goal.trigger["runs"]) == {run.id for run in behind}
    counted = store.save_run(store.open_run(added, 1), state="merged")
    # Newer runs that count for no goal fill the page's window, and five settled ones fill
    # the kind of work's last five: no cell names the goal's runs any more.
    for _ in range(3):
        store.save_run(store.open_run(added, 1), state="stopped")
    later = [store.save_run(store.open_run(added, 1), state="declined") for _ in range(5)]

    page = await world.folio.overview()
    (shown,) = [g for g in page["goals"] if g["id"] == goal.id]
    assert [slot["id"] for slot in shown["window"]] == [counted.id]
    cell_named = {
        run["id"] for known in page["record"] for cell in known["cells"] for run in cell["last"]
    }
    assert cell_named == {run.id for run in later}
    held = {run["id"] for run in [*page["runs"], *page.get("named_runs", [])]}
    assert {counted.id, *(run.id for run in behind)} <= held, "each opens from the goal"
