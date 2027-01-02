"""Find the branch a pane's work belongs to, from its session's own record.

A pane's branch is, in this order (:func:`pane_branch`):

1. the branch its session created or last changed a checkout of, whichever
   is newer, and
2. the branch checked out in the folder the pane runs in.

The CLI transcript is used only as evidence of where a session worked. GitHub
remains the sole source of remote branch, PR and check status. Unrecognised
commands fail closed, which leaves the pane with its folder's branch.

A creation call counts once it is confirmed, by either witness:

* the tool result quotes Git's own "new branch" line, or
* the repository's reflog records that branch as created while the call ran.

A call whose record does not say where it ran, or that reported an error,
needs the second witness. It is also what makes this work for every coding CLI:
a result that was piped through a filter, cut short, or written by a shell that
reports no exit code still leaves the repository's own record of the creation.

The pull requests a session opened are found without its branches too, see
:mod:`dodaios.agentic_ide.session_pull_requests`.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agentic_ide import (
    agent_transcript,
    claude_subagents,
    git_overview,
    session_pull_requests,
)
from dodaios.agentic_ide.session_calls import (
    ToolRun,
    commands,
    enter,
    git_calls,
    remembering,
    tool_runs,
)
from dodaios.agentic_ide.session_pull_requests import Mention


@dataclass(frozen=True)
class PaneBranchRecord:
    pane: str
    history_id: str
    folder: str
    agent: str = ""
    session_id: str = ""
    home: Path | None = None
    # Set by Jarvis only when it creates a fork's new branch/worktree.
    created_branch: str = ""
    started_at: float = 0
    # A chat thread's own record of its tool calls, read beside the CLI's
    # transcript: it goes on when the thread changes to another CLI or loses
    # its session there, and it is all there is for a CLI whose transcript
    # cannot be read. The same event shape: ``kind``, ``payload``, ``ts_ms``.
    events: Callable[[], list[dict[str, Any]]] | None = field(
        default=None, compare=False, hash=False, repr=False
    )
    # A number that changes whenever ``events`` has something new to say, so
    # an unchanged record is not read again.
    events_stamp: Callable[[], int] | None = field(
        default=None, compare=False, hash=False, repr=False
    )
    # The same record from after a stored sequence number on, each event with
    # its ``seq``: lets a worker process be sent only what is new (ADR-0049, item 19).
    events_after: Callable[[int], list[dict[str, Any]]] | None = field(
        default=None, compare=False, hash=False, repr=False
    )
    # Verified pull requests persisted for this thread (survives restarts,
    # cache eviction, deleted branches and rotated CLI transcripts).
    saved_prs: Callable[[], list[dict[str, Any]]] | None = field(
        default=None, compare=False, hash=False, repr=False
    )
    # Callback to persist verified pull request status dicts once discovered.
    on_prs: Callable[[list[dict[str, Any]]], None] | None = field(
        default=None, compare=False, hash=False, repr=False
    )


@dataclass(frozen=True)
class CreatedBranch:
    branch: str
    folder: str
    created_at: float = 0
    silent_success: bool = False
    # When the creating call started; with created_at it bounds the moment the
    # repository must have recorded the branch.
    called_at: float = 0
    # False while only the command names the branch and its result does not.
    confirmed: bool = True
    # Nothing but the repository's own record can confirm this one: the call
    # failed, so the branch it names may well be somebody else's.
    needs_record: bool = False


_CREATED = re.compile(r"(?:new branch|[Cc]reated branch)\s+['\"]([^'\"]+)['\"]")
#: A branch name as Git allows it, and not a shell variable or a pattern.
_BRANCH = re.compile(r"[^\s\\~^:?*\[\]$`'\"(){}<>|;&%-][^\s\\~^:?*\[\]$`'\"(){}<>|;&%]*")


#: Git commands that change a checkout or publish from it. Reading a folder
#: (``git log``, ``git diff``) is not working in it.
_GIT_WRITES = frozenset(
    {
        "add",
        "am",
        "apply",
        "checkout",
        "cherry-pick",
        "commit",
        "merge",
        "mv",
        "pull",
        "push",
        "rebase",
        "reset",
        "restore",
        "revert",
        "rm",
        "switch",
    }
)


def written_by_command(command: str, folder: str | None) -> list[str]:
    """The folders whose checkout this command line changed through Git."""
    return [
        str(root)
        for root, args, _ in git_calls(command, folder)
        if root is not None and args and args[0] in _GIT_WRITES
    ]


def created_by_command(command: str, folder: str | None) -> list[CreatedBranch]:
    """Understand literal Git creation commands; checking out a branch is not creation.

    ``folder`` is empty on a branch whose command does not say where it ran.
    """
    found = []
    for root, args, chained in git_calls(command, folder):
        branch = ""
        silent = False
        if args[:2] == ["worktree", "add"] and "-b" in args:
            index = args.index("-b")
            if index + 1 < len(args):
                branch = args[index + 1]
        elif len(args) >= 3 and args[0] in {"switch", "checkout"}:
            flag = "-c" if args[0] == "switch" else "-b"
            for option in (flag, "--create" if flag == "-c" else "-b"):
                if option in args and args.index(option) + 1 < len(args):
                    branch = args[args.index(option) + 1]
        elif len(args) >= 2 and args[0] == "branch" and not args[1].startswith("-"):
            branch = args[1]
            silent = chained == 1 and len(args) in {2, 3}
        if _BRANCH.fullmatch(branch):
            found.append(
                CreatedBranch(
                    branch=branch, folder=str(root) if root else "", silent_success=silent
                )
            )
    return found


def _created_in(run: ToolRun, folder: str) -> Iterator[CreatedBranch]:
    """The branches one call may have created, confirmed where its result says so."""
    candidates = [
        created
        for command in commands(run, folder, looking_for="git")
        for created in created_by_command(command.text, command.folder)
    ]
    names = set(_CREATED.findall(run.output))
    spelled = {candidate.branch for candidate in candidates}
    if names - spelled:
        # Git reports a branch that no command here spells out in full, because
        # the script or the shell put the command together. The call has to
        # mention it: output alone may quote another session's work.
        arguments = json.dumps(run.arguments, ensure_ascii=False, default=str)
        candidates.extend(
            CreatedBranch(branch=name, folder="")
            for name in sorted(names - spelled)
            if name in arguments and _BRANCH.fullmatch(name)
        )
    # A bare `git branch name` is silent on success. Require an actual
    # zero exit code for that case, not merely the absence of is_error.
    succeeded = bool(
        re.search(r'(?:"exit_code"\s*:\s*0\b|Process exited with code 0\b)', run.output)
    )
    for candidate in candidates:
        confirmed = candidate.branch in names or (
            candidate.silent_success and succeeded and not names and "fatal:" not in run.output
        )
        yield replace(
            candidate,
            created_at=run.ended_at,
            called_at=run.called_at,
            silent_success=False,
            confirmed=confirmed and bool(candidate.folder) and not run.is_error,
            needs_record=run.is_error,
        )


def created_branches(
    events: Iterable[dict[str, Any]],
    folder: str,
    *,
    not_before: float = 0,
    unconfirmed: bool = False,
) -> list[CreatedBranch]:
    """Branches this session's shell calls created, oldest first.

    With ``unconfirmed`` a creation the call's result does not prove is
    returned too, marked ``confirmed=False``: the caller has to find it in the
    repository before it counts.
    """
    return [
        created
        for run in tool_runs(events, not_before=not_before)
        for created in _created_in(run, folder)
        if created.confirmed or unconfirmed
    ]


#: Tools that write one file, lower-cased and without a namespace. An unknown
#: tool is ignored: the session's Git writes still place it.
_FILE_TOOLS = frozenset(
    {
        "write",
        "edit",
        "multiedit",
        "notebookedit",
        "write_file",
        "replace",
        "writefile",
        "strreplacefile",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "search_replace",
        "edit_file",
    }
)
_PATH_KEYS = ("file_path", "filePath", "notebook_path", "path", "Path", "TargetFile")


def _written_in(run: ToolRun, folder: str) -> Iterator[str]:
    """The folders one call changed."""
    for command in commands(run, folder, looking_for="git"):
        yield from written_by_command(command.text, command.folder)
    if run.tool in _FILE_TOOLS:
        target = next(
            (found for key in _PATH_KEYS if isinstance(found := run.arguments.get(key), str)), ""
        )
        path = enter(Path(folder), target) if target else None
        if path is not None:
            yield str(path.parent)


def worked_folders(
    events: Iterable[dict[str, Any]], folder: str, *, not_before: float = 0
) -> list[tuple[str, float]]:
    """Folders this session changed, oldest first: by a Git write or a file tool.

    Only a call whose result came back without an error counts, and reading a
    folder never does.
    """
    return [
        (written, run.ended_at)
        for run in tool_runs(events, not_before=not_before)
        if not run.is_error
        for written in _written_in(run, folder)
    ]


@dataclass(frozen=True)
class _Found:
    """What one record says its session did."""

    candidates: list[CreatedBranch] = field(default_factory=list)
    worked: list[tuple[str, float]] = field(default_factory=list)
    pull_requests: list[Mention] = field(default_factory=list)
    opening_times: tuple[float, ...] = ()
    single_pr_calls: tuple[tuple[str, int, float, float], ...] = ()


def _read_from(events: list[dict[str, Any]], record: PaneBranchRecord) -> _Found:
    since = record.started_at
    prs, openings, singles = session_pull_requests.extract_evidence(events, not_before=since)
    # Without a folder there is no repository to find a branch in; the pull
    # requests the record names are on GitHub all the same.
    if not record.folder:
        return _Found(pull_requests=prs, opening_times=openings, single_pr_calls=singles)
    return _Found(
        created_branches(events, record.folder, not_before=since, unconfirmed=True),
        worked_folders(events, record.folder, not_before=since),
        prs,
        openings,
        singles,
    )


def _together(parts: list[_Found]) -> _Found:
    """What several records of one session say, oldest first."""
    parts = [
        part
        for part in parts
        if part.candidates
        or part.worked
        or part.pull_requests
        or part.opening_times
        or part.single_pr_calls
    ]
    if len(parts) <= 1:
        return parts[0] if parts else _Found()
    combined_prs = session_pull_requests.combine_evidence(
        (part.pull_requests, part.opening_times, part.single_pr_calls) for part in parts
    )
    return _Found(
        sorted((c for part in parts for c in part.candidates), key=lambda made: made.created_at),
        sorted((w for part in parts for w in part.worked), key=lambda touched: touched[1]),
        combined_prs,
        tuple(sorted(ts for part in parts for ts in part.opening_times)),
        tuple(entry for part in parts for entry in part.single_pr_calls),
    )


@dataclass
class _Evidence:
    read_at: float
    used_at: float
    # The record's size and modification time when it was read; None when the
    # record is not one file whose growth can be seen.
    stamp: tuple[int, int] | None
    # The same for the sub-agent records filed beside it; None when there are none to see.
    substamp: tuple[int, int, int] | None
    found: _Found
    # False when the record could not be read, which is not an empty record.
    readable: bool = True
    # How its command lines were taken apart, for the next read once it grows.
    parsed: dict[tuple[str, str], Any] = field(default_factory=dict)


#: A record read this many seconds ago is not read again, grown or not.
_REREAD_S = 15.0
_cache: dict[tuple[str, str, str, float], _Evidence] = {}
_cache_lock = threading.Lock()
_commons: dict[str, tuple[float, str]] = {}


def _common(folder: str) -> str:
    """The repository ``folder`` belongs to; asked of git once a minute."""
    if not folder:
        return ""  # an empty path would be this process's own directory
    now = time.monotonic()
    with _cache_lock:
        known = _commons.get(folder)
    if known is not None and now - known[0] < 60:
        return known[1]
    path = Path(folder)
    value = git_overview._out(["rev-parse", "--git-common-dir"], path) if path.is_dir() else None
    common = os.path.normcase(str((path / value.strip()).resolve())) if value else ""
    if not common:
        # No answer (git locked or busy, or no repository yet): asked again next time.
        return ""
    with _cache_lock:
        if len(_commons) >= 512:
            _commons.clear()
        _commons[folder] = (now, common)
    return common


_REFLOG_ENTRY = re.compile(r"@\{(\d+)\}\t(.*)")
# Transcript and reflog clocks are the same machine's; the reflog keeps whole
# seconds, the transcript stamps a call a moment after the model emitted it.
_CLOCK_SLACK = 2


_creations: dict[tuple[str, str, float, float], bool] = {}


def _recorded_creation(folder: str, branch: str, called_at: float, ended_at: float) -> bool:
    """Did this repository record ``branch`` as created while the call ran?

    The window lies in the past and a reflog entry never changes, so an answer
    Git actually gave stays valid; a read that failed is asked again.
    """
    if not called_at or not ended_at or ended_at < called_at:
        return False
    key = (os.path.normcase(folder), branch, called_at, ended_at)
    with _cache_lock:
        known = _creations.get(key)
    if known is not None:
        return known
    log = git_overview._out(
        ["log", "-g", "--date=unix", "--format=%gd%x09%gs", f"refs/heads/{branch}", "--"],
        Path(folder),
    )
    if log is None:
        return False
    recorded = False
    for line in log.splitlines():
        entry = _REFLOG_ENTRY.search(line)
        if entry is None or not entry[2].startswith("branch: Created from"):
            continue
        if called_at - _CLOCK_SLACK <= int(entry[1]) <= ended_at + _CLOCK_SLACK:
            recorded = True
            break
    with _cache_lock:
        if len(_creations) >= 512:
            _creations.clear()
        _creations[key] = recorded
    return recorded


_derived: dict[tuple[Any, ...], _Found] = {}


def _delegated(record: PaneBranchRecord) -> list[_Found] | None:
    """What the session's sub-agents did; each record is worked out once."""
    files = claude_subagents.read_files(record.agent, record.session_id, home=record.home)
    if files is None:
        return None
    found: list[_Found] = []
    for path, file_stamp, events in files:
        key = (path, file_stamp, record.folder, record.started_at)
        with _cache_lock:
            known = _derived.get(key)
        if known is None:
            known = _read_from(events, record)
            with _cache_lock:
                if len(_derived) >= 800:
                    _derived.clear()
                _derived[key] = known
        found.append(known)
    return found


#: Set in the serving process: reads a record's evidence in a worker process and
#: answers None when it cannot, which leaves the read to this process (ADR-0049, item 19).
offload: Callable[[PaneBranchRecord], _Found | None] | None = None


_reading: ContextVar[tuple[PaneBranchRecord, _Found | None] | None] = ContextVar(
    "pane_evidence_read", default=None
)


@contextmanager
def shared_evidence(record: PaneBranchRecord) -> Iterator[None]:
    """Keep one snapshot for the branches and pull requests in one pane refresh."""
    token = _reading.set((record, None))
    try:
        yield
    finally:
        _reading.reset(token)


def _evidence(record: PaneBranchRecord) -> _Found:
    """What this session's records say it created, where it wrote and what it opened."""
    current = _reading.get()
    if current is not None and current[0] is record and current[1] is not None:
        return current[1]
    reader = offload
    found = reader(record) if reader is not None else None
    if found is None:
        found = local_evidence(record)
    if current is not None and current[0] is record:
        _reading.set((record, found))
    return found


def local_evidence(record: PaneBranchRecord) -> _Found:
    """:func:`_evidence`, read in this process."""
    if not record.session_id or not agent_transcript.can_read(record.agent):
        return _own_evidence(record)
    transcript = _transcript_evidence(record)
    own = _own_evidence(record)
    if transcript is None:
        return own
    # Both tell of the same calls, so the transcript alone says where the
    # session worked: it keeps the folder of a call, which the thread's own
    # record of some CLIs does not. What the thread did before it came to
    # this CLI only its own record knows.
    return _together([transcript, replace(own, worked=[])])


def _transcript_evidence(record: PaneBranchRecord) -> _Found | None:
    """The evidence in the CLI's own transcript; None when it could not be read."""
    key = (record.history_id, record.session_id, record.folder, record.started_at)
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(key)
    if cached is not None and now - cached.read_at < _REREAD_S:
        cached.used_at = now
        return cached.found if cached.readable else None
    # A record that has not grown says what it said before. Reading one costs
    # seconds once it is tens of megabytes, and a session waiting for its next
    # prompt, in a tab nobody is looking at, adds nothing to it.
    stamp = agent_transcript.stamp(record.agent, record.session_id, home=record.home)
    substamp = claude_subagents.stamp(record.agent, record.session_id, home=record.home)
    if (
        cached is not None
        and stamp is not None
        and stamp == cached.stamp
        and substamp == cached.substamp
    ):
        cached.read_at = cached.used_at = now
        return cached.found
    events = agent_transcript.read_events(record.agent, record.session_id, home=record.home)
    readable = events is not None
    if events is None:
        # Not read (locked, being rotated): that is no evidence about the
        # record, so it is not kept beyond the short window either.
        events, stamp = [], None
    with remembering(cached.parsed if cached is not None else None) as parsed:
        found = _read_from(events, record)
    if not readable and cached is not None:
        parsed = cached.parsed
    # A lead that hands its Git work to sub-agents has none of it in its own
    # record; their records belong to this thread all the same.
    delegated = _delegated(record)
    if delegated is None:
        stamp = None
    else:
        found = _together([found, *delegated])
        readable = readable or bool(delegated)
    with _cache_lock:
        _cache[key] = _Evidence(now, now, stamp, substamp, found, readable, parsed)
        for expired in [key for key, entry in _cache.items() if now - entry.used_at > 1800]:
            del _cache[expired]
    return found if readable else None


def _own_evidence(record: PaneBranchRecord) -> _Found:
    """The same evidence, from a chat thread's own stored tool calls."""
    if record.events is None:
        return _Found()
    key = (record.history_id, "", record.folder, record.started_at)
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(key)
    if cached is not None and now - cached.read_at < _REREAD_S:
        cached.used_at = now
        return cached.found
    try:
        stamp = (record.events_stamp(), 0) if record.events_stamp is not None else None
        if cached is not None and stamp is not None and cached.stamp == stamp:
            cached.read_at = cached.used_at = now
            return cached.found
        events = record.events()
    except Exception as exc:  # noqa: BLE001 - no evidence is the honest answer
        logger.debug("session branches: thread record of {} unreadable: {}", record.history_id, exc)
        return _Found()
    if stamp is None:
        # The thread's record only grows: the same length says what it said before.
        stamp = (len(events), 0)
        if cached is not None and cached.stamp == stamp:
            cached.read_at = cached.used_at = now
            return cached.found
    with remembering(cached.parsed if cached is not None else None) as parsed:
        found = _read_from(events, record)
    with _cache_lock:
        _cache[key] = _Evidence(now, now, stamp, None, found, parsed=parsed)
    return found


def named_pull_requests(record: PaneBranchRecord) -> list[Mention]:
    """The pull requests this session's records name, oldest first.

    Which of them it opened is GitHub's to say: :func:`session_pull_requests.opened`.
    """
    return _evidence(record).pull_requests


_absent: dict[tuple[str, str], tuple[float, bool]] = {}


def _gone(folder: str, root: str, branch: str) -> bool:
    """Is ``branch`` no longer a local branch of this repository?"""
    key = (root, branch)
    now = time.monotonic()
    with _cache_lock:
        known = _absent.get(key)
    if known is not None and now - known[0] < 60:
        return known[1]
    listed = git_overview._out(
        ["for-each-ref", "--count=1", "--format=%(refname)", f"refs/heads/{branch}"], Path(folder)
    )
    if listed is None:
        return False
    gone = not listed.strip()
    with _cache_lock:
        if len(_absent) >= 512:
            _absent.clear()
        _absent[key] = (now, gone)
    return gone


def _creations_of(record: PaneBranchRecord) -> Iterator[CreatedBranch]:
    """The branches this pane's creation calls account for, newest first.

    ``confirmed`` is true for a creation this machine can still prove. A
    finished branch is usually deleted, and its worktree with it: the reflog
    that proved it is gone then. Such a branch is passed on unconfirmed, for
    the caller to accept only once GitHub shows a pull request from it that
    was opened after the call. A branch that still exists and was created at
    some other time belongs to another session and is never passed on.
    """
    candidates = _evidence(record).candidates
    if not candidates:
        return
    root = _common(record.folder)
    if not root:
        return
    folders: dict[str, str] = {}
    for candidate in reversed(candidates):
        if candidate.folder not in folders:
            folders[candidate.folder] = _common(candidate.folder)
        if candidate.confirmed and folders[candidate.folder] == root:
            yield candidate
        # The result did not name the branch, or the command reached this
        # repository by a path this module cannot follow (a shell variable).
        # The pane's own repository then has to show the creation inside the
        # call.
        elif _recorded_creation(
            record.folder, candidate.branch, candidate.called_at, candidate.created_at
        ):
            yield replace(candidate, folder=record.folder, confirmed=True)
        elif (
            candidate.created_at
            and not candidate.needs_record
            and _gone(record.folder, root, candidate.branch)
        ):
            yield replace(candidate, folder=record.folder, confirmed=False)


def _created(record: PaneBranchRecord) -> Iterator[CreatedBranch]:
    """Every branch this pane demonstrably created, newest first."""
    return (created for created in _creations_of(record) if created.confirmed)


def owned_branch(record: PaneBranchRecord) -> CreatedBranch | None:
    """The newest branch this pane demonstrably created."""
    if record.created_branch:
        return CreatedBranch(record.created_branch, record.folder)
    return next(_created(record), None)


@dataclass(frozen=True)
class _Repository:
    read_at: float
    # (folder, branch) of every checkout with a branch out, longest folder first.
    checkouts: list[tuple[str, str]]
    default_branch: str


_repositories: dict[str, _Repository] = {}
_repo_locks: dict[str, threading.Lock] = {}
_REPOSITORY_TTL = 60


def _key(folder: str) -> str:
    return os.path.normcase(os.path.normpath(folder))


def _repository(folder: str, root: str) -> _Repository:
    """The repository's checkouts and default branch; one read serves every pane."""
    now = time.monotonic()
    with _cache_lock:
        known = _repositories.get(root)
        if known is not None and now - known.read_at < _REPOSITORY_TTL:
            return known
        lock = _repo_locks.setdefault(root, threading.Lock())
    # Single-flight per repository: dozens of threads must never spawn dozens
    # of concurrent `git worktree list` processes on the same checkout.
    with lock:
        now = time.monotonic()
        with _cache_lock:
            known = _repositories.get(root)
        if known is not None and now - known.read_at < _REPOSITORY_TTL:
            return known
        path = Path(folder)
        raw_worktrees = git_overview._out(["worktree", "list", "--porcelain"], path)
        if raw_worktrees is None:
            # Git timed out or failed: keep any previous valid reading instead
            # of poisoning the cache with an empty worktree list.
            if known is not None:
                refreshed = _Repository(
                    now - (_REPOSITORY_TTL - 15), known.checkouts, known.default_branch
                )
                with _cache_lock:
                    _repositories[root] = refreshed
                return refreshed
            return _Repository(0.0, [], "")
        checkouts: list[tuple[str, str]] = []
        worktree = ""
        for line in raw_worktrees.splitlines():
            if line.startswith("worktree "):
                worktree = _key(line[len("worktree ") :])
            elif line.startswith("branch refs/heads/") and worktree:
                checkouts.append((worktree, line[len("branch refs/heads/") :]))
        checkouts.sort(key=lambda entry: len(entry[0]), reverse=True)
        head = git_overview._out(
            ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], path
        )
        default_branch = (
            (head or "").strip().removeprefix("origin/")
            if head is not None
            else (known.default_branch if known is not None else "")
        )
        repository = _Repository(now, checkouts, default_branch)
        with _cache_lock:
            _repositories[root] = repository
        return repository


def _worked(record: PaneBranchRecord) -> Iterator[tuple[str, float]]:
    """The feature branches out in the checkouts this session changed, newest first.

    The default branch does not count: a command run in the main checkout must
    not hide the feature branch the session has been building. Each branch is
    named once, at its latest change.
    """
    worked = _evidence(record).worked
    if not worked:
        return
    root = _common(record.folder)
    if not root:
        return
    repository = _repository(record.folder, root)
    default = {repository.default_branch} if repository.default_branch else {"main", "master"}
    named: set[str] = set()
    resolved: dict[str, str] = {}
    for folder, at in reversed(worked):
        touched = _key(folder)
        if touched not in resolved:
            resolved[touched] = next(
                (
                    branch
                    for checkout, branch in repository.checkouts
                    if touched == checkout or touched.startswith(checkout + os.sep)
                ),
                "",
            )
        branch = resolved[touched]
        if branch and branch not in default and branch not in named:
            named.add(branch)
            yield branch, at


def _worked_branch(record: PaneBranchRecord) -> tuple[str, float] | None:
    """The feature branch out in the checkout this session last changed."""
    return next(_worked(record), None)


@dataclass(frozen=True)
class PaneBranch:
    branch: str
    folder: str
    # Set only for a branch the pane created: a pull request older than this
    # belongs to an earlier branch of the same name.
    created_at: float = 0
    # The local branch is gone, so only a pull request opened after
    # ``created_at`` can still tie it to this pane.
    unproven: bool = False
    # Nothing ties the branch to the session: it is merely checked out where
    # the pane runs.
    checked_out: bool = False


def _since(created: CreatedBranch) -> float:
    """From when a pull request can belong to this creation.

    The call's start, not its end: one command may create the branch, push it
    and open the pull request before its result is written.
    """
    return created.called_at or created.created_at


def _own_branch(record: PaneBranchRecord) -> PaneBranch | None:
    """The branch this session created or last changed a checkout of, whichever is newer."""
    created = owned_branch(record)
    if record.created_branch and created is not None:
        return PaneBranch(created.branch, created.folder)
    worked = _worked_branch(record)
    if created is not None and (
        worked is None or worked[0] == created.branch or created.created_at >= worked[1]
    ):
        return PaneBranch(created.branch, created.folder, _since(created))
    if worked is not None:
        return PaneBranch(worked[0], record.folder)
    return None


# The threads of one folder ask for its checked-out branch one after the other
# (the sidebar asks about every thread on its own). Kept for a few seconds per
# folder: 142 of the 460 git processes of a measured start were this call.
_HEAD_TTL = 5
_heads: dict[str, tuple[float, str]] = {}


def _head_branch(folder: str) -> str:
    """The branch checked out in ``folder``; "" for a detached HEAD or no answer.

    Only a branch git named is kept. A detached HEAD and a failed call look
    the same here, and neither may stand for a checkout that got a branch since.
    """
    now = time.monotonic()
    with _cache_lock:
        known = _heads.get(folder)
    if known is not None and now - known[0] < _HEAD_TTL:
        return known[1]
    path = Path(folder)
    head = (
        git_overview._out(["symbolic-ref", "--quiet", "--short", "HEAD"], path)
        if path.is_dir()
        else None
    )
    branch = (head or "").strip()
    if branch:
        with _cache_lock:
            if len(_heads) >= 512:
                _heads.clear()
            _heads[folder] = (now, branch)
    return branch


def _checked_out(record: PaneBranchRecord) -> PaneBranch | None:
    if not record.folder:
        return None  # an empty path would be this process's own directory
    branch = _head_branch(record.folder)
    return PaneBranch(branch, record.folder, checked_out=True) if branch else None


def pane_branch(record: PaneBranchRecord) -> PaneBranch | None:
    """The branch a pane's work belongs to.

    In this order: the branch its session created or last changed a checkout
    of, whichever is newer, and failing both the branch checked out where the
    pane runs. A detached HEAD has none.
    """
    return _own_branch(record) or _checked_out(record)


#: A pane header lists this many branches of one session at most.
MAX_PANE_BRANCHES = 8


def pane_branches(record: PaneBranchRecord) -> list[PaneBranch]:
    """The first :data:`MAX_PANE_BRANCHES` of :func:`ranked_branches`."""
    return ranked_branches(record)[:MAX_PANE_BRANCHES]


def ranked_branches(record: PaneBranchRecord) -> list[PaneBranch]:
    """Every branch a pane's session has worked on.

    The branch it works in now comes first, then the others it created or
    changed a checkout of, newest first. A branch that is gone locally is
    listed ``unproven``. The branch that merely happens to be checked out
    where the pane runs is the answer only for a session with no branch of
    its own.
    """
    current = _own_branch(record)
    others: dict[str, tuple[float, PaneBranch]] = {}
    for created in _creations_of(record):
        if current is not None and created.branch == current.branch:
            continue
        if created.branch not in others:
            others[created.branch] = (
                created.created_at,
                PaneBranch(
                    created.branch,
                    created.folder,
                    _since(created),
                    unproven=not created.confirmed,
                ),
            )
    for branch, at in _worked(record):
        if current is not None and branch == current.branch:
            continue
        known = others.get(branch)
        # A created branch keeps its creation time: it tells its pull request
        # from an older one of the same name. Work in a checkout proves it.
        others[branch] = (
            max(at, known[0]) if known else at,
            replace(known[1], unproven=False) if known else PaneBranch(branch, record.folder),
        )
    ranked = [branch for _, branch in sorted(others.values(), key=lambda e: e[0], reverse=True)]
    listed = [current, *ranked] if current is not None else ranked
    if not listed:
        fallback = _checked_out(record)
        return [fallback] if fallback is not None else []
    return listed
