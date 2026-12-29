"""A world for the person's taste in bets (#2361): a planted preference per cell of bets.

A cell of bets is one source with one move (``record.bet_cells``). The world plants
how the person answers the cases each cell brings:

* ``liked``: the preference. The person takes the case, takes its prototype further and
  uses its trial, each nine times in ten.
* ``noise``: no preference at all. Every one of those answers is a coin flip.
* ``disliked``: the person says no nine times in ten.

One round is one week of discovery. The world's model writes one candidate in every
cell, each in words no other candidate used, in an order it shuffles every round
(seeded): where a cell's candidate stands in the answer says nothing about the cell, so
only the person's decisions can lift the liked cell. Folio's own round
(``Opportunities.round``) filters, chooses and ranks them; its drafting
(``Opportunities.cases``) turns the chosen into cases, the world's model writing each
case from its candidate. The planted person then decides every waiting case, oldest
first. A case the person takes goes through its prototype, trial and end with Folio's
own ``bets.py`` (``go_prototype``, ``go_trial``, ``shelve``, ``note_use``, ``review``),
the world playing the runs those queue; a "no" keeps the person's reason word for word.

As in :mod:`.driver`, nothing asks a model, reaches the network, starts a process or
reads the real clock (:func:`.clock.sealed`), and every cell's answers come from a
stream seeded by the world's seed and the cell ("common random numbers"): the k-th case
of a cell meets the same answers whatever rule chose it.

The claims (:func:`learned`, :func:`noise_not_learned`, :func:`lot_share`,
:func:`rests_hold`, :func:`reasons_kept`) read the trace only: which cells held which
chosen slot, which slot was drawn by lot, which cells a round said rest, the person's
decisions in order with their times, and the reasons as given, as kept and as later
rounds were shown them. Which cells should rest is worked out from the person's own
decisions (:func:`should_rest`), never asked of the code under test.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

from .clock import SimClock, SimIds, sealed
from .workshop import Inline

#: The cells of the world, each a ``(source, move)`` the round accepts without a map:
#: ``need`` cites the person's thread, ``outside`` the round's reading, ``transfer`` a field.
LIKED: Final[tuple[str, str]] = ("need", "automate")
NOISE: Final[tuple[str, str]] = ("transfer", "combine")
DISLIKED: Final[tuple[tuple[str, str], ...]] = (
    ("outside", "serve"),
    ("need", "remove"),
    ("transfer", "transfer"),
    ("outside", "combine"),
)
#: The chance of each "yes": take the case, take the prototype further, use the trial.
NATURES: Final[dict[str, float]] = {"liked": 0.9, "noise": 0.5, "disliked": 0.1}
#: Rounds a world runs: about a year of weekly discovery.
ROUNDS: Final[int] = 50
#: One round of discovery a week (``opportunities.ROUND_EVERY_MS``).
WEEK_MS: Final[int] = 7 * 86_400_000
DAY_MS: Final[int] = 86_400_000

#: The person's preference is learned within this many of their decisions on cases:
#: eight rounds of three cases. From then on the slot the record chooses first goes to
#: the liked cell in at least :data:`LEARNED_SHARE` of the rounds it could choose it in
#: (:meth:`TasteTrace.judged`: the lot did not draw it and it does not rest).
LEARN_WITHIN: Final[int] = 24
#: Most rounds: a run of the person's "no"s on the liked cell (one in ten each) may cost
#: it the first slot now and then, never for long. Over seeds 1 to 8 it held every judged
#: round (33 to 42 of them); a ranking that ignores the person's decisions holds 17 of 35
#: and 15 of 35 on seeds 1 and 2. The bar leaves room for an unlucky seed.
LEARNED_SHARE: Final[float] = 0.85
#: The coin flip holds the slot the record chooses first in at most one round in ten
#: from then on: a lucky streak may lift it for a round, never to a standing preference.
#: Over seeds 1 to 8 it held none.
NOISE_SHARE: Final[float] = 0.1
#: "One slot in three for a cell drawn by lot", over every chosen slot of the world.
LOT_SHARE: Final[float] = 1 / 3
LOT_TOLERANCE: Final[float] = 0.02
#: The issue's rule, written down here and not read from the code: three cases in a row
#: turned down rest a cell, for four weeks from the third "no"; a bet of the cell kept
#: later ends the rest, and only cases decided after the newest kept bet count.
REST_AFTER: Final[int] = 3
REST_MS: Final[int] = 28 * 86_400_000

_SYLLABLES: Final[tuple[str, ...]] = (
    "ka", "lo", "mi", "ne", "pu", "ra", "si", "to", "vu", "ze", "bo", "da", "fe", "gi", "hu",
    "jo", "ky", "lu", "mo", "ni",
)  # fmt: skip


def nature(cell: tuple[str, str]) -> str:
    if cell == LIKED:
        return "liked"
    if cell == NOISE:
        return "noise"
    return "disliked"


CELLS: Final[tuple[tuple[str, str], ...]] = (LIKED, NOISE, *DISLIKED)


@dataclass(frozen=True)
class Slot:
    """One chosen candidate of a round."""

    round: int
    rank: int
    cell: tuple[str, str]
    drawn: bool


@dataclass(frozen=True)
class Decision:
    """The person's decision on one case: ``taken`` or ``turned_down``, at ``at_ms``."""

    index: int
    round: int
    cell: tuple[str, str]
    outcome: str
    at_ms: int = 0


@dataclass
class TasteTrace:
    seed: int
    slots: list[Slot] = field(default_factory=list)
    decisions: list[Decision] = field(default_factory=list)
    #: Per round, the number of the person's decisions made before it.
    decided_before: list[int] = field(default_factory=list)
    #: Per round, the cells the round said rest: its candidates of them stayed ``passed``
    #: with ``reason.code`` ``cell_rests``.
    resting: list[frozenset[tuple[str, str]]] = field(default_factory=list)
    #: Per round, when it ran (the time it read the person's decisions at).
    round_at: list[int] = field(default_factory=list)
    #: Per cell, when each of its bets ended kept.
    kept_at: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    #: The reasons the person gave, as given, and as the bets kept them.
    reasons_given: list[str] = field(default_factory=list)
    reasons_kept: list[str] = field(default_factory=list)
    #: The round in which each reason was given.
    reasons_round: list[int] = field(default_factory=list)
    #: What each round of the model was shown of the person's "no"s.
    shown_turned_down: list[list[dict[str, Any]]] = field(default_factory=list)

    def first_by_record(self, round_: int) -> Slot | None:
        """The slot the record (not the lot) chose first in a round."""
        own = sorted(
            (s for s in self.slots if s.round == round_ and not s.drawn), key=lambda s: s.rank
        )
        return own[0] if own else None

    def rounds_after(self, decisions: int) -> list[int]:
        return [r for r, before in enumerate(self.decided_before) if before >= decisions]

    def judged(self, decisions: int) -> list[int]:
        """The rounds after ``decisions`` in which the record could choose the liked cell:
        the lot did not draw it and the person's decisions do not rest it
        (:func:`should_rest`). Where the lot holds the liked cell, the record's first slot
        goes to the next cell it favours, which says nothing about what it learned."""
        return [
            r
            for r in self.rounds_after(decisions)
            if not any(s.round == r and s.drawn and s.cell == LIKED for s in self.slots)
            and LIKED not in should_rest(self, r)
        ]


def _say(key: str, **fields: Any) -> str:
    return key + "".join(f" {name}={value}" for name, value in sorted(fields.items()))


class TasteWorld:
    """One world: Folio's round, drafting and bets against a planted person."""

    def __init__(self, seed: int, rounds: int = ROUNDS) -> None:
        self.seed = seed
        self.rounds = rounds
        self.clock = SimClock()
        self.ids = SimIds()
        self.trace = TasteTrace(seed)
        self.words = random.Random(f"taste-words:{seed}")  # noqa: S311 - a seeded world
        self.order = random.Random(f"taste-order:{seed}")  # noqa: S311 - a seeded world
        self.person = {
            cell: random.Random(f"taste-person:{seed}:{cell[0]}:{cell[1]}")  # noqa: S311 - a seeded world
            for cell in CELLS
        }
        self.round_no = 0
        self.case_no = 0
        self.key = f"taste-{seed}"

    # ------------------------------------------------------------ the model

    def _job(self) -> str:
        """Three made-up words no other candidate has: every candidate is new to the map,
        to every earlier candidate and to every case the person turned down."""
        self.case_no += 1
        words = [
            "".join(self.words.choice(_SYLLABLES) for _ in range(3)) + f"{self.case_no}x{i}"
            for i in range(3)
        ]
        return " ".join(words)

    async def ask(self, instruction: str, data: Any, max_tokens: int = 0) -> dict[str, Any]:
        from dodaios.folio import bets
        from dodaios.folio import opportunities as opp

        if instruction == opp.PROPOSE:
            self.trace.shown_turned_down.append(list(data.get("turned_down") or []))
            out = []
            cells = list(CELLS)
            self.order.shuffle(cells)
            for source, move in cells:
                job = self._job()
                entry: dict[str, Any] = {
                    "source": source,
                    "move": move,
                    "job": job,
                    "text": job + ".",
                }
                if source == "need":
                    entry["refs"] = ["thread:1"]
                elif source == "outside":
                    entry["refs"] = ["source:1"]
                else:
                    entry["field"] = "aviation"
                out.append(entry)
            return {"candidates": out}
        if instruction == bets.DRAFT:
            title = str(data["candidate"].get("title") or "a capability")
            return {
                "title": title,
                "problem": f"Nobody can {title} today.",
                "audience": "The person.",
                "why_now": "They asked this week.",
                "proof": "One use.",
                "ends": "Nobody uses it in its trial.",
                "cost": "Nothing to run.",
                "services": [],
                "surface": "One menu entry.",
                "replaces": "Moves into the existing menu.",
                "new_place": False,
                "switch": f"trial_{self.case_no}",
                "measure": {"kind": "uses", "at_least": 1, "days": 7},
            }
        raise AssertionError(f"the taste world has no answer for {instruction[:60]!r}")

    async def read(self, subject: str) -> list[dict[str, Any]]:
        return [{"url": "https://example.org/reading", "title": subject, "text": "A reading."}]

    # ------------------------------------------------------------ the run

    def run(self) -> TasteTrace:
        loop = asyncio.new_event_loop()
        inline = Inline()
        loop.set_default_executor(inline)
        try:
            with sealed(self.clock, self.ids) as seal:
                loop.run_until_complete(self._run())
        finally:
            inline.shutdown()
            loop.close()
        seal.check()
        return self.trace

    async def _run(self) -> None:
        from dodaios.folio import bets
        from dodaios.folio import opportunities as opp
        from dodaios.folio.context import Deps
        from dodaios.folio.store import FolioStore, Project

        def absent(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("the taste world has no coding run of this kind")

        self.store = FolioStore(Path(":memory:"))
        deps = Deps(
            store=self.store,
            config=lambda: SimpleNamespace(ui=SimpleNamespace(language="en")),
            thread=None,
            host=lambda: None,
            seat=absent,
            brief=absent,
            assess=absent,
            review=absent,
        )
        engine = opp.Opportunities(deps, read=self.read, noticed=list)
        engine.ask = self.ask  # type: ignore[method-assign]
        self.project = Project(key=self.key, folder="/world/taste", name="taste")
        lines: dict[str, list[str]] = {"principles": [], "limits": [], "not": []}
        for number in range(self.rounds):
            self.round_no = number
            self.trace.decided_before.append(len(self.trace.decisions))
            work = await engine.round(self.project, ["the person's own thread"], lines)
            self.trace.round_at.append(work.at_ms)
            self.trace.resting.append(
                frozenset(
                    (row.source, row.move)
                    for row in work.rows
                    if row.state == "passed" and row.reason.get("code") == "cell_rests"
                )
            )
            for row in work.rows:
                if row.state == "chosen":
                    self.trace.slots.append(
                        Slot(
                            number, row.rank, (row.source, row.move), bool(row.detail.get("drawn"))
                        )
                    )
            await engine.cases(
                self.project, [row for row in work.rows if row.state == "chosen"], lines
            )
            for bet in sorted(
                bets.bets(self.store, self.key, stages=("case",)), key=lambda b: b.created_ms
            ):
                await self._decide(bet, number)
            self.clock.advance(WEEK_MS)

    def _cell_of(self, bet: Any) -> tuple[str, str]:
        from dodaios.folio import opportunities as opp

        source, move, _job = opp.linked(self.store, self.key, [bet.opportunity])[bet.opportunity]
        return (source, move)

    def _yes(self, cell: tuple[str, str]) -> bool:
        return self.person[cell].random() < NATURES[nature(cell)]

    def _reason(self, cell: tuple[str, str]) -> str:
        words = self._job()
        # Spaces and a line break, as people type them: kept word for word.
        return f"  Not now: {words}.\n(cell {cell[0]}/{cell[1]})  "

    def _end_work(self, bet_id: str, step: str, state: str, **data: Any) -> None:
        from dodaios.folio import bets

        held = (bets.get(self.store, bet_id) or SimpleNamespace(data={})).data[step]
        proposal = self.store.proposal(str(held["proposal"]))
        assert proposal is not None
        run = self.store.open_run(proposal, 1)
        self.store.save_run(
            run, state=state, stage="review" if state == "review" else "done", **data
        )
        self.store.update_proposal(proposal.id, state=state, run=run.id)

    async def _decide(self, bet: Any, round_: int) -> None:
        """The planted person decides one case and, when they take it, everything after."""
        from dodaios.folio import bets

        cell = self._cell_of(bet)
        take, further, use = self._yes(cell), self._yes(cell), self._yes(cell)
        index = len(self.trace.decisions)
        at = self.clock()
        if not take:
            reason = self._reason(cell)
            self.trace.reasons_given.append(reason)
            self.trace.reasons_round.append(round_)
            ended = bets.drop(self.store, bet.id, reason=reason, stamp=at)
            self.trace.reasons_kept.append(str(ended.result.get("reason")))
            self.trace.decisions.append(Decision(index, round_, cell, "turned_down", at))
            return
        self.trace.decisions.append(Decision(index, round_, cell, "taken", at))
        bets.go_prototype(self.store, bet.id, say=_say, in_force=None, stamp=at)
        self._end_work(bet.id, "prototype", "review", branch=f"proto/{bet.id}", summary="It works.")
        self.clock.advance(DAY_MS)
        if not further:
            reason = self._reason(cell)
            self.trace.reasons_given.append(reason)
            self.trace.reasons_round.append(round_)
            ended, _waiting = bets.shelve(self.store, bet.id, reason=reason)
            self.trace.reasons_kept.append(str(ended.result.get("reason")))
            return
        bets.go_trial(self.store, bet.id, say=_say)
        self._end_work(bet.id, "trial", "merged", base="main")
        bets.review(self.store, self.project, say=_say)
        if use:
            bets.note_use(self.store, bet.id)
            kept_at = self.clock()
            bets.review(self.store, self.project, say=_say, stamp=kept_at)
            self.trace.kept_at.setdefault(cell, []).append(kept_at)
        else:
            self.clock.advance(8 * DAY_MS)
            bets.review(self.store, self.project, say=_say)
            self._end_work(bet.id, "removal", "merged")
            bets.review(self.store, self.project, say=_say)
        ended_bet = bets.get(self.store, bet.id)
        assert ended_bet is not None and ended_bet.stage in ("kept", "removed"), (
            f"the world left a bet in {ended_bet.stage if ended_bet else '?'}"
        )


@lru_cache(maxsize=16)
def run(seed: int, rounds: int = ROUNDS) -> TasteTrace:
    """One world per seed, cached per process as :func:`.worlds.run` is: the claims only
    read its trace."""
    return TasteWorld(seed, rounds).run()


# ------------------------------------------------------------------ claims


def learned(trace: TasteTrace) -> list[str]:
    """From the :data:`LEARN_WITHIN`-th decision on, the slot the record chooses first goes
    to the liked cell in at least :data:`LEARNED_SHARE` of the rounds the record could
    choose it in (:meth:`TasteTrace.judged`)."""
    rounds = trace.judged(LEARN_WITHIN)
    if not rounds:
        return [f"seed {trace.seed}: fewer than {LEARN_WITHIN} decisions in the whole world"]
    held = sum(1 for r in rounds if (first := trace.first_by_record(r)) and first.cell == LIKED)
    if held < LEARNED_SHARE * len(rounds):
        return [
            f"seed {trace.seed}: the liked cell held the first slot in {held} of {len(rounds)} "
            f"rounds after {LEARN_WITHIN} decisions (needs {LEARNED_SHARE:.0%})"
        ]
    return []


def noise_not_learned(trace: TasteTrace) -> list[str]:
    """From the :data:`LEARN_WITHIN`-th decision on, the coin flip holds the slot the record
    chooses first in at most :data:`NOISE_SHARE` of the rounds the record could choose the
    liked cell in (:meth:`TasteTrace.judged`): where the lot holds the liked cell, the coin
    flip is rightly the record's next best."""
    rounds = trace.judged(LEARN_WITHIN)
    held = sum(1 for r in rounds if (first := trace.first_by_record(r)) and first.cell == NOISE)
    if rounds and held > NOISE_SHARE * len(rounds):
        return [
            f"seed {trace.seed}: the coin flip held the first slot in {held} of {len(rounds)} "
            f"rounds after {LEARN_WITHIN} decisions (at most {NOISE_SHARE:.0%})"
        ]
    return []


def lot_share(trace: TasteTrace) -> list[str]:
    """One chosen slot in three went to a cell drawn by lot."""
    if not trace.slots:
        return [f"seed {trace.seed}: no slot was chosen"]
    drawn = sum(1 for s in trace.slots if s.drawn)
    share = drawn / len(trace.slots)
    if abs(share - LOT_SHARE) > LOT_TOLERANCE:
        return [f"seed {trace.seed}: {drawn} of {len(trace.slots)} slots were drawn by lot"]
    return []


def should_rest(trace: TasteTrace, round_: int) -> frozenset[tuple[str, str]]:
    """The cells that rest when ``round_`` runs, by the issue's rule (:data:`REST_AFTER`,
    :data:`REST_MS`) over the person's own decisions and kept bets, as the world made them."""
    at = trace.round_at[round_]
    out: set[tuple[str, str]] = set()
    for cell in CELLS:
        kept = [k for k in trace.kept_at.get(cell, []) if k < at]
        newest_kept = max(kept, default=-1)
        counted = [d for d in trace.decisions if d.cell == cell and newest_kept < d.at_ms < at]
        streak = counted[-REST_AFTER:]
        if len(streak) == REST_AFTER and all(d.outcome == "turned_down" for d in streak):
            if at < streak[-1].at_ms + REST_MS:
                out.add(cell)
    return frozenset(out)


def rests_hold(trace: TasteTrace) -> list[str]:
    """In every round the cells the round says rest are the ones the person's decisions
    rest (:func:`should_rest`), and no slot goes to one of them, neither by the record nor
    by lot. Some cell rests in some round, else the claim is vacuous."""
    should = [should_rest(trace, r) for r in range(len(trace.round_at))]
    if not any(should):
        return [f"seed {trace.seed}: no cell ever rested; the claim would be vacuous"]
    broken = []
    for r, (said, due) in enumerate(zip(trace.resting, should, strict=True)):
        if said != due:
            broken.append(
                f"seed {trace.seed}: round {r} said {sorted(said)} rest, the person's "
                f"decisions rest {sorted(due)}"
            )
    for slot in trace.slots:
        if slot.cell in should[slot.round]:
            how = "drawn by lot" if slot.drawn else f"rank {slot.rank}"
            broken.append(
                f"seed {trace.seed}: round {slot.round} chose resting cell {slot.cell} ({how})"
            )
    return broken


def reasons_kept(trace: TasteTrace) -> list[str]:
    """Every reason the person gave for a "no" is kept word for word, and every later round
    shows the model the person's "no"s with those very words."""
    if not trace.reasons_given:
        return [f"seed {trace.seed}: the person never said no; the claim would be vacuous"]
    broken = []
    if trace.reasons_given != trace.reasons_kept:
        changed = sum(
            1
            for given, kept in zip(trace.reasons_given, trace.reasons_kept, strict=False)
            if given != kept
        )
        given = len(trace.reasons_given)
        broken.append(f"seed {trace.seed}: {changed} of {given} reasons were not kept as given")
    for round_, shown in enumerate(trace.shown_turned_down):
        earlier = [
            r for r, at in zip(trace.reasons_given, trace.reasons_round, strict=True) if at < round_
        ]
        words = [str(case.get("reason") or "") for case in shown]
        if earlier and earlier[-1] not in words:
            broken.append(f"seed {trace.seed}: round {round_} was not shown the latest no as said")
        if any(said not in earlier for said in words):
            broken.append(
                f"seed {trace.seed}: round {round_} was shown a reason the person never gave"
            )
    return broken
