"""``passive_git`` starts nothing a repository names, and still answers correctly."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import pytest

from dodaios.core import git_safe
from dodaios.core.git_safe import (
    RepositoryProgramError,
    all_but,
    all_but_args,
    leave_out,
    not_checked,
    object_texts,
    passive_git,
    person_git_prefix,
    safe_git_prefix,
    unchecked_edits,
    unchecked_files,
)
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


def ask(
    folder: Path, *args: str, env: dict[str, str] | None = None, exact: bool = False, data: str = ""
) -> str:
    argv, child = passive_git(folder, args, env=env, exact=exact)
    return run(argv, folder, child, data).stdout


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


@pytest.mark.parametrize("where", ["worktree", "include", "submodule", "nested"])
def test_no_place_for_config_gets_past(
    canary_repository: CanaryRepository, where: str  # noqa: F811
) -> None:
    canary_repository.arm(where=where)
    folder = canary_repository.nested if where == "nested" else canary_repository.root
    if where == "submodule":
        git(folder, "config", "diff.submodule", "diff")
        git(folder, "config", "submodule.recurse", "true")
    assert started(canary_repository, folder)[0] == {}
    assert is_live(canary_repository, folder)


def test_a_linked_worktree_and_a_subfolder_read_the_same_config(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    canary_repository.arm()
    inside = canary_repository.root / "docs"
    inside.mkdir()
    for folder in (canary_repository.linked, inside):
        assert started(canary_repository, folder)[0] == {}


@pytest.mark.parametrize(
    "spelling",
    [
        '[FILTER "canary"]\nCLEAN = {}\n',
        "[filter.canary]\nclean = {}\n",
        '[core] x = 1\r\n[Filter\t  "ca\\nary"] clean = {}\r\n',
        '\ufeff[filter "canary"]\nclean = {}\n',
    ],
)
def test_the_quick_look_at_the_config_misses_no_spelling(
    canary_repository: CanaryRepository, spelling: str  # noqa: F811
) -> None:
    config = canary_repository.root / ".git" / "config"
    command = f'"{canary_repository._mark("spelled")}; cat"'
    text = spelling.format(command)
    config.write_bytes(
        (text + config.read_text()).encode() if text[0] == "\ufeff"
        else (config.read_text() + text).encode()
    )  # fmt: skip
    canary_repository.reset()
    ask(canary_repository.root, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], canary_repository.root)
    assert canary_repository.fired == {"spelled"}


def test_a_broken_git_folder_does_not_hide_the_repository_around_it(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    """Git then takes the next repository upwards, and that one's config."""
    canary_repository.arm("filter.clean")
    inner = canary_repository.root / "inner"
    git(canary_repository.root, "init", "-q", str(inner))
    (inner / ".git" / "HEAD").unlink()
    canary_repository.reset()
    ask(inner, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], inner)
    assert canary_repository.fired == {"filter.clean"}


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_a_head_that_is_a_dangling_link_is_still_a_repository(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    head = canary_repository.root / ".git" / "HEAD"
    canary_repository.arm("filter.clean")
    head.unlink()
    head.symlink_to("refs/heads/not-there")
    canary_repository.reset()
    ask(canary_repository.root, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], canary_repository.root)
    assert canary_repository.fired == {"filter.clean"}


def test_a_pointer_git_reads_differently_is_left_to_git(
    canary_repository: CanaryRepository, tmp_path: Path  # noqa: F811
) -> None:
    """Git stops at a NUL in a ``.git`` file, where a path in Python does not."""
    canary_repository.arm("filter.clean")
    folder = tmp_path / "pointer"
    folder.mkdir()
    for name in (".gitattributes", "same.canary"):
        shutil.copy(canary_repository.root / name, folder)
    target = (canary_repository.root / ".git").as_posix().encode()
    (folder / ".git").write_bytes(b"gitdir: " + target + b"\0more\n")
    ask(folder, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], folder)
    assert canary_repository.fired == {"filter.clean"}


@pytest.mark.skipif(os.name != "nt", reason="only Windows has a current folder on each drive")
def test_a_pointer_that_counts_from_the_folder_git_is_in_is_left_to_git(
    canary_repository: CanaryRepository, tmp_path: Path  # noqa: F811
) -> None:
    canary_repository.arm("filter.clean")
    folder = tmp_path / "pointer"
    shutil.copytree(canary_repository.root / ".git", folder / "docs" / "store")
    for name in (".gitattributes", "same.canary"):
        shutil.copy(canary_repository.root / name, folder)
    (folder / ".git").write_text(f"gitdir: {folder.drive}store\n")
    ask(folder / "docs", "status")
    assert canary_repository.fired == set()
    run(["git", "status"], folder / "docs")
    assert canary_repository.fired == {"filter.clean"}


def test_automatic_garbage_collection_does_not_start(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    mark = tmp_path / "mark"
    with (root / ".git" / "config").open("a") as handle:
        handle.write(
            "[gc]\n auto = 1\n autoDetach = false\n pruneExpire = now\n cruftPacks = true\n"
            f" recentObjectsHook = \"echo x >> '{mark.as_posix()}'\"\n"
            "[maintenance]\n autoDetach = false\n strategy = gc\n"
        )
    blobs = "".join(f"blob\ndata <<E\n{n}\nE\n" for n in range(900))
    git(root, "-c", "fastimport.unpackLimit=5000", "fast-import", "--quiet", data=blobs)
    (root / "a.txt").write_text("one\n")
    git(root, "add", "a.txt")
    ask(root, "commit", "-m", "one", exact=True)
    assert git(root, "log", "--format=%s") == "one\n"
    assert not mark.exists()
    if git_version() >= (2, 43):
        git(root, "commit", "-qm", "two", "--allow-empty")
        assert mark.exists()


@pytest.mark.parametrize("condition", ["gitdir:**/worktrees/fresh", "onbranch:made"])
def test_a_new_worktree_is_filled_by_a_call_that_reads_its_own_config(
    canary_repository: CanaryRepository, tmp_path: Path, condition: str  # noqa: F811
) -> None:
    root, fresh = canary_repository.root, tmp_path / "fresh"
    names = ("filter.smudge", "filter.clean", "hook.command")
    (root / ".git" / "own.cfg").write_text("".join(map(canary_repository.config, names)))
    git(root, "config", f"includeIf.{condition}.path", "own.cfg")
    add = ("worktree", "add", "-b", "made", str(fresh), "HEAD")
    with pytest.raises(ValueError, match="needs --no-checkout"):
        passive_git(root, add)
    ask(root, *add, "--no-checkout")
    ask(fresh, "read-tree", "-m", "-u", "HEAD")
    assert canary_repository.fired == set()
    assert (fresh / "same.canary").read_text() == "one\ntwo\nthree\n"
    assert ask(fresh, "status", "--porcelain") == ""

    git(root, "worktree", "remove", "--force", str(fresh))
    git(root, "branch", "-D", "made")
    canary_repository.reset()
    git(root, *add)
    assert "filter.smudge" in canary_repository.fired


def test_no_word_a_repository_could_know_is_an_allowed_protocol(tmp_path: Path) -> None:
    script = (
        "from dodaios.core.git_safe import passive_git as p;"
        "print(p('.', ['log'])[1]['GIT_ALLOW_PROTOCOL'])"
    )
    words = {run([sys.executable, "-c", script], Path.cwd()).stdout.strip() for _ in range(2)}
    assert len(words) == 2
    assert all(len(word) >= 32 for word in words)


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links and a shell script")
def test_the_path_the_app_was_started_through_changes_nothing(
    canary_repository: CanaryRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """An ``includeIf`` can ask for the path in ``PWD``, and a shell around git sets that."""
    root, link, shim = canary_repository.root, tmp_path / "link", tmp_path / "bin" / "git"
    link.symlink_to(root)
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/sh\nexec "{shutil.which("git")}" "$@"\n')
    shim.chmod(0o755)
    (root / ".git" / "own.cfg").write_text(canary_repository.config("filter.clean"))
    git(root, "config", f"includeIf.gitdir:{link}/.git.path", "own.cfg")
    monkeypatch.setenv("PWD", str(link))
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
    canary_repository.reset()
    ask(link, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], link)
    assert canary_repository.fired == {"filter.clean"}


# ------------------------------------------------------------- right answers


def _filtered(root: Path) -> None:
    """A repository that keeps ``*.up`` in capitals, checked out in small letters."""
    root.mkdir()
    git(root, "init", "-q")
    (root / ".gitattributes").write_text("*.up filter=capitals\n")
    (root / "a.up").write_text("text\n")
    git(root, "-c", "filter.capitals.clean=tr a-z A-Z", "add", "--all")
    git(root, "commit", "-qm", "one")
    assert git(root, "show", "HEAD:a.up") == "TEXT\n"
    os.utime(root / "a.up", (1_700_000_000, 1_700_000_000))


def test_a_filter_of_the_person_keeps_the_status_right(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    root = tmp_path / "project"
    _filtered(root)
    with (person_home / ".gitconfig").open("a") as handle:
        handle.write('[filter "capitals"]\n clean = tr a-z A-Z\n required = true\n')
    assert ask(root, "status", "--porcelain") == ""

    # The repository giving the same name to its own program changes nothing.
    mark = tmp_path / "mark"
    git(root, "config", "filter.capitals.clean", f"echo x >> '{mark.as_posix()}'")
    assert ask(root, "status", "--porcelain") == ""
    assert ask(root, "diff", "--stat") == ""
    assert not mark.exists()


def test_no_answer_has_the_colours_the_person_set(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    (root / "a.txt").write_text("one\n")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "one")
    (root / "a.txt").write_text("two\n")
    for keys in (["color.ui"], ["color.ui", "color.diff"]):
        for key in keys:
            git(root, "config", "--global", key, "always")
        for args in (["diff"], ["grep", "-n", "two"], ["status", "--short"]):
            assert "\x1b" in git(root, *args)
            assert "a.txt" in ask(root, *args) and "\x1b" not in ask(root, *args)


def test_a_filter_of_the_person_loads_no_module_from_the_repository(
    tmp_path: Path, person_home: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """``python -m`` looks in the current folder first, and git runs a filter in the repository."""
    root, tools, mark = tmp_path / "project", tmp_path / "tools", tmp_path / "mark"
    _filtered(root)
    tools.mkdir()
    module = "import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read().upper())\n"
    (tools / "capitals.py").write_text(module)
    (root / "capitals.py").write_text(f"open({str(mark)!r}, 'w').close()\n{module}")
    monkeypatch.setenv("PYTHONPATH", str(tools))
    command = f'"{Path(sys.executable).as_posix()}" -m capitals'
    git(root, "config", "--global", "filter.capitals.clean", command)
    git(root, "config", "--global", "filter.capitals.required", "true")
    assert ask(root, "status", "--porcelain") == "?? capitals.py\n"
    assert not mark.exists()
    git(root, "status")
    assert mark.exists()


@pytest.mark.parametrize("off", ["", "cat"])
def test_a_filter_the_repository_switched_off_stays_off(
    tmp_path: Path, person_home: Path, off: str  # noqa: F811
) -> None:
    git(tmp_path, "config", "--global", "filter.capitals.clean", "tr a-z A-Z")
    git(tmp_path, "config", "--global", "filter.capitals.required", "true")
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "filter.capitals.clean", off)
    git(root, "config", "filter.capitals.required", "false")
    (root / ".gitattributes").write_text("*.up filter=capitals\n")
    (root / "a.up").write_text("text\n")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "one")
    os.utime(root / "a.up", (1_700_000_000, 1_700_000_000))
    assert ask(root, "status", "--porcelain") == ""
    assert unchecked_files(root) == set()
    (root / "a.up").write_text("edit\n")
    ask(root, "add", "--all", exact=True)
    assert git(root, "show", ":a.up") == "edit\n"


def _own_filter(root: Path) -> None:
    """:func:`_filtered`, with the filter in the repository only and one untouched file."""
    _filtered(root)
    git(root, "config", "filter.capitals.clean", "tr a-z A-Z")
    git(root, "config", "filter.capitals.required", "true")
    (root / "plain.txt").write_text("one\n")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "two")
    os.utime(root / "a.up", (1_600_000_000, 1_600_000_000))


def test_a_file_behind_a_skipped_filter_is_not_checked_rather_than_modified(
    tmp_path: Path, person_home: Path  # noqa: F811
) -> None:
    root = tmp_path / "project"
    _own_filter(root)
    names = {"\u00e4.up", "docs/b.up"}
    if os.name != "nt":
        names |= {"new\nline.up", ":odd.up"}
    (root / "docs").mkdir()
    for name in (*names, "new.txt"):
        (root / name).write_text("text\n")
    git(root, "status")
    os.utime(root / "a.up", (1_500_000_000, 1_500_000_000))
    assert ask(root, "diff", "--name-only") == "a.up\n"
    assert unchecked_files(root) == {"a.up", *names}
    assert git(root, "diff", "--name-only") == ""

    # The names are the same from every folder, as in the answers they are held against.
    docs = root / "docs"
    os.utime(root / "a.up", (1_400_000_000, 1_400_000_000))
    assert unchecked_files(docs) == {"a.up", *names}
    assert ask(docs, "diff", "--name-only") == "a.up\n"
    assert "text" in ask(docs, "diff", "--", ":/")
    assert ask(docs, "diff", *all_but_args(unchecked_files(docs))) == ""

    # What is staged or deleted is a change, whatever the file on disk holds.
    (root / "a.up").write_text("staged\n")
    git(root, "add", "a.up")
    os.utime(root / "a.up", (1_300_000_000, 1_300_000_000))
    assert ask(root, "status", "--porcelain", "--untracked-files=no") == "MM a.up\n"
    (root / "a.up").unlink()
    assert unchecked_files(root) == names

    # A filter of the person is run, so its files are checked.
    with (person_home / ".gitconfig").open("a") as handle:
        handle.write('[filter "capitals"]\n clean = tr a-z A-Z\n')
    assert unchecked_files(root) == set()


def test_a_snapshot_leaves_out_what_cannot_be_checked(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    root = tmp_path / "project"
    _own_filter(root)
    (root / "gone.up").write_text("text\n")
    git(root, "add", "gone.up")
    git(root, "commit", "-qm", "more")
    (root / "gone.up").unlink()
    (root / "plain.txt").write_text("edit\n")
    (root / "new.up").write_text("new text\n")
    env = private_index(root, tmp_path)
    add = ("add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul")
    ask(root, *add, env=env, data="\0".join(all_but(unchecked_files(root))))
    changed = ask(root, "diff", "--cached", "HEAD", env=env)
    assert "+edit" in changed
    assert "text" not in changed
    names = ("diff", "--cached", "--name-status", "-z", "HEAD")
    assert ask(root, *names, env=env) == "D\0gone.up\0M\0plain.txt\0"
    text = git(root, "hash-object", "--no-filters", "a.up").strip()
    assert run(["git", "cat-file", "-e", text], root).returncode, "the plain text was stored"

    # Whoever commits next still stores the filtered form.
    (root / "plain.txt").write_text("edited again\n")
    git(root, "commit", "-qam", "three")
    assert git(root, "show", "--name-only", "--format=", "HEAD") == "gone.up\nplain.txt\n"
    assert git(root, "show", "HEAD:a.up") == "TEXT\n"


def test_only_a_file_git_lists_as_changed_is_named(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    """All others are as they were last staged, however many there are."""
    root = tmp_path / "project"
    _own_filter(root)
    for number in range(3):
        (root / f"{number}.up").write_text("text\n")
    git(root, "add", "--all")
    for number in range(3):
        os.utime(root / f"{number}.up", (1_600_000_000, 1_600_000_000))
    git(root, "status")  # as the person's own git does
    assert unchecked_files(root) == set() and unchecked_edits(root) == {}
    assert unchecked_files(root, ["1.up", "plain.txt"]) == {"1.up"}
    (root / "1.up").write_text("edit\n")
    assert unchecked_files(root) == {"1.up"}
    # An index of its own knows nothing about the files yet.
    env = {"GIT_INDEX_FILE": str(tmp_path / "index")}
    ask(root, "read-tree", git(root, "write-tree").strip(), env=env)
    assert unchecked_files(root, env=env) == {"0.up", "1.up", "2.up", "a.up"}


def test_a_new_checkout_holds_no_edit(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    """Git lists a file written in the same second as its index, but nobody edited it."""
    root, tree = tmp_path / "project", tmp_path / "tree"
    _own_filter(root)
    git(root, "config", "filter.capitals.smudge", "tr A-Z a-z")
    (root / "z.up").write_bytes(b"text\n")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "three")
    git(root, "worktree", "add", "-q", str(tree))
    # The second in which git wrote the files decides if it lists them: make it the same.
    index = Path(git(tree, "rev-parse", "--git-path", "index").strip())
    written = (tree / "z.up").stat().st_mtime_ns
    os.utime(index, ns=(written, written))
    assert "z.up" in unchecked_files(tree)
    assert unchecked_edits(tree) == {}
    (tree / "z.up").write_bytes(b"edit\n")  # as long as before, and maybe in the same second
    edits = unchecked_edits(tree)
    assert edits == {"z.up": (5, (tree / "z.up").stat().st_mtime_ns)}
    os.utime(tree / "z.up", ns=(written, written))  # the time alone proves nothing
    if os.name != "nt":  # where the second time is the one of creation
        assert unchecked_edits(tree).keys() == {"z.up"}


def test_a_file_written_meanwhile_is_left_out_as_well(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    root = tmp_path / "project"
    _own_filter(root)
    env = private_index(root, tmp_path)
    assert unchecked_files(root) == {"a.up"} and leave_out(root, {"a.up"}, env) == []
    (root / "new.up").write_text("new\n")
    # Only a new file costs a pathspec, which git compares with every other file.
    paths = leave_out(root, unchecked_files(root), env)
    assert paths == [":/", ":(top,exclude,literal)new.up"]
    (root / "a.up").write_text("written after git was asked\n")
    (root / "plain.txt").write_text("edit\n")
    ask(root, "add", "-A", "--", *paths, env=env)
    tree = ask(root, "write-tree", env=env).strip()
    assert git(root, "show", f"{tree}:a.up") == "TEXT\n"
    assert git(root, "show", f"{tree}:plain.txt") == "edit\n"
    assert "written after" not in git(root, "cat-file", "--batch-all-objects", "--batch")


def test_objects_are_read_as_they_are(
    tmp_path: Path, person_home: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    root = tmp_path / "project"
    _own_filter(root)
    texts = [b"", b"\r\n\0\xff missing\n", b"one\n"]
    for number, text in enumerate(texts):
        (root / f"two words {number}").write_bytes(text)
    git(root, "add", "--all")
    tree = git(root, "write-tree").strip()
    names = [f"{tree}:two words {number}" for number in range(3)]
    assert object_texts(root, [*names, f"{tree}:not there"]) == [*texts, None]
    assert object_texts(root, []) == []
    monkeypatch.setattr(git_safe, "_MOST_BYTES", 5)
    assert object_texts(root, names) == [b"", None, b"one\n"]


def test_names_that_do_not_fit_a_command_line_are_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    names = [f"notes/{number}.up" for number in range(500)]
    assert all_but_args(names[:2])[1:] == [":/", *(f":(top,exclude,literal){n}" for n in names[:2])]
    monkeypatch.setattr(git_safe, "_MOST_CHARACTERS", 10_000)
    with pytest.raises(RepositoryProgramError, match="^500 files .*git status"):
        all_but_args(names)
    assert not_checked(names).endswith("115.up and 480 more")
    assert not_checked([]) == ""


@pytest.mark.parametrize(
    "line", ["add --all", "commit -m x", "stash create", "update-index --add a.up"]
)
def test_files_only_go_into_a_private_index_or_exactly_as_the_repository_wants(
    tmp_path: Path, person_home: Path, line: str  # noqa: F811
) -> None:
    root = tmp_path / "project"
    _own_filter(root)
    with pytest.raises(ValueError, match="private GIT_INDEX_FILE"):
        passive_git(root, line.split())
    with pytest.raises(RepositoryProgramError):
        passive_git(root, line.split(), exact=True)
    passive_git(root, line.split(), env=private_index(root, tmp_path))

    git(root, "rm", "-q", "--cached", "a.up")
    (root / "a.up").unlink()
    passive_git(root, line.split(), exact=True)  # no file uses the filter any more


needs_lfs = pytest.mark.skipif(shutil.which("git-lfs") is None, reason="Git LFS is not installed")


@needs_lfs
@pytest.mark.parametrize("scope", ["--skip-repo", "--local"])
def test_status_with_git_lfs(tmp_path: Path, person_home: Path, scope: str) -> None:  # noqa: F811
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "lfs", "install", scope)
    (root / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n")
    (root / "a.bin").write_bytes(b"\0big" * 1000)
    ask(root, "add", "--all", exact=True)
    ask(root, "commit", "-m", "one", exact=True)
    assert git(root, "show", "HEAD:a.bin").startswith("version https://git-lfs")

    os.utime(root / "a.bin", (1_700_000_000, 1_700_000_000))
    assert ask(root, "status", "--porcelain") == ""
    assert ask(root, "diff", "--numstat", "HEAD") == ""
    (root / "a.bin").write_bytes(b"\0new" * 1000)
    assert ask(root, "status", "--porcelain") == " M a.bin\n"

    # Git LFS starts programs of its own; a repository can name those as well.
    mark = tmp_path / "mark"
    script = tmp_path / "extension.sh"
    script.write_text(f"echo x >> '{mark.as_posix()}'\ncat\n", newline="\n")
    git(root, "config", "lfs.extension.canary.clean", f"sh {script.as_posix()}")
    git(root, "config", "lfs.extension.canary.smudge", "cat")
    git(root, "config", "lfs.extension.canary.priority", "0")
    ask(root, "status", "--porcelain")
    assert not mark.exists()
    git(root, "status", "--porcelain")
    assert mark.exists()


@needs_lfs
@pytest.mark.parametrize("program", ["git-lfs", "git lfs", "/usr/bin/env git-lfs"])
def test_git_lfs_set_up_in_the_repository_in_another_spelling(
    tmp_path: Path, person_home: Path, program: str  # noqa: F811
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "filter.lfs.clean", f"{program} clean %f")
    git(root, "config", "filter.lfs.smudge", f"{program} smudge %f")
    git(root, "config", "filter.lfs.required", "true")
    (root / ".gitattributes").write_text("*.bin filter=lfs -text\n")
    (root / "a.bin").write_bytes(b"\0big" * 1000)
    ask(root, "add", "--all", exact=True)
    assert git(root, "show", ":a.bin").startswith("version https://git-lfs")
    git(root, "commit", "-qm", "one")
    os.utime(root / "a.bin", (1_700_000_000, 1_700_000_000))
    assert ask(root, "status", "--porcelain") == ""
    assert unchecked_files(root) == set()


def test_git_lfs_that_is_not_installed_is_a_filter_like_any_other(
    tmp_path: Path, person_home: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """A repository can name it by its full path."""
    root = tmp_path / "project"
    _filtered(root)
    git(root, "config", "filter.lfs.clean", "/not/on/the/path/git-lfs clean -- %f")
    git(root, "config", "filter.lfs.required", "true")
    (root / ".gitattributes").write_text("*.up filter=lfs\n")
    monkeypatch.setattr(git_safe.shutil, "which", lambda name: None)
    assert ask(root, "status", "--porcelain") == " M .gitattributes\n M a.up\n"
    assert unchecked_files(root) == {"a.up"}


@pytest.mark.skipif(git_version() < (2, 38), reason="an older git knows another merge-tree")
def test_the_usual_way_to_keep_one_side_of_a_merge_still_works(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    root = canary_repository.root
    git(root, "config", "merge.canary.driver", "true")
    argv, env = passive_git(root, ["merge-tree", "--write-tree", "HEAD~1^1", "side"])
    done = run(argv, root, env)
    assert done.returncode == 0
    assert git(root, "show", f"{done.stdout.strip()}:merged.canary") == "main\ntwo\nthree\n"


def test_outside_a_repository_git_gives_the_answer(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    for line in ("status", "add --all", "stash create", "commit -m x"):
        argv, env = passive_git(tmp_path, line.split(), exact=True)
        assert run(argv, tmp_path, env).returncode == 128


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_a_folder_above_a_link_is_the_one_the_system_means(
    canary_repository: CanaryRepository, tmp_path: Path  # noqa: F811
) -> None:
    canary_repository.arm("filter.clean")
    link = tmp_path / "link"
    link.symlink_to(canary_repository.submodule)
    top = ask(link / "..", "rev-parse", "--show-toplevel").strip()
    assert Path(top) == canary_repository.root.resolve()
    canary_repository.reset()
    ask(link / "..", "status")
    assert canary_repository.fired == set()


def test_a_submodule_with_edits_is_still_reported(canary_repository: CanaryRepository) -> None:  # noqa: F811
    assert " M sub\n" in ask(canary_repository.root, "status", "--porcelain")
    git(canary_repository.submodule, "checkout", "-q", ".")
    assert "sub" not in ask(canary_repository.root, "status", "--porcelain")


def test_an_edit_in_a_clone_that_is_no_submodule_takes_one_more_option(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    root = canary_repository.root
    git(root, "config", "--remove-section", "submodule.sub")
    assert "sub" not in ask(root, "status", "--porcelain")
    assert " M sub\n" in ask(root, "status", "--porcelain", "--ignore-submodules=none")


def test_a_submodule_nobody_set_up_is_not_entered(canary_repository: CanaryRepository) -> None:  # noqa: F811
    canary_repository.arm(where="submodule")
    git(canary_repository.root, "config", "--remove-section", "submodule.sub")
    canary_repository.reset()
    assert "sub" not in ask(canary_repository.root, "status", "--porcelain")
    assert canary_repository.fired == set()


def test_a_submodule_in_a_hand_made_index_is_found(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    """Git looks at the kind bits of an entry only, and accepts any others with them."""
    canary_repository.arm("filter.clean", where="submodule")
    index = canary_repository.root / ".git" / "index"
    content = index.read_bytes()[:-20].replace(b"\0\0\xe0\0", b"\0\1\xe1\xa4")
    index.write_bytes(content + hashlib.sha1(content, usedforsecurity=False).digest())
    canary_repository.reset()
    ask(canary_repository.root, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], canary_repository.root)
    assert canary_repository.fired == {"filter.clean"}


def test_a_submodule_of_a_work_tree_elsewhere_is_found(
    canary_repository: CanaryRepository, tmp_path: Path  # noqa: F811
) -> None:
    root = canary_repository.root
    canary_repository.arm("filter.clean", where="submodule")
    pointer = tmp_path / "pointer"
    pointer.mkdir()
    (pointer / ".git").write_text(f"gitdir: {(root / '.git').as_posix()}\n")
    git(root, "config", "core.worktree", root.as_posix())
    canary_repository.reset()
    ask(pointer, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], pointer)
    assert canary_repository.fired == {"filter.clean"}


def test_a_worktree_is_only_removed_after_a_status_of_its_own(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    root, linked = canary_repository.root, canary_repository.linked
    git(root, "config", "extensions.worktreeConfig", "true")
    own = Path(git(linked, "rev-parse", "--absolute-git-dir").strip()) / "config.worktree"
    own.write_text(canary_repository.config("filter.clean"))
    canary_repository.reset()
    with pytest.raises(ValueError, match="needs --force"):
        passive_git(root, ["worktree", "remove", str(linked)])
    ask(linked, "status", "--ignore-submodules=none")
    ask(root, "worktree", "remove", "--force", str(linked))
    assert canary_repository.fired == set()
    assert not linked.exists()


def test_a_private_index_is_used_for_the_outer_repository_only(
    canary_repository: CanaryRepository, tmp_path: Path  # noqa: F811
) -> None:
    root = canary_repository.root
    canary_repository.arm("filter.clean", where="submodule")
    canary_repository.reset()
    env = {"GIT_INDEX_FILE": str(tmp_path / "index")}
    ask(root, "read-tree", "HEAD", env=env)
    ask(root, "add", "--all", env=env)
    tree = ask(root, "write-tree", env=env).strip()
    assert canary_repository.fired == set()
    assert "edited.canary" in git(root, "diff", "--name-only", "HEAD", tree)
    assert git(root, "diff", "--cached", "--name-only") == ""


# --------------------------------------------------------------- cost, limits


def _count(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    original = git_safe.subprocess.run

    def counted(argv: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(argv)
        return original(argv, **options)

    monkeypatch.setattr(git_safe.subprocess, "run", counted)
    return calls


def test_an_ordinary_repository_costs_no_second_process(
    tmp_path: Path, person_home: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    root = tmp_path / "project"
    _filtered(root)
    git(root, "remote", "add", "origin", "https://example.invalid/x.git")
    calls = _count(monkeypatch)
    for line in ("status", "diff HEAD", "log -1", "ls-files", "stash list", "write-tree"):
        passive_git(root, line.split())
    assert calls == []

    git(root, "config", "filter.capitals.clean", "cat")
    calls.clear()
    passive_git(root, ["ls-files"])
    assert calls == []
    passive_git(root, ["status"])
    assert len(calls) == 1


@pytest.fixture
def settled(monkeypatch: pytest.MonkeyPatch) -> None:
    """As if every file had been written a while ago."""
    monkeypatch.setattr(git_safe, "_SETTLED_S", -60.0)


def test_a_repeated_call_costs_no_second_process(
    canary_repository: CanaryRepository, settled: None, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    canary_repository.arm("filter.clean")
    canary_repository.arm("filter.clean", where="submodule")
    root = canary_repository.root
    calls = _count(monkeypatch)
    first = passive_git(root, ["status"])
    assert len(calls) == 4  # the config and the submodules, of the project and the submodule
    calls.clear()
    assert passive_git(root, ["status"]) == first
    passive_git(root, ["diff", "HEAD"])
    assert calls == []

    # A file written just now can change again without a new time stamp.
    monkeypatch.setattr(git_safe, "_SETTLED_S", 60.0)
    for _ in range(2):
        calls.clear()
        passive_git(root, ["status"])
        assert calls


def test_the_config_of_the_person_costs_no_process_and_is_never_out_of_date(
    tmp_path: Path, person_home: Path, settled: None, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    root, main = tmp_path / "project", person_home / ".gitconfig"
    _own_filter(root)
    with main.open("a") as handle:
        handle.write("[include]\n path = later.cfg\n")
    calls = _count(monkeypatch)
    passive_git(root, ["status"])
    calls.clear()
    passive_git(root, ["status"])
    assert calls == []

    text = '[filter "capitals"]\n clean = tr a-z A-Z\n'
    (person_home / ".config" / "git").mkdir(parents=True)
    for later in (person_home / "later.cfg", person_home / ".config" / "git" / "config"):
        assert unchecked_files(root) == {"a.up"}
        later.write_text(text)
        assert unchecked_files(root) == set()
        later.unlink()
    main.unlink()
    assert unchecked_files(root) == {"a.up"}
    main.write_text(text)
    assert unchecked_files(root) == set()


def _same_size_and_time(repository: CanaryRepository) -> None:
    config = repository.root / ".git" / "config"
    before, text = config.stat(), repository.config("filter.clean").encode()
    config.write_bytes(config.read_bytes().replace(b"#" * len(text), text))
    os.utime(config, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert config.stat().st_size == before.st_size


def _another_submodule(repository: CanaryRepository) -> None:
    shutil.copytree(repository.base / "source", repository.root / "more")
    with (repository.root / "more" / ".git" / "config").open("a") as handle:
        handle.write(repository.config("filter.clean"))
    git(repository.root, "add", "more")
    (repository.root / "more" / "edited.canary").write_text("edit\n")


def _shared_index(repository: CanaryRepository) -> None:
    """The part of a split index that git does not write again; it takes that on trust."""
    (shared,) = (repository.root / ".git").glob("sharedindex.*")
    _index_of_the_same_time(repository, shared)


def _index_of_the_same_time(repository: CanaryRepository, index: Path | None = None) -> None:
    (repository.root / "more").unlink()
    shutil.copytree(repository.base / "source", repository.root / "more")
    with (repository.root / "more" / ".git" / "config").open("a") as handle:
        handle.write(repository.config("filter.clean"))
    (repository.root / "more" / "edited.canary").write_text("edit\n")
    index = index or repository.root / ".git" / "index"
    before, content = index.stat(), bytearray(index.read_bytes())
    mode = content.index(b"\0\4more\0") - 36  # user, group, size and object id between them
    assert content[mode : mode + 4] == b"\0\0\x81\xa4"
    content[mode : mode + 4] = b"\0\0\xe0\0"
    index.chmod(0o644)
    index.write_bytes(content)
    os.utime(index, ns=(before.st_atime_ns, before.st_mtime_ns))


def _submodule_back(repository: CanaryRepository) -> None:
    repository.arm("filter.clean", where="submodule")
    (repository.submodule / ".away").rename(repository.submodule / ".git")


def _worktree_config(repository: CanaryRepository) -> None:
    repository.arm("filter.clean", where="worktree")


def _included_file(repository: CanaryRepository) -> None:
    (repository.root / ".git" / "later.cfg").write_text(repository.config("filter.clean"))


@pytest.mark.parametrize(
    "change",
    [
        _same_size_and_time, _another_submodule, _index_of_the_same_time, _shared_index,
        _submodule_back, _worktree_config, _included_file,
    ],
)
def test_what_is_remembered_never_hides_a_change(
    canary_repository: CanaryRepository, settled: None, change: Callable[[CanaryRepository], None]  # noqa: F811
) -> None:
    root = canary_repository.root
    with (root / ".git" / "config").open("a") as handle:
        handle.write("#" * len(canary_repository.config("filter.clean")) + "\n")
        if change is _included_file:
            handle.write("[include]\n path = later.cfg\n")
    if change in (_shared_index, _index_of_the_same_time):
        (root / "more").write_text("a file\n")
        os.utime(root / "more", (1_700_000_000, 1_700_000_000))
        git(root, "add", "more")
    if change is _shared_index:
        git(root, "update-index", "--split-index")
    if change is _submodule_back:
        (canary_repository.submodule / ".git").rename(canary_repository.submodule / ".away")
    ask(root, "status")
    change(canary_repository)
    canary_repository.reset()
    ask(root, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], root)
    assert canary_repository.fired >= {"filter.clean"}


@pytest.mark.parametrize("part", ["objects", "refs", "HEAD"])
@pytest.mark.parametrize("armed", ["project", "inner"])
def test_what_is_remembered_is_about_the_repository_git_chooses(
    canary_repository: CanaryRepository, settled: None, part: str, armed: str  # noqa: F811
) -> None:
    """Git passes over a folder without these parts, and takes the repository around it."""
    root = canary_repository.root
    inner = root / "inner"
    shutil.copytree(canary_repository.base / "source", inner)
    (inner / "edited.canary").write_text("edit\n")
    armed_config = (root if armed == "project" else inner) / ".git" / "config"
    armed_config.write_text(armed_config.read_text() + canary_repository.config("filter.clean"))
    here, away = inner / ".git" / part, inner / ".git" / "away"
    if armed == "inner":
        here.rename(away)
    ask(inner, "status")
    away.rename(here) if armed == "inner" else here.rename(away)
    canary_repository.reset()
    os.utime(inner / "edited.canary", (1_600_000_000, 1_600_000_000))
    ask(inner, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], inner)
    assert canary_repository.fired == {"filter.clean"}


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_what_is_remembered_is_about_the_folder_a_work_tree_link_leads_to(
    canary_repository: CanaryRepository, settled: None  # noqa: F811
) -> None:
    root, submodule = canary_repository.root, canary_repository.submodule
    source, elsewhere = canary_repository.base / "source", canary_repository.base / "elsewhere"
    commit = git(source, "rev-parse", "HEAD").strip()
    git(submodule, "update-index", "--add", "--cacheinfo", f"160000,{commit},deep")
    shutil.copytree(submodule, elsewhere)
    shutil.copytree(source, elsewhere / "deep")
    with (elsewhere / "deep" / ".git" / "config").open("a") as handle:
        handle.write(canary_repository.config("filter.clean"))
    (elsewhere / "deep" / "edited.canary").write_text("edit\n")
    way = root / "way"
    way.symlink_to(submodule)
    git(submodule, "config", "core.worktree", "../../../way")
    ask(root, "status")
    way.unlink()
    way.symlink_to(elsewhere)
    ask(root, "status")
    assert canary_repository.fired == set()
    run(["git", "status"], root)
    assert canary_repository.fired == {"filter.clean"}


NOT_CHECKED = """
push | blame x | -C x status | --git-dir=x status | -c core.fsmonitor=x status | -c | reflog
ls-files -m | ls-files --modif | status -v | diff --ext-diff | diff HEAD --textconv | log -p
diff --output=x | grep -Ox y | log --format=%G? | for-each-ref --format=%(signature)
for-each-ref --sort=signature | commit --amend | commit -m --amend --amend
commit -m x --trailer=y:z | commit -am x | symbolic-ref HEAD refs/heads/x | hash-object x
reflog expire --all | config user.name x | config --edit | remote show x | remote update
remote prune x | remote set-head x -a | worktree add x | worktree remove x | stash pop
log --format=%-G? | log --format=%+GK | log --format=name | reflog show --format=name
hash-object -- x | symbolic-ref -- HEAD refs/heads/x | config -- user.name x | remote -- update
worktree add -- --no-checkout | worktree remove -- --force
-c filter.x.clean=x add | -c filter.x=y.clean= add | -c filter.x.required=true add
""".replace("\n", "|").split("|")


@pytest.mark.parametrize("line", [line.strip() for line in NOT_CHECKED])
def test_what_was_not_checked_is_refused(tmp_path: Path, line: str) -> None:
    with pytest.raises(ValueError, match="not checked|needs --"):
        passive_git(tmp_path, line.split(), env={"GIT_INDEX_FILE": "x"})


def test_a_format_that_asks_for_a_signature_after_a_space_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not checked"):
        passive_git(tmp_path, ["log", "--format=% G?"])


def test_a_path_or_a_text_may_look_like_an_option(tmp_path: Path, person_home: Path) -> None:  # noqa: F811
    for args in (["diff", "--", "--ext-diff"], ["grep", "-e", "-O"], ["log", "-1", "-"]):
        assert passive_git(tmp_path, args)[0][-len(args) + 1 :] == args[1:]


@pytest.mark.parametrize("name", ["GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "PWD"])
def test_the_caller_cannot_point_git_at_another_repository(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match=name):
        passive_git(tmp_path, ["status"], env={name: str(tmp_path)})


@pytest.mark.skipif(os.name != "nt", reason="the null device is no name of a file elsewhere")
def test_a_folder_with_the_name_of_the_null_device_holds_no_hooks(
    tmp_path: Path, person_home: Path  # noqa: F811
) -> None:
    git(tmp_path, "init", "-q")
    hooks = Path(f"\\\\?\\{tmp_path}\\{os.devnull}")  # the only spelling Windows takes for it
    hooks.mkdir()
    try:
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n", newline="\n")
        commit = ("commit", "-qm", "one", "--allow-empty")
        if not run(["git", "-c", f"core.hooksPath={os.devnull}", *commit], tmp_path).returncode:
            pytest.skip("git finds no hook in a folder of that name here")
        run([*safe_git_prefix(), *commit], tmp_path)
        assert git(tmp_path, "log", "--format=%s") == "one\n"
    finally:
        shutil.rmtree(hooks)  # nothing else on Windows can


def test_text_that_is_not_utf8_never_stops_the_answer_or_a_check(
    tmp_path: Path, person_home: Path  # noqa: F811
) -> None:
    root = tmp_path / "project"
    _own_filter(root)
    with (root / ".git" / "config").open("ab") as handle:
        handle.write(b"[user]\n name = J\xf6rg\n")
    assert ask(root, "status", "--porcelain") == " M a.up\n"
    assert unchecked_files(root) == {"a.up"}

    mark = tmp_path / "mark"
    section = f'[filter "\u00f6"]\n clean = "echo x >> \'{mark.as_posix()}\'; cat"\n'
    with (root / ".git" / "config").open("ab") as handle:
        handle.write(section.encode("latin-1"))
    (root / ".gitattributes").write_bytes(b"*.txt filter=\xf6\n")
    os.utime(root / "plain.txt", (1_600_000_000, 1_600_000_000))
    try:
        ask(root, "status")
    except RepositoryProgramError:
        assert os.name == "nt"  # no command line there can hold that name
    assert not mark.exists()
    git(root, "status")
    assert mark.exists()


def test_a_filter_git_cannot_be_told_to_skip_is_an_error(
    tmp_path: Path, person_home: Path  # noqa: F811
) -> None:
    git(tmp_path, "init", "-q")
    with (tmp_path / ".git" / "config").open("a") as handle:
        handle.write('[filter "a=b"]\n clean = tr a-z A-Z\n')
    with pytest.raises(RepositoryProgramError):
        passive_git(tmp_path, ["status"])


def test_a_git_too_old_for_the_question_says_so(
    tmp_path: Path, person_home: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    root = tmp_path / "project"
    _filtered(root)
    git(root, "config", "filter.capitals.clean", "cat")
    original = git_safe.subprocess.run

    def old(argv: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        scope = "--show-scope"
        return original([f"{word}-unknown" if word == scope else word for word in argv], **options)

    monkeypatch.setattr(git_safe.subprocess, "run", old)
    with pytest.raises(RepositoryProgramError, match="Git 2.26 or newer"):
        passive_git(root, ["status"])
    passive_git(root, ["log", "-1"])


# ------------------------------------------------- what the person asks for


def test_an_action_of_the_person_runs_what_the_repository_sets_up(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    root = canary_repository.root
    canary_repository.arm("filter.clean", "core.hooksPath")
    assert person_git_prefix(hooks=True) == ["git"]
    assert person_git_prefix(hooks=False) == safe_git_prefix(allow_network=True)

    canary_repository.reset()
    run([*person_git_prefix(hooks=False), "commit", "-qam", "one"], root)
    assert canary_repository.fired == {"filter.clean"}
    (root / "edited.canary").write_text("again\n")
    run([*person_git_prefix(hooks=True), "commit", "-qam", "two"], root)
    assert canary_repository.fired == {"filter.clean", "core.hooksPath"}
    assert git(root, "log", "-2", "--format=%s") == "two\none\n"
