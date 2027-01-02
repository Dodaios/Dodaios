"""REST routes for the Agentic IDE's Git panel.

Endpoints (all under ``/api/agentic-ide/git``)::

    GET  /inspect             Branch, changes, ahead/behind, branches, worktrees
    GET  /changes             Changed files under a folder, with line counts
    GET  /diff                One file's change against the last commit
    GET  /file-stats          Added/removed line counts across working tree and named commits
    GET  /overview            A workspace's branches with merged-into, PR and CI state
    GET  /session-status      GitHub branch, pull request and CI status per pane
    GET  /done-gate           The agent done gate's last verdict per pane (local files only)
    GET  /thread-status       GitHub branch, pull request and CI status of an IDE thread
    GET  /thread-done-gate    The agent done gate's last verdict for an IDE thread
    POST /thread-status/batch Both of the above for many threads in one request
    GET  /branch/contents     A branch's own commits and changed files
    GET  /branch/diff         How a branch changed one file
    GET  /branch/editors      Where a branch's checkout can be opened on this computer
    POST /branch/open         Open a branch's checkout in the file manager or an editor
    GET  /github/repos        The person's GitHub repositories, for the one-time pick
    PUT  /github/binding      Remember which GitHub repository a workspace folder is
    GET  /github/linked       Which connected folder is which GitHub repository, and where
    POST /github/clone        Bring a GitHub repository onto this computer
    POST /playground          Create or open the offline Dodaios Playground repository
    POST /prepare             Git half of opening a workspace or an agent
    POST /commit              Stage everything and commit
    POST /push                Push the current branch (sets upstream once)
    POST /fetch               Fetch every remote
    POST /pull-request        Open a PR with the GitHub CLI
    POST /pull                Fast-forward a workspace's branch (or rebase it, when asked)
    POST /switch              Check out another branch in a workspace's folder
    POST /branch/push         Push a workspace's current branch, or a named one
    POST /branch/update       Fast-forward a branch to its upstream without switching to it
    POST /branch/delete       Delete a branch (asks again when its commits exist nowhere else)
    POST /branch/pull-request Open a PR with the GitHub connection (or the GitHub CLI)
    POST /merge               Merge a branch back into its target
    POST /worktrees/remove    Remove a linked worktree (asks again when dirty)
    POST /worktrees/prune     Forget worktrees deleted by hand

The older routes take the folder they work on — a workspace folder, a project
path or a worktree. The Git tab's own actions (pull, switch, ``/branch/*``) take
the id of an open workspace instead, so they can only ever act on a repository
the person has open. All of them run git in the anyio threadpool (plain ``def``
handlers), never on the event loop; the status routes the window polls use
their own capacity limiter instead (see "status polling" below). Loopback-only
like the rest of the IDE API.

A failed git call answers 422 with ``{"detail": {"message", "code"}}`` so the
UI can offer the follow-up it has for that code (``dirty`` → "remove anyway?").
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

import anyio
from anyio import CapacityLimiter
from anyio.lowlevel import RunVar
from anyio.to_thread import run_sync
from fastapi import APIRouter, HTTPException, Query, Request
from loguru import logger
from pydantic import BaseModel, Field, StrictBool

from dodaios.agentic_ide import (
    branch_contents,
    done_gate_status,
    folder_view,
    git_changes,
    git_ops,
    git_overview,
    github_clone,
    github_link,
    github_pulls,
    github_status,
    library,
    pane_changes,
    playground,
    scm,
)
from dodaios.agentic_ide.git_ops import GitError, PrepareMode
from dodaios.agentic_ide.session import Session, account_home, get_registry
from dodaios.agentic_ide.session_branches import PaneBranchRecord
from dodaios.agentic_ide.thread_folders import allowed_thread_folder
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.ui.web.surface_security import is_loopback_request
from dodaios.workspace import agents as workspace_agents
from dodaios.workspace.trust import ensure_trusted

router = APIRouter(prefix="/api/agentic-ide/git", tags=["agentic-ide-git"])

T = TypeVar("T")


def _open_folders(app_state: Any = None) -> list[str]:
    """Every folder something is running in: each workspace, each pane's own
    checkout (an agent's worktree) and the folder of every thread whose agent
    is working — none of them may be removed under it."""
    folders: list[str] = []
    for session in get_registry().sessions:
        folders.append(session.folder)
        folders.extend(pane.cwd(session.folder) for pane in session.terminals)
    folders.extend(_running_thread_folders(app_state))
    return folders


def _app_state(request: Request | None) -> Any:
    """The app's state, or None when a route runs without a request (tests, tools)."""
    app = getattr(request, "app", None)
    return getattr(app, "state", None)


def _running_thread_folders(app_state: Any) -> list[str]:
    """The folders of the threads with a turn running now.

    Only a service that already exists is asked: before the first thread
    request nothing of this process runs a thread.
    """
    service = getattr(app_state, "agent_chat", None) if app_state is not None else None
    if service is None:
        return []
    folders: list[str] = []
    try:
        for session_id in service.running_session_ids():
            row = service.store.get_session(session_id)
            if row is not None and row.cwd:
                folders.append(row.cwd)
    except Exception as exc:  # noqa: BLE001 — a guard must never break the git tab
        logger.warning("Git routes: running thread folders unreadable: {}", exc)
    return folders


def _fail(exc: GitError) -> HTTPException:
    return HTTPException(status_code=422, detail={"message": str(exc), "code": exc.code})


class FolderRequest(BaseModel):
    folder: str = Field(..., min_length=1, description="Folder inside the repository")


class PrepareRequest(FolderRequest):
    mode: PrepareMode = "current"
    branch: str = Field("", max_length=200)
    base: str = Field("", max_length=400, description="Base branch/commit, or worktree path")


class PathsRequest(FolderRequest):
    paths: list[str] = Field(..., min_length=1, max_length=20_000)


class CommitRequest(FolderRequest):
    message: str = Field(..., min_length=1, max_length=5000)
    staged_only: bool = Field(False, description="Commit only already-staged changes")
    paths: list[str] | None = Field(
        default=None,
        max_length=20_000,
        description="Optional explicit repository-relative paths to commit selectively",
    )


class PullRequestRequest(FolderRequest):
    title: str = Field("", max_length=300)
    body: str = Field("", max_length=20000)
    draft: bool = False


class WorkspaceRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, description="The open workspace to act in")


class PullBranchRequest(WorkspaceRequest):
    rebase: bool = Field(False, description="Rebase local commits onto the remote ones")


class BranchRequest(WorkspaceRequest):
    branch: str = Field(..., min_length=1, max_length=300)


class PushBranchRequest(WorkspaceRequest):
    branch: str = Field("", max_length=300, description="Branch to push; current if empty")


class DeleteBranchRequest(BranchRequest):
    force: bool = Field(False, description="Delete even when its commits exist nowhere else")
    remote: bool = Field(False, description="Also delete the branch on the remote")
    with_worktree: bool = Field(False, description="Also remove its clean, unused worktree")


class BranchPullRequestRequest(WorkspaceRequest):
    branch: str = Field("", max_length=300, description="Branch to open it from; current if empty")
    title: str = Field("", max_length=300)
    body: str = Field("", max_length=20000)
    draft: bool = False


class MergeRequest(FolderRequest):
    into: str = Field("", max_length=200, description="Target branch; default branch if empty")


class RemoveWorktreeRequest(FolderRequest):
    worktree: str = Field(..., min_length=1)
    force: bool = False
    delete_branch: bool = False


@router.get("/inspect", summary="Git status, branches and worktrees of a folder")
def inspect_folder(folder: str = Query(..., min_length=1)) -> dict:
    try:
        return git_ops.inspect(_repository_folder(folder)).to_dict()
    except GitError as exc:
        raise _fail(exc) from exc


@router.get("/changes", summary="Changed files under a folder, with line counts")
def folder_changes(folder: str = Query(..., min_length=1)) -> dict:
    """What a thread's diff panel lists — the same reading as a workspace's
    Changes tab, for a folder no workspace has open (a thread's worktree).

    Only a folder inside a connected project or an open workspace is read.
    """
    return asdict(git_changes.workspace_changes(_thread_folder(folder)))


def _thread_folder(folder: str) -> Path:
    path = allowed_thread_folder(folder)
    if path is None:
        raise HTTPException(
            status_code=403, detail="This folder is not part of a connected project."
        )
    return path


def _repository_folder(raw: str, *, main_checkout: bool = False) -> Path:
    """A grant for one subdirectory does not authorize its parent checkout."""
    folder = _thread_folder(raw)
    root = git_ops.repo_root(folder)
    if root is not None:
        _thread_folder(str(root))
        if main_checkout:
            main_root = git_ops.inspect(root).main_root
            if main_root:
                _thread_folder(main_root)
    return folder


@router.get("/diff", summary="How one file under a folder differs from the last commit")
def folder_file_diff(
    folder: str = Query(..., min_length=1),
    path: str = Query(..., min_length=1),
    commits: str = Query(""),
    since_ms: int = Query(0, ge=0),
) -> dict:
    try:
        return asdict(
            git_changes.file_diff(_thread_folder(folder), path, commits=commits, since_ms=since_ms)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/file-stats", summary="Added and removed line counts for changed files under a folder")
def folder_file_stats(
    folder: str = Query(..., min_length=1),
    commits: str = Query(""),
    since_ms: int = Query(0, ge=0),
) -> dict:
    return asdict(
        git_changes.folder_file_stats(_thread_folder(folder), commits=commits, since_ms=since_ms)
    )


@router.get("/overview", summary="Branches of a workspace's repository with PR and CI state")
def workspace_overview(
    workspace_id: str = Query(..., min_length=1),
    refresh: bool = Query(False, description="Re-read GitHub now instead of the cached answer"),
) -> dict:
    """What the IDE's Git tab lists: every branch, what it is merged into, its
    pull requests and its CI — local git always, GitHub through ``gh`` when it
    is installed and signed in (cached per repository, see ``git_overview``).

    Workspace-scoped on purpose: the folder comes from the open workspace, so
    this cannot be pointed at an arbitrary path on the machine.
    """
    folder = _workspace_folder(workspace_id)
    # The tab polls again soon while GitHub's first read is still loading.
    return git_overview.overview(folder, refresh=refresh, wait_for_github=False).to_dict()


# ------------------------------------------------------------ status polling
#
# The pane headers and the thread list poll the routes below every 15–20 s for
# every row. Each one reads git, a done-gate file or the chat store, so many
# rows at once could fill the worker pool that click handlers share (ADR-0049,
# item 16). They therefore run off the loop under their own capacity limiter,
# and an answer that does not wait for a running read is kept for a few
# seconds per thread or workspace, with identical requests in flight sharing
# one read.

#: Worker threads the status reads may hold at once, outside the shared pool.
_STATUS_WORKERS = 4
#: Worker threads that may sit waiting for a running GitHub read to land.
_WAITING_WORKERS = 4
#: Seconds an answer that did not wait for a read is served again as is.
_STATUS_TTL_S = 3.0
#: Answers kept at most; the oldest go first once there are more.
_MAX_CACHED_ANSWERS = 1024
#: Threads one batched request may name, per kind.
_MAX_BATCH_IDS = 200
#: Seconds after start before tabs behind the front one are read ahead.
_READ_AHEAD_AFTER_S = 10.0
_IMPORTED_AT = time.monotonic()

_status_limiters: RunVar[tuple[CapacityLimiter, CapacityLimiter]] = RunVar(
    "agentic_git_status_limiters"
)


def _limiters() -> tuple[CapacityLimiter, CapacityLimiter]:
    """This event loop's (status, waiting) limiters, made on first use."""
    pair = _status_limiters.get(None)
    if pair is None:
        pair = (CapacityLimiter(_STATUS_WORKERS), CapacityLimiter(_WAITING_WORKERS))
        _status_limiters.set(pair)
    return pair


async def _off_loop(function: Callable[[], T], *, waiting: bool = False) -> T:
    """Run ``function`` in a worker thread under the status routes' own limiter.

    ``waiting`` work may block on a GitHub read for seconds; it has a limiter
    of its own so it never holds up the quick answers.
    """
    status, wait = _limiters()
    return await run_sync(function, limiter=wait if waiting else status)


class _StatusCache:
    """Recent answers by key, and the one read in flight per key.

    A request whose answer is younger than the TTL gets it at once; one that
    arrives while the same answer is being read waits for that read instead
    of starting its own. Failures are never kept: the next request reads again.
    """

    def __init__(self, ttl: float = _STATUS_TTL_S) -> None:
        self.ttl = ttl
        self._answers: dict[Hashable, tuple[float, Any]] = {}
        self._running: dict[Hashable, asyncio.Future[Any]] = {}

    def clear(self) -> None:
        self._answers.clear()

    async def get(self, key: Hashable, read: Callable[[], Awaitable[T]]) -> T:
        loop = asyncio.get_running_loop()
        while True:
            hit = self._answers.get(key)
            if hit is not None and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
            running = self._running.get(key)
            if running is None or running.get_loop() is not loop:
                break
            try:
                return await asyncio.shield(running)
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if not running.cancelled() or (task is not None and task.cancelling()):
                    raise
                # The request that was reading went away; read for this one.
        shared: asyncio.Future[Any] = loop.create_future()
        self._running[key] = shared
        try:
            value = await read()
        except asyncio.CancelledError:
            shared.cancel()
            raise
        except BaseException as exc:  # broad-except: handed on to the waiters, then re-raised
            shared.set_exception(exc)
            shared.exception()  # retrieved here, so an unshared failure is not reported twice
            raise
        finally:
            if self._running.get(key) is shared:
                del self._running[key]
        shared.set_result(value)
        self._store(key, value)
        return value

    def _store(self, key: Hashable, value: Any) -> None:
        self._answers.pop(key, None)
        self._answers[key] = (time.monotonic(), value)
        while len(self._answers) > _MAX_CACHED_ANSWERS:
            del self._answers[next(iter(self._answers))]


def _status_cache(request: Request) -> _StatusCache:
    """The app's answer cache; one per app, so a second app never sees the first's."""
    state = request.app.state
    cache = getattr(state, "agentic_git_status_cache", None)
    if not isinstance(cache, _StatusCache):
        cache = _StatusCache()
        state.agentic_git_status_cache = cache
    return cache


def forget_status_answers(request: Request) -> None:
    """Something changed on GitHub from this app: no kept answer predates it."""
    _status_cache(request).clear()


def _read_ahead_allowed() -> bool:
    """Not in the first seconds after start, when the first screen is being drawn."""
    return time.monotonic() - _IMPORTED_AT >= _READ_AHEAD_AFTER_S


@router.get("/session-status", summary="Current GitHub branch, pull request and CI status per pane")
async def session_github_status_route(
    request: Request,
    workspace_id: str = Query(..., min_length=1),
    wait: float = Query(
        0, ge=0, le=5, description="Seconds to wait for a read already running to finish"
    ),
    instant: bool = Query(
        False, description="Answer from the last read at once; the caller asks again"
    ),
) -> dict:
    """See :func:`session_github_status`; off the loop, under the status limiter."""
    effective = wait if instant else _LEGACY_WAIT_S
    if effective > 0:
        return await _off_loop(
            lambda: session_github_status(workspace_id, wait=wait, instant=instant), waiting=True
        )
    return await _status_cache(request).get(
        ("session-status", workspace_id),
        lambda: _off_loop(lambda: session_github_status(workspace_id, wait=0, instant=True)),
    )


def session_github_status(
    workspace_id: str = Query(..., min_length=1),
    wait: float = Query(
        0, ge=0, le=5, description="Seconds to wait for a read already running to finish"
    ),
    instant: bool = Query(
        False, description="Answer from the last read at once; the caller asks again"
    ),
) -> dict:
    """GitHub state for the branch each pane works in, as last read.

    With ``instant`` it answers at once from the last read (see
    ``github_status.board``); ``refreshing`` says a newer answer is on its
    way, and ``wait`` holds the answer until that read lands, for at most that
    many seconds. A caller that does not ask for ``instant`` gets the answer
    once a running read has landed, as before: it neither knows to ask again
    soon nor shows an empty answer as "still loading".
    """
    if not instant:
        wait = _LEGACY_WAIT_S
    registry = get_registry()
    session = registry.get(workspace_id)
    if session is None:
        if folder_view.folder_of(workspace_id) is not None:
            # A folder view has no panes, so nothing to read.
            return {"panes": {}, "refreshing": False, "age": None, "waiting": [], "failed": False}
        raise HTTPException(status_code=404, detail="Workspace not found.")
    # The tabs behind this one are read ahead, and kept recent while this one
    # is shown, so a header there has its branch the moment someone switches.
    # Not right after start: the first screen comes first.
    if _read_ahead_allowed():
        for other in registry.sessions:
            if other.id != workspace_id and github_status.due(other.id):
                github_status.read_ahead(other.id, _pane_records(other))
    return github_status.board(workspace_id, _pane_records(session), wait=wait)


#: How long an answer for a caller that does not ask for ``instant`` waits
#: for a running read: longer than a cold read of a large workspace takes.
_LEGACY_WAIT_S = 15


def _pane_records(session: Session) -> list[PaneBranchRecord]:
    """One record per pane whose checkout is on this computer."""
    return [
        PaneBranchRecord(
            pane=pane.name,
            history_id=pane.history_id,
            folder=pane.cwd(session.folder),
            agent=pane.agent,
            session_id=pane.resume.id if pane.resume else "",
            home=account_home(pane.agent, pane.account),
            created_branch=pane.branch,
            started_at=pane.resume.captured_at if pane.resume else 0,
        )
        for pane in session.terminals
        if not pane.computer_id
    ]


@router.get("/done-gate", summary="The agent done gate's last verdict per pane")
async def pane_done_gate_route(
    request: Request, workspace_id: str = Query(..., min_length=1)
) -> dict:
    """See :func:`pane_done_gate`; off the loop, under the status limiter."""
    return await _status_cache(request).get(
        ("done-gate", workspace_id), lambda: _off_loop(lambda: pane_done_gate(workspace_id))
    )


def pane_done_gate(workspace_id: str) -> dict:
    """What ``scripts/agent_done_gate.py`` last said about each pane's session.

    Read from the gate's own state files in the repository's git common dir,
    never from GitHub, so it is cheap enough to ask on every header poll. A
    pane whose verdict is NONE or HOLD, or that has no record, maps to null.
    """
    session = get_registry().get(workspace_id)
    if session is None:
        if folder_view.folder_of(workspace_id) is not None:
            return {"panes": {}}  # a folder view has no panes
        raise HTTPException(status_code=404, detail="Workspace not found.")
    records = [
        done_gate_status.PaneGateRecord(
            pane=pane.name,
            folder=pane.cwd(session.folder),
            session_id=pane.resume.id if pane.resume else "",
            branch=pane.branch,
        )
        for pane in session.terminals
        if not pane.computer_id
    ]
    return {"panes": done_gate_status.board(records)}


#: The one entry a thread's answers are keyed by, in place of a pane's name.
THREAD_KEY = "thread"


def _thread_and_agent(request: Request, session_id: str) -> tuple[Any, str, str]:
    """An IDE thread's session, its folder on this computer ("" for none) and its CLI agent."""
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.ui.web.agent_chat_routes import _service

    session = _service(request).store.get_session(session_id)
    if session is None or session.surface != "agent":
        raise HTTPException(status_code=404, detail="Thread not found.")
    folder = allowed_thread_folder(session.cwd) if session.cwd else None
    row = provider_row(session.provider)
    return session, str(folder or ""), row.agent if row is not None else ""


@router.get("/thread-commits", summary="Commits created by this coding thread and its agents")
async def thread_commits(
    request: Request, session_id: str = Query(..., min_length=1)
) -> list[dict]:
    from dodaios.ui.web.agent_chat_routes import _service

    session, folder, _agent = await _off_loop(lambda: _thread_and_agent(request, session_id))
    if not folder:
        raise HTTPException(status_code=404, detail="Thread folder unavailable.")
    store = _service(request).store
    seq = await _off_loop(lambda: store.last_seq(session_id))
    return await _status_cache(request).get(
        ("thread-commits", session_id, folder, session.vendor_session, session.account_id, seq),
        lambda: _off_loop(lambda: _read_thread_commits(session, folder, store)),
    )


def _read_thread_commits(session: Any, folder: str, store: Any) -> list[dict]:
    from dodaios.agent_chat.service import resolve_runner
    from dodaios.agent_chat.subagent_transcripts import discover_subagents

    events = store.commit_events(session.session_id)
    if getattr(session, "forked_from", None):
        # Forks copy earlier tool calls with the original event timestamps.
        events = [event for event in events if event["ts_ms"] >= session.created_ms]
    ids = pane_changes.confirmed_commit_ids(events)
    if session.vendor_session:
        runner = resolve_runner(
            session.provider,
            surface=session.surface,
            account_id=session.account_id or "",
        )
        # Inline agents are already in the store. Separate transcripts have
        # independent call ids, so never pair calls and results across them.
        for child in discover_subagents(
            runner,
            session.vendor_session,
            since_ms=session.created_ms,
            account_id=session.account_id or None,
        ):
            ids.update(pane_changes.confirmed_commit_ids(child.events))
    try:
        return [asdict(commit) for commit in scm.thread_commits(folder, ids)]
    except GitError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@dataclass(frozen=True, slots=True)
class _ThreadStatus:
    """A thread's GitHub answer, with what is needed to wait for a newer one."""

    key: str
    record: PaneBranchRecord
    answer: dict[str, Any]


def _thread_status(request: Request, session_id: str, wait: float) -> _ThreadStatus:
    record = thread_branch_record(request, session_id)
    key = f"thread:{record.history_id}"
    return _ThreadStatus(key, record, github_status.board(key, [record], wait=wait))


async def _thread_status_now(request: Request, session_id: str) -> _ThreadStatus:
    """The answer from the last read, shared by requests within the TTL."""
    return await _status_cache(request).get(
        ("thread-status", session_id),
        lambda: _off_loop(lambda: _thread_status(request, session_id, 0)),
    )


@router.get("/thread-status", summary="GitHub branch, pull request and CI status of a thread")
async def thread_github_status(
    request: Request,
    session_id: str = Query(..., min_length=1),
    wait: float = Query(
        0, ge=0, le=5, description="Seconds to wait for a read already running to finish"
    ),
    instant: bool = Query(
        False, description="Answer from the last read at once; the caller asks again"
    ),
) -> dict:
    """What ``/session-status`` says about a pane, for an IDE thread.

    The thread's coding CLI session names the branches it worked on, the same
    way a pane's does; the answer has one entry, under ``thread``.
    """
    if not instant:
        wait = _LEGACY_WAIT_S
    if wait > 0:
        found = await _off_loop(lambda: _thread_status(request, session_id, wait), waiting=True)
        return found.answer
    return (await _thread_status_now(request, session_id)).answer


def thread_branch_record(request: Request, session_id: str) -> PaneBranchRecord:
    """The same session evidence feeds the thread badge and the review page."""
    session, folder, agent = _thread_and_agent(request, session_id)
    from dodaios.ui.web.agent_chat_routes import _service

    store = _service(request).store
    return PaneBranchRecord(
        pane=THREAD_KEY,
        history_id=session.session_id,
        # Empty for a thread on another computer, or one whose worktree is gone
        # by now. Its branches cannot be read then; its pull requests can.
        folder=folder,
        agent=agent,
        session_id=session.vendor_session or "",
        home=account_home(agent, session.account_id),
        started_at=(session.created_ms or 0) / 1000,
        # A thread that changed its CLI, lost its session there, or runs on a
        # CLI whose transcript is not read still has its work in its own record.
        events=lambda: store.list_events(session.session_id),
        events_stamp=lambda: store.last_seq(session.session_id),
        # Only the new rows, for the evidence worker (ADR-0049, item 19).
        events_after=lambda seq: store.list_events(session.session_id, after_seq=seq),
        # Verified pull requests persist in SQLite so icons survive restarts,
        # cache eviction, deleted branches and rotated CLI transcripts.
        saved_prs=lambda: store.list_thread_prs(session.session_id),
        on_prs=lambda items: store.save_thread_prs(session.session_id, items),
    )


def _thread_done_gate(request: Request, session_id: str) -> dict:
    session, folder, _agent = _thread_and_agent(request, session_id)
    if not folder:
        return {"panes": {THREAD_KEY: None}}
    record = done_gate_status.PaneGateRecord(
        pane=THREAD_KEY, folder=folder, session_id=session.vendor_session or ""
    )
    return {"panes": done_gate_status.board([record])}


async def _thread_done_gate_now(request: Request, session_id: str) -> dict:
    return await _status_cache(request).get(
        ("thread-done-gate", session_id),
        lambda: _off_loop(lambda: _thread_done_gate(request, session_id)),
    )


@router.get("/thread-done-gate", summary="The agent done gate's last verdict for a thread")
async def thread_done_gate(request: Request, session_id: str = Query(..., min_length=1)) -> dict:
    """What ``/done-gate`` says about a pane, for an IDE thread, under ``thread``."""
    return await _thread_done_gate_now(request, session_id)


class ThreadStatusBatchRequest(BaseModel):
    session_ids: list[str] = Field(
        default_factory=list, max_length=_MAX_BATCH_IDS, description="Threads for GitHub status"
    )
    done_gate_ids: list[str] = Field(
        default_factory=list, max_length=_MAX_BATCH_IDS, description="Threads for the done gate"
    )
    wait: float = Field(
        0, ge=0, le=5, description="Seconds to wait, in all, for reads already running to finish"
    )


def _failure(exc: Exception, what: str, session_id: str) -> dict[str, Any]:
    """How one thread's failed answer reads in a batch: what its own route would answer."""
    if isinstance(exc, HTTPException):
        return {"status": exc.status_code, "detail": exc.detail}
    logger.opt(exception=exc).warning("Git routes: {} of thread {} failed", what, session_id)
    return {"status": 500, "detail": "Internal Server Error"}


def _settle(found: dict[str, _ThreadStatus], wait: float) -> dict[str, dict[str, Any]]:
    """Wait, ``wait`` seconds in all, for the reads still running to land."""
    deadline = time.monotonic() + wait
    settled: dict[str, dict[str, Any]] = {}
    for session_id, item in found.items():
        left = deadline - time.monotonic()
        if left <= 0:
            break
        settled[session_id] = github_status.board(item.key, [item.record], wait=left)
    return settled


@router.post("/thread-status/batch", summary="GitHub status and done gate of many threads at once")
async def thread_status_batch(request: Request, req: ThreadStatusBatchRequest) -> dict:
    """What ``/thread-status`` (with ``instant``) and ``/thread-done-gate`` answer
    for each named thread, in one request, so the thread list asks once per
    poll instead of once per row (ADR-0049, item 6).

    ``threads`` and ``done_gate`` hold each thread's answer exactly as its own
    route gives it; ``errors`` holds, per kind, the status and detail its own
    route would have failed with (an unknown thread is a 404 there).
    With ``wait`` the threads whose GitHub read is still running are waited
    for, all of them together for at most that many seconds.
    """
    status_ids = list(dict.fromkeys(item for item in req.session_ids if item))
    gate_ids = list(dict.fromkeys(item for item in req.done_gate_ids if item))
    found: dict[str, _ThreadStatus] = {}
    gates: dict[str, dict[str, Any]] = {}
    errors: dict[str, dict[str, dict[str, Any]]] = {"threads": {}, "done_gate": {}}

    async def read_status(session_id: str) -> None:
        try:
            found[session_id] = await _thread_status_now(request, session_id)
        except Exception as exc:  # noqa: BLE001  # broad-except: logged; one thread fails alone
            errors["threads"][session_id] = _failure(exc, "GitHub status", session_id)

    async def read_gate(session_id: str) -> None:
        try:
            gates[session_id] = await _thread_done_gate_now(request, session_id)
        except Exception as exc:  # noqa: BLE001  # broad-except: logged; one thread fails alone
            errors["done_gate"][session_id] = _failure(exc, "done gate", session_id)

    async with anyio.create_task_group() as group:
        for session_id in status_ids:
            group.start_soon(read_status, session_id)
        for session_id in gate_ids:
            group.start_soon(read_gate, session_id)
    threads = {sid: found[sid].answer for sid in status_ids if sid in found}
    pending = {sid: found[sid] for sid in threads if threads[sid].get("refreshing")}
    if req.wait > 0 and pending:
        threads.update(await _off_loop(lambda: _settle(pending, req.wait), waiting=True))
    return {
        "threads": threads,
        "done_gate": {sid: gates[sid] for sid in gate_ids if sid in gates},
        "errors": errors,
    }


# The editors a branch's checkout is offered in, when installed.
_BRANCH_EDITORS = ("code", "cursor")


def _native_actions(request: Request) -> bool:
    """Opening a folder acts on the screen of the computer running Jarvis."""
    return is_loopback_request(request.scope) and bool(
        getattr(request.app.state, "native_file_actions", False)
    )


def _workspace_folder(workspace_id: str) -> Path:
    session = get_registry().get(workspace_id)
    if session is not None:
        return Path(session.folder)
    # A thread's project with no open workspace: its folder view (sync route, worker thread).
    folder = folder_view.folder_of(workspace_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return folder


@router.get("/branch/contents", summary="A branch's own commits and changed files")
def branch_contents_route(
    workspace_id: str = Query(..., min_length=1),
    branch: str = Query(..., min_length=1, max_length=300),
    base: str = Query("", max_length=300, description="The default branch to compare with"),
    remote: bool = Query(False, description="Read origin/<branch> (a GitHub-only branch)"),
) -> dict:
    """What the Git tab shows when a branch row is folded open."""
    folder = _workspace_folder(workspace_id)
    return branch_contents.branch_contents(folder, branch, base, remote=remote).to_dict()


@router.get("/branch/diff", summary="How a branch changed one file")
def branch_diff_route(
    workspace_id: str = Query(..., min_length=1),
    branch: str = Query(..., min_length=1, max_length=300),
    path: str = Query(..., min_length=1, max_length=1000),
    base: str = Query("", max_length=300),
    remote: bool = Query(False),
) -> dict:
    folder = _workspace_folder(workspace_id)
    try:
        diff = branch_contents.branch_file_diff(folder, branch, base, path, remote=remote)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return asdict(diff)


@router.get("/branch/editors", summary="Where a branch's checkout can be opened")
def branch_editors(request: Request) -> dict:
    """The file manager and the installed editors; empty on a headless host."""
    if not _native_actions(request):
        return {"file_manager": False, "editors": []}
    from dodaios.ui.web import outputs_routes

    labels = dict(outputs_routes._OPENER_EDITORS)
    installed = {entry["id"] for entry in outputs_routes._available_openers()}
    editors = [{"id": oid, "label": labels[oid]} for oid in _BRANCH_EDITORS if oid in installed]
    return {"file_manager": True, "editors": editors}


class OpenBranchRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1)
    branch: str = Field(..., min_length=1, max_length=300)
    target: str = Field(
        "folder", min_length=1, max_length=40, description='"folder" or an editor id'
    )


@router.post("/branch/open", summary="Open a branch's checkout in the file manager or an editor")
def open_branch(request: Request, req: OpenBranchRequest) -> dict:
    """Open the folder a branch is checked out in.

    The folder comes from git's own worktree list for the open workspace, never
    from the client, and ``target`` is a closed id — this cannot open an
    arbitrary path or launch an arbitrary program.
    """
    if not _native_actions(request):
        raise HTTPException(status_code=404, detail="Folders can only be opened on this computer.")
    folder = git_overview.branch_checkout(_workspace_folder(req.workspace_id), req.branch)
    if folder is None:
        raise HTTPException(
            status_code=404, detail="This branch is not checked out on this computer."
        )
    from dodaios.platform import open_path

    folder = _thread_folder(str(folder))
    if req.target == "folder":
        return {"opened": bool(open_path.open_file(folder)), "path": str(folder)}
    if req.target not in _BRANCH_EDITORS:
        raise HTTPException(status_code=400, detail="Unknown editor.")
    from dodaios.ui.web import outputs_routes

    resolved = outputs_routes._resolve_opener(req.target)
    if resolved is None:
        raise HTTPException(status_code=409, detail="That editor is not installed.")
    kind, value = resolved
    return {"opened": bool(open_path.open_file_with(folder, kind, value)), "path": str(folder)}


class BindingRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1)
    repo: str = Field("", max_length=200, description="owner/name; empty forgets the choice")


@router.get("/github/repos", summary="The person's GitHub repositories")
def github_repositories(refresh: bool = Query(False)) -> dict:
    """What the Git tab's one-time "which repository is this folder?" list shows.

    Uses the existing GitHub connection (Plugins → GitHub, else the GitHub
    CLI's login). ``connected=false`` when there is none — the tab then offers
    to connect instead of an empty list.
    """
    cred = github_link.credential()
    if cred is None:
        return {"connected": False, "source": "", "login": "", "repos": [], "reason": ""}
    try:
        login, repos = github_link.list_repositories(cred, refresh=refresh)
    except github_link.GitHubError as exc:
        # The GitHub error is returned to the UI as the reason field.
        return {
            "connected": exc.code != "not_connected",
            "source": cred.source,
            "login": "",
            "repos": [],
            "reason": str(exc),
        }
    return {
        "connected": True,
        "source": cred.source,
        "login": login,
        "repos": github_link.repo_dicts(repos),
        "reason": "",
    }


@router.get("/github/branches", summary="Remote branches of a GitHub repository")
def github_repository_branches(
    repo: str = Query(..., min_length=3, max_length=200),
    refresh: bool = Query(False),
) -> dict:
    """List remote branches for ``owner/name`` without requiring a local clone."""
    clean = repo.strip()
    if not github_link.REPO_RE.match(clean):
        raise HTTPException(status_code=400, detail=f"Invalid GitHub repository: {clean!r}")
    cred = github_link.credential()
    if cred is None:
        return {
            "connected": False,
            "repo": clean,
            "default_branch": "",
            "branches": [],
            "reason": "",
        }
    try:
        default_branch, branches = github_link.list_branches(cred, clean, refresh=refresh)
    except (github_link.GitHubError, ValueError) as exc:
        logger.debug("github branches lookup failed for {}: {}", clean, exc)
        code = getattr(exc, "code", "")
        return {
            "connected": code != "not_connected",
            "repo": clean,
            "default_branch": "",
            "branches": [],
            "reason": _GITHUB_REASONS.get(
                code, "Could not list branches for this GitHub repository."
            ),
        }
    return {
        "connected": True,
        "repo": clean,
        "default_branch": default_branch,
        "branches": branches,
        "reason": "",
    }


#: What the person reads when GitHub could not be asked, by ``GitHubError.code``.
_GITHUB_REASONS: dict[str, str] = {
    "not_connected": "The GitHub connection has expired. Connect GitHub again.",
    "rate_limited": "GitHub's rate limit is reached; it resets within the hour.",
    "unreachable": "GitHub could not be reached.",
    "error": "GitHub could not answer this request.",
}


@router.get(
    "/github/pull-requests",
    summary="The person's open pull requests on GitHub, and those waiting for their review",
)
def github_pull_requests(limit: int = Query(30, ge=1, le=30)) -> dict:
    """Every open pull request the person wrote and every one that waits for
    their review, across their repositories, with its checks and review state.

    One read with the existing GitHub connection, so a look that may only read
    (a morning summary, a run nobody watches) needs no shell for it.
    ``connected=false`` when GitHub is not connected.
    """
    empty: dict = {"login": "", "mine": [], "review_requested": []}
    cred = github_link.credential()
    if cred is None:
        return {"connected": False, "source": "", **empty, "reason": ""}
    try:
        login, mine, review = github_link.open_pull_requests(cred, limit=limit)
    except github_link.GitHubError as exc:
        # Why it failed, as one of a few fixed sentences picked by the error's
        # kind: nothing of the exception itself leaves the app.
        return {
            "connected": exc.code != "not_connected",
            "source": cred.source,
            **empty,
            "reason": _GITHUB_REASONS.get(exc.code, _GITHUB_REASONS["error"]),
        }
    return {
        "connected": True,
        "source": cred.source,
        "login": login,
        "mine": github_link.pull_request_dicts(mine),
        "review_requested": github_link.pull_request_dicts(review),
        "reason": "",
    }


@router.put("/github/binding", summary="Remember a workspace folder's GitHub repository")
def bind_github_repository(req: BindingRequest) -> dict:
    """Asked once per folder; every worktree of the same repository shares it."""
    folder = _workspace_folder(req.workspace_id)
    try:
        github_link.bind_repository(folder, req.repo)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except OSError as exc:
        raise HTTPException(status_code=500, detail="The choice could not be saved.") from exc
    git_overview.clear_cache()
    return {"ok": True, "repo": req.repo.strip()}


class ProjectSourceRequest(BaseModel):
    source: Literal["new", "url"]
    value: str = Field(..., min_length=1, max_length=2048)


@router.post("/projects", summary="Initialize or clone into a new project folder")
def start_project(req: ProjectSourceRequest) -> dict:
    try:
        return {"folder": str(github_clone.start_project(req.value, remote=req.source == "url"))}
    except GitError as exc:
        raise _fail(exc) from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail="Could not create project folder.") from exc


class PlaygroundRequest(BaseModel):
    # Strict: the assistant is asked about ``true`` (``route_classes.ASKS_FOR_VALUE``).
    reset: StrictBool = False


@router.post("/playground", summary="Create or open the offline Dodaios Playground repository")
def open_playground_project(req: PlaygroundRequest | None = None) -> dict[str, Any]:
    """Create or open the offline sandbox repository, register it as a project,
    and pre-trust the folder for every coding agent with a trust config."""
    reset = bool(req.reset) if req is not None else False
    try:
        folder = playground.ensure_playground(reset=reset)
    except GitError as exc:
        raise _fail(exc) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=422, detail="Could not create playground repository."
        ) from exc
    project = library.ensure_project(folder, name=playground.PLAYGROUND_NAME)
    trustable = [agent.name for agent in workspace_agents.coding_agents() if agent.trust]
    if trustable:
        try:
            ensure_trusted(folder, trustable)
        except OSError as exc:
            logger.warning("Playground: could not pre-trust folder {}: {}", folder, exc)
    return {
        "folder": str(folder),
        "name": project.name,
        "starter_prompt": playground.STARTER_PROMPT,
    }


class CloneRequest(BaseModel):
    repo: str = Field(..., min_length=3, max_length=200, description="owner/name")


@router.get("/github/linked", summary="Which connected folder is which GitHub repository")
def linked_github_repositories() -> dict:
    """What the thread composer's folder list and the folder picker need to
    tell a repository that is already on this computer from one they would
    have to download: ``linked`` maps project ids to repositories, ``folders``
    maps each repository (lower case) to its folder."""
    linked = github_clone.linked_projects()
    return {
        "linked": github_clone.linked_repositories(linked),
        "folders": github_clone.linked_folders(linked),
    }


@router.post("/github/clone", summary="Bring a GitHub repository onto this computer")
def clone_github_repository(req: CloneRequest) -> dict:
    """Clone into the app's own folder in the person's home, or find the clone
    made earlier. The destination is never the client's to choose."""
    try:
        return github_clone.clone_repository(req.repo, github_link.credential()).to_dict()
    except GitError as exc:
        raise _fail(exc) from exc


def prepared_checkout(req: PrepareRequest, *, run_setup: bool = True) -> git_ops.Prepared:
    try:
        prepared = git_ops.prepare(
            _repository_folder(req.folder, main_checkout=req.mode == "new_worktree"),
            req.mode,
            branch=req.branch,
            base=req.base,
            run_setup=run_setup,
        )
        _thread_folder(prepared.folder)
        return prepared
    except GitError as exc:
        raise _fail(exc) from exc


@router.post("/stage", summary="Stage specific repository-relative paths")
def stage_selected_paths(req: PathsRequest) -> dict:
    try:
        staged = git_ops.stage_files(req.folder, req.paths)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "paths": staged}


@router.post("/unstage", summary="Unstage specific repository-relative paths")
def unstage_selected_paths(req: PathsRequest) -> dict:
    try:
        unstaged = git_ops.unstage_files(req.folder, req.paths)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "paths": unstaged}


@router.post("/prepare", summary="Prepare a checkout for a new workspace or agent")
def prepare_checkout(req: PrepareRequest, request: Request = None) -> dict:  # type: ignore[assignment]
    """A new worktree runs the setup of the repository's ``dodaios.json``, unless the
    assistant asked for it: only the person starts a repository's own scripts."""
    by_assistant = request is not None and ASSISTANT_CALL_HEADER in request.headers
    made = prepared_checkout(req, run_setup=not by_assistant).to_dict()
    if by_assistant and made["created"] and not made["message"]:
        made["message"] = "Created. The repository's own setup scripts, if any, did not run."
    return made


@router.post("/commit", summary="Commit all changes, or only staged/selected paths")
def commit_changes(req: CommitRequest) -> dict:
    try:
        folder = _repository_folder(req.folder)
        if req.staged_only or req.paths is not None:
            sha = git_ops.commit_staged(folder, req.message, paths=req.paths)
        else:
            sha = git_ops.commit_all(folder, req.message)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "commit": sha}


@router.post("/push", summary="Push the current branch")
def push_branch(req: FolderRequest) -> dict:
    try:
        upstream = git_ops.push(_repository_folder(req.folder))
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "upstream": upstream}


@router.post("/fetch", summary="Fetch every remote")
def fetch_remotes(req: FolderRequest) -> dict:
    try:
        git_ops.fetch(_repository_folder(req.folder))
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/pull-request", summary="Open a pull request for the current branch")
def open_pull_request(req: PullRequestRequest) -> dict:
    try:
        url = git_ops.create_pull_request(
            _repository_folder(req.folder), title=req.title, body=req.body, draft=req.draft
        )
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "url": url}


class GeneratePrCopyRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    branch: str = Field(default="")
    base: str = Field(default="")


@router.post(
    "/pull-request/generate",
    summary="Generate a PR title and description from branch diff",
)
async def generate_pull_request_copy(req: GeneratePrCopyRequest, request: Request) -> dict:
    from dodaios.agentic_ide.git_ai_copy import generate_pr_copy, make_brain_completer

    brain = getattr(getattr(request.app, "state", None), "brain_manager", None)
    result = await generate_pr_copy(
        str(await asyncio.to_thread(_repository_folder, req.folder)),
        base=req.base,
        branch=req.branch,
        llm_complete=make_brain_completer(brain),
    )
    return result.to_dict()


# The Git tab's actions. Each names an open workspace, never a path: the folder
# comes from the workspace, so none of them can be pointed elsewhere on the machine.


@router.post("/pull", summary="Bring a workspace's branch up to date with its remote")
def pull_branch(req: PullBranchRequest) -> dict:
    """Fast-forward only unless ``rebase``; a conflicting rebase is aborted."""
    folder = _workspace_folder(req.workspace_id)
    try:
        message = git_ops.pull(folder, rebase=req.rebase)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "message": message}


@router.post("/switch", summary="Check out another branch in a workspace's folder")
def switch_branch(req: BranchRequest) -> dict:
    folder = _workspace_folder(req.workspace_id)
    try:
        prepared = git_ops.prepare(folder, "switch_branch", branch=req.branch)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "branch": prepared.branch, "message": prepared.message}


@router.post("/branch/push", summary="Push a workspace's current branch, or a named one")
def push_workspace_branch(req: PushBranchRequest) -> dict:
    folder = _workspace_folder(req.workspace_id)
    try:
        upstream = git_ops.push(folder, req.branch)
    except GitError as exc:
        raise _fail(exc) from exc
    git_overview.clear_github(folder)
    return {"ok": True, "upstream": upstream}


@router.post("/branch/update", summary="Fast-forward a branch to its upstream")
def update_branch(req: BranchRequest) -> dict:
    folder = _workspace_folder(req.workspace_id)
    try:
        message = git_ops.update_branch(folder, req.branch)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "message": message}


@router.post(
    "/branch/delete",
    summary="Delete a local branch",
    openapi_extra={"x-jarvis-dangerous": True},
)
def delete_branch(req: DeleteBranchRequest, request: Request = None) -> dict:  # type: ignore[assignment]
    """Delete a branch whose work is safe elsewhere; ask again otherwise.

    "Safe" is decided here, not by the caller: every commit is in another
    branch or on a remote that stays, or GitHub merged the pull request that
    carried exactly this tip. Anything else answers ``unmerged`` until ``force``.
    """
    folder = _workspace_folder(req.workspace_id)
    try:
        name = git_ops.normalize_branch(req.branch)
        tip = git_ops.branch_tip(folder, name)
        merged = git_overview.merged_pull_request(folder, name, tip) is not None
        message = git_ops.delete_branch(
            folder,
            name,
            force=req.force,
            merged=merged,
            remote=req.remote,
            with_worktree=req.with_worktree,
            open_folders=_open_folders(_app_state(request)),
        )
    except GitError as exc:
        raise _fail(exc) from exc
    if req.remote:
        git_overview.clear_github(folder)
    return {"ok": True, "message": message}


def _create_pull_request(folder: Path, req: BranchPullRequestRequest) -> str:
    """Push the branch if needed and open its pull request. Returns the URL."""
    return github_pulls.open_for_branch(
        folder, branch=req.branch, title=req.title, body=req.body, draft=req.draft
    )


@router.post("/branch/pull-request", summary="Open a pull request for a workspace's branch")
def open_branch_pull_request(req: BranchPullRequestRequest) -> dict:
    folder = _workspace_folder(req.workspace_id)
    try:
        url = _create_pull_request(folder, req)
    except GitError as exc:
        raise _fail(exc) from exc
    git_overview.clear_github(folder)
    return {"ok": True, "url": url}


@router.post("/merge", summary="Merge the current branch back into its target")
def merge_branch(req: MergeRequest) -> dict:
    try:
        sha = git_ops.merge_back(_repository_folder(req.folder, main_checkout=True), into=req.into)
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "commit": sha}


@router.post(
    "/worktrees/remove",
    summary="Remove a linked git worktree",
    openapi_extra={"x-jarvis-dangerous": True},
)
def remove_worktree(req: RemoveWorktreeRequest, request: Request = None) -> dict:  # type: ignore[assignment]
    source = _repository_folder(req.folder, main_checkout=True)
    target = _thread_folder(req.worktree)
    if git_ops.worktree_in_use(str(target), _open_folders(_app_state(request))):
        raise HTTPException(
            status_code=422,
            detail={
                "message": "A workspace or a working thread is still open in this worktree. "
                "Close or stop it first.",
                "code": "in_use",
            },
        )
    try:
        summary = git_ops.remove_worktree(
            source, str(target), force=req.force, delete_branch=req.delete_branch
        )
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "message": summary}


@router.post("/worktrees/prune", summary="Forget worktrees whose folders are gone")
def prune_worktrees(req: FolderRequest) -> dict:
    try:
        git_ops.prune_worktrees(_repository_folder(req.folder))
    except GitError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


class ProjectScriptRunRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    action_id: str = Field(default="")
    mode: str = Field(default="action")


@router.get("/project-scripts", summary="Read dodaios.json (or t3.json fallback) scripts")
def get_project_scripts(folder: str) -> dict:
    from dodaios.agentic_ide.project_scripts import load_project_scripts

    return load_project_scripts(_thread_folder(folder)).to_dict()


@router.post("/project-scripts/run", summary="Run a configured project script or worktree setup")
def run_project_script(req: ProjectScriptRunRequest) -> dict:
    from dodaios.agentic_ide.project_scripts import run_project_action, run_worktree_setup

    if req.mode == "setup":
        return run_worktree_setup(_thread_folder(req.folder)).to_dict()
    if not req.action_id.strip():
        raise HTTPException(status_code=422, detail="action_id is required")
    try:
        return run_project_action(_thread_folder(req.folder), req.action_id.strip()).to_dict()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
