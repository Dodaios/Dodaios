"""The counts a ``folio.db`` from before lessons were counted as runs end gets from its runs.

Done once, when such a file opens (``FolioStore._count_ends``), by the rule
``FolioStore._add_end`` and ``FolioStore._opened_with`` keep as runs end and prompts are
sent, so a file from before and one counted from the start hold the same counts
(``lesson_worth.py`` judges by them).
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import accumulate

#: One lesson: ``(id, project, the run it came from, when it was written)``.
OldLesson = tuple[int, str, str, int]
#: One run: ``(project, id, started_ms, cell, clean, held)``. ``clean``, whether it merged as
#: built, is ``None`` while it has not ended or has no cell; ``held``, the lessons its prompts
#: held, is ``None`` when they were not written down.
OldRun = tuple[str, str, int, str, bool | None, frozenset[int] | None]


@dataclass
class OldCounts:
    """The rows of ``cell_ends``, ``lesson_ends``, ``run_ends`` and ``lesson_runs``."""

    cells: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    lessons: dict[tuple[int, str], list[int]] = field(default_factory=dict)
    ends: list[tuple[str, int, str, str, int, int]] = field(default_factory=list)
    opens: list[tuple[int, int, str]] = field(default_factory=list)

    def add(self, lesson: int, cell: str, at: int, *add: int) -> None:
        """Add ``add`` to the counts of ``lesson`` in ``cell`` from position ``at`` of a
        ``lesson_ends`` row: with, with clean, bare, bare clean, left out, left out clean."""
        row = self.lessons.setdefault((lesson, cell), [0] * 6)
        for offset, value in enumerate(add):
            row[at + offset] += value


def count(lessons: list[OldLesson], runs: Iterable[OldRun]) -> OldCounts:
    """The counts ``lessons`` and ``runs`` give, each run read once: each cell's ended runs;
    per lesson the runs whose first prompt held it, in the order they were opened, an
    earlier version's runs (``held`` ``None``) that started before it was written, and the
    run it came from, left out. A lesson no longer there is counted for nothing. Which runs
    count at all, and so get a ``clean``, is ``FolioStore._end``'s rule."""
    found = OldCounts()
    by_project: dict[str, list[tuple[int, int]]] = {}
    taught: dict[str, list[tuple[int, int]]] = {}
    origin_of: dict[int, str] = {}
    for lesson, project, origin, ts in lessons:
        by_project.setdefault(project, []).append((lesson, ts))
        origin_of[lesson] = origin
        if origin:
            taught.setdefault(origin, []).append((lesson, ts))
    bare: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for run in runs:
        project, run_id, started, cell, clean, held = run
        for lesson in held or ():
            if origin_of.get(lesson, run_id) != run_id:
                found.opens.append((lesson, started, run_id))
        if clean is not None:
            _ended(found, bare, taught, origin_of, run)
    for (project, cell), ended in bare.items():
        ended.sort()
        times = [at for at, _ in ended]
        cleans = list(accumulate((good for _, good in ended), initial=0))
        for lesson, ts in by_project.get(project, ()):
            before = bisect_left(times, ts)
            if before:
                found.add(lesson, cell, 2, before, cleans[before])
    return found


def _ended(
    found: OldCounts,
    bare: dict[tuple[str, str], list[tuple[int, int]]],
    taught: dict[str, list[tuple[int, int]]],
    origin_of: dict[int, str],
    run: OldRun,
) -> None:
    """Count one ended run: for its cell, as ``run_ends`` keeps it, and for the lessons
    whose counts do not depend on when they were written; an earlier version's run is kept
    in ``bare`` for those that do."""
    project, run_id, started, cell, clean, held = run
    good, kept = int(bool(clean)), held is not None
    found.ends.append((project, started, run_id, cell, good, int(kept)))
    tally = found.cells.setdefault((project, cell), [0, 0, 0, 0])
    tally[2 * kept] += 1
    tally[2 * kept + 1] += good
    if held is None:
        bare.setdefault((project, cell), []).append((started, good))
        for lesson, ts in taught.get(run_id, ()):
            if started < ts:
                found.add(lesson, cell, 2, -1, -good)
        return
    for lesson, _ in taught.get(run_id, ()):
        found.add(lesson, cell, 4, 1, good)
    for lesson in held:
        if origin_of.get(lesson, run_id) != run_id:
            found.add(lesson, cell, 0, 1, good)
