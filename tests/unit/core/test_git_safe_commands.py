"""Run every accepted command against each program a repository can name."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from dodaios.core import git_safe
from dodaios.core.git_safe import RepositoryProgramError, passive_git
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    CANARIES,
    SINCE,
    CanaryRepository,
    canary_repository,
    git,
    git_version,
    person_home,
)

#: Every command and option ``passive_git`` accepts. The last ones write.
COMMANDS: tuple[tuple[str, ...], ...] = (
    ("status",),
    ("status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", "--find-renames"),
    ("status", "--porcelain", "--ignore-submodules=none"),
    ("status", "--short", "--no-ahead-behind", "--no-renames"),
    ("status", "-s", "-b"),
    ("status", "-sb"),
    ("diff",),
    ("-c", "color.ui=false", "--literal-pathspecs", "diff", "HEAD", "--", "edited.canary"),
    ("-c", "diff.autoRefreshIndex=false", "diff", "--shortstat"),
    ("-c", "core.longpaths=true", "diff", "--raw", "--numstat", "--no-renames", "--relative"),
    ("diff", "--cached", "--quiet"),
    ("diff", "--staged"),
    ("diff", "--stat", "--no-color", "HEAD"),
    ("diff", "--stat=120", "-M", "--diff-filter=ACMR", "HEAD~2", "HEAD"),
    ("diff", "--name-status", "-z", "--no-ext-diff", "--no-textconv"),
    ("diff", "--name-only", "HEAD"),
    ("diff", "-R", "-U3", "--binary", "--full-index", "HEAD~2", "HEAD"),
    ("diff", "--no-index", "--binary", "--", os.devnull, "edited.canary"),
    ("log", "-1"),
    ("log", "-m", "--first-parent", "--numstat", "--no-renames", "--format=%H"),
    ("log", "--all", "--topo-order", "--decorate=full", "--skip=1", "-n5"),
    ("log", "--branches", "--remotes", "--tags", "--no-decorate", "--name-only", "--reverse"),
    ("log", "-g", "--date=unix", "--max-count=2", "--oneline"),
    ("log", "--author=x", "--since=1.days", "-F", "--grep=x", "--no-show-signature"),
    ("log", "--fixed-strings", "-1"),
    ("log", "--no-walk", "HEAD"),
    ("log", "--graph", "--stat"),
    ("log", "--name-status"),
    ("log", "--no-walk=unsorted", "--stdin"),
    ("show", "HEAD"),
    ("show", "HEAD:edited.canary"),
    ("show", "-s", "--format=%B", "HEAD"),
    ("show", "--shortstat", "HEAD"),
    ("show", "--stat", "HEAD"),
    ("show", "--name-status", "HEAD"),
    ("show", "--no-renames", "--name-only", "--relative", "HEAD"),
    ("diff-tree", "-r", "-z", "-M", "--name-status", "--no-commit-id", "--root", "HEAD"),
    ("diff-tree", "-r", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "HEAD~2", "HEAD"),
    ("diff-tree", "-r", "--name-only", "--diff-filter=M", "--no-textconv", "HEAD~2", "HEAD"),
    ("cat-file", "blob", "side:merged.canary"),
    ("cat-file", "-e", "HEAD"),
    ("cat-file", "-s", "HEAD"),
    ("cat-file", "--batch"),
    ("cat-file", "--batch-check"),
    ("cat-file", "--batch-check=%(objectname)"),
    ("check-attr", "-z", "--stdin", "filter"),
    ("check-ignore", "-z", "--stdin"),
    ("check-ref-format", "--branch", "x"),
    ("check-ref-format", "--normalize", "refs//x"),
    ("config", "--get", "user.name"),
    ("config", "--bool", "--get", "core.bare"),
    ("config", "--get-regexp", "^user"),
    ("for-each-ref", "--count=3", "--sort=-committerdate", "--format=%(upstream:track)"),
    ("for-each-ref", "--merged=HEAD"),
    ("grep", "-I", "-i", "-F", "-l", "-z", "--no-textconv", "-e", "-one", "-e", "one"),
    ("grep", "-n", "-w", "-E", "one", "HEAD"),
    ("grep", "-c", "one"),
    ("grep", "-P", "one"),
    ("grep", "-m", "3", "one"),
    ("hash-object", "-w", "--stdin"),
    ("hash-object", "--no-filters", "-w", "--stdin-paths"),
    ("ls-files", "--cached", "--others", "--exclude-standard"),
    ("ls-files", "--others", "--ignored", "--exclude-standard", "--directory"),
    *(("ls-files", form) for form in ("-cz", "-coz", "-oz", "-sz", "-u", "-v", "-z")),
    ("ls-tree", "-r", "-l", "-z", "--full-tree", "side"),
    ("ls-tree", "--name-only", "side"),
    ("merge-base", "--is-ancestor", "HEAD", "side"),
    ("reflog", "show", "--format=%H", "--max-count=3", "HEAD"),
    ("remote", "-v"),
    ("remote", "get-url", "--push", "origin"),
    ("rev-list", "--count", "--all", "--since=1.days", "--author=x", "--fixed-strings"),
    ("rev-list", "-1", "--first-parent", "--before=@1", "HEAD"),
    ("rev-list", "-n1", "--parents", "--topo-order", "HEAD", "--not", "--remotes=origin"),
    ("rev-list", "--ignore-missing", "--max-count=2", "HEAD"),
    ("rev-parse", "--git-dir", "--git-common-dir", "--show-prefix"),
    ("rev-parse", "--is-inside-work-tree", "--is-shallow-repository", "--show-object-format"),
    ("rev-parse", "--show-toplevel"),
    ("rev-parse", "--path-format=absolute", "--git-path", "index"),
    ("rev-parse", "--abbrev-ref", "--symbolic-full-name", "HEAD"),
    ("rev-parse", "--verify", "--quiet", "HEAD"),
    ("rev-parse", "-q", "--short", "HEAD"),
    ("show-ref", "--verify", "--quiet", "refs/heads/side"),
    ("stash", "list", "--format=%gd"),
    ("symbolic-ref", "--quiet", "HEAD"),
    ("symbolic-ref", "-q", "--short", "HEAD"),
    ("worktree", "list", "--porcelain"),
    ("worktree", "list", "--porcelain", "-z"),
    ("branch", "--show-current"),
    ("merge-tree", "--write-tree", "side", "HEAD~1"),
    ("update-ref", "refs/kept/one", "HEAD"),
    ("update-ref", "-d", "refs/kept/one"),
    ("update-ref", "-z", "--stdin"),
    ("branch", "kept", "HEAD"),
    ("branch", "-D", "kept"),
    ("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "-kept"),
    ("add", "-A", "--ignore-errors"),
    ("add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul"),
    ("update-index", "--add", "--remove", "edited.canary"),
    ("update-index", "--assume-unchanged", "-z", "--stdin"),
    ("update-index", "--no-assume-unchanged", "-z", "--stdin"),
    ("update-index", "--force-remove", "same.canary"),
    ("update-index", "-z", "--index-info"),
    ("write-tree",),
    ("apply", "--whitespace=nowarn", "../change.patch"),
    ("stash", "create"),
    ("worktree", "add", "--no-checkout", "--detach", "../fresh", "HEAD"),
    ("worktree", "remove", "--force", "../fresh"),
    ("worktree", "add", "--no-checkout", "-b", "made", "../fresh", "HEAD"),
    ("worktree", "prune"),
    ("commit", "-m", "-kept"),
    ("read-tree", "HEAD"),
    ("read-tree", "-m", "-u", "HEAD"),
)
INPUT = {
    "--batch": "side:merged.canary\n",
    "--stdin": "",
    "--stdin-paths": "edited.canary\n",
    "--index-info": f"0 {'0' * 40}\tsame.canary\0",
    "--pathspec-from-file=-": ".\0",
}
PATCH = "--- /dev/null\n+++ b/new.canary\n@@ -0,0 +1 @@\n+new\n"
#: Needs a newer git than 2.25.
RECENT = {
    "merge-tree": (2, 38),
    "-m 3": (2, 38),
    "worktree list --porcelain -z": (2, 36),
    "--show-object-format": (2, 28),
}


#: Needs an object the partial clone lacks; how many of these fail depends on the version.
_NEED_THE_BLOB = {
    "cat-file blob side:merged.canary",
    "cat-file --batch",
    "ls-tree -r -l -z --full-tree side",
    "log --branches --remotes --tags --no-decorate --name-only --reverse",
    "log --graph --stat",
}
#: What the passive mode may not answer: it fails instead of starting the program.
REFUSED = {
    "gpg.sign": {"commit -m -kept"},
    "core.sshCommand": _NEED_THE_BLOB,
    "remote.uploadpack": _NEED_THE_BLOB,
    "alias.remote-helper": _NEED_THE_BLOB,
}


def run(
    argv: Sequence[str], folder: Path, env: dict[str, str] | None = None, data: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, cwd=folder, env=env, input=data, capture_output=True, check=False, timeout=60,
        encoding="utf-8", errors="replace", creationflags=NO_WINDOW_CREATIONFLAGS,
    )  # fmt: skip


def private_index(folder: Path, base: Path) -> dict[str, str]:
    """A copy of the index of ``folder``, with its time stamp, as the app takes a snapshot."""
    index = base / "private-index"
    shutil.copy2(folder / git(folder, "rev-parse", "--git-path", "index").strip(), index)
    return {"GIT_INDEX_FILE": str(index)}


def started(repository: CanaryRepository, folder: Path) -> tuple[dict[str, set[str]], set[str]]:
    """Which canaries each accepted command started, and the commands that failed."""
    private = private_index(folder, repository.base)
    found: dict[str, set[str]] = {}
    failed: set[str] = set()
    for line, args, data in _lines(repository, folder):
        fills = any(line.startswith(form) for form in git_safe._INTO_INDEX)
        try:
            argv, env = passive_git(folder, args, env=private if fills else None)
        except RepositoryProgramError:
            failed.add(line)
            continue
        done = run(argv, folder, env, data)
        # A signal is a failure too. Some builds of git have no Perl-compatible patterns.
        if done.returncode not in (0, 1) and "Perl-compatible" not in done.stderr:
            failed.add(line)
        if repository.fired:
            found[line] = repository.fired
    return found, failed


def is_live(repository: CanaryRepository, folder: Path) -> bool:
    """Whether plain git starts a canary at all; if not, a test of it proves nothing."""
    for _line, args, data in _lines(repository, folder):
        run(["git", *args], folder, data=data)
        if repository.fired:
            return True
    return False


def _lines(
    repository: CanaryRepository, folder: Path
) -> Iterator[tuple[str, tuple[str, ...], str]]:
    (repository.base / "change.patch").write_text(PATCH, newline="\n")
    (folder / "new.canary").unlink(missing_ok=True)
    for args in COMMANDS:
        line = " ".join(args)
        if not any(word in line and git_version() < since for word, since in RECENT.items()):
            repository.reset()
            yield line, args, next((INPUT[word] for word in args if word in INPUT), "")


def test_every_accepted_option_is_run_against_the_canaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refused() -> bool:
        try:
            for args in COMMANDS:
                git_safe._checked(list(args))
        except ValueError:
            return True
        return False

    assert not refused()
    untested = []
    for form, options in dict(git_safe._FORMS).items():
        for option in options.split():
            rest = " ".join(word for word in options.split() if word != option)
            monkeypatch.setitem(git_safe._FORMS, form, rest)
            untested += [] if refused() else [f"{form} {option}"]
        monkeypatch.delitem(git_safe._FORMS, form)
        untested += [] if refused() else [form]
        monkeypatch.undo()
    assert untested == []


@pytest.mark.parametrize("name", CANARIES)
def test_no_command_starts_a_program_the_repository_names(
    canary_repository: CanaryRepository, name: str  # noqa: F811
) -> None:
    canary_repository.arm(name)
    found, failed = started(canary_repository, canary_repository.root)
    assert found == {}
    if git_version() >= (2, 26):  # an older git cannot check any of these settings
        assert failed <= REFUSED.get(name, set())

    if git_version() >= SINCE.get(name, (0, 0)):
        assert is_live(canary_repository, canary_repository.root)
