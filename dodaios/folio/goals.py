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
* ``parents``: the goals or lessons it came from, ``[{"kind", "id"}]``: the level goal it
  replaced, or the goal of its kind (and source) that was judged in the same pass.

None of these, and neither the target, is ever written again: the store has no
call that could, and ``folio.db`` itself refuses the update.

A goal ends in one of five ways, each with its numbers and a ``reason``:

* ``met`` / ``missed``: the window is full and the metric reached the target or
  did not. A missed goal leaves a lesson, and its reason names it (``lesson``: the id).
* ``met_at_a_cost``: the target was reached while a guardrail fell; the reason
  names the guardrail.
* ``given_up``: the window can no longer be filled (the project was switched
  off or is gone, or the source is no longer one Folio answers for, or the
  project fell below the level the goal counted while no goal for the level it
  is at now could take its place), or the person said "not this one" with a
  reason (:func:`not_this_one`). Folio then opens no goal of that kind and
  subject for :data:`NOT_THIS_ONE_MS`.
* ``superseded``: another goal replaced it (the project fell below the level
  the goal counted, so the goal for the level it is at now took its place).

Neither ``given_up`` nor ``superseded`` leaves a lesson: nothing was measured.

The person can also pin a goal (it stands first on the page and is never cut
from it, nor does it push an open goal off the page) and lock it (Folio does
not replace it: a locked goal is never superseded). Both marks live apart
from the bet (``FolioStore.mark_goal``).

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

What a goal changes is the choice of the next run: among the proposals Folio
may start by itself, one that counts toward an open goal of its project goes
first, unless the lot draws (:func:`.choice.counts_toward`, :mod:`.choice`).
Otherwise a goal is a measurement Folio commits to before the runs happen;
what it learns from goes into the lessons.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from . import capability, record
from .store import FolioStore, Goal, Proposal, Run

MAX_OPEN: Final[int] = 2
SOURCE_LOOK: Final[int] = 4
SOURCE_OPEN_AT: Final[int] = 2
SOURCE_TARGET: Final[int] = 1
SOURCE_SPAN: Final[int] = 4
NUDGES_LOOK: Final[int] = 5
NUDGES_OPEN_ABOVE: Final[int] = 2
NUDGES_TARGET: Final[int] = 1
NUDGES_SPAN: Final[int] = 5
#: Goals of one project the page gets beside the pinned ones: the open ones, then the newest
#: settled up to this many. Pinned and open goals are never cut.
PAGE_GOALS: Final[int] = 12
#: A prediction needs this many runs or proposals in the record; below it, one more
#: outcome would move the expected count by a third of the window or more.
PREDICT_FROM: Final[int] = 3
#: The longest reason the person gives for "not this one"; a discard's note takes as many.
REASON_CHARS: Final[int] = 300
#: After "not this one", how long Folio opens no goal of that kind and subject: as long as
#: a source rests, so the same rule cannot ask for the goal again on its next pass.
NOT_THIS_ONE_MS: Final[int] = record.REST_MS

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


def _level_runs(runs: list[Run], proposals: dict[str, Proposal], level: int) -> list[Run]:
    """The runs at ``level`` that count for the level, the newest first."""
    counted = (r for r in runs if r.state in capability.COUNTED)
    at = [r for r in counted if capability.level_of(r, proposals) == level]
    return sorted(at, key=lambda r: r.updated_ms, reverse=True)


def _level(subject: str) -> int:
    return int(subject) if subject.isdigit() else 1


def _history(kind: str, subject: str, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """Everything a goal of this kind counts, the newest first: runs, or proposals."""
    if kind == "source":
        return list(record.decided(proposals, subject))
    if kind == "level":
        return list(_level_runs(runs, {p.id: p for p in proposals}, _level(subject)))
    return list(record.settled(runs))


def _read(metric: str, items: Sequence[Any]) -> float:
    """One metric over these runs or proposals. The only place a metric is counted."""
    if metric == "clean_runs":
        return sum(1 for run in items if capability.clean(run))
    if metric == "bad_proposals":
        return sum(1 for proposal in items if proposal.state in record.UNWANTED)
    if metric == "started_proposals":
        return sum(1 for proposal in items if proposal.run)
    return record.median([record.nudges_of(run) for run in items])


def _window(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """The first ``span`` of what the goal counts that ended after it was opened."""
    found = _history(goal.kind, goal.subject, runs, proposals)
    after = [item for item in found if item.updated_ms > goal.after_ms]
    return after[::-1][: goal.span]


def measure(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any]:
    """``{"counted", "value"}``: how much of the goal's window is in, and its metric so far."""
    window = _window(goal, runs, proposals)
    return {"counted": len(window), "value": _read(goal.metric, window)}


def _at_least(metric: str) -> bool:
    return METRICS.get(metric) == "at_least"


def met(goal: Goal, value: float) -> bool:
    """``clean_runs`` asks for at least the target; the other goal metrics for at most."""
    return value >= goal.target if _at_least(goal.metric) else value <= goal.target


def guard(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> list[dict[str, Any]]:
    """Each guardrail read over the goal's window.

    One ``{"metric", "counted", "value", "fell", "too_few"}`` per guardrail. ``too_few``:
    the baseline held fewer than the window, so the two cannot be compared and the
    guardrail is not judged. ``fell``: the window is full and the metric is worse than its
    baseline over as many.
    """
    window = _window(goal, runs, proposals)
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


def predict(
    kind: str, subject: str, metric: str, span: int, runs: list[Run], proposals: list[Proposal]
) -> dict[str, Any]:
    """What the record so far says the metric will be over the next ``span``. Counts only.

    A count is the share so far applied to the window, rounded to a whole run or proposal;
    a median is expected to stay what it was.
    """
    found = _history(kind, subject, runs, proposals)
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


def lesson(goal: Goal, result: dict[str, Any]) -> str:
    """What a missed goal teaches, in English like every lesson (a coding agent reads it)."""
    value, counted = _number(result["value"]), result["counted"]
    if goal.kind == "level":
        return (
            f"Folio missed its own goal for level {_level(goal.subject) + 1}: {value} of "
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


def _bet(
    project: str,
    kind: str,
    subject: str,
    *,
    metric: str,
    target: int,
    span: int,
    unit: str,
    looked: Sequence[Any],
    behind: Sequence[Any],
    runs: list[Run],
    proposals: list[Proposal],
) -> Goal:
    """A goal with everything it holds when it opens.

    ``looked``: what the rule looked at (the baseline). ``behind``: the runs or proposals
    that made the rule ask for the goal.
    """
    ids = [str(item.id) for item in behind]
    last = _history(kind, subject, runs, proposals)[:span]
    rail = GUARDS[kind]
    return Goal(
        id="",
        project=project,
        kind=kind,
        subject=subject,
        metric=metric,
        target=target,
        span=span,
        unit=unit,
        baseline={"counted": len(looked), "value": _read(metric, looked)},
        trigger={
            "kind": TRIGGERS[kind],
            "runs": ids if unit == "runs" else [],
            "proposals": ids if unit == "proposals" else [],
        },
        prediction=predict(kind, subject, metric, span, runs, proposals),
        guardrails=[
            {"metric": rail, "baseline": {"counted": len(last), "value": _read(rail, last)}}
        ],
    )


def _wanted(project: str, runs: list[Run], proposals: list[Proposal]) -> list[Goal]:
    """The goals the record asks for right now, in the order they are opened."""
    by_id = {p.id: p for p in proposals}
    wanted: list[Goal] = []
    level_now = int(capability.level(runs, by_id)["now"])
    if level_now < capability.TOP:
        last = _level_runs(runs, by_id, level_now)[: capability.WINDOW]
        wanted.append(
            _bet(
                project,
                "level",
                str(level_now),
                metric="clean_runs",
                target=capability.NEED_CLEAN,
                span=capability.WINDOW,
                unit="runs",
                looked=last,
                behind=last,
                runs=runs,
                proposals=proposals,
            )
        )
    for source in record.OWN_SOURCES:
        looked = record.decided(proposals, source)[:SOURCE_LOOK]
        unwanted = [p for p in looked if p.state in record.UNWANTED]
        if len(unwanted) >= SOURCE_OPEN_AT:
            wanted.append(
                _bet(
                    project,
                    "source",
                    source,
                    metric="bad_proposals",
                    target=SOURCE_TARGET,
                    span=SOURCE_SPAN,
                    unit="proposals",
                    looked=looked,
                    behind=unwanted,
                    runs=runs,
                    proposals=proposals,
                )
            )
    ended = record.settled(runs)[:NUDGES_LOOK]
    middle = record.median([record.nudges_of(r) for r in ended])
    if len(ended) >= NUDGES_LOOK and middle > NUDGES_OPEN_ABOVE:
        wanted.append(
            _bet(
                project,
                "nudges",
                "",
                metric="median_nudges",
                target=NUDGES_TARGET,
                span=NUDGES_SPAN,
                unit="runs",
                looked=ended,
                behind=ended,
                runs=runs,
                proposals=proposals,
            )
        )
    return wanted


def _key(goal: Goal) -> tuple[str, str]:
    """One goal of a kind is open at a time; of the ``source`` kind, one per source."""
    return (goal.kind, goal.subject if goal.kind == "source" else "")


def _end(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any]:
    """The numbers a goal ends with: its metric and one reading per guardrail."""
    return {**measure(goal, runs, proposals), "guardrails": guard(goal, runs, proposals)}


def _judge(store: FolioStore, goal: Goal, result: dict[str, Any], now: int) -> Goal:
    """End a goal whose window is full: by its target first, then by its guardrails.

    A missed goal leaves :func:`lesson`, kept in the same step as its end, and its reason
    names the lesson by id (``lesson``), so the page finds it whatever its words.
    """
    fell = [rail["metric"] for rail in result["guardrails"] if rail["fell"]]
    reason: dict[str, Any]
    taught = ""
    if not met(goal, result["value"]):
        state, reason = "missed", {"code": "target_missed"}
        taught = lesson(goal, result)
    elif fell:
        state, reason = "met_at_a_cost", {"code": "guardrail_fell", "guardrails": fell}
    else:
        state, reason = "met", {"code": "target_met"}
    return store.settle_goal(goal, state, result, now, reason=reason, lesson=taught)


def _open_wanted(
    store: FolioStore,
    wanted: list[Goal],
    still_open: list[Goal],
    replaced: list[Goal],
    after: int,
    now: int,
    *,
    judged: Sequence[Goal] = (),
) -> bool:
    """Open what the record asks for, up to :data:`MAX_OPEN`. A new level goal takes the
    place of the level goals in ``replaced``, which end as superseded by it. When no level
    goal opens in their place (the person said "not this one" to the one for the level the
    project is at now), they end as given up: Folio fills no window above the project's
    level by itself, and a goal left open beside the ones opened here would break the cap.
    So none of them is open after this pass.

    A goal opened here names as its parents the goals it replaced and the goals of its kind
    (and source) in ``judged``: the ones judged in this same pass, which it follows. True
    when a goal was opened or ended."""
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
        before = [done for done in judged if _key(done) == _key(goal)]
        goal.parents = [{"kind": "goal", "id": gone.id} for gone in [*old, *before]]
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
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal], now: int
) -> bool:
    """End the goals that are decided, then open what the record asks for.

    True when a goal ended or was opened.
    """
    changed = False
    level_now = int(capability.level(runs, {p.id: p for p in proposals})["now"])
    locked = {key for key, mark in store.goal_marks(project).items() if mark["locked"]}
    still_open: list[Goal] = []
    replaced: list[Goal] = []
    judged: list[Goal] = []
    for goal in store.goals(project, states=("open",)):
        result = _end(goal, runs, proposals)
        full = result["counted"] >= goal.span
        if goal.kind == "source" and goal.subject not in record.OWN_SOURCES:
            store.settle_goal(goal, "given_up", result, now, reason={"code": "source_off"})
            changed = True
        elif (
            goal.kind == "level"
            and not full
            and level_now < _level(goal.subject)
            and goal.id not in locked  # the person locked it: Folio does not replace it
        ):
            goal.result = result  # how far it got, written when its successor is open
            replaced.append(goal)
        elif not full:
            still_open.append(goal)
        else:
            judged.append(_judge(store, goal, result, now))
            changed = True
    # Only what ends after this moment counts for a new goal, never what led to it.
    newest = max([now, *(r.updated_ms for r in runs), *(p.updated_ms for p in proposals)])
    refused = _turned_down(store, project, now)
    asked = _wanted(project, runs, proposals)
    wanted = [goal for goal in asked if (goal.kind, goal.subject) not in refused]
    opened = _open_wanted(store, wanted, still_open, replaced, newest, now, judged=judged)
    return opened or changed


def give_up(
    store: FolioStore,
    project: str,
    runs: list[Run],
    proposals: list[Proposal],
    code: str,
    now: int,
) -> bool:
    """End every open goal of a project whose windows can no longer be filled.

    ``code`` says why (``project_off``, ``project_gone``). Each goal keeps the numbers it
    had got to; none leaves a lesson. True when a goal ended.
    """
    found = store.goals(project, states=("open",))
    for goal in found:
        ended = _end(goal, runs, proposals)
        store.settle_goal(goal, "given_up", ended, now, reason={"code": code})
    return bool(found)


def not_this_one(
    store: FolioStore,
    goal: Goal,
    why: str,
    runs: list[Run],
    proposals: list[Proposal],
    now: int,
) -> Goal:
    """The person's "not this one": an open goal ends as ``given_up`` with their reason.

    ``reason`` is ``{"code": "not_this_one", "text", "until_ms"}``: until ``until_ms`` Folio
    opens no goal of the same kind and subject (:data:`NOT_THIS_ONE_MS`). The goal keeps
    the numbers it had got to and leaves no lesson: nothing was measured to the end.
    """
    text = " ".join(why.split())[:REASON_CHARS]
    if goal.state != "open" or not text:
        return goal
    reason = {"code": "not_this_one", "text": text, "until_ms": now + NOT_THIS_ONE_MS}
    return store.settle_goal(goal, "given_up", _end(goal, runs, proposals), now, reason=reason)


def _turned_down(store: FolioStore, project: str, now: int) -> set[tuple[str, str]]:
    """The kinds and subjects of goal the person said "not this one" to, while that holds."""
    refused: set[tuple[str, str]] = set()
    for goal in store.goals(project, states=("given_up",), limit=60):
        said = goal.reason
        if said.get("code") == "not_this_one" and int(said.get("until_ms") or 0) > now:
            refused.add((goal.kind, goal.subject))
    return refused


# ------------------------------------------------------------------ the page


def _counted(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """The runs or proposals the goal counted, the oldest first: its window so far, and for
    a goal that ended, what was in when it ended."""
    window = _window(goal, runs, proposals)
    if goal.state == "open":
        return window
    counted = goal.result.get("counted")
    if isinstance(counted, int):
        return window[:counted]
    return [item for item in window if item.updated_ms <= goal.settled_ms]


def _item(item: Run | Proposal, titles: dict[str, str]) -> dict[str, Any]:
    """A run or a proposal a goal names, as the page opens it.

    ``{"id", "kind", "title", "outcome", "run", "at_ms"}``: ``outcome`` is how a run ended
    (``record.OUTCOMES``) or the state of a proposal; ``run`` the run to open, if any.
    """
    if isinstance(item, Run):
        outcome = record.outcome(item) if item.state in record.SETTLED else item.state
        return {
            "id": item.id,
            "kind": "run",
            "title": titles.get(item.proposal, ""),
            "outcome": outcome,
            "run": item.id,
            "at_ms": item.updated_ms,
        }
    return {
        "id": item.id,
        "kind": "proposal",
        "title": item.title,
        "outcome": item.state,
        "run": item.run,
        "at_ms": item.updated_ms,
    }


def _behind(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """The runs or proposals the goal's trigger names that the record still holds, newest
    first."""
    trigger = goal.trigger
    wanted = {str(i) for i in [*trigger.get("runs", []), *trigger.get("proposals", [])]}
    found: list[Any] = [r for r in runs if r.id in wanted]
    found += [p for p in proposals if p.id in wanted]
    return sorted(found, key=lambda item: item.updated_ms, reverse=True)


def _lesson_of(goal: Goal, lessons: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The lesson a missed goal left: the one its reason names by id (:func:`_judge`).

    A goal missed before its reason named the lesson is matched by the words :func:`lesson`
    writes, which every lesson of a missed goal begins with. ``None`` when it left none or
    the record no longer holds it.
    """
    if goal.state != "missed":
        return None
    named = str(goal.reason.get("lesson") or "")
    if named:
        found = [known for known in lessons if str(known.get("id")) == named]
    elif {"value", "counted"} <= set(goal.result):
        said = " ".join(lesson(goal, goal.result).split())
        found = [known for known in lessons if str(known.get("text", "")).startswith(said)]
    else:
        found = []
    if not found:
        return None
    known = found[0]
    return {
        "id": str(known["id"]),
        "text": str(known.get("text", "")),
        "ts_ms": int(known.get("ts_ms") or 0),
    }


def to_json(
    goal: Goal,
    progress: dict[str, Any],
    readings: list[dict[str, Any]] | None = None,
    *,
    marks: dict[str, bool] | None = None,
    window: list[dict[str, Any]] | None = None,
    behind: list[dict[str, Any]] | None = None,
    lesson_left: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A goal as the page gets it. ``readings``: its guardrails as :func:`guard` read them.

    ``marks``: the person's pin and lock. ``window``: what it counted, the oldest first, as
    :func:`_item` writes it. ``behind``: the runs or proposals its trigger names, the same
    way. ``lesson_left``: the lesson it left (``{"id", "text", "ts_ms"}``), if any.
    """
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
        "pinned": bool((marks or {}).get("pinned")),
        "locked": bool((marks or {}).get("locked")),
        "window": window or [],
        "behind": behind or [],
        "followed": {"lesson": lesson_left},
    }


def _page_goals(store: FolioStore, project: str, marks: dict[str, dict[str, bool]]) -> list[Goal]:
    """The goals the page shows, in its order: the pinned ones first, then the open ones,
    then the newest settled up to :data:`PAGE_GOALS` goals. Neither a pinned goal, however
    old, nor an open goal is ever cut, however many goals are pinned."""
    found = store.goals(project, limit=60)
    held = {goal.id for goal in found}
    found += [goal for goal in store.goals(project, states=("open",)) if goal.id not in held]
    held = {goal.id for goal in found}
    for key, mark in marks.items():
        pinned = store.goal(key) if mark["pinned"] and key not in held else None
        if pinned is not None:
            found.append(pinned)

    def newest(goal: Goal) -> int:
        return -(goal.settled_ms or goal.opened_ms)

    def pin(goal: Goal) -> bool:
        return bool(marks.get(goal.id, {}).get("pinned"))

    pins = sorted(
        (goal for goal in found if pin(goal)), key=lambda g: (g.state != "open", newest(g))
    )
    opened = sorted((g for g in found if g.state == "open" and not pin(g)), key=newest)
    settled = sorted((g for g in found if g.state != "open" and not pin(g)), key=newest)
    chosen = [*pins, *opened, *settled[: max(0, PAGE_GOALS - len(pins) - len(opened))]]
    return chosen


def page(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal]
) -> list[dict[str, Any]]:
    """The project's goals for the page (:func:`_page_goals`), each with what it counted,
    what led to it and the lesson it left."""
    marks = store.goal_marks(project)
    chosen = _page_goals(store, project, marks)
    titles = {p.id: p.title for p in proposals}
    missed = any(goal.state == "missed" for goal in chosen)
    lessons = store.lessons(project, limit=200, kind="warning") if missed else []
    shown: list[dict[str, Any]] = []
    for goal in chosen:
        numbers = _end(goal, runs, proposals) if goal.state == "open" else goal.result
        readings = numbers.get("guardrails")
        shown.append(
            to_json(
                goal,
                numbers,
                readings if isinstance(readings, list) else None,
                marks=marks.get(goal.id),
                window=[_item(item, titles) for item in _counted(goal, runs, proposals)],
                behind=[_item(item, titles) for item in _behind(goal, runs, proposals)],
                lesson_left=_lesson_of(goal, lessons),
            )
        )
    return shown
