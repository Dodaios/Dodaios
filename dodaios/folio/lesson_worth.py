"""A lesson keeps its place in front of coding agents only while its runs do not end worse.

Every lesson in ``folio.db`` (``store.py``, table ``lessons``) carries:

* its **cell**: the kind of work it was learned in, ``"source/kind/level"`` of the
  proposal whose run taught it (``store.scope``). A lesson no run taught (a
  missed goal's) has none and applies to the whole project;
* the **run** it came from;
* its **uses**: how many prompts sent to a coding agent held it. The run keeps
  which lessons its prompt held (``data["lessons"]``). Both are written only
  once the prompt was sent (``FolioStore.offered``);
* its **state**: ``active``, or ``archived`` with the counts that archived it.

**Scope.** A run is offered the lessons of its own cell that share its words,
best first; lessons from elsewhere in the project only when none of its own
cell does (``FolioStore.offer``). An archived lesson is never offered.

**Worth**, in counts (:func:`worth`). Among the settled runs of the lesson's
cell (of the whole project for a lesson without one), leaving out the run it
came from:

* *with it*: the runs whose prompt held it;
* *without it*: the runs that started before it existed, and the later ones
  whose prompt did not hold it.

A run that started after the lesson but before Folio wrote down what prompts
held is counted on neither side. Each side reads "x of n merged as built".
With fewer than :data:`MIN_RUNS` on either side the answer is "too few runs to
say", and nothing is decided.

**Archived** (:func:`review`). A lesson is archived when its runs merged as
built less often with it than without it, and by more than chance: were the
lesson no different from its absence, a split this uneven or more would come
about less than once in 20 (:data:`CHANCE`; the one-sided exact test over the
two counts, Fisher's). The lesson stays in ``folio.db`` with those counts and
is never offered again. In the simulated world ``planted_lessons``
(``docs/folio-verification.md``) over seeds 1 to 20, archiving on any lower
share loses the note that lifts its cell from 1 in 2 to 7 in 10 in 6 worlds;
with the chance part in none, and the note that drops its cell to 1 in 5 is
archived in 18 (in the other two its cell's few runs from before the note
were unlucky themselves).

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
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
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


@dataclass(frozen=True, slots=True)
class Worth:
    """How the runs a lesson applies to ended, with it in the prompt and without it."""

    clean_with: int = 0
    runs_with: int = 0
    clean_without: int = 0
    runs_without: int = 0

    @property
    def too_few(self) -> bool:
        return self.runs_with < MIN_RUNS or self.runs_without < MIN_RUNS

    @property
    def verdict(self) -> str:
        """``too_few``, ``worse`` (archived), ``better`` or ``unclear``."""
        if self.too_few:
            return "too_few"
        x, n, y, m = self.clean_with, self.runs_with, self.clean_without, self.runs_without
        if x * m < y * n and _lower_tail(x, n, y, m) < CHANCE:
            return "worse"
        if x * m > y * n and _lower_tail(n - x, n, m - y, m) < CHANCE:
            return "better"
        return "unclear"

    def to_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "with": {"clean": self.clean_with, "of": self.runs_with},
            "without": {"clean": self.clean_without, "of": self.runs_without},
            "needed": MIN_RUNS,
        }


@lru_cache(maxsize=4096)
def _lower_tail(x: int, n: int, y: int, m: int) -> float:
    """Were the ``x + y`` clean runs spread over the ``n`` runs with the lesson and the
    ``m`` without it by chance alone, how often would ``x`` or fewer fall on the first side?
    (The hypergeometric distribution: Fisher's exact test, one-sided.)"""
    total, clean = n + m, x + y

    def log_choose(a: int, b: int) -> float:
        return math.lgamma(a + 1) - math.lgamma(b + 1) - math.lgamma(a - b + 1)

    whole = log_choose(total, n)
    low = max(0, clean - m)
    return sum(
        math.exp(log_choose(clean, k) + log_choose(total - clean, n - k) - whole)
        for k in range(low, x + 1)
    )


def held(run: Run) -> frozenset[int] | None:
    """The lessons the prompts of ``run`` held; ``None`` for a run from before Folio wrote
    that down."""
    ids = run.data.get(HELD)
    if not isinstance(ids, list):
        return None
    return frozenset(int(x) for x in ids)


def worth(lesson: Lesson, runs: Iterable[Run]) -> Worth:
    """Count the settled ``runs`` the lesson applies to (:func:`applies`), with it and
    without it. The run it came from is left out: it ended as it did before the lesson."""
    counts = [0, 0, 0, 0]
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
        counts[side + 1] += 1
        counts[side] += record.outcome(run) == "clean"
    return Worth(*counts)


def applies(lesson: Lesson, runs: list[Run], cells: Mapping[str, str]) -> list[Run]:
    """The runs a lesson applies to: those of its cell (``cells``: run id to cell), or
    every run of the project for a lesson without one."""
    if not lesson.cell:
        return runs
    return [run for run in runs if cells.get(run.id) == lesson.cell]


def _cells(runs: list[Run], proposals: list[Proposal]) -> dict[str, str]:
    by_id = {p.id: scope_of(p) for p in proposals}
    return {run.id: by_id[run.proposal] for run in runs if run.proposal in by_id}


def review(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal], now: int
) -> bool:
    """Archive every active lesson of ``project`` whose runs ended worse with it than
    without it, with the counts. A lesson in fewer than :data:`MIN_RUNS` prompts cannot have
    that many runs with it and is not counted. True when one was archived."""
    candidates = store.lesson_rows(project, limit=100_000, state="active", min_uses=MIN_RUNS)
    if not candidates:
        return False
    settled = [run for run in runs if run.state in record.SETTLED]
    cells = _cells(settled, proposals)
    archived = False
    for lesson in candidates:
        found = worth(lesson, applies(lesson, settled, cells))
        if found.verdict == "worse":
            archived = store.archive_lesson(lesson.id, found.to_json(), now) or archived
    return archived


def page(
    lessons: list[dict[str, Any]], facts: Callable[[str], tuple[list[Run], list[Proposal]]]
) -> list[dict[str, Any]]:
    """The lessons as ``GET /api/folio`` carries them (``FolioStore.lessons`` with
    :data:`LISTED` and :data:`ARCHIVED_LISTED`): an active one with its worth as it stands,
    an archived one with the counts it was archived with."""
    read: dict[str, tuple[list[Run], dict[str, str]]] = {}
    shown: list[dict[str, Any]] = []
    for row in lessons:
        if row.get("state") != "active":
            shown.append(row)
            continue
        project = str(row.get("project") or "")
        if project not in read:
            runs, proposals = facts(project)
            settled = [run for run in runs if run.state in record.SETTLED]
            read[project] = (settled, _cells(settled, proposals))
        settled, cells = read[project]
        lesson = Lesson(
            id=int(row["id"]),
            project=project,
            text=str(row.get("text") or ""),
            ts_ms=int(row.get("ts_ms") or 0),
            run=next(iter(row.get("runs") or ()), ""),
            cell=str(row.get("cell") or ""),
        )
        shown.append({**row, "worth": worth(lesson, applies(lesson, settled, cells)).to_json()})
    return shown
