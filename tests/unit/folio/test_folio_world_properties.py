"""The invariants of ``docs/folio.md``, checked over generated worlds and records.

Hypothesis draws the worlds (cells, natures, seeds, what the person does,
outages) and the records (outcomes, runs). Its draws are derandomized and keep
no database, so a run is the same run every time and on every machine; a
failure prints the smallest world that breaks the invariant. The worlds run
``dodaios.folio.loop`` with ``dodaios.folio.store``, ``dodaios.folio.builder``
and ``dodaios.folio.review``; the records go straight to
``dodaios.folio.record``, ``dodaios.folio.capability`` and ``dodaios.folio.goals``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from dodaios.folio import capability, goals, record
from dodaios.folio.decisions import current, replay
from dodaios.folio.store import FolioStore, Goal, Proposal, Run
from tests.folio_world import claims, oracles, worlds
from tests.folio_world.driver import Outage, Plan, Trace, World
from tests.folio_world.truth import NATURES, CellSpec
from tests.unit.folio.test_folio_learning import keep

#: Derandomized (the same draws every run), no example database, no per-example deadline
#: (a world takes a tenth of a second or more), and few enough worlds to stay in seconds.
WORLDS = settings(
    max_examples=20,
    derandomize=True,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
#: Plain records are cheap: many more of them.
RECORDS = settings(max_examples=300, derandomize=True, database=None, deadline=None)

RUN_ENDS = ("merged", "closed", "failed", "declined", "stopped")


@st.composite
def plans(draw: st.DrawFn) -> Plan:
    """A small world: one or two projects, any natures, any of what the person does."""
    natures = draw(st.lists(st.sampled_from(NATURES), min_size=2, max_size=6))
    one = list(worlds.grid(natures))
    if draw(st.booleans()):
        one.append(CellSpec("issue", "api", 2, draw(st.sampled_from(NATURES))))
    projects = {"main": tuple(one)}
    if draw(st.booleans()):
        other = draw(st.lists(st.sampled_from(NATURES), min_size=1, max_size=3))
        projects["other"] = worlds.grid(other)
    return Plan(
        projects=projects,
        seed=draw(st.integers(0, 10_000)),
        steps=draw(st.integers(30, 70)),
        corrected_share=draw(st.sampled_from([0.0, 0.25])),
        closed_share=draw(st.sampled_from([0.0, 0.3])),
        seal_every=draw(st.sampled_from([0, 5, 9])),
        discard_every=draw(st.sampled_from([0, 4, 7])),
        effort=draw(st.sampled_from(["calm", "busy"])),
        outages=(Outage(10, 18),) if draw(st.booleans()) else (),
    )


def _numbers(value: Any) -> Iterator[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item)


def _outcomes_by_cell(trace: Trace, project: str) -> dict[tuple[str, str, int], tuple[str, ...]]:
    """How the world ended each cell's runs, the newest first (a held run is no end)."""
    found: dict[tuple[str, str, int], list[str]] = {}
    for start in trace.starts:
        if start.project == project and start.outcome != "held":
            found.setdefault(start.cell, []).append(start.outcome)
    return {cell: tuple(reversed(ends)) for cell, ends in found.items()}


# ------------------------------------------------------------------ over worlds


@WORLDS
@given(plans())
def test_counts_are_never_negative_and_are_what_happened(plan: Plan) -> None:
    trace = World(plan).run()
    for project in trace.keys.values():
        runs, by_id = claims.facts(trace, project)
        proposals = list(by_id.values())
        store = claims.store_of(trace)
        rests = record.resting(store, project, trace.moments[-1])
        cells = record.cells(store, project)
        shown = record.to_json(cells, proposals, rests, trace.moments[-1])
        assert all(number >= 0 for number in _numbers(shown))
        for cell in shown["cells"]:
            assert sum(cell[name] for name in record.OUTCOMES) == cell["settled"]
        for source in shown["sources"]:
            assert source["proposed"] >= source["started"]
            assert source["proposed"] >= source["declined"] + source["discarded"] + source["merged"]
        ended = _outcomes_by_cell(trace, project)
        assert {key: cell.outcomes for key, cell in cells.items()} == {
            key: ends[: record.NEWEST] for key, ends in ended.items()
        }, "the newest of each kind of work one by one"
        assert {
            key: [cell.count(name) for name in record.OUTCOMES] for key, cell in cells.items()
        } == {key: [ends.count(name) for name in record.OUTCOMES] for key, ends in ended.items()}
        for goal in claims.goals(trace, project):
            measured = goals.measure(goal, goals.window(claims.store_of(trace), goal))
            assert 0 <= measured["counted"] <= goal.span and measured["value"] >= 0


@WORLDS
@given(plans())
def test_a_cell_is_mastered_only_with_4_of_its_last_5(plan: Plan) -> None:
    trace = World(plan).run()
    for project in trace.keys.values():
        ended = _outcomes_by_cell(trace, project)
        for key, cell in record.cells(claims.store_of(trace), project).items():
            assert cell.mastered == oracles.mastered(ended[key])
            assert cell.losing == oracles.losing(ended[key])
            assert cell.progress()["verdict"] == oracles.progress(ended[key])


@WORLDS
@given(plans())
def test_everything_moves_only_as_the_doc_allows(plan: Plan) -> None:
    """The lifecycle, the rests, the goals and the lessons, in one generated world."""
    trace = World(plan).run()
    assert oracles.illegal_moves(trace.moves) == []
    assert claims.rests_follow_the_rule(trace) == []
    assert claims.resting_never_chosen(trace) == []
    assert claims.above_level_waits(trace) == []
    assert claims.open_goals_at_most_two(trace) == []
    assert claims.goals_judged_by_the_rule(trace) == []
    assert claims.bets_kept(trace) == []
    assert claims.predictions_from_the_past(trace) == []
    assert claims.failures_leave_lessons(trace) == []


@WORLDS
@given(plans())
def test_the_decision_log_replays_every_choice_of_any_world(plan: Plan) -> None:
    """#2347: in any world, every run Folio chose by itself left its decision with all the
    rule read, none the person sealed did; Folio's rule, replayed on the log, makes every
    choice again, given the seed, and every one not drawn by lot without it."""
    trace = World(plan).run()
    log = claims.log_of(trace)
    assert len(log) == len(claims.chosen(trace))
    assert claims.decisions_logged(trace) == []
    assert claims.replay_reproduces(trace) == []
    counted = replay(current, log)
    assert counted["rule"]["agree"] == sum(1 for d in log if not d.lot)


# ------------------------------------------------------------------ over records


@RECORDS
@given(st.lists(st.sampled_from(record.OUTCOMES), max_size=14))
def test_mastered_and_progress_over_any_outcomes(outcomes: list[str]) -> None:
    cell = record.Cell("issue", "fix", 1, outcomes=tuple(outcomes))
    assert cell.mastered == oracles.mastered(outcomes)
    assert cell.progress()["verdict"] == oracles.progress(outcomes)


_ANY_OUTCOMES = st.lists(st.sampled_from(record.OUTCOMES), max_size=14)
#: Outcomes whose newest runs hold no clean merge, then any: the rest is met as often as not.
_NO_CLEAN_FIRST = st.builds(
    lambda newest, older: newest + older,
    st.lists(st.sampled_from([o for o in record.OUTCOMES if o != "clean"]), min_size=5, max_size=8),
    st.lists(st.sampled_from(record.OUTCOMES), max_size=6),
)
#: A window that was mastered (its first clean, 4 of 5 clean), then 1 to 6 runs of any kind:
#: losing ground within 5 of them, and no longer after 6.
_SLIPPED = st.builds(
    lambda newest, window, older: newest + ["clean", *window] + older,
    st.lists(st.sampled_from(record.OUTCOMES), min_size=1, max_size=6),
    st.sampled_from(record.OUTCOMES).flatmap(lambda x: st.permutations(["clean"] * 3 + [x])),
    st.lists(st.sampled_from(record.OUTCOMES), max_size=3),
)
#: How long after the newest end the cell is looked at, its rest's last moment and the first
#: after it among them.
_WAITED = st.one_of(
    st.sampled_from((0, oracles.REST_MS - 1, oracles.REST_MS, 2 * oracles.REST_MS)),
    st.integers(0, 3 * oracles.REST_MS),
)


@RECORDS
@given(st.one_of(_ANY_OUTCOMES, _NO_CLEAN_FIRST, _SLIPPED), _WAITED)
def test_losing_ground_and_resting_over_any_outcomes(outcomes: list[str], waited: int) -> None:
    """#2346: a cell loses ground and rests as the doc says, and the page is told so."""
    ends = tuple(1_000 * (len(outcomes) - n) for n in range(len(outcomes)))
    cell = record.Cell("issue", "fix", 1, outcomes=tuple(outcomes), ended_ms=ends)
    now = (ends[0] if ends else 0) + waited
    assert cell.losing == oracles.losing(outcomes)
    assert not (cell.losing and cell.mastered), "a cell losing ground is no longer mastered"
    assert cell.resting(now) == oracles.cell_resting(outcomes, ends, now)
    want = "resting" if cell.resting(now) else "losing" if cell.losing else ""
    assert cell.to_json(now)["standing"] == want
    gained, span = cell.change()
    assert span == min(oracles.PROGRESS_SPAN, len(outcomes) // 2)
    assert abs(gained) <= span


@st.composite
def histories(draw: st.DrawFn) -> tuple[list[Run], dict[str, Proposal]]:
    """Runs of one project at levels 1 to 3, in any order of ends."""
    count = draw(st.integers(0, 30))
    runs: list[Run] = []
    proposals: dict[str, Proposal] = {}
    stamps = draw(st.permutations(list(range(1, count + 1))))
    for index in range(count):
        ident = f"r{index}"
        level = draw(st.integers(1, 3))
        state = draw(st.sampled_from(RUN_ENDS))
        data = {
            "corrected": draw(st.booleans()) if state == "merged" else False,
            "nudges": draw(st.integers(0, 6)),
        }
        proposals[f"p{index}"] = Proposal(
            id=f"p{index}",
            project="p",
            source="issue",
            kind="fix",
            title="t",
            prompt="",
            level=level,
            state=state if state != "stopped" else "proposed",
            run=ident,
            updated_ms=stamps[index],
        )
        runs.append(
            Run(
                id=ident,
                proposal=f"p{index}",
                project="p",
                state=state,
                data=data,
                updated_ms=stamps[index],
                cell=f"issue/fix/{level}",
                level=level,
            )
        )
    return runs, proposals


def _stored(history: tuple[list[Run], dict[str, Proposal]]) -> FolioStore:
    """``folio.db`` holding a generated record."""
    store = FolioStore(Path(":memory:"))
    runs, proposals = history
    keep(store, runs, list(proposals.values()))
    return store


@RECORDS
@given(histories())
def test_the_level_over_any_record(history: tuple[list[Run], dict[str, Proposal]]) -> None:
    runs, proposals = history
    levels = {run.id: proposals[run.proposal].level for run in runs}
    assert capability.level(runs)["now"] == oracles.level(runs, levels)
    decided_from = capability.last_runs(_stored(history), "p")
    assert capability.level(decided_from)["now"] == oracles.level(runs, levels)


@RECORDS
@given(histories(), st.sampled_from(["clean_runs", "median_nudges"]), st.integers(1, 6))
def test_a_prediction_over_any_record(
    history: tuple[list[Run], dict[str, Proposal]], metric: str, span: int
) -> None:
    runs, _ = history
    goal = Goal(
        id="",
        project="p",
        kind="nudges",
        subject="",
        metric=metric,
        target=1,
        span=span,
        unit="runs",
        after_ms=len(runs),  # every run of the record had ended
    )
    said = goals._predicted(_stored(history), goal)
    ended = [run for run in runs if run.state in oracles.RUN_ENDS]
    value = oracles.metric(metric, ended)
    assert said["so_far"] == {"counted": len(ended), "value": value}
    assert said["value"] == oracles.predicted(metric, span, value, len(ended))
