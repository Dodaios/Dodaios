"""What Folio knows about its own work: plain counting over settled runs, no model.

Everything here is read from ``folio.db`` and counted again each time; nothing
is estimated.

* A **cell** is one kind of work in one project: the ``(source, kind, level)``
  of a proposal. A run is of the cell its proposal had when the run was opened
  (:attr:`.store.Run.cell`), whatever the proposal's kind or level became
  after. Per cell the record counts how all its runs ended (merged as built,
  merged after the person changed it, closed or rejected, failed, declined)
  and the median number of follow-up orders they needed, read from
  ``folio.db`` however far back they lie (:func:`cells`). Its newest
  :data:`NEWEST` settled runs are read one by one: every rule below looks at
  no more of them. Its last :data:`LAST_RUNS` are named (id, outcome and when
  it ended), so the page can name each and open its entry of the history.
* **Learning progress** of a cell compares how many of its last
  :data:`PROGRESS_SPAN` settled runs merged as built with the
  :data:`PROGRESS_SPAN` before. With fewer runs than both spans the answer is
  "too few runs to say". It is always counts, "x of n", never a percentage.
  The choice of the next run (:mod:`.choice`) reads it in either direction
  (:meth:`Cell.change`): a fall is progress too, of a skill being lost.
* A cell is **mastered** while :data:`MASTERED_CLEAN` of its last
  :data:`MASTERED_SPAN` settled runs merged as built and the newest of them did.
  A cell that was mastered just before one of its last :data:`MASTERED_SPAN`
  settled runs and is not mastered now is **losing ground** (``standing``
  ``losing``): its clean merges fell short of that rule (fewer than
  :data:`MASTERED_CLEAN` of the last :data:`MASTERED_SPAN`, or not the newest),
  so the choice prefers it again.
* A cell whose newest :data:`CELL_REST_AFTER` settled runs hold no clean merge
  is no learning field: it **rests** (``standing`` ``resting``) for
  :data:`REST_MS` from its newest settled run, like a source. While it rests
  Folio starts none of its proposals by itself; the person can seal them, and a
  clean merge ends the rest at once.
* Per **source** of proposals the record counts what was proposed, started,
  declined by the coding agent, discarded by the person and merged, and when
  one of its proposals last changed. A source whose last
  :data:`REST_AFTER` decided proposals were all declined or discarded is
  **rested**: for :data:`REST_MS` Folio starts none of its proposals by itself
  (they still show, and the person can seal them). A later merge of one of its
  proposals ends the rest. Both are read from ``folio.db`` (:func:`decided`,
  the read a source's goal makes too), however far back the proposals lie. The
  rest is stored (``rests``), with the counts that began it, so the page can say
  since when and why.

A run that was stopped or held is not an end: its proposal is offered again,
so it is not counted. The person's own ideas (source ``person``) are counted
but never rested: they always wait for the person anyway.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Final

from . import capability
from .store import FolioStore, Proposal, Rest, Run, cell_parts, nudges, scope

#: How a run can end for good.
SETTLED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed", "declined"})
#: The ways a settled run is counted, in the order the page lists them.
OUTCOMES: Final[tuple[str, ...]] = ("clean", "corrected", "closed", "failed", "declined")
#: Proposal states after which nothing more happens to a proposal.
DECIDED: Final[frozenset[str]] = frozenset(
    {"merged", "closed", "rejected", "failed", "declined", "discarded"}
)
#: The ends that say the proposal was not worth making.
UNWANTED: Final[frozenset[str]] = frozenset({"declined", "discarded"})
#: The sources Folio answers for itself (``person`` is the person's own idea).
OWN_SOURCES: Final[tuple[str, ...]] = ("issue", "scout", "signal", "idea")
REST_AFTER: Final[int] = 3
REST_MS: Final[int] = 14 * 86_400_000
PROGRESS_SPAN: Final[int] = 4
MASTERED_SPAN: Final[int] = 5
MASTERED_CLEAN: Final[int] = 4
#: A cell whose newest this many settled runs hold no clean merge rests (#2346). Six: a kind
#: of work that merges one time in five at first and better with every run (the learnable
#: work of the harness, docs/folio-verification.md) fails six in a row about one time in
#: twenty, while one that never merges is let go after six tries.
CELL_REST_AFTER: Final[int] = 6
#: How many of a cell's last settled runs the page gets one by one, to name each
#: and open its entry of the history: five, the span "mastered" is read from.
LAST_RUNS: Final[int] = MASTERED_SPAN
#: How many of a cell's newest settled runs are read one by one: as many as its longest rule
#: looks at. Losing ground reads the :data:`MASTERED_SPAN` before each of the last
#: :data:`MASTERED_SPAN`; progress reads 8, a rest 6 and the page 5. The others are counted.
NEWEST: Final[int] = max(2 * MASTERED_SPAN, 2 * PROGRESS_SPAN, CELL_REST_AFTER, LAST_RUNS)
#: How many of a project's proposals the overview's list of sources reads.
PROPOSALS_READ: Final[int] = 800

CellKey = tuple[str, str, int]


def outcome(run: Run) -> str:
    """How a settled run ended, as one of :data:`OUTCOMES`."""
    if run.state == "merged":
        return "clean" if capability.clean(run) else "corrected"
    return run.state


def nudges_of(run: Run) -> int:
    return nudges(run.data)


def median(values: list[int]) -> float:
    return float(statistics.median(values)) if values else 0.0


def cell_of(proposal: Proposal) -> CellKey:
    return (proposal.source, proposal.kind, proposal.level)


@dataclass(frozen=True, slots=True)
class Cell:
    source: str
    kind: str
    level: int
    #: How its newest settled runs ended, the newest first: read from ``folio.db``
    #: (:func:`cells`), the newest :data:`NEWEST`.
    outcomes: tuple[str, ...] = ()
    #: The ids of those runs, in the same order.
    runs: tuple[str, ...] = ()
    #: When each of those runs came to its end, in the same order.
    ended_ms: tuple[int, ...] = ()
    #: How its settled runs older than those ended, counted in the order of
    #: :data:`OUTCOMES`; empty when there are none.
    older: tuple[int, ...] = ()
    #: The median number of follow-up orders all its settled runs needed.
    nudges: float = 0.0

    def count(self, ended: str) -> int:
        """How many of all its settled runs ended as ``ended``, one of :data:`OUTCOMES`."""
        return self.outcomes.count(ended) + (self.older[OUTCOMES.index(ended)] if self.older else 0)

    @property
    def settled(self) -> int:
        return len(self.outcomes) + sum(self.older)

    @property
    def clean(self) -> int:
        return self.count("clean")

    def _mastered_after(self, skip: int) -> bool:
        """Was the cell mastered once its newest ``skip`` settled runs are left out?"""
        last = self.outcomes[skip : skip + MASTERED_SPAN]
        return (
            len(last) >= MASTERED_SPAN
            and last[0] == "clean"
            and last.count("clean") >= MASTERED_CLEAN
        )

    @property
    def mastered(self) -> bool:
        """:data:`MASTERED_CLEAN` of the last :data:`MASTERED_SPAN` merged as built, the
        newest of them too."""
        return self._mastered_after(0)

    @property
    def losing(self) -> bool:
        """Losing ground: mastered just before one of its last :data:`MASTERED_SPAN` settled
        runs, and not mastered now."""
        return not self.mastered and any(
            self._mastered_after(skip) for skip in range(1, MASTERED_SPAN + 1)
        )

    def resting(self, now: int) -> bool:
        """No clean merge in its newest :data:`CELL_REST_AFTER` settled runs, the newest of
        them less than :data:`REST_MS` before ``now``."""
        newest = self.outcomes[:CELL_REST_AFTER]
        return (
            len(newest) >= CELL_REST_AFTER
            and "clean" not in newest
            and bool(self.ended_ms)
            and now < self.ended_ms[0] + REST_MS
        )

    def standing(self, now: int) -> str:
        """``resting``, ``losing`` or ``""``: what the page shows beyond the counts."""
        if self.resting(now):
            return "resting"
        return "losing" if self.losing else ""

    def change(self) -> tuple[int, int]:
        """Learning progress for the choice, in either direction: the clean merges among the
        newest ``span`` settled runs minus those among the ``span`` before, and ``span``:
        :data:`PROGRESS_SPAN`, or half the runs while there are fewer than twice that."""
        span = min(PROGRESS_SPAN, self.settled // 2)
        recent = self.outcomes[:span].count("clean")
        before = self.outcomes[span : 2 * span].count("clean")
        return recent - before, span

    def progress(self) -> dict[str, Any]:
        """The last :data:`PROGRESS_SPAN` settled runs against the ones before, in counts."""
        needed = 2 * PROGRESS_SPAN
        if self.settled < needed:
            return {"verdict": "too_few", "settled": self.settled, "needed": needed}
        recent = self.outcomes[:PROGRESS_SPAN].count("clean")
        before = self.outcomes[PROGRESS_SPAN:needed].count("clean")
        verdict = "better" if recent > before else "worse" if recent < before else "same"
        return {
            "verdict": verdict,
            "settled": self.settled,
            "needed": needed,
            "recent": {"clean": recent, "of": PROGRESS_SPAN},
            "before": {"clean": before, "of": PROGRESS_SPAN},
        }

    def to_json(self, now: int) -> dict[str, Any]:
        counts = {name: self.count(name) for name in OUTCOMES}
        return {
            "source": self.source,
            "kind": self.kind,
            "level": self.level,
            "settled": self.settled,
            **counts,
            "nudges": self.nudges,
            "mastered": self.mastered,
            "progress": self.progress(),
            "last": self.last(),
            "standing": self.standing(now),
        }

    def last(self) -> list[dict[str, Any]]:
        """Its last :data:`LAST_RUNS` settled runs, the newest first: id, outcome, when it ended."""
        return [
            {"id": run, "outcome": ended, "at_ms": at}
            for run, ended, at in zip(
                self.runs[:LAST_RUNS], self.outcomes, self.ended_ms, strict=False
            )
        ]


def cells(
    store: FolioStore, project: str, keys: Collection[CellKey] | None = None
) -> dict[CellKey, Cell]:
    """Every kind of work of ``project`` that has a settled run, or those of ``keys`` that
    have one, read from ``folio.db`` however far back its runs lie
    (:meth:`.FolioStore.cell_record`): each run in the cell it was started in. Of each, its
    newest :data:`NEWEST` settled runs one by one, and how all of them ended, counted over an
    index from what each run keeps (``runs.corrected``, ``runs.nudges``) and read as
    :func:`outcome` and :func:`nudges_of` read a run. What the choice of the next run and
    the page's kinds of work are read from. Blocking."""
    named = None if keys is None else sorted({scope(*key) for key in keys})
    found: dict[CellKey, Cell] = {}
    for cell, (counted, newest) in store.cell_record(
        project, states=SETTLED, cells=named, newest=NEWEST
    ).items():
        key = cell_parts(cell)
        if key is None:
            continue
        ends: Counter[str] = Counter()
        needed: Counter[int] = Counter()
        for state, corrected, nudged, times in counted:
            data = {"corrected": corrected, "nudges": nudged}
            ended = Run("", "", project, state=state, data=data)
            ends[outcome(ended)] += times
            needed[nudges_of(ended)] += times
        shown = tuple(outcome(run) for run in newest)
        found[key] = Cell(
            *key,
            outcomes=shown,
            runs=tuple(run.id for run in newest),
            ended_ms=tuple(run.updated_ms for run in newest),
            older=tuple(ends[name] - shown.count(name) for name in OUTCOMES),
            nudges=median(list(needed.elements())),
        )
    return found


# ------------------------------------------------------------------ sources


def decided(store: FolioStore, project: str, source: str, **within: Any) -> list[Proposal]:
    """The proposals of ``source`` in ``project`` nothing more happens to, read from
    ``folio.db`` in the order they were last changed ``within`` a time and a limit
    (:meth:`.FolioStore.proposals_ended`, the newest first unless ``within`` says
    otherwise): what a source's rest and its goal (``goals.py``) are read from. Blocking."""
    return store.proposals_ended(project, states=DECIDED, source=source, **within)


def sync_rests(store: FolioStore, project: str, now: int) -> bool:
    """Begin and end rests as ``folio.db`` says. True when something changed. Blocking.

    A rest ends early with a merge of one of the source's proposals after it began;
    otherwise it runs out by itself. Its row stays until then, so the same three
    proposals never begin a second rest.
    """
    stored = {rest.source: rest for rest in store.rests(project)}
    changed = False
    for source in OWN_SOURCES:
        rest = stored.get(source)
        if rest is not None and store.proposals_ended(
            project, states=("merged",), source=source, after_ms=rest.since_ms, limit=1
        ):
            store.clear_rest(project, source)
            rest, changed = None, True
        streak = decided(store, project, source, limit=REST_AFTER)
        if len(streak) < REST_AFTER or any(p.state not in UNWANTED for p in streak):
            continue
        if rest is not None and rest.last == streak[0].id:
            continue
        since = streak[0].updated_ms or now
        store.set_rest(
            Rest(
                project=project,
                source=source,
                since_ms=since,
                until_ms=since + REST_MS,
                declined=sum(1 for p in streak if p.state == "declined"),
                discarded=sum(1 for p in streak if p.state == "discarded"),
                last=streak[0].id,
            )
        )
        changed = True
    return changed


def resting(store: FolioStore, project: str, now: int) -> dict[str, Rest]:
    """The sources of ``project`` that are rested right now."""
    return {rest.source: rest for rest in store.rests(project) if rest.until_ms > now}


def sources(proposals: list[Proposal], rests: dict[str, Rest]) -> list[dict[str, Any]]:
    """Per source: what was proposed, started, declined, discarded and merged, when one of
    its proposals last changed, and its rest."""
    out: list[dict[str, Any]] = []
    for source in sorted({p.source for p in proposals}):
        own = [p for p in proposals if p.source == source]
        rest = rests.get(source)
        out.append(
            {
                "source": source,
                "proposed": len(own),
                "started": sum(1 for p in own if p.run),
                "declined": sum(1 for p in own if p.state == "declined"),
                "discarded": sum(1 for p in own if p.state == "discarded"),
                "merged": sum(1 for p in own if p.state == "merged"),
                # When something last happened to one of its proposals: the time of its row.
                "at_ms": max(p.updated_ms for p in own),
                "rest": None
                if rest is None
                else {
                    "since_ms": rest.since_ms,
                    "until_ms": rest.until_ms,
                    "declined": rest.declined,
                    "discarded": rest.discarded,
                },
            }
        )
    return out


def resting_cells(found: dict[CellKey, Cell], now: int) -> frozenset[CellKey]:
    """The cells that rest right now: Folio starts none of their proposals by itself."""
    return frozenset(key for key, cell in found.items() if cell.resting(now))


def to_json(
    found: dict[CellKey, Cell], proposals: list[Proposal], rests: dict[str, Rest], now: int
) -> dict[str, Any]:
    """One project's record as the page draws it, as it stands at ``now``: its kinds of work
    (``found``, :func:`cells`) and, for the list of its sources, the proposals it read."""
    ordered = sorted(found.values(), key=lambda c: (c.level, c.kind, c.source))
    return {
        "cells": [cell.to_json(now) for cell in ordered],
        "sources": sources(proposals, rests),
    }
