"""Which proposal Folio starts next by itself: the one it learns the most from.

Among the proposals it may start without the person (:meth:`Folio.needs_seal`
says no, and the source is not rested), Folio prefers the kind of work it
knows least about. The kind is the record's cell (:mod:`.record`):

1. a cell that is mastered is skipped while any other choice exists;
2. the cell with the fewest settled runs comes first;
3. among equals, the cell whose outcome is the least certain: its share of
   clean merges is nearest to one half;
4. then the order Folio always had: the project, the source, the oldest first.

Which of 2 and 3 decides first, the order of the sources and when a cell counts
as mastered are values of Folio's policy (:mod:`.policy`); :func:`choose`
reads the policy in effect, or the one it is given (a replay of the decision
log). As shipped, the rule is the one above.

Every choice comes with its reason (:attr:`Choice.reason` and
:attr:`Choice.fields`, a key of the phrase catalog under ``folio.choice``), so
the run's journal can say why it was started.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from . import policy
from .record import Cell
from .store import Project, Proposal

#: The order of the sources as shipped (``choice.sources`` of :mod:`.policy`).
SOURCE_ORDER: Final[dict[str, int]] = {
    source: place for place, source in enumerate(policy.default("choice.sources"))
}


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
        return self.mastered_by(policy.current())

    def mastered_by(self, rules: policy.Policy) -> bool:
        return self.cell is not None and rules.mastered(self.cell.outcomes)

    @property
    def uncertainty(self) -> float:
        return self.cell.uncertainty if self.cell is not None else 0.0

    def rank(self, rules: policy.Policy | None = None) -> tuple[float, float, int, int, int]:
        """Lower starts first, by ``rules`` (the policy in effect when none is given)."""
        rules = rules or policy.current()
        first, second = (self._preference(name) for name in rules.get("choice.order"))
        source = rules.source_rank(self.proposal.source)
        return (first, second, self.place, source, self.proposal.created_ms)

    def _preference(self, name: str) -> float:
        return self.settled if name == "fewest" else self.uncertainty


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


def _reason(
    best: Candidate, pool: list[Candidate], skipped: int, rules: policy.Policy
) -> tuple[str, dict[str, Any]]:
    """Why ``best`` won in ``pool``; ``skipped`` mastered candidates were left out of it."""
    cell = best.cell
    if len(pool) + skipped == 1:
        return "only", {}
    if cell is None:
        return "new", {}
    if best.mastered_by(rules):
        span = int(rules.get("cell.mastered_span"))
        return "mastered", {"clean": cell.outcomes[:span].count("clean"), "n": span}
    for name in rules.get("choice.order"):
        if name == "fewest" and any(other.settled != best.settled for other in pool):
            return "fewest", {"n": best.settled}
        if name == "uncertain" and any(other.uncertainty != best.uncertainty for other in pool):
            return "uncertain", {"clean": cell.clean, "n": cell.settled}
    if len(pool) == 1:
        return "unmastered", {"n": best.settled}
    return "order", {"n": best.settled}


def choose(candidates: list[Candidate], *, rules: policy.Policy | None = None) -> Choice | None:
    """The candidate to start, with the reason; ``None`` when there is none.

    ``rules``: the policy to choose by; the one in effect when none is given.
    """
    if not candidates:
        return None
    rules = rules or policy.current()
    open_cells = [c for c in candidates if not c.mastered_by(rules)]
    pool = open_cells or candidates
    best = min(pool, key=lambda c: c.rank(rules))
    reason, fields = _reason(best, pool, len(candidates) - len(pool), rules)
    return Choice(best.proposal, best.project, reason, fields)
