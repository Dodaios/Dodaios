"""Feature bets (#2359): a case, a prototype, a trial, then kept or removed by measured use.

The rules are tested on ``folio.db`` with the runs a bet's work would leave, and once end
to end: a project that is not on GitHub, the scripted coding agent of ``world.py`` and real
git, from the case to the removal of an unused trial and back. No model is asked and
nothing reaches the network.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import bets, review
from dodaios.folio.choice import Candidate
from dodaios.folio.context import BuildError
from dodaios.folio.loop import Folio
from dodaios.folio.store import FolioStore, Project, Proposal, Run
from dodaios.self_build import brain
from dodaios.ui.web.folio_routes import router
from tests.unit.self_build.code_sandbox import git, sandbox

from .world import FakeThread, World, make_world

PROJECT = "p1"
DAY = bets.DAY_MS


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
    for n in range(bets.MAX_CASES):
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
    bets.shelve(store, first.id)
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
    shelved, waiting = bets.shelve(store, bet.id)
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
    bets.shelve(store, kept.id)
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

    end_work(store, removal, "merged", base_sha="c" * 40, head="d" * 40, branch="dodaios/rm")
    bets.review(store, project_of(), say=say, stamp=deadline + 1)
    removed = bets.get(store, bet.id)
    assert removed is not None and removed.stage == "removed"
    assert {k: removed.result[k] for k in ("code", "count", "at_least", "days")} == {
        "code": "unused",
        "count": 1,
        "at_least": 2,
        "days": 7,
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
    assert kept.stage == "kept" and kept.result["code"] == "removal_withdrawn"
    assert work_of(store, bet, "removal").state == "superseded"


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
    bet, _trial = in_trial(store, opened(store))
    bets.review(store, project_of(), say=say, stamp=int(bet.data["trial"]["deadline_ms"]))
    first = work_of(store, bet, "removal")
    end_work(store, first, "failed")
    assert bets.review(store, project_of(), say=say)
    second = work_of(store, bet, "removal")
    assert second.id != first.id and second.state == "queued"
    end_work(store, second, "failed")
    bets.review(store, project_of(), say=say)
    waiting = bets.get(store, bet.id)
    assert waiting is not None and waiting.stage == "removing"
    assert waiting.data["removal"]["waits"] == "failed"
    assert work_of(store, waiting, "removal").id == second.id, "no third try by itself"
    assert not bets.review(store, project_of(), say=say)


def test_a_trial_that_was_not_built_is_shelved(store: FolioStore) -> None:
    bet = opened(store)
    ready_prototype(store, bet)
    bets.go_trial(store, bet.id, say=say)
    end_work(store, work_of(store, bet, "trial"), "failed")
    bets.review(store, project_of(), say=say)
    ended = bets.get(store, bet.id)
    assert ended is not None and ended.stage == "shelved"
    assert ended.result["code"] == "trial_not_built"


# ------------------------------------------------------------------ the charter


def test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses(store: FolioStore) -> None:
    needs = case(services=["Redis"])
    assert bets.charter_refusal(needs, None) == "bet_needs_charter"
    silent = {"principles": ["Plain files first."], "limits": ["Everything runs here."]}
    assert bets.charter_refusal(needs, silent) == "bet_service_not_allowed", (
        "the charter's silence is no yes"
    )
    allows = {"principles": ["The job queue runs on Redis."], "limits": [], "not": []}
    assert bets.charter_refusal(needs, allows) == ""
    forbids = {"principles": ["The job queue runs on Redis."], "limits": ["No redis server."]}
    assert bets.charter_refusal(needs, forbids) == "bet_crosses_limit"
    assert bets.charter_refusal(needs, {"not": ["A Redis admin tool."]}) == "bet_crosses_limit"
    assert bets.charter_refusal(case(), None) == "", "a case that needs nothing needs no charter"

    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.open_case(store, PROJECT, needs["title"], needs, in_force=forbids)
    bet = bets.open_case(store, PROJECT, needs["title"], needs)
    with pytest.raises(bets.Refused, match="bet_needs_charter"):
        bets.go_prototype(store, bet.id, say=say, in_force=None)
    with pytest.raises(bets.Refused, match="bet_service_not_allowed"):
        bets.go_prototype(store, bet.id, say=say, in_force=silent)
    assert bets.go_prototype(store, bet.id, say=say, in_force=allows).stage == "prototype"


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


def test_the_discovery_round_asks_the_bets_share_once_it_exists() -> None:
    """The discovery round of #2358 (``opportunities.py``) is not on this branch. Whichever of
    the two lands second wires it to ``may_discover`` and ``note_discovery``: from the moment
    the round is here, this fails until it asks the bets share and counts itself."""
    folio = Path(bets.__file__).parent
    if not (folio / "opportunities.py").exists():
        return
    callers = {
        call: [
            path.name
            for path in folio.glob("*.py")
            if path.name != "bets.py" and f"{call}(" in path.read_text(encoding="utf-8")
        ]
        for call in ("may_discover", "note_discovery")
    }
    assert all(callers.values()), f"a discovery round runs without the bets share: {callers}"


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
    assert bets.shares(store, PROJECT) == bets.DEFAULT_SHARES


def test_too_few_starts_are_said(store: FolioStore) -> None:
    shown = bets.shares_json(store, PROJECT, bets.now_ms())
    assert shown["too_few"] and shown["total"] == 0 and shown["needed"] == bets.SHARE_TOO_FEW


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
    bets.review(store, project, say=say, stamp=first + bets.READ_EVERY_MS)
    reading = bets.get(store, bet.id)
    assert reading is not None and reading.data["reading"]["count"] == 2
    (work / "most.py").write_text("week_export()\n", encoding="utf-8")
    git(work, "add", "most.py")
    git(work, "commit", "-m", "and once more")
    bets.review(store, project, say=say, stamp=first + 2 * bets.READ_EVERY_MS)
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

    shown = await bets.write_case(folio, key, case())
    bet_id = shown["id"]
    await world.folio.tick()
    assert store.runs() == [], "a case starts nothing, even in mode 3"

    # The person's go at the case: a prototype on its own branch, reviewed, never merged.
    await bets.decide(folio, bet_id, "prototype")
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
    page = (await bets.read(folio, key))["bets"][0]
    assert page["prototype"]["ready"] and page["prototype"]["branch"] == prototype.data["branch"]

    # The person's go before the trial: the prototype ends, its branch stays.
    await bets.decide(folio, bet_id, "trial")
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
        await bets.change_case(
            folio, bet_id, case(measure={"kind": "uses", "at_least": 1, "days": 7})
        )

    # Used once, not twice, within its days: its prepared removal runs.
    await world.folio.tick()
    landed = bets.get(store, bet_id)
    assert landed is not None and landed.data["trial"]["landed_ms"]
    await bets.use(folio, bet_id)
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
    await bets.decide(folio, bet_id, "restore")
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
    assert empty["shares"]["shares"] == bets.DEFAULT_SHARES and empty["shares"]["too_few"]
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
    assert bets.page(store, PROJECT)["past_case"] == {"open": 1, "of": 1}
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
    assert kept is not None and kept.stage == "kept" and kept.result["code"] == "removal_refused"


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
        bets.shelve(store, bet.id)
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
    bets.review(store, project, say=say, stamp=deadline + bets.READ_EVERY_MS)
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
        {"kind": "uses", "at_least": 2, "days": bets.MAX_TRIAL_DAYS + 1},
        {"kind": "uses", "at_least": bets.MAX_AT_LEAST + 1, "days": 7},
        {"kind": "uses", "at_least": 2, "days": bets.MIN_TRIAL_DAYS - 1},
    ],
)
def test_a_trial_is_one_to_two_months_long_at_most(store: FolioStore, measure: Any) -> None:
    with pytest.raises(bets.Refused, match="bet_measure"):
        opened(store, measure=measure)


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
    forbids = {"principles": ["Plain files first."], "limits": ["No redis server, ever."]}
    bet = opened(store)
    bets.go_prototype(store, bet.id, say=say, in_force=forbids)
    end_work(store, work_of(store, bet, "prototype"), "review", branch="dodaios/p")
    with_redis = case(services=["Redis"])
    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force=forbids)
    with pytest.raises(bets.Refused, match="bet_service_not_allowed"):
        bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force={"limits": []})
    with pytest.raises(bets.Refused, match="bet_needs_charter"):
        bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force=None)
    assert (bets.get(store, bet.id) or bet).case["services"] == []

    allows = {"principles": ["The job queue runs on Redis."], "limits": []}
    assert bets.edit_case(store, bet.id, with_redis["title"], with_redis, in_force=allows)
    later = {**allows, "limits": ["No redis server, ever."]}
    with pytest.raises(bets.Refused, match="bet_crosses_limit"):
        bets.go_trial(store, bet.id, say=say, in_force=later)
    with pytest.raises(bets.Refused, match="bet_needs_charter"):
        bets.go_trial(store, bet.id, say=say, in_force=None)
    assert (bets.get(store, bet.id) or bet).stage == "prototype"
    assert bets.go_trial(store, bet.id, say=say, in_force=allows)[0].stage == "trial"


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
        bets.shelve(store, bet.id)  # the person, on another thread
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
    later = now + bets.SHARE_WINDOW_MS + 1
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
    bets.review(store, project, say=say, stamp=first + bets.READ_EVERY_MS)
    assert (bets.get(store, bet.id) or bet).data["reading"]["count"] == 0

    pushed("use.py", "from week import week_export\nweek_export()\n")
    bets.review(store, project, say=say, stamp=first + 2 * bets.READ_EVERY_MS)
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
    shown = await bets.write_case(world.folio, key, case(title=title) if title else case())
    await bets.decide(world.folio, shown["id"], "prototype")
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
    await bets.decide(folio, bet_id, "trial")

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
    second = await bets.write_case(folio, key, case(title="Export a month"))
    assert (await bets.decide(folio, second["id"], "prototype"))["stage"] == "prototype"


async def test_a_prototype_kept_for_the_trial_is_never_settled_as_closed(
    world: World, tmp_path: Path
) -> None:
    """A pass that read the run in review before the go settles nothing afterwards."""
    key = await confirmed(world, tmp_path, mode=2)
    bet_id, prototype = await prototype_in_review(world, key)
    stale = world.store.run(prototype.id)
    assert stale is not None
    await bets.decide(world.folio, bet_id, "trial")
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
    await bets.close_prototype(world.deps, store.run(run.id))
    assert host.pulls[pull.number].state == "CLOSED"
    assert seen == ["stopped"], "the run is stopped before its pull request is closed"
    assert ("merge", pull.number) not in host.calls
    assert (store.proposal(proposal.id) or proposal).state == "superseded"


async def test_a_trial_is_approved_and_merged_in_mode_one(world: World, tmp_path: Path) -> None:
    key = await confirmed(world, tmp_path, mode=1)
    store, folio = world.store, world.folio
    bet_id, prototype = await prototype_in_review(world, key)
    await bets.decide(folio, bet_id, "trial")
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

    second = await bets.write_case(folio, key, case(title="Export a month"))
    await bets.decide(folio, second["id"], "prototype")
    later = bets.get(store, second["id"])
    assert later is not None
    prompt = work_of(store, later, "prototype").prompt
    assert branch not in prompt and "still exist" not in prompt
