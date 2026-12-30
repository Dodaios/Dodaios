"""Folio's pass and the person's controls.

Nothing runs before the person opened the Folio page once and confirmed which
projects it looks after (``confirmed``): no git call, no GitHub read, no model
call. From then on one pass every :data:`TICK_S`:

1. read the projects again (:meth:`Folio.sync`, every ten minutes);
2. look at the runs in review (pull requests, local branches) and start the
   follow-up orders that came out of it; hold a pull request a coding agent
   opened by itself;
3. carry on runs an app restart interrupted;
4. count what the settled runs say (:meth:`Folio.learn`): which sources of
   proposals are rested, which of Folio's own goals are met or missed, which
   goal the record asks for next, and whether this week's question about a
   finished piece of work is due (:mod:`.worth`); at most once a day, also the
   learning round of Folio's own rules (:func:`.policy.learn`);
5. while not paused: ask a reviewer why a goal was missed when the counts
   cannot tell (:meth:`Folio.autopsies`), look for new work in one project
   (:meth:`Folio.scout`),
   then start the next run, one at a time: first what the person approved,
   then, in a project at mode 2 or 3, one start in five drawn by lot, else
   the proposal within the project's level that counts toward an open goal,
   and among those the kind of work Folio learns the most from (:mod:`.choice`).

The mode of a project decides how far a run goes (docs/folio.md). Mode 1 is
the default: a proposal waits until the person seals it.

Every run Folio starts by itself is written into its decision log with what it
could have started (:mod:`.decisions`); a later pass attaches how it ended.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from loguru import logger

from . import (
    activity,
    autopsy,
    builder,
    capabilities,
    capability,
    capacity,
    charter,
    checks,
    critic,
    decisions,
    explore,
    goals,
    lesson_worth,
    library,
    policy,
    record,
    research,
    review,
    scouts,
    signals,
    worth,
)
from .choice import Candidate, Choice, choose
from .context import META_CONFIRMED, META_HOLD_UNTIL, META_PAUSED, BuildError, Deps
from .store import (
    DB_NAME,
    PROPOSAL_OPEN,
    RUN_SETTLED,
    FolioStore,
    Goal,
    Project,
    Proposal,
    Run,
    end_key,
    new_id,
    now_ms,
)

TICK_S: Final[float] = 120.0
FIRST_TICK_S: Final[float] = 90.0
SYNC_EVERY_S: Final[float] = 600.0
SCOUT_EVERY_MS: Final[int] = 6 * 3_600_000
#: Proposals of one project that may wait at once; scouts stop above it.
MAX_OPEN_PROPOSALS: Final[int] = 8
#: Runs Folio starts by itself per project and day (what the person seals is not capped).
MAX_AUTO_RUNS_PER_DAY: Final[int] = 4
MODES: Final[tuple[int, ...]] = (1, 2, 3)
CHOICES: Final[tuple[str, ...]] = ("auto", "on", "off")
_DAY_MS: Final[int] = 86_400_000
#: The newest proposals and runs, over every project, the page gets. The runs a kind of
#: work names as its last ones and this window lacks come apart, as ``named_runs``
#: (:meth:`Folio._overview`): at most ``record.LAST_RUNS`` per kind of work.
PAGE_PROPOSALS: Final[int] = 300
PAGE_RUNS: Final[int] = 120
#: What only the detail of a run in work or in review reads. A settled run is an entry
#: of the history, which shows none of it, so the page does not carry it for one.
REVIEW_FACTS: Final[tuple[str, ...]] = ("head", "tests", "changed", "critic", "journal")

Publish = Callable[[Any], Awaitable[None]]

_current: Folio | None = None


def current() -> Folio | None:
    return _current


def _run_note(run: Run) -> str:
    """Why a run that has not merged stands where it is: Folio's note, else why its merge
    was refused. A merge ends the refusal: its entry says what the merge changed."""
    if run.note or run.state == "merged":
        return run.note
    return str(run.data.get("merge_refused") or "")


class Folio:
    def __init__(
        self,
        deps: Deps,
        *,
        library_projects: Callable[[], list[Any]],
        library_threads: Callable[[str], list[Any]],
        code_profile: Callable[[str], dict[str, Any]] = lambda repo: {},
        chat_threads: Callable[[], list[tuple[str, float, str]]] = lambda: [],
        team_talk: Callable[[str], Awaitable[list[str]]] = signals.team_talk,
        occupied_seats: Callable[[], set[str]] | None = None,
        publish: Publish | None = None,
        policy_round: Callable[[int], dict[str, Any] | None] | None = None,
    ) -> None:
        self.deps = deps
        #: The learning round of Folio's own rules (:func:`.policy.learn`), given the moment;
        #: ``None`` where nothing may change them (tests, a headless tool).
        self._policy_round = policy_round
        self.store = deps.store
        self._library_projects = library_projects
        self._library_threads = library_threads
        self._code_profile = code_profile
        self._team_talk = team_talk
        self._research = research.Research(deps, occupied_seats=occupied_seats)
        self._capabilities = capabilities.CapabilityMap(deps.store)
        #: Every run Folio chose by itself, with what it could have chosen (:mod:`.decisions`).
        self.decisions = decisions.DecisionLog(deps.store)
        self._research_task: asyncio.Task[None] | None = None
        self._research_project = ""
        self._research_wait = ""
        self._team_checked: dict[str, int] = {}
        #: The missed goals the last :meth:`learn` left for their reviewer, by goal id, each
        #: with the numbers it ends with and its case (:meth:`autopsies`).
        self._waiting: dict[str, tuple[Goal, dict[str, Any], autopsy.Case]] = {}
        #: Held, in a worker thread only, while goals are reviewed or a missed one ends: a
        #: discard's review and the pass's, or an autopsy's follow-up, never open two goals
        #: of one kind, and a waiting goal is left for its reviewer once.
        self._judging = threading.Lock()
        #: ``(folder, last moved, title)`` of the coding threads the app knows.
        self._chat_threads = chat_threads
        self._publish = publish
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._wake: asyncio.Event | None = None
        #: The running coding runs by run id (one build, plus follow-ups).
        self._runs: dict[str, asyncio.Task[None]] = {}
        self._side: set[asyncio.Task[Any]] = set()
        self._follow_ups: set[str] = set()
        self._synced = 0.0
        self._syncing = False
        self._sync_lock = asyncio.Lock()
        #: What the person asked coding agents lately, per project (thread titles).
        self._asked: dict[str, list[str]] = {}
        self._status: dict[str, Any] = {"at_ms": 0, "note": ""}
        #: One look for new work per project at a time.
        self._scouting: dict[str, asyncio.Lock] = {}
        self._change_pending = False
        deps.changed = self.changed

    # ------------------------------------------------------------ wiring

    def start(self) -> None:
        if self._task is not None:
            return
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:  # no loop (CLI, tests): tick() can still be called
            return
        self._task = self._loop.create_task(self._run())

    async def close(self) -> None:
        for task in (self._task, self._research_task, *self._runs.values(), *self._side):
            if task is not None and not task.done():
                task.cancel()
        if self._research_task is not None:
            await asyncio.gather(self._research_task, return_exceptions=True)
        self._task = None

    def kick(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _run(self) -> None:
        wake = self._wake = asyncio.Event()
        pause = FIRST_TICK_S
        while True:
            # A kick (the person confirmed, sealed or changed a mode) ends the wait early.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=pause)
            wake.clear()
            pause = TICK_S
            try:
                await self.tick()
            except Exception:  # noqa: BLE001  # broad-except: the pass loop; the next pass retries
                logger.opt(exception=True).warning("folio: pass failed")

    def changed(self) -> None:
        """Tell the window something changed (coalesced; safe from any thread)."""
        publish, loop = self._publish, self._loop
        if publish is None or loop is None or loop.is_closed() or self._change_pending:
            return
        self._change_pending = True

        def fire() -> None:
            self._change_pending = False
            from dodaios.core.events import FolioChanged

            self._spawn(publish(FolioChanged(source_layer="folio")))

        loop.call_soon_threadsafe(lambda: loop.call_later(0.4, fire))

    def _spawn(self, coro: Awaitable[Any]) -> None:
        async def guarded() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001  # broad-except: a side task never takes the pass down
                logger.opt(exception=True).warning("folio: a background step failed")

        task = asyncio.ensure_future(guarded())
        self._side.add(task)
        task.add_done_callback(self._side.discard)

    # ------------------------------------------------------------ state

    def confirmed(self) -> bool:
        return self.store.meta(META_CONFIRMED) == "1"

    def _after_first_visit(self) -> None:
        if not self.confirmed():
            raise BuildError("confirm on the page which projects to look after first")

    def paused(self) -> bool:
        return self.store.meta(META_PAUSED) == "1"

    def _busy(self) -> str:
        """The id of the build that is running now (follow-ups do not count)."""
        for run_id, task in self._runs.items():
            if not task.done() and run_id not in self._follow_ups:
                return run_id
        return ""

    def _merged_since(self, project: str, since_ms: int) -> tuple[list[Run], list[Proposal]]:
        """One project's runs merged after ``since_ms`` and their proposals, read from
        ``folio.db`` by end time over an index: what the question about worth may ask about,
        and nothing older."""
        runs = self.store.runs_ended(project, states=("merged",), after_ms=since_ms)
        wanted = dict.fromkeys(run.proposal for run in runs)
        return runs, [found for found in map(self.store.proposal, wanted) if found is not None]

    def _level(self, project: str) -> dict[str, Any]:
        """Blocking: the project's level, read from ``folio.db`` as the goals read it."""
        return capability.level(capability.last_runs(self.store, project))

    @staticmethod
    def needs_seal(
        proposal: Proposal,
        project: Project,
        level_now: int,
        rested: Collection[str] = (),
        resting_cells: Collection[record.CellKey] = (),
    ) -> bool:
        """Does this proposal wait for the person, whatever else is free?

        ``rested``: the sources Folio starts nothing from by itself right now.
        ``resting_cells``: the kinds of work it starts nothing of by itself right now.
        """
        if proposal.state != "proposed":
            return False
        if project.mode <= 1 or proposal.source in ("person", "signal"):
            return True
        if proposal.level > level_now or proposal.size == "large":
            return True
        if proposal.source in rested:
            return True
        if record.cell_of(proposal) in resting_cells:
            return True
        return not project.has_tests and proposal.dedupe != "test-setup"

    # ------------------------------------------------------------ learning

    def _learn(self, project: Project, stamp: int) -> bool:
        """Blocking: bring one project's rests, goals and lessons up to date. True when one
        changed."""
        rested = record.sync_rests(self.store, project.key, stamp)
        # With a reviewer, a miss the counts cannot explain waits for it (:meth:`autopsies`).
        waiting: list[goals.Waiting] | None = [] if self.deps.examine is not None else None
        with self._judging:
            changed = goals.review(self.store, project.key, stamp, waiting=waiting)
            for goal, result, window in waiting or ():
                if goal.id not in self._waiting:  # reviewed once, however often it was learned
                    self._waiting[goal.id] = (
                        goal,
                        result,
                        autopsy.case(self.store, goal, result, window),
                    )
        looked = lesson_worth.review(self.store, project.key, stamp)
        return changed or rested or looked

    def learn(self) -> bool:
        """Blocking: count what the settled runs say, for every project Folio looks after."""
        stamp = now_ms()
        changed = False
        self._waiting = {}
        # How each run Folio chose by itself ended goes into its decision log, whatever has
        # become of its project since: switched off, gone, quiet or blocked.
        self.decisions.settle()
        for project in self.store.projects(include_gone=True):
            if project.gone or project.choice == "off":
                changed = self._give_up(project, stamp) or changed
            elif project.enabled and not project.blocked:
                changed = self._learn(project, stamp) or changed
        changed = self._ask_worth(stamp) or changed
        changed = self._learn_rules(stamp) or changed
        if changed:
            self.changed()
        return changed

    def _settle_missed(self, goal: Goal, result: dict[str, Any], finding: autopsy.Finding) -> bool:
        """Blocking: end a missed goal with the cause its autopsy found. True when it ended."""
        with self._judging:
            goals.settle_missed(self.store, goal, finding, now_ms(), result=result)
        return goal.state == "missed"

    async def autopsies(self) -> bool:
        """Each missed goal the last :meth:`learn` left for its reviewer, because the counts
        could not explain it, gets one model call on a seat that built none of its runs
        (:mod:`.autopsy`). The goal ends with the cause only when the reviewer's quotes are in
        what Folio recorded, else as not examined. Nothing is read when no goal waits: the
        record was read by :meth:`learn`, which left each goal with its case; ending one
        reads only what a follow-up needs, from ``folio.db``. True when a goal ended."""
        waiting, self._waiting = self._waiting, {}
        ended = False
        for goal, result, found in waiting.values():
            finding = await autopsy.examine(found, self.deps.examine)
            ended = await asyncio.to_thread(self._settle_missed, goal, result, finding) or ended
        if ended:
            self.changed()
        return ended

    def _ask_worth(self, stamp: int) -> bool:
        """Blocking: end the question about worth whose time is up, and ask this week's if
        one is due (:func:`.worth.step`). True when one was asked or ended."""
        looked_after = worth.looked_after(self.store.projects())
        return worth.step(self.store, looked_after, self._merged_since, stamp)

    def _learn_rules(self, stamp: int) -> bool:
        """Blocking: the learning round of Folio's rules, when one is due. True when a value
        moved (let in, taken back, kept or proposed) or a kept value's check was recorded,
        which the page shows."""
        if self._policy_round is None:
            return False
        try:
            report = self._policy_round(stamp)
        except Exception:  # noqa: BLE001  # broad-except: a failed round changes nothing; the next one runs again
            logger.opt(exception=True).warning("folio: the learning round of its rules failed")
            return False
        if not report:
            return False
        moved = [*report.get("checked", ()), *report.get("decided", ())]
        return any(r.get("outcome") != "proposed" for r in moved) or bool(report.get("proposed"))

    def _give_up(self, project: Project, stamp: int) -> bool:
        """Blocking: a project that is gone or switched off fills no window any more, so its
        open goals end as given up. True when one did."""
        if not self.store.goals(project.key, states=("open",), limit=1):
            return False
        code = "project_gone" if project.gone else "project_off"
        return goals.give_up(self.store, project.key, code, stamp)

    # ------------------------------------------------------------ projects

    def _read_library(self) -> None:
        """Blocking: read every library project's repository and activity into the store."""
        store = self.store
        repos, plain = library.group(
            library.entries(self._library_projects()), self._library_threads
        )
        library.add_chat_threads(repos, self._chat_threads())
        keep: set[str] = set()
        for entry in plain:
            key = activity.key_for(entry.path)
            keep.add(key)
            quiet = activity.Activity(opened_days_ago=activity.days_since(entry.opened))
            store.sync_project(
                key,
                folder=entry.path,
                name=entry.name,
                repo="",
                active=False,
                activity=quiet.to_json(),
                blocked=self.deps.say("blocked.not_git"),
                has_tests=False,
            )
        read = library.read_all(repos)
        active = activity.choose({key: facts.activity.score for key, (_r, facts) in read.items()})
        for key, (found, facts) in read.items():
            keep.add(key)
            store.sync_project(
                key,
                folder=found.root,
                name=found.name or Path(found.root).name,
                repo=facts.repo,
                active=key in active and facts.has_commit,
                activity=facts.activity.to_json(),
                blocked="" if facts.has_commit else self.deps.say("blocked.no_commit"),
                has_tests=facts.has_tests,
            )
            self._asked[key] = found.last_asked()
        store.mark_gone(keep)

    async def sync(self) -> None:
        async with self._sync_lock:
            await asyncio.to_thread(self._read_library)
            self._synced = time.monotonic()
        self.changed()

    async def set_project(
        self, key: str, *, choice: str | None = None, mode: int | None = None
    ) -> dict[str, Any]:
        if choice is not None and choice not in CHOICES:
            raise BuildError("choice must be auto, on or off")
        if mode is not None and mode not in MODES:
            raise BuildError("mode must be 1, 2 or 3")

        def write() -> dict[str, Any] | None:
            project = self.store.set_project(key, choice=choice, mode=mode)
            return self.project_json(project) if project is not None else None

        shown = await asyncio.to_thread(write)
        if choice == "off" and self._research_project == key:
            self._yield_research()
        if shown is None:
            raise BuildError("no such project")
        self.changed()
        self.kick()
        return shown

    async def confirm(self) -> None:
        await asyncio.to_thread(self.store.set_meta, META_CONFIRMED, "1")
        self.changed()
        self.kick()

    async def pause(self, value: bool) -> None:
        def write() -> None:
            self.store.set_meta(META_PAUSED, "1" if value else "0")
            if not value:
                self.store.set_meta(META_HOLD_UNTIL, "0")

        await asyncio.to_thread(write)
        if value:
            self._yield_research()
        self.changed()
        self.kick()

    # ------------------------------------------------------------ proposals

    def _store_found(self, project: Project, found: list[Proposal], room: int) -> int:
        added = 0
        for proposal in found:
            if added >= room:
                break
            if self.store.add_proposal(proposal) is not None:
                added += 1
        return added

    async def scout(self, project: Project, *, force: bool = False) -> int:
        """Look for new work in one project; how many proposals were added.

        One look per project at a time: a second one waits, and then sees what
        the first proposed, so the same idea is not written twice.
        """
        async with self._scouting.setdefault(project.key, asyncio.Lock()):
            if force and project.enabled:
                self.store.set_meta(f"research.last.{project.key}", "-1")
                self.store.set_meta(f"research.empty.{project.key}", "")
            return await self._scout(project)

    async def _scout(self, project: Project) -> int:
        deps, store = self.deps, self.store
        project = store.project(project.key) or project
        stamp = now_ms()
        waiting = len(store.proposals(project=project.key, states=("proposed", "queued")))
        room = MAX_OPEN_PROPOSALS - waiting
        store.set_project(project.key, scouted_ms=stamp)
        if room <= 0 or project.blocked:
            return 0
        found: list[Proposal] = []
        if not project.has_tests:
            found.append(scouts.test_setup(project=project.key, say=deps.say))
        host = deps.host() if project.repo else None
        if host is not None:
            try:
                snap = await asyncio.to_thread(host.snapshot, project.repo)
                login = await asyncio.to_thread(host.login)
                found += scouts.issues(
                    snap,
                    project=project.key,
                    repo=project.repo,
                    login=login,
                    profile=self._code_profile(project.repo),
                    has_tests=project.has_tests,
                    say=deps.say,
                )
            except Exception as exc:  # noqa: BLE001  # broad-except: GitHub not answering: the other scouts still run
                logger.info("folio: issues of {} unreadable ({})", project.repo, type(exc).__name__)
        found += await asyncio.to_thread(
            scouts.untested, project.folder, project=project.key, say=deps.say
        )
        found += await asyncio.to_thread(
            scouts.todos, project.folder, project=project.key, say=deps.say
        )
        added = self._store_found(project, found, room)
        if added:
            self.changed()
        return added

    def _yield_research(self) -> None:
        if self._research_task and not self._research_task.done():
            self._research_task.cancel()

    def _schedule_research(self) -> None:
        if self._research_task and not self._research_task.done():
            return
        if self._runs:
            self._research_wait = "capacity"
            return
        stamp = now_ms()
        eligible = [
            p
            for p in self.store.projects()
            if p.enabled
            and not p.blocked
            and int(self.store.meta(f"research.retry.{p.key}", "0")) <= stamp
        ]
        if not eligible:
            self._research_wait = "retry"
            return
        project = min(eligible, key=lambda p: int(self.store.meta(f"research.last.{p.key}", "0")))
        self.store.set_meta(f"research.last.{project.key}", str(stamp))
        self._research_project = project.key
        self._research_wait = ""
        self._research_task = asyncio.create_task(self._research_step(project))

    async def _research_step(self, project: Project) -> None:
        async def team() -> list[str]:
            if now_ms() - self._team_checked.get(project.key, 0) < _DAY_MS:
                return []
            self._team_checked[project.key] = now_ms()
            return await self._team_talk(project.repo.rpartition("/")[2] or project.name)

        waiting = self.store.proposals(project=project.key, states=("proposed", "queued"))

        async def step() -> None:
            # One model step per pass: a round of the capability map, or else research.
            if not await self._capabilities.step(project, self._research.ask):
                await self._research.step(
                    project,
                    self._asked.get(project.key, []),
                    room=MAX_OPEN_PROPOSALS - len(waiting),
                    team=team,
                )
            # In the same slot, after either: the charter this project lacks, or an
            # amendment that is due.
            await charter.step(
                self.store.path,
                project,
                self.deps.config(),
                occupied_seats=self._research.occupied_seats,
            )

        work = asyncio.create_task(step())
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=1)
                if self._runs or self.paused():
                    self._research_wait = "capacity"
                    return
            await work
            self.store.set_meta(f"research.failures.{project.key}", "0")
        except capacity.ForegroundActive:
            logger.debug("folio: research yielded its seat to the foreground")
            self._research_wait = "capacity"
        except Exception as exc:  # noqa: BLE001  # broad-except: keep the checkpoint and back off
            failures = min(7, int(self.store.meta(f"research.failures.{project.key}", "0")) + 1)
            self.store.set_meta(f"research.failures.{project.key}", str(failures))
            self.store.set_meta(
                f"research.retry.{project.key}", str(now_ms() + 60_000 * 2**failures)
            )
            self._research_wait = "retry"
            logger.info("folio: research deferred ({})", type(exc).__name__)
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            self._research_project = ""
            self.changed()

    async def add_proposal(self, project_key: str, title: str, prompt: str) -> dict[str, Any]:
        """An idea the person typed in. It waits for their seal; the critic answers first."""
        self._after_first_visit()
        title, prompt = " ".join(title.split())[:120], prompt.strip()[:4_000]
        if not title or not prompt:
            raise BuildError("an idea needs a title and what should be done")

        def write() -> tuple[Proposal, Project, dict[str, Any]]:
            project = self.store.project(project_key)
            if project is None or project.gone:
                raise BuildError("no such project")
            proposal = self.store.add_proposal(
                Proposal(
                    id=new_id(),
                    project=project.key,
                    source="person",
                    kind="feature",
                    title=title,
                    prompt=prompt,
                    why=self.deps.say("scout.person_why"),
                )
            )
            if proposal is None:
                raise BuildError("this idea is already there")
            level_now = self._level(project.key)["now"]
            return proposal, project, self.proposal_json(proposal, project, level_now)

        proposal, project, shown = await asyncio.to_thread(write)
        self._spawn(self._critique(proposal, project))
        self.changed()
        return shown

    async def _critique(self, proposal: Proposal, project: Project) -> None:
        from .words import lang_of

        deps = self.deps
        brief = await asyncio.to_thread(deps.brief, project.folder, project.repo)
        verdict = await explore.critique(
            deps.config(),
            language=lang_of(deps.config()),
            brief=brief.render(),
            title=proposal.title,
            prompt=proposal.prompt,
        )
        if verdict:
            self.store.update_proposal(proposal.id, **verdict)
            self.changed()

    async def seal(self, proposal_id: str) -> None:
        def write() -> None:
            proposal = self.store.proposal(proposal_id)
            if proposal is None or proposal.state != "proposed":
                raise BuildError("this proposal is not waiting for approval")
            self.store.update_proposal(proposal_id, state="queued", sealed=True, note="")

        await asyncio.to_thread(write)
        self.changed()
        self.kick()

    async def discard(self, proposal_id: str, note: str = "") -> None:
        def write() -> None:
            proposal = self.store.proposal(proposal_id)
            if proposal is None or proposal.state not in ("proposed", "queued"):
                raise BuildError("this proposal cannot be discarded now")
            self.store.update_proposal(proposal_id, state="discarded", note=note.strip()[:300])
            project = self.store.project(proposal.project)
            if project is not None:
                # A discard counts against the proposal's source: the page says so at once.
                self._learn(project, now_ms())

        await asyncio.to_thread(write)
        self.changed()

    # ------------------------------------------------------------ was it worth it

    async def answer_worth(self, question: str, said: str, note: str = "") -> dict[str, Any]:
        """The person's answer to the question about a finished piece of work: ``worth`` or
        ``not_worth``, and their sentence, kept word for word. :class:`.worth.Refused`, with
        its code, when it cannot be taken."""

        def write() -> dict[str, Any]:
            stamp = now_ms()
            worth.answer(self.store, question, said, note, stamp)
            return self._worth_json(stamp, self.store.projects())

        shown = await asyncio.to_thread(write)
        self.changed()
        return shown

    async def ask_worth(self, on: bool) -> dict[str, Any]:
        """The person's switch for the question. Off, nothing is asked and an open question
        ends unanswered; nothing else changes."""

        def write() -> dict[str, Any]:
            stamp = now_ms()
            worth.set_asking(self.store, on, stamp)
            return self._worth_json(stamp, self.store.projects())

        shown = await asyncio.to_thread(write)
        self.changed()
        return shown

    def _worth_json(self, stamp: int, projects: Collection[Project]) -> dict[str, Any]:
        """The question about worth as the page gets it, held back for the projects the page
        shows (:func:`.worth.looked_after`): one builder for ``GET /api/folio`` and for the
        answer to a ``POST /api/folio/worth``, so the two never disagree."""
        looked_after = {p.key for p in worth.looked_after(projects)}
        return worth.page(self.store, stamp, looked_after)

    # ------------------------------------------------------------ runs

    def _launch(self, run: Run, *, first: str = "") -> None:
        if first:
            self._follow_ups.add(run.id)
        task = asyncio.ensure_future(builder.execute(self.deps, run.id, first=first))
        self._runs[run.id] = task

        def done(_task: asyncio.Task[None]) -> None:
            self._runs.pop(run.id, None)
            self._follow_ups.discard(run.id)
            self.kick()

        task.add_done_callback(done)

    def _begin(
        self, proposal: Proposal, project: Project, why: str = "", *, explored: bool = False
    ) -> Run:
        run = self.store.open_run(proposal, project.mode)
        if explored:
            # Drawn by lot (choice.py): the run says so, so it can be told apart later.
            self.store.save_run(run, explored=True)
        self.store.update_proposal(proposal.id, state="running", run=run.id)
        if why:
            self.store.write(run.id, "choice", why)
        self._yield_research()
        self._launch(run)
        self.changed()
        return run

    def _follow_up(self, run: Run, order: str) -> None:
        """An order for a run that is in review: back to the coding agent."""
        if run.id in self._runs:
            return
        self.store.save_run(run, state="building", stage="coding", critic_done=False)
        self.store.update_proposal(run.proposal, state="running")
        self._launch(run, first=order)
        self.changed()

    def _free(self, project: Project, place: int, stamp: int) -> list[Candidate]:
        """The proposals of one project Folio may start by itself right now."""
        store = self.store
        if project.mode < 2:
            return []
        if store.runs_since(stamp - _DAY_MS, project=project.key) >= MAX_AUTO_RUNS_PER_DAY:
            return []
        # Everything it decides by is read from folio.db, bounded by what each rule reads:
        # every proposal waiting now, the level's last runs, the rests, and of each kind of
        # work among them its counts and newest runs (record.cells).
        waiting = [
            p
            for p in store.proposals(project=project.key, states=("proposed",), limit=None)
            if not p.dedupe.startswith("idea:")
        ]
        level_now = int(self._level(project.key)["now"])
        rested = record.resting(store, project.key, stamp)
        cells = record.cells(store, project.key, {record.cell_of(p) for p in waiting})
        resting_cells = record.resting_cells(cells, stamp)
        return [
            Candidate(p, project, cells.get(record.cell_of(p)), place)
            for p in waiting
            if not self.needs_seal(p, project, level_now, rested, resting_cells)
        ]

    def _next(self) -> Choice | None:
        """What to start now: what the person sealed, else by lot, else what an open goal
        needs, else what Folio learns the most from (:mod:`.choice`)."""
        store = self.store
        projects = {p.key: p for p in store.projects() if p.enabled and not p.blocked}
        sealed = [
            proposal
            for key in projects
            for proposal in store.proposals(project=key, states=("queued",), limit=None)
        ]
        if sealed:
            first = min(sealed, key=end_key)
            return Choice(first, projects[first.project], "sealed")
        stamp = now_ms()
        free = [
            candidate
            for place, project in enumerate(projects.values())
            for candidate in self._free(project, place, stamp)
        ]
        if not free:
            return None
        open_goals = [
            goal
            for key in dict.fromkeys(c.project.key for c in free)
            for goal in store.goals(key, states=("open",))
        ]
        # The lot is seeded with the number of runs opened so far: the same record draws
        # the same way.
        seed = store.runs_since(0)
        chosen = choose(free, goals=open_goals, now=stamp, seed=seed)
        if chosen is None:
            return None
        # Everything the rule read, as it read it: the decision log keeps it (decisions.py).
        return replace(chosen, among=tuple(free), goals=tuple(open_goals), at_ms=stamp, seed=seed)

    async def changes(self, run_id: str, text: str) -> None:
        run = self.store.run(run_id)
        text = text.strip()[:4_000]
        if run is None or run.state != "review":
            raise BuildError("this run is not waiting for a review")
        if not text:
            raise BuildError("say what should change")
        if not run.data.get("session_id"):
            raise BuildError("the coding thread of this run is gone")
        builder._note(self.deps, run, "review", self.deps.say("journal.changes_asked"))
        self._follow_up(
            run,
            "The owner of this repository reviewed your change and asks for this:\n\n"
            f"{text}\n\n"
            "Do all of it on this branch, run the checks again, commit, and end with the summary.",
        )

    async def approve(self, run_id: str, head: str = "") -> str:
        run = self.store.run(run_id)
        if run is None:
            raise BuildError("no such run")
        waits = await review.approve(self.deps, run, head)
        self.changed()
        return self.deps.say(f"note.{waits}") if waits else ""

    async def reject(self, run_id: str) -> None:
        run = self.store.run(run_id)
        if run is None or run.state not in ("review", "building"):
            raise BuildError("this run cannot be rejected now")
        if run.state == "building":
            await self.stop(run_id)
            return
        await review.reject(self.deps, run)
        self.changed()

    async def stop(self, run_id: str) -> None:
        run = self.store.run(run_id)
        if run is None or run.state != "building":
            raise BuildError("this run is not working")
        self.deps.stopping.add(run_id)
        if run_id not in self._runs:
            proposal = self.store.proposal(run.proposal)
            if proposal is not None:
                await builder.hold(self.deps, run, proposal, "stopped")
            self.deps.stopping.discard(run_id)
        self.changed()

    async def diff(self, run_id: str) -> dict[str, Any]:
        run = self.store.run(run_id)
        if run is None:
            raise BuildError("no such run")
        return await asyncio.to_thread(review.diff, run)

    async def scout_now(self, project_key: str) -> int:
        self._after_first_visit()
        project = self.store.project(project_key)
        if project is None or project.gone:
            raise BuildError("no such project")
        count = await self.scout(project, force=True)
        self.kick()
        return count

    # ------------------------------------------------------------ one pass

    async def tick(self) -> dict[str, Any]:
        summary = await self._tick()
        key = str(summary.get("key") or "")
        # The page shows the status in the person's language; ``note`` is for logs and tests.
        self._status = {"at_ms": now_ms(), "note": self.deps.say(f"status.{key}") if key else ""}
        return summary

    def _status_json(self) -> dict[str, Any]:
        """The status line: when the last pass was, and what is being built now."""
        running, seat = "", ""
        run = self.store.run(self._busy()) if self._busy() else None
        if run is not None:
            proposal = self.store.proposal(run.proposal)
            running = proposal.title if proposal is not None else run.id
            seat = str(run.data.get("agent") or "")
        return {**self._status, "running": running, "seat": seat}

    async def _tick(self) -> dict[str, Any]:
        store, deps = self.store, self.deps
        if not self.confirmed():
            return {"note": "waiting for the person's first visit", "key": ""}
        if time.monotonic() - self._synced > SYNC_EVERY_S:
            await self.sync()
        for run_id, order in await review.watch(deps):
            run = store.run(run_id)
            if run is not None:
                self._follow_up(run, order)
        for run in store.runs(states=("building",), limit=20):
            if run.id not in self._runs:
                self._launch(run)  # an app restart interrupted it: carry on
            else:
                try:
                    await review.hold_building(deps, run)
                except Exception as exc:  # noqa: BLE001  # broad-except: GitHub not answering: the next pass looks again
                    logger.debug("folio: could not look for a pull request ({})", exc)
        await asyncio.to_thread(self.learn)
        if self.paused():
            return {"note": "paused", "key": "paused"}
        await self.autopsies()
        hold_until = store.meta(META_HOLD_UNTIL, "0")
        if hold_until.isdigit() and int(hold_until) > now_ms():
            return {"note": "holding after a usage limit or a missing seat", "key": "holding"}
        stamp = now_ms()
        due = [
            p
            for p in store.projects()
            if p.enabled and not p.blocked and stamp - p.scouted_ms >= SCOUT_EVERY_MS
        ]
        if due:
            await self.scout(min(due, key=lambda p: p.scouted_ms))
        if self._busy():
            return {"note": "a run is working", "key": ""}
        # Its reads are bounded by what each rule reads, and off the loop all the same.
        chosen = await asyncio.to_thread(self._next)
        if chosen is None:
            self._schedule_research()
            return {"note": "nothing to start", "key": "idle"}
        why = deps.say(f"choice.{chosen.reason}", **chosen.fields)
        run = self._begin(chosen.proposal, chosen.project, why, explored=chosen.explored)
        # Folio's own choice is written down with what it could have chosen; a seal is not.
        self.decisions.record(chosen, run)
        return {"note": f"started {run.id}", "key": ""}

    # ------------------------------------------------------------ the page

    def project_json(self, project: Project) -> dict[str, Any]:
        counts = {"proposed": 0, "running": 0, "review": 0, "merged": 0, "failed": 0}
        for proposal in self.store.proposals(project=project.key, limit=400):
            state = "proposed" if proposal.state == "queued" else proposal.state
            if state in counts:
                counts[state] += 1
        act = {"commits_14d": 0, "threads_14d": 0, "opened_days_ago": None, "score": 0}
        act.update(project.activity)
        return {
            "key": project.key,
            "name": project.name,
            "folder": project.folder,
            "repo": project.repo,
            "host": project.host,
            "enabled": project.enabled,
            "choice": project.choice,
            "active": project.active,
            "activity": act,
            "mode": project.mode,
            "level": self._level(project.key),
            "blocked": project.blocked,
            "counts": counts,
        }

    def proposal_json(
        self,
        proposal: Proposal,
        project: Project | None,
        level_now: int,
        rested: Collection[str] = (),
        resting_cells: Collection[record.CellKey] = (),
    ) -> dict[str, Any]:
        waits = project is not None and self.needs_seal(
            proposal, project, level_now, rested, resting_cells
        )
        # In a mode that starts work by itself, a rested source is why this one does not.
        resting = project is not None and project.mode >= 2 and proposal.source in rested
        return {
            "id": proposal.id,
            "project": proposal.project,
            "source": proposal.source,
            "kind": proposal.kind,
            "title": proposal.title,
            "why": proposal.why,
            "prompt": proposal.prompt,
            "hypothesis": proposal.hypothesis,
            "measure": proposal.measure,
            "objection": proposal.objection,
            "size": proposal.size,
            "level": proposal.level,
            "evidence": proposal.evidence,
            "state": proposal.state,
            "needs_seal": waits,
            "rested": resting and proposal.state == "proposed",
            "note": proposal.note,
            "run": proposal.run,
            "created_ms": proposal.created_ms,
            "updated_ms": proposal.updated_ms,
        }

    def run_json(self, run: Run) -> dict[str, Any]:
        """A run as the page reads it. A settled run is an entry of the history: it comes
        without the journal and the review facts (:data:`REVIEW_FACTS`), and its journal
        is not read."""
        data = run.data
        shown = {
            "id": run.id,
            "proposal": run.proposal,
            "project": run.project,
            "mode": run.mode,
            "state": run.state,
            "stage": run.stage,
            "branch": str(data.get("branch") or ""),
            "host": "github" if data.get("host") == "github" else "local",
            "pr": data.get("pr") if isinstance(data.get("pr"), dict) else None,
            "thread": str(data.get("session_id") or ""),
            "provider": str(data.get("agent") or data.get("provider") or ""),
            # The coding CLI's id ("codex", "claude-code"), so the page can draw its mark.
            "agent_id": str(data.get("provider") or ""),
            "nudges": int(data.get("nudges") or 0),
            "summary": str(data.get("summary") or ""),
            "started_ms": run.started_ms,
            "updated_ms": run.updated_ms,
            "note": _run_note(run),
        }
        if run.state in RUN_SETTLED:
            return shown
        judged = data.get("critic")
        verdict: dict[str, Any] = judged if isinstance(judged, dict) else {}
        facts = {
            "head": review._seen(run),
            "tests": str(data.get("tests") or ""),
            "changed": [str(path) for path in data.get("changed") or []],
            "critic": {
                "verdict": str(verdict.get("verdict") or ""),
                "findings": [str(f) for f in verdict.get("findings") or []],
            },
            "journal": self.store.journal(run.id),
        }
        return {**shown, **facts}

    async def overview(self) -> dict[str, Any]:
        """The page. It never waits for the library to be read: a first visit starts
        the reading and says so (``syncing``); the window reloads when it is done."""
        if (not self._synced or (not self.confirmed() and self._stale())) and not self._syncing:
            self._syncing = True

            async def read() -> None:
                try:
                    await self.sync()
                finally:
                    self._syncing = False
                    self.changed()

            self._spawn(read())
        page = await asyncio.to_thread(self._overview)
        page["syncing"] = self._syncing
        return page

    def _stale(self) -> bool:
        return time.monotonic() - self._synced > SYNC_EVERY_S

    def _learned(self, project: Project, stamp: int) -> dict[str, Any]:
        """What Folio knows about its work in one project, read for the page."""
        store = self.store
        proposals = store.proposals(project=project.key, limit=record.PROPOSALS_READ)
        rests = record.resting(store, project.key, stamp)
        # The kinds of work as the choice reads them (record.cells), so what the page marks
        # (mastered, losing, resting, which proposal waits) is what Folio decides by.
        cells = record.cells(store, project.key)
        known = record.to_json(cells, proposals, rests, stamp)
        # The runs a kind of work names as its last ones: the page names and opens each of
        # them, however far back in the history it lies, by the title of its work.
        named = {run for cell in cells.values() for run in cell.runs[: record.LAST_RUNS]}
        runs = store.runs(project=project.key, ids=named, limit=len(named)) if named else []
        works = {run.proposal for run in runs}
        titles = {
            p.id: p.title for p in store.proposals(project=project.key, ids=works, limit=len(works))
        }
        return {
            "level": int(self._level(project.key)["now"]),
            "rested": frozenset(rests),
            "resting_cells": record.resting_cells(cells, stamp),
            "record": {
                "project": project.key,
                **known,
                "worth": worth.counts(self.store, project.key, stamp),
            },
            "goals": goals.page(store, project.key),
            "named_runs": [(run, titles.get(run.proposal, "")) for run in runs],
        }

    def _overview(self) -> dict[str, Any]:
        store = self.store
        projects = store.projects()
        by_key = {p.key: p for p in projects}
        stamp = now_ms()
        learned = {p.key: self._learned(p, stamp) for p in projects if p.enabled}
        # The newest of everything: the list, its history a whole slice of the newest runs.
        proposals = store.proposals(limit=PAGE_PROPOSALS)
        proposals.sort(key=lambda p: (p.state not in PROPOSAL_OPEN, -p.updated_ms))
        runs = store.runs(limit=PAGE_RUNS)
        runs.sort(key=lambda r: (r.state in RUN_SETTLED, -r.updated_ms))
        # Apart from it, the runs a kind of work names that the window lacks: settled runs,
        # each as its entry of the history with the title of its work. The list does not
        # show them; a kind of work's detail opens them.
        held = {run.id for run in runs}
        named = [
            {**self.run_json(run), "title": title}
            for known in learned.values()
            for run, title in known["named_runs"]
            if run.id not in held
        ]

        def shown(proposal: Proposal) -> dict[str, Any]:
            known = learned.get(proposal.project, {})
            return self.proposal_json(
                proposal,
                by_key.get(proposal.project),
                known.get("level", 1),
                known.get("rested", ()),
                known.get("resting_cells", ()),
            )

        return {
            "paused": self.paused(),
            "first_visit": not self.confirmed(),
            "research_wait": self._research_wait,
            "investigations": [
                research.for_page(item)
                for project in projects
                if project.enabled
                for item in store.investigations(project.key)
            ],
            "status": self._status_json(),
            "projects": [self.project_json(p) for p in projects],
            "proposals": [shown(p) for p in proposals],
            "runs": [self.run_json(r) for r in runs],
            "named_runs": named,
            "checks": [checks.to_json(c) for c in store.checks()],
            "lessons": lesson_worth.page(
                store,
                store.lesson_rows(limit=lesson_worth.LISTED, archived=lesson_worth.ARCHIVED_LISTED),
            ),
            "record": [known["record"] for known in learned.values()],
            "goals": [goal for known in learned.values() for goal in known["goals"]],
            "capabilities": [self._capabilities.page(p.key) for p in projects if p.enabled],
            "worth": self._worth_json(stamp, projects),
        }


# ------------------------------------------------------------------ install


def _library_projects() -> list[Any]:
    from dodaios.agentic_ide import library

    return list(library.list_projects())


def _library_threads(project_id: str) -> list[Any]:
    from dodaios.agentic_ide import library

    return list(library.list_threads(project_id)) if project_id else []


def _install_rules(data_dir: Path) -> None:
    """Read the learned values of Folio's rules (the self-change registry's wiring usually
    did already). A file that cannot be read costs them, never the start."""
    if policy.installed() is not None:
        return
    try:
        policy.install(data_dir)
    except Exception:  # noqa: BLE001  # broad-except: learned values are an improvement; the fixed rules apply
        logger.opt(exception=True).warning("folio: learned rule values unreadable; defaults apply")
        policy.install(None)


def _rules_round(store: FolioStore, app_state: Any) -> Callable[[int], dict[str, Any] | None]:
    """The learning round of Folio's rules in the running app: through the self-change
    registry, and only while self-improvement runs and neither it nor Folio is stopped."""

    def run(stamp: int) -> dict[str, Any] | None:
        from dodaios import __version__
        from dodaios.self_change import current as registry_of_app

        service = getattr(app_state, "self_improvement", None)
        night = getattr(service, "night", None)
        stopped = night is None or bool(night.paused()) or store.meta(META_PAUSED) == "1"
        return policy.learn(store, registry_of_app(), now=stamp, app=__version__, stopped=stopped)

    return run


def install(
    data_dir: Path,
    config: Callable[[], Any],
    *,
    app_state: Any = None,
    publish: Publish | None = None,
) -> Folio:
    """Open ``folio.db`` and start the pass. Nothing else happens at boot."""
    global _current
    from dodaios.self_build.code import brief as brief_mod
    from dodaios.self_build.code import loop as code_loop
    from dodaios.self_build.code.store import DB_NAME as CODE_DB
    from dodaios.self_build.code.store import CodeStore

    from .github import Pulls
    from .supervisor import ChatThread, model_assessor

    store = FolioStore(Path(data_dir) / DB_NAME)
    code_store = CodeStore(Path(data_dir) / CODE_DB)
    _install_rules(Path(data_dir))
    github = code_loop._cached_github()

    def host() -> Any:
        api = github()
        return Pulls(api) if api is not None else None

    def brief(folder: str, repo: str) -> Any:
        return brief_mod.refresh(code_store, folder, repo=repo)[0]

    chat = code_loop._chat_from(app_state)

    def occupied() -> set[str]:
        return capacity.occupied(chat()) if app_state else set()

    async def examine(case: autopsy.Case) -> tuple[dict[str, Any] | None, str] | None:
        return await autopsy.ask(config(), case, occupied_seats=occupied)

    deps = Deps(
        store=store,
        config=config,
        thread=ChatThread(code_loop._chat_from(app_state)),
        host=host,
        seat=code_loop._seat,
        brief=brief,
        assess=model_assessor(config),
        review=critic.review,
        examine=examine,
    )

    def chat_threads() -> list[tuple[str, float, str]]:
        from dodaios.society.coding_threads import THREAD_SURFACE

        try:
            sessions = chat().store.list_sessions(limit=400, surface=THREAD_SURFACE)
        except Exception as exc:  # noqa: BLE001  # broad-except: no chat service here: git and the library still count
            logger.debug("folio: coding threads unreadable ({})", type(exc).__name__)
            return []
        return [
            (str(s.cwd or ""), max(s.updated_ms, s.last_message_ms) / 1000.0, str(s.title or ""))
            for s in sessions
        ]

    folio = Folio(
        deps,
        library_projects=_library_projects,
        library_threads=_library_threads,
        code_profile=code_store.profile,
        chat_threads=chat_threads,
        occupied_seats=occupied,
        publish=publish,
        policy_round=_rules_round(store, app_state),
    )
    folio.start()
    _current = folio
    return folio
