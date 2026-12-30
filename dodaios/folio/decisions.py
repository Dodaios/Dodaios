"""The decision log: every run Folio chose by itself, with what it could have chosen.

Each time Folio starts a run of its own choice (:mod:`.choice`), it writes down
what it could have started and everything the rule read at that moment, so that
another choice rule can later be judged on the same decisions without paying
for a single new run (:func:`replay`). Once the run has ended, its outcome is
attached (:meth:`DecisionLog.settle`), whatever has become of its project since
the choice: switched off, gone, quiet or blocked, the run ends all the same.
What the person sealed is not Folio's choice and is never written down.

One row of the table ``decisions`` holds what :func:`.choice.choose` was given
and what it gave back:

* the moment of the choice (``now``: the waits, a due skill, a cell's rest),
  the project of the chosen proposal, the chosen proposal and the run it
  started;
* the reason (a key under ``folio.choice`` and its fields, as the run's first
  journal line says it: ``lot``, ``goal_level`` ..., the standing that won) and
  whether the run was drawn by lot (it is marked ``explored``);
* every proposal the rule could have chosen, in the order it was given them:
  the proposal's id, project, the project's place in the order, its kind of
  work (source, kind, level), its size and when it was proposed; and the
  record of that kind of work at the moment, as counts: how many of its settled
  runs ended each way (:data:`.record.OUTCOMES`), how the newest
  :data:`WINDOW` of them ended in order, the newest first, and when the newest
  ended. That is all the rule reads of a record: the counts give the runs, the
  clean merges and whether every run was declined; the window gives the two
  spans the progress compares, mastered, losing ground and the rest;
* the open goals of those projects (what :func:`.choice.counts_toward` reads):
  kind, subject, state, metric, target, span and unit;
* the seed the lot was drawn with: the number of runs Folio had opened before
  this one, so a lot seeded with it draws the same again (:attr:`Decision.seed`);
* once the run ended: how (one of :data:`.record.OUTCOMES`), or ``stopped``
  when it was stopped or held, which is not an end: its proposal is offered
  again and a later decision may start it.

There is no text in it: no title, prompt, note, lesson or journal line, only
ids, kinds of work, counts and times that ``folio.db`` already holds. The table
keeps the newest :data:`KEEP` decisions per project and drops the oldest.

The table lives in ``folio.db`` and belongs to this module (the store only
lends its connection); it is created the first time the log is used, so a
``folio.db`` from before the log gains it then and loses nothing.

**Replay.** :func:`replay` gives a choice rule (:data:`Rule`) every stored
decision and counts how often the rule picks what was picked, and how the runs
it would have picked ended where that is known: the runs of the decisions it
agrees with, whose outcome is attached. The decisions drawn by lot are counted
apart. Only there was the run picked without any rule, every admissible
proposal equally likely, so only there can the runs a rule agrees with show
without bias how that rule's runs would end; on Folio's own decisions a rule
that resembles Folio's is favoured by what was tried. Even there a rule agrees
with a draw among ``k`` proposals only one time in ``k``, so a decision with
few alternatives would weigh more than its share: each run of the lot's part
counts ``k`` times (:func:`weight`), and its counts then stand for every
decision of the lot, as if the rule had chosen all of them.

That holds only while the rule's pick does not depend on the draw. Folio's own
rule draws its lot with :attr:`Decision.seed`, so it, or any rule with a lot
seeded the same, draws the logged lot again and agrees with every draw, each
agreement still counted ``k`` times. So a replay judges the choice a rule makes
without a lot: ``agree`` and the outcomes are counted on the decision with its
seed withheld (``seed`` is ``None``, which draws no lot). Whether the rule,
given the seed too, picks what was picked is counted apart (``same``). A rule
reads the seed only through :attr:`Decision.seed`. :func:`current` is Folio's
own rule as :mod:`.choice` holds it today: given the seed it reproduces every
stored decision it made, the lot's too; without it, every one not drawn by lot.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any, Final

from . import record
from .choice import Candidate, Choice, choose
from .record import Cell
from .store import FolioStore, Goal, Project, Proposal, Run, _loads

#: Decisions kept per project; the oldest go: at the cap of four self-started runs a day,
#: about four months of them.
KEEP: Final[int] = 500
#: With fewer runs of known end than this, a replay says it has too few to go by: one
#: more run would move a share by a tenth or more.
KNOWN_FROM: Final[int] = 10
#: How many of a kind of work's newest settled runs are kept in their order: as many as
#: the rule reads in order. Mastered just before one of the last 5 reads the newest 10,
#: the progress compares the newest 4 with the 4 before, a rest reads the newest 6.
WINDOW: Final[int] = max(2 * record.MASTERED_SPAN, 2 * record.PROGRESS_SPAN, record.CELL_REST_AFTER)
#: How a run that was stopped or held is written down: not an end, and not an outcome.
STOPPED: Final[str] = "stopped"
#: One letter per settled run in the stored window of a kind of work.
_LETTERS: Final[dict[str, str]] = {
    "clean": "c",
    "corrected": "x",
    "closed": "r",
    "failed": "f",
    "declined": "d",
}
_OUTCOME_OF: Final[dict[str, str]] = {letter: name for name, letter in _LETTERS.items()}

_SCHEMA: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS decisions (
        n        INTEGER PRIMARY KEY AUTOINCREMENT,
        project  TEXT NOT NULL,
        at_ms    INTEGER NOT NULL,
        run      TEXT NOT NULL,
        proposal TEXT NOT NULL,
        reason   TEXT NOT NULL,
        fields   TEXT NOT NULL DEFAULT '{}',
        lot      INTEGER NOT NULL DEFAULT 0,
        seed     INTEGER,
        offered  TEXT NOT NULL DEFAULT '[]',
        goals    TEXT NOT NULL DEFAULT '[]',
        outcome  TEXT NOT NULL DEFAULT '',
        ended_ms INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS decisions_project ON decisions(project, n)",
    # The decisions whose run has not ended yet: every pass reads them, whatever the project.
    "CREATE INDEX IF NOT EXISTS decisions_waiting ON decisions(run) WHERE outcome = ''",
)
_COLS: Final[str] = (
    "n, project, at_ms, run, proposal, reason, fields, lot, seed, offered, goals, outcome, ended_ms"
)


def ending(run: Run) -> str:
    """How a decision's run ended: one of :data:`.record.OUTCOMES`, :data:`STOPPED`, or
    ``""`` while it has not ended."""
    if run.state in record.SETTLED:
        return record.outcome(run)
    return STOPPED if run.state == STOPPED else ""


@dataclass(frozen=True, slots=True)
class Offered:
    """One proposal the rule could have chosen, as it stood at the decision."""

    proposal: str
    project: str
    #: The project's place in the order the projects were read.
    place: int
    source: str
    kind: str
    level: int
    size: str
    created_ms: int
    #: How many settled runs of its kind of work ended each way, per outcome.
    counts: dict[str, int] = field(default_factory=dict)
    #: How the newest :data:`WINDOW` of them ended, the newest first.
    newest: tuple[str, ...] = ()
    #: When the newest of them ended; 0 before the first.
    last_ms: int = 0

    @classmethod
    def of(cls, candidate: Candidate) -> Offered:
        proposal, cell = candidate.proposal, candidate.cell
        outcomes = cell.outcomes if cell is not None else ()
        # Every settled run counted, past the newest the record reads one by one.
        counted = {name: cell.count(name) for name in record.OUTCOMES} if cell else {}
        return cls(
            proposal=proposal.id,
            project=candidate.project.key,
            place=candidate.place,
            source=proposal.source,
            kind=proposal.kind,
            level=proposal.level,
            size=proposal.size,
            created_ms=proposal.created_ms,
            counts={name: n for name, n in counted.items() if n},
            newest=outcomes[:WINDOW],
            last_ms=cell.ended_ms[0] if cell is not None and cell.ended_ms else 0,
        )

    @property
    def settled(self) -> int:
        return sum(self.counts.values())

    def outcomes(self) -> tuple[str, ...]:
        """How its kind of work's settled runs ended, the newest first, as the rule reads
        them: the window in its order, then the older ones by their counts."""
        older = tuple(
            name
            for name in record.OUTCOMES
            for _ in range(self.counts.get(name, 0) - self.newest.count(name))
        )
        return self.newest + older

    def candidate(self) -> Candidate:
        """The candidate as the rule was given it, rebuilt from what was stored."""
        proposal = Proposal(
            id=self.proposal,
            project=self.project,
            source=self.source,
            kind=self.kind,
            title="",
            prompt="",
            size=self.size,
            level=self.level,
            created_ms=self.created_ms,
        )
        outcomes = self.outcomes()
        cell = None
        if outcomes:
            cell = Cell(
                source=self.source,
                kind=self.kind,
                level=self.level,
                outcomes=outcomes,
                ended_ms=(self.last_ms,),
            )
        return Candidate(proposal, Project(key=self.project, folder=""), cell, self.place)

    def to_row(self) -> dict[str, Any]:
        return {
            "id": self.proposal,
            "project": self.project,
            "place": self.place,
            "source": self.source,
            "kind": self.kind,
            "level": self.level,
            "size": self.size,
            "created_ms": self.created_ms,
            "counts": dict(self.counts),
            "newest": "".join(_LETTERS[name] for name in self.newest),
            "last_ms": self.last_ms,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Offered:
        newest = tuple(
            _OUTCOME_OF[letter] for letter in str(row.get("newest", "")) if letter in _OUTCOME_OF
        )[:WINDOW]
        stored = row.get("counts")
        counts = stored if isinstance(stored, dict) else {}
        return cls(
            proposal=str(row.get("id", "")),
            project=str(row.get("project", "")),
            place=int(row.get("place", 0)),
            source=str(row.get("source", "")),
            kind=str(row.get("kind", "")),
            level=int(row.get("level", 1)),
            size=str(row.get("size", "small")),
            created_ms=int(row.get("created_ms", 0)),
            # Never fewer than the window holds: a damaged row still rebuilds a record.
            counts={
                name: max(int(counts.get(name, 0)), newest.count(name))
                for name in record.OUTCOMES
                if counts.get(name) or name in newest
            },
            newest=newest,
            last_ms=int(row.get("last_ms", 0)),
        )


def _goal_row(goal: Goal) -> dict[str, Any]:
    return {
        "id": goal.id,
        "project": goal.project,
        "kind": goal.kind,
        "subject": goal.subject,
        "state": goal.state,
        "metric": goal.metric,
        "target": goal.target,
        "span": goal.span,
        "unit": goal.unit,
    }


@dataclass(frozen=True, slots=True)
class Decision:
    """One choice Folio made by itself, with what it could have chosen and how it ended."""

    n: int
    project: str
    #: The moment of the choice: the ``now`` the rule read.
    at_ms: int
    run: str
    #: The proposal that was chosen.
    proposal: str
    reason: str
    fields: dict[str, Any] = field(default_factory=dict)
    #: Drawn by lot: every admissible proposal was equally likely.
    lot: bool = False
    #: The seed the rule's lot was given: how many runs Folio had opened before this one;
    #: ``None`` when it was given none (no lot could be drawn).
    seeded: int | None = None
    offered: tuple[Offered, ...] = ()
    #: The open goals the rule was given: ``{"id", "project", "kind", "subject", "state",
    #: "metric", "target", "span", "unit"}``.
    goals: tuple[dict[str, Any], ...] = ()
    #: How the run ended (:func:`ending`); ``""`` until it has.
    outcome: str = ""
    ended_ms: int = 0
    #: Given without its seed (:attr:`seed` is ``None``): how :func:`replay` hands a
    #: decision to a rule to judge the choice the rule makes without a lot of its own.
    seedless: bool = False

    @property
    def seed(self) -> int | None:
        """What a rule that draws a lot seeds it with: :attr:`seeded`, the seed Folio's lot
        drew with, so the same lot draws the same again; ``None`` (no lot) when withheld."""
        return None if self.seedless else self.seeded

    def candidates(self) -> list[Candidate]:
        """What the rule was given, in its order, rebuilt from what was stored."""
        return [offered.candidate() for offered in self.offered]

    def open_goals(self) -> list[Goal]:
        """The goals the rule was given, rebuilt from what was stored."""
        return [
            Goal(
                id=str(row.get("id", "")),
                project=str(row.get("project", "")),
                kind=str(row.get("kind", "")),
                subject=str(row.get("subject", "")),
                metric=str(row.get("metric", "")),
                target=int(row.get("target", 0)),
                span=int(row.get("span", 0)),
                unit=str(row.get("unit", "")),
                state=str(row.get("state", "open")),
            )
            for row in self.goals
        ]

    @property
    def known(self) -> bool:
        """The run ended, and how is an outcome the record counts."""
        return self.outcome in record.OUTCOMES


#: A choice rule as :func:`replay` runs it: one stored decision in, the id of the
#: proposal it would start out (``None`` for none). A rule that draws a lot seeds it with
#: :attr:`Decision.seed` and draws none when that is ``None``.
Rule = Callable[[Decision], str | None]


def rechoose(decision: Decision) -> Choice | None:
    """Folio's own rule as :mod:`.choice` holds it now, given what the decision stored:
    the candidates in their order, the open goals, the moment and the seed."""
    return choose(
        decision.candidates(),
        goals=decision.open_goals(),
        now=decision.at_ms,
        seed=decision.seed,
    )


def current(decision: Decision) -> str | None:
    """:func:`rechoose` as a :data:`Rule`: the id of the proposal it picks."""
    picked = rechoose(decision)
    return picked.proposal.id if picked is not None else None


def weight(decision: Decision) -> int:
    """How many decisions one run of ``decision`` stands for in a replay: one for Folio's
    rule; for a draw by lot, the number of proposals it was drawn among, since a rule
    agrees with a draw among ``k`` only one time in ``k``."""
    return max(1, len(decision.offered)) if decision.lot else 1


@dataclass(slots=True)
class _Tally:
    decisions: int = 0
    #: The rule, given the seed too, picked what was picked.
    same: int = 0
    #: The rule, choosing without a lot, picked what was picked.
    agree: int = 0
    #: The runs of known end the rule agrees with, each once: what the counts rest on.
    runs: int = 0
    ended: dict[str, int] = field(default_factory=lambda: dict.fromkeys(record.OUTCOMES, 0))

    def to_json(self) -> dict[str, Any]:
        return {
            "decisions": self.decisions,
            "same": self.same,
            "agree": self.agree,
            "runs": self.runs,
            "known": sum(self.ended.values()),
            "outcomes": dict(self.ended),
            "too_few": self.runs < KNOWN_FROM,
        }


def replay(rule: Rule, decisions: Iterable[Decision]) -> dict[str, dict[str, Any]]:
    """Run ``rule`` over ``decisions`` and count, apart for Folio's rule and the lot:

    ``decisions``: how many; ``same``: how many times the rule, given each decision with
    its seed, picked what was picked; ``agree``: how many times it did choosing without a
    lot (the decision's seed withheld); ``runs``: of those, how many runs ended with an
    outcome; ``outcomes``: how they ended (:data:`.record.OUTCOMES`), each run counted
    :func:`weight` times, and ``known`` their sum. In Folio's part ``known`` is ``runs``;
    in the lot's a run drawn among ``k`` counts ``k`` times, so ``outcomes`` and
    ``known`` stand for every decision of the lot and ``outcomes.clean`` of ``known`` is
    a fair share whatever the number offered: the rule chose without the seed, so its
    pick does not depend on the draw. ``too_few``: fewer than :data:`KNOWN_FROM` runs to
    go by. Counts only, "x of n": ``same`` and ``agree`` of ``decisions``,
    ``outcomes.clean`` of ``known``.
    """
    parts = {"rule": _Tally(), "lot": _Tally()}
    for decision in decisions:
        part = parts["lot" if decision.lot else "rule"]
        part.decisions += 1
        if rule(decision) == decision.proposal:
            part.same += 1
        # A rule judged with the seed could draw the logged lot again and agree with every
        # draw: what it agrees with is what it picks without a lot.
        if rule(replace(decision, seedless=True)) != decision.proposal:
            continue
        part.agree += 1
        if decision.known:
            part.runs += 1
            part.ended[decision.outcome] += weight(decision)
    return {name: part.to_json() for name, part in parts.items()}


# ------------------------------------------------------------------ the table


class DecisionLog:
    """The ``decisions`` table of one ``folio.db``."""

    def __init__(self, store: FolioStore) -> None:
        self.store = store
        self._conn, self._lock = store.database()
        self._ready = False

    def _table(self) -> None:
        """Create the table the first time it is used (never on the way to a first pass)."""
        if self._ready:
            return
        with self._lock:
            for statement in _SCHEMA:
                self._conn.execute(statement)
            self._conn.commit()
        self._ready = True

    def record(self, choice: Choice, run: Run) -> Decision | None:
        """Write down the choice that started ``run``, with what the rule read
        (:attr:`Choice.among`, ``goals``, ``at_ms``, ``seed``); ``None`` for what the person
        sealed, which is not Folio's choice. One insert, and the project's oldest beyond
        :data:`KEEP` go."""
        if choice.reason == "sealed":
            return None
        self._table()
        offered = [Offered.of(candidate) for candidate in choice.among]
        goals = [_goal_row(goal) for goal in choice.goals]
        lot = bool(run.data.get("explored"))
        project = choice.project.key
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO decisions (project, at_ms, run, proposal, reason, fields, lot,"
                " seed, offered, goals) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project,
                    choice.at_ms,
                    run.id,
                    choice.proposal.id,
                    choice.reason,
                    json.dumps(choice.fields, sort_keys=True),
                    int(lot),
                    choice.seed,
                    json.dumps([item.to_row() for item in offered]),
                    json.dumps(goals),
                ),
            )
            self._conn.execute(
                "DELETE FROM decisions WHERE project = ? AND n NOT IN"
                " (SELECT n FROM decisions WHERE project = ? ORDER BY n DESC LIMIT ?)",
                (project, project, KEEP),
            )
            self._conn.commit()
        return Decision(
            n=int(cursor.lastrowid or 0),
            project=project,
            at_ms=choice.at_ms,
            run=run.id,
            proposal=choice.proposal.id,
            reason=choice.reason,
            fields=dict(choice.fields),
            lot=lot,
            seeded=choice.seed,
            offered=tuple(offered),
            goals=tuple(goals),
        )

    def settle(self) -> int:
        """Attach how its run ended to every decision still waiting, where it has; how many
        were attached. Every project's: a run ends all the same when its project was
        switched off, went, fell quiet or got blocked since Folio chose it."""
        self._table()
        with self._lock:
            waiting = self._conn.execute(
                "SELECT n, run FROM decisions WHERE outcome = ''"
            ).fetchall()
        attached = 0
        for n, run_id in waiting:
            run = self.store.run(str(run_id))
            end = ending(run) if run is not None else ""
            if run is None or not end:
                continue
            with self._lock:
                self._conn.execute(
                    "UPDATE decisions SET outcome = ?, ended_ms = ? WHERE n = ?",
                    (end, run.updated_ms, int(n)),
                )
                self._conn.commit()
            attached += 1
        return attached

    @staticmethod
    def _decision(row: Any) -> Decision:
        return Decision(
            n=int(row[0]),
            project=str(row[1]),
            at_ms=int(row[2]),
            run=str(row[3]),
            proposal=str(row[4]),
            reason=str(row[5]),
            fields=_loads(row[6], {}),
            lot=bool(row[7]),
            seeded=None if row[8] is None else int(row[8]),
            offered=tuple(
                Offered.from_row(item) for item in _loads(row[9], []) if isinstance(item, dict)
            ),
            goals=tuple(item for item in _loads(row[10], []) if isinstance(item, dict)),
            outcome=str(row[11]),
            ended_ms=int(row[12]),
        )

    def decisions(self, project: str = "") -> list[Decision]:
        """The stored decisions of ``project`` (of every project when empty), the newest
        first: at most :data:`KEEP` per project."""
        self._table()
        where, args = ("WHERE project = ?", (project,)) if project else ("", ())
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_COLS} FROM decisions {where} ORDER BY n DESC",  # noqa: S608 - fixed columns and clause, bound values
                args,
            ).fetchall()
        return [self._decision(row) for row in rows]

    def replay(self, rule: Rule = current, *, project: str = "") -> dict[str, dict[str, Any]]:
        """:func:`replay` of ``rule`` over the stored decisions of ``project`` (or all)."""
        return replay(rule, self.decisions(project))
