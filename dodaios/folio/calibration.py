"""How close Folio's predictions come to its results, and how its goals followed each other.

Every goal opens with a prediction (:mod:`.goals`): what its metric will be
over its window, counted from the record before the goal. Once the goal is
judged, its result stands beside it. This module counts the two against each
other and nothing else: no model, no estimate, and no rule reads it. It is a
measurement for the page; using it to change a rule is not part of it (#2353).

* **Per kind of goal.** Over the goals that were measured to the end and had a
  prediction (:func:`scored`): the predictions and the results summed over the
  goals ("expected 14 of 25 runs, reached 11 of 25"), how many predictions
  were right (:data:`CLOSE`), and a verdict (:func:`verdict`): it expects too
  much of that kind of goal, too little, or is right about it. A goal that was
  given up or replaced was never measured to the end, and a goal missed because
  the surroundings broke (#2348) says nothing about the bet: neither counts.
  Below :data:`ENOUGH` such goals of a kind the answer is "too few goals to
  say", with the number.
* **Over time.** The first :data:`HALF` scored goals against the latest
  :data:`HALF`, once there are :data:`BOTH` of them, so the two never share a
  goal: how many predictions were right in each (the roadmap's own measure,
  #2344). Before that: too few goals, with the number.
* **The line.** The project's goals, the newest first by the time each row shows
  (:func:`line`, :func:`shown_at`), each with the runs or proposals its window
  counted, the lessons of its time, the goals it came from and the goals that
  came from it.

Every number is a count. The page says "x of n" and never a share.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from . import goals, record
from .store import FolioStore, Goal, Proposal, Run

#: The ends of a goal whose window was measured to the end. ``given_up`` and
#: ``superseded`` (and ``open``) were not: nothing they say is a result.
SCORED: Final[frozenset[str]] = frozenset({"met", "met_at_a_cost", "missed"})
#: Causes of a miss (#2348) that say nothing about the bet: the surroundings broke.
NOT_THE_BET: Final[frozenset[str]] = frozenset({"surroundings"})
#: "Below eight settled goals of a kind: too few goals to say" (#2353). Eight goals of
#: five runs are forty outcomes: one goal more then moves a sum by an eighth at most.
ENOUGH: Final[int] = 8
#: The first and the latest this many scored goals are compared (the roadmap, #2344).
HALF: Final[int] = 20
#: Both halves are counted once there are this many, so they never share a goal.
BOTH: Final[int] = 2 * HALF
#: A prediction is right when the result lies within this of it. A prediction is
#: rounded to a whole run or proposal, so half of one is rounding, not a wrong bet;
#: a whole-number prediction and result must be equal. Per goal, the same margin
#: says when the sums of a kind are close enough to call it right.
CLOSE: Final[float] = 0.5
#: Every goal of a project, for the counts. Goals open a few a week at most, so this
#: is years of them; the first twenty must be the first, not the oldest of a window.
GOALS_READ: Final[int] = 5000
#: Goals on the line, the newest first: as many as the goals the page reads.
LINE_GOALS: Final[int] = 60
#: Lessons of one goal's time on the line, the newest first: one section's rows.
LINE_LESSONS: Final[int] = 6
#: Lessons read to find those of the goals on the line.
LESSONS_READ: Final[int] = 400
#: The kinds of goal in the page's order; a kind this list lacks follows by name.
KIND_ORDER: Final[tuple[str, ...]] = tuple(goals.GUARDS)


# ------------------------------------------------------------------ one goal


def predicted(goal: Goal) -> float | None:
    """What the goal expected its metric to be over its window; ``None`` when it could not
    say (too few in the record) or holds no prediction (a goal from before #2345)."""
    said = goal.prediction.get("value")
    return None if said is None else float(said)


def reached(goal: Goal) -> float | None:
    """What its metric was over its window when it ended; ``None`` while it holds none."""
    if not goal.result:
        return None
    return float(goal.result.get("value") or 0)


def cause(goal: Goal) -> str:
    """The cause a missed goal was given (#2348), ``""`` before one was."""
    return str(goal.reason.get("cause") or "")


def scored(goal: Goal) -> bool:
    """Does this goal count for calibration? Measured to the end, not missed because the
    surroundings broke, and with both a prediction and a result."""
    if goal.state not in SCORED or cause(goal) in NOT_THE_BET:
        return False
    return predicted(goal) is not None and reached(goal) is not None


def right(goal: Goal) -> bool:
    """Was the prediction of a scored goal right (within :data:`CLOSE` of the result)?"""
    said, came = predicted(goal), reached(goal)
    return said is not None and came is not None and abs(said - came) <= CLOSE


def lean(goal: Goal) -> float | None:
    """How much better than its result the prediction was, in the goal's own direction:
    above 0 it expected too much (more clean runs, fewer unwanted proposals or follow-up
    orders than came), below 0 too little. ``None`` for a metric whose direction this
    version does not know."""
    said, came = predicted(goal), reached(goal)
    direction = goals.METRICS.get(goal.metric)
    if said is None or came is None or direction is None:
        return None
    return said - came if direction == "at_least" else came - said


# ------------------------------------------------------------------ per kind


def verdict(row: dict[str, Any]) -> str:
    """``too_few``, ``too_much``, ``too_little`` or ``right`` for one kind's counts.

    Too much: the predictions together expected better than the results gave, by more
    than :data:`CLOSE` per goal; too little the other way; otherwise right.
    """
    if row["goals"] < ENOUGH:
        return "too_few"
    allowed = CLOSE * row["goals"]
    if row["lean"] > allowed:
        return "too_much"
    if row["lean"] < -allowed:
        return "too_little"
    return "right"


def _order(kind: str) -> tuple[int, str]:
    return (KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER), kind)


def kinds(found: Iterable[Goal]) -> list[dict[str, Any]]:
    """Predicted against reached per kind of goal, over the scored goals.

    One row per kind that has a scored goal: ``{"kind", "metric", "unit", "goals",
    "predicted", "reached", "span", "right", "lean", "too_few", "verdict", "at_ms"}``.
    ``predicted``, ``reached`` and ``span`` are summed over the goals; ``right`` counts
    the predictions within :data:`CLOSE` of their result; ``metric`` and ``unit`` are the
    kind's own, ``""`` when its goals differ; ``at_ms`` is when the newest was judged.
    """
    rows: dict[str, dict[str, Any]] = {}
    metrics: dict[str, set[str]] = {}
    units: dict[str, set[str]] = {}
    for goal in found:
        if not scored(goal):
            continue
        row = rows.setdefault(
            goal.kind,
            {
                "kind": goal.kind,
                "goals": 0,
                "predicted": 0.0,
                "reached": 0.0,
                "span": 0,
                "right": 0,
                "lean": 0.0,
                "at_ms": 0,
            },
        )
        row["goals"] += 1
        row["predicted"] += predicted(goal) or 0.0
        row["reached"] += reached(goal) or 0.0
        row["span"] += goal.span
        row["right"] += right(goal)
        row["lean"] += lean(goal) or 0.0
        row["at_ms"] = max(row["at_ms"], goal.settled_ms)
        metrics.setdefault(goal.kind, set()).add(goal.metric)
        units.setdefault(goal.kind, set()).add(goal.unit)
    for kind, row in rows.items():
        row["metric"] = next(iter(metrics[kind])) if len(metrics[kind]) == 1 else ""
        row["unit"] = next(iter(units[kind])) if len(units[kind]) == 1 else ""
        row["too_few"] = row["goals"] < ENOUGH
        row["verdict"] = verdict(row)
    return [rows[kind] for kind in sorted(rows, key=_order)]


# ------------------------------------------------------------------ over time


def over_time(found: Iterable[Goal]) -> dict[str, Any]:
    """The first :data:`HALF` scored goals against the latest :data:`HALF`, in the order
    they were judged.

    ``{"goals", "needed", "half", "too_few", "first", "latest", "verdict", "at_ms"}``:
    ``first`` and ``latest`` are ``{"goals", "right"}``, ``None`` while there are fewer
    than :data:`BOTH`; ``verdict`` is ``closer`` (more of the latest predictions were
    right), ``further``, ``same`` or ``too_few``.
    """
    done = sorted((g for g in found if scored(g)), key=lambda g: (g.settled_ms, g.opened_ms, g.id))
    out: dict[str, Any] = {
        "goals": len(done),
        "needed": BOTH,
        "half": HALF,
        "too_few": len(done) < BOTH,
        "first": None,
        "latest": None,
        "verdict": "too_few",
        "at_ms": done[-1].settled_ms if done else 0,
    }
    if len(done) < BOTH:
        return out
    first = sum(1 for goal in done[:HALF] if right(goal))
    latest = sum(1 for goal in done[-HALF:] if right(goal))
    out["first"] = {"goals": HALF, "right": first}
    out["latest"] = {"goals": HALF, "right": latest}
    out["verdict"] = "closer" if latest > first else "further" if latest < first else "same"
    return out


# ------------------------------------------------------------------ the line


def _counted(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """The runs or proposals the goal counted, the oldest first: its window so far while it
    is open; once it ended, only what it counted then, never what ended later.

    A goal that ended keeps the ids of its window (``result["window"]``, :func:`.goals._end`):
    those the record still holds are listed, in that order. A goal judged before the ids
    were kept has its window found again, and only what ended by the moment it was judged
    stands on it: the record read now may have lost its first runs, or a run's time moved."""
    kept = goal.result.get("window") if goal.state != "open" else None
    if isinstance(kept, list):
        pool: list[Any] = list(proposals) if goal.unit == "proposals" else list(runs)
        by_id = {item.id: item for item in pool}
        return [by_id[str(ident)] for ident in kept if str(ident) in by_id]
    # The goal's own window, cut where goals.py cuts it: one place counts it.
    window = goals._window(goal, runs, proposals)
    if goal.state == "open":
        return window
    counted = goal.result.get("counted")
    by_then = [item for item in window if item.updated_ms <= goal.settled_ms]
    return by_then[: int(counted)] if isinstance(counted, int) else by_then


def _item(item: Run | Proposal, titles: dict[str, str]) -> dict[str, Any]:
    """A run or a proposal on the line: ``{"id", "type", "title", "outcome", "run",
    "at_ms"}``; ``outcome`` is how a run ended (``record.OUTCOMES``) or a proposal's state."""
    if isinstance(item, Run):
        ended = record.outcome(item) if item.state in record.SETTLED else item.state
        return {
            "id": item.id,
            "type": "run",
            "title": titles.get(item.proposal, ""),
            "outcome": ended,
            "run": item.id,
            "at_ms": item.updated_ms,
        }
    return {
        "id": item.id,
        "type": "proposal",
        "title": item.title,
        "outcome": item.state,
        "run": item.run,
        "at_ms": item.updated_ms,
    }


def _lessons_of(goal: Goal, lessons: list[dict[str, Any]], now: int) -> list[dict[str, Any]]:
    """The lessons of a goal's time, the newest first: those written while it was open,
    and the one its miss left (found by its words, the first written at or after its end)."""
    end = goal.settled_ms if goal.state != "open" else now
    found = {
        str(lesson["id"]): lesson
        for lesson in lessons
        if goal.opened_ms <= int(lesson.get("ts_ms") or 0) <= end
    }
    if goal.state == "missed" and {"value", "counted"} <= set(goal.result):
        said = " ".join(goals.lesson(goal, goal.result).split())
        left = [
            lesson
            for lesson in lessons
            if str(lesson.get("text", "")) == said and int(lesson.get("ts_ms") or 0) >= end
        ]
        if left:
            first = min(left, key=lambda lesson: (int(lesson.get("ts_ms") or 0), str(lesson["id"])))
            found[str(first["id"])] = first
    newest = sorted(found.values(), key=lambda x: (int(x.get("ts_ms") or 0), str(x["id"])))
    return [
        {"id": str(x["id"]), "text": str(x.get("text", "")), "ts_ms": int(x.get("ts_ms") or 0)}
        for x in newest[::-1][:LINE_LESSONS]
    ]


def shown_at(goal: Goal) -> int:
    """The time a goal's row shows and is ordered by: when it was judged, or when it was
    opened while it is open. Two goals can be open at once, so the newest opened is not
    always the newest row."""
    return goal.settled_ms if goal.state != "open" and goal.settled_ms else goal.opened_ms


def line(
    found: list[Goal],
    runs: list[Run],
    proposals: list[Proposal],
    lessons: list[dict[str, Any]],
    now: int,
) -> list[dict[str, Any]]:
    """The project's goals in time order, the newest first by the time each row shows
    (:func:`shown_at`, ``at_ms``), at most :data:`LINE_GOALS`.

    Each: what it asked and expected, where it stands or how it ended (``value`` over
    ``counted``), whether it counts for calibration and was right, the runs or
    proposals of its window (``window``, the oldest first), the goals and lessons it came
    from (``parents``), the goals that came from it (``children``, the oldest first), and
    the lessons of its time (``lessons``).
    """
    children: dict[str, list[Goal]] = {}
    for goal in found:
        for parent in goal.parents:
            if parent.get("kind") == "goal" and parent.get("id"):
                children.setdefault(str(parent["id"]), []).append(goal)
    titles = {p.id: p.title for p in proposals}
    shown = sorted(found, key=lambda g: (shown_at(g), g.opened_ms, g.id), reverse=True)
    shown = shown[:LINE_GOALS]
    out: list[dict[str, Any]] = []
    for goal in shown:
        window = _counted(goal, runs, proposals)
        if goal.state == "open":
            numbers = goals.measure(goal, runs, proposals)
        else:
            numbers = {"counted": goal.result.get("counted", 0), "value": reached(goal) or 0.0}
        counts = scored(goal)
        out.append(
            {
                "id": goal.id,
                "kind": goal.kind,
                "subject": goal.subject,
                "metric": goal.metric,
                "target": goal.target,
                "span": goal.span,
                "unit": goal.unit,
                "state": goal.state,
                "cause": cause(goal),
                "opened_ms": goal.opened_ms,
                "settled_ms": goal.settled_ms,
                "at_ms": shown_at(goal),
                "predicted": predicted(goal),
                "counted": int(numbers.get("counted") or 0),
                "value": float(numbers.get("value") or 0),
                "scored": counts,
                "right": right(goal) if counts else None,
                "window": [_item(item, titles) for item in window],
                "parents": [
                    {"kind": str(p.get("kind") or "goal"), "id": str(p.get("id") or "")}
                    for p in goal.parents
                    if p.get("id")
                ],
                "children": [
                    child.id
                    for child in sorted(
                        children.get(goal.id, []), key=lambda g: (g.opened_ms, g.id)
                    )
                ],
                "lessons": _lessons_of(goal, lessons, now),
            }
        )
    return out


# ------------------------------------------------------------------ the page


def read(store: FolioStore, project: str) -> list[Goal]:
    """Every goal of a project, the newest opened first (:data:`GOALS_READ`)."""
    return store.goals(project, limit=GOALS_READ)


def page(
    store: FolioStore,
    project: str,
    runs: list[Run],
    proposals: list[Proposal],
    now: int,
) -> dict[str, Any]:
    """The ``calibration`` part of ``GET /api/folio`` for one project.

    ``{"project", "needed", "kinds", "over_time", "line"}``: ``needed`` is
    :data:`ENOUGH`, the goals a kind needs before its counts say anything.
    """
    found = read(store, project)
    lessons = store.lessons(project, limit=LESSONS_READ) if found else []
    return {
        "project": project,
        "needed": ENOUGH,
        "kinds": kinds(found),
        "over_time": over_time(found),
        "line": line(found, runs, proposals, lessons, now),
    }
