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

A run that was stopped or held is not an end: its proposal is offered again,
so it is not counted. The person's own ideas (source ``person``) are counted
but never rested: they always wait for the person anyway.

**Bets** (``bets.py``) are counted the same way, per cell of bets: the
``(source, move)`` of the opportunity a case was drafted from
(:func:`bet_cells`). Per cell, in counts: cases shown, taken by the person,
turned down, prototypes taken further, trials kept, removed, and prototypes
that later bets built on (fruitful, even if never taken further). A cell whose
last :data:`BET_REST_AFTER` decided cases since its last kept bet were all
turned down rests for :data:`BET_REST_MS` (:func:`bet_rest`); a bet of the cell
kept after that ends the rest, and a kept bet starts the count again, as a
merge does for a source. The person's reasons for a "no" are kept word for word
with the case (:func:`turned_down`). :func:`taste` is the order a round of
opportunities passes cells on in; a trial removed for want of use earns its bet
no points there.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Final

from . import capability
from .store import FolioStore, Proposal, Rest, Run

if TYPE_CHECKING:
    from .bets import Bet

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
REST_AFTER: Final[int] = 3
REST_MS: Final[int] = 14 * 86_400_000
PROGRESS_SPAN: Final[int] = 4
MASTERED_SPAN: Final[int] = 5
MASTERED_CLEAN: Final[int] = 4
#: How many of a cell's last settled runs the page gets one by one, to name each
#: and open its entry of the history: five, the span "mastered" is read from.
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
        last = self.outcomes[:MASTERED_SPAN]
        return len(last) >= MASTERED_SPAN and last.count("clean") >= MASTERED_CLEAN

    def progress(self) -> dict[str, Any]:
        """The last :data:`PROGRESS_SPAN` settled runs against the ones before, in counts."""
        needed = 2 * PROGRESS_SPAN
        if self.settled < needed:
            return {"verdict": "too_few", "settled": self.settled, "needed": needed}
        recent = self.outcomes[:PROGRESS_SPAN].count("clean")
        before = self.outcomes[PROGRESS_SPAN:needed].count("clean")
        verdict = "better" if recent > before else "worse" if recent < before else "same"
        return {
            "verdict": verdict,
            "settled": self.settled,
            "needed": needed,
            "recent": {"clean": recent, "of": PROGRESS_SPAN},
            "before": {"clean": before, "of": PROGRESS_SPAN},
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
            "progress": self.progress(),
            "last": self.last(),
        }

    def last(self) -> list[dict[str, Any]]:
        """Its last :data:`LAST_RUNS` settled runs, the newest first: id, outcome, when it ended."""
        return [
            {"id": run, "outcome": ended, "at_ms": at}
            for run, ended, at in zip(
                self.runs[:LAST_RUNS], self.outcomes, self.ended_ms, strict=False
            )
        ]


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
    changed = False
    for source in OWN_SOURCES:
        row = decided(proposals, source)
        rest = stored.get(source)
        if rest is not None and any(
            p.state == "merged" and p.updated_ms > rest.since_ms for p in row
        ):
            store.clear_rest(project, source)
            rest, changed = None, True
        streak = row[:REST_AFTER]
        if len(streak) < REST_AFTER or any(p.state not in UNWANTED for p in streak):
            continue
        if rest is not None and rest.last == streak[0].id:
            continue
        since = streak[0].updated_ms or now
        store.set_rest(
            Rest(
                project=project,
                source=source,
                since_ms=since,
                until_ms=since + REST_MS,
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


# ------------------------------------------------------------------ bets (#2361)

#: A cell of bets: the ``(source, move)`` of the opportunity a case was drafted from.
BetCellKey = tuple[str, str]
#: Three cases in a row the person turned down rest a cell, as three unwanted proposals
#: rest a source.
BET_REST_AFTER: Final[int] = REST_AFTER
#: Four weeks: four rounds of discovery (at most one a week) pass nothing on from the cell,
#: so a "no" said three times is not asked again next week, and a changed mind is heard
#: within a month.
BET_REST_MS: Final[int] = 28 * 86_400_000
#: The person's latest "no"s a round of discovery is shown, each with their own words: two
#: rounds' worth of cases (three a round), enough to see a pattern, few enough to read.
TURNED_DOWN_SHOWN: Final[int] = 6
#: A cell without a decided case counts as one case the person took: it stands above a cell
#: whose cases were turned down and below one whose bets were kept.
UNTRIED_POINTS: Final[int] = 1
#: Below this many decided cases the page and the API say a cell has too few to say.
BET_TOO_FEW: Final[int] = 3
#: The stages of a bet whose trial was removed for want of use (``restoring``: the person
#: takes the removal back, still a trial that was not used).
REMOVED_STAGES: Final[tuple[str, ...]] = ("removed", "restoring")


def _decision(bet: Bet, *steps: str) -> dict[str, Any] | None:
    """The person's first decision on ``bet`` that is one of ``steps``."""
    for entry in bet.data.get("decisions") or []:
        if isinstance(entry, dict) and entry.get("step") in steps:
            return entry
    return None


def case_decision(bet: Bet) -> tuple[str, int] | None:
    """How the person decided ``bet``'s case: ``("taken", at_ms)`` after their go,
    ``("turned_down", at_ms)`` after their no; ``None`` while it waits."""
    entry = _decision(bet, "prototype", "drop")
    if entry is None:
        return None
    outcome = "taken" if entry.get("step") == "prototype" else "turned_down"
    return outcome, int(entry.get("at_ms") or 0)


def taken_further(bet: Bet) -> bool:
    """The person took ``bet``'s prototype further, to a trial."""
    return _decision(bet, "trial") is not None


@dataclass(frozen=True, slots=True)
class BetCell:
    """What the person made of the cases one cell of bets brought, in counts."""

    source: str
    move: str
    #: Cases drafted from its candidates and shown to the person.
    shown: int = 0
    taken: int = 0
    turned_down: int = 0
    #: Prototypes the person took further, to a trial.
    further: int = 0
    kept: int = 0
    removed: int = 0
    #: Its prototypes never taken further that a later bet the person took built on.
    fruitful: int = 0
    #: Every case the person decided, the newest first: ``(bet id, outcome, at_ms)`` with
    #: ``taken`` or ``turned_down``.
    decided_cases: tuple[tuple[str, str, int], ...] = ()
    #: When each of its kept bets ended, the newest first.
    kept_ms: tuple[int, ...] = ()
    #: The points its removed trials had earned before their end (their go and their
    #: further), which their removal takes back.
    withdrawn: int = 0

    @property
    def decided(self) -> int:
        return self.taken + self.turned_down

    @property
    def points(self) -> int:
        """One each for the person's go at a case, a prototype taken further (or built on
        later) and a kept trial. A trial removed for want of use earns its bet nothing: the
        goal is bets the person takes and that survive their trial, so its go and its
        further are taken back (:attr:`withdrawn`)."""
        return self.taken + self.further + self.fruitful + self.kept - self.withdrawn


def stepping_stones(every: Iterable[Bet]) -> dict[str, list[str]]:
    """Per bet the person took, the earlier bets of its project it names as built on
    (``case["builds_on"]``), in its order. Only earlier bets count."""
    held = {bet.id: bet for bet in every}
    out: dict[str, list[str]] = {}
    for later in held.values():
        decided = case_decision(later)
        if decided is None or decided[0] != "taken":
            continue
        named = [str(key) for key in later.case.get("builds_on") or []]
        stones = [
            key
            for key in dict.fromkeys(named)
            if key in held
            and held[key].project == later.project
            and held[key].created_ms < later.created_ms
        ]
        if stones:
            out[later.id] = stones
    return out


def bet_cells(every: Iterable[Bet], cell_of: Mapping[str, BetCellKey]) -> dict[BetCellKey, BetCell]:
    """Every cell of bets a case was drafted from. ``cell_of`` maps an opportunity's id to
    its ``(source, move)``; a case a person wrote came from no cell and counts in none."""
    held = list(every)
    fruitful = _fruitful(held)
    grouped: dict[BetCellKey, list[Bet]] = {}
    for bet in held:
        key = cell_of.get(bet.opportunity) if bet.opportunity else None
        if key is not None:
            grouped.setdefault(key, []).append(bet)
    return {key: _bet_cell(key, own, fruitful) for key, own in grouped.items()}


def _fruitful(held: list[Bet]) -> set[str]:
    """The bets a later bet the person took built on, that were taken and not taken
    further: a prototype stopped that still led somewhere."""
    by_id = {bet.id: bet for bet in held}
    built_on = {key for stones in stepping_stones(held).values() for key in stones}
    return {
        key
        for key in built_on
        if (first := case_decision(by_id[key])) is not None
        and first[0] == "taken"
        and not taken_further(by_id[key])
    }


def _withdrawn(gone: Iterable[Bet]) -> int:
    """The points the trials in ``gone`` had earned before their removal: the person's go
    at the case and their go before the trial, each one."""
    return sum(
        int((case_decision(bet) or ("", 0))[0] == "taken") + int(taken_further(bet)) for bet in gone
    )


def _bet_cell(key: BetCellKey, own: list[Bet], fruitful: set[str]) -> BetCell:
    """The counts of one cell from its own bets."""
    decided: list[tuple[str, str, int]] = sorted(
        ((bet.id, found[0], found[1]) for bet in own if (found := case_decision(bet)) is not None),
        key=lambda entry: (entry[2], entry[0]),
        reverse=True,
    )
    gone = [bet for bet in own if bet.stage in REMOVED_STAGES]
    return BetCell(
        source=key[0],
        move=key[1],
        shown=len(own),
        taken=sum(1 for _id, outcome, _at in decided if outcome == "taken"),
        turned_down=sum(1 for _id, outcome, _at in decided if outcome == "turned_down"),
        further=sum(1 for bet in own if taken_further(bet)),
        kept=sum(1 for bet in own if bet.stage == "kept"),
        removed=len(gone),
        fruitful=sum(1 for bet in own if bet.id in fruitful),
        decided_cases=tuple(decided),
        kept_ms=tuple(sorted((bet.ended_ms for bet in own if bet.stage == "kept"), reverse=True)),
        withdrawn=_withdrawn(gone),
    )


def bet_rest(cell: BetCell, now: int) -> dict[str, Any] | None:
    """The rest of ``cell`` right now, ``None`` when it does not rest.

    It rests when its last :data:`BET_REST_AFTER` decided cases were all turned down, from
    the last of those "no"s for :data:`BET_REST_MS`. A kept bet of the cell is the newest
    word on it, as a merged proposal is for a source (:func:`sync_rests`): only cases
    decided after the newest kept bet count, so a bet kept after the "no"s ends the rest
    at once, the count starts again from it, and a bet kept before them stops nothing.
    Counted from the bets each time, so the same three cases never begin a second rest."""
    newest_kept = cell.kept_ms[0] if cell.kept_ms else None
    since_kept = [
        entry for entry in cell.decided_cases if newest_kept is None or entry[2] > newest_kept
    ]
    streak = since_kept[:BET_REST_AFTER]
    if len(streak) < BET_REST_AFTER or any(outcome != "turned_down" for _, outcome, _ in streak):
        return None
    since = streak[0][2]
    until = since + BET_REST_MS
    if now >= until:
        return None
    return {
        "since_ms": since,
        "until_ms": until,
        "turned_down": len(streak),
        "cases": [key for key, _outcome, _at in streak],
    }


def taste(cell: BetCell | None) -> Fraction:
    """How far the person's decisions favour a cell, for the order a round of discovery
    passes cells on in: its points (:attr:`BetCell.points`) per decided case, with one
    untried case worth :data:`UNTRIED_POINTS` counted in. A cell with few decided cases
    thus stands above one whose cases were turned down and below one whose bets were kept.
    A ratio of counts, exact; the page shows the counts, never this."""
    if cell is None:
        return Fraction(UNTRIED_POINTS)
    return Fraction(cell.points + UNTRIED_POINTS, cell.decided + 1)


def turned_down(every: Iterable[Bet], limit: int = TURNED_DOWN_SHOWN) -> list[dict[str, Any]]:
    """The cases the person said no to, at the case or at the prototype, the newest "no"
    first, at most ``limit``: each with the person's reason word for word ("" when they
    gave none)."""
    found: list[dict[str, Any]] = []
    for bet in every:
        entry = _decision(bet, "drop", "shelve")
        if entry is None:
            continue
        found.append(
            {
                "id": bet.id,
                "title": bet.title,
                "problem": str(bet.case.get("problem") or ""),
                "opportunity": bet.opportunity,
                "step": str(entry.get("step") or ""),
                "reason": str(entry.get("reason") or ""),
                "at_ms": int(entry.get("at_ms") or 0),
            }
        )
    found.sort(key=lambda row: (row["at_ms"], row["id"]), reverse=True)
    return found[: max(0, limit)]


def bets_json(every: list[Bet], cell_of: Mapping[str, BetCellKey], now: int) -> dict[str, Any]:
    """One project's record of bets as the page draws it: per cell the counts, whether
    they are too few to say, and its rest with since when, until when and why (the cases
    turned down, each with the person's words); the person's latest "no"s; and per kept
    bet the earlier bets it built on."""
    titles = {bet.id: bet for bet in every}
    stones = stepping_stones(every)
    rows: list[dict[str, Any]] = []
    found = bet_cells(every, cell_of)
    for cell in (found[key] for key in sorted(found)):
        rest = bet_rest(cell, now)
        if rest is not None:
            rest = {
                **rest,
                "cases": [
                    {
                        "id": case,
                        "title": titles[case].title,
                        "reason": str((_decision(titles[case], "drop") or {}).get("reason") or ""),
                    }
                    for case in rest["cases"]
                ],
            }
        rows.append(
            {
                "source": cell.source,
                "move": cell.move,
                "shown": cell.shown,
                "taken": cell.taken,
                "turned_down": cell.turned_down,
                "further": cell.further,
                "kept": cell.kept,
                "removed": cell.removed,
                "fruitful": cell.fruitful,
                "decided": cell.decided,
                "too_few": cell.decided < BET_TOO_FEW,
                "needed": BET_TOO_FEW,
                "at_ms": max(
                    [at for _id, _outcome, at in cell.decided_cases] + list(cell.kept_ms),
                    default=0,
                ),
                "rest": rest,
            }
        )
    return {
        "cells": rows,
        "turned_down": turned_down(every),
        "built_on": [
            {"bet": key, "on": named}
            for key, named in stones.items()
            if titles[key].stage == "kept"
        ],
    }
