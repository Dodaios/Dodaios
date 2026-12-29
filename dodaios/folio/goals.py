"""The goals Folio sets itself: measurable bets on its own record.

Fixed rules write three kinds of goal from the record; one small model call may compose
others from the grammar below, and Python checks each against the record before it counts.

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
  did not. A missed goal leaves a lesson.
* ``met_at_a_cost``: the target was reached while a guardrail fell; the reason
  names the guardrail.
* ``given_up``: the window can no longer be filled (the project was switched
  off or is gone, or the source is no longer one Folio answers for), or, for a
  composed goal, the project's work no longer reaches its subject
  (:data:`IDLE_WINDOWS`).
* ``superseded``: another goal replaced it (the project fell below the level
  the goal counted, so the goal for the level it is at now took its place, or
  the open goal that already holds that subject and metric did).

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

Every goal is a sentence of one small grammar (:class:`Sentence`):
``<subject, metric, direction, target, window, guardrails>``. The subject is the
project (or the project at one level), a cell, a source or a folder
(:data:`SUBJECTS`); the metric, its direction and the guardrails it implies come
from the registry in :mod:`.metrics`, which is kernel code. The three kinds above
are three fixed sentences (:data:`FIXED`). A fourth kind, ``composed``, is any
other sentence: one small model call may write up to :data:`MAX_COMPOSED` of
them when a seat is free (:func:`compose_step`), and Python checks each before it
counts (:func:`refusal`): a known subject, a registered metric, a target the
baseline allows, a window within limits, and no duplicate: no goal on the same
subject and metric is open or waits, ended within :data:`DUPLICATE_MS`, or was
turned down by the person ("Not this one", :func:`discard`) within as long. A
composed goal opens by itself in modes 2 and 3 and waits for the person's seal in
mode 1; while it waits it takes one of the :data:`MAX_OPEN` places, against the
fixed rules too. The fixed rules open nothing on a subject and metric an open or
waiting goal already holds, so no two goals are the same bet at once. Every step
on a project's goals holds one lock per ``folio.db`` (:func:`_step`) from its first
read to its last write, so two steps in two threads never take one place.

What a goal is measured with is kernel code: all of ``dodaios/folio/`` stands in
``EVIDENCE_PATHS`` (``dodaios/self_change/surfaces.py``), so no self-change can edit
the registry (:mod:`.metrics`) that counts each metric, this file that chooses which
runs and proposals a goal counts and judges it, the store that keeps what it is judged
against, or the modules that write the facts the registry counts. A goal only names a
metric; nothing it holds can change how the metric is counted, and no subject of the
grammar is the assistant's own permissions, budgets, modes or accounts. Only Folio's
own work is a subject: the person's own ideas (``person``) are no source, cell or
proposal a goal counts.

What a goal changes: nothing by itself. It is a measurement Folio commits to
before the runs happen; what it learns from goes into the lessons and into the
choice of the next run (:mod:`.choice`).
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
import weakref
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any, Final

from loguru import logger

from dodaios.core.trigger_context import CapacityDeferred

from . import capability, metrics, record
from .store import GOAL_ENDS, FolioStore, Goal, Project, Proposal, Run, new_id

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
#: A prediction needs this many runs or proposals in the record; below it, one more
#: outcome would move the expected count by a third of the window or more.
PREDICT_FROM: Final[int] = 3

#: Every metric a goal or a guardrail can name, and the way it must go: the kernel's
#: registry (:mod:`.metrics`), read, never written here.
METRICS: Final[dict[str, str]] = {name: m.way for name, m in metrics.REGISTRY.items()}
#: What a goal can be about. Nothing else: the grammar has no subject for the assistant's
#: own permissions, budgets, modes or accounts, so no goal can aim at them.
SUBJECTS: Final[tuple[str, ...]] = ("project", "cell", "source", "folder")
#: The three fixed kinds as sentences of the grammar: their subject and their metric. The
#: goal's ``subject`` column holds which one (a level, a source, or nothing: the project).
FIXED: Final[dict[str, tuple[str, str]]] = {
    "level": ("project", "clean_runs"),
    "source": ("source", "bad_proposals"),
    "nudges": ("project", "median_nudges"),
}
#: What each kind of goal must not make worse on its way to the target: the guardrail
#: its metric implies in the registry.
GUARDS: Final[dict[str, str]] = {
    kind: metrics.REGISTRY[metric].guards[0] for kind, (_subject, metric) in FIXED.items()
}
#: The observation that opens each kind of goal.
TRIGGERS: Final[dict[str, str]] = {
    "level": "below_top_level",
    "source": "unwanted_proposals",
    "nudges": "many_follow_ups",
}
#: The kind of a goal composed from the grammar rather than opened by a fixed rule; also
#: its ``trigger.kind``.
COMPOSED: Final[str] = "composed"
#: One composing call writes at most this many goals (fewer when fewer slots are free).
MAX_COMPOSED: Final[int] = 2
#: A composed goal's window, in runs or proposals. Below 3 one outcome decides it (the
#: prediction needs 3 as well); above 10 it stays open for days of Folio's own work.
SPAN_MIN: Final[int] = 3
SPAN_MAX: Final[int] = 10
#: How far a count's target may lie from its baseline: 2 of every 5 of the window (at
#: least 1). From 1 of 5 a goal may ask for 2 or 3 of 5, never 5 of 5.
BAND: Final[tuple[int, int]] = (2, 5)
#: How far a median's target may lie from its baseline: half of it (at least 1).
MEDIAN_BAND: Final[tuple[int, int]] = (1, 2)
#: A goal on the same subject and metric that ended this recently is a duplicate: as long
#: as a source rests, so the record has had time to move before the same bet is made again.
DUPLICATE_MS: Final[int] = record.REST_MS
#: At most one composing call per project in this time.
COMPOSE_EVERY_MS: Final[int] = 86_400_000
#: The model is asked only once the project has this many settled runs: below it no
#: subject has a full baseline for the shortest window and most for none.
COMPOSE_FROM: Final[int] = 10
#: A composed goal that waits for the person's seal (mode 1) longer than this is dropped.
WAIT_MS: Final[int] = record.REST_MS
#: The folders and cells the model is shown at most.
SHOWN: Final[int] = 12
#: A composed goal gives up once the project's own work since it opened would have filled
#: its window this many times over while its own window is still not full: its subject gets
#: a fortieth of the work or less. A subject Folio rests comes back after a while, so this
#: is generous: in the simulated world (``composed``, seeds 1 to 24) a goal on the least
#: chosen of four cells filled its window within 26 windows of the project's work at the
#: slowest.
IDLE_WINDOWS: Final[int] = 40
_META_WAITING: Final[str] = "goals.waiting."
#: The composed goals the person turned down ("Not this one"), kept for DUPLICATE_MS.
_META_TURNED_DOWN: Final[str] = "goals.turned_down."
_META_COMPOSED: Final[str] = "goals.composed."
#: One lock per ``folio.db`` for the steps on its goals (:func:`_step`).
_STEPS: Final[weakref.WeakKeyDictionary[FolioStore, threading.RLock]] = weakref.WeakKeyDictionary()
_STEPS_GUARD: Final[threading.Lock] = threading.Lock()


def _step(store: FolioStore) -> threading.RLock:
    """The lock one step on a store's goals holds from its first read to its last write.

    :func:`review`, :func:`give_up`, :func:`offer`, :func:`seal` and :func:`discard` each
    decide what they write from the open goals and the goals that wait for the seal, and
    they run in different threads (the learning pass, the person's seal, the composing
    step); without it two of them could both see the same free place, or one could write
    back a waiting list another had just changed or emptied. Reentrant; taken before any
    lock of the store, never while one is held."""
    with _STEPS_GUARD:
        lock = _STEPS.get(store)
        if lock is None:
            lock = _STEPS[store] = threading.RLock()
        return lock


# ------------------------------------------------------------------ the grammar


@dataclass(frozen=True, slots=True)
class Sentence:
    """A goal in the grammar: ``<subject, metric, direction, target, window, guardrails>``.

    ``subject`` is one of :data:`SUBJECTS` and ``of`` says which one: for the project
    ``""`` (every run that ended) or a level (``"2"``: the runs at that level that count
    for the level); for a cell ``"source/kind/level"``; for a source its name; for a
    folder its path with a closing ``/``. ``span`` is the window, in the metric's unit.
    """

    subject: str
    of: str
    metric: str
    direction: str
    target: int
    span: int
    guardrails: tuple[str, ...] = ()

    def key(self) -> tuple[str, str, str]:
        """What makes two goals the same bet: the subject and the metric."""
        return (self.subject, self.of, self.metric)

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "guardrails": list(self.guardrails)}


def _way(metric: str) -> str:
    found = metrics.get(metric)
    return found.way if found is not None else ""


def _unit(metric: str) -> str:
    found = metrics.get(metric)
    return found.unit if found is not None else ""


def _shape(metric: str) -> str:
    found = metrics.get(metric)
    return found.shape if found is not None else ""


def _split(subject: str) -> tuple[str, str]:
    """A composed goal's ``subject`` column, ``"<subject>:<of>"``, as its two parts."""
    head, _sep, tail = subject.partition(":")
    return head, tail


def sentence_of(goal: Goal) -> Sentence:
    """The sentence a goal is: a fixed kind's from :data:`FIXED`, a composed one's as stored."""
    if goal.kind in FIXED:
        subject, of = FIXED[goal.kind][0], goal.subject
    else:
        subject, of = _split(goal.subject)
    rails = tuple(str(rail.get("metric") or "") for rail in goal.guardrails)
    return Sentence(subject, of, goal.metric, _way(goal.metric), goal.target, goal.span, rails)


def _fixed(kind: str, subject: str, metric: str) -> Sentence:
    """The sentence a fixed kind counts with; target, window and guardrails do not matter."""
    if kind in FIXED:
        return Sentence(FIXED[kind][0], subject, metric, _way(metric), 0, 0)
    head, tail = _split(subject)
    return Sentence(head, tail, metric, _way(metric), 0, 0)


def _level_runs(runs: list[Run], proposals: dict[str, Proposal], level: int) -> list[Run]:
    """The runs at ``level`` that count for the level, the newest first."""
    counted = (r for r in runs if r.state in capability.COUNTED)
    at = [r for r in counted if capability.level_of(r, proposals) == level]
    return sorted(at, key=lambda r: r.updated_ms, reverse=True)


def _level(subject: str) -> int:
    return int(subject) if subject.isdigit() else 1


def cell_name(proposal: Proposal) -> str:
    """A cell as the grammar names it: ``"source/kind/level"``."""
    return f"{proposal.source}/{proposal.kind}/{proposal.level}"


def _folders(run: Run) -> set[str]:
    """Every folder a run's change touched, each with all the folders above it."""
    found: set[str] = set()
    for path in run.data.get("changed") or []:
        parts = str(path).replace("\\", "/").strip("/").split("/")[:-1]
        for end in range(1, len(parts) + 1):
            found.add("/".join(parts[:end]) + "/")
    return found


def _about(said: Sentence, proposal: Proposal) -> bool:
    """Does this proposal belong to the sentence's subject?"""
    if said.subject == "project":
        return not said.of or proposal.level == _level(said.of)
    if said.subject == "source":
        return proposal.source == said.of
    if said.subject == "cell":
        return cell_name(proposal) == said.of
    return False


def _own(proposal: Proposal) -> bool:
    """A proposal Folio answers for: from one of its own sources, never the person's idea."""
    return proposal.source in record.OWN_SOURCES


def _items(said: Sentence, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """Everything a sentence counts, the newest first: runs that ended, or decided proposals
    of Folio's own sources (the person's own ideas are theirs, whatever the subject)."""
    if _unit(said.metric) == "proposals":
        if said.subject == "source":
            return list(record.decided(proposals, said.of))
        decided = sorted(
            (p for p in proposals if p.state in record.DECIDED and _own(p)),
            key=lambda p: p.updated_ms,
            reverse=True,
        )
        return [p for p in decided if _about(said, p)]
    by_id = {p.id: p for p in proposals}
    if said.subject == "project" and said.of:
        return list(_level_runs(runs, by_id, _level(said.of)))
    ended = record.settled(runs)
    if said.subject == "project":
        return list(ended)
    if said.subject == "folder":
        return [run for run in ended if said.of in _folders(run)]
    return [
        run
        for run in ended
        if (proposal := by_id.get(run.proposal)) is not None and _about(said, proposal)
    ]


def _history(
    kind: str, subject: str, runs: list[Run], proposals: list[Proposal], metric: str = ""
) -> list[Any]:
    """Everything a goal of this kind counts, the newest first: runs, or proposals."""
    return _items(_fixed(kind, subject, metric or FIXED.get(kind, ("", ""))[1]), runs, proposals)


def _read(metric: str, items: Sequence[Any]) -> float:
    """One metric over these runs or proposals, counted by the kernel's registry."""
    return metrics.read(metric, items)


def _window(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """The first ``span`` of what the goal counts that ended after it was opened."""
    found = _history(goal.kind, goal.subject, runs, proposals, goal.metric)
    after = [item for item in found if item.updated_ms > goal.after_ms]
    return after[::-1][: goal.span]


def measure(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any]:
    """``{"counted", "value"}``: how much of the goal's window is in, and its metric so far."""
    window = _window(goal, runs, proposals)
    return {"counted": len(window), "value": _read(goal.metric, window)}


def _at_least(metric: str) -> bool:
    return METRICS.get(metric) == "at_least"


def met(goal: Goal, value: float) -> bool:
    """A metric the registry counts ``at_least`` asks for at least the target (``clean_runs``,
    ``started_proposals``); one counted ``at_most`` for at most."""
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
    found = _history(kind, subject, runs, proposals, metric)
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
    if _shape(metric) == "median":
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
    if goal.kind == "nudges":
        return (
            f"Folio missed its own goal to need fewer follow-up orders: the median over "
            f"{counted} runs was {value}, the goal was at most {goal.target}."
        )
    said = sentence_of(goal)
    way = "at least" if said.direction == "at_least" else "at most"
    return (
        f"Folio missed its own goal composed for {_named(said)}: {said.metric} was {value} "
        f"over {counted} {goal.unit}, the goal was {way} {goal.target}."
    )


def _named(said: Sentence) -> str:
    """A sentence's subject in English, for a lesson a coding agent reads."""
    if said.subject == "project":
        return f"the project's level-{said.of} work" if said.of else "the project"
    return f"the {said.subject} '{said.of}'"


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
    guards: Sequence[str] = (),
) -> Goal:
    """A goal with everything it holds when it opens.

    ``looked``: what the rule looked at (the baseline). ``behind``: the runs or proposals
    that made the rule ask for the goal. ``guards``: a composed goal's guardrails (a fixed
    kind has the one in :data:`GUARDS`).
    """
    ids = [str(item.id) for item in behind]
    last = _history(kind, subject, runs, proposals, metric)[:span]
    rails = [GUARDS[kind]] if kind in GUARDS else list(guards)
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
            "kind": TRIGGERS.get(kind, COMPOSED),
            "runs": ids if unit == "runs" else [],
            "proposals": ids if unit == "proposals" else [],
        },
        prediction=predict(kind, subject, metric, span, runs, proposals),
        guardrails=[
            {"metric": rail, "baseline": {"counted": len(last), "value": _read(rail, last)}}
            for rail in rails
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
    """One goal of a kind is open at a time; of the ``source`` kind, one per source; a
    composed goal by its subject and metric."""
    if goal.kind == COMPOSED:
        return (goal.kind, f"{goal.subject} {goal.metric}")
    return (goal.kind, goal.subject if goal.kind == "source" else "")


def _end(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any]:
    """The numbers a goal ends with: its metric and one reading per guardrail."""
    return {**measure(goal, runs, proposals), "guardrails": guard(goal, runs, proposals)}


def _judge(store: FolioStore, goal: Goal, result: dict[str, Any], now: int) -> None:
    """End a goal whose window is full: by its target first, then by its guardrails."""
    fell = [rail["metric"] for rail in result["guardrails"] if rail["fell"]]
    reason: dict[str, Any]
    if not met(goal, result["value"]):
        state, reason = "missed", {"code": "target_missed"}
    elif fell:
        state, reason = "met_at_a_cost", {"code": "guardrail_fell", "guardrails": fell}
    else:
        state, reason = "met", {"code": "target_met"}
    if store.settle_goal(goal, state, result, now, reason=reason).state == "missed":
        store.add_lesson(goal.project, lesson(goal, result))


def _open_wanted(
    store: FolioStore,
    wanted: list[Goal],
    still_open: list[Goal],
    replaced: list[Goal],
    after: int,
    now: int,
    *,
    drafts: Sequence[Sentence],
) -> bool:
    """Open what the record asks for, up to :data:`MAX_OPEN` goals open or waiting for the
    seal. ``drafts``: the composed goals that wait; each holds its place, and its subject and
    metric, against the fixed rules too, so the person's seal never finds either taken. No
    goal opens on a subject and metric an open goal holds, a composed one included: one bet
    is counted, judged and taught from once. A new level goal takes the place of the level
    goals in ``replaced``, which end as superseded by it, or by the open goal that already
    holds its subject and metric; until then they keep their places. True when a goal was
    opened or superseded."""
    changed = False
    waits = len(drafts)
    taken = {_key(goal) for goal in still_open}
    holders = {sentence_of(goal).key(): goal for goal in still_open}
    bets = set(holders) | {said.key() for said in drafts}
    for goal in wanted:
        old = replaced if goal.kind == "level" else []
        if len(still_open) + waits + len(replaced) - len(old) >= MAX_OPEN:
            break
        bet = sentence_of(goal).key()
        if _key(goal) in taken or bet in bets:
            if old and bet in holders:
                _supersede(store, old, holders[bet].id, now)
                replaced, changed = [], True
            continue
        goal.after_ms, goal.opened_ms = after, now
        goal.parents = [{"kind": "goal", "id": gone.id} for gone in old]
        opened = store.open_goal(goal)
        _supersede(store, old, opened.id, now)
        if old:
            replaced = []
        still_open.append(opened)
        taken.add(_key(goal))
        bets.add(bet)
        changed = True
    return changed


def _supersede(store: FolioStore, old: Sequence[Goal], by: str, now: int) -> None:
    """End the level goals the project fell below: the goal ``by`` holds their place now."""
    for gone in old:
        why = {"code": "level_fell", "by": by}
        store.settle_goal(gone, "superseded", gone.result, now, reason=why)


def _since(goal: Goal, runs: list[Run], proposals: list[Proposal]) -> int:
    """How much of the project's own work, in the goal's unit (its runs that ended, or its
    decided proposals), ended after the goal opened."""
    whole = _items(Sentence("project", "", goal.metric, "", 0, 0), runs, proposals)
    return sum(1 for item in whole if item.updated_ms > goal.after_ms)


def _idle(
    goal: Goal, runs: list[Run], proposals: list[Proposal], result: dict[str, Any]
) -> dict[str, Any] | None:
    """Why a composed goal whose window is not full gives up: since it opened, the project's
    own work would have filled the window :data:`IDLE_WINDOWS` times over (:func:`_since`),
    so its subject is no longer where the work goes. ``None`` while it is not so. A fixed
    goal never gives up this way."""
    if goal.kind != COMPOSED:
        return None
    since = _since(goal, runs, proposals)
    if since < IDLE_WINDOWS * goal.span:
        return None
    return {"code": "subject_idle", "project": since, "counted": result["counted"]}


def review(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal], now: int
) -> bool:
    """End the goals that are decided, then open what the record asks for.

    True when a goal ended or was opened.
    """
    with _step(store):
        changed = False
        level_now = int(capability.level(runs, {p.id: p for p in proposals})["now"])
        still_open: list[Goal] = []
        replaced: list[Goal] = []
        for goal in store.goals(project, states=("open",)):
            result = _end(goal, runs, proposals)
            full = result["counted"] >= goal.span
            if goal.kind == "source" and goal.subject not in record.OWN_SOURCES:
                store.settle_goal(goal, "given_up", result, now, reason={"code": "source_off"})
                changed = True
            elif goal.kind == "level" and not full and level_now < _level(goal.subject):
                goal.result = result  # how far it got, written when its successor is open
                replaced.append(goal)
            elif not full and (idle := _idle(goal, runs, proposals, result)) is not None:
                store.settle_goal(goal, "given_up", result, now, reason=idle)
                changed = True
            elif not full:
                still_open.append(goal)
            else:
                _judge(store, goal, result, now)
                changed = True
        # Only what ends after this moment counts for a new goal, never what led to it.
        newest = max([now, *(r.updated_ms for r in runs), *(p.updated_ms for p in proposals)])
        wanted = _wanted(project, runs, proposals)
        drafts = _sentences(waiting(store, project, now))
        opened = _open_wanted(store, wanted, still_open, replaced, newest, now, drafts=drafts)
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
    had got to; none leaves a lesson. The composed goals that wait for the seal are dropped
    too: set now, none could be filled either. The person did not turn them down, so they
    are not remembered as such. True when a goal ended or one that waited was dropped.
    """
    with _step(store):
        found = store.goals(project, states=("open",))
        for goal in found:
            ended = _end(goal, runs, proposals)
            store.settle_goal(goal, "given_up", ended, now, reason={"code": code})
        drafts = waiting(store, project, now)
        if drafts:
            _keep_waiting(store, project, [])
        return bool(found or drafts)


# ------------------------------------------------------------------ composed goals

#: How a model is asked to compose goals. It sees the record in counts and the registry,
#: never a setting; Python checks whatever it answers (:func:`refusal`).
_INSTRUCTION: Final[str] = (
    "You choose what Folio, an assistant that runs coding agents on a person's project, "
    "aims for next. Compose at most {room} goals. Each is one sentence of this grammar: a "
    'subject (one of `subjects`) and which one in `of` (for the project "" or a level '
    'such as "2", a cell as source/kind/level, a source by its name, a folder by its '
    "path ending in /), a metric from `metrics` with its direction exactly as listed, a "
    "whole-number target and a window of {low} to {high} of the metric's unit. Pick what "
    "the record shows is weak, and a target a little better than its last window: not "
    "already reached, and for a count at most 2 of every 5 of the window away. Never a "
    "subject and metric listed in `goals`. Return "
    '{{"goals": [{{"subject": "", "of": "", "metric": "", "direction": "", "target": 0, '
    '"window": 0}}]}}, with an empty list when nothing is worth a goal.'
)

#: What composing a goal asks a model for: a JSON object, given an instruction and data.
Ask = Callable[[str, Any], Awaitable[dict[str, Any]]]


def _whole(value: Any) -> int | None:
    """A whole number from plain data; ``None`` for anything else (also ``True``)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse(data: Any) -> Sentence | None:
    """A sentence from plain data (a model's answer, a goal that waits for the seal);
    ``None`` when the data is not shaped like one. Whether it may count is :func:`refusal`'s."""
    if not isinstance(data, dict):
        return None
    target = _whole(data.get("target"))
    span = _whole(data.get("window", data.get("span")))
    rails = data.get("guardrails") or []
    if target is None or span is None or not isinstance(rails, list):
        return None
    subject, of = str(data.get("subject") or ""), str(data.get("of") or "").strip()
    if subject == "folder" and of:
        of = of.replace("\\", "/").strip("/") + "/"
    return Sentence(
        subject,
        of,
        str(data.get("metric") or ""),
        str(data.get("direction") or ""),
        target,
        span,
        tuple(str(rail) for rail in rails),
    )


def known(subject: str, runs: list[Run], proposals: list[Proposal]) -> set[str]:
    """What ``of`` may be for a subject: only what the record holds, and of sources and cells
    only Folio's own: the person's own ideas are no subject a goal may aim at."""
    if subject == "project":
        return {"", *(str(p.level) for p in proposals)}
    if subject == "source":
        return {p.source for p in proposals} & set(record.OWN_SOURCES)
    if subject == "cell":
        return {cell_name(p) for p in proposals if _own(p)}
    if subject == "folder":
        return {folder for run in record.settled(runs) for folder in _folders(run)}
    return set()


def _band(metric: str, baseline: float, span: int) -> int:
    """How far a composed goal's target may lie from its baseline (:data:`BAND`)."""
    if _shape(metric) == "median":
        top, bottom = MEDIAN_BAND
        return max(1, math.ceil(baseline * top / bottom))
    top, bottom = BAND
    return max(1, span * top // bottom)


def _reached(metric: str, value: float, target: int) -> bool:
    return value >= target if metrics.at_least(metric) else value <= target


def _malformed(said: Sentence, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any] | None:
    """Why a sentence is no sentence this project's grammar can count; ``None`` when it is."""
    if said.subject not in SUBJECTS or said.of not in known(said.subject, runs, proposals):
        return {"code": "subject_unknown", "subject": said.subject, "of": said.of}
    metric = metrics.get(said.metric)
    if metric is None:
        return {"code": "metric_unregistered", "metric": said.metric}
    if said.subject == "folder" and metric.unit != "runs":
        return {"code": "unit", "metric": said.metric, "unit": metric.unit}
    if said.direction != metric.way:
        return {"code": "direction", "direction": said.direction, "registered": metric.way}
    for rail in said.guardrails:
        guard_metric = metrics.get(rail)
        if guard_metric is None or guard_metric.unit != metric.unit or rail == said.metric:
            return {"code": "guardrail_unregistered", "guardrail": rail}
    if not SPAN_MIN <= said.span <= SPAN_MAX:
        return {"code": "window", "span": said.span, "min": SPAN_MIN, "max": SPAN_MAX}
    return None


def _last(said: Sentence, runs: list[Run], proposals: list[Proposal]) -> list[Any]:
    """A sentence's baseline: the last ``span`` of what it counts that ended before now."""
    return _items(said, runs, proposals)[: said.span]


def _unworthy(said: Sentence, runs: list[Run], proposals: list[Proposal]) -> dict[str, Any] | None:
    """The minimal criterion: a goal is not already met and not out of reach of its baseline,
    the last window before now (:func:`_last`). ``None`` when the sentence meets it."""
    looked = _last(said, runs, proposals)
    if len(looked) < said.span:
        return {"code": "too_few", "counted": len(looked), "needed": said.span}
    baseline = {"counted": len(looked), "value": _read(said.metric, looked)}
    if _reached(said.metric, baseline["value"], said.target):
        return {"code": "already_met", "baseline": baseline, "target": said.target}
    band = _band(said.metric, baseline["value"], said.span)
    # No metric of the registry is ever below 0 (counts, and medians of counts or whole
    # hours), and a count is never above its window: such a target can never be met.
    beyond = said.target < 0 or (_shape(said.metric) == "count" and said.target > said.span)
    if beyond or abs(said.target - baseline["value"]) > band:
        return {"code": "out_of_reach", "baseline": baseline, "target": said.target, "band": band}
    return None


def _duplicate(
    said: Sentence, taken: Sequence[Sentence], ended: Sequence[Goal], refused: Sequence[Sentence]
) -> dict[str, Any] | None:
    """A goal on the same subject and metric is open or waits (``taken``), ended within
    DUPLICATE_MS (``ended``, :func:`_ended`), or the person turned it down within as long
    (``refused``, :func:`turned_down`)."""
    if any(other.key() == said.key() for other in taken):
        return {"code": "duplicate", "of": "open"}
    for goal in ended:
        if sentence_of(goal).key() == said.key():
            return {"code": "duplicate", "of": goal.id}
    if any(other.key() == said.key() for other in refused):
        return {"code": "duplicate", "of": "turned_down"}
    return None


def refusal(
    said: Sentence,
    runs: list[Run],
    proposals: list[Proposal],
    *,
    taken: Sequence[Sentence],
    ended: Sequence[Goal],
    room: int,
    refused: Sequence[Sentence] = (),
) -> dict[str, Any] | None:
    """Why a composed sentence may not become a goal; ``None`` when it may.

    ``taken``: the sentences of the open goals and of those that wait for the seal.
    ``ended``: the goals that ended within DUPLICATE_MS. ``refused``: the sentences the
    person turned down within as long. ``room``: how many more goals may be open. The
    reason is ``{"code", ...}`` with the numbers behind it: first a free place, then the
    grammar (:func:`_malformed`), the minimal criterion (:func:`_unworthy`) and duplicates.
    """
    if room <= 0:
        return {"code": "full", "open": MAX_OPEN}
    return (
        _malformed(said, runs, proposals)
        or _unworthy(said, runs, proposals)
        or _duplicate(said, taken, ended, refused)
    )


def _open_composed(
    store: FolioStore,
    project: str,
    said: Sentence,
    runs: list[Run],
    proposals: list[Proposal],
    now: int,
) -> Goal:
    """Open a checked sentence as a goal of the kind ``composed``, as a bet like any other, with
    exactly the guardrails the sentence holds (:func:`_guarded`)."""
    looked = _last(said, runs, proposals)
    goal = _bet(
        project,
        COMPOSED,
        f"{said.subject}:{said.of}",
        metric=said.metric,
        target=said.target,
        span=said.span,
        unit=_unit(said.metric),
        looked=looked,
        behind=looked,
        runs=runs,
        proposals=proposals,
        guards=said.guardrails,
    )
    # Only what ends after this moment counts for the goal, never what led to it.
    goal.after_ms = max([now, *(r.updated_ms for r in runs), *(p.updated_ms for p in proposals)])
    goal.opened_ms = now
    return store.open_goal(goal)


def _kept(store: FolioStore, key: str, now: int, within: int) -> list[dict[str, Any]]:
    """The sentences kept under one ``meta`` key, ``[{"sentence", "at_ms", ...}]``, the
    oldest first; one older than ``within`` is left out."""
    raw = store.meta(key, "[]") or "[]"
    try:
        found = json.loads(raw)
    except ValueError:
        logger.warning("folio: the goals kept as {} could not be read", key)
        return []
    if not isinstance(found, list):
        return []
    return [
        item
        for item in found
        if isinstance(item, dict)
        and parse(item.get("sentence")) is not None
        and now - int(item.get("at_ms") or 0) < within
    ]


def waiting(store: FolioStore, project: str, now: int) -> list[dict[str, Any]]:
    """The composed goals that wait for the person's seal (mode 1), the oldest first:
    ``[{"id", "sentence", "at_ms"}]``. One older than :data:`WAIT_MS` is no longer offered."""
    return _kept(store, _META_WAITING + project, now, WAIT_MS)


def turned_down(store: FolioStore, project: str, now: int) -> list[dict[str, Any]]:
    """The composed goals the person turned down ("Not this one") within DUPLICATE_MS, the
    oldest first: ``[{"sentence", "at_ms"}]``. Each is a duplicate for as long."""
    return _kept(store, _META_TURNED_DOWN + project, now, DUPLICATE_MS)


def _sentences(items: Sequence[dict[str, Any]]) -> list[Sentence]:
    return [said for item in items if (said := parse(item.get("sentence"))) is not None]


def _keep_waiting(store: FolioStore, project: str, items: list[dict[str, Any]]) -> None:
    store.set_meta(_META_WAITING + project, json.dumps(items))


def _ended(store: FolioStore, project: str, now: int) -> list[Goal]:
    """The goals that ended within DUPLICATE_MS, however long before they were opened."""
    return store.goals(project, states=GOAL_ENDS, settled_after=now - DUPLICATE_MS)


def _room(
    store: FolioStore, project: str, now: int, *, leave: str = ""
) -> tuple[int, list[Sentence], list[Goal], list[Sentence]]:
    """How many more goals may be open, the sentences already taken (open or waiting, less
    the waiting one ``leave``), the goals that ended within DUPLICATE_MS, and the sentences
    the person turned down within as long. Every open goal counts, however old."""
    open_goals = store.goals(project, states=("open",))
    drafts = [item for item in waiting(store, project, now) if item.get("id") != leave]
    taken = [sentence_of(goal) for goal in open_goals] + _sentences(drafts)
    refused = _sentences(turned_down(store, project, now))
    return MAX_OPEN - len(open_goals) - len(drafts), taken, _ended(store, project, now), refused


def _guarded(said: Sentence) -> Sentence:
    """The sentence with every guardrail it is judged by: the ones its metric implies in the
    registry, then any it names. What waits for the seal is what the seal opens."""
    found = metrics.get(said.metric)
    implied = found.guards if found is not None else ()
    return replace(said, guardrails=tuple(dict.fromkeys([*implied, *said.guardrails])))


def offer(
    store: FolioStore,
    project: str,
    said: Sentence,
    runs: list[Run],
    proposals: list[Proposal],
    now: int,
    *,
    mode: int,
) -> dict[str, Any]:
    """A composed sentence, checked, then opened (modes 2 and 3) or put up for the person's
    seal (mode 1), with all its guardrails (:func:`_guarded`); or refused, with its reason.

    ``{"state": "open", "goal"}``, ``{"state": "waiting", "id"}`` or
    ``{"state": "refused", "reason"}``.
    """
    said = _guarded(said)
    with _step(store):
        room, taken, ended, refused = _room(store, project, now)
        reason = refusal(
            said, runs, proposals, taken=taken, ended=ended, room=room, refused=refused
        )
        if reason is not None:
            return {"state": "refused", "reason": reason}
        if mode <= 1:
            item = {"id": new_id(), "sentence": said.to_json(), "at_ms": now}
            _keep_waiting(store, project, [*waiting(store, project, now), item])
            return {"state": "waiting", "id": item["id"]}
        goal = _open_composed(store, project, said, runs, proposals, now)
        return {"state": "open", "goal": goal.id}


def seal(
    store: FolioStore,
    project: str,
    item_id: str,
    runs: list[Run],
    proposals: list[Proposal],
    now: int,
) -> dict[str, Any]:
    """The person's seal on a composed goal that waits: checked again against the record as
    it is now, then opened. A refusal leaves it waiting and says why."""
    with _step(store):
        drafts = waiting(store, project, now)
        item = next((d for d in drafts if d.get("id") == item_id), None)
        said = parse(item.get("sentence")) if item is not None else None
        if said is None:
            return {"state": "refused", "reason": {"code": "not_waiting"}}
        room, taken, ended, refused = _room(store, project, now, leave=item_id)
        reason = refusal(
            said, runs, proposals, taken=taken, ended=ended, room=room, refused=refused
        )
        if reason is not None:
            return {"state": "refused", "reason": reason}
        goal = _open_composed(store, project, said, runs, proposals, now)
        _keep_waiting(store, project, [d for d in drafts if d.get("id") != item_id])
        return {"state": "open", "goal": goal.id}


def discard(store: FolioStore, project: str, item_id: str, now: int) -> bool:
    """The person does not want a composed goal that waits ("Not this one"). It is dropped
    and remembered as turned down: for DUPLICATE_MS no goal on its subject and metric is
    composed again (:func:`turned_down`), and the model is told so. True when one was
    dropped."""
    with _step(store):
        drafts = waiting(store, project, now)
        kept = [d for d in drafts if d.get("id") != item_id]
        _keep_waiting(store, project, kept)
        gone = [{"sentence": d["sentence"], "at_ms": now} for d in drafts if d not in kept]
        if gone:
            refused = [*turned_down(store, project, now), *gone]
            store.set_meta(_META_TURNED_DOWN + project, json.dumps(refused))
        return bool(gone)


def _listed(
    store: FolioStore,
    project: str,
    now: int,
    open_goals: list[Goal],
    drafts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The subjects and metrics a composed goal may not take, as the model is shown them:
    each sentence with its ``state``, ``open``, ``waiting``, ``turned_down`` (the person's
    "Not this one") or how it ended within DUPLICATE_MS. One per subject and metric, all of
    them: a bet left out is one the model would compose again."""
    listed = [{**sentence_of(goal).to_json(), "state": "open"} for goal in open_goals]
    listed += [{**dict(item["sentence"]), "state": "waiting"} for item in drafts]
    refused = turned_down(store, project, now)
    listed += [{**dict(item["sentence"]), "state": "turned_down"} for item in refused[::-1]]
    listed += [{**sentence_of(g).to_json(), "state": g.state} for g in _ended(store, project, now)]
    seen: set[tuple[Any, Any, Any]] = set()
    shown: list[dict[str, Any]] = []
    for item in listed:
        key = (item.get("subject"), item.get("of"), item.get("metric"))
        if key not in seen:
            seen.add(key)
            shown.append(item)
    return shown


def _shown(
    runs: list[Run],
    proposals: list[Proposal],
    listed: list[dict[str, Any]],
    room: int,
) -> dict[str, Any]:
    """What the composing model sees: the registry and the record in counts, nothing else.
    ``listed``: the subjects and metrics already taken (:func:`_listed`)."""
    found = record.cells(runs, {p.id: p for p in proposals if _own(p)})
    cells = sorted(found.values(), key=lambda cell: -cell.settled)[:SHOWN]
    folders: dict[str, int] = {}
    for run in record.settled(runs):
        for folder in _folders(run):
            folders[folder] = folders.get(folder, 0) + 1
    busiest = sorted(folders.items(), key=lambda item: (-item[1], item[0]))[:SHOWN]
    sources = [s for s in record.sources(proposals, {}) if s["source"] in record.OWN_SOURCES]
    return {
        "subjects": list(SUBJECTS),
        "metrics": metrics.describe(),
        "project": {
            "settled_runs": len(record.settled(runs)),
            "decided_proposals": sum(1 for p in proposals if p.state in record.DECIDED and _own(p)),
            "levels": sorted({p.level for p in proposals}),
        },
        "cells": [
            {
                "cell": f"{cell.source}/{cell.kind}/{cell.level}",
                "settled": cell.settled,
                **{name: cell.outcomes.count(name) for name in record.OUTCOMES},
                "median_nudges": record.median(list(cell.nudges)),
            }
            for cell in cells
        ],
        "sources": [
            {key: source[key] for key in ("source", "proposed", "started", "declined", "discarded")}
            for source in sources
        ],
        "folders": [{"folder": folder, "runs": count} for folder, count in busiest],
        "goals": listed,
        "limits": {"goals": room, "window": [SPAN_MIN, SPAN_MAX]},
    }


def _asking(
    store: FolioStore,
    key: str,
    now: int,
    facts: Callable[[str], tuple[list[Run], list[Proposal]]],
) -> tuple[list[Run], list[Proposal], int, dict[str, Any]] | None:
    """Blocking: what one composing call is given, ``(runs, proposals, room, shown)``, or
    ``None`` when no call is due: one in :data:`COMPOSE_EVERY_MS`, a record of
    :data:`COMPOSE_FROM` settled runs, and a free place."""
    last = store.meta(_META_COMPOSED + key, "") or ""
    if last.isdigit() and now - int(last) < COMPOSE_EVERY_MS:
        return None
    runs, proposals = facts(key)
    open_goals = store.goals(key, states=("open",))
    drafts = waiting(store, key, now)
    open_now = len(open_goals)
    room = min(MAX_COMPOSED, MAX_OPEN - open_now - len(drafts))
    if room <= 0 or len(record.settled(runs)) < COMPOSE_FROM:
        return None
    shown = _shown(runs, proposals, _listed(store, key, now, open_goals, drafts), room)
    return runs, proposals, room, shown


def _offer_all(
    store: FolioStore,
    project: Project,
    answer: Any,
    runs: list[Run],
    proposals: list[Proposal],
    room: int,
    now: int,
) -> int:
    """Blocking: stamp the call, then offer each sentence it wrote, at most ``room`` of them.
    How many were opened or put up for the seal."""
    store.set_meta(_META_COMPOSED + project.key, str(now))
    written = answer.get("goals") if isinstance(answer, dict) else None
    made = 0
    for item in written[:room] if isinstance(written, list) else []:
        said = parse(item)
        if said is None:
            logger.info("folio: a composed goal was not a sentence of the grammar")
            continue
        result = offer(store, project.key, said, runs, proposals, now, mode=project.mode)
        if result["state"] == "refused":
            logger.info("folio: a composed goal was refused ({})", result["reason"]["code"])
            continue
        made += 1
    return made


async def compose_step(
    store: FolioStore,
    project: Project,
    ask: Ask,
    now: int,
    facts: Callable[[str], tuple[list[Run], list[Proposal]]],
) -> int:
    """Compose goals from the grammar for one project, when there is room for one.

    At most once in :data:`COMPOSE_EVERY_MS`, and only once the project has
    :data:`COMPOSE_FROM` settled runs, one model call (``ask``: the background seat
    research uses, a subscription or a local model) writes up to :data:`MAX_COMPOSED`
    sentences; each is offered (:func:`offer`). When no seat is free, ``ask`` defers:
    nothing is composed, nothing fails, and the next pass may try again. ``facts``: the
    project's runs and proposals (``Folio._facts``, blocking). Every read and write of the
    store, and the lock of the goal steps, is taken in a worker thread: the serving loop only
    waits for the model. Returns how many goals were opened or put up for the seal.
    """
    asking = await asyncio.to_thread(_asking, store, project.key, now, facts)
    if asking is None:
        return 0
    runs, proposals, room, shown = asking
    instruction = _INSTRUCTION.format(room=room, low=SPAN_MIN, high=SPAN_MAX)
    try:
        answer = await ask(instruction, shown)
    except CapacityDeferred as exc:
        logger.debug("folio: no free seat to compose goals ({})", type(exc).__name__)
        return 0
    return await asyncio.to_thread(_offer_all, store, project, answer, runs, proposals, room, now)


def waiting_page(store: FolioStore, project: str, now: int) -> list[dict[str, Any]]:
    """The composed goals that wait for the person's seal, as the page gets them."""
    return [
        {"id": str(item["id"]), "sentence": item["sentence"], "at_ms": int(item["at_ms"])}
        for item in waiting(store, project, now)
    ]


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
        # The registry's direction, so the page never keeps its own copy of it.
        "direction": _way(goal.metric),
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


def page(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal]
) -> list[dict[str, Any]]:
    """The project's goals for the page: the open ones first, however long ago they opened,
    then the newest settled."""
    found = store.goals(project, states=("open",))
    found += store.goals(project, states=GOAL_ENDS, limit=60)
    found.sort(key=lambda g: (g.state != "open", -(g.settled_ms or g.opened_ms)))
    shown: list[dict[str, Any]] = []
    for goal in found[:PAGE_GOALS]:
        numbers = _end(goal, runs, proposals) if goal.state == "open" else goal.result
        readings = numbers.get("guardrails")
        shown.append(to_json(goal, numbers, readings if isinstance(readings, list) else None))
    return shown
