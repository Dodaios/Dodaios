"""Folio's pass and the person's controls.

Nothing runs before the person opened the Folio page once and confirmed which
projects it looks after (``confirmed``): no git call, no GitHub read, no model
call. From then on one pass every :data:`TICK_S`:

1. read the projects again (:meth:`Folio.sync`, every ten minutes);
2. look at the runs in review (pull requests, local branches) and start the
   follow-up orders that came out of it; hold a pull request a coding agent
   opened by itself;
3. carry on runs an app restart interrupted;
4. while not paused: look for new work in one project (:meth:`Folio.scout`),
   then start the next run, one at a time: first what the person approved,
   then, in a project at mode 2 or 3, a proposal within the project's level.

The mode of a project decides how far a run goes (docs/folio.md). Mode 1 is
the default: a proposal waits until the person seals it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final

from loguru import logger

from . import activity, builder, capability, checks, critic, explore, review, scouts, signals
from .context import META_CONFIRMED, META_HOLD_UNTIL, META_PAUSED, BuildError, Deps
from .store import (
    DB_NAME,
    PROPOSAL_OPEN,
    RUN_SETTLED,
    FolioStore,
    Project,
    Proposal,
    Run,
    new_id,
    now_ms,
)

TICK_S: Final[float] = 120.0
FIRST_TICK_S: Final[float] = 90.0
SYNC_EVERY_S: Final[float] = 600.0
SCOUT_EVERY_MS: Final[int] = 6 * 3_600_000
EXPLORE_EVERY_MS: Final[int] = 24 * 3_600_000
#: Proposals of one project that may wait at once; scouts stop above it.
MAX_OPEN_PROPOSALS: Final[int] = 8
#: Runs Folio starts by itself per project and day (what the person seals is not capped).
MAX_AUTO_RUNS_PER_DAY: Final[int] = 4
MODES: Final[tuple[int, ...]] = (1, 2, 3)
#: A coding thread in a worktree Folio made is Folio's work, not the person's.
FOLIO_WORKTREE: Final[str] = "/.worktrees/dodaios"
CHOICES: Final[tuple[str, ...]] = ("auto", "on", "off")
_SOURCE_ORDER: Final[dict[str, int]] = {"issue": 0, "scout": 1, "signal": 2, "idea": 3}
_DAY_MS: Final[int] = 86_400_000

Publish = Callable[[Any], Awaitable[None]]

_current: Folio | None = None


def current() -> Folio | None:
    return _current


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
        publish: Publish | None = None,
    ) -> None:
        self.deps = deps
        self.store = deps.store
        self._library_projects = library_projects
        self._library_threads = library_threads
        self._code_profile = code_profile
        self._team_talk = team_talk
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
        self._status: dict[str, Any] = {"at_ms": 0, "note": "", "running": "", "seat": ""}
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
        for task in (self._task, *self._runs.values(), *self._side):
            if task is not None and not task.done():
                task.cancel()
        self._task = None

    def kick(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _run(self) -> None:
        self._wake = asyncio.Event()
        await asyncio.sleep(FIRST_TICK_S)
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - the next pass retries
                logger.opt(exception=True).warning("folio: pass failed")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=TICK_S)
            except TimeoutError:  # the normal end of the wait: time for the next pass
                pass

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
            except Exception:  # noqa: BLE001 - a side task never takes the pass down
                logger.opt(exception=True).warning("folio: a background step failed")

        task = asyncio.ensure_future(guarded())
        self._side.add(task)
        task.add_done_callback(self._side.discard)

    # ------------------------------------------------------------ state

    def confirmed(self) -> bool:
        return self.store.meta(META_CONFIRMED) == "1"

    def paused(self) -> bool:
        return self.store.meta(META_PAUSED) == "1"

    def _busy(self) -> str:
        """The id of the build that is running now (follow-ups do not count)."""
        for run_id, task in self._runs.items():
            if not task.done() and run_id not in self._follow_ups:
                return run_id
        return ""

    def _level(self, project: str) -> dict[str, Any]:
        runs = self.store.runs(project=project, limit=200)
        proposals = {p.id: p for p in self.store.proposals(project=project, limit=400)}
        return capability.level(runs, proposals)

    @staticmethod
    def needs_seal(proposal: Proposal, project: Project, level_now: int) -> bool:
        """Does this proposal wait for the person, whatever else is free?"""
        if proposal.state != "proposed":
            return False
        if project.mode <= 1 or proposal.source in ("person", "signal"):
            return True
        if proposal.level > level_now or proposal.size == "large":
            return True
        return not project.has_tests and proposal.dedupe != "test-setup"

    # ------------------------------------------------------------ projects

    def _read_library(self) -> None:
        """Blocking: read every library project's repository and activity into the store."""
        from dodaios.self_build.code import commands, gitcmd
        from dodaios.self_build.code.intake import repo_of

        groups: dict[str, dict[str, Any]] = {}
        keep: set[str] = set()
        for item in self._library_projects():
            if getattr(item, "scratch", False) or getattr(item, "archived", False):
                continue
            path = str(getattr(item, "path", "") or "")
            if not path:
                continue
            root = activity.main_root(path) if Path(path).is_dir() else ""
            name = str(getattr(item, "name", "") or Path(path).name)
            if not root:
                key = activity.key_for(path)
                keep.add(key)
                self.store.sync_project(
                    key,
                    folder=path,
                    name=name,
                    repo="",
                    active=False,
                    activity=activity.Activity(
                        opened_days_ago=activity.days_since(
                            float(getattr(item, "last_opened_at", 0) or 0)
                        )
                    ).to_json(),
                    blocked=self.deps.say("blocked.not_git"),
                    has_tests=False,
                )
                continue
            group = groups.setdefault(root, {"name": "", "threads": [], "asked": [], "opened": 0.0})
            if not group["name"] or Path(path) == Path(root):
                group["name"] = name
            group["opened"] = max(group["opened"], float(getattr(item, "last_opened_at", 0) or 0))
            for thread in self._library_threads(str(getattr(item, "id", ""))):
                moved = float(getattr(thread, "updated_at", 0) or 0)
                group["threads"].append(moved)
                words = str(getattr(thread, "title", "") or getattr(thread, "preview", "") or "")
                if words.strip():
                    group["asked"].append((moved, " ".join(words.split())[:160]))
        self._count_chat_threads(groups)

        def one(item: tuple[str, dict[str, Any]]) -> tuple[str, Any]:
            root, group = item
            act = activity.read(root, threads=group["threads"], last_opened=group["opened"])
            has_commit = bool(gitcmd.out(["rev-parse", "--verify", "--quiet", "HEAD"], root))
            facts = (act, has_commit, repo_of(root), bool(commands.detect(root).get("test")))
            return activity.key_for(root), (root, group, facts)

        # Each repository costs a handful of git calls; a long library is read side by side.
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="folio-sync") as pool:
            read: dict[str, tuple[str, dict[str, Any], Any]] = dict(pool.map(one, groups.items()))
        active = activity.choose({key: found[2][0].score for key, found in read.items()})
        for key, (root, group, (act, has_commit, repo, has_tests)) in read.items():
            keep.add(key)
            self.store.sync_project(
                key,
                folder=root,
                name=group["name"] or Path(root).name,
                repo=repo,
                active=key in active and has_commit,
                activity=act.to_json(),
                blocked="" if has_commit else self.deps.say("blocked.no_commit"),
                has_tests=has_tests,
            )
            asked = sorted(group["asked"], reverse=True)[:20]
            self._asked[key] = [words for _moved, words in asked]
        self.store.mark_gone(keep)

    def _count_chat_threads(self, groups: dict[str, dict[str, Any]]) -> None:
        """Add the app's coding threads to the repositories they ran in.

        The threads are the best sign of real use. One that ran in a worktree
        counts for its repository; one Folio started itself does not count.
        """
        cutoff = time.time() - activity.DAYS * 86_400
        roots = {activity.norm(root): root for root in groups}
        resolved: dict[str, str] = {}
        for folder, moved, title in self._chat_threads():
            where = activity.norm(folder)
            if moved < cutoff or not where or FOLIO_WORKTREE in where:
                continue
            root = next(
                (
                    r
                    for known, r in roots.items()
                    if where == known or where.startswith(known + "/")
                ),
                "",
            )
            if not root:
                if where not in resolved and len(resolved) < 60:
                    found = activity.main_root(folder) if Path(folder).is_dir() else ""
                    resolved[where] = roots.get(activity.norm(found), "") if found else ""
                root = resolved.get(where, "")
            if not root:
                continue
            groups[root]["threads"].append(moved)
            if title.strip():
                groups[root]["asked"].append((moved, " ".join(title.split())[:160]))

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
        """Look for new work in one project; how many proposals were added."""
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
            except Exception as exc:  # noqa: BLE001 - GitHub not answering: the other scouts still run
                logger.info("folio: issues of {} unreadable ({})", project.repo, type(exc).__name__)
        found += await asyncio.to_thread(
            scouts.untested, project.folder, project=project.key, say=deps.say
        )
        found += await asyncio.to_thread(
            scouts.todos, project.folder, project=project.key, say=deps.say
        )
        added = self._store_found(project, found, room)
        if force or stamp - project.explored_ms >= EXPLORE_EVERY_MS:
            store.set_project(project.key, explored_ms=stamp)
            if added < room:
                added += await self._explore(project, room - added)
        if added:
            self.changed()
        return added

    async def _explore(self, project: Project, room: int) -> int:
        from .words import lang_of

        deps, store = self.deps, self.store
        try:
            brief = await asyncio.to_thread(deps.brief, project.folder, project.repo)
            known = [p.title for p in store.proposals(project=project.key, limit=60)]
            lessons = [row["text"] for row in store.lessons(project.key, limit=12)]
            ideas = await explore.ideas(
                deps.config(),
                project=project.key,
                language=lang_of(deps.config()),
                brief=brief.render(),
                threads=self._asked.get(project.key, []),
                lessons=lessons,
                known=known,
                team=await self._team_talk(project.repo.rpartition("/")[2] or project.name),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - no seat or no answer: the scouts' findings stand
            logger.info("folio: no ideas for {} ({})", project.name, type(exc).__name__)
            return 0
        return self._store_found(project, ideas, room)

    async def add_proposal(self, project_key: str, title: str, prompt: str) -> dict[str, Any]:
        """An idea the person typed in. It waits for their seal; the critic answers first."""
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

        await asyncio.to_thread(write)
        self.changed()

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

    def _begin(self, proposal: Proposal, project: Project) -> Run:
        run = self.store.open_run(proposal, project.mode)
        self.store.update_proposal(proposal.id, state="running", run=run.id)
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

    def _next(self) -> tuple[Proposal, Project] | None:
        store = self.store
        projects = {p.key: p for p in store.projects() if p.enabled and not p.blocked}
        for proposal in sorted(store.proposals(states=("queued",)), key=lambda p: p.updated_ms):
            project = projects.get(proposal.project)
            if project is not None:
                return proposal, project
        since = now_ms() - _DAY_MS
        for project in projects.values():
            if project.mode < 2:
                continue
            if store.runs_since(since, project=project.key) >= MAX_AUTO_RUNS_PER_DAY:
                continue
            level_now = self._level(project.key)["now"]
            free = [
                p
                for p in store.proposals(project=project.key, states=("proposed",))
                if not self.needs_seal(p, project, level_now)
            ]
            if free:
                free.sort(key=lambda p: (_SOURCE_ORDER.get(p.source, 9), p.created_ms))
                return free[0], project
        return None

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

    async def approve(self, run_id: str) -> str:
        run = self.store.run(run_id)
        if run is None:
            raise BuildError("no such run")
        note = await review.approve(self.deps, run)
        self.changed()
        return note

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
        project = self.store.project(project_key)
        if project is None or project.gone:
            raise BuildError("no such project")
        return await self.scout(project, force=True)

    # ------------------------------------------------------------ one pass

    async def tick(self) -> dict[str, Any]:
        summary = await self._tick()
        self._status = {
            "at_ms": now_ms(),
            "note": str(summary.get("note") or ""),
            "running": self._busy(),
            "seat": str(summary.get("seat") or ""),
        }
        return summary

    async def _tick(self) -> dict[str, Any]:
        store, deps = self.store, self.deps
        if not self.confirmed():
            return {"note": "waiting for the person's first visit"}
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
                except Exception as exc:  # noqa: BLE001 - GitHub not answering: the next pass looks again
                    logger.debug("folio: could not look for a pull request ({})", exc)
        if self.paused():
            return {"note": "paused"}
        hold_until = store.meta(META_HOLD_UNTIL, "0")
        if hold_until.isdigit() and int(hold_until) > now_ms():
            return {"note": "holding after a usage limit or a missing seat"}
        stamp = now_ms()
        due = [
            p
            for p in store.projects()
            if p.enabled and not p.blocked and stamp - p.scouted_ms >= SCOUT_EVERY_MS
        ]
        if due:
            await self.scout(min(due, key=lambda p: p.scouted_ms))
        if self._busy():
            return {"note": "a run is working"}
        chosen = self._next()
        if chosen is None:
            return {"note": "nothing to start"}
        proposal, project = chosen
        run = self._begin(proposal, project)
        return {"note": f"started {run.id}"}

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
        self, proposal: Proposal, project: Project | None, level_now: int
    ) -> dict[str, Any]:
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
            "needs_seal": project is not None and self.needs_seal(proposal, project, level_now),
            "note": proposal.note,
            "run": proposal.run,
            "created_ms": proposal.created_ms,
            "updated_ms": proposal.updated_ms,
        }

    def run_json(self, run: Run) -> dict[str, Any]:
        data = run.data
        judged = data.get("critic")
        verdict: dict[str, Any] = judged if isinstance(judged, dict) else {}
        return {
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
            "nudges": int(data.get("nudges") or 0),
            "tests": str(data.get("tests") or ""),
            "changed": [str(path) for path in data.get("changed") or []],
            "summary": str(data.get("summary") or ""),
            "critic": {
                "verdict": str(verdict.get("verdict") or ""),
                "findings": [str(f) for f in verdict.get("findings") or []],
            },
            "journal": self.store.journal(run.id),
            "started_ms": run.started_ms,
            "updated_ms": run.updated_ms,
            "note": run.note or str(data.get("merge_refused") or ""),
        }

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

    def _overview(self) -> dict[str, Any]:
        store = self.store
        projects = store.projects()
        by_key = {p.key: p for p in projects}
        levels = {p.key: self._level(p.key)["now"] for p in projects if p.enabled}
        proposals = store.proposals(limit=300)
        proposals.sort(key=lambda p: (p.state not in PROPOSAL_OPEN, -p.updated_ms))
        runs = store.runs(limit=120)
        runs.sort(key=lambda r: (r.state in RUN_SETTLED, -r.updated_ms))
        return {
            "paused": self.paused(),
            "first_visit": not self.confirmed(),
            "status": dict(self._status, running=self._busy()),
            "projects": [self.project_json(p) for p in projects],
            "proposals": [
                self.proposal_json(p, by_key.get(p.project), levels.get(p.project, 1))
                for p in proposals
            ],
            "runs": [self.run_json(r) for r in runs],
            "checks": [checks.to_json(c) for c in store.checks()],
            "lessons": store.lessons(limit=40),
        }


# ------------------------------------------------------------------ install


def _library_projects() -> list[Any]:
    from dodaios.agentic_ide import library

    return list(library.list_projects())


def _library_threads(project_id: str) -> list[Any]:
    from dodaios.agentic_ide import library

    return list(library.list_threads(project_id)) if project_id else []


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
    github = code_loop._cached_github()

    def host() -> Any:
        api = github()
        return Pulls(api) if api is not None else None

    def brief(folder: str, repo: str) -> Any:
        return brief_mod.refresh(code_store, folder, repo=repo)[0]

    deps = Deps(
        store=store,
        config=config,
        thread=ChatThread(code_loop._chat_from(app_state)),
        host=host,
        seat=code_loop._seat,
        brief=brief,
        assess=model_assessor(config),
        review=critic.review,
    )
    chat = code_loop._chat_from(app_state)

    def chat_threads() -> list[tuple[str, float, str]]:
        from dodaios.society.coding_threads import THREAD_SURFACE

        try:
            sessions = chat().store.list_sessions(limit=400, surface=THREAD_SURFACE)
        except Exception as exc:  # noqa: BLE001 - no chat service here: git and the library still count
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
        publish=publish,
    )
    folio.start()
    _current = folio
    return folio
