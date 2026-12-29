"""A lesson keeps its place in front of coding agents only while its runs do not end worse.

Every lesson in ``folio.db`` (``store.py``, table ``lessons``) carries:

* its **cell**: the kind of work it was learned in, ``"source/kind/level"`` of the
  proposal whose run taught it (``store.scope``). A lesson no run taught (a
  missed goal's) has none and applies to the whole project;
* the **run** it came from;
* its **uses**: how many prompts sent to a coding agent held it, and **shown_in**:
  the cells of the runs those prompts were for. The run keeps which lessons its
  prompt held (``data["lessons"]``). All are written only once the prompt was
  sent (``FolioStore.offered``);
* its **state**: ``active``, or ``archived`` with the counts that archived it.

**Scope.** A run is offered the lessons of its own cell that share its words,
best first; lessons from elsewhere in the project only when none of its own
cell does (``FolioStore.offer``). An archived lesson is never offered.

**Where it applies**: its own cell and every cell it was put in front of
(:func:`applies_in`); every cell of the project for a lesson without one.

**Worth**, in counts (:func:`worth`). Among the settled runs of the cells it
applies in, leaving out the run it came from:

* *with it*: the runs whose prompt held it;
* *without it*: the runs that started before it existed, and the later ones
  whose prompt did not hold it.

A run that started after the lesson but before Folio wrote down what prompts
held is counted on neither side. Each side reads "x of n merged as built", in
all and cell by cell. With fewer than :data:`MIN_RUNS` on either side the
answer is "too few runs to say", and nothing is decided. The runs are read from
``folio.db`` whole, by cell (``FolioStore.settled_runs``), never through the
newest runs and proposals the overview lists, so no verdict depends on how much
else the project did since.

**Archived** (:func:`review`). A lesson is archived when its runs merged as
built less often with it than without it, and by more than chance: were the
lesson no different from its absence, a split this uneven or more would come
about less than once in 20 (:data:`CHANCE`). The runs with it are compared only
with runs of their own cell: in one cell this is the one-sided exact test over
the two counts (Fisher's); over several, the cells' counts are added up exactly
(:func:`_lower_tail`, the exact form of the Mantel-Haenszel test). So a lesson
shown mostly where runs seldom merge is not blamed for that, nor one shown
mostly where they usually do credited for it. The lesson stays in ``folio.db``
with those counts and is never offered again. In the simulated world
``planted_lessons`` (``docs/folio-verification.md``) over seeds 1 to 20,
archiving on any lower share loses the note that lifts its cell from 1 in 2 to
7 in 10 in 8 worlds; with the chance part in none, and the note that drops its
cell to 1 in 5 is archived in 19 (in the other, its cell's few runs from before
the note were unlucky themselves). Adding the cells up instead of comparing
inside each loses the good note in 3 of the 20.

A missed goal whose cause is ``chance`` or ``surroundings`` leaves no lesson at
all; that rule belongs to where the cause is found (#2348, ``goals.py``), not here.

No model is asked. What a lesson is measured with is fixed here, and all of
``dodaios/folio/`` is a kernel path (``dodaios/self_change/surfaces.py``,
``EVIDENCE_PATHS``): this file, the modules it reads through (``record.py``: what a
settled and a clean end are; ``capability.py``: what "as built" means; ``store.py``:
what a prompt held, the cell of a run, the archive) and those that write the facts it
counts and run the review (``builder.py``, ``review.py``, ``loop.py``). A self-change
that edits one is refused, so no learner moves the bar it is judged by.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from typing import Any, Final

from . import record
from .store import FolioStore, Lesson, Proposal, Run, scope

#: A verdict needs at least this many settled runs on each side: as many as the record
#: needs before it says whether a kind of work is getting better (twice
#: ``record.PROGRESS_SPAN``). Written out here, not derived from it, so the bar a lesson is
#: judged by is in this file and moves with nothing else.
MIN_RUNS: Final[int] = 8
#: How rare a split must be, were the lesson no different, to call it worse (or better):
#: less than once in 20. Rarer would keep a misleading lesson for many more runs; laxer
#: would archive good lessons that merely started unlucky.
CHANCE: Final[float] = 1 / 20
#: The key under which a run keeps the ids of the lessons its prompts held.
HELD: Final[str] = "lessons"
#: ``GET /api/folio`` carries the newest lessons, this many, ...
LISTED: Final[int] = 40
#: ... and the lessons archived last, up to this many, however old. A lesson is archived only
#: after :data:`MIN_RUNS` prompts and settled runs with it, so it is seldom among the newest;
#: Folio archives a few lessons in a hundred, so this many reach back a long way.
ARCHIVED_LISTED: Final[int] = 20


def scope_of(proposal: Proposal) -> str:
    """The cell a run of ``proposal`` belongs to, as lessons name it."""
    return scope(proposal.source, proposal.kind, proposal.level)


#: One cell's counts: ``(clean_with, runs_with, clean_without, runs_without)``.
Counts = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class Worth:
    """How the runs a lesson applies to ended, with it in the prompt and without it: in all,
    and cell by cell, which is what the verdict compares."""

    clean_with: int = 0
    runs_with: int = 0
    clean_without: int = 0
    runs_without: int = 0
    #: ``(cell, clean_with, runs_with, clean_without, runs_without)`` for each cell the
    #: counts above add up, by cell; empty when they are one cell's.
    cells: tuple[tuple[str, int, int, int, int], ...] = ()

    @classmethod
    def of(cls, cells: tuple[tuple[str, int, int, int, int], ...]) -> Worth:
        """The counts of ``cells``, added up, with the cells they come from."""
        return cls(
            clean_with=sum(cell[1] for cell in cells),
            runs_with=sum(cell[2] for cell in cells),
            clean_without=sum(cell[3] for cell in cells),
            runs_without=sum(cell[4] for cell in cells),
            cells=cells,
        )

    @property
    def too_few(self) -> bool:
        return self.runs_with < MIN_RUNS or self.runs_without < MIN_RUNS

    def by_cell(self) -> tuple[Counts, ...]:
        """Each cell's counts; the counts above as one cell's when no cell is named."""
        if self.cells:
            return tuple((x, n, y, m) for _, x, n, y, m in self.cells)
        return ((self.clean_with, self.runs_with, self.clean_without, self.runs_without),)

    @property
    def verdict(self) -> str:
        """``too_few``, ``worse`` (archived), ``better`` or ``unclear``."""
        if self.too_few:
            return "too_few"
        cells = self.by_cell()
        if _fewer(cells) and _lower_tail(cells) < CHANCE:
            return "worse"
        failed = tuple((n - x, n, m - y, m) for x, n, y, m in cells)
        if _fewer(failed) and _lower_tail(failed) < CHANCE:
            return "better"
        return "unclear"

    def to_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "with": {"clean": self.clean_with, "of": self.runs_with},
            "without": {"clean": self.clean_without, "of": self.runs_without},
            "needed": MIN_RUNS,
            "cells": [
                {"cell": cell, "with": {"clean": x, "of": n}, "without": {"clean": y, "of": m}}
                for cell, x, n, y, m in self.cells
            ],
        }


def _fewer(cells: tuple[Counts, ...]) -> bool:
    """Did fewer runs with the lesson end clean than they would have were the lesson no
    different, each cell's clean runs falling on its two sides in proportion to their runs?"""
    expected = sum(Fraction(n * (x + y), n + m) for x, n, y, m in cells if n + m)
    return sum(x for x, _, _, _ in cells) < expected


def _log_choose(a: int, b: int) -> float:
    return math.lgamma(a + 1) - math.lgamma(b + 1) - math.lgamma(a - b + 1)


@lru_cache(maxsize=4096)
def _lower_tail(cells: tuple[Counts, ...]) -> float:
    """Were each cell's clean runs spread over its runs with the lesson and without it by
    chance alone, how often would the runs with it, in all the cells together, hold as few
    clean runs as they do, or fewer? In one cell that count is hypergeometric (Fisher's exact
    test, one-sided); over several, it is the sum of each cell's count, worked out exactly
    (the exact form of the Mantel-Haenszel test). Runs are only ever compared with runs of
    their own cell, so where a lesson was shown cannot stand in for what it did."""
    import numpy as np  # here, not at import: only a verdict needs it

    observed = sum(x for x, _, _, _ in cells)
    # The chance of each sum of the cells so far, counted from the least that sum can be.
    sums, least = np.ones(1), 0
    for x, n, y, m in cells:
        clean = x + y
        low, high = max(0, clean - m), min(n, clean)
        least += low
        # A sum already above the observed one stays above it: those are dropped.
        size = observed - least + 1
        whole = _log_choose(n + m, n)
        one = np.array(
            [
                math.exp(_log_choose(clean, k) + _log_choose(n + m - clean, n - k) - whole)
                for k in range(low, min(high, low + size - 1) + 1)
            ]
        )
        sums = np.convolve(sums[:size], one)[:size]
    return float(sums.sum())


def held(run: Run) -> frozenset[int] | None:
    """The lessons the prompts of ``run`` held; ``None`` for a run from before Folio wrote
    that down."""
    ids = run.data.get(HELD)
    if not isinstance(ids, list):
        return None
    return frozenset(int(x) for x in ids)


def worth(lesson: Lesson, runs: Iterable[Run]) -> Worth:
    """Count the settled ``runs`` the lesson applies to (:func:`applies_in`), with it and
    without it, cell by cell. The run it came from is left out: it ended as it did before
    the lesson."""
    counts: dict[str, list[int]] = {}
    for run in runs:
        if run.id == lesson.run or run.state not in record.SETTLED:
            continue
        ids = held(run)
        if ids is not None and lesson.id in ids:
            side = 0
        elif ids is not None or run.started_ms < lesson.ts_ms:
            side = 2
        else:
            continue
        cell = counts.setdefault(run.cell, [0, 0, 0, 0])
        cell[side + 1] += 1
        cell[side] += record.outcome(run) == "clean"
    return Worth.of(tuple((name, c[0], c[1], c[2], c[3]) for name, c in sorted(counts.items())))


def applies_in(lesson: Lesson) -> tuple[str, ...]:
    """The cells a lesson applies in: its own and every cell whose runs it was put in front
    of. ``()`` for a lesson without a cell: it applies to every run of its project."""
    return tuple(sorted({lesson.cell, *lesson.shown_in})) if lesson.cell else ()


def _settled(store: FolioStore, project: str, lessons: list[Lesson]) -> dict[str, list[Run]]:
    """By cell, the settled runs ``lessons`` of ``project`` apply to: every one, however
    old, read from ``folio.db`` in one query (``FolioStore.settled_runs``)."""
    if not lessons:
        return {}
    cells = [applies_in(lesson) for lesson in lessons]
    wanted = () if not all(cells) else sorted({cell for of in cells for cell in of})
    by_cell: dict[str, list[Run]] = {}
    for run in store.settled_runs(project, record.SETTLED, cells=wanted):
        by_cell.setdefault(run.cell, []).append(run)
    return by_cell


def _applying(lesson: Lesson, by_cell: dict[str, list[Run]]) -> list[Run]:
    """Of the runs ``by_cell``, those ``lesson`` applies to."""
    cells = applies_in(lesson) or tuple(by_cell)
    return [run for cell in cells for run in by_cell.get(cell, ())]


def review(store: FolioStore, project: str, now: int) -> bool:
    """Archive every active lesson of ``project`` whose runs ended worse with it than
    without it, with the counts. A lesson in fewer than :data:`MIN_RUNS` prompts cannot have
    that many runs with it and is not counted. True when one was archived."""
    candidates = store.lesson_rows(project, limit=None, state="active", min_uses=MIN_RUNS)
    by_cell = _settled(store, project, candidates)
    archived = False
    for lesson in candidates:
        found = worth(lesson, _applying(lesson, by_cell))
        if found.verdict == "worse":
            archived = store.archive_lesson(lesson.id, found.to_json(), now) or archived
    return archived


def page(store: FolioStore, lessons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The lessons as ``GET /api/folio`` carries them (``FolioStore.lessons`` with
    :data:`LISTED` and :data:`ARCHIVED_LISTED`): an active one with its worth as it stands,
    counted over every settled run it applies to; an archived one with the counts it was
    archived with."""
    active: dict[str, list[Lesson]] = {}
    for row in lessons:
        if row.get("state") == "active":
            project = str(row.get("project") or "")
            active.setdefault(project, []).append(
                Lesson(
                    id=int(row["id"]),
                    project=project,
                    text=str(row.get("text") or ""),
                    ts_ms=int(row.get("ts_ms") or 0),
                    run=next(iter(row.get("runs") or ()), ""),
                    cell=str(row.get("cell") or ""),
                    shown_in=tuple(row.get("shown_in") or ()),
                )
            )
    counted: dict[str, dict[str, Any]] = {}
    for project, of_project in active.items():
        by_cell = _settled(store, project, of_project)
        for lesson in of_project:
            counted[str(lesson.id)] = worth(lesson, _applying(lesson, by_cell)).to_json()
    return [
        {**row, "worth": counted[row["id"]]} if row["id"] in counted else row for row in lessons
    ]
