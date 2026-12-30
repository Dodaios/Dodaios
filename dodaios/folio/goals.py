"""The goals Folio sets itself: measurable bets, written from the record, never by a model.

A goal names a metric, a target, the numbers it started from (the baseline)
and a window: the next ``span`` runs or proposals after it was opened. Since a
goal is a bet, it also holds, from the moment it opens:

* ``trigger``: why it was opened, as ``{"kind", "runs", "proposals"}``: the kind
  of observation (:data:`TRIGGERS`) and the ids of the runs or proposals behind it.
* ``prediction``: what Folio expects the goal's metric to be over the window,
  counted from the record so far and nothing else: ``{"value", "span", "so_far",
  "too_few", "needed"}``, read as "expects ``value`` of ``span``; so far here
  ``so_far.value`` of ``so_far.counted``". With fewer than :data:`PREDICT_FROM`
  in the record, ``value`` is ``None`` and ``too_few`` is true: too few to say.
* ``guardrails``: metrics that must not get worse while the goal is open, each
  with its baseline over the last ``span`` before the goal (:data:`GUARDS`).
* ``parents``: the goals or lessons it came from, ``[{"kind", "id"}]``.

None of these, and neither the target, is ever written again: the store has no
call that could, and ``folio.db`` itself refuses the update.

A goal ends in one of five ways, each with its numbers and a ``reason``:

* ``met`` / ``missed``: the window is full and the metric reached the target or
  did not. A missed goal gets a cause, with the evidence for it, and the cause
  decides what follows (:mod:`.autopsy`, :func:`settle_missed`): a lesson unless
  the cause is chance or the surroundings, a rest for that kind of goal after a
  wrong goal, a follow-up goal after a failed execution.
* ``met_at_a_cost``: the target was reached while a guardrail fell; the reason
  names the guardrail.
* ``given_up``: the window can no longer be filled (the project was switched
  off or is gone, or the source is no longer one Folio answers for, or the
  project fell below the level the goal counted while the goal for the level it
  is at now rests after a wrong goal).
* ``superseded``: another goal replaced it (the project fell below the level
  the goal counted, so the goal for the level it is at now took its place).

Neither ``given_up`` nor ``superseded`` leaves a lesson: nothing was measured.

Three kinds, at most :data:`MAX_OPEN` open per project, opened in this order:

* ``level`` ("reach level N+1"): the level rule as a goal, at least
  :data:`~dodaios.folio.capability.NEED_CLEAN` of the next
  :data:`~dodaios.folio.capability.WINDOW` runs at the project's level merged
  as built. Opened whenever the project is below the top level and has no such
  goal open. Guards the median of follow-up orders of those runs.
* ``source`` ("propose better work"): opened for a source once
  :data:`SOURCE_OPEN_AT` of its last :data:`SOURCE_LOOK` decided proposals were
  declined or discarded: at most :data:`SOURCE_TARGET` of its next
  :data:`SOURCE_SPAN`. Guards the count of started proposals.
* ``nudges`` ("need fewer follow-up orders"): opened when the median of
  follow-up orders over the last :data:`NUDGES_LOOK` settled runs is above
  :data:`NUDGES_OPEN_ABOVE`: a median of at most :data:`NUDGES_TARGET` over
  the next :data:`NUDGES_SPAN`. Guards the count of clean merges.

What a goal is measured with (:data:`METRICS`, :func:`measure`) is fixed in
this module. A goal only names a metric; nothing it holds can change how the
metric is counted.

Where the rows come from: ``folio.db`` itself, however far back they lie, and
never a page of it (the overview's lists read one). The
project's level (:func:`.capability.last_runs`) and which goals the record asks
for (:func:`_wanted`) are decided from the last rows each rule looks at, and a
goal opens holding exactly those rows: its baseline, the ids behind its trigger
and its guardrail's baseline (:func:`_looked`). Its prediction counts every row
of what it counts that had ended when it opened (:func:`_predicted`). Then its
window (:func:`window`), what its baseline counted (:func:`_before`) and the
runs around the window (:func:`.autopsy.around`).

What a goal changes is the choice of the next run: among the proposals Folio
may start by itself, one that counts toward an open goal of its project goes
first, unless the lot draws (:func:`.choice.counts_toward`, :mod:`.choice`).
Otherwise a goal is a measurement Folio commits to before the runs happen;
what it learns from goes into the lessons.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Final

from . import autopsy, capability, policy, record, worth
from .store import FolioStore, Goal, Run

MAX_OPEN: Final[int] = 2
#: When a source goal and a follow-up goal open, and the band they ask for, as shipped.
#: Each is a value of Folio's policy, declared once with its limits in :mod:`.policy`;
#: what is in effect is read from :func:`.policy.current`.
SOURCE_LOOK: Final[int] = int(policy.default("goal.source_look"))
SOURCE_OPEN_AT: Final[int] = int(policy.default("goal.source_open_at"))
SOURCE_TARGET: Final[int] = int(policy.default("goal.source_target"))
SOURCE_SPAN: Final[int] = int(policy.default("goal.source_span"))
NUDGES_LOOK: Final[int] = int(policy.default("goal.nudges_look"))
NUDGES_OPEN_ABOVE: Final[int] = int(policy.default("goal.nudges_open_above"))
NUDGES_TARGET: Final[int] = int(policy.default("goal.nudges_target"))
NUDGES_SPAN: Final[int] = int(policy.default("goal.nudges_span"))
#: Goals of one project the page gets: the open ones and the newest settled.
PAGE_GOALS: Final[int] = 12
#: A prediction needs this many runs or proposals in the record; below it, one more
#: outcome would move the expected count by a third of the window or more.
PREDICT_FROM: Final[int] = 3

#: Every metric a goal or a guardrail can name, and the way it must go.
METRICS: Final[dict[str, str]] = {
    "clean_runs": "at_least",
    "started_proposals": "at_least",
    "bad_proposals": "at_most",
    "median_nudges": "at_most",
}
#: What each kind of goal must not make worse on its way to the target.
GUARDS: Final[dict[str, str]] = {
    "level": "median_nudges",
    "source": "started_proposals",
    "nudges": "clean_runs",
}
#: The observation that opens each kind of goal.
TRIGGERS: Final[dict[str, str]] = {
    "level": "below_top_level",
    "source": "unwanted_proposals",
    "nudges": "many_follow_ups",
}


def _level(subject: str) -> int:
    return int(subject) if subject.isdigit() else 1


def _read(metric: str, items: Sequence[Any]) -> float:
    """One metric over these runs or proposals. The only place a metric is counted."""
    if metric == "clean_runs":
        return sum(1 for run in items if capability.clean(run))
    if metric == "bad_proposals":
        return sum(1 for proposal in items if proposal.state in record.UNWANTED)
    if metric == "started_proposals":
        return sum(1 for proposal in items if proposal.run)
    return record.median([record.nudges_of(run) for run in items])


def _rows(store: FolioStore, goal: Goal, **within: Any) -> list[Any]:
    """What a goal counts, read from ``folio.db`` in the order it ended ``within`` a time and
    a limit (:meth:`.FolioStore.runs_ended`): the counted runs at its level, the decided
    proposals of its source, or every settled run of the project. Blocking."""
    if goal.kind == "source":
        return record.decided(store, goal.project, goal.subject, **within)
    if goal.kind == "level":
        return store.runs_ended(
            goal.project, states=capability.COUNTED, level=_level(goal.subject), **within
        )
    return store.runs_ended(goal.project, states=record.SETTLED, **within)


def window(store: FolioStore, goal: Goal) -> list[Any]:
    """The goal's window, read from ``folio.db``: the first ``span`` of what it counts that
    ended after it was opened, the oldest first. Blocking."""
    return _rows(store, goal, after_ms=goal.after_ms, oldest_first=True, limit=goal.span)


def measure(goal: Goal, window: Sequence[Any]) -> dict[str, Any]:
    """``{"counted", "value"}``: how much of the goal's window is in, and its metric so far."""
    return {"counted": len(window), "value": _read(goal.metric, window)}


def _at_least(metric: str) -> bool:
    return METRICS.get(metric) == "at_least"


def met(goal: Goal, value: float) -> bool:
    """``clean_runs`` asks for at least the target; the other goal metrics for at most."""
    return value >= goal.target if _at_least(goal.metric) else value <= goal.target


def guard(goal: Goal, window: Sequence[Any]) -> list[dict[str, Any]]:
    """Each guardrail read over the goal's window.

    One ``{"metric", "counted", "value", "fell", "too_few"}`` per guardrail. ``too_few``:
    the baseline held fewer than the window, so the two cannot be compared and the
    guardrail is not judged. ``fell``: the window is full and the metric is worse than its
    baseline over as many.
    """
    readings: list[dict[str, Any]] = []
    for rail in goal.guardrails:
        metric, baseline = str(rail.get("metric") or ""), rail.get("baseline")
        if metric not in METRICS or not isinstance(baseline, dict):
            continue  # a guardrail this version cannot count is left out, never guessed
        value = _read(metric, window)
        before = float(baseline.get("value") or 0)
        too_few = int(baseline.get("counted") or 0) < goal.span
        worse = value < before if _at_least(metric) else value > before
        readings.append(
            {
                "metric": metric,
                "counted": len(window),
                "value": value,
                "fell": not too_few and len(window) >= goal.span and worse,
                "too_few": too_few,
            }
        )
    return readings


def predict(metric: str, span: int, found: Sequence[Any]) -> dict[str, Any]:
    """What the record so far (``found``: everything a goal counts that had ended) says the
    metric will be over the next ``span``. Counts only.

    A count is the share so far applied to the window, rounded to a whole run or proposal;
    a median is expected to stay what it was.
    """
    counted, value = len(found), _read(metric, found)
    said: dict[str, Any] = {
        "value": None,
        "span": span,
        "so_far": {"counted": counted, "value": value},
        "too_few": counted < PREDICT_FROM,
        "needed": PREDICT_FROM,
    }
    if counted < PREDICT_FROM:
        return said
    if metric == "median_nudges":
        said["value"] = value
    else:
        said["value"] = (2 * span * int(value) + counted) // (2 * counted)
    return said


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


#: A cause the reviewer proved, as a lesson names it.
CAUSE_WORDS: Final[dict[str, str]] = {
    "wrong_goal": "the target was not worth reaching or could not be reached",
    "wrong_plan": "the proposals behind it were badly cut",
    "execution": "the coding agent failed work that was sound",
}


def lesson(goal: Goal, result: dict[str, Any], finding: autopsy.Finding | None = None) -> str:
    """What a missed goal teaches, in English like every lesson (a coding agent reads it).

    A cause the reviewer proved is named, with its first quote, so the idea step reads why.
    """
    value, counted = _number(result["value"]), result["counted"]
    if goal.kind == "level":
        said = (
            f"Folio missed its own goal for level {_level(goal.subject) + 1}: {value} of "
            f"{counted} level-{goal.subject} runs merged unchanged, the goal was {goal.target}."
        )
    elif goal.kind == "source":
        said = (
            f"Folio missed its own goal to propose better work: {value} of {counted} proposals "
            f"from the source '{goal.subject}' were declined or discarded, the goal was at "
            f"most {goal.target}."
        )
    else:
        said = (
            f"Folio missed its own goal to need fewer follow-up orders: the median over "
            f"{counted} runs was {value}, the goal was at most {goal.target}."
        )
    if finding is None or finding.by != "review" or not finding.evidence:
        return said
    first, why = finding.evidence[0], CAUSE_WORDS[finding.cause]
    return f'{said} Why: {why}, as run {first["run"]} shows: "{first["quote"]}"'


# ------------------------------------------------------------------ opening


def _bet(
    project: str, kind: str, subject: str, *, metric: str, target: int, span: int, unit: str
) -> Goal:
    """A goal of this kind, before its rule has looked at the record."""
    return Goal(
        id="",
        project=project,
        kind=kind,
        subject=subject,
        metric=metric,
        target=target,
        span=span,
        unit=unit,
        trigger={"kind": TRIGGERS[kind]},
    )


def _last(store: FolioStore, goal: Goal, until_ms: int, look: int) -> list[Any]:
    """The last of what a goal of this kind counts that had ended by ``until_ms``, the newest
    first: as many as its rule looks at (``look``, the policy's) and its guardrail's
    baseline counts (``span``), read from ``folio.db``. Blocking."""
    return _rows(store, goal, until_ms=until_ms, limit=max(look, goal.span))


def _looked(goal: Goal, last: Sequence[Any], look: int = capability.WINDOW) -> Goal:
    """What a goal holds from the moment it opens of the rows the rule that asks for it
    looked at (``last``, the newest first): its baseline over the first ``look`` (a level
    goal's: :data:`.capability.WINDOW`), the ids behind its trigger (those, or for a source
    the ones among them that were declined or discarded), and its guardrail's baseline over
    the first ``span``."""
    looked, rail, spanned = last[:look], GUARDS[goal.kind], last[: goal.span]
    behind = [p for p in looked if p.state in record.UNWANTED] if goal.kind == "source" else looked
    ids = [str(item.id) for item in behind]
    goal.baseline = {"counted": len(looked), "value": _read(goal.metric, looked)}
    goal.trigger = {
        "kind": goal.trigger["kind"],
        "runs": ids if goal.unit == "runs" else [],
        "proposals": ids if goal.unit == "proposals" else [],
    }
    goal.guardrails = [
        {"metric": rail, "baseline": {"counted": len(spanned), "value": _read(rail, spanned)}}
    ]
    return goal


def _wanted(store: FolioStore, project: str, levels: list[Run], until_ms: int) -> list[Goal]:
    """The goals the record asks for right now, in the order they are opened, each holding
    the rows its rule looked at (:func:`_looked`): the level's from ``levels``
    (:func:`.capability.last_runs`), the others' read from ``folio.db`` up to ``until_ms``
    (:func:`_last`). Blocking."""
    wanted: list[Goal] = []
    level_now = int(capability.level(levels)["now"])
    if level_now < capability.TOP:
        goal = _bet(
            project,
            "level",
            str(level_now),
            metric="clean_runs",
            target=capability.NEED_CLEAN,
            span=capability.WINDOW,
            unit="runs",
        )
        wanted.append(_looked(goal, [run for run in levels if run.level == level_now]))
    rules = policy.current()

    def value(name: str) -> int:
        return int(rules.get(name))

    source_look, nudges_look = value("goal.source_look"), value("goal.nudges_look")
    nudges_open_above = value("goal.nudges_open_above")
    for source in record.OWN_SOURCES:
        goal = _bet(
            project,
            "source",
            source,
            metric="bad_proposals",
            target=value("goal.source_target"),
            span=value("goal.source_span"),
            unit="proposals",
        )
        last = _last(store, goal, until_ms, source_look)
        unwanted = [p for p in last[:source_look] if p.state in record.UNWANTED]
        if len(unwanted) >= value("goal.source_open_at"):
            wanted.append(_looked(goal, last, source_look))
    goal = _bet(
        project,
        "nudges",
        "",
        metric="median_nudges",
        target=value("goal.nudges_target"),
        span=value("goal.nudges_span"),
        unit="runs",
    )
    last = _last(store, goal, until_ms, nudges_look)
    ended = last[:nudges_look]
    middle = record.median([record.nudges_of(r) for r in ended])
    if len(ended) >= nudges_look and middle > nudges_open_above:
        wanted.append(_looked(goal, last, nudges_look))
    return wanted


def _predicted(store: FolioStore, goal: Goal) -> dict[str, Any]:
    """The goal's prediction (:func:`predict`) from every row of what it counts that had
    ended when it opened (``goal.after_ms``), read from ``folio.db``: every counted run at
    its level, every decided proposal of its source, or every settled run. Blocking."""
    return predict(goal.metric, goal.span, _rows(store, goal, until_ms=goal.after_ms))


def _key(goal: Goal) -> tuple[str, str]:
    """One goal of a kind is open at a time; of the ``source`` kind, one per source."""
    return (goal.kind, goal.subject if goal.kind == "source" else "")


def _end(goal: Goal, window: Sequence[Any]) -> dict[str, Any]:
    """The numbers a goal ends with: its metric and one reading per guardrail."""
    return {**measure(goal, window), "guardrails": guard(goal, window)}


def _newest(store: FolioStore, project: str, now: int) -> int:
    """The newest moment ``folio.db`` knows of the project: only what ends after it counts
    for a new goal. Blocking."""
    runs, proposals = (
        store.runs(project=project, limit=1),
        store.proposals(project=project, limit=1),
    )
    return max([now, *(row.updated_ms for row in runs), *(row.updated_ms for row in proposals)])


def _counted_from(store: FolioStore, goal: Goal) -> Goal:
    """The goal whose baseline ``goal`` keeps: itself, or for a follow-up the goal it follows
    (:func:`settle_missed`), back to the first, never the window that was missed."""
    if goal.trigger.get("kind") == autopsy.FOLLOW_UP and goal.parents:
        followed = store.goals(goal.project, ids=(str(goal.parents[0].get("id") or ""),))
        if followed:
            return _counted_from(store, followed[0])
    return goal


def _before(store: FolioStore, goal: Goal) -> list[Any]:
    """What the goal's baseline counted, read from ``folio.db`` however far back it lies:
    the last ``baseline.counted`` of what it counts that had ended when it opened (for a
    follow-up, when the goal it follows opened), the newest first. Blocking."""
    base = _counted_from(store, goal)
    return _rows(store, base, until_ms=base.after_ms, limit=int(base.baseline.get("counted") or 0))


def _ran(store: FolioStore, goal: Goal, window: Sequence[Any]) -> list[Run]:
    """The runs of a window: itself, or the runs of a window of proposals, read from
    ``folio.db``. Blocking."""
    if goal.kind != "source":
        return list(window)
    ids = {proposal.run for proposal in window if proposal.run}
    found = store.runs(project=goal.project, ids=ids, limit=len(ids)) if ids else []
    return autopsy.runs_of(window, found)


def diagnose(store: FolioStore, goal: Goal, window: Sequence[Any]) -> autopsy.Finding | None:
    """The cause the counts name for a missed goal (:func:`.autopsy.by_counts`), or ``None``:
    over its window, what its baseline counted (:func:`_before`) and the runs around the
    window (:func:`.autopsy.around`). Blocking."""
    around = autopsy.around(store, goal, _ran(store, goal, window))
    return autopsy.by_counts(goal, window, _before(store, goal), around)


#: A missed goal that waits for its reviewer: the goal, the numbers it ends with and the runs
#: of its window.
Waiting = tuple[Goal, dict[str, Any], list[Run]]


def _judge(
    store: FolioStore,
    goal: Goal,
    seen: Sequence[Any],
    result: dict[str, Any],
    now: int,
    *,
    waiting: list[Waiting] | None = None,
) -> bool:
    """End a goal whose window (``seen``) is full: by its target first, then by its
    guardrails.

    A missed goal the counts cannot explain stays open when ``waiting`` is given, and is
    added to it: its reviewer is asked first (``Folio.autopsies``); without one it ends as
    not examined. Its counts never name execution, so nothing opens in its place here.
    True when the goal ended.
    """
    fell = [rail["metric"] for rail in result["guardrails"] if rail["fell"]]
    if met(goal, result["value"]):
        reason: dict[str, Any]
        state, reason = "met", {"code": "target_met"}
        if fell:
            state, reason = "met_at_a_cost", {"code": "guardrail_fell", "guardrails": fell}
        store.settle_goal(goal, state, result, now, reason=reason)
        return True
    finding = diagnose(store, goal, seen)
    if finding is None:
        if waiting is not None:
            waiting.append((goal, result, _ran(store, goal, seen)))
            return False
        finding = autopsy.not_examined("no_reviewer")
    settle_missed(store, goal, finding, now, result=result)
    return True


def settle_missed(
    store: FolioStore,
    goal: Goal,
    finding: autopsy.Finding,
    now: int,
    *,
    result: dict[str, Any],
) -> Goal | None:
    """End a missed goal with its cause and ``result`` (the numbers it ends with), and do
    what the cause decides.

    The reason is ``{"code": "target_missed", "cause", ...}`` with the evidence
    (:meth:`.autopsy.Finding.reason`). Chance and the surroundings leave no lesson; every
    other cause leaves :func:`lesson`. ``wrong_goal`` also holds ``until_ms``: until then no
    goal of that kind and subject opens (:func:`.autopsy.resting`). ``execution`` opens a
    follow-up goal with this one as its parent, which is returned: the same bet again,
    counted from the next runs and predicted from ``folio.db`` as a new goal is
    (:func:`_predicted`). It keeps this goal's baseline and guardrails, so a miss of it is
    judged against what this goal started from, never against the window missed here.
    Blocking.
    """
    if goal.state != "open":
        return None  # this goal ended already, maybe by this very call: nothing follows twice
    reason: dict[str, Any] = {"code": "target_missed", **finding.reason()}
    if finding.cause == "wrong_goal":
        reason["until_ms"] = now + autopsy.GOAL_REST_MS
    taught = lesson(goal, result, finding) if finding.cause not in autopsy.UNTAUGHT else ""
    if taught:
        reason["lesson"] = taught  # the goal names the lesson it left
    if store.settle_goal(goal, "missed", result, now, reason=reason).state != "missed":
        return None  # it had ended already in the store: nothing follows twice
    if taught:
        store.add_lesson(goal.project, taught)
    if finding.cause != "execution":
        return None
    ids = [str(item.id) for item in window(store, goal)]
    follow = replace(
        goal,
        id="",
        after_ms=_newest(store, goal.project, now),
        state="open",
        result={},
        opened_ms=now,
        settled_ms=0,
        trigger={
            "kind": autopsy.FOLLOW_UP,
            "runs": ids if goal.unit == "runs" else [],
            "proposals": ids if goal.unit == "proposals" else [],
        },
        parents=[{"kind": "goal", "id": goal.id}],
        reason={},
    )
    follow.prediction = _predicted(store, follow)
    return store.open_goal(follow)


def _open_wanted(
    store: FolioStore,
    wanted: list[Goal],
    still_open: list[Goal],
    replaced: list[Goal],
    after: int,
    now: int,
) -> bool:
    """Open what the record asks for, up to :data:`MAX_OPEN`. A new level goal takes the
    place of the level goals in ``replaced``, which end as superseded by it. When no level
    goal opens in their place (the one for the level the project is at now rests after a
    wrong goal), they end as given up: Folio fills no window above the project's level by
    itself, and a goal left open beside the ones opened here would break the cap. So none
    of them is open after this pass. True when a goal was opened or ended."""
    changed = False
    taken = {_key(goal) for goal in still_open}
    left = list(replaced)
    for goal in wanted:
        if len(still_open) >= MAX_OPEN:
            break
        if _key(goal) in taken:
            continue
        goal.after_ms, goal.opened_ms = after, now
        old, left = (left, []) if goal.kind == "level" else ([], left)
        goal.parents = [{"kind": "goal", "id": gone.id} for gone in old]
        goal.prediction = _predicted(store, goal)
        opened = store.open_goal(goal)
        for gone in old:
            why = {"code": "level_fell", "by": opened.id}
            store.settle_goal(gone, "superseded", gone.result, now, reason=why)
        still_open.append(opened)
        taken.add(_key(goal))
        changed = True
    for gone in left:
        store.settle_goal(gone, "given_up", gone.result, now, reason={"code": "level_fell"})
        changed = True
    return changed


def review(
    store: FolioStore, project: str, now: int, *, waiting: list[Waiting] | None = None
) -> bool:
    """End the goals that are decided, then open what the record asks for, all of it read
    from ``folio.db``: the project's level (:func:`.capability.last_runs`), each goal's own
    rows (:func:`window`, :func:`diagnose`), and the rows each rule that asks for a goal
    looks at, which the goal then holds (:func:`_wanted`). ``waiting``: a reviewer will be
    asked about a missed goal the counts cannot explain, so it stays open until then and is
    added to the list. True when a goal ended or was opened. Blocking.
    """
    changed = False
    # Only what ends after this moment counts for a new goal, never what led to it.
    newest = _newest(store, project, now)
    levels = capability.last_runs(store, project, until_ms=newest)
    level_now = int(capability.level(levels)["now"])
    still_open: list[Goal] = []
    replaced: list[Goal] = []
    for goal in store.goals(project, states=("open",)):
        seen = window(store, goal)
        result = _end(goal, seen)
        full = result["counted"] >= goal.span
        if goal.kind == "source" and goal.subject not in record.OWN_SOURCES:
            store.settle_goal(goal, "given_up", result, now, reason={"code": "source_off"})
            changed = True
        elif goal.kind == "level" and not full and level_now < _level(goal.subject):
            goal.result = result  # how far it got, written when its successor is open
            replaced.append(goal)
        elif not full:
            still_open.append(goal)
        else:
            ended = _judge(store, goal, seen, result, now, waiting=waiting)
            if not ended:
                still_open.append(goal)  # it waits for its reviewer
            changed = changed or ended
    rested = autopsy.resting(store, project, now)
    asked = _wanted(store, project, levels, newest)
    wanted = [goal for goal in asked if (goal.kind, goal.subject) not in rested]
    # The person said "not worth it" twice in a row on these kinds of goal (:mod:`.worth`).
    unworthy = worth.resting(store, project, now)
    if unworthy:
        wanted = [goal for goal in wanted if goal.kind not in unworthy]
        if "level" in unworthy:  # nothing takes the place of a level goal while the kind rests
            still_open, replaced = still_open + replaced, []
    return _open_wanted(store, wanted, still_open, replaced, newest, now) or changed


def give_up(store: FolioStore, project: str, code: str, now: int) -> bool:
    """End every open goal of a project whose windows can no longer be filled.

    ``code`` says why (``project_off``, ``project_gone``). Each goal keeps the numbers it
    had got to; none leaves a lesson. A goal whose window is full (it waited for its
    reviewer) is judged instead, without one. True when a goal ended.
    """
    found = store.goals(project, states=("open",))
    for goal in found:
        seen = window(store, goal)
        ended = _end(goal, seen)
        if ended["counted"] >= goal.span:
            # Measured to the end while it waited for its reviewer: judged, not given up.
            _judge(store, goal, seen, ended, now)
            continue
        store.settle_goal(goal, "given_up", ended, now, reason={"code": code})
    return bool(found)


# ------------------------------------------------------------------ the page


def to_json(
    goal: Goal, progress: dict[str, Any], readings: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A goal as the page gets it. ``readings``: its guardrails as :func:`guard` read them."""
    read = {str(r.get("metric")): r for r in readings or [] if isinstance(r, dict)}
    rails: list[dict[str, Any]] = []
    for rail in goal.guardrails:
        now = read.get(str(rail.get("metric")), {})
        rails.append(
            {
                "metric": rail.get("metric", ""),
                "baseline": rail.get("baseline", {}),
                "reading": {"counted": now.get("counted", 0), "value": now.get("value", 0)},
                "fell": bool(now.get("fell")),
                "too_few": bool(now.get("too_few")),
            }
        )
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
        "progress": {"counted": progress.get("counted", 0), "value": progress.get("value", 0)},
        "opened_ms": goal.opened_ms,
        "settled_ms": goal.settled_ms,
        "trigger": goal.trigger,
        "prediction": goal.prediction,
        "guardrails": rails,
        "parents": goal.parents,
        "reason": goal.reason,
    }


def page(store: FolioStore, project: str) -> list[dict[str, Any]]:
    """The project's goals for the page: the open ones first, then the newest settled. An
    open goal's progress is read from ``folio.db`` (:func:`window`). Blocking."""
    found = store.goals(project, limit=60)
    found.sort(key=lambda g: (g.state != "open", -(g.settled_ms or g.opened_ms)))
    shown: list[dict[str, Any]] = []
    for goal in found[:PAGE_GOALS]:
        numbers = _end(goal, window(store, goal)) if goal.state == "open" else goal.result
        readings = numbers.get("guardrails")
        shown.append(to_json(goal, numbers, readings if isinstance(readings, list) else None))
    return shown
