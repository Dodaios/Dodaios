"""Read-only GitHub status for the branch each coding session works in.

Unlike the repository overview, this queries the exact remote branch, including
its historical PR when GitHub has deleted the branch after merging. No local
ancestry, terminal output or CI success is treated as proof of a GitHub merge.

A pull request the session opened is listed even when none of its branches
leads there: one in another repository, or from a branch no command names.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from loguru import logger

from dodaios.agentic_ide import git_overview, github_link, session_pull_requests
from dodaios.agentic_ide.github_checks import CheckStatus, checks
from dodaios.agentic_ide.session_branches import (
    MAX_PANE_BRANCHES,
    PaneBranch,
    PaneBranchRecord,
    named_pull_requests,
    ranked_branches,
)
from dodaios.agentic_ide.session_pull_requests import OpenedPullRequest

_QUERY = """
query($owner: String!, $name: String!, $branch: String!, $ref: String!, $prIds: [ID!]!) {
  nodes(ids: $prIds) { ... on PullRequest { ...PR } }
  repository(owner: $owner, name: $name) {
    ref(qualifiedName: $ref) {
      target { ... on Commit { oid statusCheckRollup { ...Rollup } } }
      associatedPullRequests(first: 20, orderBy: {field: UPDATED_AT, direction: DESC}) {
        nodes { ...PR }
      }
    }
    pullRequests(headRefName: $branch, first: 20,
                 orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { ...PR } }
    openPullRequests: pullRequests(headRefName: $branch, states: [OPEN], first: 20,
                 orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { ...PR } }
  }
}
"""
_PULL_REQUEST_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) { ...PR } }
}
"""
_FRAGMENTS = """
fragment PR on PullRequest {
  id number url title state isDraft isInMergeQueue headRefName headRefOid createdAt
  autoMergeRequest { enabledAt }
  additions deletions
  locked mergeable mergeStateStatus reviewDecision
  headRepository { nameWithOwner }
  commits(last: 1) { nodes { commit { oid statusCheckRollup { ...Rollup } } } }
}
fragment Rollup on StatusCheckRollup {
  state contexts(first: 100) {
    totalCount checkRunCountsByState { state count } statusContextCountsByState { state count }
    nodes {
    __typename
    ... on CheckRun { name status conclusion detailsUrl checkSuite { workflowRun { url } } }
    ... on StatusContext { context state targetUrl }
  } }
}
"""


@dataclass(frozen=True, slots=True)
class Checkout:
    repo: str
    branch: str
    head: str
    created_at: float = 0


def _git(folder: Path, *args: str) -> str:
    return (git_overview._out(list(args), folder) or "").strip()


_settings: dict[tuple[str, tuple[str, ...]], tuple[float, str]] = {}
_settings_lock = threading.Lock()
# A repository's remotes change when someone edits its configuration, not from
# one read to the next.
_SETTINGS_TTL = 60


def _setting(folder: Path, *args: str) -> str:
    """A remote's name or address, asked of git once a minute.

    Each git call is a process of its own, and three of them per branch were
    most of the git time a read spent. Only an answer git gave is kept: a
    call that failed (locked, timed out) is asked again on the next read.
    """
    key = (str(folder), args)
    now = time.monotonic()
    with _settings_lock:
        known = _settings.get(key)
    if known is not None and now - known[0] < _SETTINGS_TTL:
        return known[1]
    result = git_overview._run(list(args), folder)
    if result is None:
        return ""
    if result.returncode == 0:
        value = str(result.stdout).strip()
    elif args[0] == "config" and result.returncode == 1:
        # `git config --get` exits 1 for an option that is not set: an answer.
        value = ""
    elif args[:2] == ("remote", "get-url") and "No such remote" in str(
        getattr(result, "stderr", "") or ""
    ):
        # A checkout without that remote: an answer too. Unkept, every thread
        # of a local-only repository asked git again on every read.
        value = ""
    else:
        return ""
    with _settings_lock:
        if len(_settings) >= 512:
            _settings.clear()
        _settings[key] = (now, value)
    return value


# One process answers for every branch of a checkout. The sidebar asks about
# each coding thread on its own, and a start with 259 threads in 12
# repositories launched 460 to 484 git processes for it (measured 2026-12-15),
# two or more per thread; on Windows a process costs 50 to 200 ms.
_BRANCHES_TTL = 5
_BRANCH_FORMAT = (
    "--format=%(objectname)%09%(upstream:remotename)%09%(upstream:remoteref)%09%(refname)"
)
_branches: dict[str, tuple[float, dict[str, tuple[str, str, str]]]] = {}
_branches_lock = threading.Lock()
_branch_reads: dict[str, threading.Lock] = {}


def _local_branches(folder: Path) -> dict[str, tuple[str, str, str]]:
    """Head, upstream remote and upstream ref of every local branch, by ref name.

    Read once for all the threads of a checkout that ask within a few
    seconds; the ones that ask while the read runs wait for it instead of
    starting their own. An empty answer is not kept: git gave none (locked,
    timed out), or the repository has no branch yet, and both are asked again.
    """
    key = str(folder)
    with _branches_lock:
        known = _branches.get(key)
        reading = _branch_reads.setdefault(key, threading.Lock())
    if known is not None and time.monotonic() - known[0] < _BRANCHES_TTL:
        return known[1]
    with reading:
        with _branches_lock:
            known = _branches.get(key)
        if known is not None and time.monotonic() - known[0] < _BRANCHES_TTL:
            return known[1]
        table: dict[str, tuple[str, str, str]] = {}
        for line in _git(folder, "for-each-ref", _BRANCH_FORMAT, "refs/heads").splitlines():
            head, upstream, ref, full_ref = (line.split("\t") + ["", "", ""])[:4]
            if full_ref:
                table[full_ref] = (head, upstream, ref)
        if table:
            with _branches_lock:
                if len(_branches) >= 512:
                    _branches.clear()
                    _branch_reads.clear()
                _branches[key] = (time.monotonic(), table)
        return table


def _push_remote(folder: Path, branch: str) -> str:
    """``branch.<name>.pushRemote``, from one read of all of them per checkout a minute."""
    listed = _setting(folder, "config", "--get-regexp", r"^branch\..*\.pushremote$")
    wanted = f"branch.{branch}.pushremote"
    for line in listed.splitlines():
        name, _, value = line.partition(" ")
        if name == wanted:
            return value.strip()
    return ""


def _repository(url: str) -> str:
    """Accept GitHub hosts exactly, never a hostname containing github.com."""
    match = re.fullmatch(r"git@github\.com:([^/]+/[^/]+?)(?:\.git)?/?", url)
    if match:
        repo = match[1]
    else:
        try:
            parsed = urlsplit(url)
        except ValueError:
            logger.debug("Session GitHub status: ignoring a malformed remote URL")
            return ""
        if parsed.scheme not in {"https", "ssh"} or parsed.hostname != "github.com":
            return ""
        repo = parsed.path.strip("/").removesuffix(".git")
    return repo if github_link.REPO_RE.fullmatch(repo) else ""


def checkout(folder: str | Path, branch: str = "", created_at: float = 0) -> Checkout | None:
    """Resolve the owned branch's remote; never follow a shared checkout's HEAD."""
    path = Path(folder)
    if not path.is_dir():
        return None
    if not branch:
        return None
    head, upstream, ref = _local_branches(path).get(f"refs/heads/{branch}", ("", "", ""))
    # A configured push remote takes precedence in triangular fork workflows.
    push = _push_remote(path, branch)
    push = push or _setting(path, "config", "--get", "remote.pushDefault")
    remote = push or upstream or "origin"
    if remote == "." or remote.startswith("-"):
        return None
    url = _setting(path, "remote", "get-url", remote)
    repo = _repository(url)
    if not repo:
        return None
    remote_branch = (
        ref.removeprefix("refs/heads/") if ref and (not push or push == upstream) else branch
    )
    return Checkout(repo, remote_branch, head, created_at)


@dataclass(slots=True)
class BranchStatus:
    repo: str
    branch: str
    url: str
    published: bool = False
    owned: bool = True
    available: bool = True
    reason: str = ""
    fetched_at: float = 0
    # branch | draft | open | queued | merged | closed
    state: str = "branch"
    number: int | None = None
    ci: CheckStatus = field(default_factory=CheckStatus)
    ci_stale: bool = False
    merge_status: str = ""
    review: str = ""
    # GitHub merges it by itself once everything it requires is met.
    auto_merge: bool = False
    locked: bool = False
    # The pull request's title and its size in changed lines.
    title: str = ""
    additions: int = 0
    deletions: int = 0
    # The session's other branches, newest first; set on the one a header shows.
    others: list[BranchStatus] = field(default_factory=list)
    # Branches of the session beyond the ones read from GitHub: the list is "N+".
    more: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _Snapshot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    payload: dict[str, Any] = field(default_factory=dict)
    fetched_at: float = 0
    reason: str = ""
    pr_ids: list[str] = field(default_factory=list)
    # The pull request is merged or closed: that verdict is read again rarely.
    settled: bool = False
    failures: int = 0
    backoff_until: float = 0
    # (repository in lower case, branch or "#<number>"), for `changed_here`.
    subject: tuple[str, str] = ("", "")


#: States a pull request does not leave by itself.
SETTLED_STATES = frozenset({"merged", "closed"})
_LIVE_TTL = 45
# A session's finished branches are listed beside its current one. Reading each
# of them every 45 seconds would spend the hourly GitHub budget on answers that
# no longer change; a reopened or reused branch shows up after this long.
_SETTLED_TTL = 300
_BACKOFF_BASE_S = 15.0
_BACKOFF_MAX_S = 120.0
_BATCH_MAX_BRANCHES = 12


@lru_cache(maxsize=256)
def _slot(repo: str, branch: str, credential_id: str) -> _Snapshot:
    # Only a credential fingerprint is retained in the cache key, never a token.
    return _Snapshot(subject=(repo.lower(), branch))


#: When a pull request was last changed from this app, by `_Snapshot.subject`.
_changed: dict[tuple[str, str], float] = {}


def _changed_since(cached: _Snapshot) -> bool:
    """This app changed the pull request after GitHub's cached answer about it."""
    return cached.fetched_at <= _changed.get(cached.subject, 0.0)


_slot_lock = threading.Lock()
# Per-credential outage backoff (failures, backoff_until_ts, last_reason).
_outage_lock = threading.Lock()
_cred_outage: dict[str, tuple[int, float, str]] = {}


def _is_outage_error(exc: github_link.GitHubError) -> bool:
    code = str(getattr(exc, "code", "") or "").lower()
    if code in ("unreachable", "rate_limited", "timeout", "server_error"):
        return True
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in ("could not be reached", "rate limit", "timed out", "temporarily unavailable")
    )


def _active_outage_reason(cred_id: str, now: float) -> str | None:
    with _slot_lock:
        empty = _slot.cache_info().currsize == 0
    with _outage_lock:
        if empty:
            _cred_outage.clear()
            return None
        state = _cred_outage.get(cred_id)
        if state is not None and now < state[1]:
            return state[2]
        return None


def _note_outage_failure(cred_id: str, reason: str, now: float) -> float:
    with _outage_lock:
        prev = _cred_outage.get(cred_id)
        failures = (prev[0] + 1) if prev is not None else 1
        delay = min(_BACKOFF_MAX_S, _BACKOFF_BASE_S * (2 ** min(failures - 1, 4)))
        until = now + delay
        _cred_outage[cred_id] = (failures, until, reason)
        return until


def _clear_outage(cred_id: str) -> None:
    with _outage_lock:
        _cred_outage.pop(cred_id, None)


def _apply_snapshot_payload(cached: _Snapshot, target: Checkout, payload: dict[str, Any]) -> None:
    cached.payload = payload
    candidates = _pull_requests(payload)
    matching = [pr for pr in candidates if pr.get("id") and _same_branch(pr, target)]
    matching.sort(key=lambda pr: (pr.get("state") != "OPEN", -int(pr.get("number") or 0)))
    cached.pr_ids = [str(matching[0]["id"])] if matching else cached.pr_ids
    cached.reason = ""
    cached.failures = 0
    cached.backoff_until = 0.0
    read = parse_status(target, payload, 0)
    # Neither a finished pull request nor a branch that exists nowhere
    # changes from one poll to the next.
    cached.settled = read.state in SETTLED_STATES or not (read.published or target.head)
    cached.fetched_at = time.time()


def _apply_snapshot_error(
    cached: _Snapshot, cred_id: str, exc: github_link.GitHubError
) -> None:
    now = time.time()
    cached.reason = str(exc)
    cached.failures += 1
    if _is_outage_error(exc):
        cached.backoff_until = _note_outage_failure(cred_id, cached.reason, now)
    else:
        delay = min(_BACKOFF_MAX_S, _BACKOFF_BASE_S * (2 ** min(cached.failures - 1, 4)))
        cached.backoff_until = now + delay
    cached.fetched_at = now


def _snapshot_is_fresh(cached: _Snapshot, live_ttl: float, now: float) -> bool:
    if cached.fetched_at <= 0 or _changed_since(cached):
        return False
    if cached.reason and now < cached.backoff_until:
        return True
    ttl = _SETTLED_TTL if cached.settled and not cached.reason else live_ttl
    return now - cached.fetched_at < ttl


def _snapshot(target: Checkout, token: str, live_ttl: float = _LIVE_TTL) -> _Snapshot:
    # Reads run side by side: two of them must find the same slot, never make
    # one each and ask GitHub twice.
    cred_id = hashlib.sha256(token.encode()).hexdigest()
    with _slot_lock:
        cached = _slot(target.repo, target.branch, cred_id)
    with cached.lock:
        now = time.time()
        if _snapshot_is_fresh(cached, live_ttl, now):
            return cached
        if cached.fetched_at > 0:
            outage = _active_outage_reason(cred_id, now)
            if outage is not None:
                cached.reason = outage
                cached.fetched_at = now
                return cached
        owner, name = target.repo.split("/", 1)
        try:
            payload = github_link.graphql(
                token,
                _QUERY + _FRAGMENTS,
                {
                    "owner": owner,
                    "name": name,
                    "branch": target.branch,
                    "ref": f"refs/heads/{target.branch}",
                    "prIds": cached.pr_ids,
                },
            )
            if not isinstance((payload.get("data") or {}).get("repository"), dict):
                raise github_link.GitHubError("GitHub did not return this repository.")
            _clear_outage(cred_id)
            _apply_snapshot_payload(cached, target, payload)
        except github_link.GitHubError as exc:
            # Retain only identity evidence on failure. The UI suppresses all
            # previous success/merge colours while available is false.
            _apply_snapshot_error(cached, cred_id, exc)
        return cached


def _build_repo_batch_query(
    owner: str, name: str, entries: list[tuple[Checkout, _Snapshot]]
) -> tuple[str, dict[str, Any]]:
    var_defs = ["$owner: String!", "$name: String!", "$prIds: [ID!]!"]
    fields: list[str] = []
    variables: dict[str, Any] = {"owner": owner, "name": name}
    all_pr_ids: list[str] = []
    for idx, (target, cached) in enumerate(entries):
        var_defs.extend((f"$b{idx}: String!", f"$r{idx}: String!"))
        variables[f"b{idx}"] = target.branch
        variables[f"r{idx}"] = f"refs/heads/{target.branch}"
        for pid in cached.pr_ids:
            if pid not in all_pr_ids:
                all_pr_ids.append(pid)
        fields.append(
            f"ref{idx}: ref(qualifiedName: $r{idx}) {{"
            f" target {{ ... on Commit {{ oid statusCheckRollup {{ ...Rollup }} }} }}"
            f" associatedPullRequests(first: 20,"
            f" orderBy: {{field: UPDATED_AT, direction: DESC}}) {{ nodes {{ ...PR }} }} }}"
            f" prs{idx}: pullRequests(headRefName: $b{idx}, first: 20,"
            f" orderBy: {{field: UPDATED_AT, direction: DESC}}) {{ nodes {{ ...PR }} }}"
            f" open{idx}: pullRequests(headRefName: $b{idx}, states: [OPEN], first: 20,"
            f" orderBy: {{field: UPDATED_AT, direction: DESC}}) {{ nodes {{ ...PR }} }}"
        )
    variables["prIds"] = all_pr_ids
    query = (
        f"query({', '.join(var_defs)}) {{"
        f" nodes(ids: $prIds) {{ ... on PullRequest {{ ...PR }} }}"
        f" repository(owner: $owner, name: $name) {{ {' '.join(fields)} }} }}"
    )
    return query + _FRAGMENTS, variables


def _fetch_repo_batch(
    repo: str,
    entries: list[tuple[Checkout, _Snapshot]],
    token: str,
    cred_id: str,
    live_ttl: float,
) -> bool:
    """Query multiple stale branches of ``repo`` in ONE GraphQL POST.

    Returns ``False`` only when a monkeypatched single-branch test stub is in
    use so the caller falls back cleanly to per-branch ``_snapshot``.
    """
    owner, name = repo.split("/", 1)
    query, variables = _build_repo_batch_query(owner, name, entries)
    try:
        payload = github_link.graphql(token, query, variables)
    except KeyError:
        logger.debug("Session GitHub status: batch query fell back to single-branch mode")
        return False
    except github_link.GitHubError as exc:
        for _target, cached in entries:
            with cached.lock:
                _apply_snapshot_error(cached, cred_id, exc)
        return True
    data = payload.get("data") or {}
    repo_data = data.get("repository")
    if not isinstance(repo_data, dict):
        err = github_link.GitHubError("GitHub did not return this repository.")
        for _target, cached in entries:
            with cached.lock:
                _apply_snapshot_error(cached, cred_id, err)
        return True
    if "ref0" not in repo_data:
        return False
    _clear_outage(cred_id)
    nodes_by_id = {
        str(node["id"]): node
        for node in (data.get("nodes") or [])
        if isinstance(node, dict) and node.get("id")
    }
    for idx, (target, cached) in enumerate(entries):
        with cached.lock:
            if _snapshot_is_fresh(cached, live_ttl, time.time()):
                continue
            item_nodes = [nodes_by_id[pid] for pid in cached.pr_ids if pid in nodes_by_id]
            sliced = {
                "data": {
                    "nodes": item_nodes,
                    "repository": {
                        "ref": repo_data.get(f"ref{idx}"),
                        "pullRequests": repo_data.get(f"prs{idx}"),
                        "openPullRequests": repo_data.get(f"open{idx}"),
                    },
                }
            }
            _apply_snapshot_payload(cached, target, sliced)
    return True


def _fetch_snapshots(
    wanted: list[Checkout], token: str, live_ttl: float
) -> dict[Checkout, _Snapshot]:
    """Fetch snapshots for ``wanted``, batching stale branches per repository."""
    if not wanted:
        return {}
    cred_id = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    slots: dict[Checkout, _Snapshot] = {}
    stale_by_repo: dict[str, list[tuple[Checkout, _Snapshot]]] = {}
    with _slot_lock:
        for target in wanted:
            slots[target] = _slot(target.repo, target.branch, cred_id)
    for target, cached in slots.items():
        with cached.lock:
            if _snapshot_is_fresh(cached, live_ttl, now):
                continue
            if cached.fetched_at > 0:
                outage = _active_outage_reason(cred_id, now)
                if outage is not None:
                    cached.reason = outage
                    cached.fetched_at = now
                    continue
            stale_by_repo.setdefault(target.repo, []).append((target, cached))

    fallback_targets: list[Checkout] = []
    batch_jobs: list[tuple[str, list[tuple[Checkout, _Snapshot]]]] = []
    for repo, entries in stale_by_repo.items():
        if len(entries) == 1:
            fallback_targets.append(entries[0][0])
            continue
        for start in range(0, len(entries), _BATCH_MAX_BRANCHES):
            chunk = entries[start : start + _BATCH_MAX_BRANCHES]
            if len(chunk) == 1:
                fallback_targets.append(chunk[0][0])
            else:
                batch_jobs.append((repo, chunk))

    if batch_jobs:
        results = _each(
            lambda job: _fetch_repo_batch(job[0], job[1], token, cred_id, live_ttl),
            batch_jobs,
        )
        for (_repo, chunk), ok in zip(batch_jobs, results, strict=True):
            if not ok:
                fallback_targets.extend(target for target, _cached in chunk)

    if fallback_targets:
        _each(lambda target: _snapshot(target, token, live_ttl), fallback_targets)
    return slots


def _pull_requests(payload: dict[str, Any]) -> list[dict[str, Any]]:
    repo = (payload.get("data") or {}).get("repository") or {}
    ref = repo.get("ref") or {}
    prs = list((ref.get("associatedPullRequests") or {}).get("nodes") or [])
    prs += (repo.get("pullRequests") or {}).get("nodes") or []
    prs += (repo.get("openPullRequests") or {}).get("nodes") or []
    prs += (payload.get("data") or {}).get("nodes") or []
    return [pr for pr in prs if isinstance(pr, dict)]


def _same_branch(pr: dict[str, Any], target: Checkout) -> bool:
    from datetime import datetime

    owner = (pr.get("headRepository") or {}).get("nameWithOwner", "")
    if owner.casefold() != target.repo.casefold() or pr.get("headRefName") != target.branch:
        return False
    if target.created_at and pr.get("createdAt"):
        try:
            created = datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00")).timestamp()
        except ValueError:
            logger.debug("Session GitHub status: malformed pull request creation time")
            return False
        if created < target.created_at - 5:
            return False
    return True


def _describe(status: BranchStatus, pr: dict[str, Any]) -> None:
    """Put what GitHub says about a pull request on ``status``."""
    status.published = True  # Survives GitHub's delete-branch-after-merge.
    status.state = git_overview._pr_state(pr)
    status.number = int(pr["number"])
    status.url = str(pr["url"])
    status.merge_status = str(pr.get("mergeStateStatus") or "UNKNOWN").lower()
    status.review = str(pr.get("reviewDecision") or "").lower()
    status.auto_merge = bool(pr.get("autoMergeRequest"))
    status.locked = bool(pr.get("locked"))
    status.title = str(pr.get("title") or "")
    status.additions = int(pr.get("additions") or 0)
    status.deletions = int(pr.get("deletions") or 0)


def _last_commit(pr: dict[str, Any]) -> dict[str, Any]:
    commits = (pr.get("commits") or {}).get("nodes") or []
    return (commits[-1].get("commit") or {}) if commits else {}


def parse_status(target: Checkout, payload: dict[str, Any], fetched_at: float) -> BranchStatus:
    status = BranchStatus(
        repo=target.repo,
        branch=target.branch,
        url=f"https://github.com/{target.repo}/tree/{quote(target.branch, safe='')}",
        fetched_at=fetched_at,
    )
    repo = (payload.get("data") or {}).get("repository") or {}
    ref = repo.get("ref") or {}
    tip = ref.get("target") or {}
    oid = str(tip.get("oid") or "")
    status.published = bool(oid)
    prs = _pull_requests(payload)
    relevant = []
    for pr in prs:
        if not _same_branch(pr, target):
            continue
        live = pr.get("state") == "OPEN"
        # A reused branch must not inherit a historical merge/close verdict.
        if live or (not oid or pr.get("headRefOid") == oid):
            relevant.append(pr)
    relevant.sort(key=lambda pr: (pr.get("state") != "OPEN", -int(pr.get("number") or 0)))
    pr = relevant[0] if relevant else None
    rollup = tip.get("statusCheckRollup")
    if pr:
        _describe(status, pr)
        commit = _last_commit(pr)
        # PR checks are usable only for the current remote tip (or a deleted
        # branch). A stale PR must never override a newer pushed commit's CI.
        if not oid or commit.get("oid") == oid:
            oid = str(commit.get("oid") or oid)
            rollup = commit.get("statusCheckRollup") or rollup
    status.ci = checks(rollup, oid)
    status.ci_stale = bool(oid and target.head != oid)
    if status.ci.state != "none" and not status.ci.url:
        status.ci.url = (
            f"{status.url}/checks"
            if pr
            else f"https://github.com/{target.repo}/commit/{oid}/checks"
        )
    return status


@lru_cache(maxsize=512)
def _pull_slot(url: str, credential_id: str) -> _Snapshot:
    # GitHub's own address: https://github.com/<owner>/<name>/pull/<number>.
    parts = urlsplit(url).path.strip("/").split("/")
    repo = "/".join(parts[:2]).lower()
    return _Snapshot(subject=(repo, f"#{parts[-1]}"))


#: A merged pull request stays merged; only its title can still change.
_MERGED_TTL = 3600


def _pull_request_status(
    pull: OpenedPullRequest, token: str, live_ttl: float = _LIVE_TTL
) -> BranchStatus | None:
    """GitHub's state of one pull request; None while it has never been read."""
    with _slot_lock:
        cached = _pull_slot(pull.url, hashlib.sha256(token.encode()).hexdigest())
    with cached.lock:
        state = git_overview._pr_state(cached.payload) if cached.payload else ""
        settled = state in SETTLED_STATES and not cached.reason
        ttl = live_ttl
        if settled:
            ttl = _MERGED_TTL if state == "merged" else _SETTLED_TTL
        if time.time() - cached.fetched_at >= ttl or _changed_since(cached):
            owner, name = pull.repo.split("/", 1)
            try:
                answer = github_link.graphql(
                    token,
                    _PULL_REQUEST_QUERY + _FRAGMENTS,
                    {"owner": owner, "name": name, "number": pull.number},
                )
                found = ((answer.get("data") or {}).get("repository") or {}).get("pullRequest")
                if not isinstance(found, dict):
                    raise github_link.GitHubError("GitHub did not return this pull request.")
                cached.payload, cached.reason = found, ""
            except github_link.GitHubError as exc:
                # As for a branch: only the identity of the last answer is
                # kept, and the UI shows no state while it is unavailable.
                cached.reason = str(exc)
            cached.fetched_at = time.time()
            settled = not cached.reason and (
                git_overview._pr_state(cached.payload) in SETTLED_STATES
            )
        if not cached.payload:
            return None
        pr, reason, fetched_at = cached.payload, cached.reason, cached.fetched_at
    status = BranchStatus(
        repo=pull.repo,
        branch=str(pr.get("headRefName") or ""),
        url=pull.url,
        available=not reason,
        reason=reason,
        fetched_at=time.time() if settled else fetched_at,
    )
    _describe(status, pr)
    commit = _last_commit(pr)
    status.ci = checks(commit.get("statusCheckRollup"), str(commit.get("oid") or ""))
    if status.ci.state != "none" and not status.ci.url:
        status.ci.url = f"{status.url}/checks"
    return status


#: Git and GitHub calls one read of a workspace makes side by side.
_PARALLEL_READS = 6


def _each(function: Callable[[Any], Any], items: Sequence[Any]) -> list[Any]:
    """``function`` over ``items`` in order; side by side when there are several."""
    if len(items) <= 1:
        return [function(item) for item in items]
    with ThreadPoolExecutor(
        max_workers=min(_PARALLEL_READS, len(items)), thread_name_prefix="pane-github-read"
    ) as pool:
        return list(pool.map(function, items))


#: Item-level failures are logged once per ``what`` per window, with the count
#: of suppressed repeats; every failure also feeds the burst counter that
#: slows board reads while the failure path is systemic.
_FAILURE_LOG_EVERY_S = 60.0
_failure_log_lock = threading.Lock()
_failure_log_state: dict[str, list[float]] = {}
_item_failure_times: deque[float] = deque(maxlen=2048)
_ITEM_FAILURE_WINDOW_S = 60.0
#: This many item failures inside the window reads as a broken path (e.g. a
#: git that cannot spawn on this machine), not one bad pane: every board rests.
_ITEM_FAILURE_BURST = 10


def _note_failure(what: str) -> None:
    """Count one tolerant-read failure; log the first of a burst, then summaries."""
    now = time.monotonic()
    with _failure_log_lock:
        _item_failure_times.append(now)
        state = _failure_log_state.setdefault(what, [0.0, 0])
        if now - state[0] < _FAILURE_LOG_EVERY_S:
            state[1] += 1
            return
        suppressed = state[1]
        state[0], state[1] = now, 0
    if suppressed:
        logger.warning(
            "Session GitHub status: {} failed ({} more since the last report)", what, suppressed
        )
    else:
        # Inside the caller's ``except``: the traceback belongs to this failure.
        logger.opt(exception=True).warning("Session GitHub status: {} failed", what)


def _item_failure_burst() -> int:
    """Item failures inside the recent window; holds ``_failure_log_lock`` briefly."""
    cutoff = time.monotonic() - _ITEM_FAILURE_WINDOW_S
    with _failure_log_lock:
        while _item_failure_times and _item_failure_times[0] < cutoff:
            _item_failure_times.popleft()
        return len(_item_failure_times)


def _tolerant(function: Callable[[Any], Any], fallback: Any, what: str) -> Callable[[Any], Any]:
    """``function``, answering ``fallback`` where it fails for one item.

    One pane whose record or checkout cannot be read must not cost every other
    pane of the workspace its status.
    """

    def run(item: Any) -> Any:
        try:
            return function(item)
        except Exception:  # noqa: BLE001 - logged; the other panes still get read
            _note_failure(what)
            return fallback

    return run


def _foreground(listed: list[BranchStatus]) -> BranchStatus:
    """The branch a header shows: unfinished work before finished work.

    ``listed`` leads with the branch the pane works in now. It stays in front
    unless its pull request is merged or closed while another branch of the
    session is still open; then the open one is what the pane still owes.
    """
    return next((status for status in listed if status.state not in SETTLED_STATES), listed[0])


def _first_few(ranked: list[list[Any]]) -> list[list[Any]]:
    """Every branch is known locally for free; only the first few are asked of GitHub."""
    return [listed[:MAX_PANE_BRANCHES] for listed in ranked]


#: Pull requests listed for one session beyond those its branches lead to.
#: Most are merged, and a merged one is read once an hour.
_MAX_PULL_REQUESTS = 20


def _without_stand_in(
    owned: list[PaneBranch], opened: list[OpenedPullRequest]
) -> list[PaneBranch]:
    """A session that opened pull requests is not filed under its folder's branch."""
    return [] if opened and owned and owned[0].checked_out else owned


def _branch_statuses(
    owned_branches: list[PaneBranch],
    targets: dict[tuple[str, str, float], Checkout | None],
    snapshots: dict[Checkout, _Snapshot],
    now: float,
) -> list[BranchStatus]:
    """One pane's branches as GitHub knows them; no snapshots without a credential.

    ``now`` is the same for every pane of a read, so panes that share a branch
    get the same answer.
    """
    listed: list[BranchStatus] = []
    for owned in owned_branches:
        target = targets[(owned.folder, owned.branch, owned.created_at)]
        if target is None:
            continue
        snapshot = snapshots.get(target)
        if snapshot is None:
            status = parse_status(target, {}, 0)
            status.available = False
            status.reason = "GitHub is not connected."
        else:
            # A settled verdict is served from a longer cache and does not
            # go stale the way a running check does.
            read_at = now if snapshot.settled else snapshot.fetched_at
            status = parse_status(target, snapshot.payload, read_at)
            status.available = not snapshot.reason
            status.reason = snapshot.reason
        # A branch that is gone locally belongs to this pane only if GitHub
        # shows a pull request opened from it after the pane created it.
        if owned.unproven and (status.number is None or not status.available):
            continue
        listed.append(status)
    return listed


_VALID_PR_STATES = frozenset({"draft", "open", "queued", "merged", "closed"})


def _is_verified_pr(status: BranchStatus) -> bool:
    return (
        status.owned
        and status.published
        and status.number is not None
        and status.state in _VALID_PR_STATES
        and bool(status.repo)
        and bool(status.url)
    )


def _flat_pr_dict(status: BranchStatus) -> dict[str, Any]:
    data = status.to_dict()
    data["others"] = []
    data["more"] = 0
    return data


def _check_status_from_saved(ci_raw: Any) -> CheckStatus:
    if not isinstance(ci_raw, dict):
        return CheckStatus()
    return CheckStatus(
        state=str(ci_raw.get("state") or "none"),
        url=str(ci_raw.get("url") or ""),
        total=int(ci_raw.get("total") or 0),
        passed=int(ci_raw.get("passed") or 0),
        failed=int(ci_raw.get("failed") or 0),
        pending=int(ci_raw.get("pending") or 0),
        running=int(ci_raw.get("running") or 0),
        names=[str(n) for n in (ci_raw.get("names") or []) if isinstance(n, str)],
        commit=str(ci_raw.get("commit") or ""),
        states=[str(s) for s in (ci_raw.get("states") or []) if isinstance(s, str)],
    )


def _status_from_saved(raw: Any) -> BranchStatus | None:
    """Reconstruct a verified BranchStatus from a persisted dict; None if invalid."""
    if not isinstance(raw, dict):
        return None
    number = raw.get("number")
    state = str(raw.get("state") or "")
    repo = str(raw.get("repo") or "").strip()
    url = str(raw.get("url") or "").strip()
    valid_num = isinstance(number, int) and not isinstance(number, bool) and number > 0
    if not (valid_num and state in _VALID_PR_STATES and repo and url):
        return None
    return BranchStatus(
        repo=repo,
        branch=str(raw.get("branch") or ""),
        url=url,
        published=True,
        owned=True,
        available=bool(raw.get("available", True)),
        reason=str(raw.get("reason") or ""),
        fetched_at=float(raw.get("fetched_at") or 0),
        state=state,
        number=number,
        ci=_check_status_from_saved(raw.get("ci")),
        ci_stale=bool(raw.get("ci_stale", False)),
        merge_status=str(raw.get("merge_status") or ""),
        review=str(raw.get("review") or ""),
        auto_merge=bool(raw.get("auto_merge", False)),
        locked=bool(raw.get("locked", False)),
        title=str(raw.get("title") or ""),
        additions=int(raw.get("additions") or 0),
        deletions=int(raw.get("deletions") or 0),
    )


def _load_saved_prs(record: PaneBranchRecord) -> list[BranchStatus]:
    saved_fn = record.saved_prs
    if saved_fn is None:
        return []
    rows = _tolerant(lambda _: saved_fn(), [], "reading saved pull requests")(None)
    if not isinstance(rows, list):
        return []
    out: list[BranchStatus] = []
    seen: set[tuple[str, int]] = set()
    for row in rows:
        status = _status_from_saved(row)
        if status is None or status.number is None:
            continue
        key = (status.repo.casefold(), status.number)
        if key in seen:
            continue
        seen.add(key)
        out.append(status)
    return out


def _seed_status(record: PaneBranchRecord) -> dict[str, Any] | None:
    """Build an immediate board payload from persisted verified PRs, if any."""
    saved = _load_saved_prs(record)
    if not saved:
        return None
    shown = _foreground(saved)
    shown.others = [status for status in saved if status is not shown]
    return shown.to_dict()


def _add_pull_requests(
    by_pane: list[list[BranchStatus]],
    opened_by_pane: list[list[OpenedPullRequest]],
    token: str,
    live_ttl: float,
) -> list[int]:
    """List, for each pane, the pull requests none of its branches led to.

    Returns how many of each pane's were left unread.
    """
    missing = []
    for listed, opened in zip(by_pane, opened_by_pane, strict=True):
        known = {status.url for status in listed}
        missing.append([pull for pull in opened if pull.url not in known])
    first = [pulls[:_MAX_PULL_REQUESTS] for pulls in missing]
    if not token:
        return [len(pulls) for pulls in missing]
    wanted = list(dict.fromkeys(pull for pulls in first for pull in pulls))
    read = _tolerant(
        lambda pull: _pull_request_status(pull, token, live_ttl), None, "reading a pull request"
    )
    found = dict(zip(wanted, _each(read, wanted), strict=True))
    for listed, pulls in zip(by_pane, first, strict=True):
        # Two panes may share a pull request: each gets a status of its own,
        # since the one in front carries the others.
        listed.extend(replace(status) for pull in pulls if (status := found[pull]) is not None)
    return [len(pulls) - len(shown) for pulls, shown in zip(missing, first, strict=True)]


def _merge_saved_opened(
    opened_by_pane: list[list[OpenedPullRequest]],
    saved_by_pane: list[list[BranchStatus]],
) -> list[list[OpenedPullRequest]]:
    """Include persisted verified PRs so GitHub refreshes ones whose branch/transcript vanished."""
    merged: list[list[OpenedPullRequest]] = []
    for opened, saved in zip(opened_by_pane, saved_by_pane, strict=True):
        seen_urls = {pull.url for pull in opened}
        extra = [
            OpenedPullRequest(item.repo, item.number, item.url)
            for item in saved
            if item.number is not None and item.url not in seen_urls
        ]
        merged.append([*opened, *extra])
    return merged


def _restore_missing_saved(
    by_pane: list[list[BranchStatus]],
    saved_by_pane: list[list[BranchStatus]],
    fallback_reason: str,
) -> None:
    """Keep persisted verified PRs visible when GitHub is offline or timed out."""
    for listed, saved in zip(by_pane, saved_by_pane, strict=True):
        if not saved:
            continue
        present = {
            (status.repo.casefold(), status.number)
            for status in listed
            if status.number is not None
        }
        for item in saved:
            if item.number is not None and (item.repo.casefold(), item.number) not in present:
                listed.append(
                    replace(item, available=False, reason=item.reason or fallback_reason)
                )


def _persist_verified_prs(record: PaneBranchRecord, listed: list[BranchStatus]) -> None:
    if record.on_prs is None:
        return
    verified = [_flat_pr_dict(status) for status in listed if _is_verified_pr(status)]
    if verified:
        _tolerant(record.on_prs, None, "saving verified pull requests")(verified)


def statuses(
    records: list[PaneBranchRecord] | dict[str, str], *, live_ttl: float = _LIVE_TTL
) -> dict[str, dict[str, Any] | None]:
    """One result per pane that works in a branch; shared GitHub reads.

    A session that worked on several branches gets the others under
    ``others``, newest first. GitHub is asked again about an unfinished
    branch whose last answer is older than ``live_ttl`` seconds.
    """
    result: dict[str, dict[str, Any] | None] = {}
    # Old route versions supplied only folders: those carry no ownership proof.
    if isinstance(records, dict):
        return {pane: None for pane in records}
    # Every step asks git or GitHub once per pane or branch and waits for the
    # answer. Asked one after another, a workspace with eight branches took
    # ten seconds; side by side it takes about as long as the slowest answer.
    ranked = _each(_tolerant(ranked_branches, [], "reading a pane's branches"), records)
    named = _each(_tolerant(named_pull_requests, [], "reading a pane's pull requests"), records)
    saved_by_pane = [_load_saved_prs(record) for record in records]
    keys = list(
        dict.fromkeys(
            (owned.folder, owned.branch, owned.created_at)
            for owned_branches in _first_few(ranked)
            for owned in owned_branches
        )
    )
    resolve = _tolerant(lambda key: checkout(*key), None, "resolving a branch's remote")
    targets = dict(zip(keys, _each(resolve, keys), strict=True))
    wanted = list(dict.fromkeys(target for target in targets.values() if target is not None))
    credential = (
        github_link.credential() if wanted or any(named) or any(saved_by_pane) else None
    )
    snapshots: dict[Checkout, _Snapshot] = {}
    opened_by_pane: list[list[OpenedPullRequest]] = [[] for _ in records]
    token = ""
    if credential is not None:
        token = credential.token
        snapshots = _fetch_snapshots(wanted, token, live_ttl)
        opened_by_pane = session_pull_requests.opened(token, named)
    opened_by_pane = _merge_saved_opened(opened_by_pane, saved_by_pane)
    ranked = [
        _without_stand_in(every, opened)
        for every, opened in zip(ranked, opened_by_pane, strict=True)
    ]
    now = time.time()
    by_pane = [
        _branch_statuses(owned_branches, targets, snapshots, now)
        for owned_branches in _first_few(ranked)
    ]
    unread = _add_pull_requests(by_pane, opened_by_pane, token, live_ttl)
    fallback_reason = (
        "GitHub is not connected." if credential is None else "GitHub could not be reached."
    )
    _restore_missing_saved(by_pane, saved_by_pane, fallback_reason)
    for record, every, listed, left in zip(records, ranked, by_pane, unread, strict=True):
        _persist_verified_prs(record, listed)
        if not listed:
            result[record.pane] = None
            continue
        shown = _foreground(listed)
        shown.others = [status for status in listed if status is not shown]
        shown.more = max(0, len(every) - MAX_PANE_BRANCHES) + left
        result[record.pane] = shown.to_dict()
    return result


# --------------------------------------------------------------- the board
#
# Reading a workspace takes seconds: every session's record, git in every
# checkout, then GitHub. A header that waited for that showed nothing, or an
# outdated symbol, for as long. So nothing waits: `board` answers with the last
# read at once and brings an outdated one up to date in the background.


@dataclass
class _Board:
    """A workspace's last answer, and whether a newer one is being read."""

    panes: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    # The pane each answer was read for (see `_identity`): a pane that is
    # someone else now is never shown its predecessor's branch.
    read_for: dict[str, str] = field(default_factory=dict)
    # Event-log stamp each answer was read at (for chat threads with events_stamp).
    stamps: dict[str, int | None] = field(default_factory=dict)
    # Wall clock of the last read that finished; None before the first.
    read_at: float | None = None
    reading: bool = False
    # True when every PR on a thread board is settled (merged/closed) or none exist.
    settled: bool = False
    # The last read failed: what is on the board is no longer being kept current.
    failed: bool = False
    # Consecutive failed reads; drives the retry backoff.
    failures: int = 0
    # Monotonic: when the last read started, and when the board was last asked for.
    tried_at: float = float("-inf")
    used_at: float = 0


#: A board this old is read again when it is asked for.
_BOARD_TTL = 45
#: A settled thread board whose event log has not grown rests longer.
_SETTLED_BOARD_TTL = 300
#: A board whose panes changed, or that has no answer yet, waits only this long
#: between attempts, so a read that fails is not retried on every request.
_RETRY_S = 1
#: A failing board backs off exponentially from ``_RETRY_S`` up to this cap, so
#: a broken git/GitHub path is not re-run on every poll.
_FAILURE_BACKOFF_CAP_S = 60.0
#: A tab behind the front one is read again once its answer is this old, so a
#: switch to it finds an answer recent enough to show without a spinner.
_WARM_S = 90
#: How old GitHub's answer about an unfinished branch may get in a tab behind
#: the front one: it keeps the hourly GitHub budget for the tab in front.
_WARM_GITHUB_TTL = 120
#: The longest a request that asked to wait holds on for a running read.
_MAX_WAIT_S = 15
#: High enough that a sidebar with hundreds of threads never thrashes evictions.
_MAX_BOARDS = 1024
#: Maximum concurrent background board reads so a cold sidebar cannot spawn a git storm.
_MAX_CONCURRENT_READS = 4
_read_slots = threading.Semaphore(_MAX_CONCURRENT_READS)
_boards: dict[str, _Board] = {}
_boards_lock = threading.Lock()
# Notified whenever a read finishes, for the requests that wait for one.
_boards_read = threading.Condition(_boards_lock)
# Workspaces in background tabs, queued to be read one after another.
_ahead: dict[str, list[PaneBranchRecord]] = {}
_ahead_running = False
# Set while no read for a tab in front is running: reads ahead wait for it, so
# they never take the machine from the tab someone is looking at.
_front_reads = 0
_front_idle = threading.Event()
_front_idle.set()


def _identity(record: PaneBranchRecord) -> str:
    return "\n".join((record.pane, record.history_id, record.folder, record.created_branch))


def _safe_stamp(record: PaneBranchRecord) -> int | None:
    if record.events_stamp is None:
        return None
    stamp_fn = record.events_stamp
    return _tolerant(lambda _: int(stamp_fn()), None, "reading thread event stamp")(None)


def _is_settled_board(
    records: list[PaneBranchRecord], panes: dict[str, dict[str, Any] | None]
) -> bool:
    """True for a thread board whose PRs are all merged/closed (or absent) and available."""
    if not records or not all(record.events_stamp is not None for record in records):
        return False
    for status in panes.values():
        if status is None:
            continue
        if not isinstance(status, dict):
            return False
        rows = [status, *(status.get("others") or [])]
        for row in rows:
            if not isinstance(row, dict):
                return False
            if row.get("available") is False or row.get("state") not in SETTLED_STATES:
                return False
    return True


def _entry(key: str) -> _Board:
    """The board for ``key``, made on first use; holds ``_boards_lock``."""
    entry = _boards.get(key)
    if entry is None:
        if len(_boards) >= _MAX_BOARDS:
            idle = sorted(
                (name for name, old in _boards.items() if not old.reading),
                key=lambda name: _boards[name].used_at,
            )
            for name in idle[: max(1, len(idle) // 4)]:
                del _boards[name]
        entry = _boards[key] = _Board()
    entry.used_at = time.monotonic()
    return entry


def _read(
    entry: _Board,
    records: list[PaneBranchRecord],
    *,
    front: bool,
    stamps: dict[str, int | None] | None = None,
) -> None:
    global _front_reads
    panes: dict[str, dict[str, Any] | None] | None = None
    try:
        with _read_slots:
            panes = statuses(records, live_ttl=_LIVE_TTL if front else _WARM_GITHUB_TTL)
    except Exception:  # noqa: BLE001 - nothing may leave a board "reading" for good
        logger.opt(exception=True).warning("Session GitHub status: a background read failed")
    finally:
        with _boards_lock:
            if panes is not None:
                entry.panes = panes
                entry.read_for = {record.pane: _identity(record) for record in records}
                entry.stamps = (
                    dict(stamps)
                    if stamps is not None
                    else {record.pane: None for record in records}
                )
                entry.settled = _is_settled_board(records, panes)
                entry.read_at = time.time()
            entry.failed = panes is None
            entry.failures = 0 if panes is not None else entry.failures + 1
            entry.reading = False
            if front:
                _front_reads -= 1
                if not _front_reads:
                    _front_idle.set()
            _boards_read.notify_all()


def _start(target: Callable[[], None], name: str) -> bool:
    try:
        threading.Thread(target=target, name=name, daemon=True).start()
    except RuntimeError:
        # No thread to be had: the read did not start, so nothing may wait for it.
        logger.warning("Session GitHub status: a background read could not start")
        return False
    return True


def _cold_seeds(key: str, records: list[PaneBranchRecord]) -> dict[str, dict[str, Any]]:
    """Persisted PR snapshots for panes not yet cached on ``key`` (reads outside the lock)."""
    with _boards_lock:
        existing = _boards.get(key)
        need_seed = [
            record
            for record in records
            if record.saved_prs is not None
            and (existing is None or record.pane not in existing.panes)
        ]
    seeded: dict[str, dict[str, Any]] = {}
    for record in need_seed:
        seed = _seed_status(record)
        if seed is not None:
            seeded[record.pane] = seed
    return seeded


def _failure_pause(entry: _Board) -> float:
    """Seconds a failed board rests before the next read is allowed."""
    return min(_FAILURE_BACKOFF_CAP_S, _RETRY_S * (2 ** min(max(entry.failures - 1, 0), 6)))


def _board_pause(
    entry: _Board,
    current: dict[str, str],
    record_stamps: dict[str, int | None],
) -> float:
    if entry.failed:
        return _failure_pause(entry)
    if _item_failure_burst() >= _ITEM_FAILURE_BURST:
        return _FAILURE_BACKOFF_CAP_S
    changed = any(entry.read_for.get(pane) != identity for pane, identity in current.items())
    grew = any(
        stamp is not None and entry.stamps.get(pane) != stamp
        for pane, stamp in record_stamps.items()
    )
    if changed or grew or entry.read_at is None:
        return _RETRY_S
    return _SETTLED_BOARD_TTL if entry.settled else _BOARD_TTL


def board(key: str, records: list[PaneBranchRecord], *, wait: float = 0) -> dict[str, Any]:
    """What is known about a workspace's panes, at once.

    ``refreshing`` says a newer answer is being read and worth asking for again;
    ``age`` is how many seconds ago the answer was read (None before the first
    read); ``waiting`` names the panes that have no answer yet; ``failed`` says
    the last read failed, so the answer is not being kept current.

    With ``wait`` the answer waits up to that many seconds for a running read
    to finish, so the caller learns of it the moment it lands instead of on
    its next poll.
    """
    global _front_reads
    current = {record.pane: _identity(record) for record in records}
    record_stamps = {record.pane: _safe_stamp(record) for record in records}
    seeded = _cold_seeds(key, records)
    with _boards_lock:
        entry = _entry(key)
        for pane, status_dict in seeded.items():
            if pane not in entry.panes:
                entry.panes[pane] = status_dict
                entry.read_for[pane] = current[pane]
        # A read for the tab in front replaces its read ahead, if that has not begun.
        _ahead.pop(key, None)
        pause = _board_pause(entry, current, record_stamps)
        start = not entry.reading and time.monotonic() - entry.tried_at >= pause
        if start:
            entry.reading = True
            entry.tried_at = time.monotonic()
            _front_reads += 1
            _front_idle.clear()
    if start and not _start(
        lambda: _read(entry, records, front=True, stamps=record_stamps), "pane-github-status"
    ):
        with _boards_lock:
            entry.reading = False
            _front_reads -= 1
            if not _front_reads:
                _front_idle.set()
    with _boards_lock:
        deadline = time.monotonic() + min(max(wait, 0), _MAX_WAIT_S)
        while entry.reading and (left := deadline - time.monotonic()) > 0:
            _boards_read.wait(left)
        panes = {
            pane: entry.panes[pane]
            for pane, identity in current.items()
            if pane in entry.panes and entry.read_for.get(pane) == identity
        }
        reading = entry.reading
        failed = entry.failed and not reading
        age = None if entry.read_at is None else max(0.0, time.time() - entry.read_at)
    return {
        "panes": panes,
        "refreshing": reading,
        "age": age,
        "waiting": [pane for pane in current if pane not in panes] if reading else [],
        "failed": failed,
    }


def _shows(panes: dict[str, dict[str, Any] | None], repo: str, number: int) -> bool:
    rows = [
        row
        for status in panes.values()
        if isinstance(status, dict)
        for row in (status, *(status.get("others") or []))
        if isinstance(row, dict)
    ]
    return any(
        row.get("number") == number and str(row.get("repo") or "").lower() == repo for row in rows
    )


def changed_here(repo: str, number: int, branch: str = "") -> None:
    """A pull request was just changed from this app: the boards that show it
    ask GitHub again on their next request, instead of showing its old state
    for as long as their cached answers last (minutes for a closed one)."""
    now = time.time()
    repo = repo.lower()
    with _boards_lock:
        # Past the longest time an answer is kept, a mark changes nothing.
        for subject in [key for key, at in _changed.items() if now - at > _MERGED_TTL]:
            del _changed[subject]
        _changed[(repo, f"#{number}")] = now
        if branch:
            _changed[(repo, branch)] = now
        for entry in _boards.values():
            if _shows(entry.panes, repo, number):
                entry.tried_at = float("-inf")


def _due(entry: _Board | None) -> bool:
    """Is a board behind the front one worth reading now? Holds ``_boards_lock``."""
    if entry is None:
        return _item_failure_burst() < _ITEM_FAILURE_BURST
    if entry.reading:
        return False
    if entry.failed:
        return time.monotonic() - entry.tried_at >= _failure_pause(entry)
    if _item_failure_burst() >= _ITEM_FAILURE_BURST:
        return time.monotonic() - entry.tried_at >= _FAILURE_BACKOFF_CAP_S
    if time.monotonic() - entry.tried_at < _WARM_S:
        return False
    return entry.read_at is None or time.time() - entry.read_at >= _WARM_S


def due(key: str) -> bool:
    """Should the tab ``key``, behind the front one, be read ahead now?"""
    with _boards_lock:
        return key not in _ahead and _due(_boards.get(key))


def _drain_ahead() -> None:
    global _ahead_running
    while True:
        _front_idle.wait(timeout=30)
        with _boards_lock:
            if not _ahead:
                _ahead_running = False
                return
            key = next(iter(_ahead))
            records = _ahead.pop(key)
            entry = _boards.get(key)
            if entry is None or not _due(entry):
                continue
            entry.reading = True
            entry.tried_at = time.monotonic()
        _read(entry, records, front=False)


def read_ahead(key: str, records: list[PaneBranchRecord]) -> None:
    """Read a tab nobody is looking at, one after another with the others.

    A tab is read before its first visit, and again whenever its answer is
    older than ``_WARM_S``, for as long as a tab in front is being shown. Its
    header then has a recent answer the moment someone switches to it.
    """
    global _ahead_running
    with _boards_lock:
        if key in _ahead or not _due(_boards.get(key)):
            return
        _entry(key)
        _ahead[key] = records
        if _ahead_running:
            return
        _ahead_running = True
    if not _start(_drain_ahead, "pane-github-ahead"):
        with _boards_lock:
            _ahead_running = False
            _ahead.clear()
