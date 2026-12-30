"""Feature bets (#2359): a case, a prototype, a trial, then kept or removed by measured use.

The rules are tested on ``folio.db`` with the runs a bet's work would leave, and once end
to end: a project that is not on GitHub, the scripted coding agent of ``world.py`` and real
git, from the case to the removal of an unused trial and back. No model is asked and
nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import importlib
import importlib.util
import json
import shutil
import sqlite3
import stat
import unicodedata
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from dodaios.folio import bet_pulls, bet_steps, bets, builder, charter, review
from dodaios.folio.choice import Candidate
from dodaios.folio.context import BuildError
from dodaios.folio.loop import Folio
from dodaios.folio.store import FolioStore, Project, Proposal, Run
from dodaios.self_build import brain
from dodaios.ui.web.folio_routes import router
from tests.unit.self_build.code_sandbox import git, sandbox

from .world import FakeThread, World, make_world

PROJECT = "p1"
#: Every limit a person can run into is pinned by its value here, never read from ``bets``.
DAY = 86_400_000
HOUR = 3_600_000
#: The split of self-started work until the person sets one.
SEVENTY_TWENTY_TEN = {"upkeep": 70, "improvement": 20, "bets": 10}


def say(key: str, **fields: Any) -> str:
    """The phrase catalog's key with its fields: enough to tell the sentences apart."""
    return key + "".join(f" {name}={value}" for name, value in sorted(fields.items()))


def case(**changes: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "title": "Export the week as a calendar file",
        "problem": "People copy their planned week into a calendar by hand.",
        "audience": "Everyone who plans a week here.",
        "why_now": "Three issues this month ask for it.",
        "proof": "One week exported and opened in a calendar app.",
        "ends": "Nobody exports a week within its trial.",
        "cost": "Nothing to run: the file is written on this computer.",
        "services": [],
        "surface": "One menu entry: Export week.",
        "replaces": "Moves into the existing Share menu; replaces the copy-as-text entry.",
        "new_place": False,
        "switch": "week_export",
        "measure": {"kind": "uses", "at_least": 2, "days": 7},
    }
    raw.update(changes)
    return raw


@pytest.fixture
def store(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "folio.db")


def opened(store: FolioStore, project: str = PROJECT, **changes: Any) -> bets.Bet:
    raw = case(**changes)
    return bets.open_case(store, project, raw["title"], raw)


def project_of(key: str = PROJECT, folder: str = "", mode: int = 1) -> Project:
    return Project(key=key, folder=folder, name=key, mode=mode)


def work_of(store: FolioStore, bet: bets.Bet, step: str) -> Proposal:
    held = (bets.get(store, bet.id) or bet).data[step]
    proposal = store.proposal(str(held["proposal"]))
    assert proposal is not None
    return proposal


def end_work(
    store: FolioStore, proposal: Proposal, state: str, *, mode: int = 1, **data: Any
) -> Run:
    """The run a bet's work leaves when it ends ``state`` (a run state)."""
    run = store.open_run(proposal, mode)
    store.save_run(run, state=state, stage="done" if state != "review" else "review", **data)
    proposal_state = {"review": "review", "stopped": "queued"}.get(state, state)
    store.update_proposal(proposal.id, state=proposal_state, run=run.id)
    return run


def ready_prototype(store: FolioStore, bet: bets.Bet) -> Run:
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    return end_work(
        store,
        work_of(store, bet, "prototype"),
        "review",
        branch="dodaios/prototype-week",
        summary="Exports one week; run `python -m app export` to see it.",
    )


def in_trial(store: FolioStore, bet: bets.Bet, stamp: int = 1_000) -> tuple[bets.Bet, Run]:
    """A bet whose trial landed at ``stamp``."""
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say, stamp=stamp)
    trial = end_work(store, work_of(store, bet, "trial"), "merged", base="main")
    store.save_run(trial)  # its end is when it landed
    bets.review(store, project_of(), say=say, stamp=stamp)
    landed = bets.get(store, bet.id)
    assert landed is not None and landed.data["trial"]["landed_ms"]
    return landed, trial


# ------------------------------------------------------------------ the case


@pytest.mark.parametrize("missing", ["replaces", "ends"])
@pytest.mark.parametrize("empty", [None, "", "   "])
def test_a_case_without_what_it_replaces_or_what_ends_it_is_refused(
    store: FolioStore, missing: str, empty: str | None
) -> None:
    raw = case()
    if empty is None:
        raw.pop(missing)
    else:
        raw[missing] = empty
    with pytest.raises(bets.Refused, match=f"bet_case_{missing}"):
        bets.open_case(store, PROJECT, raw["title"], raw)
    assert bets.bets(store, PROJECT) == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"title": ""}, "bet_case_title"),
        ({"problem": ""}, "bet_case_problem"),
        ({"cost": ""}, "bet_case_cost"),
        ({"new_place": None}, "bet_case_new_place"),
        ({"new_place": "no"}, "bet_case_new_place"),
        ({"switch": "two words"}, "bet_case_switch"),
        ({"services": ["", "x"]}, "bet_case_services"),
        ({"measure": {"kind": "uses", "at_least": 0, "days": 7}}, "bet_measure"),
        ({"measure": {"kind": "uses", "at_least": 2, "days": 2}}, "bet_measure"),
        ({"measure": {"kind": "references", "at_least": 2, "days": 7}}, "bet_measure"),
        ({"measure": {"kind": "stars", "at_least": 2, "days": 7}}, "bet_measure"),
    ],
)
def test_a_case_says_everything_or_it_is_refused(
    store: FolioStore, change: dict[str, Any], code: str
) -> None:
    raw = case(**change)
    with pytest.raises(bets.Refused, match=code):
        bets.open_case(store, PROJECT, raw["title"], raw)


def test_a_bet_that_adds_a_new_place_says_so_and_is_marked(store: FolioStore) -> None:
    plain = opened(store)
    marked = opened(store, new_place=True, title="A planning board")
    assert not plain.new_place and marked.new_place
    shown = {b["title"]: b for b in bets.page(store, PROJECT)["bets"]}
    assert shown["A planning board"]["new_place"] is True
    assert shown["Export the week as a calendar file"]["new_place"] is False


def test_every_bet_carries_its_removal_from_its_case_on(store: FolioStore) -> None:
    bet = opened(store)
    prompt = bet.removal["prompt"]
    assert "week_export" in prompt and "Remove its code" in prompt
    assert "Moves into the existing Share menu" in prompt, "the place it moved into comes back"


def test_at_most_three_cases_wait_per_project(store: FolioStore) -> None:
    for n in range(3):
        opened(store, title=f"Capability {n}")
    with pytest.raises(bets.Refused, match="bet_too_many_cases"):
        opened(store, title="One too many")
    opened(store, project="p2", title="Another project has its own three")
    assert bets.page(store, PROJECT)["cases"] == {"waiting": 3, "of": 3}


def test_nothing_starts_by_itself(store: FolioStore) -> None:
    bet = opened(store)
    assert store.proposals(project=PROJECT) == [], "a case queues no work"
    assert not bets.review(store, project_of(), say=say)
    assert bets.get(store, bet.id).stage == "case"  # type: ignore[union-attr]
    stopped = Proposal(
        id="x", project=PROJECT, source=bets.SOURCE, kind="prototype", title="t", prompt="p"
    )
    trusted = Project(key=PROJECT, folder="", name=PROJECT, mode=3, has_tests=True)
    plain = Proposal(id="y", project=PROJECT, source="scout", kind="test", title="t", prompt="p")
    assert not Folio.needs_seal(plain, trusted, level_now=4), "mode 3 starts plain work"
    assert Folio.needs_seal(stopped, trusted, level_now=4), (
        "a bet's work that went back to the list waits for the person, in every mode"
    )


# ------------------------------------------------------------------ the stages


def test_the_persons_go_at_the_case_queues_the_prototype(store: FolioStore) -> None:
    bet = opened(store)
    moved = bets.go_prototype(store, bet.id, say=say, in_force=None)
    assert moved.stage == "prototype"
    work = work_of(store, bet, "prototype")
    assert (work.source, work.kind, work.state, work.sealed) == ("bet", "prototype", "queued", True)
    assert "never merged" in work.prompt and "One week exported" in work.prompt
    assert moved.data["decisions"][0]["step"] == "prototype"


def test_a_second_bet_cannot_pass_its_case_while_one_is_in_prototype_or_trial(
    store: FolioStore,
) -> None:
    first, second = opened(store), opened(store, title="A second capability")
    bets.go_prototype(store, first.id, say=say, in_force=None)
    with pytest.raises(bets.Refused, match="bet_one_at_a_time"):
        bets.go_prototype(store, second.id, say=say, in_force=None)

    end_work(store, work_of(store, first, "prototype"), "review", branch="dodaios/p")
    bets.go_trial(store, first.id, say=say)
    with pytest.raises(bets.Refused, match="bet_one_at_a_time"):
        bets.go_prototype(store, second.id, say=say, in_force=None)
    assert bets.get(store, second.id).stage == "case"  # type: ignore[union-attr]

    other = opened(store, project="p2")
    assert bets.go_prototype(store, other.id, say=say, in_force=None).stage == "prototype"


def test_once_the_first_bet_ended_the_next_may_pass(store: FolioStore) -> None:
    first, second = opened(store), opened(store, title="A second capability")
    bets.go_prototype(store, first.id, say=say, in_force=None)
    bets.shelve(store, first.id, say=say)
    assert bets.go_prototype(store, second.id, say=say, in_force=None).stage == "prototype"


def test_the_trial_waits_for_a_prototype_to_see(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    with pytest.raises(bets.Refused, match="bet_prototype_not_ready"):
        bets.go_trial(store, bet.id, say=say)


def test_a_prototype_is_run_in_mode_one_and_never_merged(store: FolioStore) -> None:
    bet = opened(store)
    run = ready_prototype(store, bet)
    work = work_of(store, bet, "prototype")
    assert bets.run_project(work, project_of(mode=3)).mode == 1
    with pytest.raises(bets.Refused, match="bet_prototype_never_merges"):
        bets.refuse_merge(store, run)
    plain = Proposal(id="y", project=PROJECT, source="scout", kind="test", title="t", prompt="p")
    assert bets.run_project(plain, project_of(mode=3)).mode == 3


def test_a_shelved_prototype_keeps_its_branch_and_what_it_established(
    store: FolioStore, tmp_path: Path
) -> None:
    work = sandbox(tmp_path)
    git(work, "branch", "dodaios/prototype-week")  # what the prototype's run left
    bet = opened(store)
    ready_prototype(store, bet)
    bets.review(store, project_of(), say=say)
    shelved, waiting = bets.shelve(store, bet.id, say=say)
    assert shelved.stage == "shelved" and waiting is not None
    assert shelved.result["branch"] == "dodaios/prototype-week"
    assert "python -m app export" in shelved.result["established"]

    later = opened(store, title="Export a month")
    bets.go_prototype(store, later.id, say=say, in_force=None, folder=str(work))
    prompt = work_of(store, later, "prototype").prompt
    assert "its branch dodaios/prototype-week is still there" in prompt, (
        "a later bet can build on the branch an earlier prototype left"
    )
    assert "python -m app export" in prompt, "and on what it established"


@pytest.mark.parametrize("state", ["failed", "declined", "closed"])
def test_a_later_prototype_is_never_told_of_a_branch_that_is_gone(
    store: FolioStore, tmp_path: Path, state: str
) -> None:
    """A rejected, failed or closed prototype's run deletes its branch (``builder.cleanup``):
    what it established is still told, its branch is not."""
    work = sandbox(tmp_path)
    git(work, "branch", "dodaios/kept")
    kept = opened(store, title="A kept prototype")
    bets.go_prototype(store, kept.id, say=say, in_force=None)
    end_work(store, work_of(store, kept, "prototype"), "review", branch="dodaios/kept")
    bets.shelve(store, kept.id, say=say)
    gone = opened(store, title="A gone prototype")
    bets.go_prototype(store, gone.id, say=say, in_force=None)
    run = end_work(store, work_of(store, gone, "prototype"), state, branch="dodaios/gone")
    store.save_run(run, note="The export needs the week's time zone.")
    bets.review(store, project_of(folder=str(work)), say=say)

    later = opened(store, title="Export a month")
    bets.go_prototype(store, later.id, say=say, in_force=None, folder=str(work))
    prompt = work_of(store, later, "prototype").prompt
    assert "dodaios/gone" not in prompt and "still exist" not in prompt
    assert "A gone prototype: The export needs the week's time zone." in prompt
    assert "A kept prototype (its branch dodaios/kept is still there)" in prompt


@pytest.mark.parametrize("state", ["failed", "declined", "closed"])
def test_a_prototype_that_did_not_come_about_is_shelved(store: FolioStore, state: str) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    end_work(store, work_of(store, bet, "prototype"), state, branch="dodaios/p")
    assert bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == f"prototype_{state}" and ended.result["branch"] == "dodaios/p"


# ------------------------------------------------------------------ the measure


def test_the_measure_can_change_before_the_trial_and_never_after(store: FolioStore) -> None:
    bet = opened(store)
    ready_prototype(store, bet)
    raw = case(measure={"kind": "uses", "at_least": 3, "days": 14})
    assert bets.edit_case(store, bet.id, raw["title"], raw).measure["at_least"] == 3

    bets.go_trial(store, bet.id, say=say)
    raw = case(measure={"kind": "uses", "at_least": 1, "days": 60})
    with pytest.raises(bets.Refused, match="bet_measure_fixed"):
        bets.edit_case(store, bet.id, raw["title"], raw)
    conn, _lock = store.database()
    with pytest.raises(sqlite3.IntegrityError, match="keeps the measure it started with"):
        conn.execute("UPDATE bets SET measure = '{}' WHERE id = ?", (bet.id,))
    with pytest.raises(sqlite3.IntegrityError, match="keeps the measure it started with"):
        conn.execute("UPDATE bets SET trial_ms = 1 WHERE id = ?", (bet.id,))
    held = bets.get(store, bet.id)
    assert held is not None and held.measure == {
        "kind": "uses",
        "at_least": 3,
        "days": 14,
        "name": "",
    }
    assert bets.to_json(held)["measure_fixed"] is True


def test_a_bet_that_ended_stays_as_it_ended(store: FolioStore) -> None:
    bet = bets.drop(store, opened(store).id)
    assert bet.stage == "dropped"
    conn, _lock = store.database()
    with pytest.raises(sqlite3.IntegrityError, match="stays as it ended"):
        conn.execute("UPDATE bets SET stage = 'case' WHERE id = ?", (bet.id,))
    with pytest.raises(bets.Refused, match="bet_not_a_case"):
        bets.go_prototype(store, bet.id, say=say, in_force=None)


@pytest.mark.parametrize("end", ["kept", "shelved", "removed"])
def test_folio_db_keeps_every_end_and_lets_a_removal_move_only_to_its_restore(
    store: FolioStore, end: str
) -> None:
    bet = opened(store)
    if end == "kept":
        bets.restore(store, removing(store, bet).id, say=say)
    elif end == "shelved":
        bets.go_prototype(store, bet.id, say=say, in_force=None)
        bets.shelve(store, bet.id, say=say)
    else:
        removed(store, bet)
    assert (bets.get(store, bet.id) or bet).stage == end
    conn, _lock = store.database()
    for stage in ("case", "trial", "kept" if end != "kept" else "removed"):
        with pytest.raises(sqlite3.IntegrityError, match="stays as it ended"):
            conn.execute("UPDATE bets SET stage = ? WHERE id = ?", (stage, bet.id))
    if end == "removed":
        conn.execute("UPDATE bets SET stage = 'restoring' WHERE id = ?", (bet.id,))


def test_a_used_trial_is_kept(store: FolioStore) -> None:
    bet, trial = in_trial(store, opened(store))
    landed = int(bet.data["trial"]["landed_ms"])
    bets.note_use(store, bet.id, stamp=landed + 1)
    bets.review(store, project_of(), say=say, stamp=landed + 2)
    assert bets.get(store, bet.id).stage == "trial"  # type: ignore[union-attr]
    bets.note_use(store, bet.id, stamp=landed + DAY)
    bets.review(store, project_of(), say=say, stamp=landed + DAY + 1)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept"
    assert kept.result == {"count": 2, "at_least": 2, "days": 7, "kind": "uses", "code": "used"}
    assert [p for p in store.proposals(project=PROJECT) if p.kind == "chore"] == []


def test_a_use_counts_only_while_the_trial_runs(store: FolioStore) -> None:
    bet = opened(store)
    with pytest.raises(bets.Refused, match="bet_no_trial_running"):
        bets.note_use(store, bet.id)
    bet, _trial = in_trial(store, bet)
    deadline = int(bet.data["trial"]["deadline_ms"])
    with pytest.raises(bets.Refused, match="bet_no_trial_running"):
        bets.note_use(store, bet.id, stamp=deadline)


def test_an_unused_trial_is_removed_by_its_prepared_work_with_the_counts(
    store: FolioStore,
) -> None:
    bet, trial = in_trial(store, opened(store))
    store.save_run(trial, branch="dodaios/trial-week", base_sha="a" * 40, head="b" * 40)
    landed = int(bet.data["trial"]["landed_ms"])
    bets.note_use(store, bet.id, stamp=landed + 5)
    deadline = int(bet.data["trial"]["deadline_ms"])
    bets.review(store, project_of(), say=say, stamp=deadline - 1)
    assert bets.get(store, bet.id).stage == "trial"  # type: ignore[union-attr]

    assert bets.review(store, project_of(), say=say, stamp=deadline)
    removing = bets.get(store, bet.id)
    assert removing is not None and removing.stage == "removing"
    removal = work_of(store, removing, "removal")
    assert removal.state == "queued" and removal.sealed, "the go before the trial sealed it"
    assert removal.prompt.startswith(bet.removal["prompt"]), "the work prepared with the case"
    assert "dodaios/trial-week" in removal.prompt and "aaaaaaaaaaaa" in removal.prompt
    assert "count=1" in removal.why and "at_least=2" in removal.why

    removal_run = end_work(
        store, removal, "merged", base_sha="c" * 40, head="d" * 40, branch="dodaios/rm"
    )
    bets.review(store, project_of(), say=say, stamp=deadline + 1)
    removed = bets.get(store, bet.id)
    assert removed is not None and removed.stage == "removed"
    assert removed.result == {
        "code": "unused",
        "count": 1,
        "at_least": 2,
        "days": 7,
        "kind": "uses",
        "removal_run": removal_run.id,
    }
    assert removed.ended_ms == deadline + 1


def test_a_removal_merged_can_be_taken_back(store: FolioStore) -> None:
    bet, _trial = in_trial(store, opened(store))
    deadline = int(bet.data["trial"]["deadline_ms"])
    bets.review(store, project_of(), say=say, stamp=deadline)
    removal = work_of(store, bet, "removal")
    end_work(store, removal, "merged", base_sha="c" * 40, head="d" * 40, branch="dodaios/rm")
    bets.review(store, project_of(), say=say, stamp=deadline + 1)

    restoring = bets.restore(store, bet.id, say=say)
    assert restoring.stage == "restoring"
    work = work_of(store, restoring, "restore")
    assert work.state == "queued" and "git revert" in work.prompt
    assert "dodaios/rm" in work.prompt and "cccccccccccc" in work.prompt

    end_work(store, work, "failed")
    bets.review(store, project_of(), say=say)
    again = bets.get(store, bet.id)
    assert again is not None and again.stage == "removed", "a restore that failed: it stands"
    assert again.result["code"] == "unused"

    retry = work_of(store, bets.restore(store, bet.id, say=say), "restore")
    end_work(store, retry, "merged")
    bets.review(store, project_of(), say=say)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept"
    assert kept.result["code"] == "restored" and kept.result["count"] == 0


def test_a_removal_not_started_yet_is_withdrawn(store: FolioStore) -> None:
    bet, _trial = in_trial(store, opened(store))
    bets.review(store, project_of(), say=say, stamp=int(bet.data["trial"]["deadline_ms"]))
    kept = bets.restore(store, bet.id, say=say)
    assert kept.stage == "kept" and kept.result == {
        "code": "removal_withdrawn",
        "count": 0,
        "at_least": 2,
        "days": 7,
        "kind": "uses",
    }
    assert work_of(store, bet, "removal").state == "superseded"


def removed_needing(
    store: FolioStore, key: str, services: list[str], allows: dict[str, list[str]]
) -> bets.Bet:
    """A bet whose trial needed ``services`` (the person's goes allowed them under the
    charter ``allows``) and ended unused: its removal merged."""
    raw = case(services=services)
    bet = bets.open_case(store, key, raw["title"], raw, in_force=allows)
    bets.go_prototype(store, bet.id, say=say, in_force=allows, services=services)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    bets.go_trial(store, bet.id, say=say, in_force=allows, services=services, stamp=1_000)
    trial = end_work(store, work_of(store, bet, "trial"), "merged", base="main")
    store.save_run(trial)
    bets.review(store, project_of(key), say=say, stamp=1_000)
    landed = bets.get(store, bet.id)
    assert landed is not None
    bets.review(store, project_of(key), say=say, stamp=int(landed.data["trial"]["deadline_ms"]))
    end_work(store, work_of(store, bet, "removal"), "merged", branch="dodaios/rm")
    bets.review(store, project_of(key), say=say)
    gone = bets.get(store, bet.id)
    assert gone is not None and gone.stage == "removed"
    return gone


def test_an_undo_is_barred_by_a_limit_the_charter_gained(store: FolioStore) -> None:
    """The undo of a removal brings the trial's services back: a limit that bars one of them
    now refuses it as it refuses a go, and the bet stays removed. Under a charter that bars
    nothing it needs no new go: the person's goes allowed its services."""
    allows = {"jobs": ["Jobs run in order."]}
    gone = removed_needing(store, PROJECT, ["Redis"], allows)
    barring = {**allows, "limits": ["Never Redis: everything runs on this computer."]}
    with pytest.raises(bets.Barred, match="bet_crosses_limit") as refused:
        bets.restore(store, gone.id, say=say, in_force=barring)
    assert refused.value.barred["line"] == barring["limits"][0]
    held = bets.get(store, gone.id)
    assert held is not None and held.stage == "removed" and "restore" not in held.data
    assert bets.restore(store, gone.id, say=say, in_force=allows).stage == "restoring"


def test_withdrawing_a_removal_is_barred_by_a_limit_the_charter_gained(store: FolioStore) -> None:
    allows = {"jobs": ["Jobs run in order."]}
    raw = case(services=["Redis"])
    bet = bets.open_case(store, PROJECT, raw["title"], raw, in_force=allows)
    bets.go_prototype(store, bet.id, say=say, in_force=allows, services=["Redis"])
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    bets.go_trial(store, bet.id, say=say, in_force=allows, services=["Redis"], stamp=1_000)
    trial = end_work(store, work_of(store, bet, "trial"), "merged", base="main")
    store.save_run(trial)
    bets.review(store, project_of(), say=say, stamp=1_000)
    landed = bets.get(store, bet.id)
    assert landed is not None
    bets.review(store, project_of(), say=say, stamp=int(landed.data["trial"]["deadline_ms"]))
    with pytest.raises(bets.Barred, match="bet_crosses_limit"):
        bets.restore(store, bet.id, say=say, in_force={"not": ["A Redis cache."]})
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "removing"
    assert work_of(store, held, "removal").state == "queued", "the removal goes on"


async def test_an_undo_at_the_window_meets_the_charter_in_force(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    allows = {"jobs": ["Jobs run in order."]}
    confirm_charter(world, key, allows)
    gone = removed_needing(world.store, key, ["Redis"], allows)
    confirm_charter(world, key, {**allows, "limits": ["Never Redis."]})
    client = person_client(world)
    refused = client.post(f"/api/folio/bets/{gone.id}/restore")
    barred = {"service": "Redis", "section": "limits", "line": "Never Redis.", "word": "redis"}
    assert refused.status_code == 409
    assert refused.json() == {"detail": "bet_crosses_limit", "barred": barred}
    held = bets.get(world.store, gone.id)
    assert held is not None and held.stage == "removed"


def test_a_step_whose_work_was_queued_before_is_refused(store: FolioStore) -> None:
    """A piece of work is queued once: a step that finds its proposal there already writes
    nothing and is refused (``bet_work_settled``)."""
    bet = opened(store)
    queued = store.add_proposal(
        Proposal(
            id="",
            project=PROJECT,
            source=bets.SOURCE,
            kind="prototype",
            title="t",
            prompt="p",
            dedupe=f"bet:{bet.id}:prototype:1",
        )
    )
    assert queued is not None
    with pytest.raises(bets.Refused, match="bet_work_settled"):
        bets.go_prototype(store, bet.id, say=say, in_force=None)
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "case" and "prototype" not in held.data


def test_a_removal_running_is_stopped_or_rejected_by_the_person(store: FolioStore) -> None:
    bet, _trial = in_trial(store, opened(store))
    bets.review(store, project_of(), say=say, stamp=int(bet.data["trial"]["deadline_ms"]))
    removal = work_of(store, bet, "removal")
    run = end_work(store, removal, "review")
    with pytest.raises(bets.Refused, match="bet_removal_running"):
        bets.restore(store, bet.id, say=say)
    store.save_run(run, state="closed")
    store.update_proposal(removal.id, state="rejected")
    bets.review(store, project_of(), say=say)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept" and kept.result["code"] == "removal_refused"


def test_a_failed_removal_is_queued_again_then_waits(store: FolioStore) -> None:
    bet, trial = in_trial(store, opened(store))
    store.save_run(trial, branch="dodaios/trial-week")
    bets.review(store, project_of(), say=say, stamp=int(bet.data["trial"]["deadline_ms"]))
    first = work_of(store, bet, "removal")
    end_work(store, first, "failed")
    assert bets.review(store, project_of(), say=say)
    second = work_of(store, bet, "removal")
    assert second.id != first.id and second.state == "queued"
    assert "The trial landed as branch dodaios/trial-week" in second.prompt, "told again"
    assert (bets.get(store, bet.id) or bet).data["removal"]["trial_run"] == trial.id
    end_work(store, second, "failed")
    bets.review(store, project_of(), say=say)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and waiting.stage == "removing"
    assert waiting.data["removal"]["waits"] == "failed"
    assert work_of(store, waiting, "removal").id == second.id, "no third try by itself"
    assert not bets.review(store, project_of(), say=say)


@pytest.mark.parametrize("state", ["failed", "declined", "closed"])
def test_a_trial_that_was_not_built_is_shelved(store: FolioStore, state: str) -> None:
    bet = opened(store)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), state)
    bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "trial_not_built"


# ------------------------------------------------------------------ the charter


def test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses(store: FolioStore) -> None:
    """The charter bars, the person allows (the coordinator's decision, round 4): neither the
    charter's silence nor a line that names the service is a yes; the go is."""
    needs = case(services=["Redis"])
    assert bets.charter_refusal(needs, None) == "bet_needs_charter"
    silent = {"principles": ["Plain files first."], "limits": ["Everything runs here."]}
    assert bets.charter_refusal(needs, silent) == "", "the charter's silence is no bar"
    allows = {"principles": ["The job queue runs on Redis."], "limits": [], "not": []}
    assert bets.charter_refusal(needs, allows) == "", "nor is a line that names it"
    forbids = {"principles": ["The job queue runs on Redis."], "limits": ["No redis server."]}
    assert bets.charter_refusal(needs, forbids) == "bet_crosses_limit"
    assert bets.charter_refusal(needs, {"not": ["A Redis admin tool."]}) == "bet_crosses_limit"
    assert bets.charter_refusal(case(), None) == "", "a case that needs nothing needs no charter"

    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.open_case(store, PROJECT, needs["title"], needs, in_force=forbids)
    bet = bets.open_case(store, PROJECT, needs["title"], needs)
    with pytest.raises(bets.Refused, match="bet_needs_charter"):
        bets.go_prototype(store, bet.id, say=say, in_force=None, services=["Redis"])
    for charter_now in (silent, allows):
        with pytest.raises(bets.Refused, match="bet_services_unseen"):
            bets.go_prototype(store, bet.id, say=say, in_force=charter_now)
    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.go_prototype(store, bet.id, say=say, in_force=forbids, services=["Redis"])
    moved = bets.go_prototype(store, bet.id, say=say, in_force=silent, services=["Redis"])
    assert moved.stage == "prototype" and moved.data["allowed"] == ["Redis"]


# ------------------------------------------------------------------ shares


def candidate(project: str, *, source: str = "scout", dedupe: str = "") -> Candidate:
    proposal = Proposal(
        id=dedupe or source,
        project=project,
        source=source,
        kind="test",
        title=dedupe or source,
        prompt="p",
        dedupe=dedupe or source,
    )
    return Candidate(proposal, project_of(project, mode=3))


def started(store: FolioStore, *, upkeep: int, improvement: int) -> None:
    """Runs Folio started by itself in the window, per share."""
    base = len(store.runs(project=PROJECT, limit=10_000))
    for n in range(upkeep + improvement):
        dedupe = f"investigation:i{base + n}:0" if n < improvement else f"todo:{base + n}"
        proposal = store.add_proposal(
            Proposal(
                id="",
                project=PROJECT,
                source="idea",
                kind="fix",
                title=f"w{base + n}",
                prompt="p",
                dedupe=dedupe,
            )
        )
        assert proposal is not None
        store.open_run(proposal, 3)


def test_the_share_furthest_behind_starts_next(store: FolioStore) -> None:
    upkeep, research = candidate(PROJECT), candidate(PROJECT, dedupe="investigation:a:0")
    now = 10 * DAY
    assert bets.within_shares(store, [upkeep, research], now) == [upkeep], "70 before 20"
    started(store, upkeep=3, improvement=0)
    picked = bets.within_shares(store, [upkeep, research], bets.now_ms())
    assert picked == [research], "after three upkeep starts, improvement is behind its 20"
    started(store, upkeep=0, improvement=1)
    assert bets.within_shares(store, [upkeep, research], bets.now_ms()) == [upkeep]
    assert bets.within_shares(store, [research], bets.now_ms()) == [research], (
        "a share with nothing to start yields its turn"
    )


def test_a_share_of_zero_starts_nothing_and_no_discovery_runs(store: FolioStore) -> None:
    research = candidate(PROJECT, dedupe="investigation:a:0")
    other = candidate("p2", dedupe="investigation:b:0")
    bets.set_shares(store, PROJECT, {"upkeep": 90, "improvement": 0, "bets": 10})
    assert bets.within_shares(store, [research, other], bets.now_ms()) == [other]
    assert bets.may_discover(store, PROJECT)
    bets.set_shares(store, PROJECT, {"upkeep": 100, "improvement": 0, "bets": 0})
    assert not bets.may_discover(store, PROJECT)
    assert bets.may_discover(store, "p2"), "the default gives bets a tenth"


def test_a_discovery_round_counts_against_the_bets_share(store: FolioStore) -> None:
    assert bets.may_discover(store, PROJECT)
    bets.note_discovery(store, PROJECT)
    assert not bets.may_discover(store, PROJECT), "one round, then nine other starts first"
    started(store, upkeep=8, improvement=0)
    assert not bets.may_discover(store, PROJECT), "1 of 9 is more than a tenth: not behind"
    started(store, upkeep=1, improvement=0)
    assert bets.may_discover(store, PROJECT)
    shown = bets.shares_json(store, PROJECT, bets.now_ms())
    assert shown["starts"] == {"upkeep": 9, "improvement": 0, "bets": 1}
    assert shown["total"] == 10 and not shown["too_few"]
    bets.note_discovery(store, PROJECT)
    assert bets.starts(store, PROJECT, bets.now_ms())["bets"] == 2, "every round counts"
    assert bets.starts(store, "p2", bets.now_ms())["bets"] == 0, "per project"
    assert bets.may_discover(store, "p2")


def test_no_discovery_round_is_due_on_a_bets_share_of_zero(store: FolioStore) -> None:
    """The discovery round of #2358 (``opportunities.py``) is not on this branch. Whichever of
    the two lands second wires the round's gate to ``bets.may_discover``: from the moment the
    round is here, this fails until a bets share of zero holds it back."""
    if importlib.util.find_spec("dodaios.folio.opportunities") is None:
        return
    opportunities = importlib.import_module("dodaios.folio.opportunities")
    bets.set_shares(store, PROJECT, {"upkeep": 90, "improvement": 10, "bets": 0})
    assert not opportunities.due(store, PROJECT, bets.now_ms())


def test_a_tie_between_shares_goes_to_upkeep_then_improvement(store: FolioStore) -> None:
    upkeep, research = candidate(PROJECT), candidate(PROJECT, dedupe="investigation:a:0")
    bets.set_shares(store, PROJECT, {"upkeep": 50, "improvement": 50, "bets": 0})
    assert bets.within_shares(store, [research, upkeep], bets.now_ms()) == [upkeep]
    started(store, upkeep=1, improvement=1)
    assert bets.within_shares(store, [research, upkeep], bets.now_ms()) == [upkeep], (
        "1 of 2 each: still a tie"
    )


@pytest.mark.parametrize(
    "raw",
    [
        {"upkeep": 70, "improvement": 20, "bets": 20},
        {"upkeep": 70, "improvement": 30},
        {"upkeep": -10, "improvement": 100, "bets": 10},
        {"upkeep": 70.0, "improvement": 20, "bets": 10},
        [70, 20, 10],
    ],
)
def test_shares_are_whole_and_make_a_hundred(store: FolioStore, raw: Any) -> None:
    with pytest.raises(bets.Refused, match="bet_shares"):
        bets.set_shares(store, PROJECT, raw)
    assert bets.shares(store, PROJECT) == SEVENTY_TWENTY_TEN


def test_too_few_starts_are_said(store: FolioStore) -> None:
    shown = bets.shares_json(store, PROJECT, bets.now_ms())
    assert shown["too_few"] and shown["total"] == 0 and shown["needed"] == 5


# ------------------------------------------------------------------ references


def test_references_are_counted_by_git_beyond_the_landing(tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    assert bets.references(str(work), ["refs/heads/main"], "week_export") == 0
    (work / "calc.py").write_text("def week_export():\n    return 1\n", encoding="utf-8")
    git(work, "commit", "-am", "trial")
    assert bets.references(str(work), ["refs/heads/main"], "week_export") == 1
    (work / "use.py").write_text("from calc import week_export\nweek_export()\n", encoding="utf-8")
    git(work, "add", "use.py")
    git(work, "commit", "-m", "use it")
    assert bets.references(str(work), ["refs/heads/main"], "week_export") == 3
    assert bets.references(str(work), ["refs/heads/nothing"], "week_export") is None, (
        "git cannot say: nothing is concluded"
    )

    store = FolioStore(tmp_path / "folio.db")
    bet = bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(measure={"kind": "references", "name": "week_export", "at_least": 3, "days": 7}),
    )
    bet, trial = in_trial_on(store, bet, work)
    assert bet.data["trial"]["baseline"] == 3
    (work / "more.py").write_text("week_export()\nweek_export()\n", encoding="utf-8")
    git(work, "add", "more.py")
    git(work, "commit", "-m", "use it more")
    # The baseline was the first reading; the next one comes an hour after it.
    first = int(bet.data["reading"]["at_ms"])
    project = project_of(folder=str(work))
    assert not bets.review(store, project, say=say, stamp=first + 60_000), (
        "git is asked at most once an hour"
    )
    bets.review(store, project, say=say, stamp=first + HOUR)
    reading = bets.get(store, bet.id)
    assert reading is not None and reading.data["reading"]["count"] == 2
    (work / "most.py").write_text("week_export()\n", encoding="utf-8")
    git(work, "add", "most.py")
    git(work, "commit", "-m", "and once more")
    bets.review(store, project, say=say, stamp=first + 2 * HOUR)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept" and kept.result["count"] == 3


def in_trial_on(store: FolioStore, bet: bets.Bet, work: Path) -> tuple[bets.Bet, Run]:
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    trial = end_work(store, work_of(store, bet, "trial"), "merged", base="main", host="local")
    bets.review(store, project_of(folder=str(work)), say=say)
    landed = bets.get(store, bet.id)
    assert landed is not None
    return landed, trial


# ------------------------------------------------------------------ end to end


GREET = "def greet(name: str) -> str:\n    return f'hello {name}'\n"
GREET_TEST = "from greet import greet\n\n\ndef test_greet():\n    assert greet('a') == 'hello a'\n"


def writes(files: dict[str, str], summary: str) -> Any:
    def step(thread: FakeThread, sid: str, turn: str) -> None:
        for rel, text in files.items():
            thread.write(sid, rel, text)
        thread.say(sid, turn, f"{summary}\n\nCHECK: python -m pytest -q tests")

    return step


def removes(paths: list[str], summary: str) -> Any:
    def step(thread: FakeThread, sid: str, turn: str) -> None:
        for rel in paths:
            (Path(thread.folders[sid]) / rel).unlink()
        thread.say(sid, turn, f"{summary}\n\nCHECK: python -m pytest -q tests")

    return step


def present(path: object) -> bool:
    return Path(str(path)).exists()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


async def test_a_bet_from_case_to_removal_and_back_on_a_project_without_github(
    world: World, tmp_path: Path
) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    key = world.add(work, threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    await world.folio.set_project(key, mode=3)
    world.store.set_project(key, scouted_ms=10**15)  # the scouts stay out of it
    store, folio = world.store, world.folio

    shown = await bet_steps.write_case(folio, key, case())
    bet_id = shown["id"]
    await world.folio.tick()
    assert store.runs() == [], "a case starts nothing, even in mode 3"

    # The person's go at the case: a prototype on its own branch, reviewed, never merged.
    await bet_steps.decide(folio, bet_id, "prototype")
    world.thread.script = [writes({"greet.py": GREET}, "A first greet; run greet('a').")]
    await world.folio.tick()
    await world.finish_runs()
    (prototype,) = store.runs()
    assert prototype.mode == 1 and prototype.state == "review"
    assert prototype.data["host"] == "local" and world.host.pulls == {}
    assert "never merged" in world.thread.sent[0]
    with pytest.raises(BuildError, match="bet_prototype_never_merges"):
        await world.folio.approve(prototype.id)
    await world.folio.tick()
    assert store.run(prototype.id).state == "review", "mode 3 does not merge a prototype"  # type: ignore[union-attr]
    assert not present(work / "greet.py")
    page = (await bet_steps.read(folio, key))["bets"][0]
    assert page["prototype"]["ready"] and page["prototype"]["branch"] == prototype.data["branch"]

    # The person's go before the trial: the prototype ends, its branch stays.
    await bet_steps.decide(folio, bet_id, "trial")
    closed = store.run(prototype.id)
    assert closed is not None and closed.state == "stopped"
    branch = str(prototype.data["branch"])
    assert git(work, "rev-parse", "--verify", f"refs/heads/{branch}")
    assert not present(prototype.data["worktree"])
    world.thread.script = [
        writes({"greet.py": GREET, "tests/test_greet.py": GREET_TEST}, "Greet behind the switch.")
    ]
    await world.folio.tick()
    await world.finish_runs()
    trial = next(r for r in store.runs() if r.id != prototype.id)
    assert trial.state == "merged" and present(work / "greet.py")
    assert f"Its prototype is on branch {branch}" in world.thread.sent[-1]
    assert "week_export" in world.thread.sent[-1]
    with pytest.raises(BuildError, match="bet_measure_fixed"):
        await bet_steps.change_case(
            folio, bet_id, case(measure={"kind": "uses", "at_least": 1, "days": 7})
        )

    # Used once, not twice, within its days: its prepared removal runs.
    await world.folio.tick()
    landed = bets.get(store, bet_id)
    assert landed is not None and landed.data["trial"]["landed_ms"]
    await bet_steps.use(folio, bet_id)
    project = store.project(key)
    assert project is not None
    deadline = int(landed.data["trial"]["deadline_ms"])
    bets.review(store, project, say=world.deps.say, stamp=deadline)
    world.thread.script = [removes(["greet.py", "tests/test_greet.py"], "Removed greet.")]
    await world.folio.tick()
    await world.finish_runs()
    removal = store.runs()[0]
    assert removal.state == "merged" and not present(work / "greet.py")
    assert "Remove the capability" in world.thread.sent[-1]
    await world.folio.tick()
    removed = bets.get(store, bet_id)
    assert removed is not None and removed.stage == "removed"
    assert {k: removed.result[k] for k in ("code", "count", "at_least", "days")} == {
        "code": "unused",
        "count": 1,
        "at_least": 2,
        "days": 7,
    }

    # The person takes the removal back: its commits are reverted.
    await bet_steps.decide(folio, bet_id, "restore")
    assert "git revert" in work_of(store, removed, "restore").prompt
    world.thread.script = [
        writes({"greet.py": GREET, "tests/test_greet.py": GREET_TEST}, "Reverted the removal.")
    ]
    await world.folio.tick()
    await world.finish_runs()
    await world.folio.tick()
    restored = bets.get(store, bet_id)
    assert restored is not None and restored.stage == "kept"
    assert restored.result["code"] == "restored" and restored.result["count"] == 1
    assert present(work / "greet.py")


# ------------------------------------------------------------------ routes and drafting


async def test_only_the_person_moves_a_bet_and_a_refusal_names_its_reason(
    world: World, tmp_path: Path
) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    key = world.add(work, threads=3)
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # an agent has no browser session
    await world.folio.sync()
    base = f"/api/folio/projects/{key}/bets"

    empty = agent.get(base).json()
    assert empty["bets"] == [] and empty["cases"] == {"waiting": 0, "of": 3}
    assert empty["past_case"] == {"open": 0, "of": 1}
    assert empty["shares"]["shares"] == SEVENTY_TWENTY_TEN and empty["shares"]["too_few"]
    assert agent.get("/api/folio/projects/nope/bets").status_code == 404
    lacking = agent.post(base, json=case(replaces=""))
    assert lacking.status_code == 409 and lacking.json()["detail"] == "bet_case_replaces"
    written = agent.post(base, json=case())
    assert written.status_code == 200 and written.json()["stage"] == "case"
    bet_id = written.json()["id"]

    for step in bets.STEPS:
        assert agent.post(f"/api/folio/bets/{bet_id}/{step}").status_code == 403
    assert agent.put(f"/api/folio/bets/{bet_id}", json=case()).status_code == 403
    assert agent.post(f"/api/folio/bets/{bet_id}/uses").status_code == 403
    split = {"upkeep": 80, "improvement": 20, "bets": 0}
    assert agent.put(f"/api/folio/projects/{key}/shares", json=split).status_code == 403
    assert world.store.proposals(project=key) == [], "an agent's case starts nothing"

    early = person.post(f"/api/folio/bets/{bet_id}/prototype")
    assert early.status_code == 409 and early.json()["detail"] == "bet_first_visit"
    await world.folio.confirm()
    go = person.post(f"/api/folio/bets/{bet_id}/prototype")
    assert go.status_code == 200 and go.json()["stage"] == "prototype"
    fixed = person.post(f"/api/folio/bets/{bet_id}/trial")
    assert fixed.status_code == 409 and fixed.json()["detail"] == "bet_prototype_not_ready"

    wrong = person.put(f"/api/folio/projects/{key}/shares", json={"upkeep": 80})
    assert wrong.status_code == 409 and wrong.json()["detail"] == "bet_shares"
    shares = person.put(f"/api/folio/projects/{key}/shares", json=split)
    assert shares.status_code == 200 and shares.json()["shares"] == split
    assert agent.get(base).json()["past_case"] == {"open": 1, "of": 1}


async def test_a_case_drafted_from_an_opportunity_passes_the_same_checks(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = world.add(sandbox(tmp_path), threads=3)
    await world.folio.sync()
    project = world.store.project(key)
    assert project is not None
    prompts: list[str] = []
    answer: dict[str, Any] = case()

    async def ask(system: str, prompt: str, max_tokens: int) -> str:
        prompts.append(prompt)
        assert max_tokens == 1_600, "a case is drafted in 1,600 tokens at most"
        return json.dumps(answer)

    monkeypatch.setattr(brain, "_override", ask)
    found = {"id": "o1", "title": "Calendar export", "text": "Three issues ask for it."}
    bet = await bets.draft(world.store, project, found, world.deps.config())
    assert (bet.stage, bet.opportunity) == ("case", "o1") and len(prompts) == 1
    assert "Calendar export" in prompts[0]
    assert world.store.proposals(project=key) == [], "a drafted case starts nothing either"
    with pytest.raises(bets.Refused, match="bet_opportunity_taken"):
        await bets.draft(world.store, project, found, world.deps.config())

    answer = case(ends="")
    with pytest.raises(bets.Refused, match="bet_case_ends"):
        await bets.draft(world.store, project, {"id": "o2"}, world.deps.config())
    assert [b.opportunity for b in bets.bets(world.store, key)] == ["o1"]


# ------------------------------------------------------------------ the rules, one by one


@pytest.mark.parametrize(
    ("switch", "taken"),
    [
        ("ab", True),
        ("a", False),
        ("a" + "b" * 62, True),
        ("a" + "b" * 63, False),
        ("1ab", False),
        ("week.export-v2_x", True),
    ],
)
def test_a_switch_is_one_name_of_two_to_sixty_three_characters(
    store: FolioStore, switch: str, taken: bool
) -> None:
    if taken:
        assert opened(store, switch=switch).case["switch"] == switch
    else:
        with pytest.raises(bets.Refused, match="bet_case_switch"):
            opened(store, switch=switch)


def test_each_piece_of_a_bets_work_has_its_kind_level_and_size(store: FolioStore) -> None:
    """A prototype and a trial count at level 3 and are large, a removal and a restore at
    level 2 and are small (``capability.py`` counts each at its level)."""
    bet = removed(store, opened(store))
    bets.restore(store, bet.id, say=say)
    held = bets.get(store, bet.id) or bet
    pieces = {step: work_of(store, held, step) for step in ("prototype", "trial", "removal")}
    pieces["restore"] = work_of(store, held, "restore")
    assert {step: (p.kind, p.level, p.size) for step, p in pieces.items()} == {
        "prototype": ("prototype", 3, "large"),
        "trial": ("feature", 3, "large"),
        "removal": ("chore", 2, "small"),
        "restore": ("chore", 2, "small"),
    }


def stopped_by_person(store: FolioStore, proposal: Proposal) -> Run:
    """What ``builder.hold`` leaves when the person stopped the work's run: the run stopped,
    the work back on the list unsealed, still naming that run."""
    run = store.open_run(proposal, 1)
    store.save_run(run, state="stopped", stage="done", note="stopped")
    store.update_proposal(proposal.id, state="proposed", sealed=False, run=run.id)
    return run


def removing(store: FolioStore, bet: bets.Bet) -> bets.Bet:
    """A bet whose unused trial reached its end: its removal is queued."""
    landed, _trial = in_trial(store, bet)
    bets.review(store, project_of(), say=say, stamp=int(landed.data["trial"]["deadline_ms"]))
    moved = bets.get(store, bet.id)
    assert moved is not None and moved.stage == "removing"
    return moved


def removed(store: FolioStore, bet: bets.Bet) -> bets.Bet:
    gone = removing(store, bet)
    end_work(store, work_of(store, gone, "removal"), "merged", branch="dodaios/rm")
    bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "removed"
    return ended


def test_the_trial_clock_starts_when_its_change_merged_and_runs_its_stated_days(
    store: FolioStore,
) -> None:
    bet = opened(store, measure={"kind": "uses", "at_least": 2, "days": 14})
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say, stamp=1_000)
    work = work_of(store, bet, "trial")
    run = end_work(store, work, "review", base="main")
    bets.review(store, project_of(), say=say, stamp=run.updated_ms + DAY)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and not waiting.data["trial"].get("landed_ms"), (
        "a trial in review has not landed: its days have not begun"
    )

    store.save_run(run, state="merged", stage="done")
    store.update_proposal(work.id, state="merged")
    merged_at = run.updated_ms
    bets.review(store, project_of(), say=say, stamp=merged_at + 3 * DAY)
    trial = (bets.get(store, bet.id) or bet).data["trial"]
    assert trial["landed_ms"] == merged_at, "from the merge, not the go and not the pass"
    assert trial["deadline_ms"] - trial["landed_ms"] == 14 * DAY, "the days the case states"

    bets.review(store, project_of(), say=say, stamp=merged_at + 7 * DAY + 1)
    assert (bets.get(store, bet.id) or bet).stage == "trial", "a week is not its 14 days"
    bets.review(store, project_of(), say=say, stamp=merged_at + 14 * DAY - 1)
    assert (bets.get(store, bet.id) or bet).stage == "trial"
    bets.review(store, project_of(), say=say, stamp=merged_at + 14 * DAY)
    assert (bets.get(store, bet.id) or bet).stage == "removing"


def test_one_bet_at_a_time_counts_a_removal_and_a_restore(store: FolioStore) -> None:
    first, second = opened(store), opened(store, title="A second capability")
    removing(store, first)
    with pytest.raises(bets.Refused, match="bet_one_at_a_time"):
        bets.go_prototype(store, second.id, say=say, in_force=None)

    end_work(store, work_of(store, first, "removal"), "merged", branch="dodaios/rm")
    bets.review(store, project_of(), say=say)
    assert bets.restore(store, first.id, say=say).stage == "restoring"
    with pytest.raises(bets.Refused, match="bet_one_at_a_time"):
        bets.go_prototype(store, second.id, say=say, in_force=None)

    end_work(store, work_of(store, first, "restore"), "failed")
    bets.review(store, project_of(), say=say)
    assert bets.go_prototype(store, second.id, say=say, in_force=None).stage == "prototype"
    with pytest.raises(bets.Refused, match="bet_one_at_a_time"):
        bets.restore(store, first.id, say=say)
    opened(store, title="A third capability")  # a case is not past its case
    assert bets.page(store, PROJECT)["past_case"] == {"open": 1, "of": 1}
    assert bets.page(store, PROJECT)["cases"] == {"waiting": 1, "of": 3}
    assert (bets.get(store, first.id) or first).stage == "removed", "it can be asked again later"


def test_a_removal_merged_before_a_pass_saw_it_is_reverted_when_taken_back(
    store: FolioStore,
) -> None:
    """Approve the removal in mode 1 (merged at once), press Undo before the next pass."""
    bet = removing(store, opened(store))
    end_work(store, work_of(store, bet, "removal"), "merged", branch="dodaios/rm", head="d" * 40)
    taken_back = bets.restore(store, bet.id, say=say)
    assert taken_back.stage == "restoring", "its code is gone: it is reverted, not kept as it is"
    work = work_of(store, taken_back, "restore")
    assert work.state == "queued" and "git revert" in work.prompt and "dodaios/rm" in work.prompt
    assert taken_back.data["removed"]["code"] == "unused"

    end_work(store, work, "merged")
    bets.review(store, project_of(), say=say)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept" and kept.result["code"] == "restored"


@pytest.mark.parametrize("stage", ["case", "prototype", "trial", "kept"])
def test_only_a_removal_can_be_taken_back(store: FolioStore, stage: str) -> None:
    bet = opened(store)
    if stage == "prototype":
        ready_prototype(store, bet)
    elif stage == "trial":
        in_trial(store, bet)
    elif stage == "kept":
        bets.restore(store, removing(store, bet).id, say=say)
    with pytest.raises(bets.Refused, match="bet_not_removed"):
        bets.restore(store, bet.id, say=say)
    assert (bets.get(store, bet.id) or bet).stage == stage


@pytest.mark.parametrize("state", ["failed", "declined", "rejected", "closed", "discarded"])
def test_a_restore_that_did_not_land_leaves_the_bet_removed(store: FolioStore, state: str) -> None:
    bet = removed(store, opened(store))
    work = work_of(store, bets.restore(store, bet.id, say=say), "restore")
    store.update_proposal(work.id, state=state)
    bets.review(store, project_of(), say=say)
    back = bets.get(store, bet.id)
    assert back is not None and back.stage == "removed" and back.result["code"] == "unused"
    assert back.data["restore"]["ended"] == state


def test_a_restore_the_agent_declined_can_be_asked_again(store: FolioStore) -> None:
    bet = removed(store, opened(store))
    work = work_of(store, bets.restore(store, bet.id, say=say), "restore")
    run = end_work(store, work, "declined")
    store.add_lesson(
        PROJECT, "It is back already.", run=run.id, kind="established", finding=work.title
    )
    bets.review(store, project_of(), say=say)
    assert (bets.get(store, bet.id) or bet).stage == "removed"
    again = bets.restore(store, bet.id, say=say)
    assert again.stage == "restoring", "the person asked: an earlier explanation does not stop it"
    assert work_of(store, again, "restore").id != work.id


@pytest.mark.parametrize("state", ["rejected", "closed", "discarded"])
def test_a_removal_turned_down_keeps_the_bet(store: FolioStore, state: str) -> None:
    bet = removing(store, opened(store))
    store.update_proposal(work_of(store, bet, "removal").id, state=state)
    bets.review(store, project_of(), say=say)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept"
    assert kept.result == {
        "code": "removal_refused",
        "count": 0,
        "at_least": 2,
        "days": 7,
        "kind": "uses",
    }


def test_a_trial_the_person_stopped_and_discarded_ends_as_never_built(store: FolioStore) -> None:
    bet, second = opened(store), opened(store, title="A second capability")
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    work = work_of(store, bet, "trial")
    stopped_by_person(store, work)
    assert not bets.review(store, project_of(), say=say), "stopped, it waits for the person"
    assert (bets.get(store, bet.id) or bet).stage == "trial"

    store.update_proposal(work.id, state="discarded")
    assert bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "trial_not_built"
    assert bets.go_prototype(store, second.id, say=say, in_force=None).stage == "prototype"


def test_a_prototype_the_person_stopped_and_discarded_is_shelved(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    work = work_of(store, bet, "prototype")
    stopped_by_person(store, work)
    assert not bets.review(store, project_of(), say=say)
    store.update_proposal(work.id, state="discarded")
    assert bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "prototype_discarded"


def test_a_prototype_being_built_cannot_be_shelved_or_tried(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    work = work_of(store, bet, "prototype")
    run = store.open_run(work, 1)
    store.update_proposal(work.id, state="running", run=run.id)
    with pytest.raises(bets.Refused, match="bet_prototype_running"):
        bets.shelve(store, bet.id, say=say)
    with pytest.raises(bets.Refused, match="bet_prototype_not_ready"):
        bets.go_trial(store, bet.id, say=say)
    assert (bets.get(store, bet.id) or bet).stage == "prototype"


def test_the_person_can_end_a_trial_that_has_not_landed(store: FolioStore) -> None:
    bet = opened(store)
    with pytest.raises(bets.Refused, match="bet_not_a_trial"):
        bets.end_trial(store, bet.id, say=say)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    work = work_of(store, bet, "trial")
    run = store.open_run(work, 1)
    store.update_proposal(work.id, state="running", run=run.id)
    with pytest.raises(bets.Refused, match="bet_trial_running"):
        bets.end_trial(store, bet.id, say=say)
    store.save_run(run, state="review", stage="review")
    store.update_proposal(work.id, state="review")
    with pytest.raises(bets.Refused, match="bet_trial_running"):
        bets.end_trial(store, bet.id, say=say)

    # A usage limit stopped its run: the sealed work went back to the queue.
    store.save_run(run, state="stopped", stage="done")
    store.update_proposal(work.id, state="queued")
    ended = bets.end_trial(store, bet.id, say=say)
    assert ended.stage == "shelved" and ended.result["code"] == "trial_stopped"
    assert work_of(store, bet, "trial").state == "superseded", "it never runs"
    assert [d["step"] for d in ended.data["decisions"]] == ["prototype", "trial", "end"]


def test_the_person_can_end_a_landed_trial_whose_use_cannot_be_read(
    store: FolioStore, tmp_path: Path
) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    bet = bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(measure={"kind": "references", "name": "week_export", "at_least": 3, "days": 7}),
    )
    bet, trial = in_trial_on(store, bet, work)
    git(work, "branch", "-m", "main", "trunk")  # the default branch was renamed
    deadline = int(bet.data["trial"]["deadline_ms"])
    project = project_of(folder=str(work))
    for day in range(30):
        bets.review(store, project, say=say, stamp=deadline + day * DAY)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and waiting.stage == "trial" and waiting.data["unreadable"]

    ended = bets.end_trial(store, bet.id, say=say)
    assert ended.stage == "removing"
    removal = work_of(store, ended, "removal")
    assert removal.state == "queued" and removal.prompt.startswith(bet.removal["prompt"])
    end_work(store, removal, "merged")
    bets.review(store, project, say=say)
    assert (bets.get(store, bet.id) or bet).stage == "removed"


def test_an_unreadable_use_at_the_end_concludes_nothing(store: FolioStore, tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    bet = bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(measure={"kind": "references", "name": "week_export", "at_least": 3, "days": 7}),
    )
    bet, _trial = in_trial_on(store, bet, work)
    deadline = int(bet.data["trial"]["deadline_ms"])
    project = project_of(folder=str(work))
    git(work, "branch", "-m", "main", "trunk")
    assert bets.review(store, project, say=say, stamp=deadline)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and waiting.stage == "trial", "git cannot say: nothing concluded"
    assert bets.to_json(waiting)["reading"]["unreadable"] is True
    assert [p for p in store.proposals(project=PROJECT) if p.kind == "chore"] == []

    git(work, "branch", "-m", "trunk", "main")
    assert not bets.review(store, project, say=say, stamp=deadline + 60_000), (
        "after an unreadable end, git is asked again within the hour at most once"
    )
    bets.review(store, project, say=say, stamp=deadline + HOUR)
    assert (bets.get(store, bet.id) or bet).stage == "removing", "readable again: it is unused"


def test_the_last_day_is_always_read(store: FolioStore, tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    bet = bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(measure={"kind": "references", "name": "week_export", "at_least": 1, "days": 7}),
    )
    bet, _trial = in_trial_on(store, bet, work)
    deadline = int(bet.data["trial"]["deadline_ms"])
    project = project_of(folder=str(work))
    bets.review(store, project, say=say, stamp=deadline - 600_000)
    assert (bets.get(store, bet.id) or bet).data["reading"]["at_ms"] == deadline - 600_000
    (work / "use.py").write_text("week_export()\n", encoding="utf-8")
    git(work, "add", "use.py")
    git(work, "commit", "-m", "use it on the last day")
    bets.review(store, project, say=say, stamp=deadline - 1)
    assert (bets.get(store, bet.id) or bet).stage == "trial", "within the hour, git is not asked"
    bets.review(store, project, say=say, stamp=deadline)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept", (
        "at its end git is asked, whenever it last was"
    )


def test_a_use_is_reported_only_on_a_measure_of_uses(store: FolioStore, tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    bet = bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(measure={"kind": "references", "name": "week_export", "at_least": 3, "days": 7}),
    )
    bet, _trial = in_trial_on(store, bet, work)
    with pytest.raises(bets.Refused, match="bet_no_trial_running"):
        bets.note_use(store, bet.id, stamp=int(bet.data["trial"]["landed_ms"]) + 1)
    assert (bets.get(store, bet.id) or bet).data.get("uses") is None


@pytest.mark.parametrize(
    "measure",
    [
        {"kind": "uses", "at_least": 2, "days": 61},
        {"kind": "uses", "at_least": 1001, "days": 7},
        {"kind": "uses", "at_least": 2, "days": 6},
    ],
)
def test_a_trial_is_one_to_two_months_long_at_most(store: FolioStore, measure: Any) -> None:
    with pytest.raises(bets.Refused, match="bet_measure"):
        opened(store, measure=measure)


@pytest.mark.parametrize(
    "measure",
    [
        {"kind": "uses", "at_least": 1, "days": 7},
        {"kind": "uses", "at_least": 1000, "days": 60},
    ],
)
def test_a_trial_of_a_week_to_two_months_is_taken(store: FolioStore, measure: Any) -> None:
    assert opened(store, measure=measure).measure == {**measure, "name": ""}


def test_every_decision_is_recorded_with_its_time(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None, stamp=10)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    bets.go_trial(store, bet.id, say=say, stamp=20)
    held = bets.get(store, bet.id)
    assert held is not None
    assert held.data["decisions"] == [
        {"step": "prototype", "at_ms": 10},
        {"step": "trial", "at_ms": 20},
    ]


def test_only_a_prototype_is_refused_a_merge(store: FolioStore) -> None:
    """A trial, a removal and a restore merge like any other work of the project's mode."""
    bet = opened(store)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    trial = end_work(store, work_of(store, bet, "trial"), "review", base="main")
    bets.refuse_merge(store, trial)
    store.save_run(trial, state="merged")
    store.update_proposal(trial.proposal, state="merged")
    bets.review(store, project_of(), say=say, stamp=trial.updated_ms)
    deadline = int((bets.get(store, bet.id) or bet).data["trial"]["deadline_ms"])
    bets.review(store, project_of(), say=say, stamp=deadline)
    removal = end_work(store, work_of(store, bet, "removal"), "review")
    bets.refuse_merge(store, removal)
    store.update_proposal(removal.proposal, state="merged")
    bets.review(store, project_of(), say=say)
    restore = end_work(
        store, work_of(store, bets.restore(store, bet.id, say=say), "restore"), "review"
    )
    bets.refuse_merge(store, restore)


# ------------------------------------------------------------------ the charter after the case


def test_the_charter_decides_at_every_step_after_the_case(store: FolioStore) -> None:
    """Every edit and the go before the trial ask the bars again; a service added after the
    go at the case is allowed by the go before the trial or not at all."""
    forbids = {"principles": ["Plain files first."], "limits": ["No redis server, ever."]}
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=forbids)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    with_redis = case(services=["Redis"])
    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force=forbids)
    with pytest.raises(bets.Refused, match="bet_needs_charter"):
        bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force=None)
    assert (bets.get(store, bet.id) or bet).case["services"] == []

    allows = {"principles": ["The job queue runs on Redis."], "limits": []}
    edited = bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force=allows)
    assert edited.case["services"] == ["Redis"] and edited.data["allowed"] == []
    assert [s["allowed"] for s in bets.to_json(edited, allows)["services"]] == [False]
    later = {**allows, "limits": ["No redis server, ever."]}
    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.go_trial(store, bet.id, say=say, in_force=later, services=["Redis"])
    with pytest.raises(bets.Refused, match="bet_needs_charter"):
        bets.go_trial(store, bet.id, say=say, in_force=None, services=["Redis"])
    with pytest.raises(bets.Refused, match="bet_services_unseen"):
        bets.go_trial(store, bet.id, say=say, in_force=allows)  # added after the go: a new go
    assert (bets.get(store, bet.id) or bet).stage == "prototype"
    held, _run = bets.go_trial(store, bet.id, say=say, in_force=allows, services=["Redis"])
    assert held.stage == "trial" and held.data["allowed"] == ["Redis"]


def test_a_case_that_waits_may_wait_for_its_charter(store: FolioStore) -> None:
    needs = case(services=["Redis"])
    bet = bets.open_case(store, PROJECT, needs["title"], needs, in_force={"limits": []})
    edited = case(services=["Redis"], problem="People retype the week.")
    assert bets.edit_case(store, bet.id, edited["title"], edited, in_force=None).stage == "case"
    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.edit_case(store, bet.id, edited["title"], edited, in_force={"not": ["Redis."]})


# ------------------------------------------------------------------ one writer at a time


def test_a_use_reported_while_a_pass_reads_the_bet_is_kept(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    bet, _trial = in_trial(store, opened(store, measure={"kind": "uses", "at_least": 3, "days": 7}))
    landed = int(bet.data["trial"]["landed_ms"])
    bets.note_use(store, bet.id, stamp=landed + 1)
    counted = bets.count

    def meanwhile(held: bets.Bet, project: Any, run: Any) -> int | None:
        bets.note_use(store, bet.id, stamp=landed + 2)  # the person, on another thread
        monkeypatch.setattr(bets, "count", counted)
        return counted(held, project, run)

    monkeypatch.setattr(bets, "count", meanwhile)
    assert not bets.review(store, project_of(), say=say, stamp=landed + 3)
    held = bets.get(store, bet.id)
    assert held is not None and len(held.data["uses"]) == 2, "the pass wrote nothing over it"
    bets.review(store, project_of(), say=say, stamp=landed + 4)
    assert (bets.get(store, bet.id) or bet).data["reading"]["count"] == 2


def test_a_bet_shelved_while_a_pass_reads_it_stays_shelved(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    bet = opened(store)
    ready_prototype(store, bet)
    noted = bets._note_prototype

    def meanwhile(held: bets.Bet, run: Run) -> None:
        monkeypatch.setattr(bets, "_note_prototype", noted)
        bets.shelve(store, bet.id, say=say)  # the person, on another thread
        noted(held, run)

    monkeypatch.setattr(bets, "_note_prototype", meanwhile)
    assert not bets.review(store, project_of(), say=say), "no IntegrityError, nothing written"
    assert (bets.get(store, bet.id) or bet).stage == "shelved"


@pytest.mark.parametrize("step", ["prototype", "removal"])
def test_a_piece_of_work_and_its_bet_are_written_together(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    bet = opened(store)
    if step == "removal":
        bet, _trial = in_trial(store, bet)
    write = bets._write

    def crash(conn: Any, held: bets.Bet, stamp: int) -> None:
        raise OSError("the app stopped here")

    monkeypatch.setattr(bets, "_write", crash)
    with pytest.raises(OSError):
        if step == "prototype":
            bets.go_prototype(store, bet.id, say=say, in_force=None, stamp=5)
        else:
            bets._queue_removal(store, bets.get(store, bet.id) or bet, None, 5, say)
    kinds = [p.kind for p in store.proposals(project=PROJECT, states=("queued",))]
    assert bets.KINDS[step] not in kinds, "no work is left behind without its bet"

    monkeypatch.setattr(bets, "_write", write)
    if step == "prototype":
        assert bets.go_prototype(store, bet.id, say=say, in_force=None).stage == "prototype"
    else:
        deadline = int(bet.data["trial"]["deadline_ms"])
        bets.review(store, project_of(), say=say, stamp=deadline)
        assert (bets.get(store, bet.id) or bet).stage == "removing", "and the next try works"


# ------------------------------------------------------------------ shares, counted


def test_what_the_person_sealed_is_not_counted(store: FolioStore) -> None:
    started(store, upkeep=2, improvement=0)
    sealed = store.add_proposal(
        Proposal(
            id="", project=PROJECT, source="idea", kind="fix", title="s", prompt="p", sealed=True
        )
    )
    assert sealed is not None
    store.open_run(sealed, 3)
    assert bets.starts(store, PROJECT, bets.now_ms())["upkeep"] == 2


def test_the_shares_are_held_over_seven_days(store: FolioStore) -> None:
    started(store, upkeep=2, improvement=1)
    bets.note_discovery(store, PROJECT)
    now = bets.now_ms()
    assert bets.starts(store, PROJECT, now) == {"upkeep": 2, "improvement": 1, "bets": 1}
    later = now + 7 * DAY + 1
    assert bets.starts(store, PROJECT, later) == {"upkeep": 0, "improvement": 0, "bets": 0}
    assert bets.may_discover(store, PROJECT, later), "a round a week ago no longer counts"


async def test_folio_starts_nothing_from_a_share_of_zero(world: World, tmp_path: Path) -> None:
    """Through Folio's own choice of what to start next, not only ``within_shares``."""
    from .test_folio_runs import ready

    key = await ready(world, tmp_path, mode=2)
    chosen = world.folio._next()
    assert chosen is not None and bets.category(chosen.proposal) == "upkeep"
    bets.set_shares(world.store, key, {"upkeep": 0, "improvement": 100, "bets": 0})
    assert world.folio._next() is None, "upkeep has a share of zero"


# ------------------------------------------------------------------ GitHub, and Folio's own buttons


def test_a_github_trial_is_counted_on_the_fetched_default_branch(
    store: FolioStore, tmp_path: Path
) -> None:
    """The trial merged on GitHub and its uses are pushed from elsewhere: this computer's
    copy of the default branch is stale until it is fetched."""
    work = sandbox(tmp_path)
    other = tmp_path / "elsewhere"
    git(tmp_path, "clone", str(tmp_path / "github.com" / "me" / "proj.git"), str(other))
    git(other, "config", "user.name", "Someone")
    git(other, "config", "user.email", "someone@example.com")

    def pushed(name: str, text: str) -> None:
        (other / name).write_text(text, encoding="utf-8")
        git(other, "add", name)
        git(other, "commit", "-m", name)
        git(other, "push", "origin", "main")

    pushed("week.py", "def week_export():\n    return 1\n")  # the trial, merged on GitHub
    bet = bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(measure={"kind": "references", "name": "week_export", "at_least": 2, "days": 7}),
    )
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), "merged", base="main", host="github")
    project = project_of(folder=str(work))
    bets.review(store, project, say=say)
    landed = bets.get(store, bet.id)
    assert landed is not None and landed.data["trial"]["baseline"] == 1, (
        "the trial's own line is in the baseline, not counted as a use"
    )
    first = int(landed.data["reading"]["at_ms"])
    bets.review(store, project, say=say, stamp=first + HOUR)
    assert (bets.get(store, bet.id) or bet).data["reading"]["count"] == 0

    pushed("use.py", "from week import week_export\nweek_export()\n")
    bets.review(store, project, say=say, stamp=first + 2 * HOUR)
    kept = bets.get(store, bet.id)
    assert kept is not None and kept.stage == "kept" and kept.result["count"] == 2


async def confirmed(world: World, tmp_path: Path, *, mode: int) -> str:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    key = world.add(work, threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    await world.folio.set_project(key, mode=mode)
    world.store.set_project(key, scouted_ms=10**15)  # the scouts stay out of it
    return key


async def prototype_in_review(world: World, key: str, title: str = "") -> tuple[str, Run]:
    shown = await bet_steps.write_case(world.folio, key, case(title=title) if title else case())
    await bet_steps.decide(world.folio, shown["id"], "prototype")
    world.thread.script = [writes({"greet.py": GREET}, "A first greet; run greet('a').")]
    await world.folio.tick()
    await world.finish_runs()
    run = next(r for r in world.store.runs() if r.state == "review")
    return shown["id"], run


async def test_a_trial_stopped_and_discarded_at_folios_buttons_frees_the_project(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store, folio = world.store, world.folio
    bet_id, _prototype = await prototype_in_review(world, key)
    await bet_steps.decide(folio, bet_id, "trial")

    def the_person_stops(thread: FakeThread, sid: str, turn: str) -> None:
        building = next(r for r in store.runs() if r.state == "building")
        world.deps.stopping.add(building.id)  # what Folio.stop does while the run works

    world.thread.script = [the_person_stops]
    await folio.tick()
    await world.finish_runs()
    held = bets.get(store, bet_id)
    assert held is not None
    work = work_of(store, held, "trial")
    assert (work.state, work.sealed) == ("proposed", False), "builder.hold put it back"
    await folio.discard(work.id)
    await folio.tick()
    ended = bets.get(store, bet_id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "trial_not_built"
    second = await bet_steps.write_case(folio, key, case(title="Export a month"))
    assert (await bet_steps.decide(folio, second["id"], "prototype"))["stage"] == "prototype"


async def test_a_prototype_kept_for_the_trial_is_never_settled_as_closed(
    world: World, tmp_path: Path
) -> None:
    """A pass that read the run in review before the go settles nothing afterwards."""
    key = await confirmed(world, tmp_path, mode=2)
    bet_id, prototype = await prototype_in_review(world, key)
    stale = world.store.run(prototype.id)
    assert stale is not None
    await bet_steps.decide(world.folio, bet_id, "trial")
    await review.settle(world.deps, stale, "closed")
    held = world.store.run(prototype.id)
    assert held is not None and held.state == "stopped"
    branch = str(prototype.data["branch"])
    assert git(Path(str(prototype.data["folder"])), "branch", "--list", branch), "its branch stays"


async def test_a_prototype_kept_on_github_has_its_pull_request_closed_once_its_run_stopped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its pull request is closed and nothing merged; the run was stopped before, so a pass
    that sees the pull request closed settles nothing (and deletes no branch)."""
    store, host = world.store, world.host
    pull = host.create(
        "me/proj", head="dodaios/proto-week", base="main", title="t", body="b", draft=True
    )
    proposal = store.add_proposal(
        Proposal(
            id="",
            project=PROJECT,
            source=bets.SOURCE,
            kind="prototype",
            title="Prototype: week export",
            prompt="p",
            sealed=True,
        )
    )
    assert proposal is not None
    run = store.open_run(proposal, 1)
    store.save_run(
        run,
        state="review",
        stage="review",
        host="github",
        repo="me/proj",
        branch="dodaios/proto-week",
        pr={"number": pull.number},
    )
    seen: list[str] = []
    closing = host.close

    def close(pull: Any) -> None:
        seen.append((store.run(run.id) or run).state)
        closing(pull)

    monkeypatch.setattr(host, "close", close)
    await bet_steps.close_prototype(world.deps, store.run(run.id))
    assert host.pulls[pull.number].state == "CLOSED"
    assert seen == ["stopped"], "the run is stopped before its pull request is closed"
    assert ("merge", pull.number) not in host.calls
    assert (store.proposal(proposal.id) or proposal).state == "superseded"


async def test_a_trial_is_approved_and_merged_in_mode_one(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=1)
    store, folio = world.store, world.folio
    bet_id, prototype = await prototype_in_review(world, key)
    await bet_steps.decide(folio, bet_id, "trial")
    world.thread.script = [
        writes({"greet.py": GREET, "tests/test_greet.py": GREET_TEST}, "Greet behind the switch.")
    ]
    await folio.tick()
    await world.finish_runs()
    trial = next(r for r in store.runs() if r.id != prototype.id)
    assert trial.state == "review", "mode 1: the person approves it"
    assert await folio.approve(trial.id) == ""
    assert (store.run(trial.id) or trial).state == "merged"
    await folio.tick()
    landed = bets.get(store, bet_id)
    assert landed is not None and landed.data["trial"]["landed_ms"]


async def test_a_prototype_the_person_rejected_is_told_without_its_branch(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store, folio = world.store, world.folio
    bet_id, prototype = await prototype_in_review(world, key)
    await folio.reject(prototype.id)  # "Reject this work? Its branch is deleted."
    await folio.tick()
    ended = bets.get(store, bet_id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "prototype_closed"
    branch = str(prototype.data["branch"])
    assert not git(Path(str(prototype.data["folder"])), "branch", "--list", branch)

    second = await bet_steps.write_case(folio, key, case(title="Export a month"))
    await bet_steps.decide(folio, second["id"], "prototype")
    later = bets.get(store, second["id"])
    assert later is not None
    prompt = work_of(store, later, "prototype").prompt
    assert branch not in prompt and "still exist" not in prompt


# ------------------------------------------------------------------ the case, field by field


@pytest.mark.parametrize(
    "field",
    ["problem", "audience", "why_now", "proof", "ends", "cost", "surface", "replaces"],
)
def test_every_field_of_the_case_is_needed(store: FolioStore, field: str) -> None:
    with pytest.raises(bets.Refused, match=f"^bet_case_{field}$"):
        opened(store, **{field: " "})


@pytest.mark.parametrize(
    ("missing", "code"),
    [
        (("audience", "surface"), "bet_case_audience"),
        (("replaces", "problem"), "bet_case_problem"),
        (("title", "problem"), "bet_case_title"),
        (("switch", "measure"), "bet_case_switch"),
    ],
)
def test_a_refused_case_names_the_first_thing_it_lacks(
    store: FolioStore, missing: tuple[str, ...], code: str
) -> None:
    raw = case(**{name: "" for name in missing})
    with pytest.raises(bets.Refused, match=f"^{code}$"):
        bets.open_case(store, PROJECT, raw["title"], raw)


@pytest.mark.parametrize(
    ("field", "limit"),
    [("title", 120), ("problem", 600), ("replaces", 600), ("services", 80)],
)
def test_a_case_longer_than_one_page_is_refused_never_cut(
    store: FolioStore, field: str, limit: int
) -> None:
    def value(length: int) -> Any:
        text = "x" * (length - 5) + "  word"  # its two spaces count as one: `length` characters
        return [text] if field == "services" else text

    kept = opened(store, **{field: value(limit)})
    stored = kept.title if field == "title" else kept.case[field]
    whole = "x" * (limit - 5) + " word"
    assert stored == ([whole] if field == "services" else whole), "kept whole, never cut"
    with pytest.raises(bets.Refused, match=f"^bet_case_{field}_too_long$"):
        opened(store, **{field: value(limit + 1)})
    assert len(bets.bets(store, PROJECT)) == 1, "nothing of a refused case is stored"


def test_a_case_names_at_most_eight_services_in_a_list(store: FolioStore) -> None:
    eight = [f"service{n}" for n in range(8)]
    assert opened(store, services=eight).case["services"] == eight
    with pytest.raises(bets.Refused, match="^bet_case_services$"):
        opened(store, services=[*eight, "service8"])
    with pytest.raises(bets.Refused, match="^bet_case_services$"):
        opened(store, services="Redis")


@pytest.mark.parametrize(
    ("name", "taken"),
    [("ab", False), ("abc", True), ("n" * 80, True), ("n" * 81, False), ("week\nexport", False)],
)
def test_a_references_measure_names_three_to_eighty_characters_on_one_line(
    store: FolioStore, name: str, taken: bool
) -> None:
    measure = {"kind": "references", "name": name, "at_least": 2, "days": 7}
    if taken:
        assert opened(store, measure=measure).measure["name"] == name
    else:
        with pytest.raises(bets.Refused, match="^bet_measure$"):
            opened(store, measure=measure)


def test_only_cases_count_against_the_three_that_wait(store: FolioStore) -> None:
    first = opened(store, title="In its prototype")
    bets.go_prototype(store, first.id, say=say, in_force=None)
    for n in range(3):
        opened(store, title=f"Waiting {n}")
    with pytest.raises(bets.Refused, match="bet_too_many_cases"):
        opened(store, title="A fourth case")
    assert bets.page(store, PROJECT)["cases"] == {"waiting": 3, "of": 3}


def test_each_decision_belongs_to_its_stage(store: FolioStore) -> None:
    bet = opened(store)
    with pytest.raises(bets.Refused, match="bet_not_a_prototype"):
        bets.go_trial(store, bet.id, say=say)
    with pytest.raises(bets.Refused, match="bet_not_a_prototype"):
        bets.shelve(store, bet.id, say=say)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    with pytest.raises(bets.Refused, match="bet_not_a_case"):
        bets.go_prototype(store, bet.id, say=say, in_force=None)
    with pytest.raises(bets.Refused, match="bet_not_a_case"):
        bets.drop(store, bet.id)
    with pytest.raises(bets.Refused, match="bet_not_a_trial"):
        bets.end_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    bets.go_trial(store, bet.id, say=say)
    with pytest.raises(bets.Refused, match="bet_not_a_prototype"):
        bets.shelve(store, bet.id, say=say)
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "trial"

    dropped = bets.drop(store, opened(store, title="Dropped").id)
    raw = case(title="Dropped")
    with pytest.raises(bets.Refused, match="bet_ended"):
        bets.edit_case(store, dropped.id, raw["title"], raw)


def test_every_decision_of_the_person_is_recorded(store: FolioStore) -> None:
    dropped = bets.drop(store, opened(store, title="Dropped").id, stamp=5)
    assert dropped.data["decisions"] == [{"step": "drop", "at_ms": 5}]
    shelved = opened(store, title="Shelved")
    bets.go_prototype(store, shelved.id, say=say, in_force=None, stamp=6)
    end, _waiting = bets.shelve(store, shelved.id, say=say, stamp=7)
    assert [d["step"] for d in end.data["decisions"]] == ["prototype", "shelve"]

    bet, _trial = in_trial(store, opened(store))
    ended = bets.end_trial(store, bet.id, say=say)
    assert [d["step"] for d in ended.data["decisions"]] == ["prototype", "trial", "end"]
    withdrawn = bets.restore(store, bet.id, say=say)
    assert [d["step"] for d in withdrawn.data["decisions"]][-1] == "restore"

    other = removed(store, opened(store, title="Removed"))
    restoring = bets.restore(store, other.id, say=say)
    assert [d["step"] for d in restoring.data["decisions"]][-1] == "restore"


# ------------------------------------------------------------------ ending a trial


def test_the_person_ending_a_landed_trial_ends_it_on_its_day_with_its_count(
    store: FolioStore,
) -> None:
    bet, _trial = in_trial(store, opened(store, measure={"kind": "uses", "at_least": 2, "days": 7}))
    landed = int(bet.data["trial"]["landed_ms"])
    bets.note_use(store, bet.id, stamp=landed + 1)  # no pass has read it since
    ended = bets.end_trial(store, bet.id, say=say, stamp=landed + HOUR)
    assert ended.stage == "removing"
    removal = work_of(store, ended, "removal")
    assert "removal_why_ended" in removal.why
    assert "day=1" in removal.why and "days=7" in removal.why and "count=1" in removal.why
    end_work(store, removal, "merged")
    bets.review(store, project_of(), say=say, stamp=landed + 2 * HOUR)
    gone = bets.get(store, bet.id)
    assert gone is not None and gone.stage == "removed"
    assert {k: gone.result[k] for k in ("code", "count", "at_least", "days", "day")} == {
        "code": "ended",
        "count": 1,
        "at_least": 2,
        "days": 7,
        "day": 1,
    }, "ended by the person after an hour: not unused, and not in 7 days"


def test_a_trial_ended_on_a_later_day_says_which(store: FolioStore) -> None:
    bet, _trial = in_trial(
        store, opened(store, measure={"kind": "uses", "at_least": 2, "days": 14})
    )
    landed = int(bet.data["trial"]["landed_ms"])
    ended = bets.end_trial(store, bet.id, say=say, stamp=landed + 3 * DAY + 1)
    assert ended.data["measured"]["day"] == 4 and ended.data["measured"]["code"] == "ended"


def test_a_merged_trial_no_pass_has_seen_is_ended_by_its_removal(store: FolioStore) -> None:
    """Approve in mode 1 (merged at once), then End before the next pass."""
    bet = opened(store)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), "merged", base="main")
    ended = bets.end_trial(store, bet.id, say=say)
    assert ended.stage == "removing", "its change is in the product: it is taken out"
    assert work_of(store, ended, "removal").state == "queued"


def test_a_declined_removal_waits_for_the_person(store: FolioStore) -> None:
    bet = removing(store, opened(store))
    first = work_of(store, bet, "removal")
    end_work(store, first, "declined")
    assert bets.review(store, project_of(), say=say)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and waiting.stage == "removing"
    assert waiting.data["removal"]["waits"] == "declined"
    assert work_of(store, waiting, "removal").id == first.id, "not queued again by itself"
    assert not bets.review(store, project_of(), say=say)


# ------------------------------------------------------------------ when git cannot say


def references_case(store: FolioStore, at_least: int = 3) -> bets.Bet:
    return bets.open_case(
        store,
        PROJECT,
        "Week export",
        case(
            measure={"kind": "references", "name": "week_export", "at_least": at_least, "days": 7}
        ),
    )


def test_a_landing_git_cannot_read_concludes_nothing(store: FolioStore, tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    bet = references_case(store)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), "merged", base="main", host="local")
    git(work, "branch", "-m", "main", "trunk")
    project = project_of(folder=str(work))
    bets.review(store, project, say=say, stamp=10 * HOUR)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and not waiting.data["trial"].get("landed_ms"), (
        "no baseline: the trial's own lines would count as uses"
    )
    git(work, "branch", "-m", "trunk", "main")
    bets.review(store, project, say=say, stamp=11 * HOUR)
    landed = bets.get(store, bet.id)
    assert landed is not None and landed.data["trial"]["baseline"] == 0


def test_git_grep_that_fails_concludes_nothing(tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    (work / "calc.py").write_text("def week_export():\n    return 1\n", encoding="utf-8")
    git(work, "add", "calc.py")
    git(work, "commit", "-m", "trial")
    assert bets.references(str(work), ["refs/heads/main"], "week_export") == 1
    tree = git(work, "rev-parse", "HEAD^{tree}").strip()
    loose = work / ".git" / "objects" / tree[:2] / tree[2:]
    loose.chmod(0o644)
    loose.unlink()  # the commit is there, its tree is not: git cannot say
    assert bets.references(str(work), ["refs/heads/main"], "week_export") is None


def test_nothing_matched_is_nothing_matched_beside_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """git grep finds nothing (exit 1) and warns on stderr, as git on Windows does of a
    config file it cannot reach: the count is 0, not "git cannot say"."""
    work = sandbox(tmp_path)
    real = bets.gitcmd.git

    def warned(args: Any, cwd: Any, **kwargs: Any) -> Any:
        done = real(args, cwd, **kwargs)
        if args[0] == "grep":
            warning = "warning: unable to access 'nul/.config/git/attributes': Invalid argument"
            return bets.gitcmd.Result(done.code, done.out, warning)
        return done

    monkeypatch.setattr(bets.gitcmd, "git", warned)
    assert bets.references(str(work), ["refs/heads/main"], "week_export") == 0
    (work / "calc.py").write_text("def week_export():\n    return 1\n", encoding="utf-8")
    git(work, "add", "calc.py")
    git(work, "commit", "-m", "trial")
    assert bets.references(str(work), ["refs/heads/main"], "week_export") == 1


def broken_origin(tmp_path: Path) -> Path:
    """A project on GitHub whose fetch fails, with a stale copy of its default branch."""
    work = sandbox(tmp_path)
    git(work, "fetch", "origin")
    git(work, "remote", "set-url", "origin", str(tmp_path / "no-such-remote.git"))
    return work


def test_a_github_fetch_that_fails_counts_nothing_and_is_asked_once_an_hour(
    store: FolioStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = broken_origin(tmp_path)
    fetches: list[float | None] = []
    real = bets.gitcmd.git

    def spy(args: list[str], folder: str, **kwargs: Any) -> Any:
        if args[:1] == ["fetch"]:
            fetches.append(kwargs.get("timeout"))
        return real(args, folder, **kwargs)

    monkeypatch.setattr(bets.gitcmd, "git", spy)
    bet = references_case(store)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), "merged", base="main", host="github")
    project = project_of(folder=str(work))
    start = 100 * HOUR
    for minute in range(10):
        bets.review(store, project, say=say, stamp=start + minute * 60_000)
    held = bets.get(store, bet.id)
    assert held is not None and not held.data["trial"].get("landed_ms"), (
        "a stale copy of the default branch is never counted on"
    )
    assert fetches == [30.0], "one fetch in ten minutes, given up on after 30 seconds"
    bets.review(store, project, say=say, stamp=start + HOUR - 1)
    assert len(fetches) == 1
    bets.review(store, project, say=say, stamp=start + HOUR)
    assert len(fetches) == 2, "asked again an hour after it was last asked"


# ------------------------------------------------------------------ prototypes


def test_a_prototype_shelved_before_it_ran_never_runs(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    shelved, waiting = bets.shelve(store, bet.id, say=say)
    assert shelved.stage == "shelved" and waiting is None
    work = work_of(store, shelved, "prototype")
    assert work.state == "superseded" and work.note == "bet.shelved_note"


def test_a_later_prototype_hears_only_of_its_own_projects_prototypes(
    store: FolioStore, tmp_path: Path
) -> None:
    for project in (PROJECT, "p2"):
        bet = opened(store, project=project, title=f"Earlier in {project}")
        bets.go_prototype(store, bet.id, say=say, in_force=None)
        end_work(
            store,
            work_of(store, bet, "prototype"),
            "review",
            branch=f"dodaios/{project}",
            summary=f"Exports a week in {project}.",
        )
        bets.review(store, project_of(project), say=say)
        bets.shelve(store, bet.id, say=say)
    later = opened(store, title="Later")
    bets.go_prototype(store, later.id, say=say, in_force=None)
    prompt = work_of(store, later, "prototype").prompt
    assert "Earlier in p1" in prompt and "Earlier in p2" not in prompt


def test_a_branch_known_only_as_fetched_from_github_is_named_too(
    store: FolioStore, tmp_path: Path
) -> None:
    work = sandbox(tmp_path)
    git(work, "update-ref", "refs/remotes/origin/dodaios/pushed", "HEAD")
    bet = opened(store, title="Pushed before")
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/pushed")
    bets.review(store, project_of(), say=say)
    bets.shelve(store, bet.id, say=say)
    later = opened(store, title="Later")
    bets.go_prototype(store, later.id, say=say, in_force=None, folder=str(work))
    assert "its branch dodaios/pushed is still there" in work_of(store, later, "prototype").prompt


def test_git_is_asked_about_earlier_branches_without_the_store_lock(
    store: FolioStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    work = sandbox(tmp_path)
    git(work, "branch", "dodaios/earlier")
    bet = opened(store, title="Earlier")
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/earlier")
    bets.review(store, project_of(), say=say)
    bets.shelve(store, bet.id, say=say)
    _conn, lock = store.database()
    free: list[bool] = []
    real = bets._branch_there

    def another_store_call() -> None:
        taken = lock.acquire(timeout=2)
        if taken:
            lock.release()
        free.append(taken)

    def asked(folder: str, branch: str) -> bool:
        other = threading.Thread(target=another_store_call)
        other.start()
        other.join()
        return real(folder, branch)

    monkeypatch.setattr(bets, "_branch_there", asked)
    later = opened(store, title="Later")
    bets.go_prototype(store, later.id, say=say, in_force=None, folder=str(work))
    assert free == [True], "every other store call may go on while git runs"
    assert "its branch dodaios/earlier is still there" in work_of(store, later, "prototype").prompt


def test_only_a_bets_prototype_runs_in_mode_one_and_is_refused_a_merge(store: FolioStore) -> None:
    plain = store.add_proposal(
        Proposal(id="", project=PROJECT, source="idea", kind="prototype", title="t", prompt="p")
    )
    assert plain is not None
    assert bets.run_project(plain, project_of(mode=3)).mode == 3
    run = end_work(store, plain, "review", mode=3)
    bets.refuse_merge(store, run)


def test_a_prototype_merged_anyway_is_no_prototype_to_try(
    store: FolioStore, tmp_path: Path
) -> None:
    """Merged on github.com (or by git outside Folio): its change is in the product without a
    switch. Folio never takes it as a prototype ready for its trial: the bet ends
    ``prototype_merged`` and frees the project; the person takes the change back."""
    bet, second = opened(store), opened(store, title="A second capability")
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    bets.review(store, project_of(), say=say)
    store.save_run(run, state="merged", stage="done")  # a pass settled the merge on GitHub
    store.update_proposal(run.proposal, state="merged")
    with pytest.raises(bets.Refused, match="bet_prototype_merged"):
        bets.go_trial(store, bet.id, say=say)
    assert bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result == {"code": "prototype_merged", "branch": "dodaios/p", "established": ""}
    assert ended.trial_ms == 0 and "trial" not in ended.data
    assert bets.go_prototype(store, second.id, say=say, in_force=None).stage == "prototype"
    prompt = work_of(store, second, "prototype").prompt
    assert "(it was merged: its change is on the default branch)" in prompt


def test_a_prototype_merged_before_any_pass_saw_it_keeps_its_branch_and_what_it_found(
    store: FolioStore,
) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    proposal = work_of(store, bet, "prototype")
    end_work(store, proposal, "merged", branch="dodaios/p", summary="Exports  one week.")
    assert bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.result == {
        "code": "prototype_merged",
        "branch": "dodaios/p",
        "established": "Exports one week.",
    }


#: Every code an ended bet can carry (docs/folio.md, "The codes").
END_CODES = (
    "dropped",
    "unreadable",
    "shelved",
    "prototype_failed",
    "prototype_declined",
    "prototype_closed",
    "prototype_discarded",
    "prototype_merged",
    "trial_stopped",
    "trial_not_built",
    "used",
    "unused",
    "ended",
    "removal_withdrawn",
    "removal_refused",
    "restored",
)


@pytest.mark.parametrize("stage", ["kept", "removed", "dropped", "shelved"])
def test_folio_db_lets_only_a_shelved_prototype_say_afterwards_it_was_merged(
    store: FolioStore, stage: str
) -> None:
    """The one change ``folio.db`` lets an ended bet make is a shelved prototype's
    ``shelved`` becoming ``prototype_merged``: from no other end and no other code."""
    title, sound, measure = bets.check_case(case()["title"], case())
    conn, _lock = store.database()
    merged = json.dumps({"code": "prototype_merged", "branch": "", "established": ""})
    for code in END_CODES:
        bet = bets.Bet(
            id=bets.new_id(),
            project=PROJECT,
            title=title,
            case=sound,
            measure=measure,
            stage=stage,
            removal={"prompt": "Remove it."},
            result={"code": code},
            created_ms=1,
            updated_ms=1,
        )
        bets._insert(store, bet)
        update = ("UPDATE bets SET result = ? WHERE id = ?", (merged, bet.id))
        if (stage, code) == ("shelved", "shelved"):
            conn.execute(*update)
        else:
            with pytest.raises(sqlite3.IntegrityError, match="stays as it ended"):
                conn.execute(*update)
    conn.commit()


def test_a_merged_prototype_the_person_shelves_ends_as_merged(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    end_work(store, work_of(store, bet, "prototype"), "merged", branch="dodaios/p")
    shelved, waiting = bets.shelve(store, bet.id, say=say)
    assert waiting is None, "nothing to close: it is merged"
    assert shelved.result["code"] == "prototype_merged"


def test_a_prototypes_pull_request_is_known_wherever_its_merge_is_asked(store: FolioStore) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    prototype = work_of(store, bet, "prototype")
    end_work(store, prototype, "review", repo="Me/Proj", pr={"number": 240})
    assert bet_pulls.prototype_pull(store, "me/proj", 240)
    assert not bet_pulls.prototype_pull(store, "me/proj", 241)
    assert not bet_pulls.prototype_pull(store, "me/other", 240)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), "review", repo="me/proj", pr={"number": 250})
    assert not bet_pulls.prototype_pull(store, "me/proj", 250), "a trial merges like any other work"
    assert bet_pulls.prototype_pull(store, "me/proj", 240), "its prototype is still never merged"
    assert bet_pulls.prototype_pull(store, "ME/proj", 240), "its repository named in any case"
    idea = store.add_proposal(
        Proposal(
            id="", project=PROJECT, source="person", kind="prototype", title="An idea", prompt="p"
        )
    )
    assert idea is not None
    end_work(store, idea, "review", repo="me/proj", pr={"number": 300}, branch="dodaios/idea")
    assert not bet_pulls.prototype_pull(store, "me/proj", 300, "dodaios/idea"), "a bet's only"


# ------------------------------------------------------------------ the charter, word by word


@pytest.mark.parametrize(
    "line",
    [
        "Everything runs on this computer: never Redis or any other server.",
        "We don't run Redis.",
        "Runs without Redis.",
        "Niemals Redis oder einen anderen Server.",  # i18n-allow: a German charter line under test
        "Nunca Redis ni otro servidor.",  # i18n-allow: a Spanish charter line under test
        "Não usar Redis.",  # i18n-allow: a Portuguese charter line under test
        "不使用Redis。",
    ],
)
def test_a_line_that_rules_a_service_out_is_no_yes(store: FolioStore, line: str) -> None:
    """A no outside the limits and the "not" list is no yes and is not guessed into a bar,
    beside a plain line or not: only the person's go allows the service. Only a limit or a
    "not" line bars it, and it wins over the go (the coordinator's decision, round 4)."""
    needs = case(services=["Redis"])
    assert bets.charter_refusal(needs, {"principles": [line]}) == ""
    beside = {"principles": ["Redis keeps the job queue.", line]}
    assert bets.charter_refusal(needs, beside) == "", "a plain line beside"
    assert bets.charter_refusal(needs, {**beside, "limits": [line]}) == "bet_crosses_limit"
    bet = bets.open_case(store, PROJECT, needs["title"], needs, in_force=beside)
    with pytest.raises(bets.Refused, match="bet_services_unseen"):
        bets.go_prototype(store, bet.id, say=say, in_force=beside)


def test_a_line_names_a_service_as_a_word(store: FolioStore) -> None:
    needs = case(services=["Redis"])
    assert bets.charter_refusal(needs, {"limits": ["No redistribution of the builds."]}) == ""
    assert bets.charter_refusal(needs, {"limits": ["No REDIS server."]}) == "bet_crosses_limit"
    assert bets.charter_refusal(needs, {"not": ["队列存放在Redis中。"]}) == "bet_crosses_limit"
    bet = bets.open_case(store, PROJECT, needs["title"], needs)
    charter_now = {"principles": ["Redistribution of the builds is fine.", "队列存放在Redis中。"]}
    (shown,) = bets.to_json(bet, charter_now)["services"]
    assert [line["text"] for line in shown["lines"]] == ["队列存放在Redis中。"]


def test_every_service_needs_the_persons_go_and_any_bar_refuses(store: FolioStore) -> None:
    needs = case(services=["Redis", "Postgres"])
    both = {"principles": ["Redis keeps the queue.", "Postgres holds the notes."]}
    assert bets.charter_refusal(needs, both) == ""
    assert bets.charter_refusal(needs, {**both, "limits": ["No Postgres anywhere."]}) == (
        "bet_crosses_limit"
    )
    bet = bets.open_case(store, PROJECT, needs["title"], needs)
    for shown in (["Redis"], ["Postgres"], ["Postgres", "Redis"], ["Redis", "Postgres", "S3"]):
        with pytest.raises(bets.Refused, match="bet_services_unseen"):
            bets.go_prototype(store, bet.id, say=say, in_force=both, services=shown)
    moved = bets.go_prototype(store, bet.id, say=say, in_force=both, services=["Redis", "Postgres"])
    assert moved.data["allowed"] == ["Redis", "Postgres"]


# ------------------------------------------------------------------ shares, by their numbers


def test_the_split_is_seventy_twenty_ten_until_the_person_sets_one(store: FolioStore) -> None:
    assert bets.shares(store, PROJECT) == SEVENTY_TWENTY_TEN
    assert bets.shares_json(store, PROJECT, bets.now_ms())["shares"] == SEVENTY_TWENTY_TEN


def test_a_start_counts_for_seven_days(store: FolioStore) -> None:
    started(store, upkeep=1, improvement=0)
    now = bets.now_ms()
    assert bets.starts(store, PROJECT, now + 6 * DAY)["upkeep"] == 1
    assert bets.starts(store, PROJECT, now + 7 * DAY + 1)["upkeep"] == 0


def test_below_five_starts_the_shares_cannot_be_judged(store: FolioStore) -> None:
    started(store, upkeep=4, improvement=0)
    shown = bets.shares_json(store, PROJECT, bets.now_ms())
    assert (shown["total"], shown["too_few"], shown["needed"], shown["days"]) == (4, True, 5, 7)
    started(store, upkeep=1, improvement=0)
    assert not bets.shares_json(store, PROJECT, bets.now_ms())["too_few"]


def test_only_a_projects_own_starts_count_for_its_shares(store: FolioStore) -> None:
    other = store.add_proposal(
        Proposal(id="", project="p2", source="idea", kind="fix", title="t", prompt="p")
    )
    assert other is not None
    store.open_run(other, 3)
    assert bets.starts(store, PROJECT, bets.now_ms())["upkeep"] == 0
    assert bets.starts(store, "p2", bets.now_ms())["upkeep"] == 1


def test_the_page_says_whether_a_discovery_round_may_run(store: FolioStore) -> None:
    assert bets.shares_json(store, PROJECT, bets.now_ms())["discovery"] is True
    bets.set_shares(store, PROJECT, {"upkeep": 80, "improvement": 20, "bets": 0})
    assert bets.shares_json(store, PROJECT, bets.now_ms())["discovery"] is False


def test_a_reading_is_x_of_n(store: FolioStore) -> None:
    bet, _trial = in_trial(store, opened(store, measure={"kind": "uses", "at_least": 4, "days": 7}))
    landed = int(bet.data["trial"]["landed_ms"])
    bets.note_use(store, bet.id, stamp=landed + 1)
    bets.review(store, project_of(), say=say, stamp=landed + 2)
    shown = bets.to_json(bets.get(store, bet.id) or bet)["reading"]
    assert (shown["count"], shown["of"]) == (1, 4)


# ------------------------------------------------------------------ the pass goes on


@pytest.mark.parametrize("refusal", ["integrity", "refused"])
def test_a_bet_that_cannot_be_written_waits_and_the_others_go_on(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    first = opened(store, title="Refused")
    bets.go_prototype(store, first.id, say=say, in_force=None)
    end_work(store, work_of(store, first, "prototype"), "failed", branch="dodaios/a")
    second = opened(store, project=PROJECT, title="Goes on")
    conn, _lock = store.database()
    conn.execute(
        "UPDATE bets SET stage = 'prototype', data = ? WHERE id = ?",
        (json.dumps({"prototype": {"proposal": "none"}}), second.id),
    )
    conn.commit()
    advance = bets._advance

    def refuse(store_: FolioStore, held: bets.Bet, *rest: Any) -> bool:
        if held.id != second.id:
            return advance(store_, held, *rest)
        if refusal == "integrity":
            raise sqlite3.IntegrityError("a bet that ended stays as it ended")
        raise bets.Refused("bet_work_settled")

    monkeypatch.setattr(bets, "_advance", refuse)
    assert bets.review(store, project_of(), say=say), "the other bet still moved"
    assert (bets.get(store, first.id) or first).stage == "shelved"


def test_a_bets_table_from_before_its_version_column_is_brought_up_to_date(
    tmp_path: Path,
) -> None:
    """A ``folio.db`` an earlier head of this branch made (the Dev instance's data): no
    ``version`` column. ``CREATE TABLE IF NOT EXISTS`` keeps it as it was."""
    path = tmp_path / "folio.db"
    old = FolioStore(path)
    conn, _lock = old.database()
    conn.executescript(
        """CREATE TABLE bets (
            id TEXT PRIMARY KEY, project TEXT NOT NULL, opportunity TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL, case_json TEXT NOT NULL, measure TEXT NOT NULL,
            new_place INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT 'case',
            removal TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}',
            result TEXT NOT NULL DEFAULT '{}', created_ms INTEGER NOT NULL,
            updated_ms INTEGER NOT NULL, trial_ms INTEGER NOT NULL DEFAULT 0,
            ended_ms INTEGER NOT NULL DEFAULT 0);
        INSERT INTO bets (id, project, title, case_json, measure, removal, created_ms,
            updated_ms) VALUES ('old', 'p1', 'Old', '{}', '{}', '{}', 1, 1);"""
    )
    conn.commit()
    store = FolioStore(path)  # the app restarts on this head
    assert [b.id for b in bets.bets(store, PROJECT)] == ["old"]
    assert not bets.review(store, project_of(), say=say)
    bet = opened(store)
    assert bets.go_prototype(store, bet.id, say=say, in_force=None).version == 1
    assert bets.drop(store, "old").stage == "dropped"


def test_a_damaged_bets_table_never_stops_the_pass(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "folio.db")
    conn, _lock = store.database()
    conn.execute("CREATE TABLE bets (id TEXT PRIMARY KEY)")
    conn.commit()
    assert not bets.review(store, project_of(), say=say), "logged, and the rest goes on"


# ------------------------------------------------------------------ the routes and the window


def person_client(world: World) -> TestClient:
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    return TestClient(app)


def confirm_charter(world: World, key: str, sections: dict[str, list[str]]) -> None:
    path = world.store.path
    seen = charter.page(charter.load(path, key))["stamp"]
    lines = {name: [{"id": "", "text": text} for text in held] for name, held in sections.items()}
    edited = charter.page(charter.edit(path, key, lines, seen))
    charter.confirm(path, key, edited["stamp"])


async def test_a_case_at_the_window_says_yes_or_no_and_stays_within_its_page(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    client = person_client(world)
    base = f"/api/folio/projects/{key}/bets"
    unsaid = {k: v for k, v in case().items() if k != "new_place"}
    lacking = client.post(base, json=unsaid)
    assert lacking.status_code == 409 and lacking.json()["detail"] == "bet_case_new_place"
    long = client.post(base, json=case(problem="p" * 601))
    assert long.status_code == 409 and long.json()["detail"] == "bet_case_problem_too_long"
    assert client.post(base, json=case(problem="p" * 4001)).status_code == 422
    assert client.post(f"/api/folio/projects/{key}/bets", json=case()).status_code == 200
    assert client.get("/api/folio/projects/nope/bets").status_code == 404
    assert client.post("/api/folio/bets/nope/prototype").json()["detail"] == "bet_unknown"


async def test_a_case_written_or_edited_at_the_window_meets_the_projects_charter(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    confirm_charter(world, key, {"principles": ["Plain files first."], "limits": ["No Redis."]})
    client = person_client(world)
    with_redis = case(services=["Redis"])
    refused = client.post(f"/api/folio/projects/{key}/bets", json=with_redis)
    assert refused.status_code == 409 and refused.json()["detail"] == "bet_crosses_limit"
    plain = client.post(f"/api/folio/projects/{key}/bets", json=case()).json()
    assert client.post(f"/api/folio/bets/{plain['id']}/prototype").status_code == 200
    edited = client.put(f"/api/folio/bets/{plain['id']}", json=with_redis)
    assert edited.status_code == 409 and edited.json()["detail"] == "bet_crosses_limit"


async def test_the_go_allows_exactly_the_services_the_page_showed_beside_it(
    world: World, tmp_path: Path
) -> None:
    """The page shows each service a case needs with the charter's lines that name it, or
    none (named nowhere); the person's go names exactly those, in order, or it answers 409
    ``bet_services_unseen`` and the page asks again; what the go allowed is kept."""
    key = await confirmed(world, tmp_path, mode=2)
    plain = "The job queue runs on Redis."
    confirm_charter(world, key, {"principles": [plain], "limits": ["No Postgres."]})
    client = person_client(world)
    base = f"/api/folio/projects/{key}/bets"
    made = client.post(base, json=case(services=["Redis", "S3"])).json()
    page = client.get(base).json()
    assert page["charter"] is True
    assert page["bets"][0]["services"] == [
        {
            "name": "Redis",
            "lines": [{"section": "principles", "text": plain}],
            "bars": False,
            "allowed": False,
        },
        {"name": "S3", "lines": [], "bars": False, "allowed": False},
    ]
    go = f"/api/folio/bets/{made['id']}/prototype"
    for body in ({}, {"services": ["Redis"]}, {"services": ["S3", "Redis"]}):
        refused = client.post(go, json=body)
        assert refused.status_code == 409 and refused.json()["detail"] == "bet_services_unseen"
    assert client.post(go).json()["detail"] == "bet_services_unseen", "a go with no body"
    barred = client.put(f"/api/folio/bets/{made['id']}", json=case(services=["Postgres"]))
    assert barred.status_code == 409 and barred.json()["detail"] == "bet_crosses_limit"
    assert client.put(f"/api/folio/bets/{made['id']}", json=case(services=["Redis"])).is_success
    stale = client.post(go, json={"services": ["Redis", "S3"]})  # as shown before the edit
    assert stale.status_code == 409 and stale.json()["detail"] == "bet_services_unseen"
    moved = client.post(go, json={"services": ["Redis"]})
    assert moved.status_code == 200 and moved.json()["stage"] == "prototype"
    assert moved.json()["services"][0]["allowed"] is True
    held = bets.get(world.store, made["id"])
    assert held is not None and held.data["allowed"] == ["Redis"]


async def test_the_page_shows_a_bar_the_charter_gained_after_the_case(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    client = person_client(world)
    base = f"/api/folio/projects/{key}/bets"
    assert client.get(base).json()["charter"] is False
    made = client.post(base, json=case(services=["S3"])).json()
    refused = client.post(f"/api/folio/bets/{made['id']}/prototype", json={"services": ["S3"]})
    assert refused.status_code == 409 and refused.json()["detail"] == "bet_needs_charter"
    confirm_charter(world, key, {"not": ["An S3 bucket."]})
    (shown,) = client.get(base).json()["bets"][0]["services"]
    assert shown == {
        "name": "S3",
        "lines": [{"section": "not", "text": "An S3 bucket.", "word": "s3"}],
        "bars": True,
        "allowed": False,
    }
    barred = client.post(f"/api/folio/bets/{made['id']}/prototype", json={"services": ["S3"]})
    assert barred.status_code == 409 and barred.json()["detail"] == "bet_crosses_limit"
    assert barred.json()["barred"] == {
        "service": "S3",
        "section": "not",
        "line": "An S3 bucket.",
        "word": "s3",
    }


@pytest.mark.parametrize("mode", [2, 3])
async def test_no_mode_skips_the_persons_go(world: World, tmp_path: Path, mode: int) -> None:
    """Autonomous modes included: a case whose charter names its service plainly waits for
    the person's go, pass after pass, and a go that does not name its services is refused
    in every mode."""
    key = await confirmed(world, tmp_path, mode=mode)
    confirm_charter(world, key, {"principles": ["The job queue runs on Redis."]})
    shown = await bet_steps.write_case(world.folio, key, case(services=["Redis"]))
    for _ in range(3):
        await world.folio.tick()
    held = bets.get(world.store, shown["id"])
    assert held is not None and held.stage == "case" and world.store.runs() == []
    with pytest.raises(bets.Refused, match="bet_services_unseen"):
        await bet_steps.decide(world.folio, shown["id"], "prototype")
    moved = await bet_steps.decide(world.folio, shown["id"], "prototype", ["Redis"])
    assert moved["stage"] == "prototype"


def test_a_bet_stored_before_a_go_named_its_services_reads_and_needs_its_go(
    store: FolioStore,
) -> None:
    """A bet an earlier version wrote has no ``allowed`` list: it reads whole, its services
    show as not allowed, and its next go, at the case or before the trial, needs them."""
    needs = case(services=["Redis"])
    waiting = bets.open_case(store, PROJECT, needs["title"], needs)
    earlier = bets.open_case(store, "p2", needs["title"], needs)
    bets.go_prototype(store, earlier.id, say=say, in_force={"limits": []}, services=["Redis"])
    end_work(store, work_of(store, earlier, "prototype"), "review", branch="dodaios/p")
    conn, _lock = store.database()
    conn.execute("UPDATE bets SET data = json_remove(data, '$.allowed')")
    conn.commit()
    charter_now = {"principles": ["The job queue runs on Redis."]}
    for bet in (waiting, earlier):
        held = bets.get(store, bet.id)
        assert held is not None and held.unreadable == () and "allowed" not in held.data
        assert [s["allowed"] for s in bets.to_json(held, charter_now)["services"]] == [False]
    with pytest.raises(bets.Refused, match="bet_services_unseen"):
        bets.go_prototype(store, waiting.id, say=say, in_force=charter_now)
    with pytest.raises(bets.Refused, match="bet_services_unseen"):
        bets.go_trial(store, earlier.id, say=say, in_force=charter_now)
    assert bets.go_trial(store, earlier.id, say=say, in_force=charter_now, services=["Redis"])


async def test_no_prototype_is_built_on_a_project_folio_cannot_read(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    shown = await bet_steps.write_case(world.folio, key, case())
    conn, _lock = world.store.database()
    conn.execute("UPDATE projects SET blocked = 'no revision' WHERE key = ?", (key,))
    conn.commit()
    with pytest.raises(bets.Refused, match="bet_no_revision"):
        await bet_steps.decide(world.folio, shown["id"], "prototype")
    assert world.store.proposals(project=key) == []


async def test_shelving_at_the_window_ends_the_prototypes_run(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    shown = await bet_steps.write_case(world.folio, key, case())
    held = bets.go_prototype(store, shown["id"], say=say, in_force=None)
    run = end_work(store, work_of(store, held, "prototype"), "review", branch="dodaios/p")
    ended = await bet_steps.decide(world.folio, shown["id"], "shelve")
    assert ended["stage"] == "shelved"
    stopped = store.run(run.id)
    assert stopped is not None and stopped.state == "stopped"
    assert (store.proposal(run.proposal) or work_of(store, held, "prototype")).state == "superseded"
    told = [entry["text"] for entry in store.journal(run.id)]
    assert any("stays on branch dodaios/p" in text for text in told), "its history says so"


async def test_the_window_tells_a_later_prototype_of_a_branch_git_still_finds(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    project = store.project(key)
    assert project is not None
    git(Path(project.folder), "branch", "dodaios/earlier")
    earlier = await bet_steps.write_case(world.folio, key, case(title="Earlier"))
    held = bets.go_prototype(store, earlier["id"], say=say, in_force=None)
    end_work(store, work_of(store, held, "prototype"), "review", branch="dodaios/earlier")
    await bet_steps.decide(world.folio, earlier["id"], "shelve")
    later = await bet_steps.write_case(world.folio, key, case(title="Later"))
    moved = await bet_steps.decide(world.folio, later["id"], "prototype")
    prompt = work_of(store, bets.get(store, moved["id"]) or held, "prototype").prompt
    assert "Earlier (its branch dodaios/earlier is still there)" in prompt


async def test_the_bets_routes_never_touch_folio_db_on_the_event_loop(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every bets route of the router and every step, through the routes: whatever reads
    or writes ``folio.db`` (a step, its look, the close of a prototype, a re-read after it)
    does so off the event loop. The routes come from the router, so a new one is driven
    here or fails this test."""
    import asyncio

    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    client = person_client(world)
    first = bets.open_case(store, key, "First", case(title="First"))
    dropped = bets.open_case(store, key, "Dropped", case(title="Dropped"))
    bets.go_prototype(store, first.id, say=say, in_force=None)
    pull = world.host.create(
        "me/proj", head="dodaios/p", base="main", title="t", body="b", draft=False
    )
    world.host.set(pull.number, queued=True)  # its close takes it out of the queue first
    end_work(
        store,
        work_of(store, first, "prototype"),
        "review",
        host="github",
        repo="me/proj",
        branch="dodaios/p",
        pr={"number": pull.number},
    )
    on_loop: list[str] = []
    spying = [False]
    for name in (
        "project",
        "proposal",
        "proposals",
        "run",
        "runs",
        "meta",
        "set_meta",
        "database",
        "save_run",
        "save_run_in",
        "update_proposal",
        "write",
    ):
        real = getattr(store, name)

        def spy(*args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            try:
                asyncio.get_running_loop()
            except RuntimeError:  # a worker thread: no event loop runs here
                pass
            else:
                if spying[0]:
                    on_loop.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(store, name, spy)
    hit: set[tuple[str, str]] = set()
    steps: set[str] = set()

    def call(method: str, path: str, route: str, **body: Any) -> Any:
        spying[0] = True
        try:
            answer = client.request(method, path, **body)
        finally:
            spying[0] = False
        assert answer.status_code in (200, 409), (path, answer.text)
        hit.add((method, route))
        if route == "/api/folio/bets/{bet_id}/{step}":
            steps.add(path.rsplit("/", 1)[1])
        return answer.json()

    projects, one = "/api/folio/projects/{key}", "/api/folio/bets/{bet_id}"
    call("GET", f"/api/folio/projects/{key}/bets", projects + "/bets")
    third = call("POST", f"/api/folio/projects/{key}/bets", projects + "/bets", json=case())
    split = {"upkeep": 60, "improvement": 30, "bets": 10}
    call("PUT", f"/api/folio/projects/{key}/shares", projects + "/shares", json=split)
    call("PUT", f"/api/folio/bets/{third['id']}", one, json=case(title="Third, reworded"))
    for bet_id, step in ((first.id, "trial"), (first.id, "end"), (first.id, "restore")):
        call("POST", f"/api/folio/bets/{bet_id}/{step}", one + "/{step}")
    call("POST", f"/api/folio/bets/{first.id}/uses", one + "/uses")
    call("POST", f"/api/folio/bets/{dropped.id}/drop", one + "/{step}")
    call("POST", f"/api/folio/bets/{third['id']}/prototype", one + "/{step}")
    end_work(store, work_of(store, bets.get(store, third["id"]) or first, "prototype"), "review")
    shelved = call("POST", f"/api/folio/bets/{third['id']}/shelve", one + "/{step}")
    assert shelved["stage"] == "shelved"
    assert on_loop == [], "every read and write of folio.db runs off the event loop"
    assert (
        world.host.pulls[pull.number].state == "CLOSED" and not world.host.pulls[pull.number].queued
    )
    routes = {
        (method, path)
        for route in router.routes
        if "/bets" in getattr(route, "path", "") or getattr(route, "path", "").endswith("/shares")
        for method, path in ((m, route.path) for m in getattr(route, "methods", ()))  # type: ignore[attr-defined]
    }
    assert routes and routes <= hit, routes - hit
    assert steps == set(bets.STEPS)


async def test_the_ide_refuses_to_merge_a_prototypes_pull_request(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The IDE's Pull request tab merges on GitHub directly: for a bet's prototype the
    server refuses it there too, with a code the tab has words for."""
    from dodaios.agentic_ide import github_link
    from dodaios.ui.web.code_review_routes import router as review_router

    store = world.store
    bet = bets.open_case(store, PROJECT, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    end_work(store, work_of(store, bet, "prototype"), "review", repo="me/proj", pr={"number": 240})
    head, base = "a" * 40, "b" * 40
    sent: list[str] = []

    def answer(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if query.lstrip().startswith("mutation"):
            name = query.split("{")[1].split("(")[0].strip()
            sent.append(name)
            return {"data": {name: {"clientMutationId": None}}}
        pull = {"id": "PR", "state": "OPEN", "headRefOid": head, "baseRefOid": base}
        return {"data": {"repository": {"pullRequest": {**pull, "viewerDidAuthor": False}}}}

    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("t", "app"))
    monkeypatch.setattr(github_link, "graphql", answer)
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(review_router)
    client = TestClient(app)
    root = "/api/agentic-ide/git/github/review/submit"
    ref = {"repo": "me/proj", "head": head, "base": base}
    for action in ("MERGE", "ENABLE"):
        refused = client.post(root, json={**ref, "number": 240, "action": action})
        assert refused.status_code == 409 and refused.json()["detail"] == "never_merged"
    assert sent == [], "nothing reached GitHub"
    assert client.post(root, json={**ref, "number": 240, "action": "CLOSE"}).status_code == 200
    assert client.post(root, json={**ref, "number": 241, "action": "MERGE"}).status_code == 200
    assert sent == ["closePullRequest", "mergePullRequest"]


# ------------------------------------------------------------------ one look at a time


async def prototype_on_github(
    world: World, checks: str, *, pushed: str = "a" * 40, ci: bool | None = None
) -> tuple[bets.Bet, Run, Any]:
    """``pushed``: the head of its pull request (another than the run's is a commit it does
    not know yet); ``ci``: what the run says of the project's CI before the look."""
    store, host = world.store, world.host
    pull = host.create(
        "me/proj", head="dodaios/proto-week", base="main", title="t", body="b", draft=False
    )
    host.set(pull.number, head_oid=pushed)
    bet = bets.open_case(store, PROJECT, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = end_work(
        store,
        work_of(store, bet, "prototype"),
        "review",
        host="github",
        repo="me/proj",
        branch="dodaios/proto-week",
        pr={"number": pull.number},
        pushed=True,
        head="a" * 40,
        session_id="s-proto",
    )
    if ci is not None:
        store.save_run(run, ci=ci)
    host.set(pull.number, checks=checks)
    if checks == "failing":  # the page's copy is current: the look goes on to the checks
        store.save_run(run, pr=builder.pull_json(host.pulls[pull.number]))
    bets.review(store, project_of(), say=say)
    held = bets.get(store, bet.id)
    assert held is not None and held.data["prototype"]["ready"]
    return held, run, pull


@pytest.mark.parametrize(
    ("checks", "pushed", "ci"),
    [
        ("passing", "a" * 40, True),  # the look keeps the page's copy current
        ("failing", "a" * 40, True),  # the look sends a follow-up for the failing check
        ("passing", "a" * 40, None),  # the look marks that the project has CI
        ("passing", "b" * 40, True),  # the look finds a commit the approval does not cover
    ],
    ids=["copy", "follow-up", "ci-mark", "another-commit"],
)
async def test_a_look_that_read_the_prototype_before_its_trial_writes_nothing_over_it(
    world: World, monkeypatch: pytest.MonkeyPatch, checks: str, pushed: str, ci: bool | None
) -> None:
    """The person takes the prototype to its trial while a pass waits for GitHub's answer
    about its pull request: the pass's copy is stale. It must neither write that copy back
    over ``stopped`` (the next pass would settle it as closed and delete its pushed branch)
    nor send a follow-up for a failing check to a run that ended, whichever write of the
    look comes first."""
    import asyncio

    store, host, deps = world.store, world.host, world.deps
    bet, run, pull = await prototype_on_github(world, checks, pushed=pushed, ci=ci)
    deleted: list[tuple[Any, ...]] = []
    monkeypatch.setattr(builder.code_builder, "remove_remote", lambda *a: deleted.append(a))
    loop = asyncio.get_running_loop()
    answered = host.get
    meanwhile: list[str] = []

    def get(repo: str, number: int) -> Any:
        snapshot = answered(repo, number)
        if not meanwhile:  # the person's go before the trial, while GitHub answered the pass
            meanwhile.append("asked")
            _held, prototype = bets.go_trial(store, bet.id, say=say)
            ended = bet_steps.close_prototype(deps, prototype)  # what ``decide`` does next
            asyncio.run_coroutine_threadsafe(ended, loop).result(timeout=10)
            meanwhile.append((store.run(run.id) or run).state)
        return snapshot

    monkeypatch.setattr(host, "get", get)
    assert await review.watch(deps) == [], "no follow-up for a run that ended"
    assert meanwhile == ["asked", "stopped"]
    after = store.run(run.id)
    assert after is not None and after.state == "stopped", "the stale copy wrote nothing back"
    assert int(after.data.get("ci_fixes") or 0) == 0
    await review.watch(deps)
    final = store.run(run.id)
    assert final is not None and final.state == "stopped"
    assert (store.proposal(run.proposal) or work_of(store, bet, "prototype")).state == "superseded"
    assert deleted == [], "its pushed branch stays for the trial"
    assert not [x for x in store.lessons(PROJECT) if "closed without a merge" in x["text"]]
    assert host.pulls[pull.number].state == "CLOSED"


async def test_a_follow_up_goes_only_to_a_run_still_in_review(world: World) -> None:
    bet, run, _pull = await prototype_on_github(world, "passing")
    stale = world.store.run(run.id)
    assert stale is not None
    await bet_steps.close_prototype(world.deps, world.store.run(run.id))
    world.folio._follow_up(stale, "The checks fail: fix them.")
    after = world.store.run(run.id)
    assert after is not None and after.state == "stopped" and run.id not in world.folio._runs


async def test_a_kept_prototypes_note_is_in_the_persons_language(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from dodaios.i18n import t

    _bet, run, _pull = await prototype_on_github(world, "passing")
    german = SimpleNamespace(ui=SimpleNamespace(language="de"))
    monkeypatch.setattr(world.deps, "config", lambda: german)
    await bet_steps.close_prototype(world.deps, world.store.run(run.id))
    note = (world.store.run(run.id) or run).note
    assert note == t("folio.journal.prototype_kept", "de", branch="dodaios/proto-week")
    assert note != t("folio.journal.prototype_kept", "en", branch="dodaios/proto-week")


def test_a_write_from_a_stale_copy_keeps_what_was_written_since(store: FolioStore) -> None:
    """``save_run_in``: a writer that read the run before writes only while it is still in
    review, and onto the run as it is stored now (the person's approval stays)."""
    proposal = store.add_proposal(
        Proposal(id="", project=PROJECT, source="scout", kind="fix", title="t", prompt="p")
    )
    assert proposal is not None
    run = store.open_run(proposal, 1)
    store.save_run(run, state="review", stage="review")
    stale = store.run(run.id)
    fresh = store.run(run.id)
    assert stale is not None and fresh is not None
    store.save_run(fresh, released=True)  # the person approved it meanwhile
    assert store.save_run_in(stale, ("review",), pr={"number": 1})
    held = store.run(run.id)
    assert held is not None and held.data["released"] and held.data["pr"] == {"number": 1}
    store.save_run(store.run(run.id) or fresh, state="stopped", stage="done")
    assert not store.save_run_in(stale, ("review",), pr={"number": 2})
    after = store.run(run.id)
    assert after is not None and after.state == "stopped" and after.data["pr"] == {"number": 1}


async def test_a_prototype_a_pass_settled_first_is_left_as_it_ended(world: World) -> None:
    store, host = world.store, world.host
    _bet, run, pull = await prototype_on_github(world, "passing")
    looked, read_by_the_go = store.run(run.id), store.run(run.id)
    assert looked is not None and read_by_the_go is not None
    await review.settle(world.deps, looked, "closed")  # the pass saw it closed on GitHub first
    host.set(pull.number, state="OPEN")
    await bet_steps.close_prototype(world.deps, read_by_the_go)
    after = store.run(run.id)
    assert after is not None and after.state == "closed", "the go writes nothing over its end"
    assert ("close", pull.number) not in host.calls


# ------------------------------------------------------------------ Folio's own loop


async def test_folio_refuses_to_approve_a_prototype(world: World) -> None:
    store = world.store
    bet = bets.open_case(store, PROJECT, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    with pytest.raises(BuildError, match="bet_prototype_never_merges"):
        await world.folio.approve(run.id)
    assert (store.run(run.id) or run).state == "review"


async def test_folio_opens_a_prototype_in_mode_one_and_a_trial_in_the_projects_mode(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=3)
    store = world.store
    bet = bets.open_case(store, key, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    chosen = world.folio._next()
    assert chosen is not None and chosen.reason == "sealed"
    assert (chosen.proposal.kind, chosen.project.mode) == ("prototype", 1)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    bets.go_trial(store, bet.id, say=say)
    chosen = world.folio._next()
    assert chosen is not None and (chosen.proposal.kind, chosen.project.mode) == ("feature", 3)


async def test_folios_pass_follows_the_bets(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet = bets.open_case(store, key, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    assert world.folio.learn()
    assert (bets.get(store, bet.id) or bet).data["prototype"]["ready"]


# ------------------------------------------------------------------ a step on what is true now


async def github_prototype(world: World, key: str) -> tuple[bets.Bet, Run, Any]:
    """A prototype of a project at the window, waiting in review in its pull request."""
    store, host = world.store, world.host
    pull = host.create(
        "me/proj", head="dodaios/proto-week", base="main", title="t", body="b", draft=False
    )
    bet = bets.open_case(store, key, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = end_work(
        store,
        work_of(store, bet, "prototype"),
        "review",
        host="github",
        repo="me/proj",
        branch="dodaios/proto-week",
        pr={"number": pull.number},
        head="a" * 40,
        session_id="s-proto",
    )
    project = store.project(key)
    assert project is not None
    bets.review(store, project, say=say)
    held = bets.get(store, bet.id)
    assert held is not None and held.data["prototype"]["ready"]
    return held, run, pull


async def test_a_prototype_merged_on_github_unseen_is_never_taken_to_its_trial(
    world: World, tmp_path: Path
) -> None:
    """Merged on github.com before any pass saw it: the go before the trial asks GitHub
    first, settles the merge and is refused; the bet then ends ``prototype_merged``."""
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet, run, pull = await github_prototype(world, key)
    world.host.set(pull.number, state="MERGED")
    with pytest.raises(bets.Refused, match="bet_prototype_merged"):
        await bet_steps.decide(world.folio, bet.id, "trial")
    assert (store.run(run.id) or run).state == "merged", "the step read the merge on GitHub"
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "prototype" and "trial" not in held.data
    assert held.trial_ms == 0
    project = store.project(key)
    assert project is not None and bets.review(store, project, say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "prototype_merged"


async def test_a_prototype_merged_on_github_unseen_and_shelved_ends_as_merged(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet, run, pull = await github_prototype(world, key)
    world.host.set(pull.number, state="MERGED")
    ended = await bet_steps.decide(world.folio, bet.id, "shelve")
    assert ended["result"]["code"] == "prototype_merged"
    assert (store.run(run.id) or run).state == "merged"
    later = bets.open_case(store, key, "Later", case(title="Later", switch="later_x"))
    prompt = bets.prototype_prompt(store, later, frozenset({"dodaios/proto-week"}))
    assert "(it was merged: its change is on the default branch)" in prompt
    assert "still there" not in prompt


@pytest.mark.parametrize("step", ["trial", "shelve"])
async def test_a_step_waits_while_github_does_not_answer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    from dodaios.agentic_ide.github_link import GitHubError

    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet, run, pull = await github_prototype(world, key)

    def silent(repo: str, number: int) -> Any:
        raise GitHubError("GitHub could not be reached.", code="unreachable")

    monkeypatch.setattr(world.host, "get", silent)
    with pytest.raises(bets.Refused, match="bet_pull_unread"):
        await bet_steps.decide(world.folio, bet.id, step)
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "prototype" and "trial" not in held.data
    assert (store.run(run.id) or run).state == "review", "nothing moved"
    assert world.host.pulls[pull.number].state == "OPEN"


async def test_the_go_and_the_stop_of_the_prototype_never_part(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pass computed a follow-up for a failing check; the person's go comes before the
    pass sends it: the run is stopped with the go, so the follow-up finds it stopped and
    nothing builds the prototype while its bet is in its trial."""
    store, deps, folio = world.store, world.deps, world.folio
    bet, run, pull = await prototype_on_github(world, "failing")
    orders = await review.watch(deps)
    assert [run_id for run_id, _order in orders] == [run.id]
    held, prototype = bets.go_trial(store, bet.id, say=say)
    assert held.stage == "trial"
    stopped = store.run(run.id)
    assert stopped is not None and (stopped.state, prototype.state) == ("stopped", "stopped")
    assert (store.proposal(run.proposal) or work_of(store, bet, "prototype")).state == (
        "superseded"
    )
    launched: list[str] = []
    monkeypatch.setattr(folio, "_launch", lambda r, first="": launched.append(r.id))
    for run_id, order in orders:
        folio._follow_up(store.run(run_id) or run, order)
    assert launched == [], "no follow-up for a prototype that ended with its go"
    await bet_steps.close_prototype(deps, prototype)
    assert world.host.pulls[pull.number].state == "CLOSED"
    assert (store.run(run.id) or run).state == "stopped"


async def test_a_go_after_the_follow_up_left_review_moves_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, deps, folio = world.store, world.deps, world.folio
    bet, run, _pull = await prototype_on_github(world, "failing")
    orders = await review.watch(deps)
    monkeypatch.setattr(folio, "_launch", lambda r, first="": None)
    for run_id, order in orders:
        folio._follow_up(store.run(run_id) or run, order)
    assert (store.run(run.id) or run).state == "building"
    with pytest.raises(bets.Refused, match="bet_prototype_not_ready"):
        bets.go_trial(store, bet.id, say=say)
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "prototype" and held.trial_ms == 0
    assert (store.run(run.id) or run).state == "building"


def test_a_stop_that_does_not_hold_moves_no_bet(store: FolioStore) -> None:
    """The run's stop and the bet's move are one transaction: a run that left review
    between the read and the write leaves the bet as it was, its work unqueued."""
    bet = opened(store)
    run = ready_prototype(store, bet)
    real = store.stop_run_in
    conn, _lock = store.database()

    def moved_on(run: Run, states: Any, *, note: str, **data: Any) -> bool:
        # A follow-up took it back meanwhile (on the same transaction: nothing commits).
        conn.execute("UPDATE runs SET state = 'building' WHERE id = ?", (run.id,))
        return real(run, states, note=note, **data)

    store.stop_run_in = moved_on  # type: ignore[method-assign]
    with pytest.raises(bets.Moved):
        bets.go_trial(store, bet.id, say=say)
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "prototype" and held.trial_ms == 0
    assert [p.kind for p in store.proposals(project=PROJECT)] == ["prototype"]
    with pytest.raises(bets.Moved):
        bets.shelve(store, bet.id, say=say)
    again = bets.get(store, bet.id)
    assert again is not None and again.stage == "prototype"
    assert (store.run(run.id) or run).state == "review", "nothing of either was written"


@pytest.mark.parametrize("step", ["trial", "shelve"])
async def test_a_prototype_merged_as_its_pull_request_closes_ends_its_bet_merged(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """GitHub said open at the step's look and merged at the close: the bet ends
    ``prototype_merged``; a trial's work not started yet is withdrawn."""
    key = await confirmed(world, tmp_path, mode=2)
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    real, asked = host.get, []

    def get(repo: str, number: int) -> Any:
        asked.append(number)
        if len(asked) == 2:
            host.set(number, state="MERGED")  # merged in the instant after the look
        return real(repo, number)

    monkeypatch.setattr(host, "get", get)
    shown = await bet_steps.decide(world.folio, bet.id, step)
    assert len(asked) == 2 and ("close", pull.number) not in host.calls
    assert shown["stage"] == "shelved" and shown["result"]["code"] == "prototype_merged"
    if step == "trial":
        assert work_of(store, bets.get(store, bet.id) or bet, "trial").state == "superseded"
    assert (store.run(run.id) or run).state == "stopped"


# ------------------------------------------------------------------ until a prototype's end is seen


def gets_of(host: Any, monkeypatch: pytest.MonkeyPatch, number: int, fail: int = 0) -> list[int]:
    """Count GitHub's answers about pull request ``number``; the ``fail``-th one fails."""
    from dodaios.agentic_ide.github_link import GitHubError

    real, asked = host.get, []

    def get(repo: str, wanted: int) -> Any:
        if wanted == number:
            asked.append(wanted)
            if len(asked) == fail:
                raise GitHubError("GitHub could not be reached.", code="unreachable")
        return real(repo, wanted)

    monkeypatch.setattr(host, "get", get)
    return asked


def watching(store: FolioStore, run: Run) -> bool:
    return (store.run(run.id) or run).data.get("watched") is True


@pytest.mark.parametrize("step", ["trial", "shelve"])
@pytest.mark.parametrize("queued", [False, True])
async def test_a_close_that_failed_is_tried_again_until_the_end_is_seen(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, queued: bool
) -> None:
    """GitHub answered the step's look and not its close: the next pass takes the pull
    request out of the merge queue and closes it, the one after sees it closed, and then no
    pass asks about it again. The prototype's thread is stopped all the same."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)  # a pass, and nothing started
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    host.set(pull.number, queued=queued)  # the person may have put it in the merge queue
    asked = gets_of(host, monkeypatch, pull.number, fail=2)
    await bet_steps.decide(world.folio, bet.id, step)
    assert "s-proto" in world.thread.stopped, "its coding thread is stopped"
    assert (host.pulls[pull.number].state, host.pulls[pull.number].queued) == ("OPEN", queued)
    assert watching(store, run)
    await world.folio.tick()
    assert (host.pulls[pull.number].state, host.pulls[pull.number].queued) == ("CLOSED", False)
    assert (("dequeue", pull.number) in host.calls) is queued
    noted = [entry["text"] for entry in store.journal(run.id)]
    assert any("out of the merge queue" in text for text in noted) is queued
    assert ("merge", pull.number) not in host.calls and watching(store, run)
    await world.folio.tick()
    assert not watching(store, run), "seen closed: its end is seen"
    seen = len(asked)
    await world.folio.tick()
    assert len(asked) == seen, "nothing once its end was seen"
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == ("trial" if step == "trial" else "shelved")
    assert held.result.get("code", "") != "prototype_merged"


async def test_a_step_whose_close_never_ran_is_closed_by_the_next_pass(
    world: World, tmp_path: Path
) -> None:
    """The app stopped between the step's commit and the close: the run was marked with
    the step, so the next pass closes its pull request."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    bets.go_trial(store, bet.id, say=say)  # and no close: the app stopped here
    assert host.pulls[pull.number].state == "OPEN" and watching(store, run)
    await world.folio.tick()
    assert host.pulls[pull.number].state == "CLOSED"
    await world.folio.tick()
    assert not watching(store, run)
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "trial"
    assert work_of(store, held, "trial").state == "queued"


@pytest.mark.parametrize("step", ["trial", "shelve"])
async def test_a_prototype_merged_after_the_step_ends_its_bet_merged(
    world: World, tmp_path: Path, step: str
) -> None:
    """GitHub merged the prototype after the step and before any pass closed it (its turn
    in the merge queue, or a click on github.com): the bet ends ``prototype_merged``, with
    its branch and what it established, its trial's work withdrawn while not started."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    if step == "trial":
        bets.go_trial(store, bet.id, say=say)
    else:
        bets.shelve(store, bet.id, say=say)
    host.set(pull.number, state="MERGED")
    await world.folio.tick()
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "shelved"
    assert held.result["code"] == "prototype_merged"
    assert held.result["branch"] == "dodaios/proto-week"
    if step == "trial":
        assert work_of(store, held, "trial").state == "superseded"
    assert not watching(store, run) and ("close", pull.number) not in host.calls
    assert (store.run(run.id) or run).state == "stopped", "it counts for nothing"


async def test_a_merge_seen_later_ends_that_prototypes_bet_only(
    world: World, tmp_path: Path
) -> None:
    """A shelved prototype's pull request GitHub merges while the next bet is in its trial:
    the shelved bet says ``prototype_merged``, the next bet and its trial go on."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    first, _run, pull = await github_prototype(world, key)
    bets.shelve(store, first.id, say=say)  # its close never ran
    second = bets.open_case(store, key, "Month export", case(switch="month_x"))
    bets.go_prototype(store, second.id, say=say, in_force=None)
    end_work(store, work_of(store, second, "prototype"), "review", branch="dodaios/p2")
    bets.go_trial(store, second.id, say=say)
    host.set(pull.number, state="MERGED")
    await world.folio.tick()
    merged = bets.get(store, first.id)
    assert merged is not None and merged.result["code"] == "prototype_merged"
    going = bets.get(store, second.id)
    assert going is not None and going.stage == "trial"
    assert work_of(store, going, "trial").state == "queued"


@pytest.mark.parametrize("past", ["started", "ended"])
async def test_a_merge_seen_after_the_bet_moved_on_rewrites_nothing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, past: str
) -> None:
    """Its trial started, or the person ended it: the merge is seen and logged, the bet
    stays as it is, and the prototype is not looked at again."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    asked = gets_of(host, monkeypatch, pull.number)
    bets.go_trial(store, bet.id, say=say)
    trial = work_of(store, bet, "trial")
    if past == "started":
        building = store.open_run(trial, 2)
        store.update_proposal(trial.id, state="running", run=building.id)
    else:
        bets.end_trial(store, bet.id, say=say)
    before = bets.get(store, bet.id)
    host.set(pull.number, state="MERGED")
    await world.folio.tick()
    await world.folio.tick()
    held = bets.get(store, bet.id)
    assert held is not None and before is not None
    assert (held.stage, held.result) == (before.stage, before.result)
    expected = "running" if past == "started" else "superseded"
    assert (store.proposal(trial.id) or trial).state == expected
    assert not watching(store, run) and len(asked) == 1, "seen once, then not again"


def test_a_merge_seen_on_a_bet_that_cannot_be_read_writes_nothing(store: FolioStore) -> None:
    bet = opened(store)
    run = ready_prototype(store, bet)
    bets.shelve(store, bet.id, say=say)
    conn, _lock = store.database()
    held = conn.execute("SELECT data FROM bets WHERE id = ?", (bet.id,)).fetchone()[0]
    damaged = json.dumps({**json.loads(held), "decisions": 3})
    conn.execute("DROP TRIGGER IF EXISTS bets_keep_their_end")  # damage, not a write
    conn.execute("UPDATE bets SET data = ? WHERE id = ?", (damaged, bet.id))
    conn.commit()
    before = conn.execute("SELECT * FROM bets WHERE id = ?", (bet.id,)).fetchone()
    bets._merged_at_close(store, store.run(run.id) or run, say)
    assert conn.execute("SELECT * FROM bets WHERE id = ?", (bet.id,)).fetchone() == before


def local_prototype(world: World, key: str, mode: int = 1) -> tuple[bets.Bet, Run, Path]:
    """A prototype of a project not on GitHub, in review on its own branch."""
    store = world.store
    project = store.project(key)
    assert project is not None
    folder = Path(project.folder)
    base_sha = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "-b", "dodaios/proto-week")
    (folder / "week.py").write_text("WEEK = 7\n", encoding="utf-8")
    git(folder, "add", "week.py")
    git(folder, "commit", "-m", "prototype")
    head = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "main")
    bet = bets.open_case(store, key, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = end_work(
        store,
        work_of(store, bet, "prototype"),
        "review",
        mode=mode,
        host="local",
        folder=str(folder),
        branch="dodaios/proto-week",
        base="main",
        base_sha=base_sha,
        head=head,
    )
    bets.review(store, project, say=say)
    return bets.get(store, bet.id) or bet, run, folder


async def test_a_local_prototype_merged_by_git_during_the_step_ends_its_bet_merged(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Merged by hand between the step's look and its write: the close looks after the
    step's commit and sees it."""
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet, run, folder = local_prototype(world, key)
    real = bet_steps._in_force

    def in_force(folio: Folio, project: str) -> dict[str, list[str]] | None:
        git(folder, "merge", "--ff-only", "dodaios/proto-week")  # in that instant
        return real(folio, project)

    monkeypatch.setattr(bet_steps, "_in_force", in_force)
    shown = await bet_steps.decide(world.folio, bet.id, "trial")
    assert (shown["stage"], shown["result"]["code"]) == ("shelved", "prototype_merged")
    assert work_of(store, bets.get(store, bet.id) or bet, "trial").state == "superseded"
    assert not watching(store, run)


@pytest.mark.parametrize("merged", [False, True])
async def test_a_local_prototype_is_watched_until_its_branch_is_gone(
    world: World, tmp_path: Path, merged: bool
) -> None:
    """Its branch stays, and every pass asks git about it; merged into the default branch
    and then deleted, the bet says ``prototype_merged``; deleted unmerged, its end is
    seen and the bet stays shelved."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store = world.store
    bet, run, folder = local_prototype(world, key)
    shown = await bet_steps.decide(world.folio, bet.id, "shelve")
    assert shown["result"]["code"] == "shelved" and watching(store, run)
    await world.folio.tick()
    assert watching(store, run), "its branch is there: it is asked about again"
    if merged:
        git(folder, "merge", "--ff-only", "dodaios/proto-week")
    git(folder, "branch", "-D", "dodaios/proto-week")
    await world.folio.tick()
    held = bets.get(store, bet.id)
    assert held is not None and not watching(store, run)
    assert held.result["code"] == ("prototype_merged" if merged else "shelved")


async def test_a_local_prototype_is_watched_while_git_cannot_read_its_folder(
    world: World, tmp_path: Path
) -> None:
    """A pass on which git cannot read the project (its folder moved, a drive not mounted)
    says nothing of the branch: the watch goes on, and a merge made later is seen."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store = world.store
    bet, run, folder = local_prototype(world, key)
    await bet_steps.decide(world.folio, bet.id, "shelve")
    away = folder.with_name(folder.name + "-away")
    folder.rename(away)
    await world.folio.tick()
    assert watching(store, run), "a branch git cannot see is not gone"
    away.rename(folder)
    git(folder, "merge", "--ff-only", "dodaios/proto-week")
    git(folder, "branch", "-D", "dodaios/proto-week")
    await world.folio.tick()
    held = bets.get(store, bet.id)
    assert held is not None and held.result["code"] == "prototype_merged"
    assert not watching(store, run)


async def test_a_step_waits_while_git_cannot_read_the_project(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet, run, folder = local_prototype(world, key)
    away = folder.with_name(folder.name + "-away")
    folder.rename(away)
    with pytest.raises(bets.Refused, match="bet_pull_unread"):
        await bet_steps.decide(world.folio, bet.id, "trial")
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "prototype" and "trial" not in held.data
    assert (store.run(run.id) or run).state == "review", "nothing moved: not settled closed"
    away.rename(folder)
    assert (await bet_steps.decide(world.folio, bet.id, "trial"))["stage"] == "trial"


async def test_a_stopped_prototype_github_does_not_know_is_watched_for_a_day(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its repository deleted or renamed, or the access lost: GitHub answers ``not_found``.
    From the first such answer on it is asked about for a day, then no longer: its bet stays
    as it ended. A look that reads it in between starts the day again."""
    from dodaios.agentic_ide.github_link import GitHubError

    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    bets.shelve(store, bet.id, say=say)  # the step's close never ran: the app stopped
    asked: list[int] = []
    known = host.get

    def unknown(repo: str, number: int) -> Any:
        asked.append(number)
        raise GitHubError("GitHub does not know this pull request.", code="not_found")

    clock = [10 * DAY]
    monkeypatch.setattr(bet_steps, "now_ms", lambda: clock[0])
    monkeypatch.setattr(host, "get", unknown)
    await world.folio.tick()
    assert watching(store, run) and (store.run(run.id) or run).data["unseen_ms"] == 10 * DAY
    clock[0] += DAY - 1
    await world.folio.tick()
    assert watching(store, run), "a day is not over"
    monkeypatch.setattr(host, "get", known)
    await world.folio.tick()  # read again: it is open, and closed again
    assert (store.run(run.id) or run).data["unseen_ms"] == 0 and watching(store, run)
    monkeypatch.setattr(host, "get", unknown)
    clock[0] += 1
    await world.folio.tick()
    clock[0] += DAY - 1
    await world.folio.tick()
    assert watching(store, run), "the day started again with the next unknown answer"
    clock[0] += 1
    await world.folio.tick()
    assert not watching(store, run)
    seen = len(asked)
    await world.folio.tick()
    assert len(asked) == seen, "no longer asked"
    held = bets.get(store, bet.id)
    assert held is not None and (held.stage, held.result["code"]) == ("shelved", "shelved")


async def test_a_stopped_prototype_of_a_project_that_left_folio_is_no_longer_watched(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    bet, run, pull = await github_prototype(world, key)
    bets.shelve(store, bet.id, say=say)
    asked = gets_of(host, monkeypatch, pull.number)
    conn, _lock = store.database()
    conn.execute("UPDATE projects SET gone = 1 WHERE key = ?", (key,))
    conn.commit()
    await world.folio.tick()
    assert not watching(store, run) and asked == [], "nothing asked of GitHub"
    assert host.pulls[pull.number].state == "OPEN"
    held = bets.get(store, bet.id)
    assert held is not None and (held.stage, held.result["code"]) == ("shelved", "shelved")


async def test_a_pass_without_github_does_not_start_the_day_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a look that read the pull request starts its day again: a pass with GitHub not
    connected read nothing, so a link that drops now and then keeps no unknown pull request
    watched for ever."""
    from dodaios.agentic_ide.github_link import GitHubError

    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host, deps = world.store, world.host, world.folio.deps
    bet, run, _pull = await github_prototype(world, key)
    bets.shelve(store, bet.id, say=say)

    def unknown(repo: str, number: int) -> Any:
        raise GitHubError("GitHub does not know this pull request.", code="not_found")

    clock = [10 * DAY]
    monkeypatch.setattr(bet_steps, "now_ms", lambda: clock[0])
    monkeypatch.setattr(host, "get", unknown)
    await bet_steps.watch(deps)
    assert (store.run(run.id) or run).data["unseen_ms"] == 10 * DAY
    connected = deps.host
    monkeypatch.setattr(deps, "host", lambda: None)
    clock[0] += DAY // 2
    await bet_steps.watch(deps)
    assert (store.run(run.id) or run).data["unseen_ms"] == 10 * DAY, "nothing was read"
    monkeypatch.setattr(deps, "host", connected)
    clock[0] += DAY // 2
    await bet_steps.watch(deps)
    assert not watching(store, run), "a day since the first unknown answer"
    held = bets.get(store, bet.id)
    assert held is not None and (held.stage, held.result["code"]) == ("shelved", "shelved")


def remove_tree(path: Path) -> None:
    """``shutil.rmtree``, also on Windows, where git keeps its objects read-only."""
    for item in path.rglob("*"):
        if item.is_file():
            item.chmod(item.stat().st_mode | stat.S_IWRITE)
    shutil.rmtree(path)


def logged_at_info() -> tuple[list[str], int]:
    from loguru import logger

    told: list[str] = []
    return told, logger.add(lambda message: told.append(str(message)), level="INFO")


async def test_a_stopped_local_prototype_whose_folder_git_cannot_read_is_watched_for_a_day(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its folder deleted, moved or no longer a git repository: each pass looks at it for a
    day from the first such look, a look that reads it starts the day again, then it is no
    longer watched and its bet stays as it ended. One line in the log at the first such
    look, one at the end, no traceback."""
    from loguru import logger

    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store = world.store
    bet, run, folder = local_prototype(world, key)
    bets.shelve(store, bet.id, say=say)
    clock = [10 * DAY]
    monkeypatch.setattr(bet_steps, "now_ms", lambda: clock[0])
    away = folder.with_name(folder.name + "-away")
    folder.rename(away)
    await world.folio.tick()
    assert watching(store, run) and (store.run(run.id) or run).data["unread_ms"] == 10 * DAY
    away.rename(folder)
    clock[0] += DAY // 2
    await world.folio.tick()
    assert watching(store, run) and not (store.run(run.id) or run).data["unread_ms"]
    told, sink = logged_at_info()
    try:
        remove_tree(folder / ".git")
        for _ in range(3):
            await world.folio.tick()
        clock[0] += DAY - 1
        await world.folio.tick()
        assert watching(store, run), "the day started again with the next unreadable look"
        clock[0] += 1
        await world.folio.tick()
        assert not watching(store, run)
    finally:
        logger.remove(sink)
    about = [line for line in told if run.id in line]
    assert len(about) == 2 and not any("Traceback" in line for line in told), about
    assert "git cannot read the folder" in about[0] and "no longer watched" in about[1]
    held = bets.get(store, bet.id)
    assert held is not None and (held.stage, held.result["code"]) == ("shelved", "shelved")


async def test_a_local_run_in_review_whose_folder_git_cannot_read_is_closed_after_a_day(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary run, no bet's: looked at for a day from the first unreadable look (a look
    that reads it starts the day again), then closed as one whose branch is gone, as it
    always was; one line in the log at the first such look, one at the end, no traceback."""
    from loguru import logger

    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store = world.store
    project = store.project(key)
    assert project is not None
    folder = Path(project.folder)
    base_sha = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "-b", "dodaios/fix")
    (folder / "fix.py").write_text("X = 1\n", encoding="utf-8")
    git(folder, "add", "fix.py")
    git(folder, "commit", "-m", "fix")
    head = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "main")
    proposal = store.add_proposal(
        Proposal(id="", project=key, source="scout", kind="fix", title="f", prompt="p")
    )
    assert proposal is not None
    run = end_work(
        store,
        proposal,
        "review",
        host="local",
        folder=str(folder),
        branch="dodaios/fix",
        base="main",
        base_sha=base_sha,
        head=head,
    )
    clock = [10 * DAY]
    monkeypatch.setattr(review, "now_ms", lambda: clock[0])
    away = folder.with_name(folder.name + "-away")
    await asyncio.to_thread(folder.rename, away)
    await world.folio.tick()
    assert (store.run(run.id) or run).data["unread_ms"] == 10 * DAY
    await asyncio.to_thread(away.rename, folder)
    clock[0] += DAY // 2
    await world.folio.tick()
    assert (store.run(run.id) or run).data["unread_ms"] == 0, "read again"
    told, sink = logged_at_info()
    try:
        remove_tree(folder)
        for _ in range(3):
            await world.folio.tick()
        clock[0] += DAY - 1
        await world.folio.tick()
        assert (store.run(run.id) or run).state == "review", "a day is not over"
        clock[0] += 1
        await world.folio.tick()
    finally:
        logger.remove(sink)
    assert (store.run(run.id) or run).state == "closed"
    about = [line for line in told if run.id in line and "git" in line]
    assert len(about) == 2 and not any("Traceback" in line for line in told), about
    assert "git cannot read the folder" in about[0] and "closed" in about[1]


def test_a_bet_of_a_stage_folio_does_not_know_can_be_dropped(store: FolioStore) -> None:
    bet = opened(store)
    conn, _lock = store.database()
    conn.execute("UPDATE bets SET stage = 'trail' WHERE id = ?", (bet.id,))
    conn.commit()
    assert (bets.get(store, bet.id) or bet).unreadable == ("stage",)
    dropped = bets.drop(store, bet.id)
    assert (dropped.stage, dropped.result) == ("dropped", {"code": "unreadable"})


async def test_a_measure_of_another_shape_leaves_the_page_and_the_drop_answering(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    client = person_client(world)
    base = f"/api/folio/projects/{key}/bets"
    whole = client.post(base, json=case(title="A whole bet", switch="whole_x")).json()
    damaged = client.post(base, json=case(title="Damaged", switch="damaged_x")).json()
    conn, _lock = world.store.database()
    for measure in ('{"kind": "uses", "at_least": "two", "days": 7}', '{"at_least": [2]}'):
        conn.execute("UPDATE bets SET measure = ? WHERE id = ?", (measure, damaged["id"]))
        conn.commit()
        page = client.get(base)
        assert page.status_code == 200
        shown = {b["id"]: b for b in page.json()["bets"]}
        assert "measure" in shown[damaged["id"]]["unreadable"] and whole["id"] in shown
        assert shown[damaged["id"]]["measure"] == {} and shown[damaged["id"]]["reading"]["of"] == 0
    dropped = client.post(f"/api/folio/bets/{damaged['id']}/drop")
    assert dropped.status_code == 200 and dropped.json()["result"] == {"code": "unreadable"}
    assert client.get(base).status_code == 200


def test_folio_db_lets_a_shelved_prototype_say_only_that_it_was_merged(
    store: FolioStore,
) -> None:
    bet = opened(store)
    ready_prototype(store, bet)
    shelved, _waiting = bets.shelve(store, bet.id, say=say)
    assert shelved.result["code"] == "shelved"
    conn, _lock = store.database()
    for result, stage in (
        ({"code": "used"}, "shelved"),
        ({"code": "prototype_merged"}, "trial"),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="stays as it ended"):
            conn.execute(
                "UPDATE bets SET result = ?, stage = ? WHERE id = ?",
                (json.dumps(result), stage, bet.id),
            )
    shelved.result = {**shelved.result, "code": "prototype_merged"}
    assert bets._save(store, shelved, 9).result["code"] == "prototype_merged"
    again = bets.get(store, bet.id)
    assert again is not None and again.result["code"] == "prototype_merged"
    again.result = {**again.result, "code": "shelved"}
    with pytest.raises(sqlite3.IntegrityError):
        bets._save(store, again, 10)


#: The ``bets`` table and its guard of an ended bet as the previous head of this branch made
#: them (9f5674bbb), written out so the test does not follow the code.
OLDER_BETS = """
CREATE TABLE bets (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, opportunity TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL, case_json TEXT NOT NULL, measure TEXT NOT NULL,
    new_place INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT 'case',
    removal TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}', result TEXT NOT NULL DEFAULT '{}',
    created_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL,
    trial_ms INTEGER NOT NULL DEFAULT 0, ended_ms INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 0
);
CREATE TRIGGER bets_keep_their_end
BEFORE UPDATE ON bets WHEN OLD.stage IN ('kept', 'dropped', 'shelved')
    OR (OLD.stage = 'removed' AND NEW.stage <> 'restoring')
BEGIN SELECT RAISE(ABORT, 'a bet that ended stays as it ended'); END;
"""


def test_an_older_folio_db_gets_the_guard_of_an_ended_bet_anew(tmp_path: Path) -> None:
    path = tmp_path / "folio.db"
    old = FolioStore(path)
    conn, _lock = old.database()
    conn.executescript(OLDER_BETS)
    conn.commit()
    store = FolioStore(path)
    bet = opened(store)
    ready_prototype(store, bet)
    shelved, _waiting = bets.shelve(store, bet.id, say=say)
    shelved.result = {**shelved.result, "code": "prototype_merged"}
    assert bets._save(store, shelved, 9).result["code"] == "prototype_merged"


# ------------------------------------------------------------------ the charter's word on a service

#: Lines that name Redis in every wording a charter's prose may use: prohibitions that no word
#: list could hold (the verifiers' lines of round 4 among them), plain permissions, and both
#: in one line. None of them allows Redis, and none of them bars it outside the limits and the
#: "not" list: the charter bars, the person allows (the coordinator's decision, round 4).
PROSE = (
    "Steer clear of Redis.",
    "Refrain from using Redis.",
    "Redis is unnecessary here.",
    "We migrated from Redis to SQLite.",
    "Redis is to be avoided: everything runs on this computer.",
    "No Redis.",
    "Finger weg von Redis.",  # i18n-allow: a German line under test
    "Wir meiden Redis.",  # i18n-allow: a German line under test
    "Descartamos Redis.",  # i18n-allow: a Spanish line under test
    "Redis é desnecessário.",  # i18n-allow: a Portuguese line under test
    "No Redis em produção, só ficheiros.",  # i18n-allow: a Portuguese line under test
    "远离 Redis。",
    "杜绝使用 Redis。",
    "我们不同意使用 Redis。",
    "The job queue runs on Redis.",
    "Die Warteschlange läuft auf Redis.",  # i18n-allow: a German line under test
    "La cola de trabajos corre en Redis.",  # i18n-allow: a Spanish line under test
    "Os dados ficam no Redis, neste computador.",  # i18n-allow: a Portuguese line under test
    "任务队列运行在Redis上。",
    "Use Redis, not Memcached.",
)


def test_no_line_of_the_charter_allows_a_service_and_only_a_limit_bars_it(
    store: FolioStore,
) -> None:
    """Prose never yields a yes, in the audience, the jobs or the principles, whatever it
    says: the case waits for the person's go, which allows the service; the page shows the
    line beside it. The same line among the limits or in the "not" list bars it."""
    needs = case(services=["Redis"])
    for line in PROSE:
        prose = {"audience": [line], "jobs": [line], "principles": [line]}
        assert bets.charter_refusal(needs, prose) == "", line
        assert bets.charter_refusal(needs, {"limits": [line]}) == "bet_crosses_limit", line
        assert bets.charter_refusal(needs, {"not": [line]}) == "bet_crosses_limit", line
        bet = bets.open_case(store, bets.new_id(), needs["title"], needs, in_force=prose)
        with pytest.raises(bets.Refused, match="bet_services_unseen"):
            bets.go_prototype(store, bet.id, say=say, in_force=prose)
        (shown,) = bets.to_json(bets.get(store, bet.id) or bet, prose)["services"]
        assert shown["lines"] == [
            {"section": section, "text": line} for section in ("audience", "jobs", "principles")
        ]
        assert (shown["bars"], shown["allowed"]) == (False, False), line
        held = bets.go_prototype(store, bet.id, say=say, in_force=prose, services=["Redis"])
        assert held.stage == "prototype" and held.data["allowed"] == ["Redis"], line


def test_a_service_is_named_as_a_word_in_every_script() -> None:
    assert not charter.names("Редиска на ужин.", "Редис")  # i18n-allow: a Russian line under test
    assert charter.names("Используем Редис.", "Редис")  # i18n-allow: a Russian line under test
    assert charter.names("任务队列运行在Redis上。", "Redis")
    assert not charter.names("Redistribution of builds.", "Redis")
    assert charter.names("Uses .NET and C++ libs.", ".NET") and charter.names("C++ libs", "C++")


def test_a_line_names_a_service_as_a_whole_name() -> None:
    """Moved from ``test_bets_charter.py`` with the cue standard's removal (round 4)."""
    assert not charter.names("We use PostgreSQL.", "SQL")
    assert not charter.names("We use SQLite.", "SQL")
    assert charter.names("SQL holds the notes.", "SQL")


#: A limit that names a service by another wording of it (verification round 5): each
#: ``(service, line, word)`` is barred, by the word of the service the line names.
WORDED_OTHERWISE = (
    ("Redis server", "Never Redis.", "redis"),
    ("Redis 7", "Never Redis.", "redis"),
    ("Redis (cache)", "Never Redis.", "redis"),
    ("a Redis instance", "Never Redis.", "redis"),
    ("Amazon ElastiCache for Redis", "Never Redis.", "redis"),
    ("Redis-Server", "Kein Redis.", "redis"),  # i18n-allow: a German limit under test
    ("PostgreSQL server", "不使用 PostgreSQL。", "postgresql"),
    ("Café Sync", unicodedata.normalize("NFD", "Never Café Sync."), "café sync"),
    (unicodedata.normalize("NFD", "Café Sync"), "Never Café Sync.", "café sync"),
    ("ＲＥＤＩＳ", "Never Redis.", "redis"),
    ("Redis", "Never ＲＥＤＩＳ.", "redis"),
    ("阿里云", "禁止使用阿里云OSS存储。", "阿里云"),
    ("阿里云OSS", "禁止使用阿里云。", "阿里云"),
)


@pytest.mark.parametrize(("service", "line", "word"), WORDED_OTHERWISE)
@pytest.mark.parametrize("section", ["limits", "not"])
def test_a_limit_bars_a_service_by_any_word_of_its_name(
    store: FolioStore, service: str, line: str, word: str, section: str
) -> None:
    """However the case words the service, a limit that names it, or a word of its name,
    bars it; the refusal and the page name the line and the word that barred it."""
    barring = {section: [line]}
    needs = case(services=[service])
    assert charter.bars_by(line, service) == word
    with pytest.raises(bets.Barred, match="bet_crosses_limit") as refused:
        bets.open_case(store, PROJECT, needs["title"], needs, in_force=barring)
    assert refused.value.barred == {
        "service": " ".join(service.split()),
        "section": section,
        "line": line,
        "word": word,
    }
    assert bets.bets(store, PROJECT) == [], "nothing of it is stored"
    bet = bets.open_case(store, PROJECT, needs["title"], needs)  # before the charter
    (shown,) = bets.to_json(bet, barring)["services"]
    assert shown["bars"] is True
    assert shown["lines"] == [{"section": section, "text": line, "word": word}]
    with pytest.raises(bets.Barred, match="bet_crosses_limit"):
        bets.go_prototype(store, bet.id, say=say, in_force=barring, services=[service])
    held = bets.get(store, bet.id)
    assert held is not None and held.stage == "case"


def test_numbers_and_function_words_of_a_name_bar_nothing() -> None:
    """A word of the name that is a number or a function word names no service; a word may
    bar more than its line meant, and is said with its line so the person can reword it."""
    assert bets.charter_refusal(case(services=["Redis 7"]), {"limits": ["Keep 7 days."]}) == ""
    for line in ("Nothing for children.", "A plain file, and no more."):
        assert charter.bars_by(line, "Amazon ElastiCache for Redis") == "", line
        assert charter.bars_by(line, "a Redis instance") == "", line
    assert charter.bars_by("Nunca un servidor.", "Un servidor Redis") == "servidor"  # i18n-allow
    assert charter.bars_by("Never Google Analytics.", "Google Cloud Storage") == "google"
    assert charter.bars_by("No redistribution of the builds.", "Redis server") == ""
    assert not charter.names("Never Redis.", "Redis server"), "a word is no whole name"


async def test_a_bar_at_the_window_names_its_line_and_word(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    client = person_client(world)
    base = f"/api/folio/projects/{key}/bets"
    made = client.post(base, json=case(services=["Redis server"])).json()
    confirm_charter(world, key, {"jobs": ["Jobs run in order."], "limits": ["Never Redis."]})
    barred = {
        "service": "Redis server",
        "section": "limits",
        "line": "Never Redis.",
        "word": "redis",
    }
    for refused in (
        client.post(base, json=case(services=["Redis server"])),
        client.put(f"/api/folio/bets/{made['id']}", json=case(services=["Redis server"])),
        client.post(f"/api/folio/bets/{made['id']}/prototype", json={"services": ["Redis server"]}),
    ):
        assert refused.status_code == 409
        assert refused.json() == {"detail": "bet_crosses_limit", "barred": barred}
    (shown,) = client.get(base).json()["bets"][0]["services"]
    assert shown["bars"] is True
    assert shown["lines"] == [{"section": "limits", "text": "Never Redis.", "word": "redis"}]


# ------------------------------------------------------------------ a prototype's pull request


def test_a_prototypes_pull_request_is_known_by_its_runs_branch_in_every_state(
    store: FolioStore,
) -> None:
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    proposal = work_of(store, bet, "prototype")
    first = store.open_run(proposal, 1)
    # Its coding agent opened #240 from the run's branch; Folio has not seen it yet.
    store.save_run(first, state="building", repo="me/proj", branch="dodaios/proto-week")
    assert bet_pulls.prototype_pull(store, "me/proj", 240, "dodaios/proto-week")
    assert not bet_pulls.prototype_pull(store, "me/proj", 240), "unknown by its number alone yet"
    store.save_run(first, stage="judging", adopt=240)  # Folio adopted it
    assert bet_pulls.prototype_pull(store, "me/proj", 240)
    store.save_run(first, state="stopped", stage="done")
    second = store.open_run(proposal, 1)
    store.update_proposal(proposal.id, state="running", run=second.id)
    store.save_run(second, state="review", repo="me/proj", pr={"number": 250})
    assert bet_pulls.prototype_pull(store, "me/proj", 240), "an earlier run's pull request too"
    assert bet_pulls.prototype_pull(store, "me/proj", 250)
    assert not bet_pulls.prototype_pull(store, "me/other", 240, "dodaios/proto-week")
    assert not bet_pulls.prototype_pull(store, "me/proj", 241, "dodaios/other")


def test_the_ide_asks_folio_without_making_its_tables(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "folio.db")
    assert not bet_pulls.never_merged(store, "me/proj", 240, "dodaios/proto-week")
    conn, _lock = store.database()
    tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master")}
    assert "bets" not in tables, "a read of the IDE creates nothing in folio.db"


@pytest.mark.parametrize("damage", ["table", "cell", "run"])
def test_folios_damaged_file_never_fails_the_ides_pull_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    """Folio cannot read its file: the IDE shows and merges every pull request as if none
    were a prototype, and says so once in the log per kind of failure."""
    from types import SimpleNamespace

    from loguru import logger

    from dodaios.agentic_ide import github_link
    from dodaios.ui.web.code_review_routes import router as review_router

    store = FolioStore(tmp_path / "folio.db")
    conn, _lock = store.database()
    if damage == "table":
        conn.execute("CREATE TABLE bets (id TEXT PRIMARY KEY)")
    elif damage == "cell":
        bets.bets(store)
        conn.execute(
            "INSERT INTO bets (id, project, title, case_json, measure, removal, created_ms,"
            " updated_ms, trial_ms) VALUES ('b1', 'p1', 't', '{}', '{}', '{}', 1, 1, 'x')"
        )
    else:
        bet = opened(store)
        bets.go_prototype(store, bet.id, say=say, in_force=None)
        run = end_work(store, work_of(store, bet, "prototype"), "review", repo="me/proj")
        conn.execute("UPDATE runs SET started_ms = 'x' WHERE id = ?", (run.id,))
    conn.commit()
    head, base = "a" * 40, "b" * 40
    sent: list[str] = []
    pr = {
        "id": "PR",
        "number": 3,
        "state": "OPEN",
        "headRefOid": head,
        "baseRefOid": base,
        "headRefName": "dodaios/proto-week",
        "viewerDidAuthor": False,
    }

    def answer(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if query.lstrip().startswith("mutation"):
            name = query.split("{")[1].split("(")[0].strip()
            sent.append(name)
            return {"data": {name: {"clientMutationId": None}}}
        return {"data": {"repository": {"pullRequest": dict(pr)}}}

    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("t", "app"))
    monkeypatch.setattr(github_link, "graphql", answer)
    monkeypatch.setattr(bet_pulls, "_UNREAD", set())
    told: list[str] = []
    sink = logger.add(lambda message: told.append(str(message)), level="WARNING")
    try:
        app = FastAPI()
        app.state.folio = SimpleNamespace(store=store)
        app.include_router(review_router)
        client = TestClient(app)
        root = "/api/agentic-ide/git/github/review/submit"
        for _ in range(2):
            merged = client.post(
                root,
                json={
                    "repo": "me/proj",
                    "number": 3,
                    "head": head,
                    "base": base,
                    "action": "MERGE",
                },
            )
            assert merged.status_code == 200
    finally:
        logger.remove(sink)
    assert sent == ["mergePullRequest", "mergePullRequest"]
    expected = 1 if damage == "run" else 0
    assert sum("prototypes not read for the IDE" in line for line in told) == expected


async def test_folio_turns_auto_merge_off_on_a_prototypes_pull_request(world: World) -> None:
    """Armed for auto-merge on github.com, a prototype's pull request would merge once its
    checks pass: Folio's next look turns auto-merge off, as it does for every pull request
    the person has not approved, and a prototype's never is (docs/folio.md)."""
    store, host, deps = world.store, world.host, world.deps
    _bet, run, pull = await prototype_on_github(world, "passing")
    host.set(pull.number, auto_merge=True)
    await review.watch(deps)
    assert ("hold", pull.number) in host.calls and not host.pulls[pull.number].auto_merge
    assert ("merge", pull.number) not in host.calls
    assert (store.run(run.id) or run).state == "review"


async def test_folio_takes_a_prototypes_pull_request_out_of_the_merge_queue(
    world: World,
) -> None:
    """Put into the merge queue on github.com, a prototype's pull request would merge at its
    turn: Folio's look takes it out again. Another run's queued pull request is the
    person's decision and stays."""
    store, host, deps = world.store, world.host, world.deps
    _bet, run, pull = await prototype_on_github(world, "passing")
    host.set(pull.number, queued=True)
    other = store.add_proposal(
        Proposal(id="", project=PROJECT, source="scout", kind="fix", title="f", prompt="p")
    )
    assert other is not None
    ordinary = host.create(
        "me/proj", head="dodaios/fix", base="main", title="f", body="b", draft=False
    )
    host.set(ordinary.number, queued=True)
    end_work(
        store,
        other,
        "review",
        host="github",
        repo="me/proj",
        branch="dodaios/fix",
        pr={"number": ordinary.number},
    )
    await review.watch(deps)
    assert ("dequeue", pull.number) in host.calls and not host.pulls[pull.number].queued
    assert ("dequeue", ordinary.number) not in host.calls and host.pulls[ordinary.number].queued
    noted = [e["text"] for e in store.journal(run.id)]
    assert any("out of the merge queue" in text for text in noted)


async def test_folio_takes_a_building_prototypes_own_pull_request_out_of_the_queue(
    world: World,
) -> None:
    store, host, deps = world.store, world.host, world.deps
    bet = bets.open_case(store, PROJECT, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = store.open_run(work_of(store, bet, "prototype"), 1)
    store.save_run(
        run, host="github", repo="me/proj", branch="dodaios/proto-week", worktree=str(host.root)
    )
    pull = host.create(
        "me/proj", head="dodaios/proto-week", base="main", title="t", body="b", draft=False
    )
    host.set(pull.number, queued=True)
    await review.hold_building(deps, store.run(run.id) or run)
    assert ("dequeue", pull.number) in host.calls and not host.pulls[pull.number].queued


# ------------------------------------------------------------------ a bet that cannot be read


@pytest.mark.parametrize(
    ("column", "value", "named"),
    [
        ("measure", "not json", "measure"),
        ("measure", "{}", "measure"),
        ("measure", '{"kind": "uses", "at_least": "two", "days": 7}', "measure"),
        ("measure", '{"kind": "uses", "at_least": [2], "days": 7}', "measure"),
        ("case_json", "[1]", "case"),
        ("data", "{", "data"),
        ("trial_ms", "x", "trial_ms"),
        ("stage", "lost", "stage"),
        ("result", '{"code": NaN}', "result"),
        # JSON of another shape than its writer writes: each key is read by one shape.
        ("data", '{"trial": {"proposal": "T", "landed_ms": 5, "deadline_ms": "x"}}', "data.trial"),
        ("data", '{"trial": {"proposal": "T", "landed_ms": 5}}', "data.trial"),
        ("data", '{"trial": "T"}', "data.trial"),
        ("data", '{"decisions": 3}', "data.decisions"),
        ("data", '{"decisions": [{"step": "trial"}]}', "data.decisions"),
        ("data", '{"prototype": ["x"]}', "data.prototype"),
        ("data", '{"reading": 5}', "data.reading"),
        ("data", '{"reading": {"count": "two"}}', "data.reading"),
        ("data", '{"removal": {"proposal": 7}}', "data.removal"),
        (
            "data",
            '{"measured": {"code": "ended", "count": 1, "at_least": 2, "days": 7}}',
            "data.measured",
        ),
        ("data", '{"measured": {"code": "unused", "days": 7}}', "data.measured"),
        ("data", '{"uses": [1, "2"]}', "data.uses"),
        ("data", '{"work": {"trial": 1}}', "data.work"),
        ("data", '{"asked_ms": true}', "data.asked_ms"),
        ("data", '{"allowed": "Redis"}', "data.allowed"),
        ("data", '{"allowed": [5]}', "data.allowed"),
    ],
)
async def test_one_bet_that_cannot_be_read_never_stops_the_pass(
    world: World, tmp_path: Path, column: str, value: str, named: str
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    damaged = bets.open_case(store, key, "Week export", case())
    ready_prototype(store, damaged)
    bets.go_trial(store, damaged.id, say=say)
    trial = work_of(store, damaged, "trial")
    end_work(store, trial, "merged", base="main")
    healthy = bets.open_case(store, "p2", "Other", case(title="Other"))
    ready_prototype(store, healthy)
    conn, _lock = store.database()
    conn.execute("DROP TRIGGER IF EXISTS bets_keep_their_measure")  # damage, not a write
    value = value.replace('"T"', json.dumps(trial.id))
    conn.execute(f"UPDATE bets SET {column} = ? WHERE id = ?", (value, damaged.id))  # noqa: S608
    conn.commit()
    before = conn.execute("SELECT * FROM bets WHERE id = ?", (damaged.id,)).fetchone()
    await world.folio.tick()  # the whole pass, every project
    assert bets.review(store, project_of("p2"), say=say)
    assert (bets.get(store, healthy.id) or healthy).data["prototype"]["ready"]
    assert conn.execute("SELECT * FROM bets WHERE id = ?", (damaged.id,)).fetchone() == before
    held = bets.get(store, damaged.id)
    assert held is not None and named in held.unreadable, held
    shown = {b["id"]: b for b in bets.page(store, key)["bets"]}
    assert named in shown[damaged.id]["unreadable"]
    json.dumps(bets.page(store, key), allow_nan=False)  # the page can be answered
    for step in ("end", "trial", "shelve", "restore"):
        with pytest.raises(bets.Refused, match="bet_unreadable"):
            await bet_steps.decide(world.folio, damaged.id, step)
    with pytest.raises(bets.Refused, match="bet_unreadable"):
        bets.note_use(store, damaged.id)
    dropped = await bet_steps.decide(world.folio, damaged.id, "drop")  # a stage Folio lost too
    assert (dropped["stage"], dropped["result"]) == ("dropped", {"code": "unreadable"})
    after = conn.execute("SELECT * FROM bets WHERE id = ?", (damaged.id,)).fetchone()
    # Only its end is written (stage, result, ended_ms, updated_ms; version aside).
    kept = [n for n in range(len(before)) if n not in (7, 10, 12, 14, 15)]
    assert [after[n] for n in kept] == [before[n] for n in kept], "its cells as they were"
    json.dumps(bets.page(store, key), allow_nan=False)  # and the page after the drop


#: Any value a damaged or hand-edited cell may hold (NaN aside: that is no JSON).
ANY_JSON = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=6),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner),
    max_leaves=5,
)
#: Every key of a bet's data and the fields each holds, as their writers write them.
DATA_FIELDS: dict[str, tuple[str, ...]] = {
    "prototype": ("proposal", "ready", "run", "branch", "host", "pr", "established"),
    "trial": ("proposal", "run", "baseline", "landed_ms", "deadline_ms"),
    "reading": ("count", "at_ms"),
    "removal": ("proposal", "tries", "trial_run", "waits"),
    "measured": ("count", "at_least", "days", "kind", "code", "day"),
    "removed": ("count", "at_least", "days", "kind", "code", "day", "removal_run"),
    "restore": ("proposal", "ended"),
}


def any_data(refs: list[str]) -> st.SearchStrategy[dict[str, Any]]:
    """A bet's data with arbitrary JSON in every key and every field, or naming work that
    exists (``refs``) and the words its fields hold."""
    value = ANY_JSON | st.sampled_from([*refs, "ended", "unused", "shelved", "github"])

    def record(fields: tuple[str, ...]) -> st.SearchStrategy[Any]:
        return ANY_JSON | st.fixed_dictionaries({}, optional=dict.fromkeys(fields, value))

    keys: dict[str, st.SearchStrategy[Any]] = {k: record(f) for k, f in DATA_FIELDS.items()}
    keys["decisions"] = ANY_JSON | st.lists(record(("step", "at_ms")), max_size=3)
    keys["work"] = ANY_JSON | st.lists(value, max_size=3)
    keys["uses"] = ANY_JSON | st.lists(value, max_size=3)
    keys["allowed"] = ANY_JSON | st.lists(value, max_size=3)
    keys["asked_ms"] = keys["unreadable"] = value
    return st.fixed_dictionaries({}, optional=keys)


def test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step(store: FolioStore) -> None:
    """Whatever JSON a bet's data holds, in any key or field and at any stage, Folio's pass,
    the page, every step and the drop either work or refuse with a code: nothing raises
    anything else, and the page can always be answered (strict JSON)."""
    refs: list[str] = []
    for kind, state in (
        ("prototype", "review"),
        ("prototype", "merged"),
        ("feature", "merged"),
        ("feature", ""),
        ("chore", "failed"),
        ("chore", "declined"),
    ):
        work = store.add_proposal(
            Proposal(
                id="",
                project="real",
                source=bets.SOURCE,
                kind=kind,
                title="t",
                prompt="p",
                sealed=True,
                dedupe=f"real:{len(refs)}",
            )
        )
        assert work is not None
        refs.append(work.id)
        if state:
            run = end_work(store, work, state, branch="dodaios/x", base="", summary="s")
            refs.append(run.id)
        else:
            store.update_proposal(work.id, state="queued")
    prototype = store.run(refs[1])
    assert prototype is not None
    title, sound, uses = bets.check_case(case()["title"], case(services=["Redis"]))
    charter_now = {"principles": ["The job queue runs on Redis."]}
    refs_measure = {"kind": "references", "at_least": 2, "days": 7, "name": "week_export"}

    @settings(max_examples=200, derandomize=True, database=None, deadline=None)
    @given(
        stage=st.sampled_from(bets.STAGES),
        data=any_data(refs),
        measure=st.sampled_from([uses, refs_measure]),
        trial_ms=st.sampled_from([0, 1_000]),
        stamp=st.sampled_from([2_000, 50 * DAY, 10**13]),
    )
    def check(
        stage: str, data: dict[str, Any], measure: dict[str, Any], trial_ms: int, stamp: int
    ) -> None:
        project = bets.new_id()
        bet = bets.Bet(
            id=bets.new_id(),
            project=project,
            title=title,
            case=sound,
            measure=measure,
            stage=stage,
            removal={"prompt": "Remove it."},
            data=data,
            trial_ms=trial_ms,
            created_ms=1,
            updated_ms=1,
        )
        bets._insert(store, bet)
        held = bets.get(store, bet.id)
        assert held is not None
        json.dumps(bets.to_json(held, charter_now), allow_nan=False)
        json.dumps(bets.page(store, project, stamp, charter_now), allow_nan=False)
        bets.review(store, project_of(project), say=say, stamp=stamp)
        bets._merged_at_close(store, dataclasses.replace(prototype, project=project), say, stamp)
        raw = {**case(services=["Redis"]), "measure": measure}
        for step in (
            lambda: bets.note_use(store, bet.id, stamp=stamp),
            lambda: bets.edit_case(store, bet.id, title, raw, in_force=charter_now, stamp=stamp),
            lambda: bets.end_trial(store, bet.id, say=say, stamp=stamp),
            lambda: bets.restore(store, bet.id, say=say, stamp=stamp),
            lambda: bets.go_trial(
                store, bet.id, say=say, in_force=charter_now, services=["Redis"], stamp=stamp
            ),
            lambda: bets.shelve(store, bet.id, say=say, stamp=stamp),
            lambda: bets.go_prototype(
                store, bet.id, say=say, in_force=charter_now, services=["Redis"], stamp=stamp
            ),
            lambda: bets.drop(store, bet.id, stamp=stamp),
        ):
            with contextlib.suppress(bets.Refused):
                step()
        bets.review(store, project_of(project), say=say, stamp=stamp + 1)
        json.dumps(bets.page(store, project, stamp, charter_now), allow_nan=False)

    check()


def test_a_bet_that_cannot_be_read_ended_is_not_dropped_again(store: FolioStore) -> None:
    bet = opened(store)
    bets.drop(store, bet.id)
    conn, _lock = store.database()
    conn.execute("DROP TRIGGER IF EXISTS bets_keep_their_end")  # damage, not a write
    conn.execute("UPDATE bets SET measure = 'x' WHERE id = ?", (bet.id,))
    conn.commit()
    with pytest.raises(bets.Refused, match="bet_ended"):
        bets.drop(store, bet.id)


# ------------------------------------------------------------------ the shares' window


def test_the_shares_read_only_their_window(store: FolioStore) -> None:
    """Two thousand runs of the history and three in the window: one read of the window,
    never of the history (no ``runs`` or ``proposals`` list is asked for)."""
    stamp = 100 * DAY
    for n in range(2_000):
        proposal = store.add_proposal(
            Proposal(id="", project=PROJECT, source="scout", kind="fix", title=f"o{n}", prompt="p")
        )
        assert proposal is not None
        run = store.open_run(proposal, 2)
        conn, _lock = store.database()
        conn.execute("UPDATE runs SET started_ms = ? WHERE id = ?", (n, run.id))
    for n, source in enumerate(("scout", "scout", "research")):
        dedupe = f"investigation:{n}" if source == "research" else ""
        proposal = store.add_proposal(
            Proposal(
                id="",
                project=PROJECT,
                source=source,
                kind="fix",
                title=f"w{n}",
                prompt="p",
                dedupe=dedupe,
            )
        )
        assert proposal is not None
        run = store.open_run(proposal, 2)
        conn.execute("UPDATE runs SET started_ms = ? WHERE id = ?", (stamp - DAY, run.id))
    conn.commit()

    def history(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the history is not read")

    store.runs = history  # type: ignore[method-assign]
    store.proposals = history  # type: ignore[method-assign]
    store.proposal = history  # type: ignore[method-assign]
    assert bets.starts(store, PROJECT, stamp) == {"upkeep": 2, "improvement": 1, "bets": 0}


async def test_folio_chooses_its_next_run_off_the_event_loop(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    key = await confirmed(world, tmp_path, mode=2)
    loop_thread = threading.current_thread()
    asked: list[bool] = []
    real = bets.within_shares

    def within(*args: Any, **kwargs: Any) -> Any:
        asked.append(threading.current_thread() is loop_thread)
        return real(*args, **kwargs)

    monkeypatch.setattr(bets, "within_shares", within)
    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="test",
            title="t",
            prompt="p",
            dedupe="test-setup",
        )
    )
    await world.folio.tick()
    assert asked and not any(asked), "the shares are counted off the event loop"


def test_shelving_stops_the_prototypes_run_with_its_bet(store: FolioStore) -> None:
    bet = opened(store)
    run = ready_prototype(store, bet)
    shelved, waiting = bets.shelve(store, bet.id, say=say)
    assert shelved.stage == "shelved" and waiting is not None and waiting.state == "stopped"
    stopped = store.run(run.id)
    assert stopped is not None and (stopped.state, stopped.stage) == ("stopped", "done")
    assert (store.proposal(run.proposal) or work_of(store, bet, "prototype")).state == (
        "superseded"
    )


async def test_a_choice_that_moved_while_folio_chose_is_not_started(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Folio chooses off the event loop; the person discards the chosen work meanwhile:
    nothing starts, the next pass chooses again."""
    key = await confirmed(world, tmp_path, mode=2)
    store, folio = world.store, world.folio
    proposal = store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="person",
            kind="fix",
            title="t",
            prompt="p",
            sealed=True,
            state="queued",
        )
    )
    assert proposal is not None
    real = folio._next

    def chose() -> Any:
        chosen = real()
        store.update_proposal(proposal.id, state="discarded")  # the person, meanwhile
        return chosen

    monkeypatch.setattr(folio, "_next", chose)
    await folio.tick()
    assert store.runs(project=key) == [], "what moved on is not started"


async def test_folio_starts_nothing_when_a_run_began_while_it_chose(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    key = await confirmed(world, tmp_path, mode=2)
    store, folio = world.store, world.folio
    proposal = store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="person",
            kind="fix",
            title="t",
            prompt="p",
            sealed=True,
            state="queued",
        )
    )
    assert proposal is not None
    real = folio._next
    begun: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    def chose() -> Any:
        folio._runs["elsewhere"] = begun  # type: ignore[assignment]  # a run began meanwhile
        return real()

    monkeypatch.setattr(folio, "_next", chose)
    try:
        await folio.tick()
        assert store.runs(project=key) == [], "one run at a time"
    finally:
        folio._runs.pop("elsewhere", None)
        begun.cancel()


async def test_the_ide_refuses_to_merge_a_building_prototypes_own_pull_request(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its coding agent opened the pull request from the run's branch while the prototype is
    built: the IDE knows it by that branch before Folio has adopted it."""
    from dodaios.agentic_ide import github_link
    from dodaios.ui.web.code_review_routes import router as review_router

    store = world.store
    bet = bets.open_case(store, PROJECT, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = store.open_run(work_of(store, bet, "prototype"), 1)
    store.save_run(run, stage="coding", host="github", repo="me/proj", branch="dodaios/proto-week")
    head, base = "a" * 40, "b" * 40
    sent: list[str] = []

    def answer(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if query.lstrip().startswith("mutation"):
            name = query.split("{")[1].split("(")[0].strip()
            sent.append(name)
            return {"data": {name: {"clientMutationId": None}}}
        number = int((variables or {}).get("number") or 0)
        branch = "dodaios/proto-week" if number in (260, 262) else "someone/else"
        pull: dict[str, Any] = {"id": "PR", "state": "OPEN", "headRefOid": head, "baseRefOid": base}
        if "headRepository" in query:  # GitHub answers only what the query asks for
            owner = "someone/fork" if number == 262 else "me/proj"
            pull["headRepository"] = {"nameWithOwner": owner}
        return {"data": {"repository": {"pullRequest": {**pull, "headRefName": branch}}}}

    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("t", "app"))
    monkeypatch.setattr(github_link, "graphql", answer)
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(review_router)
    client = TestClient(app)
    root = "/api/agentic-ide/git/github/review/submit"
    ref = {"repo": "me/proj", "head": head, "base": base}
    refused = client.post(root, json={**ref, "number": 260, "action": "MERGE"})
    assert refused.status_code == 409 and refused.json()["detail"] == "never_merged"
    assert sent == []
    assert client.post(root, json={**ref, "number": 261, "action": "MERGE"}).status_code == 200
    assert sent == ["mergePullRequest"]
    # A fork's pull request from a branch of the same name is not the run's: it merges, as
    # the detail says (neverMerged false), by the same test of the branch.
    assert client.post(root, json={**ref, "number": 262, "action": "MERGE"}).status_code == 200
    assert sent == ["mergePullRequest", "mergePullRequest"]


async def test_a_local_prototype_merged_by_git_unseen_is_never_taken_to_its_trial(
    world: World, tmp_path: Path
) -> None:
    """On a project that is not on GitHub: its branch merged into the default branch by git
    outside Folio, before a pass saw it. The step asks git first."""
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    project = store.project(key)
    assert project is not None
    folder = Path(project.folder)
    base_sha = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "-b", "dodaios/proto-week")
    (folder / "week.py").write_text("WEEK = 7\n", encoding="utf-8")
    git(folder, "add", "week.py")
    git(folder, "commit", "-m", "prototype")
    head = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "main")
    bet = bets.open_case(store, key, "Week export", case())
    bets.go_prototype(store, bet.id, say=say, in_force=None)
    run = end_work(
        store,
        work_of(store, bet, "prototype"),
        "review",
        host="local",
        folder=str(folder),
        branch="dodaios/proto-week",
        base="main",
        base_sha=base_sha,
        head=head,
    )
    bets.review(store, project, say=say)
    git(folder, "merge", "--ff-only", "dodaios/proto-week")  # by hand, outside Folio
    with pytest.raises(bets.Refused, match="bet_prototype_merged"):
        await bet_steps.decide(world.folio, bet.id, "trial")
    assert (store.run(run.id) or run).state == "merged"
    assert bets.review(store, project, say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.result["code"] == "prototype_merged"


# ------------------------------------------------------------------ limits, at and past them


def test_a_thousand_uses_are_kept_and_then_the_oldest_goes(store: FolioStore) -> None:
    measure = {"kind": "uses", "at_least": 1000, "days": 7}
    bet, _trial = in_trial(store, opened(store, measure=measure))
    landed = int(bet.data["trial"]["landed_ms"])
    bet.data["uses"] = list(range(landed, landed + 999))
    bets._save(store, bet, landed)
    at_limit = bets.note_use(store, bet.id, stamp=landed + 5_000)
    assert len(at_limit.data["uses"]) == 1000 and at_limit.data["uses"][0] == landed
    past = bets.note_use(store, bet.id, stamp=landed + 5_001)
    assert len(past.data["uses"]) == 1000, "1000 kept"
    assert past.data["uses"][0] == landed + 1 and past.data["uses"][-1] == landed + 5_001


@pytest.mark.parametrize("length", [900, 901])
def test_what_a_prototype_established_is_kept_to_nine_hundred_characters(
    store: FolioStore, length: int
) -> None:
    seen, failed = opened(store), opened(store, title="Failed", switch="failed_x")
    bets.go_prototype(store, seen.id, say=say, in_force=None)
    end_work(store, work_of(store, seen, "prototype"), "review", summary="x" * length)
    bets.review(store, project_of(), say=say)
    assert (bets.get(store, seen.id) or seen).data["prototype"]["established"] == "x" * 900
    bets.shelve(store, seen.id, say=say)
    bets.go_prototype(store, failed.id, say=say, in_force=None)
    run = end_work(store, work_of(store, failed, "prototype"), "failed")
    store.save_run(run, note="y" * length)
    bets.review(store, project_of(), say=say)
    ended = bets.get(store, failed.id)
    assert ended is not None and ended.result["established"] == "y" * 900


@pytest.mark.parametrize("earlier", [3, 4])
def test_a_later_prototype_is_told_of_the_three_newest_earlier_ones(
    store: FolioStore, earlier: int
) -> None:
    for n in range(earlier):
        bet = opened(store, title=f"Earlier {n}", switch=f"earlier_{n}")
        bets.go_prototype(store, bet.id, say=say, in_force=None)
        end_work(store, work_of(store, bet, "prototype"), "review", summary=f"found {n}")
        bets.review(store, project_of(), say=say)
        bets.shelve(store, bet.id, say=say)
    prompt = bets.prototype_prompt(store, opened(store, title="Later", switch="later_x"))
    told = [n for n in range(earlier) if f"found {n}" in prompt]
    assert told == list(range(earlier))[-3:], "the three newest"


# ------------------------------------------------------------------ the look before a step


async def test_the_end_and_the_undo_look_at_their_run_first(world: World, tmp_path: Path) -> None:
    """A trial merged on github.com that no pass has seen: the end asks GitHub first and
    queues the removal (not bet_trial_running); its removal merged there unseen, the undo
    asks too and queues the restore (not bet_removal_running)."""
    key = await confirmed(world, tmp_path, mode=2)
    await world.folio.pause(True)
    store, host = world.store, world.host
    bet, _run, _pull = await github_prototype(world, key)
    bets.go_trial(store, bet.id, say=say)
    pulls = {}
    for step in ("trial", "removal"):
        if step == "removal":
            ended = await bet_steps.decide(world.folio, bet.id, "end")
            assert ended["stage"] == "removing", "the end saw the merge"
        pull = host.create(
            "me/proj", head=f"dodaios/{step}", base="main", title="t", body="b", draft=False
        )
        pulls[step] = end_work(
            store,
            work_of(store, bets.get(store, bet.id) or bet, step),
            "review",
            host="github",
            repo="me/proj",
            branch=f"dodaios/{step}",
            pr={"number": pull.number},
            base="main",
        )
        host.set(pull.number, state="MERGED")
    undone = await bet_steps.decide(world.folio, bet.id, "restore")
    assert undone["stage"] == "restoring", "the undo saw the merge"
    assert all((store.run(r.id) or r).state == "merged" for r in pulls.values())


@pytest.mark.parametrize("step", ["trial", "shelve", "end", "restore"])
async def test_a_step_waits_while_github_is_not_connected(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store = world.store
    bet, run, _pull = await github_prototype(world, key)
    if step in ("end", "restore"):
        bets.go_trial(store, bet.id, say=say)
        work = "trial"
        if step == "restore":
            trial = end_work(store, work_of(store, bet, "trial"), "merged", base="main")
            store.save_run(trial)
            bets.review(store, store.project(key) or project_of(key), say=say)
            bets.end_trial(store, bet.id, say=say)
            work = "removal"
        run = end_work(
            store,
            work_of(store, bets.get(store, bet.id) or bet, work),
            "review",
            host="github",
            repo="me/proj",
            pr={"number": 99},
        )
    before = bets.get(store, bet.id)
    monkeypatch.setattr(world.deps, "host", lambda: None)
    with pytest.raises(bets.Refused, match="bet_pull_unread"):
        await bet_steps.decide(world.folio, bet.id, step)
    held = bets.get(store, bet.id)
    assert held is not None and before is not None and held.stage == before.stage
    assert (store.run(run.id) or run).state == "review", "nothing moved"


async def test_a_steps_look_never_merges(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mode 3 lands a local run on a pass's look; a step's look only asks."""
    key = await confirmed(world, tmp_path, mode=3)
    _bet, run, _folder = local_prototype(world, key, mode=3)
    store = world.store
    landed: list[str] = []

    async def land(deps: Any, looked: Run) -> None:
        landed.append(looked.id)

    monkeypatch.setattr(review, "land_local", land)
    held = store.run(run.id)
    assert held is not None and held.mode == 3
    await review.look_now(world.deps, held)
    assert landed == [], "a step's look merges nothing"
    await review.look(world.deps, held)
    assert landed == [run.id], "where a pass's look would land it"


# ------------------------------------------------------------------ two steps at once


def at_once(calls: list[Any]) -> list[Any]:
    """Run ``calls`` in threads that start together; what each returned or raised."""
    import threading

    gate = threading.Barrier(len(calls))
    out: list[Any] = [None] * len(calls)

    def one(n: int) -> None:
        gate.wait()
        try:
            out[n] = calls[n]()
        except Exception as exc:  # noqa: BLE001  # broad-except: the test reads what each raised
            out[n] = exc

    threads = [threading.Thread(target=one, args=(n,)) for n in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return out


@pytest.mark.parametrize("round_", range(3))
def test_cases_written_at_once_never_pass_three(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch, round_: int
) -> None:
    import time

    real = bets._insert

    def slow(held: FolioStore, bet: bets.Bet) -> None:
        time.sleep(0.02)  # the others read the cases meanwhile, unless the store is locked
        real(held, bet)

    monkeypatch.setattr(bets, "_insert", slow)
    out = at_once([lambda n=n: opened(store, title=f"Case {n}") for n in range(6)])
    assert sum(isinstance(one, bets.Bet) for one in out) == 3
    refused = [str(one) for one in out if isinstance(one, bets.Refused)]
    assert refused == ["bet_too_many_cases"] * 3
    assert len(bets.bets(store, PROJECT, stages=("case",))) == 3


@pytest.mark.parametrize("round_", range(3))
def test_two_goes_at_once_take_one_bet_past_its_case(
    store: FolioStore, monkeypatch: pytest.MonkeyPatch, round_: int
) -> None:
    import time

    first, second = opened(store), opened(store, title="A second", switch="second_x")
    real = bets._busy

    def slow(held: FolioStore, bet: bets.Bet) -> None:
        real(held, bet)
        time.sleep(0.02)  # the other go reads the bets meanwhile, unless the store is locked

    monkeypatch.setattr(bets, "_busy", slow)
    out = at_once(
        [
            lambda: bets.go_prototype(store, first.id, say=say, in_force=None),
            lambda: bets.go_prototype(store, second.id, say=say, in_force=None),
        ]
    )
    assert sum(isinstance(one, bets.Bet) for one in out) == 1
    assert [str(one) for one in out if isinstance(one, bets.Refused)] == ["bet_one_at_a_time"]
    assert len(bets.bets(store, PROJECT, stages=bets.PAST_CASE)) == 1


# ------------------------------------------------------------------ what the routes answer


async def test_a_route_answers_a_body_that_is_no_case_and_an_unknown_step_before_any_check(
    world: World, tmp_path: Path
) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    client = person_client(world)
    bet = bets.open_case(world.store, key, "Week export", case())
    assert client.post(f"/api/folio/bets/{bet.id}/nope").status_code == 422
    many = case(services=[f"s{n}" for n in range(41)])
    assert client.post(f"/api/folio/projects/{key}/bets", json=many).status_code == 422
    assert client.put(f"/api/folio/bets/{bet.id}", json=many).status_code == 422
    forty = client.post(f"/api/folio/projects/{key}/bets", json=case(services=["a"] * 40))
    assert forty.status_code == 409, "forty pass the body; the case allows eight"


async def test_a_gone_project_has_no_bets_page_and_no_step(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=2)
    store, client = world.store, person_client(world)
    bet = bets.open_case(store, key, "Week export", case())
    store.mark_gone(set())
    project = store.project(key)
    assert project is not None and project.gone
    page = client.get(f"/api/folio/projects/{key}/bets")
    assert (page.status_code, page.json()["detail"]) == (404, "bet_no_project")
    for step in bets.STEPS:
        refused = client.post(f"/api/folio/bets/{bet.id}/{step}")
        assert (refused.status_code, refused.json()["detail"]) == (409, "bet_no_project"), step
