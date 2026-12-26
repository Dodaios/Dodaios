"""Which proposal Folio starts next by itself: the one it learns the most from.

Among the proposals it may start without the person (:meth:`Folio.needs_seal`
says no, and the source is not rested), Folio prefers the kind of work it
knows least about. The kind is the record's cell (:mod:`.record`):

1. a cell that is mastered is skipped while any other choice exists;
2. the cell with the fewest settled runs comes first;
3. among equals, the cell whose outcome is the least certain: its share of
   clean merges is nearest to one half;
4. then the order Folio always had: the project, the source, the oldest first.

Every choice comes with its reason (:attr:`Choice.reason` and
:attr:`Choice.fields`, a key of the phrase catalog under ``folio.choice``), so
the run's journal can say why it was started.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from .record import MASTERED_SPAN, Cell
from .store import Project, Proposal

SOURCE_ORDER: Final[dict[str, int]] = {"issue": 0, "scout": 1, "signal": 2, "idea": 3}


@dataclass(frozen=True, slots=True)
class Candidate:
    proposal: Proposal
    project: Project
    #: What the record knows about this kind of work; ``None`` before its first settled run.
    cell: Cell | None = None
    #: The project's place in the old order.
    place: int = 0

    @property
    def settled(self) -> int:
        return self.cell.settled if self.cell is not None else 0

    @property
    def mastered(self) -> bool:
        return self.cell is not None and self.cell.mastered

    @property
    def uncertainty(self) -> float:
        return self.cell.uncertainty if self.cell is not None else 0.0

    def rank(self) -> tuple[int, float, int, int, int]:
        source = SOURCE_ORDER.get(self.proposal.source, 9)
        return (self.settled, self.uncertainty, self.place, source, self.proposal.created_ms)


@dataclass(frozen=True, slots=True)
class Choice:
    proposal: Proposal
    project: Project
    #: Why this one, a key under ``folio.choice``: ``sealed`` (the person's seal), or
    #: ``only``, ``new``, ``fewest``, ``uncertain``, ``unmastered``, ``mastered``, ``order``.
    reason: str
    fields: dict[str, Any] = field(default_factory=dict)
    #: Everything it was chosen among, in the order the rule was given it, and the moment:
    #: what the decision log keeps (:mod:`.decisions`). Empty for what the person sealed.
    among: tuple[Candidate, ...] = ()
    at_ms: int = 0


def _reason(best: Candidate, pool: list[Candidate], skipped: int) -> tuple[str, dict[str, Any]]:
    """Why ``best`` won in ``pool``; ``skipped`` mastered candidates were left out of it."""
    cell = best.cell
    if len(pool) + skipped == 1:
        return "only", {}
    if cell is None:
        return "new", {}
    if best.mastered:
        clean = cell.outcomes[:MASTERED_SPAN].count("clean")
        return "mastered", {"clean": clean, "n": MASTERED_SPAN}
    if any(other.settled != best.settled for other in pool):
        return "fewest", {"n": best.settled}
    if any(other.uncertainty != best.uncertainty for other in pool):
        return "uncertain", {"clean": cell.clean, "n": cell.settled}
    if len(pool) == 1:
        return "unmastered", {"n": best.settled}
    return "order", {"n": best.settled}


def choose(candidates: list[Candidate]) -> Choice | None:
    """The candidate to start, with the reason; ``None`` when there is none."""
    if not candidates:
        return None
    open_cells = [c for c in candidates if not c.mastered]
    pool = open_cells or candidates
    best = min(pool, key=Candidate.rank)
    reason, fields = _reason(best, pool, len(candidates) - len(pool))
    return Choice(best.proposal, best.project, reason, fields)
