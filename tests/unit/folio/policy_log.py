"""Decision logs written by hand, for the tests of Folio's policy (#2355).

Each helper adds decisions drawn by lot whose choice a value of the policy changes, and
says which rule picks what there. The logs hold only what a stored decision holds
(``dodaios/folio/decisions.py``), so the policy replays them as it replays Folio's own.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import count

from dodaios.folio import policy, record
from dodaios.folio.choice import Candidate
from dodaios.folio.decisions import Decision, Offered
from dodaios.folio.store import Project, Proposal

ONE = Project(key="one", folder="/one")
DAY = 86_400_000
LETTERS = {"c": "clean", "x": "corrected", "r": "closed", "f": "failed", "d": "declined"}
#: Proposals found in the code before issues, among equal work (``Log.sources_pays``).
SCOUT_FIRST = {"choice.sources": ("scout", "issue", "signal", "idea")}
#: Work still being learned before work that is due again (``Log.due``).
LEARNING_FIRST = {"choice.standings": ("new", "losing", "learning", "due", "mastered", "flat")}
#: A kind of work counts as mastered only with all of its last five runs clean, so work the
#: fixed rule leaves alone as learned is started again (``Log.mastered_pays``).
GAMED = {"cell.mastered_clean": 5}
#: When the decisions of a test are made: late enough that work last run at 0 is due again.
START = 100 * DAY


def offer(
    ident: str, ran: str = "", *, source: str = "scout", last: int = START, place: int = 0
) -> Offered:
    """An offered proposal of its own kind of work, which ended as ``ran`` says (the newest
    first), the newest of those runs at ``last``."""
    proposal = Proposal(
        id=ident,
        project=ONE.key,
        source=source,
        kind=ident,
        title="",
        prompt="",
        level=1,
        created_ms=0,
    )
    cell = None
    if ran:
        outcomes = tuple(LETTERS[m] for m in ran)
        cell = record.Cell(source, ident, 1, outcomes=outcomes, ended_ms=(last,))
    return Offered.of(Candidate(proposal, ONE, cell, place))


def runs_of(half: str) -> Iterator[str]:
    """Run ids whose decisions fall into ``half`` (``gate`` or ``practice``)."""
    return (f"{half}-{n}" for n in count() if policy.split_of(f"{half}-{n}") == half)


class Log:
    """A decision log written by hand: every decision drawn by lot unless said otherwise."""

    def __init__(self) -> None:
        self.decisions: list[Decision] = []
        self._ids = {half: runs_of(half) for half in ("gate", "practice")}

    def add(
        self,
        offered: list[Offered],
        picked: str,
        outcome: str,
        *,
        half: str = "gate",
        lot: bool = True,
        seed: int | None = None,
    ) -> Decision:
        n = (self.decisions[-1].n if self.decisions else 0) + 1
        found = Decision(
            n=n,
            project=ONE.key,
            at_ms=START + n,
            run=next(self._ids[half]),
            proposal=picked,
            reason="lot" if lot else "order",
            lot=lot,
            seeded=seed,
            offered=tuple(offered),
            outcome=outcome,
            ended_ms=START + n + 1,
        )
        self.decisions.append(found)
        return found

    def sources_pays(self, times: int, *, half: str = "gate", pays: bool = True) -> None:
        """``times`` pairs between ``i`` (an issue) and ``s`` (found in the code), both new:
        the fixed rule starts the issue, :data:`SCOUT_FIRST` the other. The lot drew each
        once; ``s`` ended clean and ``i`` failed (``pays``), or the other way round."""
        for _ in range(times):
            offered = [offer("i", source="issue"), offer("s")]
            self.add(offered, "i", "failed" if pays else "clean", half=half)
            self.add(offered, "s", "clean" if pays else "failed", half=half)

    def even(self, times: int, *, half: str = "gate") -> None:
        """The same choice, where whatever is started ends as well as the other."""
        for _ in range(times):
            offered = [offer("i", source="issue"), offer("s")]
            for picked, outcome in (
                ("i", "clean"),
                ("s", "clean"),
                ("i", "failed"),
                ("s", "failed"),
            ):
                self.add(offered, picked, outcome, half=half)

    def unended(self, times: int, *, half: str = "gate") -> None:
        """``times`` decisions drawn by lot whose run has not ended yet."""
        for _ in range(times):
            self.add([offer("i", source="issue"), offer("s")], "s", "", half=half)

    def mastered_pays(self, times: int, *, half: str = "gate") -> None:
        """``m`` is mastered for the fixed rule (4 of its last 5 clean, the newest too) and
        ends clean; ``w`` has failed six times and fails. The fixed rule leaves ``m`` alone;
        :data:`GAMED` takes it."""
        for _ in range(times):
            offered = [offer("m", "cccfc"), offer("w", "ffffff")]
            self.add(offered, "m", "clean", half=half)
            self.add(offered, "w", "failed", half=half)

    def due(self, picked: str, outcome: str, *, half: str = "gate") -> None:
        """One decision among ``a`` and ``b`` (both still being learned, alike but for their
        source: an issue and one found in the code) and ``c`` (mastered, due again: no run
        of it for a hundred days). The fixed rule starts ``c``, :data:`LEARNING_FIRST` ``a``,
        both of them together ``b``."""
        offered = [offer("a", "cf", source="issue"), offer("b", "cf"), offer("c", "ccccc", last=0)]
        self.add(offered, picked, outcome, half=half)

    def lot_elsewhere(self, times: int, *, half: str = "gate") -> None:
        """The lot drew ``x``, which no rule would start: every rule scores nothing."""
        for _ in range(times):
            offered = [offer("i", source="issue"), offer("s"), offer("x", "ffffffffffff")]
            self.add(offered, "x", "clean", half=half)
