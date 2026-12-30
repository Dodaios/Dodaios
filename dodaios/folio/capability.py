"""How much a project's record lets Dodaios take on by itself: a level from 1 to 4.

The level is counted from what became of earlier runs in that project, never
claimed. A proposal carries the level its work needs:

1. an isolated fix, a missing test, a small clean-up;
2. a small feature or a change across a few files;
3. a prototype or a change across modules;
4. an architecture change, or work across repositories.

A run is at the level of the cell it was started in (:attr:`.store.Run.cell`).
A project starts at 1. It rises past a level once :data:`NEED_CLEAN` of its
last :data:`WINDOW` settled runs at that level were merged as built and at
most :data:`MAX_BAD` of them failed or were closed. In the modes that start
work by themselves, only proposals up to the project's level start; anything
above waits for the person.

A run the coding agent declined (it changed nothing and said why) says
something about the proposal, not about what the project can carry: it is not
counted here (:data:`COUNTED`), in either direction.
"""

from __future__ import annotations

from typing import Any, Final

from .store import Run, cell_parts

TOP: Final[int] = 4
WINDOW: Final[int] = 5
NEED_CLEAN: Final[int] = 3
MAX_BAD: Final[int] = 1
#: The ends of a run that count for the level. ``declined`` and ``stopped`` do not.
COUNTED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed"})


def clean(run: Run) -> bool:
    """Merged as Dodaios built it (the person changed nothing before the merge)."""
    return run.state == "merged" and not run.data.get("corrected")


def level(runs: list[Run]) -> dict[str, Any]:
    """``{"now", "settled", "merged", "clean"}`` for one project's runs."""
    settled = sorted(
        (r for r in runs if r.state in COUNTED), key=lambda r: r.updated_ms, reverse=True
    )
    now = 1
    for step in range(1, TOP):
        at = [r for r in settled if level_of(r) == step][:WINDOW]
        good = sum(1 for r in at if clean(r))
        bad = sum(1 for r in at if r.state != "merged")
        if good >= NEED_CLEAN and bad <= MAX_BAD:
            now = step + 1
        else:
            break
    return {
        "now": now,
        "settled": len(settled),
        "merged": sum(1 for r in settled if r.state == "merged"),
        "clean": sum(1 for r in settled if clean(r)),
    }


def level_of(run: Run) -> int:
    """The level of the cell ``run`` was started in; for a run kept without one (its
    proposal was gone before runs kept their cell), the one it wrote down, else 1."""
    cell = cell_parts(run.cell)
    return cell[2] if cell is not None else int(run.data.get("level") or 1)
