"""Which GitHub repository a workspace folder belongs to, and how to reach GitHub.

The IDE's Git tab asks the person ONCE per folder: "which of your GitHub
repositories is this?" — picked from a list of their own repositories. The
answer is remembered per folder (per repository checkout, so every worktree of
one repository shares it) in a small JSON file under the per-user data
directory, never in the repo and never in ``jarvis.toml``.

GitHub itself is reached over HTTPS with the credential the person already
has, in this order:

1. The app's own GitHub connection (Plugins → GitHub, one browser approval).
2. The GitHub CLI's login (``gh auth token``), for people who use ``gh``.

Nothing here ever asks for a pasted token. Error bodies from GitHub are logged
at debug level and never returned: every failure maps to one fixed sentence.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.core.branding import HTTP_USER_AGENT
from dodaios.core.git_safe import passive_git
from dodaios.core.http_pool import SyncHttpClientPool
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

GRAPHQL_URL = "https://api.github.com/graphql"
#: ``owner/name`` as GitHub allows it.
REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
#: How long the repository list is reused (it changes rarely).
REPOS_TTL_S = 300.0
#: Most repositories listed (three pages of 100).
MAX_REPOS = 300

_POOL = SyncHttpClientPool(timeout_s=20.0)


class GitHubError(RuntimeError):
    """A GitHub call that failed, worded for the person; ``code`` for the UI."""

    def __init__(self, message: str, *, code: str = "error") -> None:
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------ credential


@dataclass(slots=True)
class Credential:
    token: str
    #: ``app`` (the Plugins → GitHub connection) or ``gh`` (the GitHub CLI).
    source: str


def _app_token() -> str | None:
    try:
        from dodaios.marketplace.token_store import TokenStore

        tokens = TokenStore().load("github")
    except Exception as exc:  # keyring unavailable (headless box): try gh next
        logger.debug("GitHub link: app connection unreadable: {}", type(exc).__name__)
        return None
    if tokens is None or tokens.needs_reauth or not tokens.access:
        return None
    return tokens.access


#: How long the GitHub CLI's answer is reused: every review request asks for a
#: credential, and starting ``gh`` each time costs a process per request.
_GH_TOKEN_TTL_S = 120.0
_gh_lock = threading.Lock()
_gh_cached: tuple[float, str | None] | None = None


def _gh_token() -> str | None:
    global _gh_cached
    now = time.monotonic()
    with _gh_lock:
        if _gh_cached is not None and now - _gh_cached[0] < _GH_TOKEN_TTL_S:
            return _gh_cached[1]
    token = _read_gh_token()
    with _gh_lock:
        _gh_cached = (time.monotonic(), token)
    return token


def forget_gh_token() -> None:
    """GitHub refused the token: ask the CLI again next time."""
    global _gh_cached
    with _gh_lock:
        _gh_cached = None


def _read_gh_token() -> str | None:
    # A preview acts in nobody's account, as ``config.get_secret`` answers there.
    if os.environ.get("JARVIS_PREVIEW_SLOT") is not None or shutil.which("gh") is None:
        return None
    env = dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            env=env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.debug("GitHub link: gh auth token failed: {}", type(exc).__name__)
        return None
    token = result.stdout.strip()
    return token if result.returncode == 0 and token else None


def credential() -> Credential | None:
    """The person's GitHub credential, or None when GitHub is not connected."""
    token = _app_token()
    if token:
        return Credential(token=token, source="app")
    token = _gh_token()
    if token:
        return Credential(token=token, source="gh")
    return None


# ------------------------------------------------------------------ GraphQL


def graphql(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """One GraphQL call; raises :class:`GitHubError` with a fixed sentence."""
    try:
        response = _POOL.client().post(
            GRAPHQL_URL,
            json={"query": query, "variables": variables or {}},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": HTTP_USER_AGENT,
            },
        )
    except Exception as exc:  # network down, DNS, TLS: one sentence for all
        logger.debug("GitHub link: request failed: {}", type(exc).__name__)
        raise GitHubError("GitHub could not be reached.", code="unreachable") from exc
    if response.status_code == 401:
        forget_gh_token()
        raise GitHubError(
            "The GitHub connection has expired. Connect GitHub again.", code="not_connected"
        )
    if response.status_code in (403, 429):
        raise GitHubError(
            "GitHub's rate limit is reached; it resets within the hour.", code="rate_limited"
        )
    if response.status_code >= 400:
        logger.debug("GitHub link: HTTP {}", response.status_code)
        raise GitHubError("GitHub could not be reached.", code="unreachable")
    try:
        payload = response.json()
    except ValueError as exc:
        raise GitHubError("GitHub sent an answer that could not be read.") from exc
    if not isinstance(payload, dict):
        raise GitHubError("GitHub sent an answer that could not be read.")
    errors = payload.get("errors")
    if errors and not payload.get("data"):
        logger.debug("GitHub link: GraphQL errors: {}", str(errors)[:300])
        text = str(errors).lower()
        if "could not resolve to a repository" in text:
            raise GitHubError(
                "GitHub does not know this repository, or this account cannot see it.",
                code="repo_missing",
            )
        raise GitHubError("GitHub could not answer this request.")
    return payload


# ------------------------------------------------------------------ repositories

_REPOS_QUERY = """
query($after: String) {
  viewer {
    login
    repositories(first: 100, after: $after,
                 ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER],
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { nameWithOwner description isPrivate isFork url pushedAt }
    }
  }
}
"""


@dataclass(slots=True)
class RepoChoice:
    name: str
    description: str = ""
    private: bool = False
    fork: bool = False
    url: str = ""
    pushed_at: str = ""


_repos_lock = threading.Lock()
_repos_cache: dict[str, tuple[float, str, list[RepoChoice]]] = {}


def list_repositories(cred: Credential, *, refresh: bool = False) -> tuple[str, list[RepoChoice]]:
    """(login, the person's repositories newest-push first), cached for minutes."""
    key = f"{cred.source}:{hash(cred.token)}"
    with _repos_lock:
        cached = _repos_cache.get(key)
        if cached and not refresh and time.time() - cached[0] < REPOS_TTL_S:
            return cached[1], list(cached[2])
    login = ""
    repos: list[RepoChoice] = []
    after: str | None = None
    while len(repos) < MAX_REPOS:
        data = graphql(cred.token, _REPOS_QUERY, {"after": after}).get("data") or {}
        viewer = data.get("viewer") or {}
        login = str(viewer.get("login") or login)
        page = viewer.get("repositories") or {}
        for node in page.get("nodes") or []:
            if isinstance(node, dict) and node.get("nameWithOwner"):
                repos.append(
                    RepoChoice(
                        name=str(node["nameWithOwner"]),
                        description=str(node.get("description") or "")[:200],
                        private=bool(node.get("isPrivate")),
                        fork=bool(node.get("isFork")),
                        url=str(node.get("url") or ""),
                        pushed_at=str(node.get("pushedAt") or ""),
                    )
                )
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        after = info.get("endCursor")
    with _repos_lock:
        _repos_cache[key] = (time.time(), login, repos)
    return login, list(repos)


_BRANCHES_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    refs(refPrefix: "refs/heads/", first: 100, orderBy: {field: TAG_COMMIT_DATE, direction: DESC}) {
      nodes { name }
    }
  }
}
"""

_branches_lock = threading.Lock()
_branches_cache: dict[str, tuple[float, str, list[str]]] = {}
_BRANCHES_TTL_S = 120.0


def list_branches(cred: Credential, repo: str, *, refresh: bool = False) -> tuple[str, list[str]]:
    """Return ``(default_branch, branches)`` for ``owner/name`` via GitHub GraphQL."""
    clean = (repo or "").strip()
    if "/" not in clean:
        raise ValueError(f"Invalid GitHub repository: {clean!r}")
    owner, name = clean.split("/", 1)
    key = f"{cred.source}:{hash(cred.token)}:{clean.lower()}"
    with _branches_lock:
        cached = _branches_cache.get(key)
        if cached and not refresh and time.time() - cached[0] < _BRANCHES_TTL_S:
            return cached[1], list(cached[2])
    data = graphql(cred.token, _BRANCHES_QUERY, {"owner": owner, "name": name}).get("data") or {}
    repository = data.get("repository") or {}
    default_branch = str((repository.get("defaultBranchRef") or {}).get("name") or "").strip()
    nodes = (repository.get("refs") or {}).get("nodes") or []
    branches: list[str] = []
    if default_branch:
        branches.append(default_branch)
    for node in nodes:
        if isinstance(node, dict):
            bname = str(node.get("name") or "").strip()
            if bname and bname not in branches:
                branches.append(bname)
    with _branches_lock:
        _branches_cache[key] = (time.time(), default_branch, branches)
    return default_branch, list(branches)


# ------------------------------------------------------------------ pull requests

#: Most pull requests listed per group (the person's own, waiting for their review).
MAX_PULL_REQUESTS = 30

_PULL_REQUESTS_QUERY = """
query($mine: String!, $review: String!, $first: Int!) {
  viewer { login }
  mine: search(query: $mine, type: ISSUE, first: $first) { nodes { ...pr } }
  review: search(query: $review, type: ISSUE, first: $first) { nodes { ...pr } }
}
fragment pr on PullRequest {
  number title url isDraft updatedAt reviewDecision mergeable
  repository { nameWithOwner }
  author { login }
  mergeQueueEntry { position }
  commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
}
"""
#: Every open pull request the person wrote, and every one waiting for their review.
_MINE_SEARCH = "is:pr is:open author:@me archived:false sort:updated-desc"
_REVIEW_SEARCH = "is:pr is:open review-requested:@me archived:false sort:updated-desc"

_CHECKS = {
    "SUCCESS": "passing",
    "FAILURE": "failing",
    "ERROR": "failing",
    "PENDING": "running",
    "EXPECTED": "running",
}
_REVIEWS = {
    "APPROVED": "approved",
    "CHANGES_REQUESTED": "changes_requested",
    "REVIEW_REQUIRED": "review_required",
}


@dataclass(slots=True)
class OpenPullRequest:
    repo: str
    number: int
    title: str
    url: str = ""
    author: str = ""
    draft: bool = False
    updated_at: str = ""
    #: ``passing``, ``failing``, ``running``, or ``""`` when the head has no checks.
    checks: str = ""
    #: ``approved``, ``changes_requested``, ``review_required``, or ``""``.
    review: str = ""
    #: The branch cannot be merged as it is.
    conflicts: bool = False
    #: It waits in the repository's merge queue.
    queued: bool = False


def _pull_request(node: Any) -> OpenPullRequest | None:
    if not isinstance(node, dict) or not node.get("number"):
        return None
    repo = str((node.get("repository") or {}).get("nameWithOwner") or "")
    if not repo:
        return None
    commits = ((node.get("commits") or {}).get("nodes")) or []
    head = commits[-1] if commits and isinstance(commits[-1], dict) else {}
    rollup = ((head.get("commit") or {}).get("statusCheckRollup")) or {}
    return OpenPullRequest(
        repo=repo,
        number=int(node["number"]),
        title=str(node.get("title") or "")[:300],
        url=str(node.get("url") or ""),
        author=str((node.get("author") or {}).get("login") or ""),
        draft=bool(node.get("isDraft")),
        updated_at=str(node.get("updatedAt") or ""),
        checks=_CHECKS.get(str(rollup.get("state") or ""), ""),
        review=_REVIEWS.get(str(node.get("reviewDecision") or ""), ""),
        conflicts=str(node.get("mergeable") or "") == "CONFLICTING",
        queued=node.get("mergeQueueEntry") is not None,
    )


def open_pull_requests(
    cred: Credential, *, limit: int = MAX_PULL_REQUESTS
) -> tuple[str, list[OpenPullRequest], list[OpenPullRequest]]:
    """``(login, the person's own open pull requests, those waiting for their review)``.

    Across every repository the account can see, newest change first. One
    call, no cache: whoever asks wants the state as it is now.
    """
    first = max(1, min(int(limit), MAX_PULL_REQUESTS))
    data = (
        graphql(
            cred.token,
            _PULL_REQUESTS_QUERY,
            {"mine": _MINE_SEARCH, "review": _REVIEW_SEARCH, "first": first},
        ).get("data")
        or {}
    )
    login = str((data.get("viewer") or {}).get("login") or "")

    def rows(group: str) -> list[OpenPullRequest]:
        nodes = (data.get(group) or {}).get("nodes") or []
        return [row for row in (_pull_request(node) for node in nodes) if row is not None]

    return login, rows("mine"), rows("review")


def pull_request_dicts(rows: list[OpenPullRequest]) -> list[dict[str, Any]]:
    return [
        {
            "repo": row.repo,
            "number": row.number,
            "title": row.title,
            "url": row.url,
            "author": row.author,
            "draft": row.draft,
            "updated_at": row.updated_at,
            "checks": row.checks,
            "review": row.review,
            "conflicts": row.conflicts,
            "queued": row.queued,
        }
        for row in rows
    ]


# ------------------------------------------------------------------ folder → repo


def _store_path() -> Path:
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "agentic_ide" / "github_repos.json"


_store_lock = threading.Lock()


def folder_key(folder: str | Path) -> str:
    """The key a folder's choice is stored under: its main checkout when it is
    a git repository (so every worktree shares one answer), else the folder."""
    path = Path(folder).expanduser()
    try:
        argv, env = passive_git(path, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
        result = subprocess.run(
            argv,
            env=env,
            cwd=str(path),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        common = result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):  # no git: the folder itself is the key
        common = ""
    base = Path(common).parent if common and Path(common).name == ".git" else path
    try:
        base = base.resolve()
    except OSError:  # unresolvable (network drive gone): keep the path as given
        pass
    return os.path.normcase(str(base))


def _load() -> dict[str, str]:
    try:
        raw = json.loads(_store_path().read_text(encoding="utf-8"))
    except FileNotFoundError:  # nothing picked yet on this machine
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("GitHub link: repository choices unreadable, starting empty: {}", exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and REPO_RE.match(v)}


def bound_repository(folder: str | Path) -> str:
    """The ``owner/name`` chosen for this folder, or ``""``."""
    with _store_lock:
        return _load().get(folder_key(folder), "")


def bind_repository(folder: str | Path, repo: str) -> str:
    """Remember ``repo`` for this folder (``""`` forgets it). Returns the key."""
    repo = repo.strip()
    if repo and not REPO_RE.match(repo):
        raise ValueError("A repository is written as owner/name.")
    key = folder_key(folder)
    with _store_lock:
        choices = _load()
        if repo:
            choices[key] = repo
        else:
            choices.pop(key, None)
        target = _store_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(choices, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, target)
    return key


_REMOTE_RE = re.compile(
    r"github\.com[:/]+(?P<owner>[A-Za-z0-9-]+)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/?$"
)


def remote_repository(folder: str | Path) -> str:
    """The GitHub repository this folder's git remote points at, or ``""``.

    Only a suggestion for the picker — ``origin`` first, then any other remote.
    """
    path = Path(folder).expanduser()
    try:
        argv, env = passive_git(path, ["remote", "-v"])
        result = subprocess.run(
            argv,
            env=env,
            cwd=str(path),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.TimeoutExpired):  # no git: nothing to suggest
        return ""
    found: list[tuple[int, str]] = []
    for line in result.stdout.splitlines() if result.returncode == 0 else []:
        parts = line.split()
        if len(parts) < 2:
            continue
        match = _REMOTE_RE.search(parts[1])
        if match:
            found.append((0 if parts[0] == "origin" else 1, f"{match['owner']}/{match['name']}"))
    found.sort(key=lambda item: item[0])
    return found[0][1] if found else ""


#: How long a repository's current name is reused before GitHub is asked again.
_CURRENT_NAME_TTL_S = 6 * 3600.0
#: How long a lookup that got no answer (offline, rate limit) waits to retry.
_CURRENT_NAME_RETRY_S = 600.0
#: A display label waits at most this long for GitHub.
_CURRENT_NAME_TIMEOUT_S = 5.0
_current_lock = threading.Lock()
#: ``owner/name`` (lower case) → (expires at, current ``owner/name``).
_current_names: dict[str, tuple[float, str]] = {}


def _lookup_current_name(repo: str) -> str | None:
    """The ``owner/name`` GitHub serves ``repo`` under now, or None when unknown.

    GitHub keeps answering under a repository's old name after a rename or a
    transfer (the REST API redirects to the repository's id), so a checkout
    whose remote still says the old name works — and only the label is stale.
    """
    import httpx

    owner, name = repo.split("/", 1)
    url = (
        "https://api.github.com/repos/"
        f"{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
    )
    headers = {"Accept": "application/vnd.github+json", "User-Agent": HTTP_USER_AGENT}
    cred = credential()
    if cred is not None:
        headers["Authorization"] = f"Bearer {cred.token}"
    try:
        response = _POOL.client().get(
            url, headers=headers, follow_redirects=True, timeout=_CURRENT_NAME_TIMEOUT_S
        )
    except (httpx.HTTPError, OSError) as exc:  # offline, DNS, TLS: the name as given stays
        logger.debug("GitHub link: current name of {} unknown: {}", repo, type(exc).__name__)
        return None
    if response.status_code != 200:
        logger.debug("GitHub link: current name of {}: HTTP {}", repo, response.status_code)
        return None
    try:
        payload = response.json()
    except ValueError:
        logger.debug("GitHub link: current name of {}: unreadable answer", repo)
        return None
    full = payload.get("full_name") if isinstance(payload, dict) else None
    return full if isinstance(full, str) and REPO_RE.match(full) else None


def current_repository(repo: str) -> str:
    """``repo`` under the name GitHub gives it today (a rename or a transfer
    followed); ``repo`` itself when GitHub cannot say. Cached for hours."""
    clean = (repo or "").strip()
    if not REPO_RE.match(clean):
        return clean
    key = clean.lower()
    now = time.time()
    with _current_lock:
        hit = _current_names.get(key)
        if hit and now < hit[0]:
            return hit[1]
    found = _lookup_current_name(clean)
    ttl = _CURRENT_NAME_TTL_S if found else _CURRENT_NAME_RETRY_S
    with _current_lock:
        _current_names[key] = (now + ttl, found or clean)
    return found or clean


def folder_repository(folder: str | Path) -> str:
    """The GitHub repository a folder works on, under its current name: the
    one picked for the folder, else what its git remote points at."""
    repo = bound_repository(folder) or remote_repository(folder)
    return current_repository(repo) if repo else ""


def repo_dicts(repos: list[RepoChoice]) -> list[dict[str, Any]]:
    return [asdict(repo) for repo in repos]
