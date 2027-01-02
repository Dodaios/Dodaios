"""Reads of a partial clone must never fetch missing objects."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    CanaryRepository,
    canary_repository,
    git,
    git_version,
    person_home,
)
from tests.unit.core.test_git_call_sites import _call


def _update_check(root: Path, spec: str) -> Any:
    ask = import_module("dodaios.ui.web.update_routes")._git_output
    return asyncio.run(ask(["show", spec], cwd=root))


def _rollback_check(root: Path, spec: str) -> Any:
    return import_module("dodaios.setup.update_rollback")._git_show(root, spec)


@pytest.mark.parametrize("read", [_update_check, _rollback_check])
def test_a_read_of_the_own_checkout_fetches_nothing(
    canary_repository: CanaryRepository, read: Callable[[Path, str], Any]  # noqa: F811
) -> None:
    canary_repository.arm("core.sshCommand")
    assert read(canary_repository.root, "side:plain.txt")
    assert read(canary_repository.root, "side:merged.canary") is None
    assert canary_repository.fired == set()


def test_a_version_a_partial_clone_lacks_is_no_new_file(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    ops = import_module("dodaios.agentic_ide.git_ops")
    scm = import_module("dodaios.agentic_ide.scm")
    root = canary_repository.root
    lacking = git(root, "rev-parse", "side").strip()
    # A commit whose parent has the lost version.
    tree = git(root, "rev-parse", "HEAD^{tree}").strip()
    commit = git(root, "commit-tree", tree, "-p", lacking, "-m", "after").strip()
    canary_repository.arm("core.sshCommand")
    canary_repository.reset()
    for read in (
        lambda: scm.commit_file_diff(root, commit, "merged.canary"),
        lambda: scm.session_file_diff(root, "merged.canary", lacking),
    ):
        with pytest.raises(ops.GitError, match="partial clone does not hold every version"):
            read()
    assert scm.session_file_diff(root, "unknown.txt", lacking)["before"] is None
    assert scm.commit_file_diff(root, commit, "sub")["before"] is None
    assert canary_repository.fired == set()


def test_a_git_that_is_too_old_is_told_apart_from_a_partial_clone(
    canary_repository: CanaryRepository, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    safe = import_module("dodaios.core.git_safe")
    ask = safe._ask

    def old_git(folder: str, env: Any, *args: str, stdin: str = "") -> list[str]:
        if "--show-scope" in args:
            raise subprocess.CalledProcessError(129, "git")
        return ask(folder, env, *args, stdin=stdin)

    monkeypatch.setattr(safe, "_ask", old_git)
    canary_repository.arm("filter.clean")
    diff = import_module("dodaios.agentic_ide.branch_contents").branch_file_diff
    # Without the settings a diff asks for, git names what it cannot read itself.
    with pytest.raises(ValueError, match="Update Git"):
        diff(canary_repository.root, "side", "main", "merged.canary")


_MISSING = "1234567890" * 4


def _undo(root: Path) -> None:
    changes = import_module("dodaios.agentic_ide.turn_changes")
    history = import_module("dodaios.agentic_ide.change_history")
    with pytest.raises(changes.ChangeError):
        history._read_turn(root, root, _MISSING, _MISSING)


def _replay(root: Path) -> None:
    files = import_module("dodaios.rsi.bench.at_commit").CommitFiles(root, _MISSING)
    assert not files.exists()
    files.commit = "side"
    if git_version() >= (2, 29):  # an older git lists nothing when one file is missing
        assert files.read("plain.txt")
    files.read("merged.canary")
    files.could_match("side", "")
    files.close()


def _fork(root: Path) -> None:
    fork = import_module("dodaios.agentic_ide.fork")
    assert fork.suggest_name(root, "missing", "")
    with pytest.raises(fork.ForkError):
        fork._resolve_worktree_base(root, "", "refs/heads/missing")


def _brief(root: Path) -> None:
    git(root, "symbolic-ref", "HEAD", "refs/heads/missing")
    assert import_module("dodaios.briefs.repo_reader").git_context(root)


#: Call sites that read objects, each for a commit or a file that is not there.
INCOMPLETE: dict[str, Callable[[Path], Any]] = {
    "undo of a turn": _undo,
    "replay at a commit": _replay,
    "fork": _fork,
    "cloud task": _call("agent_chat.runner_cli.cloud_runner", "_remote_cloud_branch"),
    "brief": _brief,
    "archived worktrees": _call("agentic_ide.worktree_archive", "archived"),
}


@pytest.mark.parametrize("site", INCOMPLETE)
@pytest.mark.parametrize("canary", ["core.sshCommand", "remote.uploadpack", "alias.remote-helper"])
def test_a_look_at_a_partial_clone_fetches_nothing(
    canary_repository: CanaryRepository, site: str, canary: str  # noqa: F811
) -> None:
    root = canary_repository.root
    archived = import_module("dodaios.agentic_ide.worktree_archive").ARCHIVE_REF_PREFIX
    for ref in ("refs/heads/missing", "refs/remotes/origin/main", f"{archived}missing"):
        path = root / ".git" / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_MISSING + "\n")
    canary_repository.arm(canary)
    canary_repository.reset()
    INCOMPLETE[site](root)
    assert canary_repository.fired == set()
