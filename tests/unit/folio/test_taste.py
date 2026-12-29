"""Folio learns its taste for bets (#2361): a record per source and move, and the person's reasons.

The record and the rest are tested on ``folio.db`` with the bets and runs a case would
leave; the resemblance check and the drafting of cases on a real round with the scripted
model of ``test_opportunities.py``; the drawn slot over seeded rounds. No model is asked
and nothing reaches the network. The planted preference is the harness's scenario
(``tests/folio_world/taste.py``, ``test_folio_world_scenarios.py``).
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.folio import bets, record
from dodaios.folio import opportunities as opp
from dodaios.folio.capacity import ForegroundActive
from dodaios.folio.store import FolioStore, new_id
from dodaios.self_build import brain
from dodaios.ui.web.folio_routes import router

from .test_bets import case, end_work, project_of, say, work_of
from .test_opportunities import Model, cand, crossing, gone, ready, rows, run
from .world import World, make_world

PROJECT = "p1"
DAY = bets.DAY_MS
NEED = ("need", "automate")
OUTSIDE = ("outside", "serve")


@pytest.fixture
def store(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "folio.db")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def candidate_in(store: FolioStore, cell: tuple[str, str], job: str, stamp: int = 1) -> str:
    """A chosen candidate of ``cell`` in the opportunities table; returns its id."""
    row = opp.Candidate(
        id=new_id(),
        project=PROJECT,
        round=new_id(),
        n=1,
        source=cell[0],
        move=cell[1],
        job=job,
        text=f"{job}.",
        state="chosen",
        created_ms=stamp,
    )
    opp._save(store, [row], {"id": row.round, "project": PROJECT, "at_ms": stamp})
    return row.id


def case_from(store: FolioStore, cell: tuple[str, str], title: str, stamp: int) -> bets.Bet:
    """A case drafted from a candidate of ``cell``."""
    raw = case(title=title)
    found = candidate_in(store, cell, title, stamp)
    return bets.open_case(store, PROJECT, raw["title"], raw, opportunity=found, stamp=stamp)


def turn_down(
    store: FolioStore, cell: tuple[str, str], title: str, stamp: int, why: str = ""
) -> bets.Bet:
    bet = case_from(store, cell, title, stamp)
    return bets.drop(store, bet.id, reason=why or f"Not {title}.", stamp=stamp + 1)


def landed(store: FolioStore, bet: bets.Bet, stamp: int) -> int:
    """Take ``bet`` from its case (the person's go at ``stamp``) to a trial that landed;
    returns when it landed (its run's end)."""
    bets.go_prototype(store, bet.id, say=say, in_force=None, stamp=stamp)
    end_work(store, work_of(store, bet, "prototype"), "review", branch=f"proto/{bet.id}")
    return trial_lands(store, bet, stamp + 1)


def trial_lands(store: FolioStore, bet: bets.Bet, stamp: int) -> int:
    """The person's go at the trial of ``bet``'s finished prototype at ``stamp``; the trial
    lands. Returns when it landed."""
    bets.go_trial(store, bet.id, say=say, stamp=stamp)
    end_work(store, work_of(store, bet, "trial"), "merged", base="main")
    bets.review(store, project_of(), say=say, stamp=stamp + 1)
    trial = bets.get(store, bet.id)
    assert trial is not None and trial.stage == "trial"
    return int(trial.data["trial"]["landed_ms"])


def use(store: FolioStore, bet: bets.Bet, at: int) -> bets.Bet:
    """The person uses the trial twice (its measure); it ends kept at ``at + 2``."""
    bets.note_use(store, bet.id, stamp=at)
    bets.note_use(store, bet.id, stamp=at + 1)
    bets.review(store, project_of(), say=say, stamp=at + 2)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept"
    return kept


def keep(store: FolioStore, bet: bets.Bet, stamp: int) -> bets.Bet:
    """Take ``bet`` from its case to a trial that is used: it ends kept."""
    return use(store, bet, landed(store, bet, stamp) + 1)


def cells_of(store: FolioStore) -> dict[tuple[str, str], record.BetCell]:
    return opp.taste(store, PROJECT, 10**13).cells


# ------------------------------------------------------------------ the record and the rest


def test_three_turned_down_cases_in_a_row_rest_the_cell_and_a_kept_bet_ends_the_rest(
    store: FolioStore,
) -> None:
    # A bet of the cell taken early; it is in its trial while three cases are turned down.
    early = case_from(store, NEED, "Export the week as a calendar file", 1_000)
    t = landed(store, early, 1_100)

    turn_down(store, NEED, "Print the board as a poster", t + 1_000)
    turn_down(store, NEED, "Mail the board every Monday", t + 2_000)
    assert opp.taste(store, PROJECT, t + 3_500).resting == {}, "two in a row are not three"
    last = turn_down(
        store, NEED, "Read the board aloud", t + 4_000, why="We never listen to boards."
    )
    known = opp.taste(store, PROJECT, t + 4_500)
    rest = known.resting[NEED]
    since = last.ended_ms
    assert (rest["since_ms"], rest["until_ms"]) == (since, since + record.BET_REST_MS)
    assert rest["turned_down"] == record.BET_REST_AFTER
    # The page says since when, until when and why: the three cases with the person's words.
    (row,) = opp.bets_record(store, PROJECT, t + 4_500)["cells"]
    assert (
        row["rest"]["since_ms"] == since and row["rest"]["until_ms"] == since + record.BET_REST_MS
    )
    assert [c["title"] for c in row["rest"]["cases"]] == [
        "Read the board aloud",
        "Mail the board every Monday",
        "Print the board as a poster",
    ]
    assert row["rest"]["cases"][0]["reason"] == "We never listen to boards."
    # The rest runs out by itself.
    assert opp.taste(store, PROJECT, since + record.BET_REST_MS - 1).resting.keys() == {NEED}
    assert opp.taste(store, PROJECT, since + record.BET_REST_MS).resting == {}
    # A kept bet of the cell ends the rest at once, long before it would run out.
    kept = use(store, early, t + 5_000)
    assert since < kept.ended_ms < since + record.BET_REST_MS
    assert opp.taste(store, PROJECT, kept.ended_ms).resting == {}
    assert opp.bets_record(store, PROJECT, kept.ended_ms)["cells"][0]["rest"] is None
    # And the count starts again from it: one "no" after it, or two, rest nothing.
    after = kept.ended_ms
    turn_down(store, NEED, "Hide old cards", after + 1_000)
    assert opp.taste(store, PROJECT, after + 1_500).resting == {}, "one no after a kept bet"
    turn_down(store, NEED, "Count cards per person", after + 2_000)
    assert opp.taste(store, PROJECT, after + 2_500).resting == {}, "two after a kept bet"
    third = turn_down(store, NEED, "Colour the cards", after + 3_000)
    again = opp.taste(store, PROJECT, after + 3_500).resting[NEED]
    assert (again["since_ms"], again["until_ms"]) == (
        third.ended_ms,
        third.ended_ms + record.BET_REST_MS,
    )
    (row,) = opp.bets_record(store, PROJECT, after + 3_500)["cells"]
    assert [c["title"] for c in row["rest"]["cases"]] == [
        "Colour the cards",
        "Count cards per person",
        "Hide old cards",
    ], "only the cases after the kept bet count"


def test_a_bet_kept_before_the_three_no_does_not_stop_the_rest(store: FolioStore) -> None:
    kept = keep(store, case_from(store, NEED, "Export the week as a calendar file", 1_000), 1_100)
    t = kept.ended_ms
    for n, title in enumerate(["Print the board", "Mail the board", "Read the board aloud"], 1):
        last = turn_down(store, NEED, title, t + n * 1_000)
    rest = opp.taste(store, PROJECT, t + 3_500).resting[NEED]
    assert (rest["since_ms"], rest["until_ms"]) == (
        last.ended_ms,
        last.ended_ms + record.BET_REST_MS,
    )
    assert opp.taste(store, PROJECT, last.ended_ms + record.BET_REST_MS).resting == {}


def test_a_taken_case_breaks_the_streak_and_only_the_cell_with_three_no_rests(
    store: FolioStore,
) -> None:
    turn_down(store, NEED, "Print the board as a poster", 1_000)
    turn_down(store, NEED, "Mail the board every Monday", 2_000)
    taken = case_from(store, NEED, "Sort cards by colour", 3_000)
    bets.go_prototype(store, taken.id, say=say, in_force=None, stamp=3_100)
    turn_down(store, NEED, "Read the board aloud", 4_000)
    turn_down(store, OUTSIDE, "Share a board with a link", 5_000)
    known = opp.taste(store, PROJECT, 6_000)
    assert known.resting == {}, "a go among the last three ends the streak"
    cell = known.cells[NEED]
    assert (cell.shown, cell.taken, cell.turned_down, cell.decided) == (4, 1, 3, 4)
    turn_down(store, NEED, "Count cards per person", 7_000)
    turn_down(store, NEED, "Hide old cards", 8_000)
    assert set(opp.taste(store, PROJECT, 9_000).resting) == {NEED}
    # A case a person wrote comes from no cell: counted in none, its "no" still kept.
    raw = case(title="Colour the board by hand")
    mine = bets.open_case(store, PROJECT, raw["title"], raw, stamp=9_500)
    bets.drop(store, mine.id, reason="Colours are noise.", stamp=9_600)
    assert set(cells_of(store)) == {NEED, OUTSIDE}
    assert record.turned_down(bets.bets(store, PROJECT))[0]["reason"] == "Colours are noise."


def test_the_counts_per_cell_follow_each_bet_to_its_end(store: FolioStore) -> None:
    kept = keep(store, case_from(store, NEED, "Export the week as a calendar file", 1_000), 9_000)
    shelved = case_from(store, NEED, "Print the board as a poster", 10_000)
    bets.go_prototype(store, shelved.id, say=say, in_force=None, stamp=10_100)
    end_work(store, work_of(store, shelved, "prototype"), "review", branch="proto/poster")
    bets.shelve(store, shelved.id, reason="The poster is ugly.", stamp=10_200)
    removed = case_from(store, NEED, "Mail the board every Monday", 11_000)
    unused = landed(store, removed, 11_100)
    bets.review(store, project_of(), say=say, stamp=unused + 8 * DAY)
    end_work(store, work_of(store, removed, "removal"), "merged")
    bets.review(store, project_of(), say=say, stamp=unused + 8 * DAY + 1)
    assert bets.get(store, removed.id).stage == "removed"  # type: ignore[union-attr]
    cell = cells_of(store)[NEED]
    assert (cell.shown, cell.taken, cell.further, cell.kept, cell.removed) == (3, 3, 2, 1, 1)
    assert (cell.turned_down, cell.fruitful, cell.withdrawn) == (0, 0, 2)
    # Its points: taken, taken further, fruitful and kept, each a count; the removed trial's
    # go and its further are taken back.
    assert (cell.decided, cell.points) == (3, 3 + 2 + 0 + 1 - 2)
    assert record.taste(cell) == Fraction(4 + record.UNTRIED_POINTS, 3 + 1)
    assert kept.result["code"] == "used"
    # Every number is a count, and with too few decided cases the API says so.
    (row,) = opp.bets_record(store, PROJECT, unused + 9 * DAY)["cells"]
    assert row["too_few"] is False and row["needed"] == record.BET_TOO_FEW
    assert all(not isinstance(value, float) for value in row.values())
    # Below three decided cases a cell says it has too few to say.
    turn_down(store, OUTSIDE, "Share a board with a link", unused + 10 * DAY)
    turn_down(store, OUTSIDE, "Hand a board over", unused + 11 * DAY)
    few = {
        (c["source"], c["move"]): c
        for c in opp.bets_record(store, PROJECT, unused + 12 * DAY)["cells"]
    }[OUTSIDE]
    assert (few["decided"], few["too_few"], few["needed"]) == (2, True, record.BET_TOO_FEW)


def removed_trial(store: FolioStore, cell: tuple[str, str], title: str, stamp: int) -> bets.Bet:
    """A case of ``cell`` the person takes, and takes further, whose trial is not used: it
    ends removed."""
    bet = case_from(store, cell, title, stamp)
    unused = landed(store, bet, stamp + 100)
    bets.review(store, project_of(), say=say, stamp=unused + 8 * DAY)
    end_work(store, work_of(store, bet, "removal"), "merged")
    bets.review(store, project_of(), say=say, stamp=unused + 8 * DAY + 1)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "removed"
    return ended


def test_a_trial_removed_for_want_of_use_earns_its_cell_nothing(store: FolioStore) -> None:
    # Cell R: one case taken, taken further, and its trial removed. Cell K: one bet kept,
    # one case turned down. A third cell has no case yet.
    gone = removed_trial(store, NEED, "Mail the board every Monday", 1_000)
    kept = keep(
        store,
        case_from(store, OUTSIDE, "Share a board", gone.ended_ms + 1_000),
        gone.ended_ms + 1_100,
    )
    turn_down(store, OUTSIDE, "Print the board as a poster", kept.ended_ms + 1_000)
    cells = cells_of(store)
    removed, good = cells[NEED], cells[OUTSIDE]
    assert (removed.taken, removed.further, removed.removed, removed.points) == (1, 1, 1, 0)
    assert record.taste(removed) == Fraction(0 + record.UNTRIED_POINTS, 1 + 1)
    assert record.taste(good) == Fraction(3 + record.UNTRIED_POINTS, 2 + 1)
    assert record.taste(good) > record.taste(None) > record.taste(removed)
    untried = ("transfer", "combine")
    chosen = opp.rank(_passed([NEED, OUTSIDE, untried]), cells, {}, project=PROJECT, shown=0)
    assert [(c.source, c.move) for c in chosen[:2]] == [OUTSIDE, untried]
    # More removed trials push it further down, never up.
    for n in range(2):
        removed_trial(store, NEED, f"Mail the board {n}", 10**9 + n * 10**8)
    assert record.taste(cells_of(store)[NEED]) == Fraction(record.UNTRIED_POINTS, 3 + 1)


# ------------------------------------------------------------------ the person's reasons


def test_the_persons_reason_is_kept_word_for_word_and_a_too_long_one_is_refused(
    store: FolioStore,
) -> None:
    said = "  Not this one:\nwe export by hand,\tand like it.  "
    bet = case_from(store, NEED, "Export the week as a calendar file", 1_000)
    ended = bets.drop(store, bet.id, reason=said, stamp=1_100)
    assert ended.result["reason"] == said
    assert bets.to_json(ended)["decisions"] == [{"step": "drop", "at_ms": 1_100, "reason": said}]
    other = case_from(store, NEED, "Print the board as a poster", 2_000)
    with pytest.raises(bets.Refused, match="bet_reason_too_long"):
        bets.drop(store, other.id, reason="x" * (bets.MAX_REASON_CHARS + 1))
    assert bets.get(store, other.id).stage == "case"  # type: ignore[union-attr]
    assert bets.drop(store, other.id, reason="   ").result["reason"] == ""
    assert record.turned_down(bets.bets(store, PROJECT))[1]["reason"] == said


async def test_the_reason_comes_with_the_persons_no_through_the_route(
    world: World, tmp_path: Path
) -> None:
    key = world.add(_repo(tmp_path), threads=1)
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person = TestClient(app)
    await world.folio.sync()
    written = person.post(f"/api/folio/projects/{key}/bets", json=case()).json()
    said = "Nobody here plans by the week.\nMaybe next year."
    answer = person.post(f"/api/folio/bets/{written['id']}/drop", json={"reason": said})
    assert answer.status_code == 200
    assert answer.json()["result"]["reason"] == said
    assert answer.json()["decisions"][0]["reason"] == said
    too_long = person.post(f"/api/folio/projects/{key}/bets", json=case(title="Another one"))
    refused = person.post(
        f"/api/folio/bets/{too_long.json()['id']}/drop",
        json={"reason": "y" * (bets.MAX_REASON_CHARS + 1)},
    )
    assert refused.status_code == 409 and refused.json()["detail"] == "bet_reason_too_long"
    assert person.post(f"/api/folio/bets/{too_long.json()['id']}/drop").status_code == 200


def _repo(tmp_path: Path) -> Path:
    from tests.unit.self_build.code_sandbox import git, sandbox

    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    return work


async def test_a_candidate_resembling_a_turned_down_case_without_addressing_it_is_dropped(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    store = world.store
    raw = case(title="Export the week as a calendar file")
    said = "We print our weeks; nobody here opens a calendar."
    old = bets.open_case(store, project.key, raw["title"], raw)
    bets.drop(store, old.id, reason=said)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "export the month as a calendar file", field="print"),
            cand(
                "transfer",
                "combine",
                "export the week as a printable calendar sheet",
                field="print",
                differs=[{"case": 1, "how": "It prints the week on paper, as the team does."}],
            ),
            cand("transfer", "serve", "hand a board over at shift change", field="nursing"),
        ]
    }
    assert await run(world, project, threads)
    shown = model.data("propose")["turned_down"]
    assert shown == [
        {"case": 1, "title": raw["title"], "problem": raw["problem"], "reason": said}
    ], "the round is shown the person's no with their words, as written"
    found = rows(world, project)
    dropped = found["export the month as a calendar file"]
    assert dropped.state == "refused"
    assert dropped.reason["code"] == "turned_down"
    assert (dropped.reason["case"], dropped.reason["reason"]) == (old.id, said)
    addressed = found["export the week as a printable calendar sheet"]
    assert addressed.state in ("passed", "chosen")
    assert addressed.detail["differs"] == [
        {"case": 1, "bet": old.id, "how": "It prints the week on paper, as the team does."}
    ]
    assert found["hand a board over at shift change"].state in ("passed", "chosen")
    # Only the two that passed went to the charter's judge: Python dropped the third first.
    assert [c["job"] for c in model.data("check")["candidates"]] == [
        "export the week as a printable calendar sheet",
        "hand a board over at shift change",
    ]


def test_resemblance_is_by_words_and_a_sentence_for_another_case_does_not_count() -> None:
    turned = [
        {"id": "b1", "title": "Export the week as a calendar file", "job": "", "reason": "No."},
        {"id": "b2", "title": "Read the board aloud", "job": "hear a board read", "reason": ""},
    ]
    assert [n for n, _case, _s in opp.resembles("export a month to the calendar", turned)] == [1]
    assert [n for n, _case, _s in opp.resembles("hear the board read aloud", turned)] == [2]
    assert opp.resembles("share a board with a link", turned) == []
    row = opp.Candidate(
        id="c",
        project=PROJECT,
        round="r",
        n=1,
        source="need",
        move="automate",
        job="export a month to the calendar",
        text="x",
        detail={"differs": [{"case": 2, "how": "It is not read aloud."}]},
    )
    assert opp.unaddressed(row, turned) == {
        "code": "turned_down",
        "case": "b1",
        "title": "Export the week as a calendar file",
        "reason": "No.",
        "score": pytest.approx(opp.resembles(row.job, turned)[0][2], abs=1e-3),
    }
    row.detail["differs"].append({"case": 1, "how": "A month, on paper."})
    assert opp.unaddressed(row, turned) is None
    # One word in common is the project's subject, not a resemblance, however short the job.
    assert opp.likeness("share boards", "Read the board aloud") == 0.0
    assert opp.resembles("share boards", turned) == []
    # The job of the candidate a case was drafted from counts as much as its title.
    by_job = [{"id": "b3", "title": "Voice for boards", "job": "hear the week read aloud"}]
    assert [n for n, _c, _s in opp.resembles("hear the month read aloud", by_job)] == [1]


def drafted(store: FolioStore, cell: tuple[str, str], job: str, title: str, stamp: int) -> bets.Bet:
    """A case drafted from a candidate of ``cell`` whose job is ``job``, under ``title``."""
    raw = case(title=title)
    found = candidate_in(store, cell, job, stamp)
    return bets.open_case(store, PROJECT, raw["title"], raw, opportunity=found, stamp=stamp)


def test_a_case_drafted_from_a_candidate_is_resembled_on_its_own_whatever_else_was_turned_down(
    store: FolioStore,
) -> None:
    # A draft writes the case's title from its candidate's job: the two share most words.
    only = turn_down(store, NEED, "Export the week as a calendar file", 1_000)
    asking = opp.Candidate(
        id="c", project=PROJECT, round="r", n=1, source="need", move="automate",
        job="export a month to the calendar", text="x",
    )  # fmt: skip
    refused = opp.unaddressed(asking, opp.taste(store, PROJECT, 2_000).turned)
    assert refused is not None and refused["case"] == only.id
    alone = refused["score"]
    assert alone == pytest.approx(4 / 7, abs=1e-3)
    # Five "no"s of another cell, about something else, change nothing about this one.
    for n, title in enumerate(
        ["Hand a board over", "Plan a class", "Mail a digest", "Pin a card", "Sort lanes"]
    ):
        turn_down(store, OUTSIDE, title, 3_000 + n * 1_000)
    turned = opp.taste(store, PROJECT, 9_000).turned
    assert len(turned) == record.TURNED_DOWN_SHOWN
    again = opp.unaddressed(asking, turned)
    assert again is not None and (again["case"], again["score"]) == (only.id, alone)
    # A case whose title shares no words with the candidate is found by its candidate's job.
    voiced = drafted(store, NEED, "hear the week read aloud", "Voice for boards", 10_000)
    bets.drop(store, voiced.id, reason="We never listen to boards.", stamp=10_001)
    hearing = opp.Candidate(
        id="h", project=PROJECT, round="r", n=1, source="need", move="automate",
        job="hear the month read aloud", text="x",
    )  # fmt: skip
    by_job = opp.unaddressed(hearing, opp.taste(store, PROJECT, 11_000).turned)
    assert by_job is not None and by_job["case"] == voiced.id
    assert by_job["reason"] == "We never listen to boards."


def test_a_round_is_shown_the_six_newest_no_and_no_more(store: FolioStore) -> None:
    for n in range(record.TURNED_DOWN_SHOWN + 2):
        turn_down(
            store, NEED if n % 2 else OUTSIDE, f"Case number {n}", 1_000 * (n + 1), why=f"No {n}."
        )
    every = bets.bets(store, PROJECT)
    shown = record.turned_down(every)
    assert [row["reason"] for row in shown] == [f"No {n}." for n in range(7, 1, -1)]
    known = opp.taste(store, PROJECT, 10**6)
    assert [row["reason"] for row in opp._turned_down_shown(known)] == [
        f"No {n}." for n in range(7, 1, -1)
    ]
    assert [row["case"] for row in opp._turned_down_shown(known)] == list(range(1, 7))


# ------------------------------------------------------------------ the ranking


def _passed(cells: list[tuple[str, str]], start: int = 1) -> list[opp.Candidate]:
    return [
        opp.Candidate(
            id=f"c{start + i}",
            project=PROJECT,
            round="r",
            n=i + 1,
            source=cell[0],
            move=cell[1],
            job=f"job {start + i}",
            text="x",
            state="passed",
        )
        for i, cell in enumerate(cells)
    ]


CELLS = [("need", "automate"), ("outside", "serve"), ("transfer", "combine"), ("need", "remove")]


def test_ranking_prefers_few_decided_cases_and_kept_bets_and_skips_a_resting_cell() -> None:
    kept = record.BetCell("need", "automate", shown=2, taken=2, further=2, kept=2)
    refused = record.BetCell("outside", "serve", shown=2, turned_down=2)
    taken_once = record.BetCell("transfer", "combine", shown=1, taken=1)
    cells = {
        ("need", "automate"): kept,
        ("outside", "serve"): refused,
        ("transfer", "combine"): taken_once,
    }
    # Place 0 and 1 are the record's; the untried cell ties with the case taken once
    # (one point per decided case each) and wins on fewer decided cases.
    chosen = opp.rank(_passed(CELLS), cells, {}, project=PROJECT, shown=0)
    assert [(c.source, c.move) for c in chosen[:2]] == [("need", "automate"), ("need", "remove")]
    assert (
        record.taste(kept) > record.taste(None) == record.taste(taken_once) > record.taste(refused)
    )
    assert record.taste(None) == Fraction(record.UNTRIED_POINTS)
    # Of two cells taken and taken further alike, the one whose bet was kept goes first.
    alike = {
        ("outside", "serve"): record.BetCell("outside", "serve", shown=2, taken=2, further=2),
        ("transfer", "combine"): record.BetCell(
            "transfer", "combine", shown=2, taken=2, further=2, kept=1
        ),
    }
    two = _passed([("outside", "serve"), ("transfer", "combine")])
    assert [(c.source, c.move) for c in opp.rank(two, alike, {}, project=PROJECT, shown=0)] == [
        ("transfer", "combine"),
        ("outside", "serve"),
    ]
    # A resting cell gets no slot, not even the lot's.
    resting = {("need", "automate"): {"since_ms": 1, "until_ms": 2}}
    for shown in range(6):
        chosen = opp.rank(_passed(CELLS), cells, resting, project=PROJECT, shown=shown)
        assert ("need", "automate") not in {(c.source, c.move) for c in chosen}
        assert len({(c.source, c.move) for c in chosen}) == len(chosen) == opp.PASS_ON


def test_the_drawn_slot_appears_one_time_in_three_over_seeded_rounds() -> None:
    kept = {("need", "automate"): record.BetCell("need", "automate", shown=3, taken=3, kept=3)}
    drawn_cells: Counter[tuple[str, str]] = Counter()
    slots = drawn = shown = 0
    for round_no in range(120):
        chosen = opp.rank(_passed(CELLS, 10 * round_no), kept, {}, project=PROJECT, shown=shown)
        slots += len(chosen)
        for place, row in enumerate(chosen):
            if row.detail.get("drawn"):
                drawn += 1
                drawn_cells[(row.source, row.move)] += 1
                assert opp.lot_slot(shown + place)
            else:
                assert not opp.lot_slot(shown + place)
        shown += len(chosen)
    assert slots == 360 and drawn * 3 == slots, "one slot in three, exactly"
    # The lot draws among the cells still open for its slot, each of them again and again.
    assert set(drawn_cells) <= set(CELLS) and min(drawn_cells.values()) >= 10
    # Seeded: the same slot of the same project draws the same cell; another project may not.
    assert opp.draw(PROJECT, 5, CELLS) == opp.draw(PROJECT, 5, list(reversed(CELLS)))
    assert len({opp.draw(f"p{i}", 2, CELLS) for i in range(20)}) > 1


def test_the_lot_gives_every_open_cell_the_same_chance_slot_by_slot() -> None:
    # Over 4,000 places of one project each of four open cells is drawn about a quarter of
    # the time: the place seeds the lot, so the slots of one project do not all draw alike.
    drawn = Counter(opp.draw(PROJECT, place, CELLS) for place in range(4_000))
    assert set(drawn) == set(CELLS)
    assert all(abs(n - 1_000) <= 120 for n in drawn.values()), drawn


# ------------------------------------------------------------------ stepping stones


def test_a_prototype_a_later_bet_built_on_is_fruitful_and_a_kept_bet_names_it(
    store: FolioStore,
) -> None:
    stone = case_from(store, OUTSIDE, "Print the board as a poster", 1_000)
    bets.go_prototype(store, stone.id, say=say, in_force=None, stamp=1_100)
    end_work(
        store,
        work_of(store, stone, "prototype"),
        "review",
        branch="proto/poster",
        summary="Renders a board to one A3 page.",
    )
    bets.shelve(store, stone.id, reason="Not now.", stamp=1_200)
    assert cells_of(store)[OUTSIDE].fruitful == 0
    raw = case(title="Print the week", builds_on=[stone.id, "unknown", stone.id])
    found = candidate_in(store, NEED, "print the week", 2_000)
    later = bets.open_case(store, PROJECT, raw["title"], raw, opportunity=found, stamp=2_000)
    assert later.case["builds_on"] == [stone.id], "only an earlier bet of the project counts"
    assert cells_of(store)[OUTSIDE].fruitful == 0, "a case not taken built on nothing yet"
    bets.go_prototype(store, later.id, say=say, in_force=None, stamp=2_100)
    prompt = work_of(store, later, "prototype").prompt
    assert "proto/poster" in prompt and "Renders a board to one A3 page." in prompt
    outside = cells_of(store)[OUTSIDE]
    assert (outside.fruitful, outside.further, outside.points) == (1, 0, 2)
    assert opp.bets_record(store, PROJECT, 2_200)["built_on"] == [], "named once it is kept"
    end_work(store, work_of(store, later, "prototype"), "review", branch="proto/week")
    kept = use(store, later, trial_lands(store, later, 9_000) + 1)
    page = opp.bets_record(store, PROJECT, kept.ended_ms)
    assert page["built_on"] == [{"bet": kept.id, "on": [stone.id]}]
    assert bets.to_json(kept)["builds_on"] == [stone.id]
    with pytest.raises(bets.Refused, match="bet_case_builds_on"):
        bets.check_case("x", case(builds_on=["a", "b", "c", "d", "e", "f"]))


def builds_on(store: FolioStore, stones: list[str], title: str, stamp: int) -> bets.Bet:
    """A case of the NEED cell that names ``stones`` as built on."""
    raw = case(title=title, builds_on=stones)
    found = candidate_in(store, NEED, title.lower(), stamp)
    return bets.open_case(store, PROJECT, raw["title"], raw, opportunity=found, stamp=stamp)


def test_only_a_stopped_prototype_a_later_bet_the_person_took_built_on_is_fruitful(
    store: FolioStore,
) -> None:
    # Taken further and kept, then built on: counted as further, never twice.
    further = keep(store, case_from(store, OUTSIDE, "Share a board", 1_000), 1_100)
    # Turned down at its case, never a prototype, then built on: not a stepping stone.
    no = turn_down(store, ("transfer", "combine"), "Plan a class", further.ended_ms + 1_000)
    # A prototype stopped, built on only by a case the person turned down.
    stone = case_from(store, ("outside", "combine"), "Print the board", no.ended_ms + 1_000)
    bets.go_prototype(store, stone.id, say=say, in_force=None, stamp=no.ended_ms + 1_100)
    end_work(store, work_of(store, stone, "prototype"), "review", branch="proto/print")
    bets.shelve(store, stone.id, reason="Not now.", stamp=no.ended_ms + 1_200)
    t = no.ended_ms + 2_000
    refused = builds_on(store, [stone.id], "Print the month", t)
    bets.drop(store, refused.id, stamp=t + 1)
    taken = builds_on(store, [further.id, no.id], "Share the week", t + 1_000)
    bets.go_prototype(store, taken.id, say=say, in_force=None, stamp=t + 1_100)
    assert record.stepping_stones(bets.bets(store, PROJECT)) == {taken.id: [further.id, no.id]}
    cells = cells_of(store)
    assert (cells[OUTSIDE].further, cells[OUTSIDE].fruitful, cells[OUTSIDE].points) == (1, 0, 3)
    assert cells[("transfer", "combine")].fruitful == 0
    assert cells[("outside", "combine")].fruitful == 0
    # Once a bet the person took names the stopped prototype, it is fruitful.
    bets.shelve(store, taken.id, stamp=t + 1_500)
    later = builds_on(store, [stone.id], "Print the year", t + 2_000)
    assert cells_of(store)[("outside", "combine")].fruitful == 0, "not before the go"
    bets.go_prototype(store, later.id, say=say, in_force=None, stamp=t + 2_100)
    assert cells_of(store)[("outside", "combine")].fruitful == 1


# ------------------------------------------------------------------ drafting and the page


async def test_a_round_drafts_cases_from_what_it_chose_best_first_while_there_is_room(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    store = world.store
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "hand a board over at shift change", field="nursing"),
            cand("transfer", "combine", "merge two boards into one", field="logistics"),
            cand("transfer", "serve", "plan a board for a school class", field="teaching"),
        ]
    }
    titles = iter(["Shift handover", "Board merge", "Class boards"])
    model.draft = lambda kind, data: case(title=next(titles), switch=f"s{len(model.drafts())}")
    # Two cases wait already: there is room for one.
    for title in ("First", "Second"):
        raw = case(title=title)
        bets.open_case(store, project.key, raw["title"], raw)
    assert await run(world, project, threads)
    chosen = sorted(
        (row for row in opp.candidates(store, project.key) if row.state == "chosen"),
        key=lambda row: row.rank,
    )
    assert len(chosen) == 3 and len(model.drafts()) == 1
    assert model.drafts()[0]["candidate"]["title"] == chosen[0].job
    drafted = [b for b in bets.bets(store, project.key) if b.opportunity]
    assert [b.opportunity for b in drafted] == [chosen[0].id]
    assert store.proposals(project=project.key) == [], "a drafted case starts nothing"
    assert bets.starts(store, project.key, opp.now_ms())["bets"] == 1, "the round counts"
    # With three cases waiting, no round runs: nothing could reach the person.
    later = opp.last_round(store, project.key)["at_ms"] + opp.ROUND_EVERY_MS
    monkeypatch.setattr(opp, "now_ms", lambda: later)
    assert not await run(world, project, threads)
    # With a bets share of zero, none runs either.
    for bet in bets.bets(store, project.key, stages=("case",)):
        bets.drop(store, bet.id)
    bets.set_shares(store, project.key, {"upkeep": 80, "improvement": 20, "bets": 0})
    assert not await run(world, project, threads)
    bets.set_shares(store, project.key, bets.DEFAULT_SHARES)
    assert await run(world, project, threads)


async def test_the_page_carries_the_record_of_bets_as_counts_and_no_model_is_asked(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, _threads = await ready(world, tmp_path)
    store = world.store
    for n, title in enumerate(["Print the board", "Mail the board", "Read the board aloud"]):
        raw = case(title=title)
        found = opp.Candidate(
            id=new_id(), project=project.key, round="r", n=n + 1, source="need",
            move="automate", job=title, text=title, state="chosen", created_ms=1,
        )  # fmt: skip
        opp._save(store, [found], {"id": "r", "project": project.key, "at_ms": 1})
        bet = bets.open_case(store, project.key, raw["title"], raw, opportunity=found.id)
        bets.drop(store, bet.id, reason=f"No {n}.")

    async def no_model(system: str, prompt: str, max_tokens: int) -> str:
        raise AssertionError("the record of bets asked a model")

    monkeypatch.setattr(brain, "_override", no_model)
    overview = await world.folio.overview()
    (mine,) = [r for r in overview["record"] if r["project"] == project.key]
    (cell,) = mine["bets"]["cells"]
    assert (cell["source"], cell["move"]) == ("need", "automate")
    assert (cell["shown"], cell["turned_down"], cell["decided"], cell["too_few"]) == (
        3,
        3,
        3,
        False,
    )
    assert cell["rest"] is not None and len(cell["rest"]["cases"]) == 3
    assert [row["reason"] for row in mine["bets"]["turned_down"]] == ["No 2.", "No 1.", "No 0."]

    def no_float(value: Any) -> None:
        assert not isinstance(value, float), "every number of the record is a count or a time"
        for inner in (
            value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
        ):
            no_float(inner)

    no_float(mine["bets"])
    json.dumps(mine["bets"])


# ------------------------------------------------------------------ the round, again


def _no_in(store: FolioStore, key: str, cell: tuple[str, str], title: str, why: str) -> bets.Bet:
    """A case drafted in ``key`` from a candidate of ``cell``, turned down with ``why``."""
    raw = case(title=title, switch=f"s_{new_id()}")
    found = opp.Candidate(
        id=new_id(), project=key, round="old", n=1, source=cell[0], move=cell[1],
        job=title.lower(), text=title, state="chosen", created_ms=1,
    )  # fmt: skip
    opp._save(store, [found], {"id": "old", "project": key, "at_ms": 1})
    bet = bets.open_case(store, key, raw["title"], raw, opportunity=found.id)
    return bets.drop(store, bet.id, reason=why)


async def test_a_reshaped_candidate_resembling_a_turned_down_case_is_refused_too(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    said = "We print our weeks; nobody here opens a calendar."
    old = _no_in(world.store, project.key, NEED, "Export the week as a calendar file", said)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "sync boards through a hosted relay", field="aviation"),
        ]
    }
    model.check = lambda kind, data: crossing(data, {"sync boards through a hosted relay": 1})
    model.reshape = lambda kind, data: {
        "candidates": [
            {
                "candidate": 1,
                "job": "export a month to the calendar offline",
                "text": "No server.",
            }
        ]
    }
    assert await run(world, project, threads)
    reshaped = rows(world, project)["export a month to the calendar offline"]
    assert reshaped.reshaped_from, "the candidate crossed a limit and was reshaped"
    assert reshaped.state == "refused" and reshaped.reason["code"] == "turned_down"
    assert (reshaped.reason["case"], reshaped.reason["reason"]) == (old.id, said)
    assert model.kinds() == ["propose", "check", "reshape", "check"]


async def test_a_round_marks_a_resting_cells_candidate_and_shows_a_draft_the_earlier_bets(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    store = world.store
    resting = ("transfer", "transfer")
    for n, title in enumerate(["Print the board", "Mail the board", "Read the board aloud"]):
        _no_in(store, project.key, resting, title, f"No {n}.")
    # An earlier bet whose prototype was built and then stopped: a draft may build on it.
    raw = case(title="Board poster", switch="poster")
    stone = bets.open_case(store, project.key, raw["title"], raw)
    bets.go_prototype(store, stone.id, say=say, in_force=None)
    end_work(
        store, work_of(store, stone, "prototype"), "review", branch="proto/poster",
        summary="Renders a board to one A3 page.",
    )  # fmt: skip
    bets.shelve(store, stone.id, reason="Not now.")
    rest = opp.taste(store, project.key, opp.now_ms()).resting[resting]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "hand a board over at shift change", field="nursing"),
            cand("transfer", "combine", "merge two boards into one", field="logistics"),
        ]
    }
    model.draft = lambda kind, data: case(
        title=f"Case {len(model.drafts())}", switch=f"d{len(model.drafts())}"
    )
    assert await run(world, project, threads)
    found = rows(world, project)
    passed = found["hand a board over at shift change"]
    assert passed.state == "passed"
    assert passed.reason == {
        "code": "cell_rests",
        "since_ms": rest["since_ms"],
        "until_ms": rest["until_ms"],
    }
    assert found["merge two boards into one"].state == "chosen"
    (shown,) = model.drafts()
    assert shown["earlier"] == [
        {
            "id": stone.id,
            "title": "Board poster",
            "stage": "shelved",
            "established": "Renders a board to one A3 page.",
        }
    ], "a draft is shown the earlier bets it may build on"


async def test_drafting_cut_off_half_way_keeps_the_chosen_and_drafts_them_on_a_later_pass(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    store = world.store
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "hand a board over at shift change", field="nursing"),
            cand("transfer", "combine", "merge two boards into one", field="logistics"),
            cand("transfer", "serve", "plan a board for a school class", field="teaching"),
        ]
    }

    def drafts_then(stop: BaseException | None) -> Any:
        def answer(kind: str, data: dict[str, Any]) -> dict[str, Any]:
            if stop is not None and len(model.drafts()) == 2:
                raise stop
            return case(
                title=data["candidate"]["title"].capitalize(), switch=f"s{len(model.drafts())}"
            )

        return answer

    # The person takes the seat while the second case is drafted.
    model.draft = drafts_then(ForegroundActive("foreground work occupies research capacity"))
    with pytest.raises(ForegroundActive):
        await run(world, project, threads)
    chosen = sorted(
        (row for row in opp.candidates(store, project.key) if row.state == "chosen"),
        key=lambda row: row.rank,
    )
    assert len(chosen) == 3
    assert [b.opportunity for b in bets.bets(store, project.key)] == [chosen[0].id]
    assert [row.id for row in opp.undrafted(store, project.key)] == [r.id for r in chosen[1:]]
    assert not opp.due(store, project.key, opp.now_ms()), "the round itself was stored"
    # The next pass drafts what is owed, best first, and asks for no new round.
    model.draft = drafts_then(None)
    assert await run(world, project, threads)
    assert model.kinds().count("propose") == 1
    assert sorted(b.opportunity for b in bets.bets(store, project.key)) == sorted(
        r.id for r in chosen
    )
    assert opp.undrafted(store, project.key) == []
    assert not await run(world, project, threads), "nothing is owed and no round is due"


async def test_no_seat_answering_half_way_through_drafting_waits_and_then_drafts_the_rest(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    store = world.store
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "hand a board over at shift change", field="nursing"),
            cand("transfer", "combine", "merge two boards into one", field="logistics"),
        ]
    }

    def second_gone(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        if len(model.drafts()) == 2:
            raise brain.BackgroundDeferred("no subscription or local model answered")
        return case(title=data["candidate"]["title"].capitalize(), switch=f"s{len(model.drafts())}")

    model.draft = second_gone
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    assert len(opp.undrafted(store, project.key)) == 1
    assert opp.deferred(store, project.key)["at_ms"] == clock["now"] + opp.RETRY_MS
    assert not await run(world, project, threads), "it waits for the seat"
    clock["now"] += opp.RETRY_MS
    model.draft = lambda kind, data: case(title="The rest", switch="rest")
    assert await run(world, project, threads)
    assert opp.undrafted(store, project.key) == [] and opp.deferred(store, project.key) == {}
    assert len([b for b in bets.bets(store, project.key) if b.opportunity]) == 2


# ------------------------------------------------------------------ one decision at a time


def _blocked_at(monkeypatch: pytest.MonkeyPatch, step: str) -> tuple[Any, Any]:
    """Hold the person's ``step`` decision between its check and its write; returns the
    event set once it is held and the one that lets it go on."""
    held, go_on = threading.Event(), threading.Event()
    real = bets._decided

    def slow(bet: bets.Bet, name: str, stamp: int, reason: str = "") -> None:
        if name == step:
            held.set()
            go_on.wait(10)
        real(bet, name, stamp, reason)

    monkeypatch.setattr(bets, "_decided", slow)
    return held, go_on


def _race(first: Any, second: Any, held: Any, go_on: Any) -> tuple[Any, Any]:
    """Run ``first`` until it is held, give ``second`` up to two seconds to run (it ends at
    once when nothing holds it back), then let ``first`` go on. Returns what each returned
    or raised."""
    out: dict[str, Any] = {}

    def call(name: str, fn: Any) -> None:
        try:
            out[name] = fn()
        except bets.Refused as exc:
            out[name] = exc

    one = threading.Thread(target=call, args=("first", first))
    one.start()
    assert held.wait(10)
    two = threading.Thread(target=call, args=("second", second))
    two.start()
    two.join(2.0)
    go_on.set()
    one.join(10)
    two.join(10)
    return out["first"], out["second"]


def test_a_no_at_the_case_never_overwrites_a_go_that_came_in_between(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    bet = case_from(store, NEED, "Export the week", 1_000)
    held, go_on = _blocked_at(monkeypatch, "drop")
    no, go = _race(
        lambda: bets.drop(store, bet.id, reason="No.", stamp=2_000),
        lambda: bets.go_prototype(store, bet.id, say=say, in_force=None, stamp=1_500),
        held,
        go_on,
    )
    after = bets.get(store, bet.id)
    assert after is not None
    steps = [entry["step"] for entry in after.data["decisions"]]
    queued = [p for p in store.proposals(project=PROJECT) if p.state == "queued"]
    # One of the two decisions stands, whole; the other is refused.
    assert isinstance(go, bets.Refused) and str(go) == "bet_not_a_case"
    assert (after.stage, steps, queued) == ("dropped", ["drop"], [])
    assert record.case_decision(after) == ("turned_down", 2_000)
    assert isinstance(no, bets.Bet)


def test_stopping_a_prototype_never_overwrites_a_trial_started_in_between(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    bet = case_from(store, NEED, "Export the week", 1_000)
    bets.go_prototype(store, bet.id, say=say, in_force=None, stamp=1_100)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="proto/week")
    held, go_on = _blocked_at(monkeypatch, "shelve")
    stop, trial = _race(
        lambda: bets.shelve(store, bet.id, reason="Not now.", stamp=2_000),
        lambda: bets.go_trial(store, bet.id, say=say, stamp=1_500),
        held,
        go_on,
    )
    after = bets.get(store, bet.id)
    assert after is not None
    steps = [entry["step"] for entry in after.data["decisions"]]
    trials = [p for p in store.proposals(project=PROJECT) if p.state == "queued"]
    assert isinstance(trial, bets.Refused) and str(trial) == "bet_not_a_prototype"
    assert (after.stage, steps, after.trial_ms, trials) == (
        "shelved",
        ["prototype", "shelve"],
        0,
        [],
    )
    assert isinstance(stop, tuple)


async def test_a_round_that_finishes_ends_the_wait_even_when_its_drafting_then_has_no_seat(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    store = world.store
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    model = Model(monkeypatch)
    model.propose = gone  # no seat finishes the proposal, twice: the wait doubles
    for _ in range(2):
        with pytest.raises(CapacityDeferred):
            await run(world, project, threads)
        clock["now"] = opp.deferred(store, project.key)["at_ms"]
    assert opp.deferred(store, project.key)["times"] == 2
    # Then a round finishes, and no seat answers its drafting: the round's end began the
    # count again, so the drafting waits an hour, not four.
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "combine", "merge two boards into one", field="logistics")]
    }
    model.draft = gone
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    assert opp.last_round(store, project.key)["written"] == 1
    assert opp.deferred(store, project.key) == {
        "at_ms": clock["now"] + opp.RETRY_MS,
        "times": 1,
    }
    assert len(opp.undrafted(store, project.key)) == 1
