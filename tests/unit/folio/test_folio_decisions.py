"""The decision log (#2347): every run Folio chose by itself, with what it could have chosen."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import decisions, loop, record
from dodaios.folio.choice import Candidate, Choice, choose
from dodaios.folio.decisions import Decision, DecisionLog
from dodaios.folio.store import FolioStore, Goal, Project, Proposal, Run, now_ms

from .test_folio_runs import only_run, ready
from .world import FakeThread, World, make_world

ONE = Project(key="one", folder="/one")
TWO = Project(key="two", folder="/two")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def offer(
    ident: str,
    ran: str = "",
    *,
    project: Project = ONE,
    place: int = 0,
    source: str = "scout",
    level: int = 1,
    size: str = "small",
    at: int = 0,
) -> Candidate:
    """A candidate whose kind of work (its own) had runs that ended as ``ran`` says, the
    newest first: ``c`` clean, ``x`` corrected, ``r`` closed, ``f`` failed, ``d`` declined."""
    names = {"c": "clean", "x": "corrected", "r": "closed", "f": "failed", "d": "declined"}
    proposal = Proposal(
        id=ident,
        project=project.key,
        source=source,
        kind=ident,
        title=f"Work {ident}",
        prompt="Do it.",
        level=level,
        size=size,
        created_ms=at,
    )
    cell = None
    if ran:
        cell = record.Cell(
            source=source,
            kind=ident,
            level=level,
            outcomes=tuple(names[mark] for mark in ran),
            ended_ms=tuple(900 - n for n in range(len(ran))),
        )
    return Candidate(proposal, project, cell, place)


def decide(
    store: FolioStore,
    log: DecisionLog,
    among: list[Candidate],
    picked: str = "",
    *,
    lot: bool = False,
    at: int = 1_000,
) -> Run:
    """Start a run as Folio's loop does and write the decision down: Folio's own rule picks
    unless ``picked`` names the proposal (``lot``: drawn by lot, the run marked so)."""
    chosen = choose(among)
    assert chosen is not None
    if picked:
        found = next(c for c in among if c.proposal.id == picked)
        chosen = Choice(found.proposal, found.project, "lot" if lot else "order", {"n": 1})
    chosen = replace(chosen, among=tuple(among), at_ms=at)
    run = store.open_run(chosen.proposal, 2)
    if lot:
        store.save_run(run, explored=True)
    assert log.record(chosen, run) is not None
    return run


def end(store: FolioStore, run: Run, how: str) -> None:
    if how in ("clean", "corrected"):
        store.save_run(run, state="merged", stage="done", corrected=how == "corrected")
    else:
        store.save_run(run, state=how, stage="done")


# ------------------------------------------------------------------ in Folio's own pass


def _declines(thread: FakeThread, sid: str, turn: str) -> None:
    thread.say(sid, turn, "The project does this already. Nothing was changed.")


async def test_a_decision_is_written_for_every_self_started_run_and_none_the_person_sealed(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    first = world.store.proposals(project=key)[0]
    idea = world.store.add_proposal(
        Proposal(id="", project=key, source="idea", kind="test", title="A test", prompt="p")
    )
    assert idea is not None

    world.thread.script = [_declines]
    await world.folio.tick()
    await world.finish_runs()
    (decision,) = world.folio.decisions.decisions(key)
    started = world.store.proposal(first.id)
    assert started is not None and started.state == "declined"
    assert (decision.proposal, decision.run, decision.project) == (first.id, started.run, key)
    assert (decision.reason, decision.lot, decision.opened) == ("new", False, 0)
    assert {item.proposal for item in decision.offered} == {first.id, idea.id}
    assert [goal["kind"] for goal in decision.goals] == ["level"], "the goal the pass opened"
    assert decision.outcome == "", "the next pass attaches how it ended"

    assert world.folio.learn() is not None
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.outcome, decision.known) == ("declined", True)

    # What the person sealed starts first, and is not Folio's choice: nothing is written.
    await world.folio.seal(idea.id)
    world.thread.script = [_declines]
    await world.folio.tick()
    await world.finish_runs()
    sealed = world.store.proposal(idea.id)
    assert sealed is not None and sealed.run
    assert world.store.journal(sealed.run)[0]["text"] == "Started because you approved it."
    assert [d.run for d in world.folio.decisions.decisions()] == [started.run]


@pytest.mark.parametrize("became", ["off", "gone", "quiet"])
async def test_a_run_gets_its_outcome_whatever_became_of_its_project(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, became: str
) -> None:
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    world.thread.script = [_declines]
    await world.folio.tick()
    # While the run Folio chose is under way, the person switches Folio off for the
    # project, or the project leaves the library, or it falls quiet and gets blocked.
    if became == "off":
        await world.folio.set_project(key, choice="off")
    elif became == "gone":
        world.store.mark_gone(set())
    else:
        was = world.store.project(key)
        assert was is not None
        world.store.sync_project(
            key,
            folder=was.folder,
            name=was.name,
            repo=was.repo,
            active=False,
            activity={},
            blocked="not a git repository",
            has_tests=was.has_tests,
        )
    await world.finish_runs()
    project = world.store.project(key)
    assert project is not None and not (project.enabled and not project.blocked), became
    (decision,) = world.folio.decisions.decisions(key)
    run = world.store.run(decision.run)
    assert run is not None and run.state == "declined"
    assert decision.outcome == "", "nothing has read how it ended yet"

    world.folio.learn()
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.outcome, decision.known) == ("declined", True)


# The tests below run in the static gates' light environment (the folio-mutants gate judges
# its mutants by them): no coding run reaches a coding agent, so nothing needs the coding
# threads' own store (aiosqlite) that the gate does not install.


async def test_the_pass_writes_down_the_run_it_starts_before_a_coding_agent_is_asked(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no coding agent free, the run Folio chose by itself is held before it reaches
    one, and its decision is written all the same; the run the person sealed leaves none."""
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    world.seat = None
    first = world.store.proposals(project=key)[0]
    idea = world.store.add_proposal(
        Proposal(id="", project=key, source="idea", kind="test", title="A test", prompt="p")
    )
    assert idea is not None
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "stopped" and world.thread.sent == [], "held before any coding agent"
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.run, decision.proposal, decision.project) == (run.id, first.id, key)
    assert (decision.reason, decision.lot, decision.opened) == ("new", False, 0)
    assert {item.proposal for item in decision.offered} == {first.id, idea.id}
    assert decision.outcome == ""
    world.folio.learn()
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.outcome, decision.known) == (decisions.STOPPED, False)

    # What the person sealed starts first, and is not Folio's choice: nothing is written.
    await world.folio.seal(idea.id)
    await world.folio.pause(False)  # the person says carry on: the hold for a seat ends
    await world.folio.tick()
    await world.finish_runs()
    sealed = world.store.proposal(idea.id)
    assert sealed is not None and sealed.run and sealed.run != run.id
    assert world.store.journal(sealed.run)[0]["text"] == "Started because you approved it."
    assert [d.run for d in world.folio.decisions.decisions()] == [run.id]


@pytest.mark.parametrize("became", ["off", "gone", "quiet", "blocked"])
async def test_a_pass_settles_every_waiting_decision_whatever_became_of_its_project(
    world: World, tmp_path: Path, became: str
) -> None:
    """The run of a decision ends after its project was switched off, left the library, fell
    quiet or got blocked: the next pass attaches how it ended all the same."""
    key = await ready(world, tmp_path, mode=2)
    project = world.store.project(key)
    assert project is not None and project.enabled and not project.blocked
    proposal = world.store.proposals(project=key)[0]
    among = (Candidate(proposal, project, None, 0),)
    chosen = choose(list(among))
    assert chosen is not None
    run = world.store.open_run(proposal, project.mode)
    assert world.folio.decisions.record(replace(chosen, among=among, at_ms=now_ms()), run)
    if became == "off":
        await world.folio.set_project(key, choice="off")
    elif became == "gone":
        world.store.mark_gone(set())
    else:
        world.store.sync_project(
            key,
            folder=project.folder,
            name=project.name,
            repo=project.repo,
            active=became == "blocked",
            activity={},
            blocked="not a git repository" if became == "blocked" else "",
            has_tests=project.has_tests,
        )
    world.store.save_run(run, state="declined", stage="done")
    now = world.store.project(key)
    assert now is not None and not (now.enabled and not now.blocked), became
    assert now.blocked if became == "blocked" else not now.blocked, became
    assert world.store.projects(include_gone=True) == [now], "no other project's pass settles it"
    world.folio.learn()
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.outcome, decision.known) == ("declined", True)


# ------------------------------------------------------------------ replay


def test_replay_of_the_current_rule_agrees_with_itself_on_every_decision(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    fixtures = [
        [offer("a", "ccf"), offer("b", "c"), offer("c")],  # new
        [offer("a", "ccf"), offer("b", "c")],  # fewest
        [offer("a", "cccc"), offer("b", "cfcf", source="idea", at=9)],  # uncertain
        [offer("a", "ccccc"), offer("b", "cfcfcfc")],  # unmastered
        [offer("a", "ccccc"), offer("b", "fcccc", at=5)],  # mastered
        [offer("d", "cf", source="idea", at=2), offer("e", "fc", source="idea", at=1)],  # order
        [offer("f", "cf", project=TWO, place=1), offer("g", "fc", at=7)],  # the project first
        [offer("h", "xrd")],  # only
    ]
    for among in fixtures:
        decide(store, log, among)
    stored = log.decisions()
    assert len(stored) == len(fixtures)
    assert {d.reason for d in stored} == {
        "new",
        "fewest",
        "uncertain",
        "unmastered",
        "mastered",
        "order",
        "only",
    }
    assert all(decisions.current(d) == d.proposal for d in stored)
    counted = log.replay(decisions.current)
    assert (counted["rule"]["decisions"], counted["rule"]["same"]) == (8, 8)
    assert counted["rule"]["agree"] == 8, "Folio's own decisions drew no lot"
    assert counted["lot"]["decisions"] == 0


def test_replay_of_another_rule_counts_as_expected_with_the_drawn_runs_apart(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)

    def oldest(decision: Decision) -> str | None:
        """Another rule: the proposal that waited longest."""
        return min(decision.offered, key=lambda item: item.created_ms).proposal

    picks = [
        # (offered, picked, drawn by lot, how its run ended)
        ([offer("a", at=1), offer("b", at=2)], "b", False, "clean"),
        ([offer("c", at=3), offer("d", at=4)], "c", False, "failed"),
        ([offer("e", at=5), offer("f", at=6)], "e", False, "building"),
        ([offer("g", at=7), offer("h", at=8), offer("i", at=9)], "g", True, "clean"),
        ([offer("j", at=10), offer("k", at=11)], "k", True, "corrected"),
        ([offer("l", at=12), offer("m", at=13)], "l", True, "stopped"),
        ([offer("n", at=14)], "n", False, "declined"),
    ]
    for among, picked, lot, how in picks:
        run = decide(store, log, among, picked, lot=lot)
        if how != "building":
            end(store, run, how)
    assert log.settle() == 6

    nothing = dict.fromkeys(record.OUTCOMES, 0)
    counted = log.replay(oldest)
    assert counted["rule"] == {
        "decisions": 4,
        "same": 3,
        "agree": 3,
        "runs": 2,
        "known": 2,
        "outcomes": nothing | {"failed": 1, "declined": 1},
        "too_few": True,
    }
    # The one run of the lot it agrees with and that ended was drawn among three: it
    # stands for three of the lot's decisions.
    assert counted["lot"] == {
        "decisions": 3,
        "same": 2,
        "agree": 2,
        "runs": 1,
        "known": 3,
        "outcomes": nothing | {"clean": 3},
        "too_few": True,
    }
    assert decisions.replay(oldest, log.decisions("one")) == counted
    assert log.replay(oldest, project="two")["rule"]["decisions"] == 0


def test_a_replay_says_too_few_until_enough_runs_it_agrees_with_have_ended(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    runs = [decide(store, log, [offer(f"p{n}")]) for n in range(decisions.KNOWN_FROM)]
    for run in runs[1:]:
        end(store, run, "clean")
    log.settle()
    counted = log.replay()["rule"]
    # Every decision agrees, but one run is still under way: the runs of known end count.
    assert (counted["agree"], counted["runs"]) == (decisions.KNOWN_FROM, decisions.KNOWN_FROM - 1)
    assert counted["too_few"] is True
    end(store, runs[0], "clean")
    log.settle()
    counted = log.replay()["rule"]
    assert counted["known"] == counted["runs"] == decisions.KNOWN_FROM
    assert counted["outcomes"]["clean"] == decisions.KNOWN_FROM
    assert counted["too_few"] is False


def test_the_lot_counts_each_run_for_the_proposals_it_was_drawn_among(tmp_path: Path) -> None:
    """A rule agrees with a draw among ``k`` one time in ``k``: unweighted, the decisions with
    few alternatives would weigh more than their share."""
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)

    def first(decision: Decision) -> str | None:
        """Another rule: the first proposal offered."""
        return decision.offered[0].proposal if decision.offered else None

    # Ten draws among ten, two among two, each draw a different proposal: the rule agrees
    # with one of each kind. Its picks end clean wherever ten were offered and fail
    # wherever two were, so over the lot's twelve decisions it would end ten clean.
    for k, how in ((10, "clean"), (2, "failed")):
        for drawn in range(k):
            among = [offer(f"k{k}d{drawn}o{n}", "c") for n in range(k)]
            end(store, decide(store, log, among, among[drawn].proposal.id, lot=True), how)
    assert log.settle() == 12
    nothing = dict.fromkeys(record.OUTCOMES, 0)
    counted = log.replay(first)
    assert counted["lot"] == {
        "decisions": 12,
        "same": 2,
        "agree": 2,
        "runs": 2,
        "known": 12,
        "outcomes": nothing | {"clean": 10, "failed": 2},
        "too_few": True,
    }
    assert counted["rule"]["decisions"] == 0
    # Folio's rule is not a draw: each run stands for itself.
    assert decisions.weight(replace(log.decisions()[0], lot=False)) == 1


def test_a_rule_that_draws_the_logged_lot_again_is_judged_by_what_it_picks_without_it(
    tmp_path: Path,
) -> None:
    """Seeded as the logged lot was, a rule with a lot of its own agrees with every draw, and
    counted ``k`` times each its runs would end as no rule's would. So it is judged on the
    choice it makes without a lot (the seed withheld), weighed as any other rule; that it
    reproduces every draw is counted apart."""
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    #: The logged lot: per seed (the runs opened before), the place of the proposal drawn.
    drawn: dict[int, int] = {}

    def redraw(decision: Decision) -> str | None:
        """Another rule, with a lot seeded as Folio's: the same draw again; with no seed, no
        lot: the first proposal offered."""
        if not decision.offered:
            return None
        place = drawn[decision.seed] if decision.seed is not None else 0
        return decision.offered[place].proposal

    # As in the test above: the first proposal ends clean wherever ten were offered and
    # fails wherever two were, so without its lot the rule would end ten of the twelve clean.
    for k, how in ((10, "clean"), (2, "failed")):
        for place in range(k):
            drawn[store.runs_since(0)] = place
            among = [offer(f"k{k}d{place}o{n}", "c") for n in range(k)]
            end(store, decide(store, log, among, among[place].proposal.id, lot=True), how)
    assert log.settle() == 12
    stored = log.decisions()
    assert [d.seed for d in stored] == [d.opened for d in stored] == list(range(11, -1, -1))
    assert sorted(drawn) == list(range(12))
    assert all(replace(d, seedless=True).seed is None for d in stored)
    assert all(redraw(d) == d.proposal for d in stored), "given the seed, it draws the same"
    nothing = dict.fromkeys(record.OUTCOMES, 0)
    assert log.replay(redraw)["lot"] == {
        "decisions": 12,
        "same": 12,
        "agree": 2,
        "runs": 2,
        "known": 12,
        "outcomes": nothing | {"clean": 10, "failed": 2},
        "too_few": True,
    }


# ------------------------------------------------------------------ what is stored


def _goal(project: str, subject: str) -> Goal:
    return Goal(
        id="",
        project=project,
        kind="source",
        subject=subject,
        metric="bad_proposals",
        target=1,
        span=4,
        unit="proposals",
    )


def test_a_decision_rebuilds_the_candidates_the_rule_was_given(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    among = [
        offer("a", "cxrfdc", at=5, level=2, size="medium"),
        offer("b", project=TWO, place=1, source="issue", at=3),
    ]
    goal = store.open_goal(_goal("two", "issue"))
    # The open goals of every project offered, the chosen one's or not; never one that has
    # ended (it would be rebuilt as open), never one of a project nothing was offered from.
    mine = store.open_goal(_goal("one", "scout"))
    met = store.open_goal(_goal("one", "idea"))
    store.settle_goal(met, "met", {}, 2_000)
    store.open_goal(_goal("three", "scout"))
    decide(store, log, among, at=4_242)
    (decision,) = log.decisions()
    assert decision.proposal == "b", "the chosen proposal is the other project's"
    assert decision.at_ms == 4_242
    assert {row["id"] for row in decision.goals} == {goal.id, mine.id}
    rebuilt = decision.candidates()
    for was, now in zip(among, rebuilt, strict=True):
        assert (now.proposal.id, now.project.key, now.place) == (
            was.proposal.id,
            was.project.key,
            was.place,
        )
        assert (now.proposal.source, now.proposal.kind, now.proposal.level) == (
            was.proposal.source,
            was.proposal.kind,
            was.proposal.level,
        )
        assert (now.proposal.size, now.proposal.created_ms) == (
            was.proposal.size,
            was.proposal.created_ms,
        )
        assert (now.settled, now.mastered) == (was.settled, was.mastered)
        assert (now.cell.outcomes if now.cell else ()) == (was.cell.outcomes if was.cell else ())
    cell = rebuilt[0].cell
    assert cell is not None and cell.outcomes == (
        "clean",
        "corrected",
        "closed",
        "failed",
        "declined",
        "clean",
    )
    assert cell.ended_ms == (900,), "when the newest run ended"
    assert rebuilt[1].cell is None, "no run of that kind of work has ended"
    assert decision.offered[0].counts() == {
        "settled": 6,
        "clean": 2,
        "corrected": 1,
        "closed": 1,
        "failed": 1,
        "declined": 1,
    }
    held = next(g for g in decision.open_goals() if g.project == "two")
    assert (held.id, held.project, held.kind, held.subject, held.metric) == (
        goal.id,
        "two",
        "source",
        "issue",
        "bad_proposals",
    )
    assert (held.target, held.span, held.unit, held.state) == (1, 4, "proposals", "open")


def test_a_decision_holds_its_reason_and_the_runs_opened_before(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    store.open_run(offer("before").proposal, 2)  # a run Folio did not choose (a seal)
    decide(store, log, [offer("a", "cc"), offer("b", "c")])
    decide(store, log, [offer("c")], "c", lot=True)
    newest, oldest = log.decisions()
    assert (oldest.reason, oldest.fields, oldest.opened) == ("fewest", {"n": 1}, 1)
    assert (newest.reason, newest.fields, newest.opened, newest.lot) == ("lot", {"n": 1}, 2, True)


def test_how_a_run_ended_is_attached_once_it_has(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    runs = {
        how: decide(store, log, [offer(how)])
        for how in ("clean", "corrected", "closed", "failed", "declined", "stopped", "review")
    }
    assert log.settle() == 0, "nothing has ended yet"
    for how, run in runs.items():
        if how != "review":
            end(store, run, how)
        else:
            store.save_run(run, state="review", stage="review")
    assert log.settle() == 6
    by_run = {d.run: d for d in log.decisions()}
    for how, run in runs.items():
        want = "" if how == "review" else how
        assert by_run[run.id].outcome == want, how
        assert by_run[run.id].known == (how in record.OUTCOMES)
    assert by_run[runs["failed"].id].ended_ms == (store.run(runs["failed"].id) or run).updated_ms
    assert log.settle() == 0, "an outcome is attached once"
    end(store, runs["review"], "clean")
    assert log.settle() == 1


def test_the_log_keeps_a_stated_number_per_project_and_drops_the_oldest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decisions, "KEEP", 3)
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    ones = [decide(store, log, [offer(f"o{n}")]).id for n in range(5)]
    twos = [decide(store, log, [offer(f"t{n}", project=TWO)]).id for n in range(2)]
    assert [d.run for d in log.decisions("one")] == ones[:1:-1], "the newest three, newest first"
    assert [d.run for d in log.decisions("two")] == twos[::-1]
    assert len(log.decisions()) == 5


def test_no_private_text_is_stored(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    secrets = ("SECRET-TITLE", "SECRET-PROMPT", "SECRET-WHY", "SECRET-EVIDENCE", "SECRET-NOTE")
    stored = []
    for n in range(2):
        added = store.add_proposal(
            Proposal(
                id="",
                project="one",
                source="scout",
                kind=f"k{n}",
                title=f"{secrets[0]} {n}",
                prompt=secrets[1],
                why=secrets[2],
                hypothesis=secrets[2],
                measure=secrets[2],
                objection=secrets[2],
                evidence=[secrets[3]],
                note=secrets[4],
                dedupe=f"d{n}",
            )
        )
        assert added is not None
        stored.append(Candidate(added, ONE, None, 0))
    run = decide(store, log, stored)
    store.save_run(run, state="failed", stage="done", note=secrets[4], summary=secrets[1])
    log.settle()
    conn, lock = store.database()
    with lock:
        rows = conn.execute("SELECT * FROM decisions").fetchall()
    text = repr(rows)
    assert rows and not [secret for secret in secrets if secret in text]


def test_reading_an_empty_or_damaged_log(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    assert log.decisions() == [] and log.settle() == 0
    empty: dict[str, Any] = log.replay()
    assert empty["rule"]["decisions"] == 0 and empty["rule"]["too_few"] is True
    decide(store, log, [offer("a")])
    conn, lock = store.database()
    with lock:
        conn.execute("UPDATE decisions SET offered = 'not json', goals = '{}'")
        conn.commit()
    (decision,) = log.decisions()
    assert decision.offered == () and decision.goals == ()
    assert decisions.current(decision) is None, "with nothing offered, no rule picks anything"
