"""How much a project's record lets Dodaios take on by itself: a level from 1 to 4.

The level is counted from what became of earlier runs in that project, never
claimed. A proposal carries the level its work needs:

1. an isolated fix, a missing test, a small clean-up;
2. a small feature or a change across a few files;
3. a prototype or a change across modules;
4. an architecture change, or work across repositories.

A run is at the level of its proposal when it opened (:attr:`.store.Run.level`),
and stays there. A project starts at 1. It rises past a level once
:data:`NEED_CLEAN` of its last :data:`WINDOW` settled runs at that level were
merged as built and at most :data:`MAX_BAD` of them failed or were closed. In
the modes that start work by themselves, only proposals up to the project's
level start; anything above waits for the person.

A run the coding agent declined (it changed nothing and said why) says
something about the proposal, not about what the project can carry: it is not
counted here (:data:`COUNTED`), in either direction.

The level is decided from ``folio.db`` itself, however far back the runs lie
(:func:`last_runs`), never from the page of the record Folio reads for its
lists; the page shows the level and the counts it was decided from.
"""

from __future__ import annotations

from typing import Any, Final

from .store import FolioStore, Run, corrected, end_key

TOP: Final[int] = 4
WINDOW: Final[int] = 5
NEED_CLEAN: Final[int] = 3
MAX_BAD: Final[int] = 1
#: The ends of a run that count for the level. ``declined`` and ``stopped`` do not.
COUNTED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed"})


def clean(run: Run) -> bool:
    """Merged as Dodaios built it (the person changed nothing before the merge)."""
    return run.state == "merged" and not corrected(run.data)


def last_runs(store: FolioStore, project: str, *, until_ms: int | None = None) -> list[Run]:
    """What the level is decided from, read from ``folio.db``: the last :data:`WINDOW`
    counted runs at each level below the top that had ended by ``until_ms`` (when given),
    each level's newest first. :func:`level` over them is the level over every run of the
    project. Blocking."""
    return [
        run
        for step in range(1, TOP)
        for run in store.runs_ended(
            project, states=COUNTED, level=step, until_ms=until_ms, limit=WINDOW
        )
    ]


def level(runs: list[Run]) -> dict[str, Any]:
    """``{"now", "settled", "merged", "clean"}`` for one project's runs: the level, and how
    the runs it was counted from ended (the last :data:`WINDOW` at each level up to the
    project's)."""
    settled = sorted((r for r in runs if r.state in COUNTED), key=end_key, reverse=True)
    now = 1
    looked: list[Run] = []
    for step in range(1, TOP):
        at = [r for r in settled if r.level == step][:WINDOW]
        looked += at
        good = sum(1 for r in at if clean(r))
        bad = sum(1 for r in at if r.state != "merged")
        if good >= NEED_CLEAN and bad <= MAX_BAD:
            now = step + 1
        else:
            break
    return {
        "now": now,
        "settled": len(looked),
        "merged": sum(1 for r in looked if r.state == "merged"),
        "clean": sum(1 for r in looked if clean(r)),
    }
