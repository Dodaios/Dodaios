"""What Folio knows about its own work: plain counting over settled runs, no model.

Everything here is read from ``folio.db`` and counted again each time; nothing
is estimated.

* A **cell** is one kind of work in one project: the ``(source, kind, level)``
  of a proposal. Per cell the record counts how its runs ended (merged as
  built, merged after the person changed it, closed or rejected, failed,
  declined) and the median number of follow-up orders they needed. Its last
  :data:`LAST_RUNS` settled runs are also named one by one (id, outcome and
  when it ended), so the page can name each and open its entry of the history.
* **Learning progress** of a cell compares how many of its last
  :data:`PROGRESS_SPAN` settled runs merged as built with the
  :data:`PROGRESS_SPAN` before. With fewer runs than both spans the answer is
  "too few runs to say". It is always counts, "x of n", never a percentage.
  The choice of the next run (:mod:`.choice`) reads it in either direction
  (:meth:`Cell.change`): a fall is progress too, of a skill being lost.
* A cell is **mastered** while :data:`MASTERED_CLEAN` of its last
  :data:`MASTERED_SPAN` settled runs merged as built and the newest of them did.
  A cell that was mastered just before one of its last :data:`MASTERED_SPAN`
  settled runs and is not mastered now is **losing ground** (``standing``
  ``losing``): its clean merges fell short of that rule (fewer than
  :data:`MASTERED_CLEAN` of the last :data:`MASTERED_SPAN`, or not the newest),
  so the choice prefers it again.
* A cell whose newest :data:`CELL_REST_AFTER` settled runs hold no clean merge
  is no learning field: it **rests** (``standing`` ``resting``) for
  :data:`REST_MS` from its newest settled run, like a source. While it rests
  Folio starts none of its proposals by itself; the person can seal them, and a
  clean merge ends the rest at once.
* Per **source** of proposals the record counts what was proposed, started,
  declined by the coding agent, discarded by the person and merged, and when
  one of its proposals last changed. A source whose last
  :data:`REST_AFTER` decided proposals were all declined or discarded is
  **rested**: for :data:`REST_MS` Folio starts none of its proposals by itself
  (they still show, and the person can seal them). A later merge of one of its
  proposals ends the rest. The rest is stored (``rests``), with the counts that
  began it, so the page can say since when and why.

The spans, the rests and "mastered" are values of Folio's policy
(:mod:`.policy`): the constants below are what the app ships with, and the rules
read what is in effect (:func:`.policy.current`), or the policy they are given (a
replay of the decision log). With nothing learned the two are the same.

A run that was stopped or held is not an end: its proposal is offered again,
so it is not counted. The person's own ideas (source ``person``) are counted
but never rested: they always wait for the person anyway.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Any, Final

from . import capability, policy
from .policy import Policy
from .store import FolioStore, Proposal, Rest, Run

#: How a run can end for good.
SETTLED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed", "declined"})
#: The ways a settled run is counted, in the order the page lists them.
OUTCOMES: Final[tuple[str, ...]] = ("clean", "corrected", "closed", "failed", "declined")
#: Proposal states after which nothing more happens to a proposal.
DECIDED: Final[frozenset[str]] = frozenset(
    {"merged", "closed", "rejected", "failed", "declined", "discarded"}
)
#: The ends that say the proposal was not worth making.
UNWANTED: Final[frozenset[str]] = frozenset({"declined", "discarded"})
#: The sources Folio answers for itself (``person`` is the person's own idea).
OWN_SOURCES: Final[tuple[str, ...]] = ("issue", "scout", "signal", "idea")
#: The values the rules ship with; each is declared once, with its limits, in :mod:`.policy`.
REST_AFTER: Final[int] = policy.default("rest.after")
REST_MS: Final[int] = policy.default("rest.days") * 86_400_000
PROGRESS_SPAN: Final[int] = policy.default("cell.progress_span")
MASTERED_SPAN: Final[int] = policy.default("cell.mastered_span")
MASTERED_CLEAN: Final[int] = policy.default("cell.mastered_clean")
#: A cell whose newest this many settled runs hold no clean merge rests (#2346). Six: a kind
#: of work that merges one time in five at first and better with every run (the learnable
#: work of the harness, docs/folio-verification.md) fails six in a row about one time in
#: twenty, while one that never merges is let go after six tries.
CELL_REST_AFTER: Final[int] = policy.default("cell.rest_after")
#: How many of a cell's last settled runs the page gets one by one, to name each
#: and open its entry of the history: five, the longest span "mastered" is read from
#: (the policy's limits keep a learned one within it).
LAST_RUNS: Final[int] = MASTERED_SPAN
#: How much of a project's history one reading takes in.
RUNS_READ: Final[int] = 400
PROPOSALS_READ: Final[int] = 800

CellKey = tuple[str, str, int]


def outcome(run: Run) -> str:
    """How a settled run ended, as one of :data:`OUTCOMES`."""
    if run.state == "merged":
        return "clean" if capability.clean(run) else "corrected"
    return run.state


def nudges_of(run: Run) -> int:
    return int(run.data.get("nudges") or 0)


def settled(runs: list[Run]) -> list[Run]:
    """The runs that came to an end, the newest first."""
    return sorted((r for r in runs if r.state in SETTLED), key=lambda r: r.updated_ms, reverse=True)


def median(values: list[int]) -> float:
    return float(statistics.median(values)) if values else 0.0


def cell_of(proposal: Proposal) -> CellKey:
    return (proposal.source, proposal.kind, proposal.level)


@dataclass(frozen=True, slots=True)
class Cell:
    source: str
    kind: str
    level: int
    #: How its settled runs ended, the newest first.
    outcomes: tuple[str, ...] = ()
    #: The follow-up orders each of those runs needed, in the same order.
    nudges: tuple[int, ...] = ()
    #: The ids of those runs, in the same order.
    runs: tuple[str, ...] = ()
    #: When each of those runs came to its end, in the same order.
    ended_ms: tuple[int, ...] = ()

    @property
    def settled(self) -> int:
        return len(self.outcomes)

    @property
    def clean(self) -> int:
        return self.outcomes.count("clean")

    def _mastered_after(self, skip: int, rules: Policy) -> bool:
        """Was the cell mastered once its newest ``skip`` settled runs are left out?"""
        span, clean = rules["cell.mastered_span"], rules["cell.mastered_clean"]
        last = self.outcomes[skip : skip + span]
        return len(last) >= span and last[0] == "clean" and last.count("clean") >= clean

    def mastered_by(self, rules: Policy) -> bool:
        """``cell.mastered_clean`` of the last ``cell.mastered_span`` merged as built, the
        newest of them too (:data:`MASTERED_CLEAN` of :data:`MASTERED_SPAN` as shipped)."""
        return self._mastered_after(0, rules)

    @property
    def mastered(self) -> bool:
        """Mastered by the policy in effect (:meth:`mastered_by`)."""
        return self.mastered_by(policy.current())

    def losing_by(self, rules: Policy) -> bool:
        """Losing ground: mastered just before one of its last ``cell.mastered_span`` settled
        runs, and not mastered now."""
        span = rules["cell.mastered_span"]
        return not self.mastered_by(rules) and any(
            self._mastered_after(skip, rules) for skip in range(1, span + 1)
        )

    @property
    def losing(self) -> bool:
        """Losing ground by the policy in effect (:meth:`losing_by`)."""
        return self.losing_by(policy.current())

    def resting(self, now: int, rules: Policy | None = None) -> bool:
        """No clean merge in its newest :data:`CELL_REST_AFTER` settled runs, the newest of
        them less than :data:`REST_MS` before ``now`` (by ``rules``, the policy in effect when
        none is given)."""
        rules = rules if rules is not None else policy.current()
        after = rules["cell.rest_after"]
        newest = self.outcomes[:after]
        return (
            len(newest) >= after
            and "clean" not in newest
            and bool(self.ended_ms)
            and now < self.ended_ms[0] + rules.rest_ms
        )

    def standing(self, now: int) -> str:
        """``resting``, ``losing`` or ``""``: what the page shows beyond the counts."""
        if self.resting(now):
            return "resting"
        return "losing" if self.losing else ""

    def change(self, rules: Policy | None = None) -> tuple[int, int]:
        """Learning progress for the choice, in either direction: the clean merges among the
        newest ``span`` settled runs minus those among the ``span`` before, and ``span``:
        :data:`PROGRESS_SPAN` (``cell.progress_span`` of ``rules``, the policy in effect when
        none is given), or half the runs while there are fewer than twice that."""
        rules = rules if rules is not None else policy.current()
        span = min(rules["cell.progress_span"], self.settled // 2)
        recent = self.outcomes[:span].count("clean")
        before = self.outcomes[span : 2 * span].count("clean")
        return recent - before, span

    def progress(self) -> dict[str, Any]:
        """The last :data:`PROGRESS_SPAN` settled runs against the ones before, in counts (the
        span of the policy in effect)."""
        span = policy.current()["cell.progress_span"]
        needed = 2 * span
        if self.settled < needed:
            return {"verdict": "too_few", "settled": self.settled, "needed": needed}
        recent = self.outcomes[:span].count("clean")
        before = self.outcomes[span:needed].count("clean")
        verdict = "better" if recent > before else "worse" if recent < before else "same"
        return {
            "verdict": verdict,
            "settled": self.settled,
            "needed": needed,
            "recent": {"clean": recent, "of": span},
            "before": {"clean": before, "of": span},
        }

    def to_json(self, now: int) -> dict[str, Any]:
        counts = {name: self.outcomes.count(name) for name in OUTCOMES}
        return {
            "source": self.source,
            "kind": self.kind,
            "level": self.level,
            "settled": self.settled,
            **counts,
            "nudges": median(list(self.nudges)),
            "mastered": self.mastered,
            #: What "mastered" means when a learned value moved it: ``clean`` of the last ``of``;
            #: ``None`` while it is as shipped (:data:`MASTERED_CLEAN` of :data:`MASTERED_SPAN`).
            "mastered_at": _mastered_at(),
            "progress": self.progress(),
            "last": self.last(),
            "standing": self.standing(now),
        }

    def last(self) -> list[dict[str, Any]]:
        """Its last :data:`LAST_RUNS` settled runs, the newest first: id, outcome, when it ended."""
        return [
            {"id": run, "outcome": ended, "at_ms": at}
            for run, ended, at in zip(
                self.runs[:LAST_RUNS], self.outcomes, self.ended_ms, strict=False
            )
        ]


def _mastered_at() -> dict[str, int] | None:
    rules = policy.current()
    found = {"clean": rules["cell.mastered_clean"], "of": rules["cell.mastered_span"]}
    return None if found == {"clean": MASTERED_CLEAN, "of": MASTERED_SPAN} else found


def cells(runs: list[Run], proposals: dict[str, Proposal]) -> dict[CellKey, Cell]:
    """Every kind of work that has a settled run in this project."""
    ended: dict[CellKey, list[Run]] = {}
    for run in settled(runs):
        proposal = proposals.get(run.proposal)
        if proposal is not None:
            ended.setdefault(cell_of(proposal), []).append(run)
    return {
        key: Cell(
            source=key[0],
            kind=key[1],
            level=key[2],
            outcomes=tuple(outcome(run) for run in found),
            nudges=tuple(nudges_of(run) for run in found),
            runs=tuple(run.id for run in found),
            ended_ms=tuple(run.updated_ms for run in found),
        )
        for key, found in ended.items()
    }


# ------------------------------------------------------------------ sources


def decided(proposals: list[Proposal], source: str) -> list[Proposal]:
    """The proposals of ``source`` nothing more happens to, the newest first."""
    return sorted(
        (p for p in proposals if p.source == source and p.state in DECIDED),
        key=lambda p: p.updated_ms,
        reverse=True,
    )


def sync_rests(store: FolioStore, project: str, proposals: list[Proposal], now: int) -> bool:
    """Begin and end rests as the proposals say. True when something changed.

    A rest ends early with a merge of one of the source's proposals; otherwise
    it runs out by itself. Its row stays until then, so the same three
    proposals never begin a second rest.
    """
    stored = {rest.source: rest for rest in store.rests(project)}
    rules = policy.current()
    after, rest_ms = rules["rest.after"], rules.rest_ms
    changed = False
    for source in OWN_SOURCES:
        row = decided(proposals, source)
        rest = stored.get(source)
        if rest is not None and any(
            p.state == "merged" and p.updated_ms > rest.since_ms for p in row
        ):
            store.clear_rest(project, source)
            rest, changed = None, True
        streak = row[:after]
        if len(streak) < after or any(p.state not in UNWANTED for p in streak):
            continue
        if rest is not None and rest.last == streak[0].id:
            continue
        since = streak[0].updated_ms or now
        store.set_rest(
            Rest(
                project=project,
                source=source,
                since_ms=since,
                until_ms=since + rest_ms,
                declined=sum(1 for p in streak if p.state == "declined"),
                discarded=sum(1 for p in streak if p.state == "discarded"),
                last=streak[0].id,
            )
        )
        changed = True
    return changed


def resting(store: FolioStore, project: str, now: int) -> dict[str, Rest]:
    """The sources of ``project`` that are rested right now."""
    return {rest.source: rest for rest in store.rests(project) if rest.until_ms > now}


def sources(proposals: list[Proposal], rests: dict[str, Rest]) -> list[dict[str, Any]]:
    """Per source: what was proposed, started, declined, discarded and merged, when one of
    its proposals last changed, and its rest."""
    out: list[dict[str, Any]] = []
    for source in sorted({p.source for p in proposals}):
        own = [p for p in proposals if p.source == source]
        rest = rests.get(source)
        out.append(
            {
                "source": source,
                "proposed": len(own),
                "started": sum(1 for p in own if p.run),
                "declined": sum(1 for p in own if p.state == "declined"),
                "discarded": sum(1 for p in own if p.state == "discarded"),
                "merged": sum(1 for p in own if p.state == "merged"),
                # When something last happened to one of its proposals: the time of its row.
                "at_ms": max(p.updated_ms for p in own),
                "rest": None
                if rest is None
                else {
                    "since_ms": rest.since_ms,
                    "until_ms": rest.until_ms,
                    "declined": rest.declined,
                    "discarded": rest.discarded,
                },
            }
        )
    return out


def resting_cells(found: dict[CellKey, Cell], now: int) -> frozenset[CellKey]:
    """The cells that rest right now: Folio starts none of their proposals by itself."""
    return frozenset(key for key, cell in found.items() if cell.resting(now))


def to_json(
    runs: list[Run], proposals: list[Proposal], rests: dict[str, Rest], now: int
) -> dict[str, Any]:
    """One project's record as the page draws it, as it stands at ``now``."""
    found = cells(runs, {p.id: p for p in proposals})
    ordered = sorted(found.values(), key=lambda c: (c.level, c.kind, c.source))
    return {
        "cells": [cell.to_json(now) for cell in ordered],
        "sources": sources(proposals, rests),
    }
