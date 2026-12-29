"""Compose committed task results without moving any existing branch or checkout."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

from dodaios.core.coding_plan import Assignment
from dodaios.core.git_safe import not_checked, passive_git
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.orchestrator.verification.workdir import MIN_FREE_BYTES, WorkDir

from . import git_ops


def _git(root: Path, *args: str) -> str:
    try:
        argv, env = passive_git(root, args)
        done = subprocess.run(
            argv,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=git_ops._GIT_TIMEOUT_S,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise git_ops.GitError(f"Git did not answer: {exc}") from exc
    if done.returncode:
        raise git_ops.GitError("Git: " + git_ops._reason(done))
    return done.stdout.rstrip("\n")


def base_commit(root: Path) -> str:
    if git_ops.repo_root(root) != root:
        raise ValueError("Choose the repository root for isolated coding tasks.")
    return _git(root, "rev-parse", "--verify", "HEAD^{commit}")


def _combine(root: Path, base: str, inputs: list[str]) -> str:
    """Only combine the pinned heads of completed prerequisites. Never use a moving ref."""
    merged = base
    for other in dict.fromkeys(inputs):
        if other in {base, merged}:
            continue
        if merged == base:
            merged = other
            continue
        common = _git(root, "merge-base", merged, other)
        if common == other:
            continue
        if common == merged:
            merged = other
            continue
        tree = _git(root, "merge-tree", "--write-tree", merged, other)
        merged = _git(
            root, "commit-tree", tree, "-p", merged, "-p", other, "-m", "Combine coding tasks"
        )
    return merged


def checkout(root: Path, key: str, base: str, inputs: list[str]) -> WorkDir:
    if shutil.disk_usage(root).free < MIN_FREE_BYTES:
        raise ValueError("Not enough disk space for an isolated checkout.")
    revision = _combine(root, base, inputs)
    branch = f"agent/{key}-{uuid.uuid4().hex[:10]}"
    prepared = git_ops.prepare(
        root, "new_worktree", branch=branch, base=revision, run_setup=False
    )
    folder = Path(prepared.folder).resolve()
    if not prepared.created or folder == root or prepared.branch != branch:
        raise ValueError("A fresh worktree is required for every task.")
    made = WorkDir(str(folder), branch, revision, "", str(root))
    if _head(made) != revision:
        raise ValueError("The new worktree does not match the requested revision.")
    return made


def _head(made: WorkDir) -> str:
    folder = Path(made.folder)
    if _git(folder, "symbolic-ref", "HEAD") != f"refs/heads/{made.branch}":
        raise ValueError(f"Expected branch {made.branch}.")
    status = _git(
        folder, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=normal"
    )
    rows = {row for row in status.split("\0") if row}
    # Git lists each file behind a skipped filter that was written, also in a new checkout.
    hidden = git_ops.unchecked(folder)
    if rows - {f" M {name}" for name in hidden}:
        raise ValueError(f"Uncommitted files remain on {made.branch}.")
    if edits := git_ops.unchecked_edits(folder, hidden):
        raise ValueError(
            f"Uncommitted edits may remain on {made.branch}. {not_checked(edits)}. "
            f"A plain `git status` in {folder} in a terminal checks them."
        )
    return _git(folder, "rev-parse", "--verify", "HEAD^{commit}")


def result_commit(made: WorkDir, node: Assignment) -> str:
    head = _head(made)
    if not node.owns:
        if head != made.base_sha:
            raise ValueError(f"{node.id} changed an inspection-only checkout.")
        return head
    folder = Path(made.folder)
    _git(folder, "merge-base", "--is-ancestor", made.base_sha, head)
    changed = _git(folder, "diff", "--no-renames", "--name-only", "-z", made.base_sha, head)
    if not changed:
        raise ValueError(f"No committed change from {node.id}.")
    for path in changed.rstrip("\0").split("\0"):
        if not node.covers(path):
            raise ValueError(f"{node.id} changed a path outside its assignment: {path}.")
    return head
