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
* A cell is **mastered** once it has :data:`MASTERED_SPAN` settled runs and
  :data:`MASTERED_CLEAN` of the last :data:`MASTERED_SPAN` merged as built.
* Per **source** of proposals the record counts what was proposed, started,
  declined by the coding agent, discarded by the person and merged, and when
  one of its proposals last changed. A source whose last
  :data:`REST_AFTER` decided proposals were all declined or discarded is
  **rested**: for :data:`REST_MS` Folio starts none of its proposals by itself
  (they still show, and the person can seal them). A later merge of one of its
  proposals ends the rest. The rest is stored (``rests``), with the counts that
  began it, so the page can say since when and why.

The spans and the rest are values of Folio's policy (:mod:`.policy`): the
constants below are what the app ships with, and what is in effect is read from
:func:`.policy.current`, the same as long as nothing was learned and kept.

A run that was stopped or held is not an end: its proposal is offered again,
so it is not counted. The person's own ideas (source ``person``) are counted
but never rested: they always wait for the person anyway.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Any, Final

from . import capability, policy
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
REST_AFTER: Final[int] = int(policy.default("rest.after"))
REST_MS: Final[int] = int(policy.default("rest.days")) * 86_400_000
PROGRESS_SPAN: Final[int] = int(policy.default("cell.progress_span"))
MASTERED_SPAN: Final[int] = int(policy.default("cell.mastered_span"))
MASTERED_CLEAN: Final[int] = int(policy.default("cell.mastered_clean"))
#: How many of a cell's last settled runs the page gets one by one, to name each
#: and open its entry of the history: five, the span "mastered" is read from (more
#: while a longer span is in effect).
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

    @property
    def uncertainty(self) -> float:
        """How far the share of clean merges is from one half; 0 is the least certain."""
        return abs(self.clean / self.settled - 0.5) if self.outcomes else 0.0

    @property
    def mastered(self) -> bool:
        """By the policy in effect (:data:`MASTERED_CLEAN` of :data:`MASTERED_SPAN` as shipped)."""
        return policy.current().mastered(self.outcomes)

    def progress(self) -> dict[str, Any]:
        """The last :data:`PROGRESS_SPAN` settled runs against the ones before, in counts."""
        span = int(policy.current().get("cell.progress_span"))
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

    def to_json(self) -> dict[str, Any]:
        counts = {name: self.outcomes.count(name) for name in OUTCOMES}
        return {
            "source": self.source,
            "kind": self.kind,
            "level": self.level,
            "settled": self.settled,
            **counts,
            "nudges": median(list(self.nudges)),
            "mastered": self.mastered,
            #: What "mastered" means under the policy in effect: ``clean`` of the last ``of``.
            "mastered_at": _mastered_at(),
            "progress": self.progress(),
            "last": self.last(),
        }

    def last(self) -> list[dict[str, Any]]:
        """Its last :data:`LAST_RUNS` settled runs, the newest first: id, outcome, when it ended."""
        named = max(LAST_RUNS, int(policy.current().get("cell.mastered_span")))
        return [
            {"id": run, "outcome": ended, "at_ms": at}
            for run, ended, at in zip(self.runs[:named], self.outcomes, self.ended_ms, strict=False)
        ]


def _mastered_at() -> dict[str, int]:
    rules = policy.current()
    return {
        "clean": int(rules.get("cell.mastered_clean")),
        "of": int(rules.get("cell.mastered_span")),
    }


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
    after, rest_ms = int(rules.get("rest.after")), rules.rest_ms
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


def to_json(runs: list[Run], proposals: list[Proposal], rests: dict[str, Rest]) -> dict[str, Any]:
    """One project's record as the page draws it."""
    found = cells(runs, {p.id: p for p in proposals})
    ordered = sorted(found.values(), key=lambda c: (c.level, c.kind, c.source))
    return {"cells": [cell.to_json() for cell in ordered], "sources": sources(proposals, rests)}
