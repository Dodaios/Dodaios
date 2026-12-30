"""What a git call site has to keep when a folder brings its own filter.

A call site that is moved to ``passive_git`` the wrong way breaks these: an edit, a name
or a warning goes missing.
"""

# ruff: noqa: F811 - pytest hands the imported fixtures over by name
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import threading
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    CanaryRepository,
    canary_repository,
    filtered,
    git,
    git_version,
    person_home,
)
from tests.unit.core.test_git_call_sites import (
    _capture_mission_diff,
    _run_shell,
)
from tests.unit.core.test_git_undo_with_filters import QUOTED, notebooks  # noqa: F401 - fixture


@pytest.mark.parametrize("folder", [".", "docs"])
def test_the_text_for_a_model_leaves_out_what_a_filter_keeps_back(
    filtered: Path, folder: str
) -> None:
    """The names git prints count from the top of the repository, also in a subfolder."""
    (filtered / "docs" / "note.txt").write_text("edit\n")
    collect = import_module("dodaios.agentic_ide.git_ai_copy").collect_commit_context
    text, _files = collect(filtered / folder)
    assert "+edit" in text
    assert "secret" not in text


def test_a_mission_worktree_can_be_committed_in(filtered: Path, tmp_path: Path) -> None:
    """Filled without the filter, it would hold the other form, and a commit filters that again."""
    manager = import_module("dodaios.missions.isolation.worktree").WorktreeManager
    tree = manager(repo_root=filtered, outputs_root=tmp_path / "out").create(
        mission_slug="m", task_id="t"
    )
    assert (tree / "docs" / "a.key").read_text() == "made-up secret\n"
    (tree / "docs" / "note.txt").write_text("edit\n")
    git(tree, "commit", "-qam", "two")
    assert git(tree, "show", "--name-only", "--format=", "HEAD") == "docs/note.txt\n"


def test_a_mission_diff_leaves_the_agents_own_index_alone(filtered: Path) -> None:
    """Staged without the filter, the untouched secret would be in the agent's next commit."""
    (filtered / "docs" / "note.txt").write_text("edit\n")
    (filtered / "docs" / "new.txt").write_text("new\n")
    diff = _capture_mission_diff(filtered)
    assert "+edit" in diff and "+new" in diff
    assert "secret" not in diff
    assert git(filtered, "ls-files", "--others") == "docs/new.txt\n"
    git(filtered, "commit", "-qam", "two")
    assert git(filtered, "show", "HEAD:docs/a.key") == "kept made-up secret\n"


def test_a_mission_names_and_keeps_an_edit_no_diff_can_show(
    filtered: Path, tmp_path: Path
) -> None:
    """The critic judges by the diff, and what is not in the archive goes with the worktree."""
    archive = import_module("dodaios.missions.controller.orchestrator_parts.archive")._ArchiveMixin
    empty = import_module("dodaios.missions.controller.orchestrator")._real_diff_is_empty
    manager = import_module("dodaios.missions.isolation.worktree").WorktreeManager(
        repo_root=filtered, outputs_root=tmp_path / "out"
    )
    tree = manager.create(mission_slug="m", task_id="t")
    assert _capture_mission_diff(tree) == ""  # git may list a.key here, but nobody wrote it
    (tree / "docs" / "a.key").write_text("another secret\n")
    (tree / "docs" / "new.key").write_text("new secret\n")
    diff = _capture_mission_diff(tree)
    assert re.findall("b/(.*)\n# not-shown-in-diff", diff) == ["docs/a.key", "docs/new.key"]
    assert "secret" not in diff and not empty(diff)
    done = archive._archive_task_artifacts(
        object(), worktree=tree, mission_dir=tmp_path / "mission", task_id="t"
    )
    manager.remove(tree, force=True)
    saved = {file.name: file.read_text() for file in (done / "files").rglob("*.key")}
    assert saved == {"a.key": "another secret\n", "new.key": "new secret\n"}
    names = (done / "diff.patch").read_text()
    assert names == diff

    # A mission that goes on gets them back, also next to a patch that applies.
    (filtered / "docs" / "note.txt").write_bytes(b"edit\n")
    for patch in ("", git(filtered, "diff", "docs/note.txt") + names):
        (done / "current.patch").write_bytes(patch.encode())
        tree = manager.create(mission_slug="m", task_id="t")
        assert archive._restore_task_workspace(object(), tree, done)
        assert (tree / "docs" / "a.key").read_text() == "another secret\n"
        assert (tree / "docs" / "new.key").read_text() == "new secret\n"
        assert (tree / "docs" / "note.txt").read_text() == ("edit\n" if patch else "one\n")


@pytest.mark.parametrize(
    "needs_repo",
    [
        True,
        pytest.param(
            False,
            marks=pytest.mark.skipif(git_version() < (2, 28), reason="needs `git init -b`"),
        ),
    ],
)
def test_an_edit_behind_a_filter_is_no_way_around_the_checks_of_a_mission(
    filtered: Path, tmp_path: Path, needs_repo: bool
) -> None:
    """A worker can set such a filter up itself."""
    evidence = import_module("dodaios.missions.stream_evidence")
    guard = import_module("dodaios.missions.safety.path_guard").filter_diff_paths
    summary = import_module("dodaios.missions.diff_summary").summarize_unified_diff
    manager = import_module("dodaios.missions.isolation.worktree").WorktreeManager(
        repo_root=filtered, outputs_root=tmp_path / "out"
    )
    tree = manager.create(mission_slug="m", task_id="t", needs_repo=needs_repo)
    git(tree, "config", "filter.x.clean", "sed 's/^/x /'")
    attributes = tree / git(tree, "rev-parse", "--git-path", "info/attributes").strip()
    attributes.write_text("*.env filter=x\n*.py filter=x\n")
    (tree / ".env").write_text("KEY=made-up\n")
    diff = _capture_mission_diff(tree)
    assert guard(diff) == [".env"] and "made-up" not in diff
    assert evidence.diff_has_action_evidence(diff)
    assert [file["path"] for file in summary(diff)["files"]] == [".env"]
    for key in ("color.ui", "color.diff"):  # as the person may have it
        git(tree, "config", "--global", key, "always")
    assert _capture_mission_diff(tree) == diff
    if os.name != "nt":  # no such name there
        odd = tree / 'a "quoted"\nname.env'
        odd.write_text("KEY=made-up\n")
        assert odd.name in guard(_capture_mission_diff(tree), extra_globs=("*.env",))
        odd.unlink()

    # A document next to code is no answer in prose.
    (tree / ".env").unlink()
    (tree / "report.txt").write_text("A long sentence about it. " * 20)
    ask = "Research the news about it."
    assert evidence.informational_file_answer(_capture_mission_diff(tree), prompt=ask)
    (tree / "tool.py").write_text("print()\n")
    assert not evidence.informational_file_answer(_capture_mission_diff(tree), prompt=ask)


def test_an_edit_no_diff_can_show_is_not_fetched_through_a_link(
    filtered: Path, tmp_path: Path
) -> None:
    archive = import_module("dodaios.missions.controller.orchestrator_parts.archive")._ArchiveMixin
    (filtered / "docs").rename(tmp_path / "outside")
    (tmp_path / "outside" / "a.key").write_text("the person's own\n")
    try:
        (filtered / "docs").symlink_to(tmp_path / "outside")
    except OSError:
        pytest.skip("this system makes no links")
    done = archive._archive_task_artifacts(
        object(), worktree=filtered, mission_dir=tmp_path / "mission", task_id="t"
    )
    assert not list((done / "files").rglob("*.key"))


def test_a_worktree_stays_when_nothing_else_has_the_work(filtered: Path, tmp_path: Path) -> None:
    run = import_module("dodaios.missions.controller.orchestrator_parts.mission_run")
    manager = import_module("dodaios.missions.isolation.worktree").WorktreeManager(
        repo_root=filtered, outputs_root=tmp_path / "out"
    )
    tree = manager.create(mission_slug="m", task_id="t")
    for saved in (None, tmp_path):
        host = SimpleNamespace(
            _archive_task_artifacts=lambda saved=saved, **_: saved,
            _worktree_lock=threading.Lock(),
            _worktrees=manager,
        )
        run._MissionRunMixin._finish_task_workspace(
            host, worktree=tree, mission_dir=tmp_path, task_id="t"
        )
        assert tree.exists() == (saved is None)

    # What stands behind a link is not the work of the task, and stays where it is.
    try:
        tree.symlink_to(filtered)
    except OSError:
        pytest.skip("this system makes no links")
    host._archive_task_artifacts = lambda **_: None
    run._MissionRunMixin._finish_task_workspace(
        host, worktree=tree, mission_dir=tmp_path, task_id="t"
    )
    assert not os.path.lexists(tree) and (filtered / "docs" / "note.txt").is_file()


def test_a_nested_repository_without_a_commit_does_not_empty_a_diff(filtered: Path) -> None:
    (filtered / "docs" / "note.txt").write_text("edit\n")
    (filtered / "demo").mkdir()
    git(filtered / "demo", "init", "-q")
    (filtered / "demo" / "x").write_text("x\n")
    (filtered / " first.txt").write_text("new\n")
    if os.name != "nt":  # no such name there
        (filtered / 'a "quoted".txt').write_text("new\n")
    diff = _capture_mission_diff(filtered)
    assert "+edit" in diff
    assert re.findall("^# - (.*)", diff, re.M) == ["demo/"]  # the others are in the diff
    git(filtered / "demo", "add", "--all")
    git(filtered / "demo", "commit", "-qm", "one")
    diff = _capture_mission_diff(filtered)
    assert "Subproject commit" in diff and "# - " not in diff


def test_a_team_snapshot_names_an_edit_and_holds_no_text_a_filter_keeps_back(
    filtered: Path,
) -> None:
    workspace = import_module("dodaios.agent_chat.team.workspace").GitWorkspace()
    folder = str(filtered / "docs")
    secret, note = filtered / "docs" / "a.key", filtered / "docs" / "note.txt"
    git(filtered, "status")
    head = git(filtered, "rev-parse", "HEAD^{tree}").strip()
    assert workspace.snapshot(folder) == head
    note.write_text("edit\n")
    before = workspace.snapshot(folder)
    assert workspace.change(folder, head, before).files == ("docs/note.txt",)

    # A phase that must not change files, or a run that says it changed none.
    secret.write_bytes(b"another secret\n")
    after = workspace.snapshot(folder)
    change = workspace.change(folder, before, after)
    assert change.files == ("docs/a.key",)
    assert "+Not shown: a content filter" in change.patch and "15 bytes" in change.patch
    assert " kept made-up secret\n" in change.patch and "1 file changed, 2 insert" in change.stat
    assert workspace.snapshot(folder) == after
    secret.write_text("one more secret\n")
    assert workspace.change(folder, after, workspace.snapshot(folder)).files == ("docs/a.key",)
    objects = git(filtered, "cat-file", "--batch-all-objects", "--batch")
    assert "another secret" not in objects and "\nmade-up secret" not in objects
    # Nobody wrote it since: neither a look with the filter nor a commit is a change.
    noted = workspace.snapshot(folder)
    note.write_text("edit again\n")
    git(filtered, "commit", "-qam", "two")
    clean = workspace.snapshot(folder)
    assert clean == git(filtered, "rev-parse", "HEAD^{tree}").strip()
    change = workspace.change(folder, noted, clean)
    assert change.files == ("docs/note.txt",) and "a.key" not in change.patch + change.stat
    secret.write_text("the last secret\n")
    git(filtered, "commit", "-qam", "three")
    change = workspace.change(folder, noted, workspace.snapshot(folder))
    assert change.files == ("docs/a.key", "docs/note.txt")


def test_a_team_reads_an_edit_behind_a_filter_and_no_deletion(filtered: Path) -> None:
    """A diff that removed every line of the file would also push the others out of the text."""
    workspace = import_module("dodaios.agent_chat.team.workspace").GitWorkspace()
    secret = filtered / "docs" / "a.key"
    secret.write_text("".join(f"line {number}\n" for number in range(2000)) + "no end")
    secret.chmod(0o755)
    git(filtered, "commit", "-qam", "long")
    before = workspace.snapshot(str(filtered))
    with secret.open("a") as handle:
        handle.write("\none more\n")
    (filtered / "docs" / "note.txt").write_text("edit\n")
    (filtered / "docs" / "new.key").write_text("new\n")
    change = workspace.change(str(filtered), before, workspace.snapshot(str(filtered)))
    assert change.files == ("docs/a.key", "docs/new.key", "docs/note.txt")
    assert len(change.patch) < 2000 and "+edit" in change.patch and "mode" not in change.stat
    assert change.patch.count("+Not shown") == 2 and "old mode" not in change.patch
    assert "one more" not in change.patch


def test_a_conflict_behind_a_filter_stops_no_snapshot(filtered: Path) -> None:
    git(filtered, "checkout", "-qb", "side")
    for branch in ("side", "main"):
        git(filtered, "checkout", "-q", branch)
        (filtered / "docs" / "a.key").write_text(f"{branch} secret\n")
        git(filtered, "commit", "-qam", branch)
    git(filtered, "merge", "side", check=False)
    assert git(filtered, "status", "--porcelain") == "UU docs/a.key\n"
    (filtered / "docs" / "note.txt").write_text("edit\n")
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    assert git(filtered, "show", f"{made.ref}:docs/a.key") == "kept main secret\n"
    assert turns.restore_checkpoint(filtered, made.ref).not_restored == ["docs/a.key"]
    commit, _tree, left = import_module("dodaios.agentic_ide.remote").snapshot_commit(filtered, "m")
    assert git(filtered, "show", f"{commit}:docs/note.txt") == "edit\n"
    assert left == ["docs/a.key"]
    diff = _capture_mission_diff(filtered)
    assert "+edit" in diff and "b/docs/a.key\n# not-shown-in-diff" in diff
    objects = git(filtered, "cat-file", "--batch-all-objects", "--batch")
    assert "\nkept main secret\n" in objects and "\nmain secret\n" not in objects
    workspace = import_module("dodaios.agent_chat.team.workspace").GitWorkspace()
    change = workspace.change(str(filtered), "HEAD", workspace.snapshot(str(filtered / "docs")))
    assert change.files == ("docs/a.key", "docs/note.txt")


def test_a_server_copy_holds_no_text_of_a_file_the_person_told_git_to_ignore(
    filtered: Path,
) -> None:
    """The copy looks at a file marked "assume unchanged", which git's own list leaves out."""
    git(filtered, "status")
    git(filtered, "update-index", "--assume-unchanged", "docs/a.key")
    (filtered / "docs" / "a.key").write_text("another secret\n")
    commit, _tree, left = import_module("dodaios.agentic_ide.remote").snapshot_commit(filtered, "m")
    assert git(filtered, "show", f"{commit}:docs/a.key") == "kept made-up secret\n"
    assert left == ["docs/a.key"]


@pytest.mark.skipif(git_version() < (2, 31), reason="the gates read a folder by --path-format")
def test_a_run_that_only_wrote_behind_a_filter_did_not_leave_nothing(filtered: Path) -> None:
    gates = import_module("dodaios.orchestrator.verification.gates")
    base = git(filtered, "rev-parse", "HEAD").strip()
    git(filtered, "status")
    tree = filtered.parent / "tree"
    git(filtered, "worktree", "add", "-qb", "work", str(tree))
    run = {"workdir": str(tree), "base_sha": base, "isolated": True}
    result = gates.check_run(run)
    assert (result.files, result.committed) == ([], True)
    (tree / "docs" / "a.key").write_text("another secret\n")
    result = gates.check_run(run)
    assert (result.files, result.committed) == (["docs/a.key"], False)


def test_the_lists_a_person_sees_name_what_was_not_checked(filtered: Path) -> None:
    changes = import_module("dodaios.agentic_ide.git_changes")
    local = import_module("dodaios.agentic_ide.git_local")
    (filtered / "docs" / "note.txt").write_text("edit\n")
    for folder, prefix in ((filtered, "docs/"), (filtered / "docs", "")):
        listed = changes.workspace_changes(folder).files
        rows = {row.path: (row.status, row.added) for row in listed}
        assert rows == {f"{prefix}a.key": ("unchecked", None), f"{prefix}note.txt": ("modified", 1)}
        diff = changes.file_diff(folder, f"{prefix}a.key")
        assert (diff.status, diff.hunks) == ("unchecked", [])
    assert local.read(filtered, fresh=True).checkout.unstaged == 1


def test_a_file_as_git_wrote_it_is_no_change(filtered: Path, tmp_path: Path) -> None:
    """A filter that also works on checkout leaves a new worktree full of such files."""
    changes = import_module("dodaios.agentic_ide.git_changes")
    ops = import_module("dodaios.agentic_ide.git_ops")
    scm = import_module("dodaios.agentic_ide.scm")
    copy = import_module("dodaios.agentic_ide.git_ai_copy").collect_commit_context
    (filtered / "docs" / "b.key").write_text("made-up secret\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    tree = tmp_path / "tree"
    git(filtered, "worktree", "add", "-qb", "work", str(tree))
    index = git(tree, "rev-parse", "--git-path", "index").strip()
    for name in ("a.key", "b.key"):  # the same second, in which git cannot tell
        written = (tree / "docs" / name).stat().st_mtime_ns
        os.utime(index, ns=(written, written))
    assert ops.unchecked(tree) == {"docs/a.key", "docs/b.key"}

    def listed() -> list[list[str]]:
        info = ops.inspect(tree)
        assert ops.brief(tree)["not_checked"] == info.unchecked
        assert ops.brief(tree)["changed_files"] == 0
        assert info.dirty == bool(info.changes)
        return [
            [file.path for file in changes.workspace_changes(tree).files],
            [file.path for file in scm.read_status(tree).changes],
            [file.path for file in info.changes],
            re.findall(r"docs/\w\.key", copy(tree)[0]),
            re.findall(r"docs/\w\.key", _run_shell(tree, "git diff")["stderr"]),
        ]

    assert listed() == [[]] * 5
    assert changes.file_diff(tree, "docs/a.key").status == "unchanged"
    (tree / "docs" / "a.key").write_text("another secret\n")
    assert listed() == [["docs/a.key"]] * 5
    assert changes.file_diff(tree, "docs/a.key").status == "unchecked"


def _same_second(root: Path) -> None:
    """As when one command writes ``a.key`` and stages it: git's own look cannot tell."""
    written = (root / "docs" / "a.key").stat().st_mtime_ns
    os.utime(root / ".git" / "index", ns=(written, written))
    git_safe = import_module("dodaios.core.git_safe")
    assert git_safe.unchecked_files(root) == {"docs/a.key"}
    assert git_safe.unchecked_edits(root) == {}


def test_a_staged_or_committed_change_never_goes_missing_without_a_word(filtered: Path) -> None:
    verify = import_module("dodaios.core.delegate_verify")
    read = import_module("dodaios.plugins.tool.verify_delegate").read_git
    handoff = import_module("dodaios.agent_chat.handoff_workspace")
    git(filtered, "remote", "add", "origin", "https://github.com/example/project.git")
    git(filtered, "update-ref", "refs/remotes/origin/main", "HEAD")

    def noted(command: str) -> bool:
        return "docs/a.key" in _run_shell(filtered, command)["stderr"]

    (filtered / "docs" / "a.key").write_text("another secret\n")
    git(filtered, "add", "--all")
    _same_second(filtered)
    assert noted("git diff --cached") and noted("git diff HEAD")
    assert not noted("git diff") and not noted("git diff --stat")  # nothing is missing there
    assert handoff.collect(str(filtered), delta=True).omitted == ["docs/a.key"]
    done = verify.verify_record(verify.DelegateRecord("job", "coding", str(filtered)), git_out=read)
    assert (done.checks[0].ok, done.checks[0].detail) == (True, "1 staged file(s)")
    (filtered / "docs" / "note.txt").unlink()
    done = verify.verify_record(verify.DelegateRecord("job", "coding", str(filtered)), git_out=read)
    both = "1 file changed, 1 deletion(-); 1 staged file(s)"
    assert done.checks[0].detail.strip() == both

    git(filtered, "commit", "-qm", "two")
    _same_second(filtered)
    assert noted("git diff HEAD~1 HEAD") and noted("git diff HEAD~1")
    assert handoff.collect(str(filtered), delta=True).omitted == ["docs/a.key"]


def test_the_changes_of_a_session_show_what_it_staged_or_committed(filtered: Path) -> None:
    pane = import_module("dodaios.agentic_ide.pane_changes")
    base = git(filtered, "rev-parse", "HEAD").strip()

    def shown() -> list[tuple[Any, ...]]:
        answers = []
        for folder, name in ((filtered, "docs/a.key"), (filtered / "docs", "a.key")):
            found = pane.pane_changes(folder, {name}, base)
            single = pane.pane_file_diff(folder, name, base)
            assert found.diffs.get(name, single) == single
            lines = [line.text for hunk in single.hunks for line in hunk.lines]
            row = [(file.status, file.added, file.removed) for file in found.files]
            answers.append((row, single.status, lines, found.pending == {name}))
        assert answers[0] == answers[1]
        return answers[0]

    os.utime(filtered / "docs" / "a.key")
    git(filtered, "add", "--all")
    _same_second(filtered)
    assert shown() == ([], "unchanged", [], False)
    (filtered / "docs" / "a.key").write_text("another secret\n")
    git(filtered, "add", "--all")
    _same_second(filtered)
    change = ([("modified", 1, 1)], "modified", ["kept made-up secret", "kept another secret"])
    assert shown() == (*change, True)
    git(filtered, "commit", "-qm", "two")
    _same_second(filtered)
    assert shown() == (*change, False)
    (filtered / "docs" / "a.key").write_text("a third secret\n")
    assert shown() == ([("unchecked", None, None)], "unchecked", [], True)


def test_a_coding_plan_takes_an_untouched_file_behind_a_filter_but_no_edit(
    filtered: Path,
) -> None:
    plans = import_module("dodaios.agentic_ide.plan_checkouts")
    head = git(filtered, "rev-parse", "HEAD").strip()
    made = plans.checkout(filtered, "one", head, [])
    assert plans._head(made) == head
    folder = Path(made.folder)
    (folder / "docs" / "a.key").write_text("another secret\n")
    with pytest.raises(ValueError, match="edits may remain .* docs/a.key.* `git .* terminal"):
        plans._head(made)
    git(folder, "commit", "-qam", "two")
    assert plans._head(made) != head
    # Written again as it was: whoever looks with the filter settles it, as the text says.
    os.utime(folder / "docs" / "a.key", (1_600_000_000, 1_600_000_000))
    with pytest.raises(ValueError, match="edits may remain"):
        plans._head(made)
    git(folder, "status")
    assert plans._head(made)
    (folder / "docs" / "note.txt").write_text("edit\n")
    with pytest.raises(ValueError, match="Uncommitted files"):
        plans._head(made)


def test_a_handoff_leaves_a_file_behind_a_filter_here_and_says_so(filtered: Path) -> None:
    handoff = import_module("dodaios.agent_chat.handoff_workspace")
    git(filtered, "remote", "add", "origin", "https://github.com/example/project.git")
    git(filtered, "update-ref", "refs/remotes/origin/main", "HEAD")
    (filtered / "docs" / "note.txt").write_text("edit\n")
    work = handoff.collect(str(filtered), delta=True)
    assert "+edit" in work.patch and "made-up" not in work.patch
    assert work.omitted == ["docs/a.key"]
    assert work.changes == " M docs/note.txt\n"


def test_a_copy_has_the_staged_version_of_a_file_behind_a_filter(filtered: Path) -> None:
    """In the form Git stores, next to the file as it is now."""
    collect = import_module("dodaios.agent_chat.handoff_workspace").collect
    (filtered / ".gitattributes").write_text("docs/*.up filter=own\n")
    book = filtered / "docs" / "a.up"
    book.write_bytes(b"a staged one\n")
    git(filtered, "add", "--all")
    os.utime(book, (1_600_000_000, 1_600_000_000))
    git(filtered, "status")
    assert collect(str(filtered), delta=False).staged == ""
    book.write_bytes(b"the last one\n")
    work = collect(str(filtered), delta=False)
    assert "\n-the last one\n+kept a staged one\n" in work.staged
    assert work.files["docs/a.up"][0] == b"the last one\n"


def test_a_handoff_reads_names_as_they_are(filtered: Path) -> None:
    handoff = import_module("dodaios.agent_chat.handoff_workspace")
    git(filtered, "remote", "add", "origin", "https://github.com/example/project.git")
    spaced = filtered / "docs" / "two words.up"
    (filtered / ".gitattributes").write_text("docs/*.up filter=own\n")
    spaced.write_text("made-up\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    git(filtered, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(filtered, "mv", "docs/note.txt", "docs/new note.txt")
    spaced.write_bytes(b"edited here\n")
    rename = "R  docs/note.txt -> docs/new note.txt\n"
    work = handoff.collect(str(filtered), delta=True)
    assert (work.omitted, work.changes) == (["docs/two words.up"], rename)
    # An upload has the file as it is on disk, so its list says that it is edited.
    work = handoff.collect(str(filtered), delta=False)
    assert work.files["docs/two words.up"][0] == b"edited here\n"
    assert work.changes == f"{rename} M docs/two words.up\n"


def test_a_worktree_goes_only_when_nothing_in_it_would_be_lost(
    filtered: Path, tmp_path: Path
) -> None:
    manager = import_module("dodaios.missions.isolation.worktree").WorktreeManager(
        repo_root=filtered, outputs_root=tmp_path / "out"
    )
    tree = manager.create(mission_slug="m", task_id="t")
    (tree / "docs" / "new.txt").write_text("new\n")
    with pytest.raises(subprocess.CalledProcessError):
        manager.remove(tree)
    assert (tree / "docs" / "new.txt").is_file()
    manager.remove(tree, force=True)
    assert not tree.exists()


def test_a_job_that_changed_nothing_is_not_credited_with_a_filtered_file(filtered: Path) -> None:
    verify = import_module("dodaios.core.delegate_verify")
    read = import_module("dodaios.plugins.tool.verify_delegate").read_git
    record = verify.DelegateRecord("job", "coding", cwd=str(filtered), test_command="t")
    record.test_result = "passed"
    done = verify.verify_record(record, git_out=read)
    assert (done.verdict, done.checks[0].ok) == ("unverified", None)
    (filtered / "docs" / "note.txt").write_text("edit\n")
    assert verify.verify_record(record, git_out=read).verdict == "verified"


def test_what_the_person_asks_for_keeps_the_programs_of_the_repository(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    canary_repository.arm("core.hooksPath", "filter.clean")
    canary_repository.reset()
    scm = import_module("dodaios.agentic_ide.scm")
    scm.commit(canary_repository.root, "message", all_changes=True)
    assert canary_repository.fired == {"core.hooksPath", "filter.clean"}
    canary_repository.reset()
    (canary_repository.root / "edited.canary").write_text("again\n")
    # This one never ran the hooks.
    import_module("dodaios.agentic_ide.git_ops").commit_all(canary_repository.root, "message")
    assert canary_repository.fired == {"filter.clean"}


def test_a_file_behind_a_skipped_filter_is_named_as_not_checked(filtered: Path) -> None:
    ops = import_module("dodaios.agentic_ide.git_ops")
    status = import_module("dodaios.agentic_ide.scm").read_status(filtered)
    assert [(file.path, file.status) for file in status.changes] == [("docs/a.key", "unchecked")]
    info = ops.inspect(filtered)
    assert (info.unstaged, info.unchecked, info.insertions, info.deletions) == (0, 1, 0, 0)
    assert info.dirty  # it may hold an edit the person wants to commit
    assert [(change.index, change.worktree) for change in info.changes] == [(".", "!")]
    assert ops.brief(filtered)["changed_files"] == 0
    shown = import_module("dodaios.agent_chat.thread_commands")._git_diff_summary(str(filtered))
    assert "Not checked, behind" in shown and "docs/a.key. Git may" in shown and "|" not in shown
    assert ops.brief(filtered)["not_checked"] == 1
    state = import_module("dodaios.agentic_ide.control_plane_mcp")._git_summary(filtered)
    assert (state["unstaged"], state["not_checked"], state["dirty"]) == (0, 1, True)
    text, files = import_module("dodaios.agentic_ide.git_ai_copy").collect_commit_context(filtered)
    assert "docs/a.key" in text and files == ["docs/a.key"]
    for command in ("git status --short", "git diff"):
        assert "Not checked, behind" in _run_shell(filtered, command)["stderr"]
    assert _run_shell(filtered, "git diff")["stdout"] == ""


def test_more_names_than_a_command_line_takes_are_an_answer_and_no_crash(
    filtered: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All files look changed in a copied folder, until git has looked at them once."""
    for number in range(20):
        (filtered / "docs" / f"{number}.key").write_text("made-up\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    for file in (filtered / "docs").glob("*.key"):
        os.utime(file, (1_500_000_000, 1_500_000_000))
    monkeypatch.setattr("dodaios.core.git_safe._MOST_CHARACTERS", 500)
    verify = import_module("dodaios.core.delegate_verify")
    read = import_module("dodaios.plugins.tool.verify_delegate").read_git
    record = verify.DelegateRecord("job", "coding", cwd=str(filtered), test_command="t")
    copy = import_module("dodaios.agentic_ide.git_ai_copy")
    summary = import_module("dodaios.agent_chat.thread_commands")._git_diff_summary
    (filtered / "docs" / "note.txt").write_text("edit\n")
    git(filtered, "status")
    assert "note.txt | 2" in summary(str(filtered))
    assert "+edit" in copy.collect_commit_context(filtered)[0]

    for file in (filtered / "docs").glob("*.key"):
        os.utime(file, (1_600_000_000, 1_600_000_000))
    too_many = "21 files behind a filter only this repository defines look changed"
    assert too_many in summary(str(filtered))
    check = verify.verify_record(record, git_out=read).checks[0]
    assert check.ok is None and too_many in check.detail
    with pytest.raises(copy.GitError, match=too_many):
        copy.collect_commit_context(filtered)
    tool = import_module("dodaios.plugins.tool.run_shell").RunShellTool()
    done = asyncio.run(tool.execute({"command": "git diff", "cwd": str(filtered)}, None))
    assert not done.success and too_many in done.error
    # A snapshot takes any number.
    workspace = import_module("dodaios.agent_chat.team.workspace").GitWorkspace()
    head = git(filtered, "rev-parse", "HEAD").strip()
    assert len(workspace.change(str(filtered), head, workspace.snapshot(str(filtered))).files) == 22


def test_an_untouched_file_behind_a_filter_does_not_stop_a_merge(
    filtered: Path, tmp_path: Path
) -> None:
    ops = import_module("dodaios.agentic_ide.git_ops")
    tree = tmp_path / "tree"
    git(filtered, "worktree", "add", "-qb", "work", str(tree))
    (tree / "docs" / "note.txt").write_text("edit\n")
    git(tree, "commit", "-qam", "two")
    os.utime(tree / "docs" / "a.key", (1_600_000_000, 1_600_000_000))
    ops.merge_back(tree)
    assert (filtered / "docs" / "note.txt").read_text() == "edit\n"
    # Nobody can tell whether that file holds an edit, so the worktree is not just removed.
    os.utime(tree / "docs" / "a.key", (1_600_000_001, 1_600_000_001))
    with pytest.raises(ops.GitError, match="1 uncommitted change"):
        ops.remove_worktree(filtered, tree)
    assert (tree / "docs" / "a.key").is_file()


def test_a_new_worktree_goes_without_a_question(filtered: Path, tmp_path: Path) -> None:
    """Git may list the file behind the filter there, but nobody wrote it since."""
    ops = import_module("dodaios.agentic_ide.git_ops")
    tree = tmp_path / "tree"
    git(filtered, "worktree", "add", "-qb", "work", str(tree))
    written = (tree / "docs" / "a.key").stat().st_mtime_ns
    index = git(tree, "rev-parse", "--git-path", "index").strip()
    os.utime(index, ns=(written, written))  # the same second, in which git cannot tell
    assert ops.unchecked(tree) == {"docs/a.key"}
    ops.remove_worktree(filtered, tree)
    assert not tree.exists()



@pytest.mark.parametrize("scope", ["--global", "--local"])
def test_a_mission_goes_on_with_what_a_filter_strips(
    notebooks: Path, tmp_path: Path, scope: str
) -> None:
    if scope == "--local":
        git(notebooks, "config", "--global", "--remove-section", "filter.strip")
        git(notebooks, "config", "filter.strip.clean", "sed '/^output/d'")
    archive = import_module("dodaios.missions.controller.orchestrator_parts.archive")._ArchiveMixin
    manager = import_module("dodaios.missions.isolation.worktree").WorktreeManager(
        repo_root=notebooks, outputs_root=tmp_path / "out"
    )
    text = git(notebooks, "hash-object", "-w", "--no-filters", "a.book").strip()
    git(notebooks, "update-index", "--add", "--cacheinfo", f"100644,{text},whole.book")
    git(notebooks, "commit", "-qm", "with its output, from before there was a filter")
    for number, step in enumerate((["status"], ["add", "--all"], ["commit", "-qam", "work"])):
        for edit in ("source\noutput 2\n", "edit\noutput 2\n"):
            tree = manager.create(mission_slug="m", task_id="t")
            (tree / "a.book").write_text(edit)
            (tree / "docs" / "note.txt").write_text("edit\n")
            git(tree, *step, check=False)
            assert "output" not in _capture_mission_diff(tree).replace("-output 1", "")
            for _pause in range(2):
                done = archive._archive_task_artifacts(
                    object(), worktree=tree, mission_dir=tmp_path / f"{number}", task_id="t"
                )
                manager.remove(tree, force=True)
                assert number or not (done / "files" / "whole.book").exists()  # not edited
                tree = manager.create(mission_slug="m", task_id="t")
                assert archive._restore_task_workspace(object(), tree, done)
                assert (tree / "a.book").read_text() == edit
                assert (tree / "docs" / "note.txt").read_text() == "edit\n"


def test_work_that_git_cannot_store_is_not_archived(filtered: Path, tmp_path: Path) -> None:
    """The caller then keeps the worktree."""
    git(filtered, "config", "--global", "filter.broken.clean", "false")
    git(filtered, "config", "--global", "filter.broken.required", "true")
    git(filtered, "config", "--global", "filter.broken.smudge", "sed s/x/y/")
    (filtered / ".gitattributes").write_text("*.txt filter=broken\n")
    (filtered / "docs" / "note.txt").write_text("edit\n")
    archive = import_module("dodaios.missions.controller.orchestrator_parts.archive")._ArchiveMixin
    assert archive._archive_task_artifacts(
        object(), worktree=filtered, mission_dir=tmp_path / "mission", task_id="t"
    ) is None


def test_a_provider_switch_stores_no_text_a_filter_keeps_back(filtered: Path) -> None:
    (filtered / "docs" / "note.txt").write_text("edit\n")
    capture = import_module("dodaios.agent_chat.provider_failover").capture_git_checkpoint
    assert capture(filtered, "session") == ""
    assert "\nmade-up secret" not in git(filtered, "cat-file", "--batch-all-objects", "--batch")


def test_a_build_that_committed_by_itself_needs_no_filter(filtered: Path) -> None:
    collect = import_module("dodaios.self_build.code.builder").collect
    base = git(filtered, "rev-parse", "HEAD").strip()
    (filtered / "docs" / "note.txt").write_text("edit\n")
    git(filtered, "commit", "-qam", "two")
    assert collect(str(filtered), "main", base, "message") == ["docs/note.txt"]


def test_a_turn_reports_a_file_behind_a_filter_as_left_out(filtered: Path) -> None:
    read = import_module("dodaios.agentic_ide.turn_files").turn_files
    secret, note = filtered / "docs" / "a.key", filtered / "docs" / "note.txt"
    events = []
    for number, path in enumerate((secret, note)):
        path.write_text("edit\n")
        call = {"call_id": str(number), "name": "Write", "input": {"file_path": str(path)}}
        events.append({"kind": "tool_call", "ts_ms": 1, "payload": call})
        done = {"call_id": str(number), "content": "ok"}
        events.append({"kind": "tool_result", "ts_ms": 2, "payload": done})
    found = read(filtered, events)
    assert [file.path for file in found.files] == ["docs/note.txt"]
    assert found.undone == [] and found.partial
