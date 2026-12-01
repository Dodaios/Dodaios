"""Which projects the person actively works on, read from git and the IDE library.

Folio looks after a project by default only when the person uses it. The
reading is plain counting over the last :data:`DAYS` days: the person's own
commits, the coding threads they ran there and whether they opened it lately.
A project is *active* when its score reaches :data:`MIN_SCORE` and a quarter
of the busiest project's score, so a library of twenty connected folders and
one real project yields one.

The person's switch per project always wins over this reading
(``Project.choice``).
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.self_build.code import gitcmd

DAYS: Final[int] = 14
MIN_SCORE: Final[int] = 6
SHARE_OF_TOP: Final[float] = 0.25
_CAP: Final[int] = 30


@dataclass(frozen=True, slots=True)
class Activity:
    commits_14d: int = 0
    threads_14d: int = 0
    opened_days_ago: int | None = None
    score: int = 0

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def main_root(folder: str | Path) -> str:
    """The main checkout of the repository ``folder`` belongs to, ``""`` outside git.

    A linked worktree answers with the checkout it was made from, so the
    worktrees of one repository count as one project.
    """
    common = gitcmd.out(["rev-parse", "--path-format=absolute", "--git-common-dir"], folder)
    if common:
        path = Path(common)
        if path.name == ".git":
            return str(path.parent)
    top = gitcmd.out(["rev-parse", "--show-toplevel"], folder)
    return str(Path(top)) if top else ""


def norm(folder: str | Path) -> str:
    """A folder path in one spelling, to compare paths as text."""
    return str(folder).replace("\\", "/").rstrip("/").lower() if folder else ""


def days_since(stamp: float, now: float | None = None) -> int | None:
    """Whole days since ``stamp`` (seconds); ``None`` for "never"."""
    if stamp <= 0:
        return None
    return int(((now if now is not None else time.time()) - stamp) // 86_400)


def key_for(folder: str | Path) -> str:
    """A stable key for a project folder."""
    text = norm(Path(folder))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def commits(folder: str | Path, days: int = DAYS) -> int:
    """The person's own commits of the last ``days`` days, on any branch."""
    email = gitcmd.out(["config", "user.email"], folder)
    if not email:
        return 0
    count = gitcmd.out(
        [
            "rev-list",
            "--count",
            "--all",
            f"--since={int(days)}.days",
            "--fixed-strings",
            f"--author={email}",
        ],
        folder,
    )
    return int(count) if count.isdigit() else 0


def score(commits_n: int, threads_n: int, opened_days_ago: int | None) -> int:
    lately = 2 if opened_days_ago is not None and opened_days_ago <= 7 else 0
    return min(commits_n, _CAP) + 3 * min(threads_n, _CAP // 3) + lately


def read(
    folder: str | Path, *, threads: list[float], last_opened: float, now: float | None = None
) -> Activity:
    """The activity of one repository. ``threads``: when each coding thread there last moved."""
    stamp = now if now is not None else time.time()
    cutoff = stamp - DAYS * 86_400
    threads_n = sum(1 for moved in threads if moved >= cutoff)
    opened = days_since(last_opened, stamp)
    commits_n = commits(folder)
    return Activity(commits_n, threads_n, opened, score(commits_n, threads_n, opened))


def choose(scores: dict[str, int]) -> set[str]:
    """The keys of the projects that count as actively used."""
    top = max(scores.values(), default=0)
    floor = max(float(MIN_SCORE), top * SHARE_OF_TOP)
    return {key for key, value in scores.items() if value >= floor}
