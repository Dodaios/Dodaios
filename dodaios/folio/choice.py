"""Which proposal Folio starts next by itself: what an open goal needs, else where it learns.

Among the proposals it may start without the person (:meth:`Folio.needs_seal`
says no: the source is not rested, the kind of work does not rest, ...),
Folio chooses in this order:

1. one start in :data:`LOT_ONE_IN` is **drawn by lot** among all of them, each
   equally likely, and its run is marked ``explored`` (with a single one there is
   nothing to draw). The draw is seeded with
   the number of runs Folio has opened (:func:`draw`), so the same record draws
   the same way and a test is deterministic;
2. otherwise a proposal that **counts toward an open goal** of its project
   (:func:`counts_toward`) goes first;
3. among those (or among all, when none counts toward a goal), the kind of
   work (the record's cell, :mod:`.record`) Folio learns the most from, by its
   :func:`standing`, in the order of :data:`STANDINGS`:

   a. ``new``: tried fewer than :data:`TRY_FIRST` times, the fewest runs first;
   b. ``losing``: losing ground, mastered just before one of its last
      :data:`~.record.MASTERED_SPAN` settled runs and not now (``Cell.losing``);
   c. ``due``: mastered, and no run of it ended for :data:`LOOK_AGAIN_MS`: a
      skill left alone can slip, and only a run shows it. The one left alone
      the longest first;
   d. ``learning``: by a score of three parts (:func:`terms`), highest first:
      its learning progress in either direction (``Cell.change``: a fall
      counts like a rise) as a share of the runs compared, that is the change
      in clean merges divided by those runs (4, or half its runs while it has
      fewer than 8), so a change of 2 among 4 runs is 0.5; plus a doubt of
      :data:`DOUBT` divided by the square root of its runs; plus
      :data:`WAIT_WEIGHT` for every :data:`LOOK_AGAIN_MS` since its newest run
      ended;
   e. ``mastered``: the one left alone the longest first;
   f. ``flat``: its record moves too little to learn from: every run of it was
      declined, or it has :data:`FLAT_AFTER` runs or more, is not mastered, and
      the clean merges of its newest runs differ from those of the runs before
      by fewer than :data:`FLAT_GAIN`, up or down (a fall counts like a rise
      here too). The one with the largest share of its runs merged as built
      first. While anything else may start, it starts only by lot, or when it
      counts toward an open goal and nothing else that does stands higher;

4. then the order Folio always had: the project, the source, the oldest first.

The numbers and the two orders above are values of Folio's policy
(:mod:`.policy`): :func:`choose` reads the policy in effect, or the one it is
given (a replay of the decision log). As shipped they are the constants below,
and the rule is the one above. The lot is not one of them: it is what every
replay of the rule is measured on, so :func:`draw` reads only what ships.

Every choice comes with its reason (:attr:`Choice.reason` and
:attr:`Choice.fields`, a key of the phrase catalog under ``folio.choice``), so
the run's journal can say why it was started (:func:`_reason`). Each reason
compares only with the proposals that may start by themselves right now.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from . import policy
from .policy import Policy
from .record import Cell, CellKey, cell_of
from .store import Goal, Project, Proposal

#: The order of the sources as shipped (``choice.sources`` of :mod:`.policy`); the lot
#: always draws in this order.
SOURCE_ORDER: Final[dict[str, int]] = {
    source: place for place, source in enumerate(policy.default("choice.sources"))
}
#: One start in this many is drawn by lot (#2346): every kind of work Folio may start keeps
#: a chance, also one the order below would leave alone for good.
LOT_ONE_IN: Final[int] = 5
#: What the lot is seeded with, besides the number of runs opened so far.
LOT_SEED: Final[str] = "folio-lot"
#: Every kind of work is tried this often before any is preferred to another: one run says
#: nothing about a learning progress. Never below 2: the progress (:func:`terms`) divides by
#: half the runs, which one run leaves at none: the policy's limits keep it there.
TRY_FIRST: Final[int] = policy.default("choice.try_first")
#: The doubt a kind of work still being learned gets, divided by the square root of its
#: runs: after 2 runs 0.71, after 4 runs 0.5, after 9 runs a third. Few runs that went
#: flat by chance do not end its learning at once.
DOUBT: Final[float] = policy.default("choice.doubt")
#: From this many settled runs on, a kind of work that is not mastered must show a change to
#: stay "learning": ten runs bring one that can be learned at all close to its best.
FLAT_AFTER: Final[int] = policy.default("choice.flat_after")
#: The change it must show, in either direction: its newest 4 runs merged unchanged at
#: least this many times more, or this many times fewer, than the 4 before. One is what a
#: coin flip shows more than a third of the time.
FLAT_GAIN: Final[int] = policy.default("choice.flat_gain")
#: A mastered kind of work no run of which ended for this long is looked at again: twelve
#: days, so a project with a dozen mastered kinds spends about one run a day on it.
LOOK_AGAIN_MS: Final[int] = policy.default("choice.look_again_days") * 86_400_000
#: A kind of work still being learned gains this much weight for every
#: :data:`LOOK_AGAIN_MS` it waits, so a slow one is not left alone for good.
WAIT_WEIGHT: Final[float] = policy.default("choice.wait_weight")
_DAY_MS: Final[int] = 86_400_000

#: The standings in the order they are preferred, the first first, as shipped
#: (``choice.standings`` of :mod:`.policy`).
STANDINGS: Final[tuple[str, ...]] = policy.default("choice.standings")
#: Why a kind of work still being learned won, by the part of its score (:func:`terms`) that
#: made the difference: its progress, its few runs (the doubt), or its wait. Then
#: ``learning_only`` (no other kind still being learned may start) and ``learning_weighed``
#: (the part that made the difference is not the highest of every rival).
LEARNING_REASONS: Final[tuple[str, ...]] = (
    "learning",
    "learning_fewest",
    "learning_waited",
    "learning_only",
    "learning_weighed",
)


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


@dataclass(frozen=True, slots=True)
class Choice:
    proposal: Proposal
    project: Project
    #: Why this one, a key under ``folio.choice``: ``sealed`` (the person's seal), ``lot``,
    #: ``goal_level``, ``goal_source``, ``goal_nudges``, ``only``, the standing
    #: that won (:data:`STANDINGS`; ``new`` is ``fewest`` once the kind has a run;
    #: ``learning`` is one of :data:`LEARNING_REASONS`), or ``order`` when the old order
    #: decided (:func:`_reason`).
    reason: str
    fields: dict[str, Any] = field(default_factory=dict)
    #: Drawn by lot (#2346): the run is marked ``explored``.
    explored: bool = False
    #: What the rule read, as :meth:`Folio._next` gave it: every candidate in its order, the
    #: open goals, the moment and the lot's seed. The decision log keeps them
    #: (:mod:`.decisions`); a seal has none.
    among: tuple[Candidate, ...] = ()
    goals: tuple[Goal, ...] = ()
    at_ms: int = 0
    seed: int | None = None


def _waited(cell: Cell, now: int) -> int:
    """How long ago its newest settled run ended."""
    return now - cell.ended_ms[0] if cell.ended_ms else now


def standing(candidate: Candidate, now: int, rules: Policy | None = None) -> str:
    """Where the candidate's kind of work stands for the choice: one of :data:`STANDINGS`,
    by ``rules`` (the policy in effect when none is given)."""
    rules = rules if rules is not None else policy.current()
    cell = candidate.cell
    if cell is None or cell.settled < rules["choice.try_first"]:
        return "new"
    if cell.losing_by(rules):
        return "losing"
    if cell.mastered_by(rules):
        return "due" if _waited(cell, now) >= rules.look_again_ms else "mastered"
    if all(outcome == "declined" for outcome in cell.outcomes):
        return "flat"
    gained, _span = cell.change(rules)
    # In either direction (#2346): a fall in clean merges is progress to learn from too.
    if cell.settled >= rules["choice.flat_after"] and abs(gained) < rules["choice.flat_gain"]:
        return "flat"
    return "learning"


def terms(cell: Cell, now: int, rules: Policy | None = None) -> tuple[float, float, float]:
    """The three parts of the score of a kind of work still being learned, each higher first:

    * its **progress**: the change in clean merges (:meth:`Cell.change`, in either
      direction) divided by the runs compared, 4 or half its runs: a share, so a change of
      2 among 4 runs is 0.5 and a change of 1 among 1 run is 1;
    * its **doubt**: :data:`DOUBT` divided by the square root of its runs;
    * its **wait**: :data:`WAIT_WEIGHT` for every :data:`LOOK_AGAIN_MS` since its newest run
      ended.

    It needs :data:`TRY_FIRST` runs or more, as every kind of work still being learned has.
    The numbers are those of ``rules`` (the policy in effect when none is given).
    """
    rules = rules if rules is not None else policy.current()
    gained, span = cell.change(rules)
    waited = _waited(cell, now) / rules.look_again_ms
    doubt, wait = rules["choice.doubt"], rules["choice.wait_weight"]
    return abs(gained) / span, doubt / math.sqrt(cell.settled), wait * waited


def _worth(candidate: Candidate, kind: str, now: int, rules: Policy) -> float:
    """Within one standing, higher first."""
    cell = candidate.cell
    if cell is None:
        return 0.0
    if kind == "new":
        return -float(cell.settled)
    if kind == "learning":
        progress, doubt, wait = terms(cell, now, rules)
        return progress + doubt + wait
    if kind in ("due", "mastered"):
        return float(_waited(cell, now))
    if kind == "flat":
        return cell.clean / cell.settled
    return 0.0


def _rank(candidate: Candidate, now: int, rules: Policy) -> tuple[int, float, int, int, int]:
    """Lower first: the standing, what it is worth within it, then the old order."""
    kind = standing(candidate, now, rules)
    return (
        rules["choice.standings"].index(kind),
        -_worth(candidate, kind, now, rules),
        candidate.place,
        rules.source_rank(candidate.proposal.source),
        candidate.proposal.created_ms,
    )


def counts_toward(goal: Goal, proposal: Proposal) -> bool:
    """Would a run of ``proposal`` count toward ``goal``, an open goal of its project?

    A level goal counts the runs at its level, a source goal the proposals of its source,
    a goal for fewer follow-up orders every run. Folio opens no other kind of goal.
    """
    if goal.project != proposal.project or goal.state != "open":
        return False
    if goal.kind == "level":
        return proposal.level == (int(goal.subject) if goal.subject.isdigit() else 1)
    if goal.kind == "source":
        return proposal.source == goal.subject
    return goal.kind == "nudges"


def _goal_reason(goal: Goal) -> tuple[str, dict[str, Any]]:
    if goal.kind == "level":
        level = int(goal.subject) if goal.subject.isdigit() else 1
        return "goal_level", {"level": level + 1}
    if goal.kind == "source":
        return "goal_source", {"source": goal.subject}
    return "goal_nudges", {}


def draw(seed: int, candidates: Sequence[Candidate]) -> Candidate | None:
    """The lot for the run Folio opens as its ``seed``-th: one of ``candidates``, one time in
    :data:`LOT_ONE_IN`, else ``None``. The same seed and candidates draw the same; a single
    candidate is no lot."""
    luck = random.Random(f"{LOT_SEED}:{seed}")  # noqa: S311 - a seeded lot, not a secret
    if len(candidates) < 2 or luck.randrange(LOT_ONE_IN) != 0:
        return None
    ordered = sorted(
        candidates,
        key=lambda c: (
            c.place,
            SOURCE_ORDER.get(c.proposal.source, 9),
            c.proposal.created_ms,
            c.proposal.id,
        ),
    )
    return ordered[luck.randrange(len(ordered))]


def _kind_of(candidate: Candidate) -> tuple[str, CellKey]:
    """Its kind of work: the record's cell, in its project."""
    return candidate.project.key, cell_of(candidate.proposal)


def _reason(
    best: Candidate, pool: list[Candidate], now: int, rules: Policy
) -> tuple[str, dict[str, Any]]:
    """Why ``best`` won in ``pool``, the proposals that may start by themselves right now.

    Its rivals are the proposals of another kind of work; another proposal of its own kind
    has the same record and is none. When a rival stands as high as ``best`` (the same
    standing, worth as much within it), or there is no rival, the old order decided
    (``order``). Otherwise ``best`` beat every rival by its standing or within it, and the
    reason says how, true of every rival.
    """
    cell = best.cell
    if len(pool) == 1:
        return "only", {}
    if cell is None:
        return "new", {}
    kind = standing(best, now, rules)
    worth = _worth(best, kind, now, rules)
    rivals = [other for other in pool if _kind_of(other) != _kind_of(best)]
    if not rivals or any(
        standing(other, now, rules) == kind and _worth(other, kind, now, rules) == worth
        for other in rivals
    ):
        return "order", {"n": best.settled}
    span = rules["cell.mastered_span"]
    newest = cell.outcomes[:span].count("clean")
    if kind == "new":
        return "fewest", {"n": cell.settled}
    if kind == "losing":
        return "losing", {"clean": newest, "n": span}
    if kind == "learning":
        return _learning_reason(cell, rivals, now, rules)
    if kind in ("due", "mastered"):
        days = _waited(cell, now) // _DAY_MS
        return kind, {"clean": newest, "n": span, "days": days}
    return "flat", {"clean": cell.clean, "n": cell.settled}


def _learning_reason(
    cell: Cell, rivals: list[Candidate], now: int, rules: Policy
) -> tuple[str, dict[str, Any]]:
    """Why the kind of work ``cell``, still being learned, won over ``rivals``, each of
    another kind and each lower: one of :data:`LEARNING_REASONS`.

    The part of the score (:func:`terms`) with the biggest lead over the runner-up still
    being learned made the difference; it is named only while it is also the highest of
    every rival still being learned, so the sentence is true of all of them ("moves the
    most", "the fewest finished runs", "waited the longest"). Otherwise the parts are
    named together.
    """
    gained, span = cell.change(rules)
    recent = cell.outcomes[:span].count("clean")
    fields: dict[str, Any] = {"recent": recent, "before": recent - gained, "n": span}
    learning = [
        other.cell
        for other in rivals
        if other.cell is not None and standing(other, now, rules) == "learning"
    ]
    if not learning:
        return "learning_only", fields
    mine = terms(cell, now, rules)
    runner_up = max(learning, key=lambda rival: sum(terms(rival, now, rules)))
    leads = [own - theirs for own, theirs in zip(mine, terms(runner_up, now, rules), strict=True)]
    decided = max(range(len(leads)), key=leads.__getitem__)
    if not all(mine[decided] > terms(rival, now, rules)[decided] for rival in learning):
        return "learning_weighed", fields
    if decided == 1:
        fields["runs"] = cell.settled
    return LEARNING_REASONS[decided], fields


def choose(
    candidates: list[Candidate],
    *,
    goals: Sequence[Goal] = (),
    now: int = 0,
    seed: int | None = None,
    rules: Policy | None = None,
) -> Choice | None:
    """The candidate to start, with the reason; ``None`` when there is none.

    ``goals``: the open goals of the candidates' projects. ``now``: the moment of the
    choice. ``seed``: the number of runs Folio has opened so far, which seeds the lot;
    ``None`` draws no lot. ``rules``: the policy to choose by; the one in effect when none
    is given (a replay of the decision log gives another).
    """
    if not candidates:
        return None
    rules = rules if rules is not None else policy.current()
    drawn = draw(seed, candidates) if seed is not None else None
    if drawn is not None:
        return Choice(drawn.proposal, drawn.project, "lot", {"n": len(candidates)}, explored=True)
    counting = [c for c in candidates if any(counts_toward(g, c.proposal) for g in goals)]
    pool = counting or candidates
    best = min(pool, key=lambda c: _rank(c, now, rules))
    if counting and len(counting) < len(candidates):
        goal = next(g for g in goals if counts_toward(g, best.proposal))
        reason, fields = _goal_reason(goal)
        return Choice(best.proposal, best.project, reason, fields)
    reason, fields = _reason(best, pool, now, rules)
    return Choice(best.proposal, best.project, reason, fields)
