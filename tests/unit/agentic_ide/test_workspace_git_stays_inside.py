"""The workspace git tool writes and commits only inside the named workspace."""

from __future__ import annotations

import contextlib
import json
import subprocess
from pathlib import Path

import pytest

from dodaios.agentic_ide import workspace_git
from dodaios.agentic_ide.git_ops import GitError


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def repository(path):
    path.mkdir(parents=True)
    git(path, "init", "-qb", "main")
    git(path, "config", "user.name", "a")
    git(path, "config", "user.email", "a@b")
    (path / "a.txt").write_text("a", encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "first")
    return path


@pytest.mark.parametrize("absolute", [True, False])
def test_restore_never_writes_to_a_path_named_in_a_ref(tmp_path, absolute):
    workspace = repository(tmp_path / "ws")
    target = tmp_path / "home" / "autostart"
    named = str(target) if absolute else "../home/autostart"
    head = git(workspace, "rev-parse", "HEAD")
    note = "archived-worktree " + json.dumps({"branch": "feature", "path": named})
    commit = git(workspace, "commit-tree", f"{head}^{{tree}}", "-p", head, "-m", note)
    git(workspace, "update-ref", "refs/dodaios/archived-worktrees/feature-1-aa", commit)

    restored = None
    with contextlib.suppress(GitError):
        restored = workspace_git._perform(
            "worktree_restore", str(workspace), {"worktree": "feature"}, []
        )

    assert not target.exists()
    if restored is not None:
        assert Path(restored["folder"]).resolve().is_relative_to(workspace.resolve())


def test_commit_leaves_the_rest_of_a_larger_repository_alone(tmp_path):
    top = repository(tmp_path / "top")
    workspace = top / "ws"
    workspace.mkdir()
    (workspace / "in.txt").write_text("x", encoding="utf-8")
    (top / "diary.txt").write_text("PRIVATE", encoding="utf-8")

    with contextlib.suppress(GitError):
        workspace_git._perform("commit", str(workspace), {"message": "x"}, [])

    assert "diary.txt" not in git(top, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
