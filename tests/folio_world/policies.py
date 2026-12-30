"""Choice rules to drive the world with: Folio's own and the ones it must beat.

Every policy sees exactly what Folio's loop sees. What the person sealed starts
first; then the policy picks among the proposals ``Folio._free`` admits (mode,
level, size, rests, the daily cap) and the person's shares of self-started work
leave (``bets.within_shares``), so a baseline differs from Folio's rule only in
the choice itself.

* :func:`.driver.production`: ``Folio._next()``, the rule on the branch under test.
* :func:`uniform`: one admissible proposal by lot, every one equally likely.
* :func:`drawn`: the same lot, written into the decision log as Folio's own
  choice with everything it was drawn among: the log a policy gate replays
  (#2355).
* :func:`frozen_main`: the rule as it stood on ``main`` when the harness was
  written (``choice.py`` of December 2026), copied here so that it stays what
  it was while ``choice.py`` changes. It reads only a cell's outcomes.
* :func:`reference`: a plain learning-progress rule with a lot. It is not
  Folio's rule; it shows that the margin a new rule must clear
  (:data:`.worlds.MARGIN`) can be cleared from what Folio's record knows.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import TYPE_CHECKING

from dodaios.folio import bets, record
from dodaios.folio.choice import Candidate, Choice

if TYPE_CHECKING:
    from .driver import Policy, World

Rule = Callable[[list[Candidate]], Candidate | None]

#: ``choice.SOURCE_ORDER`` of December 2026.
_FROZEN_SOURCES: dict[str, int] = {"issue": 0, "scout": 1, "signal": 2, "idea": 3}
#: ``record.MASTERED_SPAN`` and ``record.MASTERED_CLEAN`` of December 2026.
_FROZEN_SPAN, _FROZEN_CLEAN = 5, 4


def admitted(world: World) -> tuple[Choice | None, list[Candidate]]:
    """What the person sealed (it starts first), else every proposal Folio may start."""
    folio, store = world.folio, world.store
    projects = {p.key: p for p in store.projects() if p.enabled and not p.blocked}
    for proposal in sorted(store.proposals(states=("queued",)), key=lambda p: p.updated_ms):
        project = projects.get(proposal.project)
        if project is not None:
            return Choice(proposal, bets.run_project(proposal, project), "sealed"), []
    stamp = world.clock()
    free = [
        candidate
        for place, project in enumerate(projects.values())
        for candidate in bets.within_shares(store, folio._free(project, place, stamp), stamp)
    ]
    return None, free


def policy(rule: Rule) -> Policy:
    """A policy that lets ``rule`` pick among the admitted proposals."""

    def choose(world: World) -> Choice | None:
        sealed, free = admitted(world)
        if sealed is not None:
            return sealed
        picked = rule(free)
        if picked is None:
            return None
        return Choice(picked.proposal, picked.project, "order", {"n": picked.settled})

    return choose


def uniform(seed: int) -> Policy:
    """Every admissible proposal equally likely, from a stream of its own."""
    luck = random.Random(f"{seed}:uniform")  # noqa: S311 - a seeded simulation

    def rule(free: list[Candidate]) -> Candidate | None:
        return free[luck.randrange(len(free))] if free else None

    return policy(rule)


def drawn(seed: int) -> Policy:
    """Every start by lot, every admissible proposal equally likely, with what it was drawn
    among and when: the decision log of these runs is all drawn by lot (#2355)."""
    luck = random.Random(f"{seed}:drawn")  # noqa: S311 - a seeded simulation

    def choose(world: World) -> Choice | None:
        sealed, free = admitted(world)
        if sealed is not None:
            return sealed
        if not free:
            return None
        picked = free[luck.randrange(len(free))]
        return Choice(
            picked.proposal,
            picked.project,
            "order",
            {"n": picked.settled},
            among=tuple(free),
            at_ms=world.clock.peek(),
        )

    return choose


def _outcomes(candidate: Candidate) -> tuple[str, ...]:
    return candidate.cell.outcomes if candidate.cell is not None else ()


def frozen_rank(candidate: Candidate) -> tuple[int, float, int, int, int]:
    """The order of ``choice.Candidate.rank`` as it stood: fewest settled runs, the least
    certain outcome (clean share nearest one half), the project, the source, the oldest."""
    outcomes = _outcomes(candidate)
    settled = len(outcomes)
    uncertainty = abs(outcomes.count("clean") / settled - 0.5) if settled else 0.0
    source = _FROZEN_SOURCES.get(candidate.proposal.source, 9)
    return (settled, uncertainty, candidate.place, source, candidate.proposal.created_ms)


def frozen_mastered(candidate: Candidate) -> bool:
    last = _outcomes(candidate)[:_FROZEN_SPAN]
    return len(last) >= _FROZEN_SPAN and last.count("clean") >= _FROZEN_CLEAN


def frozen_pick(free: list[Candidate]) -> Candidate | None:
    """``choice.choose`` as it stood: skip a mastered cell while another exists."""
    if not free:
        return None
    pool = [c for c in free if not frozen_mastered(c)] or free
    return min(pool, key=frozen_rank)


def frozen_main() -> Policy:
    return policy(frozen_pick)


#: The reference rule: a fifth of its starts by lot (as #2346 asks) ...
REFERENCE_LOT: float = 0.2
#: ... every cell is tried twice before any is preferred ...
REFERENCE_NEW: int = 2
#: ... a cell that never merged in this many runs is no learning field (#2346 rests it) ...
REFERENCE_HOPELESS: int = 6
#: ... a cell is good while 3 of its last 4 runs merged as built ...
REFERENCE_GOOD: float = 0.75
#: ... progress compares the clean share of its newest runs with as many before, up to 5 ...
REFERENCE_SPAN: int = 5
#: ... a cell that is not good after this many runs and gained less than this is flat:
#: it shows no progress, so only the lot reaches it ...
REFERENCE_FLAT_AFTER: int = 10
REFERENCE_FLAT_GAP: float = 0.2
#: ... a cell still being learned gets the benefit of the doubt, less the more it was run ...
REFERENCE_OPTIMISM: float = 1.0
#: ... and a good cell is looked at again after 25 steps (about 8 days) without a run.
REFERENCE_STALE_STEPS: int = 25


def _last_ends(world: World) -> dict[tuple[str, str, int], int]:
    """When each cell's newest settled run ended, from the record (``runs.updated_ms``)."""
    ends: dict[tuple[str, str, int], int] = {}
    for key in world.names:
        runs, proposals = world.folio._facts(key)
        by_id = {p.id: p for p in proposals}
        for run in runs:
            proposal = by_id.get(run.proposal)
            if run.state in record.SETTLED and proposal is not None:
                cell = record.cell_of(proposal)
                ends[cell] = max(ends.get(cell, 0), run.updated_ms)
    return ends


def reference_score(outcomes: tuple[str, ...], age_steps: float) -> tuple[int, float, float]:
    """Higher first: new cells, then cells being learned (by progress and doubt), then good
    cells (stale ones first, then by their clean share), then flat and hopeless cells.

    ``outcomes``: the cell's settled runs, newest first, as the record keeps them.
    """
    n = len(outcomes)
    if n < REFERENCE_NEW:
        return (4, -float(n), 0.0)
    merged = [1 if outcome == "clean" else 0 for outcome in outcomes]
    if 1 not in merged and n >= REFERENCE_HOPELESS:
        return (0, 0.0, 0.0)
    share = sum(merged[:4]) / len(merged[:4])
    if share >= REFERENCE_GOOD:
        return (2, 1.0 if age_steps > REFERENCE_STALE_STEPS else 0.0, share)
    span = min(REFERENCE_SPAN, n // 2)
    gained = sum(merged[:span]) / span - sum(merged[span : 2 * span]) / span
    if n >= REFERENCE_FLAT_AFTER and gained < REFERENCE_FLAT_GAP:
        return (1, 0.0, share)
    return (3, abs(gained) + REFERENCE_OPTIMISM / n**0.5, 0.0)


def reference(seed: int) -> Policy:
    """The witness: a rule built from nothing but Folio's record that clears the margin and
    the choice scenarios of #2346 (``tests/unit/folio/test_folio_world_baselines.py``)."""
    luck = random.Random(f"{seed}:reference")  # noqa: S311 - a seeded simulation

    def choose(world: World) -> Choice | None:
        sealed, free = admitted(world)
        if sealed is not None:
            return sealed
        if not free:
            return None
        if luck.random() < REFERENCE_LOT:
            picked = free[luck.randrange(len(free))]
        else:
            ends, now = _last_ends(world), world.clock.peek()

            def score(c: Candidate) -> tuple[tuple[int, float, float], int]:
                age = (now - ends.get(record.cell_of(c.proposal), 0)) / world.plan.step_ms
                return (reference_score(_outcomes(c), age), -c.proposal.created_ms)

            picked = max(free, key=score)
        return Choice(picked.proposal, picked.project, "order", {"n": picked.settled})

    return choose
