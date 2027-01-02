"""Capture and restore mission worktrees with real Git clean and smudge filters."""

# ruff: noqa: F811 - pytest hands the imported fixtures over by name
from __future__ import annotations

import os
import re
import threading
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.fakes.canary_repository import filtered, git, git_version, person_home  # noqa: F401
from tests.unit.core.test_git_call_sites import _capture_mission_diff
from tests.unit.core.test_git_undo_with_filters import notebooks  # noqa: F401 - fixture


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
