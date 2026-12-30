"""A lesson keeps its place in front of coding agents only while its runs do not end worse.

Every lesson in ``folio.db`` (``store.py``, table ``lessons``) carries:

* its **cell**: the kind of work it was learned in, ``"source/kind/level"`` of the
  run that taught it (``Run.cell``, ``store.scope``). A lesson no run taught (a
  missed goal's) has none and applies to the whole project;
* the **run** it came from;
* its **uses**: how many prompts sent to a coding agent held it, and **shown_in**:
  the cells of the runs those prompts were for. The run keeps which lessons its
  first prompt held (``data["lessons"]``); a later prompt that starts its coding
  agent again (its chat was lost) is a use, and changes nothing the run counts
  for. All are written only once the prompt was sent (``FolioStore.offered``);
* its **state**: ``active``, or ``archived`` with the counts that archived it.

**Scope.** A run is offered the lessons of its own cell that share its words,
best first; lessons from elsewhere in the project only when none of its own
cell does (``FolioStore.offer``). An archived lesson is never offered.

**Where it applies**: its own cell and every cell it was put in front of
(``Lesson.applies_in``); every cell of the project for a lesson without one. A run's
cell is the one it was started in (``Run.cell``), whatever happens to its
proposal later: the cell it is offered lessons for, the one a lesson it taught is
of, and the one it is counted in.

**Worth**, in counts (:func:`counts`). Among the settled runs of the cells it
applies in, leaving out the run it came from:

* *with it*: the runs whose first prompt held it;
* *without it*: the runs whose first prompt was written down without it, and an
  earlier version's runs that started before it existed. An earlier version kept
  no record of what a prompt held; its runs are those this version did not open
  (``runs.keeps_record`` 0: from before the upgrade, or after a downgrade).

On neither side: a run of this version that ended before its prompt was sent
(its worktree could not be made, its proposal was gone, no coding CLI started),
as a stopped run, and an earlier version's run that started after the lesson.
Each side reads "x of n merged as built", in all and cell by cell. A lesson
written in the millisecond a run started counts as written first.
The counts are kept as runs end (``FolioStore._add_end``: ``cell_ends`` per cell,
``lesson_ends`` per lesson and cell, ``run_ends`` per run in the order runs were
opened), over every run however old, so reading them costs the cells a lesson
applies in and what changed, never the history, and no count rests on the newest
runs and proposals the overview lists. Only two writers change what they count: a
run saved (``FolioStore.save_run``, the count taken back and added anew in its
transaction), and the opening of a file this version did not count through (a
file from before, or one an earlier version wrote since), which reads an earlier
version's runs anew and counts every run again, in one transaction.

**Judged at fixed looks** (:func:`review`). Look 1 takes the first 8 runs whose
first prompt held the lesson, in the order they were opened (``lesson_runs``, by
``started_ms``, then id), look 2 the first 16, look 3 the first 32, ...
(:data:`MIN_RUNS`, doubling; :func:`look_at`): which runs a look takes is fixed
when their first prompt is sent, before anything is known of how they end. It
compares them with the runs of the same cells opened before the last of them, and
is taken only once each of these runs has ended (:func:`_look`), so a failure
that ends at once is not counted before a change that waits a day for the
person. Everything a look reads is read at one moment, under one hold of the
store's lock (``FolioStore.look_counts``), so a run ending meanwhile is in all of
it or none. A lesson is judged on the runs it leaves to end: a run stopped
before it ended, or one that ended before its prompt was sent, counts on neither
side, so a lesson that turns runs that would be stopped into failures reads
worse than it is, and one that turns failures into stops reads better. A run
still open :data:`WAIT_MS` after it was opened no longer holds the look back: it
counts as merged as built when its first prompt held the lesson; as not merged
when it was written down without it, or its prompt was not sent yet; and an
earlier version's run, which kept no record, as not merged when it started before
the lesson and on neither side when it started after. Such a look never reads
"better". A
side needs 8 runs that ended: a look short of them is spent. So whatever such a
run turns out to be (merged, corrected, closed, failed, stopped, or failed before
its prompt), the look archives a lesson only if the look on how it really ended
would, but for a run whose first prompt, sent more than two weeks after it
opened, holds the lesson: that changes which runs the look takes.

Each look holds the split to a bar of its own (:func:`bar`): 1 in 40 at 8 runs
with it, 1 in 20 at 16 (:data:`CHANCE`), then half the one before, 1 in 80 at
32, 1 in 160 at 64. The first look, 8 runs a side, is the noisiest; by the
second the runs with it have doubled, so it gets the largest share. Added up
over every look of a life, however long, the bars are 1 in 10: a lesson that
makes no difference is archived less than once in 10 over its whole life,
whatever order its runs end in, as long as a cell's chance of merging as built
is the same for the runs before the lesson as for the runs with it. Nothing
here checks that: in a cell that grows harder or easier over time, the runs
before a lesson are not a fair comparison and the 1 in 10 does not hold. In the
simulated lives measured (``docs/folio.md``), it was archived less than once in
20. A look with fewer than :data:`MIN_RUNS` runs that ended on either side is
spent and reads "too few runs to say". Between looks a lesson keeps the verdict
of its last look, with the counts it was taken on.

**Archived** at a look whose runs merged as built less often with it than
without it, rarer than the look's bar were the lesson no different from its
absence. The runs with it are compared only with runs of their own cell: in one
cell this is the one-sided exact test over the two counts (Fisher's); over
several, the cells' counts are added up exactly (:func:`_lower_tail`, the exact
form of the Mantel-Haenszel test). So a lesson shown mostly where runs seldom
merge is not blamed for that, nor one shown mostly where they usually do
credited for it. A chance this close to the bar is worked out again in whole
numbers (:func:`_rarer`): exactly the bar is not rarer than it. The lesson stays
in ``folio.db`` with those counts and is never offered again.

A missed goal whose cause is ``chance`` or ``surroundings`` leaves no lesson at
all; that rule belongs to where the cause is found (#2348, ``goals.py``), not here.

No model is asked. What a lesson is measured with is fixed here, and all of
``dodaios/folio/`` is a kernel path (``dodaios/self_change/surfaces.py``,
``EVIDENCE_PATHS``): this file, the modules it reads through (``record.py``: what a
settled and a clean end are; ``capability.py``: what "as built" means; ``store.py``:
what a prompt held, the cell of a run, the counts, the archive; ``tables.py``: the
rows it reads; ``old_counts.py``: the counts of a file from before) and those that write the
facts it counts and run the review (``builder.py``, ``review.py``, ``loop.py``). A
self-change that edits one is refused, so no learner moves the bar it is judged by.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from typing import Any, Final, TypeVar

from .store import LESSON_ACTIVE, FolioStore, Lesson, LookCounts, Run, lessons_held

#: A verdict needs at least this many settled runs on each side: as many as the record
#: needs before it says whether a kind of work is getting better (twice
#: ``record.PROGRESS_SPAN``). The first look is taken at this many runs with the lesson,
#: each later one at twice the one before. Written out here, not derived, so the bar a
#: lesson is judged by is in this file and moves with nothing else.
MIN_RUNS: Final[int] = 8
#: The bar of the second look, the largest any look has (:func:`bar`): a split this rare
#: or rarer, were the lesson no different and its cells' chance of merging as built the
#: same before it as with it, comes about once in 20.
CHANCE: Final[Fraction] = Fraction(1, 20)
#: A chance worked out in floating point this close to a bar, relatively, is worked out
#: again in whole numbers (:func:`_rarer`). The float sum is off by less than 1e-12.
_NEAR: Final[float] = 1e-9
#: How long a look waits for a run of it to end: a run still open this long after it was
#: opened counts at the outcome most favourable to the lesson (:func:`_look`). Two weeks: a
#: change waits that long for the person only when nobody looks at it.
WAIT_MS: Final[int] = 14 * 86_400_000
#: ``GET /api/folio`` carries the newest lessons, this many, ...
LISTED: Final[int] = 40
#: ... and the lessons archived last, up to this many, however old. A lesson is archived only
#: after :data:`MIN_RUNS` prompts and settled runs with it, so it is seldom among the newest;
#: Folio archives a few lessons in a hundred, so this many reach back a long way.
ARCHIVED_LISTED: Final[int] = 20


#: One cell's counts: ``(clean_with, runs_with, clean_without, runs_without)``.
Counts = tuple[int, int, int, int]
#: A chance, in floating point or as a count of ways.
_N = TypeVar("_N", int, float)


def look_at(runs: int) -> int:
    """Which look takes the first ``runs`` runs opened with a lesson: 1 for
    :data:`MIN_RUNS`, 2 for twice that, 3 for four times that; 0 below it."""
    return (runs // MIN_RUNS).bit_length()


def bar(look: int) -> Fraction:
    """How rare a split must be at ``look`` to call a lesson worse (or better): 1 in 40 at
    the first, 1 in 20 at the second, then half the one before (1 in 80, 1 in 160, ...).
    Added up over every look, 1 in 10: the most a lesson that makes no difference is
    archived over its life, when its cells' chance of merging as built does not drift."""
    if look == 1:
        return CHANCE / 2
    if look == 2:
        return CHANCE
    return CHANCE / 2 ** (look - 1)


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

    def verdict(self, look: int) -> str:
        """At ``look``: ``too_few``, ``worse`` (archived), ``better`` or ``unclear``."""
        if self.too_few:
            return "too_few"
        cells, against = self.by_cell(), bar(look)
        if _fewer(cells) and _rarer(cells, against):
            return "worse"
        failed = tuple((n - x, n, m - y, m) for x, n, y, m in cells)
        if _fewer(failed) and _rarer(failed, against):
            return "better"
        return "unclear"

    def to_json(self) -> dict[str, Any]:
        return {
            "with": {"clean": self.clean_with, "of": self.runs_with},
            "without": {"clean": self.clean_without, "of": self.runs_without},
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


def _convolved(sums: list[_N], one: list[_N], size: int) -> list[_N]:
    """The chances of each sum so far and of one more cell's count, added up: the first
    ``size`` sums, those not yet above the observed one."""
    out = [sums[0] * 0] * min(size, min(len(sums), size) + len(one) - 1)
    for i, a in enumerate(sums[:size]):
        for j, b in enumerate(one[: len(out) - i]):
            out[i + j] += a * b
    return out


@lru_cache(maxsize=4096)
def _lower_tail(cells: tuple[Counts, ...]) -> float:
    """Were each cell's clean runs spread over its runs with the lesson and without it by
    chance alone, how often would the runs with it, in all the cells together, hold as few
    clean runs as they do, or fewer? In one cell that count is hypergeometric (Fisher's exact
    test, one-sided); over several, it is the sum of each cell's count, worked out exactly
    (the exact form of the Mantel-Haenszel test). Runs are only ever compared with runs of
    their own cell, so where a lesson was shown cannot stand in for what it did."""
    observed = sum(x for x, _, _, _ in cells)
    # The chance of each sum of the cells so far, counted from the least that sum can be.
    sums, least = [1.0], 0
    for x, n, y, m in cells:
        clean = x + y
        low, high = max(0, clean - m), min(n, clean)
        least += low
        # A sum already above the observed one stays above it: those are dropped.
        size = observed - least + 1
        whole = _log_choose(n + m, n)
        one = [
            math.exp(_log_choose(clean, k) + _log_choose(n + m - clean, n - k) - whole)
            for k in range(low, min(high, low + size - 1) + 1)
        ]
        sums = _convolved(sums, one, size)
    return float(sum(sums))


def _exact_lower_tail(cells: tuple[Counts, ...]) -> Fraction:
    """:func:`_lower_tail` in whole numbers: of all the ways each cell's clean runs can fall
    on its two sides, the share in which the runs with the lesson hold as few or fewer."""
    observed = sum(x for x, _, _, _ in cells)
    ways, least, all_ways = [1], 0, 1
    for x, n, y, m in cells:
        clean = x + y
        low, high = max(0, clean - m), min(n, clean)
        least += low
        size = observed - least + 1
        one = [
            math.comb(clean, k) * math.comb(n + m - clean, n - k)
            for k in range(low, min(high, low + size - 1) + 1)
        ]
        ways, all_ways = _convolved(ways, one, size), all_ways * math.comb(n + m, n)
    return Fraction(sum(ways), all_ways)


def _rarer(cells: tuple[Counts, ...], against: Fraction) -> bool:
    """Is the chance of ``cells`` (:func:`_lower_tail`) below ``against``? Worked out in
    floating point, and again in whole numbers when it is that close to the bar, so that
    exactly the bar is not below it."""
    tail = _lower_tail(cells)
    if abs(tail - float(against)) > _NEAR * float(against):
        return tail < against
    return _exact_lower_tail(cells) < against


def counts(
    lesson: Lesson,
    ends: Mapping[str, tuple[int, int, int, int]],
    kept: Mapping[str, tuple[int, int, int, int, int, int]],
) -> Worth:
    """The worth of ``lesson`` as it stands, from the counts kept as runs end: ``ends``, its
    project's (``FolioStore.cell_ends``), and ``kept``, its own (``FolioStore.lesson_ends``).
    In each cell it applies in, the runs without it are those whose first prompt was written
    down, less those that held it and the run it came from, and an earlier version's runs
    that started before it (``FolioStore._end`` says which runs count at all)."""
    found: list[tuple[str, int, int, int, int]] = []
    for cell in lesson.applies_in or tuple(sorted(ends)):
        _, _, held, held_clean = ends.get(cell, (0, 0, 0, 0))
        runs, clean, bare, bare_clean, left, left_clean = kept.get(cell, (0, 0, 0, 0, 0, 0))
        runs_without = bare + held - left - runs
        if runs or runs_without:
            found.append(
                (cell, clean, runs, bare_clean + held_clean - left_clean - clean, runs_without)
            )
    return Worth.of(tuple(found))


def _judged(
    found: Worth, look: int, *, runs: int = 0, still_open: int = 0, short: bool = False
) -> dict[str, Any]:
    """What a look leaves on the lesson: its verdict, which look it was and on how many runs
    opened with the lesson, how many runs it counted though they had not ended, and the
    counts it was taken on. A look that counted such runs never reads ``better``, and one
    whose ended runs are too few on a side (``short``) reads ``too_few``."""
    verdict = found.verdict(look) if look and not short else "too_few"
    if verdict == "better" and still_open:
        verdict = "unclear"
    return {
        "verdict": verdict,
        "look": look,
        "judged_at": runs,
        "open": still_open,
        **found.to_json(),
        "needed": MIN_RUNS,
    }


def _opened(run: Run) -> tuple[int, str]:
    """A run's place in the order runs were opened in."""
    return run.started_ms, run.id


def _open_side(lesson: Lesson, run: Run) -> int | None:
    """Where a run still open :data:`WAIT_MS` after it opened counts for ``lesson``: 0 with
    it (its first prompt held it), 2 without it (its first prompt was written down without
    it; or it is a run of this version whose prompt was not sent yet; or it is an earlier
    version's run, which kept no record, that started before the lesson was written), ``None``
    on neither side (the run it came from; an earlier version's run that started after it).
    Counted merged as built with it and not merged without it, the lesson would most like
    each of them."""
    held = lessons_held(run.data)
    if run.id == lesson.run:
        return None
    if held is not None:
        return 0 if lesson.id in held else 2
    return 2 if run.keeps_record or run.started_ms < lesson.ts_ms else None


def _look(found: LookCounts, now: int) -> tuple[Worth, int, bool] | None:
    """The counts a look at the first runs opened with a lesson is taken on (``found``, read
    at one moment), how many runs it counted though they had not ended, and whether its
    ended runs are too few on a side; ``None`` while it waits. Its runs without it are those
    of the cells it applies in opened before the last of its runs. It waits until each of
    these runs has ended or been stopped, or been open :data:`WAIT_MS`. A run open that long
    counts as the lesson would most like it, on the side :func:`_open_side` gives it: merged
    as built with it, not merged without it. A side whose ended runs
    are fewer than :data:`MIN_RUNS` spends the look, so such a run never archives a lesson
    the runs' real ends would keep, unless its first prompt, sent after those two weeks,
    holds the lesson and so changes which runs the look takes."""
    lesson = found.lesson
    cells = set(lesson.applies_in) or {*found.ends, *(r.cell for r in found.under_way if r.cell)}
    cells |= set(found.with_it)
    last = found.last
    before = [run for run in found.under_way if run.cell in cells and _opened(run) <= last]
    if any(now - run.started_ms < WAIT_MS for run in before):
        return None
    counted = {cell: [0, 0, 0, 0] for cell in cells}
    for cell, row in counted.items():
        runs_with, clean_with = found.with_it.get(cell, (0, 0))
        later, later_clean = found.later.get(cell, (0, 0))
        # The runs without it as kept (``counts``), less those opened after the last of its.
        _, _, held, held_clean = found.ends.get(cell, (0, 0, 0, 0))
        runs, clean, bare, bare_clean, left, left_clean = found.kept.get(cell, (0,) * 6)
        row[:] = [
            clean_with,
            runs_with,
            bare_clean + held_clean - left_clean - clean - later_clean,
            bare + held - left - runs - later,
        ]
    imputed_with = imputed_without = 0
    for run in before:
        side = _open_side(lesson, run)
        if side == 0:
            counted[run.cell][0] += 1  # merged as built with it
            counted[run.cell][1] += 1
            imputed_with += 1
        elif side == 2:
            counted[run.cell][3] += 1  # not merged without it
            imputed_without += 1
    rows = tuple(
        (cell, row[0], row[1], row[2], row[3])
        for cell, row in sorted(counted.items())
        if row[1] or row[3]
    )
    worth = Worth.of(rows)
    short = min(worth.runs_with - imputed_with, worth.runs_without - imputed_without) < MIN_RUNS
    return worth, imputed_with + imputed_without, short


def review(store: FolioStore, project: str, now: int) -> bool:
    """Take the look each active lesson of ``project`` is due, once the runs it takes have
    ended (:func:`_look`); keep its verdict with the counts, and archive a lesson whose
    runs ended worse with it than without it. True when a look was taken."""
    took = False
    for lesson in store.lesson_rows(project, limit=None, state=LESSON_ACTIVE, due=MIN_RUNS):
        size = max(lesson.due, MIN_RUNS)
        # Its looks in order, as many as its runs allow: a file from before may owe several.
        while (found := store.look_counts(lesson.id, size)) is not None:
            taken = _look(found, now)
            if taken is None:
                break
            worth, still_open, short = taken
            judged = _judged(worth, look_at(size), runs=size, still_open=still_open, short=short)
            worse = judged["verdict"] == "worse"
            store.judge_lesson(lesson.id, judged, due=2 * size, archive_at=now if worse else 0)
            took, size = True, 2 * size
    return took


def page(store: FolioStore, lessons: Sequence[Lesson]) -> list[dict[str, Any]]:
    """The lessons as ``GET /api/folio`` carries them (``FolioStore.lesson_rows`` with
    :data:`LISTED` and :data:`ARCHIVED_LISTED`): each with the verdict of its last look and
    the counts it was taken on (``too_few`` and the counts as they stand before the first),
    its counts as they stand (``now``) and how many runs opened with it its next look takes
    (``next``; 0 once archived)."""
    kept, ends = store.kept_counts(lessons)
    shown: list[dict[str, Any]] = []
    for lesson in lessons:
        now = counts(lesson, ends[lesson.project], kept.get(lesson.id, {}))
        last = dict(lesson.worth) or _judged(now, 0)
        upcoming = max(lesson.due, MIN_RUNS) if lesson.state == LESSON_ACTIVE else 0
        shown.append(
            {**lesson.to_json(), "worth": {**last, "now": now.to_json(), "next": upcoming}}
        )
    return shown
