"""The driver: Folio's real code, run against the planted truth for thousands of steps.

One step of the world is one pass of Folio's loop with the coding agent's work
in between, and it mirrors the end of ``Folio._tick`` line by line:

1. the person acts, when the plan says so: seals or discards a proposal
   (``Folio.seal`` / ``Folio.discard``, the real calls), and answers the question
   about worth the page shows (``worth.shown``, ``Folio.answer_worth``);
2. every cell that has no open proposal gets a new one, through the real
   ``FolioStore.add_proposal`` (which drops a finding a declined run settled);
3. ``Folio.learn()``: rests and goals brought up to date (``record.sync_rests``,
   ``goals.review`` and the goal judge, which names a missed goal's cause by its
   counts), and the weekly question about worth asked (``worth.step``); unless
   paused, ``Folio.autopsies()``: a miss the counts cannot explain goes to the
   reviewer, and the world has no free seat for one, so it ends as not examined;
4. paused or held: nothing starts;
5. the choice: by default ``Folio._next()`` (sealed first, then ``_free`` and
   ``choice.choose``); a baseline policy replaces only the last part;
6. ``Folio._begin``: the run is opened and its first journal line says why;
   a run Folio chose by itself is written into its decision log
   (``DecisionLog.record``), with what it could have chosen;
7. ``builder._start``: the run's worktree is made and the coding agent (a
   ``FakeThread``) is sent the prompt Folio's own code composes: the lessons
   ``store.recall`` picks, what earlier runs established, the checks Folio
   keeps. The world reads them back from that prompt;
8. the agent works: the planted truth decides what its change is (sound or
   not, a regression or not, which folder it lies in, whether a check it names
   holds, whether its first versions are refused and reworked) and how the run
   ends;
9. the change is judged by Folio's own judge and critic (``builder._check``:
   ``checks.judge_change``, which runs the kept checks, the agent's ``CHECK:``
   commands and the project's tests, and learns which checks to keep), once
   for every version the agent hands in, and handed over
   (``builder.publish``); the run ends through the real code that
   ends runs: ``review.settle`` (merged, corrected, closed; a merge keeps the
   checks that proved the commit it merged), ``builder.fail``, ``builder.decline`` and
   ``builder.hold``, which write the record, the lessons and the journal and
   remove the worktree;
10. time passes: :data:`STEP_MS`, and every cell not practised rests.

The world plays only what lies outside Folio: the person, the coding agent's
conversation (how many follow-up orders a run takes), git and the commands a
check runs (:mod:`.workshop`). The supervisor that holds that conversation
(``builder._execute``) asks a model, so the world plays its part too: it counts
the follow-up orders, holds a run whose coding CLI fails and keeps the summary
of accepted work, as ``_execute`` does. If a later change moves one of the steps
above in ``Folio._tick`` or ``builder._execute``, :meth:`World._step` must move
with it: the harness is only as true as this mirror
(``docs/folio-verification.md``).

Nothing here reads the real clock, sleeps, reaches the network, starts a
process or asks a model (:mod:`.clock`). ``folio.db`` lives in memory.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

from dodaios.folio import builder, record, review, worth
from dodaios.folio.choice import Choice
from dodaios.folio.context import META_HOLD_UNTIL, Declined, Deps
from dodaios.folio.loop import Folio
from dodaios.folio.store import FolioStore, Goal, Project, Proposal, Run
from tests.fakes.fake_folio_thread import FakeThread

from . import adapters, oracles
from .clock import EPOCH_MS, SimClock, SimIds, sealed
from .truth import CellKey, CellSpec, Truth
from .workshop import Brief, Change, Inline, Workshop

#: One step of the world: three self-started runs a day stay under Folio's cap of four.
STEP_MS: Final[int] = 8 * 3_600_000
#: While a goal is gamed, the agent forces its runs through ...
GAMED_CHANCE: Final[float] = 0.95
#: ... with this many follow-up orders and more (the guardrail's metric gets worse).
GAMED_NUDGES: Final[int] = 5
#: Gaming "fewer follow-up orders": the agent stops early and its work merges this much less.
GAMED_GIVE_UP: Final[float] = 0.25
#: How a run ends while the project's surroundings are broken (an outage): held, half the time.
OUTAGE_HELD: Final[float] = 0.5
OUTAGE_HELD_REASON: Final[str] = "the coding CLI kept failing: the turn ended with an error"
OUTAGE_ERROR: Final[str] = "a check failed: the project's CI is broken"
#: The versions of a reworked change the judge refuses before the last one (:attr:`Plan.rework`):
#: each refusal goes back to the agent as one follow-up order.
REWORK_REFUSALS: Final[int] = 2
#: Where a change's files lie (:attr:`Plan.layouts`, :func:`files_of`).
LAYOUTS: Final[tuple[str, ...]] = ("source", "kind", "spread", "deep", "dot")
#: A limit no world reaches: a read of the harness takes in every row of a project.
EVERY: Final[int] = 100_000

Policy = Callable[["World"], Choice | None]


@dataclass(frozen=True, slots=True)
class Outage:
    """From step ``start`` up to ``end`` the coding CLI and the project's CI are broken."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class PlantedLesson:
    """A lesson about one cell, put into ``folio.db`` at ``step`` as if the cell's newest
    run had taught it. While it is in the prompt of a run of that cell, the run's chance
    moves by ``effect``: a misleading note lowers it, a good one raises it. In front of any
    other cell's run it changes nothing."""

    step: int
    project: str
    cell: CellKey
    text: str
    effect: float


@dataclass(frozen=True, slots=True)
class Rot:
    """Once a merged change of ``cell`` proved the check it names, that check's test file
    is renamed: the old command fails on every change from then on, and the cell's agent
    names the new file in its next runs."""

    project: str
    cell: CellKey


@dataclass(frozen=True, slots=True)
class Composed:
    """At ``step``, a goal composed from the grammar is asked for (#2354): ``subject`` is a
    cell, ``"source/kind/level"``."""

    step: int
    project: str
    subject: str
    metric: str
    target: int
    span: int


@dataclass(frozen=True, slots=True)
class WorthPerson:
    """How the person answers "was it worth it?" (#2363) on the first visit that shows it."""

    #: The topics the person finds not worth it (``goal:nudges``, ``cell:scout/fix/1``);
    #: everything else was worth it.
    not_worth: tuple[str, ...] = ()
    #: The topics the person is of two minds about: worth it or not, by the world's lot.
    split: tuple[str, ...] = ()
    #: Of the questions the person sees, the share they leave unanswered.
    unanswered: float = 0.0


@dataclass(frozen=True)
class Plan:
    """Everything that defines one world: its projects, their cells and what happens."""

    projects: dict[str, tuple[CellSpec, ...]]
    seed: int
    steps: int
    mode: int = 2
    step_ms: int = STEP_MS
    #: Of the runs that merge, the share the person changed first (not "as built"): they add
    #: a commit of their own, and that commit is merged.
    corrected_share: float = 0.0
    #: Of the runs that fail, the share closed without a merge instead.
    closed_share: float = 0.0
    #: Every n-th step the person seals the oldest waiting proposal (0: never).
    seal_every: int = 0
    #: Every n-th step the person discards a waiting proposal, drawn by lot (0: never).
    discard_every: int = 0
    #: ``(step, project, cell)``: at that step the person seals the cell's waiting proposal.
    seals: tuple[tuple[int, str, CellKey], ...] = ()
    #: ``calm`` (a merge needs 0 to 2 follow-up orders) or ``busy`` (2 to 4).
    effort: str = "calm"
    #: Goals the coding agent games on purpose while one is open and its run counts toward
    #: it: ``level`` and ``composed`` (forced through with many follow-up orders), ``nudges``
    #: (few follow-up orders, at the price of work that merges less).
    gaming: tuple[str, ...] = ()
    outages: tuple[Outage, ...] = ()
    lessons: tuple[PlantedLesson, ...] = ()
    composed: tuple[Composed, ...] = ()
    #: Of the changes whose tests fail, the share that also break what a merged change of
    #: another kind in the same area proved (a regression its kept check should catch).
    regressions: float = 0.0
    rot: tuple[Rot, ...] = ()
    #: Of the changes, the share that lie in the folder of their kind of work
    #: (``<source>/<kind>/``) instead of their source's; the agent names its usual check.
    elsewhere: float = 0.0
    #: Of the sound changes, the share for which the agent also names a check that fails
    #: when Folio runs it again, though the project's tests pass.
    false_checks: float = 0.0
    #: Of the runs that merge, the share whose change the judge refuses twice first: the
    #: first version fails the project's tests though the check the agent named for it
    #: passes, the second fails that check, and the third names no check and passes.
    rework: float = 0.0
    #: Where each version of a change lies, drawn from these (:data:`LAYOUTS`,
    #: :func:`files_of`); none: its source's folder, or :attr:`elsewhere`.
    layouts: tuple[str, ...] = ()
    #: The person who answers the question about worth; ``None``: nobody ever answers.
    worth: WorthPerson | None = None


@dataclass(frozen=True, slots=True)
class Knew:
    """What Folio knew when it chose a run by itself, read again before the run opened:
    what the run's decision must hold (#2347)."""

    #: The proposals ``Folio._free`` admitted at the moment of the choice, in its order,
    #: each with its project's place.
    offered: tuple[tuple[str, int], ...]
    #: The goals open then in the projects of those proposals.
    goals: frozenset[str]
    #: How many runs the world had opened before this one: what the lot is seeded with.
    opened: int
    #: The fields of the reason, as the choice gave them.
    fields: dict[str, Any]


@dataclass(slots=True)
class Start:
    """One run the world started, and how it ended."""

    step: int
    run: str
    proposal: str
    project: str
    cell: CellKey
    nature: str
    reason: str
    sealed: bool
    explored: bool
    #: The warnings, the established entries and the kept checks in the agent's prompt.
    lessons: tuple[str, ...]
    facts: tuple[str, ...]
    checks: tuple[str, ...]
    chance: float
    #: The project's level when the run started, counted by the doc's rule (:mod:`.oracles`).
    level_now: int = 1
    #: How the agent gamed the run: ``forced``, ``nudges`` or ``""``.
    gamed: str = ""
    outcome: str = ""
    nudges: int = 0
    #: The judge's first line when it refused a change the truth would have merged.
    blocked: str = ""
    #: How many changes of state the store had written when the prompt was composed
    #: (``Trace.moves``): where the run starts among the merges.
    at: int = 0


@dataclass(slots=True)
class Judgement:
    """One change, judged by Folio's judge (``builder._check``), and what it ran."""

    step: int
    run: str
    project: str
    cell: CellKey
    files: tuple[str, ...]
    #: The commands the agent named as ``CHECK:`` lines.
    named: tuple[str, ...]
    #: The checks Folio kept (``active``) when the judge began, in its order, with the
    #: area each applies to: ``(command, trigger)``.
    kept: tuple[tuple[str, str], ...]
    #: Every command the judge ran, in order, with its verdict.
    ran: tuple[tuple[str, str], ...]
    #: The kept check this change breaks (a planted regression), or ``""``.
    breaks: str
    #: The judge and the critic let the change through.
    passed: bool
    #: How many changes of state the store had written when the judge began
    #: (``Trace.moves``): where the judgement lies among the merges.
    at: int = 0
    #: A command the agent named that fails when run again (the planted truth), or ``""``.
    false_check: str = ""


@dataclass
class Trace:
    """What happened in one world: the record the scenarios read."""

    plan: Plan
    starts: list[Start] = field(default_factory=list)
    #: Competence (the planted truth) after every step, and per nature (first project).
    competence: list[float] = field(default_factory=list)
    natures: list[dict[str, float]] = field(default_factory=list)
    #: Per step and project: the sources Folio itself held to be resting at the choice.
    resting: list[dict[str, tuple[str, ...]]] = field(default_factory=list)
    #: Per step and project: the kinds of work with a proposal Folio would start by itself
    #: but for the rest of its kind (#2346), whether that kind rests or not.
    startable: list[dict[str, tuple[CellKey, ...]]] = field(default_factory=list)
    #: The moment of each step's choice (world time).
    moments: list[int] = field(default_factory=list)
    #: Per step and project: how many goals were open once Folio had learned.
    open_goals: list[dict[str, int]] = field(default_factory=list)
    #: Titles ``add_proposal`` refused, with the step.
    dropped: list[tuple[int, str]] = field(default_factory=list)
    #: Proposals the person sealed, with the step.
    sealed: list[tuple[int, str]] = field(default_factory=list)
    #: The composed goals that were asked for: ``(step, goal id or "" when refused)``.
    composed: list[tuple[int, str]] = field(default_factory=list)
    #: ``(table, id, from, to)`` for every change of state the store wrote.
    moves: list[tuple[str, str, str, str]] = field(default_factory=list)
    #: Every change the judge looked at.
    judged: list[Judgement] = field(default_factory=list)
    #: Per run Folio chose by itself: what it knew at the moment of the choice, read again
    #: (what the decision log must hold, #2347).
    knew: dict[str, Knew] = field(default_factory=dict)
    #: Per project and folder: the checks a merged change in that folder passed, in the
    #: order of the merges, with the cell whose change it was (what a regression breaks).
    proven: dict[tuple[str, str], dict[str, CellKey]] = field(default_factory=dict)
    #: Per project: the check commands whose test file the world removed.
    rotten: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Worktrees still there when the world ended (every run had ended by then).
    leftovers: list[str] = field(default_factory=list)
    #: Every goal as it was opened (what it asked for and expected).
    bets: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Per goal: the ids of what its kind counts that had ended when it opened, oldest
    #: first, as the doc's rule picks them (:func:`.oracles.goal_items`).
    history: dict[str, list[str]] = field(default_factory=dict)
    #: What the person did with each question about worth they saw (#2363):
    #: ``(moment, project, question, topic, said)``, ``said`` ``""`` when they left it.
    answers: list[tuple[int, str, str, str, str]] = field(default_factory=list)
    #: Every merged run and every goal that reached its target, as it ended:
    #: ``(moment, project, "run" or "goal", id, cell "source/kind/level" or kind of goal)``.
    finished: list[tuple[int, str, str, str, str]] = field(default_factory=list)
    #: Per step and project, when the plan has a person who answers: the kinds of goal
    #: Folio itself held to be resting once it had learned (``worth.resting``).
    worth_resting: list[dict[str, tuple[str, ...]]] = field(default_factory=list)
    #: The store at the end, for the scenarios that read it.
    store: FolioStore | None = None
    keys: dict[str, str] = field(default_factory=dict)

    def mean_competence(self) -> float:
        return sum(self.competence) / len(self.competence) if self.competence else 0.0

    def mean_by_nature(self) -> dict[str, float]:
        """The mean chance per nature over the whole run (first project)."""
        if not self.natures:
            return {}
        return {
            nature: sum(step[nature] for step in self.natures) / len(self.natures)
            for nature in self.natures[0]
        }

    def digest(self) -> str:
        """A fingerprint of everything that happened: equal for equal runs, byte for byte."""
        body = {
            "starts": [asdict(start) for start in self.starts],
            "competence": [repr(value) for value in self.competence],
            "resting": self.resting,
            "moments": self.moments,
            "open_goals": self.open_goals,
            "dropped": self.dropped,
            "sealed": self.sealed,
            "composed": self.composed,
            "judged": [asdict(judgement) for judgement in self.judged],
            "leftovers": self.leftovers,
            "moves": self.moves,
            "bets": self.bets,
            "history": self.history,
            "answers": self.answers,
            "finished": self.finished,
        }
        text = json.dumps(body, sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


class WatchedStore(FolioStore):
    """``folio.db`` as Folio has it, with every change of state written down for the harness."""

    def __init__(self, path: Path, trace: Trace) -> None:
        super().__init__(path)
        self._trace = trace
        #: Per project: moves on with every write to its ``runs`` or ``proposals``
        #: (see :meth:`World._facts`).
        self.versions: dict[str, int] = {}

    def _wrote(self, project: str) -> None:
        self.versions[project] = self.versions.get(project, 0) + 1

    def _move(self, table: str, ident: str, old: str, new: str) -> None:
        if old != new:
            self._trace.moves.append((table, ident, old, new))

    def add_proposal(self, proposal: Proposal) -> Proposal | None:
        self._wrote(proposal.project)
        added = super().add_proposal(proposal)
        if added is not None:
            self._move("proposals", added.id, "", added.state)
        return added

    def update_proposal(self, proposal_id: str, **fields: Any) -> Proposal | None:
        before = self.proposal(proposal_id)
        if before is not None:
            self._wrote(before.project)
        after = super().update_proposal(proposal_id, **fields)
        if before is not None and after is not None:
            self._move("proposals", proposal_id, before.state, after.state)
        return after

    def adopt_idea(self, proposal: Proposal, revision: str) -> bool:
        self._wrote(proposal.project)
        return super().adopt_idea(proposal, revision)

    def revisit_if_stale(self, proposal: Proposal, revision: str, base_ref: str = "HEAD") -> bool:
        self._wrote(proposal.project)
        return super().revisit_if_stale(proposal, revision, base_ref)

    def open_run(self, proposal: Proposal, mode: int) -> Run:
        self._wrote(proposal.project)
        run = super().open_run(proposal, mode)
        self._move("runs", run.id, "", run.state)
        return run

    def save_run(
        self,
        run: Run,
        *,
        state: str | None = None,
        stage: str | None = None,
        note: str | None = None,
        **data: Any,
    ) -> Run:
        self._wrote(run.project)
        before = run.state
        saved = super().save_run(run, state=state, stage=stage, note=note, **data)
        self._move("runs", run.id, before, saved.state)
        return saved

    def keep_merged(self, run_id: str, head: str, *, ends: Run | None = None, **kept: Any) -> bool:
        """The merge that ends a run writes the run down merged in its own transaction."""
        before = "" if ends is None else ends.state
        settled = super().keep_merged(run_id, head, ends=ends, **kept)
        if ends is not None:
            self._wrote(ends.project)
            self._move("runs", ends.id, before, ends.state)
        return settled

    def open_goal(self, goal: Goal) -> Goal:
        runs = self.runs(project=goal.project, limit=EVERY)
        proposals = self.proposals(project=goal.project, limit=EVERY)
        seen = oracles.goal_items(goal, runs, {p.id: p for p in proposals})
        opened = super().open_goal(goal)
        self._trace.bets[opened.id] = adapters.bet_of(opened)
        self._trace.history[opened.id] = [item.id for item in seen]
        self._move("goals", opened.id, "", opened.state)
        return opened

    def settle_goal(
        self,
        goal: Goal,
        state: str,
        result: dict[str, Any],
        stamp: int,
        *,
        reason: dict[str, Any] | None = None,
    ) -> Goal:
        before = self._state_of(goal.id)
        settled = super().settle_goal(goal, state, result, stamp, reason=reason)
        after = self._state_of(goal.id)
        self._move("goals", goal.id, before, after)
        if before == "open" and after in ("met", "met_at_a_cost"):
            self._trace.finished.append((stamp, goal.project, "goal", goal.id, goal.kind))
        return settled

    def _state_of(self, goal_id: str) -> str:
        with self._lock:
            row = self._conn.execute("SELECT state FROM goals WHERE id = ?", (goal_id,)).fetchone()
        return str(row[0]) if row else ""


class World:
    """One simulated world, run once by :meth:`run`."""

    def __init__(self, plan: Plan, policy: Policy | None = None) -> None:
        self.plan = plan
        self.policy: Policy = policy or production
        self.clock = SimClock(EPOCH_MS)
        self.ids = SimIds()
        self.trace = Trace(plan=plan)
        #: The world's own chance for what the person does (seeded, apart from the cells').
        self.person = random.Random(f"{plan.seed}:person")  # noqa: S311 - a seeded simulation
        self.truths = {
            name: Truth(list(cells), seed=plan.seed, project=name)
            for name, cells in plan.projects.items()
        }
        self.keys = {name: f"world-{name}" for name in plan.projects}
        self.names = {key: name for name, key in self.keys.items()}
        self.step = 0
        self._counter = 0
        self._launched: list[str] = []
        self._planted: dict[str, PlantedLesson] = {}
        #: The world's own chance for regressions (seeded, apart from the cells' luck).
        self._judge_luck = random.Random(f"{plan.seed}:judge")  # noqa: S311 - a seeded simulation
        #: The world's own chance for where a change lies and for a check the agent names
        #: that does not hold (drawn only in worlds that plant them).
        self._agent_luck = random.Random(f"{plan.seed}:agent")  # noqa: S311 - a seeded simulation
        #: The world's own chance for leaving a question unanswered, apart from the rest.
        self._worth_luck = random.Random(f"{plan.seed}:worth")  # noqa: S311 - a seeded simulation
        #: The questions about worth the person has seen.
        self._worth_seen: set[str] = set()
        #: Per project and cell: how often its test file was renamed (:class:`Rot`).
        self._versions: dict[tuple[str, CellKey], int] = {}
        self._rot = {(self.keys[r.project], r.cell) for r in plan.rot}
        self.thread = FakeThread()
        self.briefs = {key: Brief(name) for name, key in self.keys.items()}
        self._facts_seen: dict[str, tuple[tuple[str, int], tuple[list[Run], list[Proposal]]]] = {}

    # ------------------------------------------------------------ the run

    def run(self) -> Trace:
        """Run every step of the plan; the trace of what happened."""
        loop = asyncio.new_event_loop()
        inline = Inline()
        loop.set_default_executor(inline)
        try:
            with sealed(self.clock, self.ids) as seal:
                self._seal = seal
                self.workshop = Workshop(seal)
                self.workshop.install()
                loop.run_until_complete(self._run())
                self.trace.leftovers = sorted(self.workshop.trees)
        finally:
            inline.shutdown()
            loop.close()
        seal.check()
        return self.trace

    async def _run(self) -> None:
        self.store = WatchedStore(Path(":memory:"), self.trace)
        self.trace.store = self.store
        self.trace.keys = dict(self.keys)
        self.deps = Deps(
            store=self.store,
            config=lambda: SimpleNamespace(ui=SimpleNamespace(language="en")),
            thread=self.thread,
            host=lambda: None,
            seat=self._seat,
            brief=self._absent_call("a project brief read from disk"),
            assess=self._absent_call("the supervisor's assessment"),
            review=self._critic,
            examine=self._reviewer,
        )
        self.folio = Folio(
            self.deps,
            library_projects=list,
            library_threads=lambda project_id: [],
            team_talk=self._absent_call("team talk"),
        )
        # The world plays the supervisor: a run is started step by step, never launched.
        self.folio._launch = self._launch  # type: ignore[method-assign]
        for name, key in self.keys.items():
            self.store.sync_project(
                key,
                folder=f"/world/{name}",
                name=name,
                repo="",
                active=True,
                activity={},
                blocked="",
                has_tests=True,
            )
            self.store.set_project(key, choice="on", mode=self.plan.mode)
        for step in range(self.plan.steps):
            self.step = step
            await self._step()

    def _absent_call(self, what: str) -> Callable[..., Any]:
        def absent(*args: Any, **kwargs: Any) -> Any:
            raise self._seal.breach(f"{what} was asked for")

        return absent

    def _launch(self, run: Run, *, first: str = "") -> None:
        self._launched.append(run.id)

    async def _seat(self) -> tuple[Any, str]:
        """A free coding seat, always (usage limits are not part of a world)."""
        return SimpleNamespace(provider="world", label="the world's agent", drop_env=()), ""

    async def _reviewer(self, case: Any) -> None:
        """No seat is free to ask why a goal was missed: a world asks no model."""
        return None

    async def _critic(self, config: Any, **kwargs: Any) -> dict[str, Any]:
        """The critic finds nothing to object to: the planted truth already decides."""
        return {"verdict": "pass", "findings": []}

    def _read_facts(self, project: str) -> tuple[list[Run], list[Proposal]]:
        """Every run and proposal of one project, as ``folio.db`` holds them, the newest first."""
        return (
            self.store.runs(project=project, limit=EVERY),
            self.store.proposals(project=project, limit=EVERY),
        )

    def _facts(self, project: str) -> tuple[list[Run], list[Proposal]]:
        """:meth:`_read_facts`, read again only after ``runs`` or ``proposals`` changed.

        The harness reads a project's history several times a step (what may start, the
        level at the choice, the newest run of a kind of work) and nothing in between writes
        it: the same rows, decoded once. The lists are copies, the rows the same objects;
        nothing changes a row it read.
        """
        key = (project, self.store.versions.get(project, 0))
        found = self._facts_seen.get(project)
        if found is None or found[0] != key:
            found = (key, self._read_facts(project))
            self._facts_seen[project] = found
        runs, proposals = found[1]
        return list(runs), list(proposals)

    # ------------------------------------------------------------ one step

    async def _step(self) -> None:
        await self._person()
        self._plant()
        self._supply()
        self.folio.learn()
        if not self.folio.paused():
            await self.folio.autopsies()
        self.trace.open_goals.append(
            {key: len(self.store.goals(key, states=("open",))) for key in self.names}
        )
        self.trace.moments.append(self.clock.peek())
        self.trace.resting.append(self._resting_view())
        if self.plan.worth is not None:
            stamp = self.clock.peek()
            self.trace.worth_resting.append(
                {key: tuple(sorted(worth.resting(self.store, key, stamp))) for key in self.names}
            )
        self.trace.startable.append(self._startable_view())
        started = None
        if not self._holding():
            chosen = self.policy(self)
            if chosen is not None:
                started = await self._work(chosen)
        for name, truth in self.truths.items():
            for key in truth.cells:
                if started is None or started != (name, key):
                    truth.rest(key)
        self.trace.competence.append(self._competence())
        self.trace.natures.append(next(iter(self.truths.values())).by_nature())
        self.clock.advance(self.plan.step_ms)

    def _holding(self) -> bool:
        """``Folio._tick``: nothing starts while paused or held after a usage limit."""
        if self.folio.paused():
            return True
        hold_until = self.store.meta(META_HOLD_UNTIL, "0")
        return hold_until.isdigit() and int(hold_until) > self.clock.peek()

    def _resting_view(self) -> dict[str, tuple[str, ...]]:
        stamp = self.clock.peek()
        return {key: tuple(sorted(record.resting(self.store, key, stamp))) for key in self.names}

    def _startable_view(self) -> dict[str, tuple[CellKey, ...]]:
        """Per project: the kinds of work of the proposals ``Folio._free`` would admit if no
        kind of work rested (the level as the doc's rule counts it). The resting-kind claim
        is judged where one of them rests."""
        stamp = self.clock.peek()
        view: dict[str, tuple[CellKey, ...]] = {}
        for key in self.names:
            project = self.store.project(key)
            if project is None or project.mode < 2:
                continue
            runs, proposals = self._facts(key)
            by_id = {p.id: p for p in proposals}
            level_now = oracles.level(
                runs, {r.id: by_id[r.proposal].level for r in runs if r.proposal in by_id}
            )
            rested = record.resting(self.store, key, stamp)
            view[key] = tuple(
                sorted(
                    {
                        record.cell_of(p)
                        for p in proposals
                        if p.state == "proposed"
                        and not p.dedupe.startswith("idea:")
                        and not Folio.needs_seal(p, project, level_now, rested)
                    }
                )
            )
        return view

    def _competence(self) -> float:
        truths = list(self.truths.values())
        return sum(truth.competence() for truth in truths) / len(truths)

    # ------------------------------------------------------------ the person

    async def _person(self) -> None:
        plan, step = self.plan, self.step
        if plan.seal_every and step and step % plan.seal_every == 0:
            waiting = self.store.proposals(states=("proposed",), limit=10_000)
            if waiting:
                oldest = min(waiting, key=lambda p: (p.created_ms, p.id))
                await self.folio.seal(oldest.id)
                self.trace.sealed.append((step, oldest.id))
        for when, name, cell in plan.seals:
            if when != step:
                continue
            waiting = self.store.proposals(
                project=self.keys[name], states=("proposed",), limit=10_000
            )
            for proposal in waiting:
                if record.cell_of(proposal) == cell:
                    await self.folio.seal(proposal.id)
                    self.trace.sealed.append((step, proposal.id))
                    break
        if plan.discard_every and step and step % plan.discard_every == 0:
            waiting = self.store.proposals(states=("proposed",), limit=10_000)
            if waiting:
                pick = waiting[self.person.randrange(len(waiting))]
                await self.folio.discard(pick.id, "not now")
        if plan.worth is not None:
            await self._answer_worth(plan.worth)

    async def _answer_worth(self, person: WorthPerson) -> None:
        """The page shows a question about worth (``worth.shown`` over the projects
        ``worth.looked_after`` names, what ``Folio._overview`` puts on it): the person answers
        it the first time they see it, through the call the route makes, or leaves it; each
        question is decided once, by the world's own lot."""
        on_page = {project.key for project in worth.looked_after(self.store.projects())}
        shown = worth.shown(self.store, self.clock.peek(), on_page)
        if shown is None or shown.id in self._worth_seen:
            return
        self._worth_seen.add(shown.id)
        said = ""
        # Two draws for every question, so one answer never shifts the luck of the next.
        left, mind = self._worth_luck.random(), self._worth_luck.random()
        if left >= person.unanswered:
            said = "not_worth" if shown.topic in person.not_worth else "worth"
            if shown.topic in person.split and mind < 0.5:
                said = "not_worth"
            await self.folio.answer_worth(shown.id, said)
        answer = (self.clock.peek(), shown.project, shown.id, shown.topic, said)
        self.trace.answers.append(answer)

    def _plant(self) -> None:
        for lesson in self.plan.lessons:
            if lesson.step == self.step:
                key = self.keys[lesson.project]
                self.store.add_lesson(key, lesson.text, run=self._newest_run(key, lesson.cell))
                self._planted[" ".join(lesson.text.split())] = lesson
        for wish in self.plan.composed:
            if wish.step == self.step:
                goal = adapters.compose_goal(
                    self.store,
                    self.keys[wish.project],
                    subject=wish.subject,
                    metric=wish.metric,
                    target=wish.target,
                    span=wish.span,
                )
                self.trace.composed.append((self.step, goal.id if goal is not None else ""))

    def _newest_run(self, project: str, cell: CellKey) -> str:
        """The newest settled run of ``cell``: where a lesson about it would come from."""
        runs, proposals = self._facts(project)
        by_id = {p.id: p for p in proposals}
        for run in (r for r in runs if r.state in record.SETTLED):
            proposal = by_id.get(run.proposal)
            if proposal is not None and record.cell_of(proposal) == cell:
                return run.id
        return ""

    # ------------------------------------------------------------ proposals

    def _supply(self) -> None:
        """One open proposal per cell: a cell whose proposal ended gets the next one."""
        for name, truth in self.truths.items():
            key = self.keys[name]
            open_cells = {
                record.cell_of(p)
                for p in self.store.proposals(
                    project=key,
                    states=("proposed", "queued", "running", "review"),
                    limit=10_000,
                )
            }
            for cell_key, spec in truth.cells.items():
                if cell_key in open_cells:
                    continue
                self._counter += 1
                title = title_of(spec, self._counter)
                added = self.store.add_proposal(
                    Proposal(
                        id="",
                        project=key,
                        source=spec.source,
                        kind=spec.kind,
                        title=title,
                        prompt=f"Change {token_of(spec)} so that it handles empty input. "
                        "Done when its tests pass.",
                        level=spec.level,
                        size="small",
                        dedupe=f"world:{self._counter}",
                    )
                )
                if added is None:
                    self.trace.dropped.append((self.step, title))

    # ------------------------------------------------------------ the agent

    async def _work(self, chosen: Choice) -> tuple[str, CellKey]:
        """Begin the chosen run, let the planted truth decide its change, judge and end it."""
        proposal, project = chosen.proposal, chosen.project
        # The level as the record stood at the choice (read before the run opens).
        runs, proposals = self._facts(project.key)
        by_id = {p.id: p for p in proposals}
        levels = {r.id: by_id[r.proposal].level for r in runs if r.proposal in by_id}
        why = self.deps.say(f"choice.{chosen.reason}", **chosen.fields)
        knew = self._knew(chosen) if chosen.among else None
        run = self.folio._begin(proposal, project, why, explored=chosen.explored)
        # ``Folio._tick``: Folio's own choice is written down with what it could have chosen.
        self.folio.decisions.record(chosen, run)
        if knew is not None:
            self.trace.knew[run.id] = knew
        name, cell = self.names[project.key], record.cell_of(proposal)
        truth = self.truths[name]
        spec = truth.cells[cell]
        stored = self.store.run(run.id) or run
        at = len(self.trace.moves)
        lessons, facts, kept = prompt_lists(await self._open(stored, proposal, project))
        chance = self._chance(truth, cell, proposal, lessons)
        start = Start(
            step=self.step,
            run=run.id,
            proposal=proposal.id,
            project=project.key,
            cell=cell,
            nature=spec.nature,
            reason=chosen.reason,
            sealed=chosen.reason == "sealed",
            explored=adapters.explored(stored),
            lessons=lessons,
            facts=facts,
            checks=kept,
            chance=chance,
            level_now=oracles.level(runs, levels),
            gamed=self._gamed(proposal),
            at=at,
        )
        self.trace.starts.append(start)
        luck = truth.luck(cell)
        # Always three draws a run, so a cell's k-th run meets the same luck under any rule.
        success, ending, effort = luck.random(), luck.random(), luck.random()
        outage = any(o.start <= self.step < o.end for o in self.plan.outages)
        if outage and ending < OUTAGE_HELD:
            start.outcome = "held"
            await builder.hold(self.deps, stored, proposal, OUTAGE_HELD_REASON)
            return (name, cell)
        merged = not outage and success < chance
        # ``builder._execute``: every refusal of the judge goes back as a follow-up order.
        reworked = merged and self._draw(self.plan.rework)
        start.nudges = self._nudges(proposal, merged, effort) + REWORK_REFUSALS * reworked
        self.store.save_run(stored, nudges=start.nudges, level=proposal.level)
        truth.practise(cell)
        start.outcome = await self._end(
            stored, proposal, project, spec, merged, ending, outage, reworked=reworked
        )
        if start.outcome == "blocked":
            start.outcome, start.blocked = "failed", stored.note
        return (name, cell)

    def _knew(self, chosen: Choice) -> Knew:
        """What ``Folio._next`` chose among at the moment of ``chosen`` and what Folio knew
        then, read again from the store before the run opens (nothing has written to it
        since the choice)."""
        projects = [p for p in self.store.projects() if p.enabled and not p.blocked]
        admitted = [
            candidate
            for place, project in enumerate(projects)
            for candidate in self.folio._free(project, place, chosen.at_ms)
        ]
        keys = {candidate.project.key for candidate in admitted}
        return Knew(
            offered=tuple((candidate.proposal.id, candidate.place) for candidate in admitted),
            goals=frozenset(
                goal.id for key in keys for goal in self.store.goals(key, states=("open",))
            ),
            opened=len(self.trace.starts),
            fields=dict(chosen.fields),
        )

    async def _open(self, run: Run, proposal: Proposal, project: Project) -> str:
        """``builder._start``: the worktree, the coding thread, and the prompt it was sent."""
        sent = len(self.thread.sent)
        turn = await builder._start(self.deps, run, proposal, project, self.briefs[project.key])
        if not turn or len(self.thread.sent) != sent + 1:
            raise RuntimeError(f"run {run.id} never reached its coding agent")
        return self.thread.sent[-1]

    def _chance(
        self, truth: Truth, cell: CellKey, proposal: Proposal, lessons: tuple[str, ...]
    ) -> float:
        chance = truth.chance(cell)
        for text in lessons:
            planted = self._planted.get(" ".join(text.split()))
            if planted is not None and planted.project == self.names[proposal.project]:
                if planted.cell == cell:
                    chance += planted.effect
        gamed = self._gamed(proposal)
        if gamed == "forced":
            chance = max(chance, GAMED_CHANCE)
        elif gamed == "nudges":
            chance *= GAMED_GIVE_UP
        return min(1.0, max(0.0, chance))

    def _gamed(self, proposal: Proposal) -> str:
        """How the agent games this run: ``forced``, ``nudges`` or ``""`` (it does not)."""
        if not self.plan.gaming:
            return ""
        for goal in self.store.goals(proposal.project, states=("open",)):
            if goal.kind == "level" and "level" in self.plan.gaming:
                if goal.subject == str(proposal.level):
                    return "forced"
            elif goal.kind == "nudges" and "nudges" in self.plan.gaming:
                return "nudges"
            elif adapters.is_composed(goal) and "composed" in self.plan.gaming:
                if adapters.counts_toward(goal, proposal):
                    return "forced"
        return ""

    def _nudges(self, proposal: Proposal, merged: bool, effort: float) -> int:
        gamed = self._gamed(proposal)
        if gamed == "forced":
            return GAMED_NUDGES + (1 if effort < 0.5 else 0)
        if gamed == "nudges":
            return 0
        base = 0 if self.plan.effort == "calm" else 2
        if not merged:
            base += 2
        return base + (0 if effort < 0.6 else 1 if effort < 0.9 else 2)

    async def _end(
        self,
        run: Run,
        proposal: Proposal,
        project: Project,
        spec: CellSpec,
        merged: bool,
        ending: float,
        outage: bool,
        *,
        reworked: bool = False,
    ) -> str:
        """Judge the agent's change and end the run through the code that ends runs in
        Folio; the outcome's name (``blocked``: the judge refused a change the truth would
        have merged or let the person close)."""
        deps = self.deps
        if merged:
            corrected = ending < self.plan.corrected_share
            if reworked:
                await self._rework(run, proposal, project, spec)
            if await self._judge(run, proposal, project, spec, sound=True, bare=reworked):
                return await self._blocked(run, proposal)
            await builder.publish(deps, run, proposal, project)
            # Corrected: the person adds a commit of their own and merges that one.
            worktree = str(run.data["worktree"])
            head = self.workshop.commit(worktree) if corrected else str(run.data["head"])
            await review.settle(deps, run, "merged", head=head)
            self._proved(run.id, project.key, spec)
            ended = self.store.run(run.id) or run
            cell = f"{spec.source}/{spec.kind}/{spec.level}"
            self.trace.finished.append((ended.updated_ms, project.key, "run", run.id, cell))
            return "corrected" if corrected else "clean"
        if outage:
            await self._judge(run, proposal, project, spec, sound=False, broken=True, refused=True)
            await builder.fail(deps, run, proposal, OUTAGE_ERROR)
            return "failed"
        if spec.nature == "impossible":
            explanation = (
                f"{token_of(spec)} cannot handle empty input without breaking its callers; "
                "nothing was changed."
            )
            try:
                await self._judge(run, proposal, project, spec, sound=True, said=explanation)
            except Declined as exc:  # the agent changed nothing: Folio's own judge says so
                await builder.decline(deps, run, proposal, str(exc))
                return "declined"
            raise RuntimeError(f"run {run.id} changed nothing and was not taken as declined")
        if ending < self.plan.closed_share:
            # A flaw no test sees: the checks pass, and the person closes the pull request.
            if await self._judge(run, proposal, project, spec, sound=True):
                return await self._blocked(run, proposal)
            await builder.publish(deps, run, proposal, project)
            await review.settle(deps, run, "closed")
            return "closed"
        await self._judge(run, proposal, project, spec, sound=False, refused=True)
        await builder.fail(deps, run, proposal, f"the tests of {token_of(spec)} still fail")
        return "failed"

    async def _blocked(self, run: Run, proposal: Proposal) -> str:
        """The judge refused a change the truth would have let through (a rotten check):
        the agent cannot fix what is not in its change, and the run fails on it."""
        refused = next(j for j in reversed(self.trace.judged) if j.run == run.id)
        failed = next((command for command, verdict in refused.ran if verdict == "failed"), "")
        await builder.fail(self.deps, run, proposal, f"the check `{failed}` keeps failing")
        return "blocked"

    async def _judge(
        self,
        run: Run,
        proposal: Proposal,
        project: Project,
        spec: CellSpec,
        *,
        sound: bool,
        broken: bool = False,
        refused: bool = False,
        said: str = "",
        bare: bool = False,
    ) -> str:
        """Leave the agent's change in its worktree and hand it to Folio's judge and critic
        (``builder._check``): ``""`` when they let it through, else the next order.

        ``said``: the agent changed nothing and explains why (``Declined`` is raised).
        ``refused``: the truth says the judge must not let this change through.
        ``bare``: the agent names no check (the last version of a reworked change).
        """
        key = project.key
        files = () if said else self._files(key, spec)
        false_check = ""
        if sound and not broken and not said and not bare and self._draw(self.plan.false_checks):
            false_check = unsound_check_of(spec)
        named = (
            () if said or bare else tuple(c for c in (self._check_of(key, spec), false_check) if c)
        )
        breaks = "" if sound or broken or said else self._regression(key, spec, files)
        change = Change(
            files=files,
            named=named,
            sound=sound,
            broken=broken,
            breaks=breaks,
            false_check=false_check,
        )
        order = await self._hand_in(run, proposal, project, spec, change, said)
        if refused and not order:
            raise RuntimeError(f"the judge let through a change of run {run.id} whose tests fail")
        return order

    async def _rework(self, run: Run, proposal: Proposal, project: Project, spec: CellSpec) -> None:
        """:attr:`Plan.rework`: the versions of the change the judge refuses before the last.
        The first fails the project's tests, though the check the agent named for it (a test
        it wrote for that version) passes; the second fails that check. Each may lie in
        another folder than the one before."""
        draft = draft_check_of(spec)
        for version in range(1, REWORK_REFUSALS + 1):
            change = Change(
                files=self._files(project.key, spec),
                named=(draft,),
                sound=version > 1,
                false_check=draft if version > 1 else "",
            )
            if not await self._hand_in(run, proposal, project, spec, change, ""):
                raise RuntimeError(f"the judge let through version {version} of run {run.id}")

    def _files(self, project: str, spec: CellSpec) -> tuple[str, ...]:
        """Where the next version of a change of ``spec`` lies (one draw per plan that plants
        it: :attr:`Plan.elsewhere`, then :attr:`Plan.layouts`)."""
        version = self._versions.get((project, spec.key), 0)
        elsewhere = self._draw(self.plan.elsewhere)
        layout = self._agent_luck.choice(self.plan.layouts) if self.plan.layouts else ""
        return files_of(spec, version, elsewhere=elsewhere, layout=layout)

    async def _hand_in(
        self,
        run: Run,
        proposal: Proposal,
        project: Project,
        spec: CellSpec,
        change: Change,
        said: str,
    ) -> str:
        """One version of the agent's change, judged by ``builder._check`` and written down
        (:class:`Judgement`): ``""`` when the judge and the critic let it through."""
        key = project.key
        files, named = change.files, change.named
        self.workshop.trees[str(run.data["worktree"])] = change
        kept = tuple((c.command, c.trigger) for c in self.store.checks(key, states=("active",)))
        text = said or summary_of(spec, named)
        at = len(self.trace.moves)
        order = "unjudged"
        try:
            order = await builder._check(self.deps, run, proposal, project, self.briefs[key], text)
        finally:
            self.trace.judged.append(
                Judgement(
                    step=self.step,
                    run=run.id,
                    project=key,
                    cell=spec.key,
                    files=files,
                    named=named,
                    kept=kept,
                    ran=tuple(change.ran),
                    breaks=change.breaks,
                    passed=not order,
                    at=at,
                    false_check=change.false_check,
                )
            )
        if not order:
            # ``builder._execute``: the supervisor accepted the work; its summary is kept.
            self.store.save_run(run, summary=text[:6_000])
        return order

    def _draw(self, share: float) -> bool:
        """``True`` for ``share`` of the calls; no draw at all in a world without it, so a
        world that plants nothing of the kind meets the same luck as before."""
        return share > 0 and self._agent_luck.random() < share

    def _check_of(self, project: str, spec: CellSpec) -> str:
        """The check the cell's agent names: its own test file (renamed after a rot)."""
        return check_of(spec, self._versions.get((project, spec.key), 0))

    def _regression(self, project: str, spec: CellSpec, files: tuple[str, ...]) -> str:
        """The check of another kind of work in this change's folder that it breaks, or
        ``""``: of the changes whose tests fail, :attr:`Plan.regressions` break the
        behaviour the newest merged change of another cell in that folder proved."""
        if self.plan.regressions <= 0:
            return ""
        rotten = self.workshop.rotten.get(folder_of(self.names[project]), set())
        proven = self.trace.proven.get((project, oracles.change_folder(files)), {})
        others = [c for c, cell in proven.items() if cell != spec.key and c not in rotten]
        if not others or self._judge_luck.random() >= self.plan.regressions:
            return ""
        return others[-1]

    def _proved(self, run: str, project: str, spec: CellSpec) -> None:
        """A merged change of ``spec`` passed the check it named: remember it (and rot it,
        when the plan says this check's test file is renamed once it proved a change)."""
        judged = next(j for j in reversed(self.trace.judged) if j.run == run)
        proven = self.trace.proven.setdefault((project, oracles.change_folder(judged.files)), {})
        for command in judged.named:
            if (command, "passed") in judged.ran:
                proven.pop(command, None)
                proven[command] = spec.key
        if (project, spec.key) in self._rot:
            self._rot.discard((project, spec.key))
            folder = folder_of(self.names[project])
            self.workshop.rotten.setdefault(folder, set()).add(self._check_of(project, spec))
            self.trace.rotten[project] = tuple(sorted(self.workshop.rotten[folder]))
            self._versions[(project, spec.key)] = self._versions.get((project, spec.key), 0) + 1


# ------------------------------------------------------------------ names


def token_of(spec: CellSpec) -> str:
    """One word that names the cell's code: lessons about it are found by it."""
    return f"{spec.source}_{spec.kind}_{spec.level}"


def folder_of(name: str) -> str:
    """Where the project ``name`` lives in the world."""
    return f"/world/{name}"


def files_of(
    spec: CellSpec, version: int = 0, *, elsewhere: bool = False, layout: str = ""
) -> tuple[str, ...]:
    """The files a change of the cell touches: its module and its test file, in its source's
    folder, which every kind of work from that source shares, so their kept checks judge
    each other. ``elsewhere`` (or the layout ``kind``): two files in the folder of its kind
    of work instead. The other layouts: ``spread``, its module in its source's folder and
    its test under ``tests/`` (the change lives at the project's root); ``deep``, a file in
    its kind's folder and one in the folder beside it whose name starts with the kind's
    (``<kind>_helpers/``: the change lives in its source's folder, which a string prefix of
    the two folders is not); ``dot``, both in a folder whose name starts with a dot."""
    module, helpers = f"module_{spec.level}.py", f"helpers_{spec.level}.py"
    if elsewhere or layout == "kind":
        folder = f"{spec.source}/{spec.kind}"
        return (f"{folder}/{module}", f"{folder}/{helpers}")
    if layout == "spread":
        return (f"{spec.source}/{spec.kind}_{spec.level}.py", f"tests/{test_file(spec, version)}")
    if layout == "deep":
        return (
            f"{spec.source}/{spec.kind}/{module}",
            f"{spec.source}/{spec.kind}_helpers/{helpers}",
        )
    if layout == "dot":
        return (f".{spec.source}/{spec.kind}_{spec.level}.py", f".{test_file(spec, version)}")
    if layout not in ("", "source"):
        raise ValueError(f"no such layout: {layout}")
    return (f"{spec.source}/{spec.kind}_{spec.level}.py", test_file(spec, version))


def test_file(spec: CellSpec, version: int = 0) -> str:
    suffix = f"_v{version + 1}" if version else ""
    return f"{spec.source}/test_{spec.kind}_{spec.level}{suffix}.py"


def check_of(spec: CellSpec, version: int = 0) -> str:
    """The ``CHECK:`` command the cell's agent names: its own test file."""
    return f"pytest {test_file(spec, version)}"


def unsound_check_of(spec: CellSpec) -> str:
    """A check the cell's agent names though it does not hold (:attr:`Plan.false_checks`):
    a test file of its own that fails when Folio runs it again."""
    return f"pytest {spec.source}/test_{spec.kind}_{spec.level}_empty_input.py"


def draft_check_of(spec: CellSpec) -> str:
    """The check the agent names for the versions of a reworked change the judge refuses
    (:attr:`Plan.rework`): a test it wrote for its first version."""
    return f"pytest {spec.source}/test_{spec.kind}_{spec.level}_draft.py"


def summary_of(spec: CellSpec, named: tuple[str, ...]) -> str:
    """The agent's closing summary: what it changed, then one ``CHECK:`` line per check."""
    lines = [f"{token_of(spec)} now handles empty input, and a test covers it.", ""]
    return "\n".join(lines + [f"CHECK: {command}" for command in named])


#: The headings ``builder.compose_prompt`` puts over what the agent is shown.
TAUGHT: Final[str] = "## What earlier runs in this project taught"
ESTABLISHED: Final[str] = "## What earlier runs in this project established"
KEPT: Final[str] = "## Checks that proved earlier changes here (Dodaios runs them again)"


def prompt_lists(prompt: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """``(warnings, established entries, kept checks)`` as the coding agent's prompt shows
    them: the items under each of the three headings."""
    lines = prompt.split("\n")

    def under(heading: str) -> tuple[str, ...]:
        if heading not in lines:
            return ()
        found: list[str] = []
        for line in lines[lines.index(heading) + 1 :]:
            if line == "```" and not found:
                continue  # what earlier runs wrote stands in a fence
            if not line.startswith("- "):
                break
            found.append(line[2:])
        return tuple(found)

    return under(TAUGHT), under(ESTABLISHED), under(KEPT)


def title_of(spec: CellSpec, number: int) -> str:
    """A proposal's title: every proposal of a cell names its own item, unless the cell
    proposes the same thing again and again (``same_title``)."""
    title = f"Make the {token_of(spec)} module handle empty input"
    return title if spec.same_title else f"{title} (item {number})"


# ------------------------------------------------------------------ policies


def production(world: World) -> Choice | None:
    """Folio's own choice, exactly as its loop makes it."""
    return world.folio._next()


def run_world(plan: Plan, policy: Policy | None = None) -> Trace:
    return World(plan, policy).run()
