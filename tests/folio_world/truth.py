"""The planted truth: what each kind of work in the simulated project really is.

A cell of the world is a cell of Folio's record, ``(source, kind, level)``.
Each cell has a declared *nature* that decides how likely its next run is to
merge as built. Folio never sees the nature; it only sees how runs ended. The
harness sees both, which is what lets it say whether Folio chose and learned
well.

=============  ================================================================
nature         the chance that the next run merges as built
=============  ================================================================
``learnable``  rises with every run of the cell, from :data:`LEARN_FROM` by
               :data:`LEARN_STEP` up to :data:`LEARN_TO`
``noise``      a coin flip, :data:`NOISE`, that never improves
``mastered``   already high, :data:`MASTERED`, and stays there
``decaying``   high while practised; falls by :data:`DECAY_PER_STEP` of its
               skill for every step it is left alone, down to
               :data:`DECAY_FLOOR`; a run restores :data:`DECAY_RECOVER`
``impossible`` never: the coding agent declines every run and says why
=============  ================================================================

*Competence* is the mean chance over every cell: how good the system is at
everything right now. Practising a learnable cell raises it for good,
refreshing a decaying cell restores it, and a run anywhere else changes
nothing. That is the yardstick the baselines compare choice rules with
(``docs/folio-verification.md``).

Every cell draws from its own seeded stream, so the k-th run of a cell meets
the same luck whatever rule chose it ("common random numbers"): two choice
rules are compared on the same world, not on two different rolls of it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Final

NATURES: Final[tuple[str, ...]] = ("learnable", "noise", "mastered", "decaying", "impossible")

#: A learnable cell starts at 1 in 5 and gains 7 points per run: 10 runs to its top. (Lower
#: and slower, and its first runs cannot be told from an impossible cell's by any rule.)
LEARN_FROM: Final[float] = 0.20
LEARN_STEP: Final[float] = 0.07
LEARN_TO: Final[float] = 0.90
#: A coin flip: the record of a noise cell moves only by chance.
NOISE: Final[float] = 0.50
#: Above Folio's own bar for mastered (4 of 5), so the record learns it quickly.
MASTERED: Final[float] = 0.92
#: A decaying cell is as good as a mastered one while practised ...
DECAY_TOP: Final[float] = 0.92
#: ... loses a 90th of its skill per step left alone (30 days of 8-hour steps to bottom out) ...
DECAY_PER_STEP: Final[float] = 1 / 90
#: ... bottoms out below where a learnable cell starts ...
DECAY_FLOOR: Final[float] = 0.10
#: ... and one run brings back half of the skill.
DECAY_RECOVER: Final[float] = 0.5

CellKey = tuple[str, str, int]


@dataclass(frozen=True, slots=True)
class CellSpec:
    """One kind of work of the simulated project and its declared nature."""

    source: str
    kind: str
    level: int
    nature: str
    #: Every proposal of the cell carries the same title (to test settled findings).
    same_title: bool = False

    def __post_init__(self) -> None:
        if self.nature not in NATURES:
            raise ValueError(f"unknown nature {self.nature!r}")

    @property
    def key(self) -> CellKey:
        return (self.source, self.kind, self.level)


@dataclass(slots=True)
class _State:
    runs: int = 0
    skill: float = 1.0


class Truth:
    """The cells' natures and where each one stands now."""

    def __init__(self, cells: list[CellSpec], *, seed: int, project: str = "") -> None:
        keys = [cell.key for cell in cells]
        if len(set(keys)) != len(keys):
            raise ValueError("two cells of one project share a key")
        self.cells = {cell.key: cell for cell in cells}
        self._state = {cell.key: _State() for cell in cells}
        self._luck = {
            cell.key: random.Random(f"{seed}:{project}:{cell.source}:{cell.kind}:{cell.level}")  # noqa: S311 - a seeded simulation
            for cell in cells
        }

    def chance(self, key: CellKey) -> float:
        """The chance that the next run of this cell merges as built."""
        nature, state = self.cells[key].nature, self._state[key]
        if nature == "learnable":
            return min(LEARN_TO, LEARN_FROM + LEARN_STEP * state.runs)
        if nature == "noise":
            return NOISE
        if nature == "mastered":
            return MASTERED
        if nature == "decaying":
            return DECAY_FLOOR + (DECAY_TOP - DECAY_FLOOR) * state.skill
        return 0.0

    def luck(self, key: CellKey) -> random.Random:
        """The cell's own stream of chance."""
        return self._luck[key]

    def practise(self, key: CellKey) -> None:
        """A run of this cell happened."""
        state = self._state[key]
        state.runs += 1
        state.skill = min(1.0, state.skill + DECAY_RECOVER)

    def rest(self, key: CellKey) -> None:
        """One step passed without a run of this cell."""
        if self.cells[key].nature == "decaying":
            state = self._state[key]
            state.skill = max(0.0, state.skill - DECAY_PER_STEP)

    def runs(self, key: CellKey) -> int:
        return self._state[key].runs

    def competence(self) -> float:
        """The mean chance over every cell: how good the system is at everything now."""
        return sum(self.chance(key) for key in self.cells) / len(self.cells)

    def by_nature(self) -> dict[str, float]:
        """The mean chance per nature, to say where competence was won or lost."""
        found: dict[str, list[float]] = {}
        for key, cell in self.cells.items():
            found.setdefault(cell.nature, []).append(self.chance(key))
        return {nature: sum(values) / len(values) for nature, values in sorted(found.items())}
