"""Reading the IDE's project library as repositories (blocking: git calls and file reads).

The library lists folders. Folio works on repositories, so the folders are
grouped by the main checkout they belong to: a project opened from a worktree
and its main folder are one repository. A folder that is not in git is kept
apart; it is listed on the page and cannot run.

A repository's activity comes from three places: the library's own thread
list, the coding threads the app ran (the best sign of real use; one that ran
in a worktree counts for its repository, one Folio started itself does not),
and the person's commits (:mod:`.activity`).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from . import activity

#: A coding thread in a worktree Folio made is Folio's work, not the person's.
FOLIO_WORKTREE: Final[str] = "/.worktrees/dodaios"
#: Folders outside the library that are looked up in git, per reading.
MAX_LOOKUPS: Final[int] = 60
_ASKED_CHARS: Final[int] = 160


@dataclass(slots=True)
class Repo:
    root: str
    name: str = ""
    #: When each coding thread there last moved (seconds).
    threads: list[float] = field(default_factory=list)
    #: ``(when, the thread's title)``: what the person asked agents there.
    asked: list[tuple[float, str]] = field(default_factory=list)
    opened: float = 0.0

    def add_thread(self, moved: float, words: str) -> None:
        self.threads.append(moved)
        if words.strip():
            self.asked.append((moved, " ".join(words.split())[:_ASKED_CHARS]))

    def last_asked(self, limit: int = 20) -> list[str]:
        return [words for _moved, words in sorted(self.asked, reverse=True)[:limit]]


@dataclass(frozen=True, slots=True)
class Facts:
    activity: activity.Activity
    has_commit: bool
    repo: str
    has_tests: bool


@dataclass(frozen=True, slots=True)
class Entry:
    """One library project that counts (not scratch, not archived)."""

    item: Any
    path: str
    name: str

    @property
    def opened(self) -> float:
        return float(getattr(self.item, "last_opened_at", 0) or 0)


def entries(items: list[Any]) -> list[Entry]:
    found: list[Entry] = []
    for item in items:
        path = str(getattr(item, "path", "") or "")
        hidden = getattr(item, "scratch", False) or getattr(item, "archived", False)
        if path and not hidden:
            found.append(Entry(item, path, str(getattr(item, "name", "") or Path(path).name)))
    return found


def _thread_words(thread: Any) -> str:
    return str(getattr(thread, "title", "") or getattr(thread, "preview", "") or "")


def group(
    listed: list[Entry], threads_of: Callable[[str], list[Any]]
) -> tuple[dict[str, Repo], list[Entry]]:
    """``(repositories by main checkout, the entries that are not in git)``."""
    repos: dict[str, Repo] = {}
    plain: list[Entry] = []
    for entry in listed:
        root = activity.main_root(entry.path) if Path(entry.path).is_dir() else ""
        if not root:
            plain.append(entry)
            continue
        repo = repos.setdefault(root, Repo(root))
        if not repo.name or Path(entry.path) == Path(root):
            repo.name = entry.name
        repo.opened = max(repo.opened, entry.opened)
        for thread in threads_of(str(getattr(entry.item, "id", ""))):
            repo.add_thread(float(getattr(thread, "updated_at", 0) or 0), _thread_words(thread))
    return repos, plain


def add_chat_threads(
    repos: dict[str, Repo], chat_threads: list[tuple[str, float, str]], now: float | None = None
) -> None:
    """Add the app's coding threads (``folder, last moved, title``) to their repositories."""
    cutoff = (now if now is not None else time.time()) - activity.DAYS * 86_400
    known = {activity.norm(root): root for root in repos}
    looked_up: dict[str, str] = {}

    def owner(folder: str, where: str) -> str:
        for spelled, root in known.items():
            if where == spelled or where.startswith(spelled + "/"):
                return root
        if where not in looked_up and len(looked_up) < MAX_LOOKUPS:
            found = activity.main_root(folder) if Path(folder).is_dir() else ""
            looked_up[where] = known.get(activity.norm(found), "")
        return looked_up.get(where, "")

    for folder, moved, title in chat_threads:
        where = activity.norm(folder)
        if moved < cutoff or not where or FOLIO_WORKTREE in where:
            continue
        root = owner(folder, where)
        if root:
            repos[root].add_thread(moved, title)


def facts(repo: Repo) -> Facts:
    from dodaios.self_build.code import commands, gitcmd
    from dodaios.self_build.code.intake import repo_of

    root = repo.root
    return Facts(
        activity=activity.read(root, threads=repo.threads, last_opened=repo.opened),
        has_commit=bool(gitcmd.out(["rev-parse", "--verify", "--quiet", "HEAD"], root)),
        repo=repo_of(root),
        has_tests=bool(commands.detect(root).get("test")),
    )


def read_all(repos: dict[str, Repo]) -> dict[str, tuple[Repo, Facts]]:
    """The facts of every repository, by Folio key. Read side by side: each
    repository costs a handful of git calls, and a library can be long."""

    def one(repo: Repo) -> tuple[str, tuple[Repo, Facts]]:
        return activity.key_for(repo.root), (repo, facts(repo))

    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="folio-sync") as pool:
        return dict(pool.map(one, repos.values()))
