"""The decision log (#2347): every run Folio chose by itself, with what it could have chosen."""

from __future__ import annotations

import itertools
import random
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dodaios.folio import choice, decisions, loop, record
from dodaios.folio import store as store_mod
from dodaios.folio.choice import Candidate, Choice, choose
from dodaios.folio.decisions import Decision, DecisionLog
from dodaios.folio.store import FolioStore, Goal, Project, Proposal, Run, now_ms

from .test_folio_runs import only_run, ready
from .world import FakeThread, World, make_world

ONE = Project(key="one", folder="/one")
TWO = Project(key="two", folder="/two")
DAY = 86_400_000
#: Every reason Folio's rule gives for a run it chose by itself (#2346).
REASONS = {
    "lot",
    "goal_level",
    "goal_source",
    "goal_nudges",
    "only",
    "new",
    "fewest",
    "order",
    *(name for name in choice.STANDINGS if name not in ("new", "learning")),
    *choice.LEARNING_REASONS,
}
_MARKS = {"c": "clean", "x": "corrected", "r": "closed", "f": "failed", "d": "declined"}
_MARK_OF = {name: mark for mark, name in _MARKS.items()}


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
    kind: str = "",
    level: int = 1,
    size: str = "small",
    at: int = 0,
    last: int = 900,
) -> Candidate:
    """A candidate whose kind of work (``kind``, else its own) had runs that ended as
    ``ran`` says, the newest first, the newest at ``last``: ``c`` clean, ``x`` corrected,
    ``r`` closed, ``f`` failed, ``d`` declined."""
    proposal = Proposal(
        id=ident,
        project=project.key,
        source=source,
        kind=kind or ident,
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
            kind=kind or ident,
            level=level,
            outcomes=tuple(_MARKS[mark] for mark in ran),
            ended_ms=tuple(last - n for n in range(len(ran))),
        )
    return Candidate(proposal, project, cell, place)


def _goal(project: str, kind: str, subject: str, *, state: str = "open") -> Goal:
    metric = {"level": "clean_runs", "source": "bad_proposals"}.get(kind, "median_nudges")
    return Goal(
        id=f"{project}-{kind}-{subject}",
        project=project,
        kind=kind,
        subject=subject,
        metric=metric,
        target=1,
        span=4,
        unit="runs" if kind != "source" else "proposals",
        state=state,
    )


def decide(
    store: FolioStore,
    log: DecisionLog,
    among: list[Candidate],
    picked: str = "",
    *,
    lot: bool = False,
    at: int = 1_000,
    goals: tuple[Goal, ...] = (),
    seed: int | None = None,
) -> Run:
    """Start a run as Folio's loop does and write the decision down: Folio's own rule picks
    unless ``picked`` names the proposal (``lot``: drawn by lot). The run is marked
    ``explored`` when it was drawn."""
    chosen = choose(among, goals=goals, now=at, seed=seed)
    assert chosen is not None
    if picked:
        found = next(c for c in among if c.proposal.id == picked)
        reason = "lot" if lot else "order"
        chosen = Choice(found.proposal, found.project, reason, {"n": len(among)}, explored=lot)
    chosen = replace(chosen, among=tuple(among), goals=goals, at_ms=at, seed=seed)
    run = store.open_run(chosen.proposal, 2)
    if chosen.explored:
        store.save_run(run, explored=True)
    assert log.record(chosen, run) is not None
    return run


def end(store: FolioStore, run: Run, how: str) -> None:
    if how in ("clean", "corrected"):
        store.save_run(run, state="merged", stage="done", corrected=how == "corrected")
    else:
        store.save_run(run, state=how, stage="done")


def made(decision: Decision) -> tuple[str, str, dict[str, Any], bool]:
    return decision.proposal, decision.reason, decision.fields, decision.lot


def remade(decision: Decision) -> tuple[str, str, dict[str, Any], bool] | None:
    """Folio's rule run again on what ``decision`` stored: the same, all of it."""
    again = decisions.rechoose(decision)
    if again is None:
        return None
    return again.proposal.id, again.reason, again.fields, again.explored


# ------------------------------------------------------------------ in Folio's own pass


def _declines(thread: FakeThread, sid: str, turn: str) -> None:
    thread.say(sid, turn, "The project does this already. Nothing was changed.")


def _logged_as_chosen(world: World, decision: Decision, before: int) -> None:
    """``decision`` is the choice of its run as the pass made it: the run, its first journal
    line, its mark, the moment, the goals open then, the seed and the rule's own pick."""
    run = world.store.run(decision.run)
    assert run is not None
    assert world.store.proposal(decision.proposal) is not None
    assert run.proposal == decision.proposal and run.project == decision.project
    said = world.folio.deps.say(f"choice.{decision.reason}", **decision.fields)
    assert world.store.journal(run.id)[0]["text"] == said, "the reason the journal gives"
    assert decision.lot == bool(run.data.get("explored")) == (decision.reason == "lot")
    assert before <= decision.at_ms <= run.started_ms, "the moment of the choice"
    open_goals = world.store.goals(decision.project, states=("open",))
    assert {g["id"] for g in decision.goals} == {g.id for g in open_goals}
    assert all(g["state"] == "open" for g in decision.goals)
    assert remade(decision) == made(decision), "Folio's rule, given what was stored"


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
    before = now_ms()
    await world.folio.tick()
    await world.finish_runs()
    (decision,) = world.folio.decisions.decisions(key)
    started = world.store.proposal(decision.proposal)
    assert started is not None and started.state == "declined" and started.run == decision.run
    assert decision.project == key and decision.seeded == 0, "no run had opened before"
    assert {item.proposal for item in decision.offered} == {first.id, idea.id}
    assert [goal["kind"] for goal in decision.goals] == ["level"], "the goal the pass opened"
    _logged_as_chosen(world, decision, before)
    assert decision.outcome == "", "the next pass attaches how it ended"

    assert world.folio.learn() is not None
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.outcome, decision.known) == ("declined", True)

    # What the person sealed starts first, and is not Folio's choice: nothing is written.
    other = idea if started.id == first.id else first
    await world.folio.seal(other.id)
    world.thread.script = [_declines]
    await world.folio.tick()
    await world.finish_runs()
    sealed = world.store.proposal(other.id)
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


async def _held_pass(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """One project at mode 2 with two proposals, and a pass with no coding agent free: the
    run Folio chose is held before it reaches one. The project's key."""
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    world.seat = None
    idea = world.store.add_proposal(
        Proposal(id="", project=key, source="idea", kind="test", title="A test", prompt="p")
    )
    assert idea is not None
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "stopped" and world.thread.sent == [], "held before any coding agent"
    return key


async def test_the_pass_writes_down_the_run_it_starts_before_a_coding_agent_is_asked(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no coding agent free, the run Folio chose by itself is held before it reaches
    one, and its decision is written all the same; the run the person sealed leaves none."""
    before = now_ms()
    key = await _held_pass(world, tmp_path, monkeypatch)
    run = only_run(world)
    offered = {p.id for p in world.store.proposals(project=key)}
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.run, decision.project, decision.seeded) == (run.id, key, 0)
    assert {item.proposal for item in decision.offered} == offered
    _logged_as_chosen(world, decision, before)
    assert decision.outcome == ""
    world.folio.learn()
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.outcome, decision.known) == (decisions.STOPPED, False)

    # What the person sealed starts first, and is not Folio's choice: nothing is written.
    other = next(p for p in world.store.proposals(project=key) if p.id != decision.proposal)
    await world.folio.seal(other.id)
    await world.folio.pause(False)  # the person says carry on: the hold for a seat ends
    await world.folio.tick()
    await world.finish_runs()
    sealed = world.store.proposal(other.id)
    assert sealed is not None and sealed.run and sealed.run != run.id
    assert world.store.journal(sealed.run)[0]["text"] == "Started because you approved it."
    assert [d.run for d in world.folio.decisions.decisions()] == [run.id]


async def test_a_run_the_pass_draws_by_lot_is_logged_as_drawn(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every start drawn by lot (``LOT_ONE_IN`` of 1): the decision says so as the run's mark
    does, keeps the seed the lot drew with, and the replay counts it with the lot's."""
    monkeypatch.setattr(choice, "LOT_ONE_IN", 1)
    before = now_ms()
    key = await _held_pass(world, tmp_path, monkeypatch)
    (decision,) = world.folio.decisions.decisions(key)
    assert (decision.reason, decision.lot, decision.seeded) == ("lot", True, 0)
    assert decision.fields == {"n": 2}
    _logged_as_chosen(world, decision, before)
    counted = world.folio.decisions.replay()
    assert (counted["lot"]["decisions"], counted["lot"]["same"]) == (1, 1)
    assert counted["rule"]["decisions"] == 0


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


# ------------------------------------------------------------------ what the rule read


_ENDS = st.one_of(
    st.sampled_from(
        (0, choice.LOOK_AGAIN_MS - 1, choice.LOOK_AGAIN_MS, record.REST_MS - 1, record.REST_MS)
    ),
    st.integers(0, 40 * DAY),
)
_RECORDS = st.one_of(
    st.lists(st.sampled_from(record.OUTCOMES), max_size=24),
    # Mastered, then slipping: losing ground, due, or no longer either.
    st.builds(
        lambda newest, window, older: newest + ["clean", *window] + older,
        st.lists(st.sampled_from(record.OUTCOMES), max_size=6),
        st.permutations(["clean", "clean", "clean", "failed"]),
        st.lists(st.sampled_from(record.OUTCOMES), max_size=14),
    ),
    # Flat: long, and moving little either way.
    st.lists(st.sampled_from(("clean", "failed")), min_size=10, max_size=24),
    st.lists(st.just("declined"), min_size=1, max_size=4),
)


@st.composite
def _choices(draw: st.DrawFn) -> tuple[list[Candidate], tuple[Goal, ...], int, int | None]:
    """What Folio's rule may be given: one to six proposals of two projects, of kinds with
    any record (the same kind name at another level or from another source too), open
    goals of any kind, a moment and a seed."""
    now = draw(st.integers(41 * DAY, 80 * DAY))
    among: list[Candidate] = []
    for n in range(draw(st.integers(1, 6))):
        project = draw(st.sampled_from((ONE, TWO)))
        outcomes = "".join(_MARK_OF[name] for name in draw(_RECORDS))
        among.append(
            offer(
                f"p{n}",
                outcomes,
                project=project,
                place=0 if project is ONE else 1,
                source=draw(st.sampled_from(("issue", "scout", "signal", "idea"))),
                kind=draw(st.sampled_from(("fix", "test", f"own{n}"))),
                level=draw(st.integers(1, 3)),
                size=draw(st.sampled_from(("small", "medium"))),
                at=draw(st.integers(0, 9)),
                last=now - draw(_ENDS),
            )
        )
    kinds = st.sampled_from(
        (("level", "1"), ("level", "2"), ("source", "scout"), ("source", "idea"), ("nudges", ""))
    )
    goals = tuple(
        _goal(project, kind, subject)
        for project, (kind, subject) in draw(
            st.lists(st.tuples(st.sampled_from(("one", "two")), kinds), max_size=3, unique=True)
        )
    )
    return among, goals, now, draw(st.none() | st.integers(0, 10_000))


@settings(max_examples=300, derandomize=True, database=None, deadline=None)
@given(_choices())
def test_a_stored_decision_gives_the_rule_all_it_read(
    given_rule: tuple[list[Candidate], tuple[Goal, ...], int, int | None],
) -> None:
    """The record of each kind of work as counts, its newest runs in order and when the
    newest ended, the open goals, the moment and the seed: written to ``folio.db`` and read
    back, the rule reads all of it as it did and makes the same choice, reason and lot."""
    among, goals, now, seed = given_rule
    store = FolioStore(Path(":memory:"))
    log = DecisionLog(store)
    decide(store, log, among, at=now, goals=goals, seed=seed)
    (stored,) = log.decisions()
    chosen = choose(among, goals=list(goals), now=now, seed=seed)
    assert chosen is not None
    assert remade(stored) == (chosen.proposal.id, chosen.reason, chosen.fields, chosen.explored)
    assert stored.open_goals() == list(goals)
    for was, rebuilt in zip(among, stored.candidates(), strict=True):
        assert choice.standing(rebuilt, now) == choice.standing(was, now)
        assert (rebuilt.proposal.id, rebuilt.project.key, rebuilt.place) == (
            was.proposal.id,
            was.project.key,
            was.place,
        )
        assert record.cell_of(rebuilt.proposal) == record.cell_of(was.proposal)
        assert rebuilt.proposal.created_ms == was.proposal.created_ms
        if was.cell is None:
            assert rebuilt.cell is None
            continue
        cell, old = rebuilt.cell, was.cell
        assert cell is not None
        assert (cell.settled, cell.clean, cell.mastered, cell.losing, cell.change()) == (
            old.settled,
            old.clean,
            old.mastered,
            old.losing,
            old.change(),
        )
        assert cell.resting(now) == old.resting(now) and cell.ended_ms[0] == old.ended_ms[0]
        assert cell.outcomes[: decisions.WINDOW] == old.outcomes[: decisions.WINDOW]
        if choice.standing(was, now) == "learning":
            assert choice.terms(cell, now) == choice.terms(old, now)
    store.close()


def _all_reasons() -> list[tuple[list[Candidate], tuple[Goal, ...], int, int]]:
    """Seeded pools until every reason Folio's rule gives has been given."""
    luck = random.Random(2347)  # noqa: S311 - seeded pools for a test, not a secret
    found: dict[str, tuple[list[Candidate], tuple[Goal, ...], int, int]] = {}
    for _trial in range(20_000):
        among, goals, now, seed = _pool(luck)
        picked = choose(among, goals=list(goals), now=now, seed=seed)
        assert picked is not None
        found.setdefault(picked.reason, (among, goals, now, seed))
        if set(found) >= REASONS:
            break
    assert set(found) == REASONS, sorted(REASONS - set(found))
    return list(found.values())


def _pool(luck: random.Random) -> tuple[list[Candidate], tuple[Goal, ...], int, int]:
    now = luck.randint(41, 80) * DAY
    among = []
    for n in range(luck.randint(1, 5)):
        project = luck.choice((ONE, ONE, TWO))
        length = luck.choice((0, 1, 2, 4, 6, 9, 12, 16))
        ran = "".join(
            luck.choice("cccxrfd" if luck.random() < 0.5 else "cf") for _ in range(length)
        )
        among.append(
            offer(
                f"p{n}",
                luck.choice((ran, "cccccff", "fcccc", "cccc" + ran, "dd", "cfcfcfcfcfcf")),
                project=project,
                place=0 if project is ONE else 1,
                source=luck.choice(("scout", "idea", "issue")),
                level=luck.choice((1, 1, 2)),
                at=luck.randint(0, 9),
                last=now - luck.choice((0, DAY, 13 * DAY, 30 * DAY)),
            )
        )
    goals = tuple(
        _goal(luck.choice(("one", "two")), kind, subject)
        for kind, subject in luck.sample(
            [("level", "1"), ("level", "2"), ("source", "scout"), ("nudges", "")],
            luck.randint(0, 2),
        )
    )
    return among, goals, now, luck.randint(0, 10_000)


# ------------------------------------------------------------------ replay


def test_replay_of_the_current_rule_agrees_with_itself_on_every_decision(tmp_path: Path) -> None:
    """Every reason Folio's rule gives, the lot's and the goals' too: replayed on what each
    decision stored, the rule makes every choice again, given the seed; without it, every
    choice it did not draw by lot."""
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    fixtures = _all_reasons()
    for among, goals, now, seed in fixtures:
        decide(store, log, among, at=now, goals=goals, seed=seed)
    stored = log.decisions()
    assert {d.reason for d in stored} == REASONS
    assert all(remade(d) == made(d) for d in stored)
    assert all(d.lot == (d.reason == "lot") for d in stored)
    counted = log.replay(decisions.current)
    rule = len(REASONS) - 1
    assert (counted["rule"]["decisions"], counted["rule"]["same"]) == (rule, rule)
    assert counted["rule"]["agree"] == rule, "Folio's own decisions drew no lot"
    assert (counted["lot"]["decisions"], counted["lot"]["same"]) == (1, 1)
    (drawn,) = (d for d in stored if d.lot)
    unseeded = decisions.current(replace(drawn, seedless=True))
    assert counted["lot"]["agree"] == int(unseeded == drawn.proposal)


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


@pytest.mark.parametrize(("known", "too_few"), [(9, True), (10, False)])
def test_a_replay_has_too_few_to_go_by_below_ten_runs_of_known_end(
    tmp_path: Path, known: int, too_few: bool
) -> None:
    """The number ``docs/folio.md`` states: "below 10 runs of known end it says it has too
    few to go by". A run the rule agrees with that is still under way does not count."""
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    for n in range(known):
        end(store, decide(store, log, [offer(f"p{n}")]), "clean")
    decide(store, log, [offer("under-way")])
    log.settle()
    counted = log.replay()["rule"]
    assert (counted["agree"], counted["runs"], counted["too_few"]) == (known + 1, known, too_few)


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
            seed = store.runs_since(0)
            drawn[seed] = place
            among = [offer(f"k{k}d{place}o{n}", "c") for n in range(k)]
            picked = among[place].proposal.id
            end(store, decide(store, log, among, picked, lot=True, seed=seed), how)
    assert log.settle() == 12
    stored = log.decisions()
    assert [d.seed for d in stored] == [d.seeded for d in stored] == list(range(11, -1, -1))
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


def test_a_decision_rebuilds_the_candidates_the_rule_was_given(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    # Twelve settled runs: the newest ten kept in their order, the two oldest as counts.
    among = [
        offer("a", "cxrfdcffcxrfdc"[:12], at=5, level=2, size="medium", last=700),
        offer("b", project=TWO, place=1, source="issue", at=3),
    ]
    # Only the other project's goal counts toward a proposal: "a" is not at level 1.
    goals = (_goal("two", "source", "issue"), _goal("one", "level", "1"))
    decide(store, log, among, at=4_242, goals=goals, seed=7)
    (decision,) = log.decisions()
    assert decision.proposal == "b", "the goal of the other project needs it"
    assert (decision.reason, decision.fields) == ("goal_source", {"source": "issue"})
    assert (decision.at_ms, decision.seeded, decision.seed) == (4_242, 7, 7)
    assert decision.open_goals() == list(goals)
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
    first = decision.offered[0]
    assert first.counts == {"clean": 3, "corrected": 2, "closed": 2, "failed": 4, "declined": 1}
    assert first.settled == 12
    assert "".join(_MARK_OF[name] for name in first.newest) == "cxrfdcffcxrf"[:10]
    assert first.last_ms == 700
    cell = rebuilt[0].cell
    assert cell is not None and cell.ended_ms == (700,), "when the newest run ended"
    assert cell.outcomes[:10] == first.newest and sorted(cell.outcomes) == sorted(
        _MARKS[mark] for mark in "cxrfdcffcxrf"
    )
    assert rebuilt[1].cell is None, "no run of that kind of work has ended"


def test_a_decision_holds_its_reason_and_the_seed_of_its_lot(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    store.open_run(offer("before").proposal, 2)  # a run Folio did not choose (a seal)
    decide(store, log, [offer("a", "cc"), offer("b", "c")], seed=store.runs_since(0))
    decide(store, log, [offer("c"), offer("d")], "c", lot=True, seed=store.runs_since(0))
    decide(store, log, [offer("e")])  # given no seed: no lot could be drawn
    unseeded, newest, oldest = log.decisions()
    assert (oldest.reason, oldest.fields, oldest.seeded, oldest.lot) == (
        "fewest",
        {"n": 1},
        1,
        False,
    )
    assert (newest.reason, newest.fields, newest.seeded, newest.lot) == ("lot", {"n": 2}, 2, True)
    assert (unseeded.reason, unseeded.seeded, unseeded.seed) == ("only", None, None)


def test_how_a_run_ended_is_attached_once_it_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A clock a second a step: a run ends later than it started.
    monkeypatch.setattr(store_mod, "now_ms", itertools.count(1_000, 1_000).__next__)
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
    for how in ("failed", "stopped"):
        ended = store.run(runs[how].id)
        assert ended is not None and ended.updated_ms > ended.started_ms
        assert by_run[ended.id].ended_ms == ended.updated_ms, how
    assert by_run[runs["review"].id].ended_ms == 0
    assert log.settle() == 0, "an outcome is attached once"
    end(store, runs["review"], "clean")
    assert log.settle() == 1


def test_the_log_keeps_a_stated_number_per_project_and_drops_the_oldest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decisions, "KEEP", 3)
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    ones: list[str] = []
    for n in range(5):
        ones.append(decide(store, log, [offer(f"o{n}")]).id)
        kept = [d.run for d in log.decisions("one")]
        # Below the bound and at it every decision stays; above it the oldest go.
        assert kept == ones[::-1][: decisions.KEEP], n
    twos = [decide(store, log, [offer(f"t{n}", project=TWO)]).id for n in range(2)]
    assert [d.run for d in log.decisions("one")] == ones[:1:-1], "the newest three, newest first"
    assert [d.run for d in log.decisions("two")] == twos[::-1], "another project's stay"
    assert len(log.decisions()) == 5


def test_the_log_keeps_each_projects_newest_however_their_decisions_interleave(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound is per project: newer decisions of another project never push a project's
    own out, whichever project's choices come in between."""
    monkeypatch.setattr(decisions, "KEEP", 3)
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    ones = [decide(store, log, [offer(f"o{n}")]).id for n in range(3)]
    twos = [decide(store, log, [offer(f"t{n}", project=TWO)]).id for n in range(3)]
    ones.append(decide(store, log, [offer("o3")]).id)
    assert [d.run for d in log.decisions("one")] == ones[:0:-1], "its newest three"
    assert [d.run for d in log.decisions("two")] == twos[::-1], "the other project's three"
    twos.append(decide(store, log, [offer("t3", project=TWO)]).id)
    assert [d.run for d in log.decisions("two")] == twos[:0:-1]
    assert [d.run for d in log.decisions("one")] == ones[:0:-1]
    assert len(log.decisions()) == 6


def test_the_log_keeps_the_newest_500_decisions_of_a_project(tmp_path: Path) -> None:
    """The number ``docs/folio.md`` states: a choice "drops its project's oldest beyond the
    newest 500"."""
    store = FolioStore(tmp_path / "f.db")
    log = DecisionLog(store)
    runs = [decide(store, log, [offer(f"p{n}")]).id for n in range(500)]
    assert [d.run for d in log.decisions("one")] == runs[::-1], "all 500 stay"
    runs.append(decide(store, log, [offer("p500")]).id)
    assert [d.run for d in log.decisions("one")] == runs[:0:-1], "the oldest goes"


def test_the_bound_folio_keeps_holds_four_months_of_its_own_choices() -> None:
    """The newest 500 decisions of a project are four months of its runs at the cap of four
    self-started runs a day. (The bound once followed the 400 runs the record read; the
    record now counts every run of a kind of work, so only the months are left.)"""
    assert decisions.KEEP >= 4 * 30 * loop.MAX_AUTO_RUNS_PER_DAY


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
    goal = replace(_goal("one", "source", "scout"), baseline={"note": secrets[4]})
    run = decide(store, log, stored, goals=(goal,))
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
    decide(store, log, [offer("a", "cc"), offer("b")])
    conn, lock = store.database()
    with lock:
        row = conn.execute("SELECT offered FROM decisions").fetchone()
        # A count below what the window holds, and one of an outcome that is none.
        damaged = row[0].replace('"counts": {"clean": 2}', '"counts": {"clean": 1, "x": 3}')
        assert damaged != row[0]
        conn.execute("UPDATE decisions SET offered = ?", (damaged,))
        conn.commit()
    (decision,) = log.decisions()
    assert decision.offered[0].counts == {"clean": 2}, "never fewer than the window holds"
    with lock:
        conn.execute("UPDATE decisions SET offered = 'not json', goals = '{}'")
        conn.commit()
    (decision,) = log.decisions()
    assert decision.offered == () and decision.goals == ()
    assert decisions.current(decision) is None, "with nothing offered, no rule picks anything"


def test_a_folio_db_from_before_the_log_gains_it_on_first_use_and_loses_nothing(
    tmp_path: Path,
) -> None:
    """``folio.db`` as a Folio without the log left it: no ``decisions`` table. The log reads
    nothing until it is used, then adds its table and keeps what was there."""
    path = tmp_path / "folio.db"
    before = FolioStore(path)
    run = before.open_run(offer("old").proposal, 2)
    before.save_run(run, state="failed", stage="done")
    before.close()

    def tables() -> set[str]:
        with sqlite3.connect(path) as conn:
            return {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}

    assert "decisions" not in tables() and "runs" in tables()
    store = FolioStore(path)
    log = DecisionLog(store)
    assert "decisions" not in tables(), "nothing is created on the way to a first pass"
    assert log.decisions() == [] and "decisions" in tables()
    assert (store.run(run.id) or run).state == "failed", "what was there stays"
    decide(store, log, [offer("a"), offer("b")])
    store.close()
    again = DecisionLog(FolioStore(path))
    (decision,) = again.decisions()
    assert {item.proposal for item in decision.offered} == {"a", "b"}
    assert again.store.run(run.id) is not None
