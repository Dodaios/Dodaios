"""Git for the Agentic IDE: where a workspace's agents work, and what they changed.

The IDE runs several coding agents at once. Git decides whether they share one
checkout or each get their own, so this module is the one place that answers:

* **Inspect** — which branch a folder is on, what is uncommitted, how far it is
  ahead of / behind its upstream, which branches and worktrees exist.
* **Prepare** — the git half of opening a workspace or an agent: keep the
  current checkout, ``git init`` a new repository, create or switch a branch in
  place, or give the agents a fresh ``git worktree`` of their own.
* **Finish** — commit everything, push, open a pull request (``gh``), merge a
  worktree's branch back, and remove a worktree safely.

Where worktrees go: ``<repo>/.worktrees/<name>`` — beside the code they belong
to, and listed in the repository's LOCAL ``.git/info/exclude`` so they never
show up as untracked files. Nothing in the committed ``.gitignore`` is changed
on the user's behalf.

Every function blocks (``git`` subprocesses) — callers run them in a worker
thread. Cross-platform: plain ``git`` on PATH, ``pathlib`` paths, UTF-8, and
``NO_WINDOW_CREATIONFLAGS`` so no console window flashes on Windows. A machine
without git gets ``git_available=False`` from :func:`inspect` and a readable
:class:`GitError` from everything else — never a crash.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from loguru import logger

from dodaios.core.path_guards import PathGuardError, validate_repo_relative_path
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: The folder under the repository root that holds agent worktrees.
WORKTREE_DIR = ".worktrees"

#: Prefix of generated branch names, so agent branches sort together.
BRANCH_PREFIX = "agent/"

_GIT_TIMEOUT_S = 60
# A spoken status answer does not wait a minute for one slow repository.
_BRIEF_TIMEOUT_S = 10
# Network operations (push, fetch, PR creation) get longer: a first push of a
# big branch over a slow link legitimately takes a while.
_NETWORK_TIMEOUT_S = 180
# Caps on what one inspection returns — the UI lists, it does not page.
_MAX_BRANCHES = 200
_MAX_CHANGES = 200
# Questions about commits and settings: no filter changes the answer, so they are always passive.
_LOOKUPS = frozenset({"config", "for-each-ref", "log", "rev-parse", "show-ref"})

PrepareMode = Literal[
    "current", "init", "new_branch", "switch_branch", "new_worktree", "open_worktree"
]

_ADJECTIVES = tuple(
    "amber brave bright calm clever cosmic crisp daring eager gentle golden happy keen"
    " lively lucky mellow nimble quiet rapid silver steady swift tidy vivid witty".split()
)
_NOUNS = tuple(
    "anchor aurora breeze canyon comet delta ember falcon forest glacier harbor lagoon"
    " meadow meteor orbit otter pine prairie river summit tide valley willow zenith lynx".split()
)


class GitError(RuntimeError):
    """A git operation that failed, worded for the person who asked for it.

    ``code`` lets the UI react to the failures it has a follow-up for (``dirty``
    asks "remove anyway?") without parsing the sentence.
    """

    def __init__(self, message: str, *, code: str = "failed") -> None:
        super().__init__(message)
        self.code = code


# ----------------------------------------------------------------- plumbing


def git_available() -> bool:
    return shutil.which("git") is not None


def gh_available() -> bool:
    """The GitHub CLI, which opens pull requests. Optional — only PRs need it."""
    return shutil.which("gh") is not None


def _run(
    args: list[str],
    cwd: Path,
    *,
    timeout: float = _GIT_TIMEOUT_S,
    program: str = "git",
    extra_env: dict[str, str] | None = None,
    passive: bool = False,
    stdin: str | None = None,
    errors: str = "replace",
) -> subprocess.CompletedProcess[str]:
    """``passive``: the app does this by itself, so nothing the repository names may start."""
    env = dict(os.environ)
    # The folder names the repository, not what the app happened to be started from.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
        env.pop(name, None)
    env.update(extra_env or {})
    # Never block on a credential or editor prompt nobody can see.
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_EDITOR", "true")
    env["GH_PROMPT_DISABLED"] = "1"
    from dodaios.core.git_safe import passive_git, person_git_prefix

    command = [program, *args] if program != "git" else [*person_git_prefix(hooks=False), *args]
    try:
        if passive or args[0] in _LOOKUPS:
            command, env = passive_git(cwd, args, env=extra_env)
        return subprocess.run(
            command,
            cwd=str(cwd),
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors=errors,
            timeout=timeout,
            check=False,
            env=env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except FileNotFoundError as exc:
        name = "Git" if program == "git" else "The GitHub CLI (gh)"
        raise GitError(f"{name} is not installed.", code="missing") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"{program} did not answer in time.", code="timeout") from exc
    except (ValueError, subprocess.SubprocessError) as exc:  # refused, as git itself reports it
        return subprocess.CompletedProcess(command, 128, "", str(exc))


def unchecked(root: Path, names: set[str] | None = None) -> set[str]:
    """The files :func:`~dodaios.core.git_safe.unchecked_files` names, or a :class:`GitError`."""
    from dodaios.core.git_safe import unchecked_files

    try:
        return unchecked_files(root, names)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"Git could not read the content filters: {exc}") from exc


def unchecked_edits(root: Path, listed: set[str] | None = None) -> set[str]:
    """As :func:`unchecked`, for :func:`~dodaios.core.git_safe.unchecked_edits`."""
    from dodaios.core import git_safe

    try:
        return set(git_safe.unchecked_edits(root, listed))
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"Git could not read the content filters: {exc}") from exc


def local_only(root: Path) -> bool:
    """A missing setting permits normal operation. Invalid settings fail closed."""
    result = _run(["config", "--bool", "--get", "dodaios.localOnly"], root)
    return result.returncode != 1 and (result.returncode != 0 or result.stdout.strip() != "false")


def require_remote_access(root: Path) -> None:
    if local_only(root):
        raise GitError("Remote operations are disabled for this repository.", code="local_only")


def _reason(result: subprocess.CompletedProcess[str]) -> str:
    """The last meaningful line git printed — usually the one that says why."""
    lines = [
        line.strip()
        for line in (result.stderr or result.stdout or "").splitlines()
        if line.strip() and not line.strip().startswith("hint:")
    ]
    return lines[-1] if lines else f"exited with {result.returncode}"


def _ok(
    args: list[str],
    cwd: Path,
    *,
    timeout: float = _GIT_TIMEOUT_S,
    what: str = "",
    extra_env: dict[str, str] | None = None,
    passive: bool = False,
    stdin: str | None = None,
    errors: str = "replace",
) -> str:
    result = _run(
        args, cwd, timeout=timeout, extra_env=extra_env, passive=passive, stdin=stdin, errors=errors
    )
    if result.returncode != 0:
        prefix = f"Git could not {what}: " if what else "Git: "
        raise GitError(prefix + _reason(result))
    return result.stdout


def _uncommitted(root: Path) -> bool:
    """Whether tracked files differ from HEAD, asked with the repository's own filters.

    Only for a merge or rebase the person asked for, which runs the same filters next.
    """
    status = _run(["status", "--porcelain", "--untracked-files=no"], root)
    return status.returncode != 0 or bool(status.stdout.strip())


def _folder(folder: str | Path) -> Path:
    path = Path(folder).expanduser()
    if not path.is_dir():
        raise GitError(f"There is no folder called {path}.", code="no_folder")
    return path


def _same_path(a: str | Path, b: str | Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:  # unresolvable path: compare the spelling instead
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _inside(child: Path, parent: Path) -> bool:
    try:
        relative = Path(os.path.relpath(child.resolve(), parent.resolve()))
    except ValueError:  # different drives on Windows: not inside
        return False
    return not relative.parts or relative.parts[0] != ".."


# ------------------------------------------------------------------ inspect


@dataclass(slots=True)
class Change:
    path: str
    # One letter per side, git's own: M modified, A added, D deleted, R renamed,
    # ? untracked, U conflicted, . unchanged on that side. "!" is ours: Git cannot tell,
    # as the file is behind a filter only the repository defines (see `unchecked`).
    index: str
    worktree: str


@dataclass(slots=True)
class Branch:
    name: str
    current: bool = False
    upstream: str = ""
    committed_at: int = 0
    # The checkout this branch is open in, if any — a branch can be checked out
    # in only one worktree at a time.
    worktree: str = ""


@dataclass(slots=True)
class Worktree:
    path: str
    branch: str = ""
    head: str = ""
    main: bool = False
    detached: bool = False
    locked: bool = False
    prunable: bool = False
    # The worktree the inspected folder is in.
    current: bool = False


@dataclass(slots=True)
class RepoInfo:
    folder: str
    git_available: bool = True
    gh_available: bool = False
    is_repo: bool = False
    local_only: bool = False
    root: str = ""
    # The main checkout (the one that owns ``.git``) — equal to ``root`` unless
    # the folder is inside a linked worktree.
    main_root: str = ""
    is_worktree: bool = False
    branch: str = ""
    detached: bool = False
    # No commit yet (fresh ``git init``): nothing to branch from.
    unborn: bool = False
    head: str = ""
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    staged: int = 0
    unstaged: int = 0
    untracked: int = 0
    conflicted: int = 0
    unchecked: int = 0
    insertions: int = 0
    deletions: int = 0
    default_branch: str = ""
    remotes: list[str] = field(default_factory=list)
    branches: list[Branch] = field(default_factory=list)
    remote_branches: list[str] = field(default_factory=list)
    worktrees: list[Worktree] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    untracked_files: list[str] = field(default_factory=list)
    suggested_branch: str = ""
    # Where :func:`prepare` would put a worktree for ``suggested_branch``.
    worktree_dir: str = ""
    # Auto-detected or user-bound GitHub repository slug (``owner/repo``).
    github_repo: str = ""

    @property
    def dirty(self) -> bool:
        changed = self.staged or self.unstaged or self.untracked or self.conflicted
        return bool(changed or self.unchecked)

    @property
    def clean(self) -> bool:
        return not self.dirty

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["dirty"] = self.dirty
        data["clean"] = self.clean
        data["has_untracked"] = self.untracked > 0
        return data


def repo_root(folder: str | Path) -> Path | None:
    """The top of the git checkout ``folder`` is in, or None if it is not one."""
    path = Path(folder).expanduser()
    if not path.is_dir() or not git_available():
        return None
    try:
        result = _run(["rev-parse", "--show-toplevel"], path)
    except GitError:  # git missing or hung: treated as "not a repository"
        return None
    top = result.stdout.strip()
    return Path(top) if result.returncode == 0 and top else None


def _common_dir(folder: Path) -> Path | None:
    try:
        result = _run(["rev-parse", "--path-format=absolute", "--git-common-dir"], folder)
    except GitError:  # git missing or hung: no common dir to compare
        return None
    text = result.stdout.strip()
    return Path(text) if result.returncode == 0 and text else None


def _common_dir_on_disk(folder: Path) -> Path | None:
    """The shared git dir of a checkout ROOT, read from the files git wrote there.

    Asking ``rev-parse`` costs a process start per folder, tens of milliseconds
    on Windows, and opening a workspace on a fresh worktree asked twice before
    its grid could be drawn. Only the two layouts git itself writes are read: a
    ``.git`` directory (a main checkout), or a ``.git`` file naming the
    checkout's own git dir, whose ``commondir`` names the shared one (a linked
    worktree; without it, as for a submodule, that dir is the shared one). A
    subfolder of a checkout, or anything else, answers None and git is asked.
    """
    dot_git = folder / ".git"
    try:
        if dot_git.is_dir():
            common = dot_git
        elif dot_git.is_file():
            pointer = dot_git.read_text(encoding="utf-8").strip()
            if not pointer.startswith("gitdir:"):
                return None
            # An absolute target replaces ``folder`` in the join.
            common = folder / pointer[len("gitdir:") :].strip()
            shared = common / "commondir"
            if shared.is_file():
                common = common / shared.read_text(encoding="utf-8").strip()
        else:
            return None
        return common if (common / "objects").is_dir() else None
    except (OSError, ValueError):  # unreadable or not text: git decides instead
        return None


def same_repository(folder: str | Path, other: str | Path) -> bool:
    """True when both folders are checkouts of ONE repository (e.g. a worktree of it)."""
    a, b = Path(folder).expanduser(), Path(other).expanduser()
    if not a.is_dir() or not b.is_dir():
        return False
    common_a, common_b = _common_dir_on_disk(a), _common_dir_on_disk(b)
    if common_a is None or common_b is None:
        if not git_available():
            return False
        common_a = common_a or _common_dir(a)
        common_b = common_b or _common_dir(b)
    return common_a is not None and common_b is not None and _same_path(common_a, common_b)


def _checked_letter(letter: str, path: str, hidden: set[str], edits: set[str]) -> str:
    """What Git says about a file on disk: "!" when it cannot tell, "." for one as Git wrote it."""
    if letter != "M" or path not in hidden:
        return letter
    return "!" if path in edits else "."


def _parse_status(text: str, info: RepoInfo, root: Path) -> set[str]:
    """Fill branch/ahead/behind/counts from ``git status --porcelain=v2 --branch``.

    Returns the files Git cannot check; asked for only when something looks modified.
    One that is as Git wrote it is no change.
    """
    hidden = unchecked(root) if re.search(r"(?m)^[12] .M ", text) else set()
    edits = unchecked_edits(root, hidden)
    for line in text.splitlines():
        if line.startswith("# branch.oid "):
            oid = line[len("# branch.oid ") :].strip()
            info.unborn = oid == "(initial)"
            info.head = "" if info.unborn else oid[:12]
        elif line.startswith("# branch.head "):
            head = line[len("# branch.head ") :].strip()
            info.detached = head == "(detached)"
            info.branch = "" if info.detached else head
        elif line.startswith("# branch.upstream "):
            info.upstream = line[len("# branch.upstream ") :].strip()
        elif line.startswith("# branch.ab "):
            match = re.match(r"# branch\.ab \+(\d+) -(\d+)", line)
            if match:
                info.ahead, info.behind = int(match.group(1)), int(match.group(2))
        elif line.startswith(("1 ", "2 ")):
            parts = line.split(" ")
            xy = parts[1] if len(parts) > 1 else ".."
            # Ordinary entries have 8 fields before the path, renames 9 (the
            # score) plus "<path>\t<orig>".
            path = " ".join(parts[8 if line.startswith("1 ") else 9 :]).split("\t")[0]
            xy = xy[0] + _checked_letter(xy[1], path, hidden, edits)
            if xy == "..":
                continue
            info.staged += xy[0] != "."
            info.unstaged += xy[1] not in ".!"
            info.unchecked += xy == ".!"
            if len(info.changes) < _MAX_CHANGES:
                info.changes.append(Change(path=path, index=xy[0], worktree=xy[1]))
        elif line.startswith("u "):
            info.conflicted += 1
            path = " ".join(line.split(" ")[10:])
            if len(info.changes) < _MAX_CHANGES:
                info.changes.append(Change(path=path, index="U", worktree="U"))
        elif line.startswith("? "):
            info.untracked += 1
            untracked_path = line[2:]
            if len(info.untracked_files) < _MAX_CHANGES:
                info.untracked_files.append(untracked_path)
            if len(info.changes) < _MAX_CHANGES:
                info.changes.append(Change(path=untracked_path, index="?", worktree="?"))


def _parse_worktrees(text: str, current_root: Path) -> list[Worktree]:
    trees: list[Worktree] = []
    entry: Worktree | None = None
    for line in [*text.splitlines(), ""]:
        if not line.strip():
            if entry is not None:
                trees.append(entry)
            entry = None
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            entry = Worktree(path=str(Path(value)), main=not trees and entry is None)
            entry.current = _same_path(value, current_root)
        elif entry is None:
            continue
        elif key == "HEAD":
            entry.head = value[:12]
        elif key == "branch":
            entry.branch = value.removeprefix("refs/heads/")
        elif key == "detached":
            entry.detached = True
        elif key == "locked":
            entry.locked = True
        elif key == "prunable":
            entry.prunable = True
        elif key == "bare":
            entry.main = False
    return trees


def _default_branch(root: Path, branches: list[Branch], current: str) -> str:
    result = _run(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], root)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip().split("/", 1)[-1]
    names = {branch.name for branch in branches}
    for candidate in ("main", "master", "trunk", "develop"):
        if candidate in names:
            return candidate
    return current


def inspect(folder: str | Path) -> RepoInfo:
    """Everything the Git panel shows about ``folder``, in a handful of git calls."""
    path = Path(folder).expanduser()
    info = RepoInfo(folder=str(path), gh_available=gh_available())
    if not git_available():
        info.git_available = False
        return info
    if not path.is_dir():
        raise GitError(f"There is no folder called {path}.", code="no_folder")
    root = repo_root(path)
    if root is None:
        info.suggested_branch = suggest_branch_name()
        return info
    info.is_repo = True
    info.root = str(root)
    info.local_only = local_only(root)

    # No optional locks: this is read while agents run their own git here.
    status = _ok(
        ["status", "--porcelain=v2", "--branch", "--untracked-files=normal"],
        root,
        what="read the status",
        passive=True,
    )
    hidden = _parse_status(status, info, root)
    if not info.unborn:
        stat = _run(
            ["-c", "diff.autoRefreshIndex=false", "diff", "--numstat", "-z", "HEAD"],
            root,
            passive=True,
        )
        # "added removed path", or for a rename an empty path with both names after it.
        for plus, minus, path, target in re.findall(
            r"(\d+)\t(\d+)\t(?:([^\0]+)|\0[^\0]+\0([^\0]+))\0", stat.stdout
        ):
            if (path or target) not in hidden:
                info.insertions += int(plus)
                info.deletions += int(minus)

    info.branches = _local_branches(root, info.branch)
    remote_refs = _run(
        ["for-each-ref", f"--count={_MAX_BRANCHES}", "--format=%(refname:short)", "refs/remotes"],
        root,
    )
    if remote_refs.returncode == 0:
        info.remote_branches = [
            ref
            for ref in remote_refs.stdout.split()
            if ref and not ref.endswith("/HEAD") and "/" in ref
        ]
    remotes = _run(["remote"], root)
    if remotes.returncode == 0:
        info.remotes = remotes.stdout.split()

    _read_worktrees(root, info)
    info.default_branch = _default_branch(root, info.branches, info.branch)
    info.suggested_branch = suggest_branch_name(root)
    info.worktree_dir = str(worktree_path(Path(info.main_root), info.suggested_branch))
    info.github_repo = _detect_github_repo(root)
    return info


def _local_branches(root: Path, current: str) -> list[Branch]:
    """The newest local branches, each with the checkout it is open in, if any."""
    refs = _run(
        [
            "for-each-ref",
            "--sort=-committerdate",
            f"--count={_MAX_BRANCHES}",
            "--format=%(refname:short)%09%(upstream:short)%09%(committerdate:unix)%09%(worktreepath)",
            "refs/heads",
        ],
        root,
    )
    branches: list[Branch] = []
    if refs.returncode == 0:
        for line in refs.stdout.splitlines():
            name, upstream, stamp, tree = ([*line.split("\t"), "", "", ""])[:4]
            if not name:
                continue
            branches.append(
                Branch(
                    name=name,
                    current=name == current,
                    upstream=upstream,
                    committed_at=int(stamp) if stamp.isdigit() else 0,
                    worktree=str(Path(tree)) if tree else "",
                )
            )
    return branches


def _read_worktrees(root: Path, info: RepoInfo) -> None:
    """Fill ``info``'s worktree list, main checkout and whether ``root`` is linked."""
    trees = _run(["worktree", "list", "--porcelain"], root)
    if trees.returncode == 0:
        info.worktrees = _parse_worktrees(trees.stdout, root)
    main = next((tree for tree in info.worktrees if tree.main), None)
    info.main_root = main.path if main else str(root)
    info.is_worktree = main is not None and not _same_path(main.path, root)


def _layout(root: Path) -> RepoInfo:
    """What :func:`prepare` and :func:`remove_worktree` need: branches and checkouts.

    ``inspect`` serves the Git panel, so it also walks the whole working tree
    (``status``), diffs it and asks for remotes, the default branch and a free
    branch name: ten git processes, about 0.1 s on a 20 000-file repository
    before the worktree itself was even started, and far more on Windows,
    where every process start is slow. A new workspace on a worktree waited
    for all of it in front of its dialog; three of those processes answer this.
    """
    info = RepoInfo(folder=str(root), is_repo=True, root=str(root))
    head = _run(["symbolic-ref", "--quiet", "--short", "HEAD"], root)
    # Detached (or unreadable) reads as no branch, as ``status`` reports it.
    info.branch = head.stdout.strip() if head.returncode == 0 else ""
    info.detached = not info.branch
    info.branches = _local_branches(root, info.branch)
    _read_worktrees(root, info)
    return info


def _detect_github_repo(root: Path) -> str:
    from dodaios.agentic_ide import github_link

    return github_link.folder_repository(root)


def brief(folder: str | Path) -> dict[str, Any] | None:
    """Branch, sync state and change count of ``folder``; None outside a repository.

    The status board asks this for every open workspace at once, so it stays at
    the calls a spoken answer needs and leaves branches, remotes and worktree
    lists to :func:`inspect`.
    """
    path = Path(folder).expanduser()
    root = repo_root(path)
    if root is None:
        return None
    info = RepoInfo(folder=str(path), is_repo=True, root=str(root))
    # No optional locks: the board reads every workspace at once while agents
    # run their own git commands there, and must never make one of them fail.
    status = _run(
        ["status", "--porcelain=v2", "--branch", "--untracked-files=normal"],
        root,
        timeout=_BRIEF_TIMEOUT_S,
        passive=True,
    )
    if status.returncode != 0:
        return None
    hidden = _parse_status(status.stdout, info, root)
    changed = sum(
        1
        for line in status.stdout.splitlines()
        if line.startswith(("1 ", "2 ", "u ", "? "))
        and not (line.startswith("1 .M ") and line.split(" ", 8)[8] in hidden)
    )
    return {
        "branch": info.branch,
        "detached": info.detached,
        "upstream": info.upstream,
        "ahead": info.ahead,
        "behind": info.behind,
        "changed_files": changed,
        "untracked": info.untracked,
        "clean": info.clean,
        "not_checked": info.unchecked,
        "conflicted": info.conflicted,
        # A linked worktree keeps a ``.git`` FILE pointing at the shared repository.
        "worktree": (root / ".git").is_file(),
    }


# ------------------------------------------------------------------ naming


def suggest_branch_name(root: Path | None = None) -> str:
    """A readable, free branch name such as ``agent/brave-river-1a2f``."""
    for _ in range(20):
        words = f"{secrets.choice(_ADJECTIVES)}-{secrets.choice(_NOUNS)}"
        name = f"{BRANCH_PREFIX}{words}-{secrets.token_hex(2)}"
        if root is None or not _branch_exists(root, name):
            return name
    return f"{BRANCH_PREFIX}{secrets.token_hex(4)}"


def normalize_branch(name: str) -> str:
    """The typed name as a branch name: trimmed, inner whitespace to dashes."""
    return re.sub(r"\s+", "-", (name or "").strip())


def _branch_exists(root: Path, branch: str) -> bool:
    try:
        result = _run(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], root)
    except GitError:  # git missing or hung: the name counts as free
        return False
    return result.returncode == 0


def _valid_branch(root: Path, branch: str) -> str:
    branch = normalize_branch(branch)
    if not branch:
        raise GitError("The branch needs a name.", code="invalid")
    if _run(["check-ref-format", "--branch", branch], root).returncode != 0:
        raise GitError(f"{branch!r} is not a valid git branch name.", code="invalid")
    return branch


def worktree_path(main_root: Path, branch: str) -> Path:
    """``<repo>/.worktrees/<branch with / as ->`` — one level, never nested."""
    return main_root / WORKTREE_DIR / normalize_branch(branch).replace("/", "-")


def _new_worktree_target(root: Path, branch: str) -> Path:
    """Create checkouts only in the repository's own worktree directory."""
    from dodaios.platform.approved_paths import approved_path

    try:
        checkout = root.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise GitError("Cannot resolve the worktree directory.", code="invalid") from exc
    parent = checkout / WORKTREE_DIR
    proposed = worktree_path(checkout, branch)
    if proposed.parent != parent:
        raise GitError("Invalid worktree directory.", code="invalid")
    target = approved_path(proposed, (checkout,), allow_missing=True)
    if target is None or target != proposed:
        raise GitError("Invalid worktree directory.", code="invalid")
    return target


def _exclude_worktree_dir(root: Path) -> None:
    """List ``.worktrees/`` in the repository's LOCAL exclude file, once."""
    # Relative to root, unless it is absolute: `--path-format` needs git 2.31.
    result = _run(["rev-parse", "--git-path", "info/exclude"], root)
    if result.returncode != 0 or not result.stdout.strip():
        return
    exclude = root / result.stdout.strip()
    line = f"/{WORKTREE_DIR}/"
    try:
        existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if line in existing.splitlines():
            return
        exclude.parent.mkdir(parents=True, exist_ok=True)
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write(f"{prefix}{line}\n")
    except OSError as exc:
        # Only cosmetic: the worktree works, `git status` just lists the folder.
        logger.warning("Agentic IDE git: could not exclude {} in {}: {}", line, exclude, exc)


# ------------------------------------------------------------------ prepare


@dataclass(slots=True)
class Prepared:
    """Where the workspace/agent should run after :func:`prepare`."""

    folder: str
    branch: str = ""
    created: bool = False
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def init_repository(folder: str | Path) -> Prepared:
    """``git init`` on ``main`` plus an EMPTY first commit, so branches work at once.

    Only an empty commit — the user's files are never committed on their
    behalf (a folder may hold secrets that belong in ``.gitignore`` first).
    """
    path = _folder(folder)
    if repo_root(path) is not None:
        raise GitError(f"{path.name} is already inside a git repository.", code="exists")
    result = _run(["init", "--initial-branch=main"], path)
    if result.returncode != 0:  # git older than 2.28
        _ok(["init"], path, what="create the repository")
        _ok(["symbolic-ref", "HEAD", "refs/heads/main"], path, what="name the first branch")
    message = ["commit", "--allow-empty", "-m", "chore: initialize repository"]
    first = _run(message, path)
    if first.returncode != 0:
        # No git identity configured on this machine yet: sign only this empty
        # root commit with a neutral local identity rather than failing the init.
        fallback = [
            "-c",
            "user.name=Dodaios",
            "-c",
            "user.email=jarvis@localhost",
            *message,
        ]
        _ok(fallback, path, what="create the first commit")
    logger.info("Agentic IDE git: initialized {}", path)
    return Prepared(
        folder=str(path),
        branch="main",
        created=True,
        message="Initialized a new repository on main.",
    )


def _sub_folder(source: Path, root: Path, target: Path) -> Path:
    """The same place inside ``target`` that ``source`` has inside ``root``."""
    try:
        relative = Path(os.path.relpath(source.resolve(), root.resolve()))
    except ValueError:  # different drives on Windows: use the worktree root
        return target
    if not relative.parts or relative.parts[0] == ".." or str(relative) == ".":
        return target
    candidate = target / relative
    return candidate if candidate.is_dir() else target


def _require_commit(root: Path) -> None:
    if _run(["rev-parse", "--verify", "--quiet", "HEAD"], root).returncode != 0:
        raise GitError(
            "This repository has no commit yet, so there is nothing to branch from. "
            "Make a first commit, then try again.",
            code="unborn",
        )


def _read_active_preview_registry(main_root: Path) -> dict[str, Any] | None:
    """Return the local-preview registry when ``main`` matches its managed tip, else ``None``."""
    common = _run(["rev-parse", "--path-format=absolute", "--git-common-dir"], main_root)
    if common.returncode != 0 or not common.stdout.strip():
        return None
    git_dir = Path(common.stdout.strip())
    if not git_dir.is_absolute():
        return None
    try:
        directory = git_dir.resolve(strict=True)
        reg_path = (directory / "dodaios-local-main.json").resolve(strict=True)
        if reg_path.parent != directory or not reg_path.is_file():
            return None
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None  # Most repositories have no managed previews.
    except (OSError, RuntimeError, ValueError) as exc:
        logger.debug(
            "Agentic IDE git: ignoring unreadable preview registry in {}: {}", git_dir, exc
        )
        return None
    if not isinstance(reg, dict) or not reg.get("branches"):
        return None
    managed_tip = str(reg.get("managed_tip") or "")
    main_head = _run(["rev-parse", "--verify", "--quiet", "refs/heads/main"], main_root)
    if not managed_tip or main_head.returncode != 0 or main_head.stdout.strip() != managed_tip:
        return None
    return reg


def _first_valid_commit(main_root: Path, candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if not candidate:
            continue
        probe = _run(["rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"], main_root)
        if probe.returncode == 0:
            return candidate
    return None


def _managed_preview_worktree_base(main_root: Path, info: RepoInfo, base_ref: str) -> str:
    """Cut new IDE worktrees off ``origin/main`` when local ``main`` holds active preview merges.

    Without this, starting a second parallel worktree chat from ``main`` while
    ``dodaios-local-main.json`` tracks unapproved preview merges would bake chat 1's
    unapproved commits into chat 2's pull request.
    """
    fallback = base_ref or "HEAD"
    wants_main = base_ref == "main" or (base_ref in ("", "HEAD") and info.branch == "main")
    if not wants_main:
        return fallback
    if local_only(main_root):
        return fallback
    reg = _read_active_preview_registry(main_root)
    if reg is None:
        return fallback
    resolved = _first_valid_commit(main_root, ("origin/main", str(reg.get("base_sha") or "")))
    return resolved or fallback


def _worktree_setup_message(target: Path, main_root: Path, name: str) -> str:
    from dodaios.agentic_ide.project_scripts import run_worktree_setup

    setup_res = run_worktree_setup(target, source_root=main_root)
    if setup_res.source and setup_res.steps:
        if setup_res.ok:
            return f"Created a worktree for {name} and ran setup from {setup_res.source}."
        return (
            f"Created a worktree for {name}, but setup from {setup_res.source} "
            "exited with an error."
        )
    return f"Created a worktree for {name}."


def worktree_of(folder: str | Path, branch: str) -> Path | None:
    """The worktree of ``folder``'s repository that has ``branch`` checked out."""
    root = repo_root(_folder(folder))
    trees = _layout(root).worktrees if root is not None else []
    return next((Path(tree.path) for tree in trees if tree.branch == branch), None)


def setup_worktree(folder: str | Path, branch: str) -> None:
    """Run the project's setup in the worktree :func:`prepare` made for ``branch`` without it."""
    root = repo_root(_folder(folder))
    target = worktree_of(folder, branch)
    if root is not None and target is not None:
        _worktree_setup_message(target, Path(_layout(root).main_root or root), branch)


def prepare(
    folder: str | Path, mode: PrepareMode, *, branch: str = "", base: str = "",
    run_setup: bool = True,
) -> Prepared:
    """Do the git half of opening a workspace/agent in ``folder``; say where to run it."""
    path = _folder(folder)
    if mode == "current":
        root = repo_root(path)
        current = inspect(path).branch if root is not None else ""
        return Prepared(folder=str(path), branch=current)
    if mode == "init":
        return init_repository(path)

    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")

    if mode == "open_worktree":
        # `branch` names the worktree's branch, or `base` its path.
        info = _layout(root)
        wanted = normalize_branch(branch)
        for tree in info.worktrees:
            if (wanted and tree.branch == wanted) or (base and _same_path(tree.path, base)):
                if tree.prunable or not Path(tree.path).is_dir():
                    raise GitError(
                        f"The worktree {tree.path} no longer exists — prune it.", code="prunable"
                    )
                target = Path(tree.path)
                return Prepared(folder=str(_sub_folder(path, root, target)), branch=tree.branch)
        raise GitError("That worktree does not exist.", code="not_found")

    name = _valid_branch(root, branch or suggest_branch_name(root))
    base_ref = (base or "").strip()
    if (
        base_ref
        and _run(["rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"], root).returncode
        != 0
    ):
        raise GitError(f"There is no branch or commit called {base_ref!r}.", code="invalid")

    if mode == "switch_branch":
        _ok(["switch", name], root, what=f"switch to {name}")
        return Prepared(folder=str(path), branch=name, message=f"Switched to {name}.")

    if mode == "new_branch":
        if _branch_exists(root, name):
            _ok(["switch", name], root, what=f"switch to {name}")
            return Prepared(
                folder=str(path), branch=name, message=f"Switched to the existing branch {name}."
            )
        _require_commit(root)
        _ok(["switch", "-c", name, *([base_ref] if base_ref else [])], root, what=f"create {name}")
        return Prepared(
            folder=str(path), branch=name, created=True, message=f"Created and switched to {name}."
        )

    if mode == "new_worktree":
        _require_commit(root)
        info = _layout(root)
        main_root = Path(info.main_root or root)
        existing = next((b for b in info.branches if b.name == name), None)
        if existing and existing.worktree:
            # Already checked out somewhere: open that checkout instead of failing.
            target = Path(existing.worktree)
            return Prepared(
                folder=str(_sub_folder(path, root, target)),
                branch=name,
                message=f"{name} is already checked out in {target} — opened that.",
            )
        target = _new_worktree_target(main_root, name)
        if target.exists():
            raise GitError(
                f"The folder {target} already exists — pick another name.", code="exists"
            )
        _exclude_worktree_dir(main_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        if existing:
            args = ["worktree", "add", str(target), name]
        else:
            start_ref = _managed_preview_worktree_base(main_root, info, base_ref)
            args = ["worktree", "add", "-b", name, str(target), start_ref]
        _ok(args, main_root, what="create the worktree")
        logger.info("Agentic IDE git: created worktree {} on {}", target, name)
        return Prepared(
            folder=str(_sub_folder(path, root, target)),
            branch=name,
            created=True,
            message=_worktree_setup_message(target, main_root, name) if run_setup else "",
        )
    raise GitError(f"Unknown git option {mode!r}.", code="invalid")


# ------------------------------------------------------------------- finish


def _validate_paths(paths: list[str], *, allow_sensitive: bool = False) -> list[str]:
    cleaned: list[str] = []
    for raw in paths:
        try:
            cleaned.append(validate_repo_relative_path(raw, allow_sensitive=allow_sensitive))
        except PathGuardError as exc:
            raise GitError(str(exc), code="invalid") from exc
    if not cleaned:
        raise GitError("No files were named.", code="invalid")
    return cleaned


def stage_files(folder: str | Path, paths: list[str]) -> list[str]:
    """Stage only the named repository-relative paths."""
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    cleaned = _validate_paths(paths)
    _ok(["add", "--all", "--", *cleaned], root, what="stage the selected changes")
    return cleaned


def unstage_files(folder: str | Path, paths: list[str]) -> list[str]:
    """Unstage only the named repository-relative paths, preserving working-tree edits."""
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    cleaned = _validate_paths(paths, allow_sensitive=True)
    has_head = _run(["rev-parse", "--verify", "--quiet", "HEAD"], root).returncode == 0
    if has_head:
        _ok(["restore", "--staged", "--", *cleaned], root, what="unstage the selected changes")
    else:
        _ok(
            ["rm", "--cached", "-r", "--quiet", "--", *cleaned],
            root,
            what="unstage the selected changes",
        )
    return cleaned


def commit_staged(folder: str | Path, message: str, *, paths: list[str] | None = None) -> str:
    """Commit only staged files (or explicit validated ``paths``). Returns the short sha."""
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    text = (message or "").strip()
    if not text:
        raise GitError("The commit needs a message.", code="invalid")
    has_head = _run(["rev-parse", "--verify", "--quiet", "HEAD"], root).returncode == 0
    if paths is not None:
        cleaned = _validate_paths(paths)
        _ok(["add", "--all", "--", *cleaned], root, what="stage the selected changes")
        args = ["commit", "-m", text]
        if has_head:
            args.append("--only")
        args.extend(["--", *cleaned])
        _ok(args, root, what="commit")
        return _ok(["rev-parse", "--short", "HEAD"], root).strip()

    if has_head:
        has_staged = _run(["diff", "--cached", "--quiet"], root).returncode != 0
    else:
        listed = _run(["ls-files", "--cached", "-z"], root)
        has_staged = bool((listed.stdout or "").strip("\0"))
    if not has_staged:
        info = inspect(root)
        if info.untracked > 0:
            raise GitError(
                f"There are no staged changes to commit "
                f"({info.untracked} untracked file(s) not staged).",
                code="clean",
            )
        raise GitError("There are no staged changes to commit.", code="clean")
    _ok(["commit", "-m", text], root, what="commit")
    return _ok(["rev-parse", "--short", "HEAD"], root).strip()


def commit_all(folder: str | Path, message: str) -> str:
    """Stage everything (respecting ``.gitignore``) and commit it. Returns the short sha."""
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    text = (message or "").strip()
    if not text:
        raise GitError("The commit needs a message.", code="invalid")
    _ok(["add", "--all"], root, what="stage the changes")
    if _run(["diff", "--cached", "--quiet"], root, passive=True).returncode == 0:
        raise GitError("There is nothing to commit.", code="clean")
    _ok(["commit", "-m", text], root, what="commit")
    return _ok(["rev-parse", "--short", "HEAD"], root).strip()


def push(folder: str | Path, branch: str = "") -> str:
    """Push the current branch — or ``branch``, without checking it out — setting
    its upstream on the first push."""
    path = _folder(folder)
    info = inspect(path)
    if not info.is_repo:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    require_remote_access(path)
    other = normalize_branch(branch)
    if other and other != info.branch:
        return _push_other(info, other)
    if info.detached or not info.branch:
        raise GitError("Check out a branch before pushing.", code="detached")
    root = Path(info.root)
    if info.upstream:
        _ok(["push"], root, timeout=_NETWORK_TIMEOUT_S, what="push")
        return info.upstream
    if not info.remotes:
        raise GitError("This repository has no remote to push to.", code="no_remote")
    remote = "origin" if "origin" in info.remotes else info.remotes[0]
    _ok(
        ["push", "--set-upstream", remote, info.branch],
        root,
        timeout=_NETWORK_TIMEOUT_S,
        what="push",
    )
    return f"{remote}/{info.branch}"


def _push_other(info: RepoInfo, branch: str) -> str:
    """Push a branch that is not the one checked out here."""
    root = Path(info.root)
    known = next((entry for entry in info.branches if entry.name == branch), None)
    if known is None:
        raise GitError(f"There is no local branch called {branch}.", code="not_found")
    if not info.remotes:
        raise GitError("This repository has no remote to push to.", code="no_remote")
    remote, _, target = known.upstream.partition("/")
    if not target or remote not in info.remotes:
        remote = "origin" if "origin" in info.remotes else info.remotes[0]
        target = branch
    _ok(
        ["push", "--set-upstream", remote, f"refs/heads/{branch}:refs/heads/{target}"],
        root,
        timeout=_NETWORK_TIMEOUT_S,
        what="push",
    )
    return f"{remote}/{target}"


def pull(folder: str | Path, *, rebase: bool = False) -> str:
    """Bring the current branch up to date with its upstream. Returns a summary.

    The default only fast-forwards, so it can never rewrite or lose a commit;
    a branch that has diverged answers ``code="diverged"`` and the caller
    offers ``rebase``. A rebase that conflicts is aborted, never left half-done.
    """
    path = _folder(folder)
    info = inspect(path)
    if not info.is_repo:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    if info.detached or not info.branch:
        raise GitError("Check out a branch before pulling.", code="detached")
    if not info.upstream:
        raise GitError(
            f"{info.branch} has no branch on the remote to pull from.", code="no_upstream"
        )
    root = Path(info.root)
    require_remote_access(root)
    if not rebase:
        # --no-rebase: a configured pull.rebase must not turn this into a rewrite.
        result = _run(["pull", "--ff-only", "--no-rebase"], root, timeout=_NETWORK_TIMEOUT_S)
        if result.returncode == 0:
            return f"{info.branch} is up to date with {info.upstream}."
        # Asked of git itself, not read from its wording (which follows the locale).
        after = inspect(path)
        if after.ahead > 0 and after.behind > 0:
            raise GitError(
                f"{info.branch} and {info.upstream} have both moved on. "
                "Rebase your commits onto the remote ones to continue.",
                code="diverged",
            )
        raise GitError(f"Git could not pull: {_reason(result)}")
    if info.dirty and _uncommitted(root):
        raise GitError("Commit your changes first, then rebase.", code="dirty")
    # =merges: a local merge commit is replayed as a merge, not flattened away.
    result = _run(["pull", "--rebase=merges"], root, timeout=_NETWORK_TIMEOUT_S)
    if result.returncode != 0:
        conflicts = _run(
            ["diff", "--name-only", "--diff-filter=U"], root, passive=True
        ).stdout.split()
        _run(["rebase", "--abort"], root)
        if conflicts:
            shown = ", ".join(conflicts[:5]) + (" …" if len(conflicts) > 5 else "")
            raise GitError(
                f"Rebasing {info.branch} onto {info.upstream} conflicts in {shown}. "
                "Nothing was changed.",
                code="conflict",
            )
        raise GitError(f"Git could not rebase: {_reason(result)}")
    return f"Rebased {info.branch} onto {info.upstream}."


def update_branch(folder: str | Path, branch: str) -> str:
    """Fast-forward a local branch to its upstream without switching to it."""
    path = _folder(folder)
    info = inspect(path)
    if not info.is_repo:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    name = normalize_branch(branch)
    if name == info.branch:
        return pull(path)
    known = next((entry for entry in info.branches if entry.name == name), None)
    if known is None:
        raise GitError(f"There is no local branch called {name}.", code="not_found")
    remote, _, target = known.upstream.partition("/")
    if not target:
        raise GitError(f"{name} has no branch on the remote to update from.", code="no_upstream")
    root = Path(info.root)
    if known.worktree:
        if not Path(known.worktree).is_dir():
            raise GitError(
                f"The worktree {known.worktree} no longer exists — prune it.", code="prunable"
            )
        # A checked-out branch moves only inside its own checkout.
        result = _run(
            ["pull", "--ff-only", "--no-rebase"],
            Path(known.worktree),
            timeout=_NETWORK_TIMEOUT_S,
        )
    else:
        result = _run(
            ["fetch", remote, f"refs/heads/{target}:refs/heads/{name}"],
            root,
            timeout=_NETWORK_TIMEOUT_S,
        )
    if result.returncode != 0:
        # Commits the upstream lacks, counted by git — not read from its wording.
        own = _run(["rev-list", "--count", f"{known.upstream}..refs/heads/{name}"], root)
        if own.returncode == 0 and own.stdout.strip() not in {"", "0"}:
            raise GitError(
                f"{name} has commits {known.upstream} lacks, so it cannot simply be moved forward.",
                code="diverged",
            )
        raise GitError(f"Git could not update {name}: {_reason(result)}")
    return f"{name} is up to date with {known.upstream}."


def unique_commits(root: Path, branch: str, *, ignoring: str = "") -> int:
    """Commits only ``branch`` has — in no other local branch and on no remote.

    ``ignoring`` names a remote-tracking branch (``origin/feature``) that does
    not count as "elsewhere": the copy that is about to be deleted as well.
    -1 when git cannot say (treated as "there may be some").
    """
    # A pattern for --branches is relative to refs/heads, one for --remotes to refs/remotes.
    elsewhere = [f"--exclude={branch}", "--branches"]
    if ignoring:
        elsewhere.append(f"--exclude={ignoring}")
    elsewhere.append("--remotes")
    result = _run(
        ["rev-list", "--count", f"refs/heads/{branch}", "--not", *elsewhere],
        root,
    )
    text = result.stdout.strip()
    return int(text) if result.returncode == 0 and text.isdigit() else -1


def delete_branch(
    folder: str | Path,
    branch: str,
    *,
    force: bool = False,
    merged: bool = False,
    remote: bool = False,
    with_worktree: bool = False,
    open_folders: list[str] | None = None,
) -> str:
    """Delete a local branch. Returns a summary.

    Refuses the current and the default branch. A branch whose commits exist
    nowhere else answers ``code="unmerged"`` unless ``merged`` (the caller has
    proof its pull request was merged) or ``force`` — the UI asks a second,
    explicit question first. ``remote`` also deletes the branch on the remote.

    A branch checked out in a linked worktree is refused unless
    ``with_worktree``; then that worktree goes too, but only when it holds no
    uncommitted change and no workspace is open in it (``open_folders``).
    """
    path = _folder(folder)
    info = inspect(path)
    if not info.is_repo:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    name = normalize_branch(branch)
    known = next((entry for entry in info.branches if entry.name == name), None)
    if known is None:
        raise GitError(f"There is no local branch called {name}.", code="not_found")
    if name == info.branch:
        raise GitError(
            f"{name} is the branch you are on. Switch to another one first.", code="current"
        )
    if name == info.default_branch:
        raise GitError(f"{name} is the default branch and stays.", code="invalid")
    root = Path(info.root)
    tree = next((entry for entry in info.worktrees if entry.branch == name), None)
    if tree is not None:
        if not with_worktree or tree.main:
            raise GitError(
                f"{name} is checked out in {tree.path}. Remove that worktree first.",
                code="checked_out",
            )
        if worktree_in_use(tree.path, open_folders or []):
            raise GitError(
                f"A workspace is still open in {Path(tree.path).name}. Close it first.",
                code="in_use",
            )
    target_remote, _, target = known.upstream.partition("/")
    also_remote = remote and bool(target) and target_remote in info.remotes
    if not force and not merged:
        # Deleting the remote branch too: its copy is no longer a place the work survives.
        unique = unique_commits(root, name, ignoring=known.upstream if also_remote else "")
        if unique != 0:
            plural = "" if unique == 1 else "s"
            count = f"{unique} commit{plural}" if unique > 0 else "commits"
            raise GitError(
                f"{name} has {count} that exist nowhere else. Delete it anyway?", code="unmerged"
            )
    if tree is not None:
        # Never forced: uncommitted work in the worktree keeps both it and the branch.
        remove_worktree(path, tree.path)
        root = Path(info.main_root or info.root)
    _ok(["branch", "-D", name], root, what=f"delete {name}")
    summary = f"Deleted {name}."
    if also_remote:
        result = _run(["push", target_remote, "--delete", target], root, timeout=_NETWORK_TIMEOUT_S)
        if result.returncode == 0:
            summary = f"Deleted {name} here and on {target_remote}."
        elif "remote ref does not exist" not in (result.stderr or ""):
            summary += f" It could not be deleted on {target_remote}: {_reason(result)}"
    logger.info("Agentic IDE git: {}", summary)
    return summary


def branch_tip(folder: str | Path, branch: str) -> str:
    """The commit a local branch points at, or "" when there is no such branch."""
    path = _folder(folder)
    result = _run(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], path)
    return result.stdout.strip() if result.returncode == 0 else ""


def first_subject(folder: str | Path, branch: str, base: str) -> str:
    """A pull request title for ``branch``: the subject of its oldest own commit."""
    path = _folder(folder)
    own = _run(
        ["log", "--reverse", "--format=%s", "-n", "50", f"{base}..refs/heads/{branch}"], path
    )
    lines = [line.strip() for line in own.stdout.splitlines() if line.strip()]
    if own.returncode == 0 and lines:
        return lines[0]
    last = _run(["log", "--format=%s", "-n", "1", f"refs/heads/{branch}"], path)
    return last.stdout.strip() if last.returncode == 0 and last.stdout.strip() else branch


def fetch(folder: str | Path) -> None:
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    require_remote_access(root)
    _ok(["fetch", "--all", "--prune"], root, timeout=_NETWORK_TIMEOUT_S, what="fetch")


def create_pull_request(
    folder: str | Path, *, title: str = "", body: str = "", draft: bool = False
) -> str:
    """Push if needed, then open a PR with the GitHub CLI. Returns its URL."""
    path = _folder(folder)
    require_remote_access(path)
    if not gh_available():
        raise GitError(
            "Install the GitHub CLI (gh) to open pull requests from here.", code="missing"
        )
    info = inspect(path)
    if not info.is_repo or not info.branch:
        raise GitError("Check out a branch before opening a pull request.", code="detached")
    if info.branch == info.default_branch:
        raise GitError(
            f"You are on {info.branch} itself — open the PR from a feature branch.", code="invalid"
        )
    if not info.upstream or info.ahead:
        push(path)
    args = ["pr", "create", "--base", info.default_branch, "--head", info.branch]
    clean_title = title.strip()
    clean_body = body.strip()
    if clean_title:
        args += ["--title", clean_title, "--body", clean_body]
    elif clean_body:
        args += ["--fill", "--body", clean_body]
    else:
        args += ["--fill"]
    if draft:
        args.append("--draft")
    result = _run(args, Path(info.root), timeout=_NETWORK_TIMEOUT_S, program="gh")
    if result.returncode != 0:
        raise GitError(f"The pull request could not be opened: {_reason(result)}")
    urls = re.findall(r"https?://\S+", result.stdout)
    return urls[-1] if urls else result.stdout.strip()


def merge_back(folder: str | Path, *, into: str = "") -> str:
    """Merge the branch checked out in ``folder`` into ``into`` (default branch).

    Runs in the checkout where ``into`` is checked out, which must have no
    uncommitted changes. A conflicting merge is aborted, never left half-done.
    """
    path = _folder(folder)
    info = inspect(path)
    if not info.is_repo or not info.branch:
        raise GitError("Check out a branch before merging it back.", code="detached")
    if info.dirty and _uncommitted(Path(info.root)):
        raise GitError("Commit this branch's changes first, then merge it back.", code="dirty")
    target = (into or info.default_branch).strip()
    if not target or target == info.branch:
        raise GitError("Pick a different branch to merge into.", code="invalid")
    holder = next((tree for tree in info.worktrees if tree.branch == target), None)
    if holder is None:
        raise GitError(
            f"{target} is not checked out anywhere. Check it out in the main folder first.",
            code="not_checked_out",
        )
    where = Path(holder.path)
    if _uncommitted(where):
        raise GitError(
            f"{where} has uncommitted changes on {target} — commit them first.", code="dirty"
        )
    # The commits themselves, not what "git replace" or a grafts file shows in their place.
    real = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": ""}
    result = _run(["merge", "--no-ff", "--no-edit", info.branch], where, extra_env=real)
    if result.returncode != 0:
        conflicts = _run(
            ["diff", "--name-only", "--diff-filter=U"], where, passive=True
        ).stdout.split()
        _run(["merge", "--abort"], where)
        if conflicts:
            shown = ", ".join(conflicts[:5]) + (" …" if len(conflicts) > 5 else "")
            raise GitError(
                f"Merging {info.branch} into {target} conflicts in {shown}. Nothing was changed — "
                "ask the agent to rebase onto the target branch, then merge again.",
                code="conflict",
            )
        raise GitError(f"Git could not merge: {_reason(result)}")
    return _ok(["rev-parse", "--short", "HEAD"], where).strip()


def _has_submodule(tree: Path) -> bool:
    """Git also asks for --force then: a submodule can hold commits that are nowhere else."""
    modules = _ok(["rev-parse", "--git-path", "modules"], tree).strip()
    entries = _ok(["ls-files", "-sz"], tree, passive=True).split("\0")
    return (tree / modules).is_dir() or any(
        entry.startswith("160000 ") and (tree / entry.partition("\t")[2] / ".git").exists()
        for entry in entries
    )


def remove_worktree(
    folder: str | Path, worktree: str | Path, *, force: bool = False, delete_branch: bool = False
) -> str:
    """Remove a linked worktree of ``folder``'s repository. Returns a summary.

    Refuses the main checkout. Uncommitted work raises ``code="dirty"`` unless
    ``force`` — the UI asks a second, explicit question first. The branch is
    deleted only when asked AND fully merged (``git branch -d``, never ``-D``).
    """
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    info = _layout(root)
    tree = next((entry for entry in info.worktrees if _same_path(entry.path, worktree)), None)
    if tree is None:
        raise GitError("That worktree does not belong to this repository.", code="not_found")
    if tree.main:
        raise GitError("The main checkout cannot be removed.", code="invalid")
    main_root = Path(info.main_root)
    target = Path(tree.path)
    if target.is_dir() and not force:
        # What git asks itself without --force, but not with the programs the worktree names.
        # A file it cannot check counts as a change: removing it could lose an edit.
        if not _same_path(repo_root(target) or "", target):
            raise GitError(f"{target.name} is no checkout of its own any more.")
        status = ["status", "--porcelain", "-z", "--no-renames", "--untracked-files=normal"]
        status.append("--ignore-submodules=none")
        rows = _ok(status, target, what="read the worktree", passive=True).split("\0")[:-1]
        hidden = unchecked(target)
        untouched = hidden - unchecked_edits(target, hidden)
        count = len(set(rows) - {f" M {name}" for name in untouched})
        if count or _has_submodule(target):
            plural = "s" if count != 1 else ""
            what = f"{count} uncommitted change{plural}" if count else "a submodule"
            raise GitError(f"{target.name} has {what}. Remove it anyway?", code="dirty")
    _ok(
        ["-c", "core.longpaths=true", "worktree", "remove", "--force", tree.path],
        main_root,
        what="remove the worktree",
        passive=True,
    )
    summary = f"Removed {Path(tree.path).name}."
    if delete_branch and tree.branch:
        result = _run(["branch", "-d", tree.branch], main_root)
        if result.returncode == 0:
            summary += f" Deleted branch {tree.branch}."
        else:
            summary += f" Kept branch {tree.branch} — it is not merged yet."
    logger.info("Agentic IDE git: {}", summary)
    return summary


def prune_worktrees(folder: str | Path) -> None:
    """Forget worktrees whose folders were deleted by hand."""
    path = _folder(folder)
    root = repo_root(path)
    if root is None:
        raise GitError(f"{path.name} is not a git repository.", code="not_repo")
    _ok(["worktree", "prune"], root, what="prune worktrees")


def worktree_in_use(worktree: str | Path, open_folders: list[str]) -> bool:
    """True when an open workspace runs inside ``worktree`` (its files may be locked)."""
    target = Path(worktree)
    return any(_inside(Path(folder), target) for folder in open_folders if folder)
