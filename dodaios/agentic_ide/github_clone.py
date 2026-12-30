"""Bring a GitHub repository onto this computer for a thread or a project.

The thread composer and the folder picker list the person's GitHub
repositories next to the folders already connected. A repository that is not
on this computer yet is cloned into ``~/Dodaios/<name>``; the caller then uses
that folder like any other. A repository that is already there, as a connected
folder or as an earlier clone, is reused, never cloned twice or overwritten.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import socket
import stat
import threading
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from loguru import logger

from dodaios.agentic_ide import git_ops, github_link
from dodaios.agentic_ide.git_ops import GitError

#: A large repository on a slow line; the person waits on a spinner meanwhile.
CLONE_TIMEOUT_S = 900.0

_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


@dataclass(slots=True)
class Cloned:
    folder: Path
    repo: str
    #: False when the repository was already on this computer.
    created: bool

    def to_dict(self) -> dict[str, Any]:
        return {"folder": str(self.folder), "repo": self.repo, "created": self.created}


def clone_home() -> Path:
    """Where cloned repositories live: one folder in the person's home.

    ``~/Dodaios``, unless that folder is a git repository itself (someone keeps
    the app's own source there). A clone inside it would be an untracked folder
    in that checkout, so the clones go beside it instead.
    """
    home = Path.home() / "Dodaios"
    if (home / ".git").exists():
        return Path.home() / "Dodaios-repos"
    return home


def _lock_for(repo: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(repo.lower(), threading.Lock())


def _auth_env(token: str) -> dict[str, str]:
    """The GitHub login for this one git call: in the environment, so it is
    neither on the command line nor written into the clone's config."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
    }


def _clone_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def _valid(repo: str) -> str:
    repo = repo.strip()
    name = repo.split("/", 1)[1] if "/" in repo else ""
    # "." and ".." match the name pattern but are not folders of their own.
    if not github_link.REPO_RE.match(repo) or not name.strip("."):
        raise GitError("A repository is written as owner/name.", code="bad_repo")
    return repo


def _destination(repo: str) -> tuple[Path, bool]:
    """(folder, already there). A folder of the same name that holds something
    else is left alone: the owner's name is added, and failing that it stops."""
    owner, name = repo.split("/", 1)
    name = name.removesuffix(".git") or name
    home = clone_home()
    for candidate in (home / name, home / f"{name}-{owner}"):
        if not candidate.exists():
            return candidate, False
        # Only the top of a repository of its own counts: git answers for a
        # plain folder inside another checkout with that checkout's remote.
        if not (candidate / ".git").exists():
            continue
        if github_link.remote_repository(candidate).lower() == repo.lower():
            return candidate, True
    raise GitError(
        f"{home / name} already holds something else. Move it, or connect the folder you want.",
        code="exists",
    )


def _discard(folder: Path) -> None:
    """Remove what a failed clone left behind. Only ever called for a folder
    this module created a moment ago."""

    def _writable(function: Any, path: str, _info: Any) -> None:
        # Git marks its object files read-only; Windows refuses to delete those.
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError as exc:
            logger.debug("GitHub clone: leftover not removed: {}", type(exc).__name__)

    if folder.exists():
        shutil.rmtree(folder, onerror=_writable)


#: Hosts whose DNS answers nobody else controls: a project there needs no pinned address.
_KNOWN_HOSTS = frozenset({"github.com", "gitlab.com", "bitbucket.org", "codeberg.org"})


def _git_pins_an_address() -> bool:
    """``http.curloptResolve`` exists since Git 2.37; an older one ignores it silently."""
    answer = git_ops._run(["version"], Path.home()).stdout
    found = re.search(r"(\d+)\.(\d+)", answer)
    return found is not None and (int(found[1]), int(found[2])) >= (2, 37)


def _public_remote(url: str) -> tuple[str, str]:
    """Accept public HTTPS only and pin Git to the address we checked."""
    from dodaios.core.http_guard import is_public_address

    invalid = GitError("Use a public HTTPS repository URL.", code="bad_url")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/[\w.~/+-]+", url):
        raise invalid
    parts = urlsplit(url)
    host = parts.hostname
    if not host or any(part in {"", ".", ".."} for part in parts.path[1:].split("/")):
        raise invalid
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise invalid from exc
    for entry in addresses:
        ip = ip_address(entry[4][0])
        if is_public_address(ip):
            address = f"[{ip}]" if ip.version == 6 else str(ip)
            return parts.path.split("/")[-1].removesuffix(".git"), f"{host}:443:{address}"
    raise invalid


def start_project(value: str, *, remote: bool) -> Path:
    """Reserve a fresh directory before initializing or cloning into it."""
    name = value.strip()
    if remote:
        url = name.rstrip("/")
        name, resolve = _public_remote(url)
        if resolve.split(":")[0].lower() not in _KNOWN_HOSTS and not _git_pins_an_address():
            raise GitError(
                "This Git cannot be held to the checked address of that host. Update Git to "
                "2.37 or newer, or clone the repository yourself and connect its folder.",
                code="git_too_old",
            )
    if (
        not re.fullmatch(r"[\w. +~-]{1,150}", name)
        or name.endswith((".", " "))
        or name.lower() == ".git"
    ):
        raise GitError("Choose a valid project name.", code="bad_name")
    target = clone_home() / name
    try:
        target.mkdir(parents=True)
    except FileExistsError as exc:
        raise GitError("This folder already exists.", code="exists") from exc
    try:
        if remote:
            result = git_ops._run(
                [
                    "-c",
                    f"http.curloptResolve={resolve}",
                    "-c",
                    "http.followRedirects=false",
                    "-c",
                    "http.proxy=",
                    "-c",
                    "credential.helper=",
                    "clone",
                    "--",
                    url,
                    str(target),
                ],
                target.parent,
                timeout=CLONE_TIMEOUT_S,
                extra_env={"GIT_ALLOW_PROTOCOL": "https", "GIT_LFS_SKIP_SMUDGE": "1"},
            )
            if result.returncode:
                raise GitError("Could not clone this repository.", code="clone_failed")
        else:
            git_ops.init_repository(target)
    except (GitError, OSError):
        _discard(target)
        raise
    return target


def _connected_folder(repo: str) -> Path | None:
    """The connected folder that already is ``repo``, if one exists."""
    folder = linked_folders().get(repo.lower())
    if folder and Path(folder).is_dir():
        return Path(folder)
    return None


def clone_repository(repo: str, cred: github_link.Credential | None) -> Cloned:
    """Clone ``owner/name`` into the clone home, or find it on this computer.

    A connected folder that is the repository is answered first, so a picker
    that asked before it knew which folders are which never downloads a second
    copy of a project the person already has. The GitHub connection's login is
    tried first (private repositories); a second try without it covers a
    public repository and a login that git's own credential helper holds.
    """
    repo = _valid(repo)
    if not git_ops.git_available():
        raise GitError("Git is not installed.", code="missing")
    with _lock_for(repo):
        here = _connected_folder(repo)
        if here is not None:
            return Cloned(folder=here, repo=repo, created=False)
        target, existing = _destination(repo)
        if existing:
            return Cloned(folder=target, repo=repo, created=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        url = _clone_url(repo)
        attempts: list[dict[str, str]] = [_auth_env(cred.token)] if cred else []
        attempts.append({})
        reason = ""
        for env in attempts:
            try:
                result = git_ops._run(
                    ["clone", "--", url, str(target)],
                    target.parent,
                    timeout=CLONE_TIMEOUT_S,
                    extra_env=env,
                )
            except GitError:
                _discard(target)
                raise
            if result.returncode == 0:
                logger.info("GitHub clone: {} is now at {}", repo, target)
                return Cloned(folder=target, repo=repo, created=True)
            reason = git_ops._reason(result)
            _discard(target)
        raise GitError(f"Git could not download {repo}: {reason}", code="clone_failed")


@dataclass(slots=True)
class Linked:
    """A connected folder that is a GitHub repository."""

    project_id: str
    folder: str
    repo: str
    last_opened_at: float


def linked_projects() -> list[Linked]:
    """The connected folders that are a GitHub repository: the one picked for
    the folder, else what its remote points at, under its current GitHub name."""
    from dodaios.agentic_ide.library import list_projects

    linked: list[Linked] = []
    for project in list_projects():
        if project.scratch or not project.path:
            continue
        if not Path(project.path).is_dir():
            continue
        repo = github_link.folder_repository(project.path)
        if repo:
            opened = float(getattr(project, "last_opened_at", 0.0) or 0.0)
            linked.append(Linked(project.id, str(project.path), repo, opened))
    return linked


def linked_repositories(linked: list[Linked] | None = None) -> dict[str, str]:
    """``project id → owner/name`` for the connected folders that are a GitHub
    repository."""
    entries = linked_projects() if linked is None else linked
    return {entry.project_id: entry.repo for entry in entries}


def linked_folders(linked: list[Linked] | None = None) -> dict[str, str]:
    """``owner/name → folder`` for the repositories that are a connected folder
    already, so a picker opens that folder instead of downloading a second copy.
    Of several folders of one repository (worktrees), the one opened last."""
    entries = linked_projects() if linked is None else linked
    folders: dict[str, str] = {}
    newest: dict[str, float] = {}
    for entry in entries:
        key = entry.repo.lower()
        if key not in newest or entry.last_opened_at > newest[key]:
            newest[key] = entry.last_opened_at
            folders[key] = entry.folder
    return folders
