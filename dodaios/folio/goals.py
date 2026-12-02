"""The goals Folio sets itself: measurable, written from the record, never by a model.

A goal names a metric, a target, the numbers it started from (the baseline)
and a window: the next ``span`` runs or proposals after it was opened. When
the window is full the goal is settled as ``met`` or ``missed`` with the
numbers, and stays in the history. A goal's target is never changed after it
was opened (the store has no way to write it again). A missed goal leaves a
lesson.

Three kinds, at most :data:`MAX_OPEN` open per project, opened in this order:

* ``level`` ("reach level N+1"): the level rule as a goal, at least
  :data:`~dodaios.folio.capability.NEED_CLEAN` of the next
  :data:`~dodaios.folio.capability.WINDOW` runs at the project's level merged
  as built. Opened whenever the project is below the top level and has no such
  goal open.
* ``source`` ("propose better work"): opened for a source once
  :data:`SOURCE_OPEN_AT` of its last :data:`SOURCE_LOOK` decided proposals were
  declined or discarded: at most :data:`SOURCE_TARGET` of its next
  :data:`SOURCE_SPAN`.
* ``nudges`` ("need fewer follow-up orders"): opened when the median of
  follow-up orders over the last :data:`NUDGES_LOOK` settled runs is above
  :data:`NUDGES_OPEN_ABOVE`: a median of at most :data:`NUDGES_TARGET` over
  the next :data:`NUDGES_SPAN`.

What a goal changes: nothing by itself. It is a measurement Folio commits to
before the runs happen; what it learns from goes into the lessons and into the
choice of the next run (:mod:`.choice`).
"""

from __future__ import annotations

from typing import Any, Final, TypeVar

from . import capability, record
from .store import FolioStore, Goal, Proposal, Run

_Ended = TypeVar("_Ended", Run, Proposal)

MAX_OPEN: Final[int] = 2
SOURCE_LOOK: Final[int] = 4
SOURCE_OPEN_AT: Final[int] = 2
SOURCE_TARGET: Final[int] = 1
SOURCE_SPAN: Final[int] = 4
NUDGES_LOOK: Final[int] = 5
NUDGES_OPEN_ABOVE: Final[int] = 2
NUDGES_TARGET: Final[int] = 1
NUDGES_SPAN: Final[int] = 5
#: Goals of one project the page gets: the open ones and the newest settled.
PAGE_GOALS: Final[int] = 12


def _level_runs(runs: list[Run], proposals: dict[str, Proposal], level: int) -> list[Run]:
    """The runs at ``level`` that count for the level, the newest first."""
    counted = (r for r in runs if r.state in capability.COUNTED)
    at = [r for r in counted if capability.level_of(r, proposals) == level]
    return sorted(at, key=lambda r: r.updated_ms, reverse=True)


def _window(goal: Goal, newest_first: list[_Ended]) -> list[_Ended]:
    """The first ``span`` of these that ended after the goal was opened."""
    after = [item for item in newest_first if item.updated_ms > goal.after_ms]
    return after[::-1][: goal.span]


def measure(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any]:
    """``{"counted", "value"}``: how much of the goal's window is in, and its metric so far."""
    if goal.kind == "source":
        decided = _window(goal, record.decided(proposals, goal.subject))
        unwanted = sum(1 for p in decided if p.state in record.UNWANTED)
        return {"counted": len(decided), "value": unwanted}
    if goal.kind == "level":
        by_id = {p.id: p for p in proposals}
        ended = _window(goal, _level_runs(runs, by_id, int(goal.subject or 1)))
        return {"counted": len(ended), "value": sum(1 for r in ended if capability.clean(r))}
    ended = _window(goal, record.settled(runs))
    return {"counted": len(ended), "value": record.median([record.nudges_of(r) for r in ended])}


def met(goal: Goal, value: float) -> bool:
    """``clean_runs`` asks for at least the target; the other metrics for at most."""
    return value >= goal.target if goal.metric == "clean_runs" else value <= goal.target


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def lesson(goal: Goal, result: dict[str, Any]) -> str:
    """What a missed goal teaches, in English like every lesson (a coding agent reads it)."""
    value, counted = _number(result["value"]), result["counted"]
    if goal.kind == "level":
        return (
            f"Folio missed its own goal for level {int(goal.subject or 1) + 1}: {value} of "
            f"{counted} level-{goal.subject} runs merged unchanged, the goal was {goal.target}."
        )
    if goal.kind == "source":
        return (
            f"Folio missed its own goal to propose better work: {value} of {counted} proposals "
            f"from the source '{goal.subject}' were declined or discarded, the goal was at "
            f"most {goal.target}."
        )
    return (
        f"Folio missed its own goal to need fewer follow-up orders: the median over {counted} "
        f"runs was {value}, the goal was at most {goal.target}."
    )


# ------------------------------------------------------------------ opening


def _wanted(project: str, runs: list[Run], proposals: list[Proposal]) -> list[Goal]:
    """The goals the record asks for right now, in the order they are opened."""
    by_id = {p.id: p for p in proposals}
    wanted: list[Goal] = []
    level_now = int(capability.level(runs, by_id)["now"])
    if level_now < capability.TOP:
        last = _level_runs(runs, by_id, level_now)[: capability.WINDOW]
        clean = sum(1 for r in last if capability.clean(r))
        wanted.append(
            Goal(
                id="",
                project=project,
                kind="level",
                subject=str(level_now),
                metric="clean_runs",
                target=capability.NEED_CLEAN,
                span=capability.WINDOW,
                unit="runs",
                baseline={"counted": len(last), "value": clean},
            )
        )
    for source in record.OWN_SOURCES:
        looked = record.decided(proposals, source)[:SOURCE_LOOK]
        unwanted = sum(1 for p in looked if p.state in record.UNWANTED)
        if unwanted >= SOURCE_OPEN_AT:
            wanted.append(
                Goal(
                    id="",
                    project=project,
                    kind="source",
                    subject=source,
                    metric="bad_proposals",
                    target=SOURCE_TARGET,
                    span=SOURCE_SPAN,
                    unit="proposals",
                    baseline={"counted": len(looked), "value": unwanted},
                )
            )
    ended = record.settled(runs)[:NUDGES_LOOK]
    middle = record.median([record.nudges_of(r) for r in ended])
    if len(ended) >= NUDGES_LOOK and middle > NUDGES_OPEN_ABOVE:
        wanted.append(
            Goal(
                id="",
                project=project,
                kind="nudges",
                subject="",
                metric="median_nudges",
                target=NUDGES_TARGET,
                span=NUDGES_SPAN,
                unit="runs",
                baseline={"counted": len(ended), "value": middle},
            )
        )
    return wanted


def review(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal], now: int
) -> bool:
    """Settle the goals whose window is full, then open what the record asks for.

    True when a goal was settled or opened.
    """
    changed = False
    still_open: list[Goal] = []
    for goal in store.goals(project, states=("open",)):
        result = measure(goal, runs, proposals)
        if result["counted"] < goal.span:
            still_open.append(goal)
            continue
        state = "met" if met(goal, result["value"]) else "missed"
        store.settle_goal(goal, state, result, now)
        if state == "missed":
            store.add_lesson(project, lesson(goal, result))
        changed = True
    taken = {(goal.kind, goal.subject if goal.kind == "source" else "") for goal in still_open}
    # Only what ends after this moment counts for a new goal, never what led to it.
    newest = max([now, *(r.updated_ms for r in runs), *(p.updated_ms for p in proposals)])
    for goal in _wanted(project, runs, proposals):
        if len(still_open) >= MAX_OPEN:
            break
        key = (goal.kind, goal.subject if goal.kind == "source" else "")
        if key in taken:
            continue
        goal.after_ms, goal.opened_ms = newest, now
        still_open.append(store.open_goal(goal))
        taken.add(key)
        changed = True
    return changed


# ------------------------------------------------------------------ the page


def to_json(goal: Goal, progress: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": goal.id,
        "project": goal.project,
        "kind": goal.kind,
        "subject": goal.subject,
        "metric": goal.metric,
        "target": goal.target,
        "span": goal.span,
        "unit": goal.unit,
        "baseline": goal.baseline,
        "state": goal.state,
        "progress": progress,
        "opened_ms": goal.opened_ms,
        "settled_ms": goal.settled_ms,
    }


def page(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal]
) -> list[dict[str, Any]]:
    """The project's goals for the page: the open ones first, then the newest settled."""
    found = store.goals(project, limit=60)
    found.sort(key=lambda g: (g.state != "open", -(g.settled_ms or g.opened_ms)))
    return [
        to_json(goal, measure(goal, runs, proposals) if goal.state == "open" else goal.result)
        for goal in found[:PAGE_GOALS]
    ]
