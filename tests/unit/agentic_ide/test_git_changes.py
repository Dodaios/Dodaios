"""The explorer's git view: which files changed, and how, inside one workspace."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dodaios.agentic_ide import git_changes

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (tmp_path / "app" / "gone.py").write_text("bye\n", encoding="utf-8")
    (tmp_path / "top.txt").write_text("root\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_reports_modified_deleted_and_untracked_with_line_counts(repo: Path) -> None:
    (repo / "app" / "main.py").write_text("one\nTWO\nthree\nfour\n", encoding="utf-8")
    (repo / "app" / "gone.py").unlink()
    (repo / "app" / "new.py").write_text("a\nb\n", encoding="utf-8")

    changes = git_changes.workspace_changes(repo)

    assert changes.available
    by_path = {item.path: item for item in changes.files}
    assert by_path["app/main.py"].status == "modified"
    assert (by_path["app/main.py"].added, by_path["app/main.py"].removed) == (2, 1)
    assert by_path["app/gone.py"].status == "deleted"
    assert by_path["app/new.py"].status == "untracked"
    assert by_path["app/new.py"].added == 2


def test_only_narrows_to_named_files_before_the_cap(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A folder of unrelated untracked files (build output) sorts first and
    # would fill the whole list; the named file must still be found.
    monkeypatch.setattr(git_changes, "MAX_CHANGED_FILES", 3)
    for index in range(10):
        (repo / f"aaa_chunk{index}.js").write_text("x\n", encoding="utf-8")
    (repo / "app" / "main.py").write_text("changed\n", encoding="utf-8")
    (repo / "app" / "fresh").mkdir()
    (repo / "app" / "fresh" / "new.py").write_text("a\n", encoding="utf-8")

    assert git_changes.workspace_changes(repo).truncated

    changes = git_changes.workspace_changes(repo, only={"app/main.py", "app/fresh/new.py"})

    assert not changes.truncated
    # An untracked folder is listed file by file, so the named file matches.
    assert [(f.path, f.status) for f in changes.files] == [
        ("app/fresh/new.py", "untracked"),
        ("app/main.py", "modified"),
    ]
    assert git_changes.workspace_changes(repo, only=set()).files == []


def test_head_text_reads_a_named_commit_and_refuses_anything_else(repo: Path) -> None:
    first = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    (repo / "top.txt").write_text("later" + chr(10), encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "later")

    assert git_changes.head_text(repo, "top.txt") == "later" + chr(10)
    assert git_changes.head_text(repo, "top.txt", first) == "root" + chr(10)
    with pytest.raises(ValueError):
        git_changes.head_text(repo, "top.txt", "HEAD~1")


def test_opening_one_file_uses_one_status_and_only_fetches_a_patch_for_changes(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    original = git_changes._git

    def counted(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str] | None:
        calls.append(args)
        return original(args, cwd)

    monkeypatch.setattr(git_changes, "_git", counted)
    folder = repo / "app"
    assert git_changes.file_diff(folder, "main.py").status == "unchanged"
    assert len(calls) == 1 and "status" in calls[0]

    calls.clear()
    assert git_changes.head_text(folder, "main.py") == "one\ntwo\nthree\n"
    assert len(calls) == 1 and "show" in calls[0]

    calls.clear()
    (folder / "main.py").write_text("new\n", encoding="utf-8")
    assert git_changes.file_diff(folder, "main.py").added == 1
    assert len(calls) == 2 and "status" in calls[0] and "diff" in calls[1]

    calls.clear()
    (folder / "new.py").write_text("new\n", encoding="utf-8")
    assert git_changes.file_diff(folder, "new.py").status == "untracked"
    assert len(calls) == 1 and "status" in calls[0]


def test_file_diff_respects_literal_brackets_and_staged_files(repo: Path) -> None:
    (repo / "route[id].py").write_text("line\n", encoding="utf-8")
    (repo / "routei.py").write_text("other\n", encoding="utf-8")
    _git(repo, "add", "-A")
    diff = git_changes.file_diff(repo, "route[id].py")
    assert diff.status == "added"
    assert [row.text for row in diff.hunks[0].lines] == ["line"]


def test_file_diff_without_head_or_repository(tmp_path: Path) -> None:
    file = tmp_path / "new.txt"
    file.write_text("before\n", encoding="utf-8")
    assert git_changes.file_diff(tmp_path, file.name).status == "unchanged"
    _git(tmp_path, "init", "-q")
    assert git_changes.head_text(tmp_path, file.name) is None
    assert git_changes.file_diff(tmp_path, file.name).status == "untracked"
    _git(tmp_path, "add", "-A")
    file.write_text("after\n", encoding="utf-8")
    assert git_changes.file_diff(tmp_path, file.name).added == 1


def test_a_sub_folder_workspace_sees_only_its_own_changes_relative_to_itself(repo: Path) -> None:
    (repo / "app" / "main.py").write_text("changed\n", encoding="utf-8")
    (repo / "top.txt").write_text("changed\n", encoding="utf-8")

    changes = git_changes.workspace_changes(repo / "app")

    assert [item.path for item in changes.files] == ["main.py"]


def test_the_diff_marks_removed_and_added_lines_with_line_numbers(repo: Path) -> None:
    (repo / "app" / "main.py").write_text("one\nTWO\nthree\n", encoding="utf-8")

    diff = git_changes.file_diff(repo, "app/main.py")

    assert diff.status == "modified"
    assert (diff.added, diff.removed) == (1, 1)
    lines = [(line.kind, line.old_no, line.new_no, line.text) for line in diff.hunks[0].lines]
    assert ("del", 2, None, "two") in lines
    assert ("add", None, 2, "TWO") in lines
    assert ("ctx", 1, 1, "one") in lines


def test_an_untracked_file_is_all_new_and_an_absolute_path_is_accepted(repo: Path) -> None:
    (repo / "fresh.md").write_text("# Title\nbody\n", encoding="utf-8")

    diff = git_changes.file_diff(repo, str(repo / "fresh.md"))

    assert diff.status == "untracked"
    assert diff.added == 2
    assert [line.kind for line in diff.hunks[0].lines] == ["add", "add"]


def test_a_deleted_file_still_has_a_diff(repo: Path) -> None:
    (repo / "app" / "gone.py").unlink()

    diff = git_changes.file_diff(repo, "app/gone.py")

    assert diff.status == "deleted"
    assert diff.removed == 1


def test_paths_outside_the_workspace_are_refused(repo: Path) -> None:
    with pytest.raises(ValueError):
        git_changes.file_diff(repo / "app", "../top.txt")
    with pytest.raises(ValueError):
        git_changes.normalize_workspace_path(repo / "app", str(repo / "top.txt"))


def test_a_dotfile_keeps_its_leading_dot(repo: Path) -> None:
    assert git_changes.normalize_workspace_path(repo, "./.env.example") == ".env.example"


def test_a_plain_folder_is_reported_unavailable_not_raised(tmp_path: Path) -> None:
    changes = git_changes.workspace_changes(tmp_path)

    assert not changes.available
    assert changes.reason


def test_reading_changes_never_rewrites_the_index(repo: Path) -> None:
    """A polled read must not take the index lock from someone's own git command."""
    import os

    from dodaios.agentic_ide import git_ops

    tracked = next(path for path in repo.iterdir() if path.is_file())
    index = repo / ".git" / "index"

    def touch() -> bytes:
        # Same content, newer timestamp: a plain `git status` now refreshes the index.
        stamp = tracked.stat().st_mtime + 30
        os.utime(tracked, (stamp, stamp))
        return index.read_bytes()

    before = touch()
    changes = git_changes.workspace_changes(repo)
    assert changes.available and git_ops.inspect(repo).is_repo
    git_changes.file_diff(repo, tracked.name)
    assert index.read_bytes() == before
    # ... and a file that was only touched is still not listed as changed.
    assert tracked.name not in [entry.path for entry in changes.files]

    # The premise holds: git's own status does rewrite it.
    before = touch()
    _git(repo, "status")
    assert index.read_bytes() != before


def _head_sha(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_file_diff_falls_back_to_named_commit_when_working_tree_is_clean(repo: Path) -> None:
    root_sha = _head_sha(repo)
    (repo / "app" / "main.py").write_text("one\nTWO\nthree\n", encoding="utf-8")
    (repo / "app" / "added.py").write_text("hello\nworld\n", encoding="utf-8")
    (repo / "app" / "gone.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "landed change")
    landed = _head_sha(repo)

    # Without commit context the clean working tree reports unchanged.
    assert git_changes.file_diff(repo, "app/main.py").status == "unchanged"

    # With the landed commit id, modified / added / deleted files all yield diffs.
    mod = git_changes.file_diff(repo, "app/main.py", commits=[landed[:10]])
    assert mod.status == "modified"
    assert (mod.added, mod.removed) == (1, 1)
    assert any(line.kind == "del" and line.text == "two" for line in mod.hunks[0].lines)
    assert any(line.kind == "add" and line.text == "TWO" for line in mod.hunks[0].lines)

    added = git_changes.file_diff(repo, "app/added.py", commits=[landed])
    assert added.status == "added"
    assert added.added == 2

    deleted = git_changes.file_diff(repo, "app/gone.py", commits=[landed])
    assert deleted.status == "deleted"
    assert deleted.removed == 1

    # Root commits have no parent and diff cleanly against the empty tree.
    root_diff = git_changes.file_diff(repo, "top.txt", commits=[root_sha])
    assert root_diff.status == "added"
    assert root_diff.added == 1

    # Unrelated or malformed commit refs never fail and stay unchanged.
    unrelated = git_changes.file_diff(repo, "top.txt", commits=["--exec=bad", landed])
    assert unrelated.status == "unchanged"


def test_file_diff_prefers_working_tree_over_named_commit(repo: Path) -> None:
    (repo / "app" / "main.py").write_text("one\nCOMMITTED\nthree\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "committed")
    sha = _head_sha(repo)
    (repo / "app" / "main.py").write_text("one\nWORKING\nthree\n", encoding="utf-8")

    diff = git_changes.file_diff(repo, "app/main.py", commits=[sha])

    assert diff.status == "modified"
    assert any(line.kind == "add" and line.text == "WORKING" for line in diff.hunks[0].lines)


def test_file_diff_falls_back_to_since_ms_for_committed_turn_edits(repo: Path) -> None:
    import os

    env = dict(os.environ)
    env["GIT_AUTHOR_DATE"] = "1700000100 +0000"
    env["GIT_COMMITTER_DATE"] = "1700000100 +0000"
    (repo / "app" / "main.py").write_text("one\nBEFORE\nthree\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-q", "-am", "before"], cwd=repo, env=env, check=True)

    env["GIT_AUTHOR_DATE"] = "1700000200 +0000"
    env["GIT_COMMITTER_DATE"] = "1700000200 +0000"
    (repo / "app" / "main.py").write_text("one\nAFTER\nthree\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-q", "-am", "after"], cwd=repo, env=env, check=True)

    diff = git_changes.file_diff(repo, "app/main.py", since_ms=1_700_000_150_000)

    assert diff.status == "modified"
    assert (diff.added, diff.removed) == (1, 1)
    assert any(line.kind == "del" and line.text == "BEFORE" for line in diff.hunks[0].lines)
    assert any(line.kind == "add" and line.text == "AFTER" for line in diff.hunks[0].lines)


def test_parse_commit_refs_validates_dedupes_and_caps() -> None:
    raw = "1517ad4449, INVALID, --flag, 1517AD4449, abc1234, def5678, 1111111, 2222222, 3333333"
    assert git_changes.parse_commit_refs(raw) == [
        "1517ad4449",
        "abc1234",
        "def5678",
        "1111111",
        "2222222",
    ]


def test_folder_file_stats_reports_working_tree_commits_and_since_ms(repo: Path) -> None:
    import os

    root_sha = _head_sha(repo)

    # Working tree changes: modified, deleted, and untracked files.
    (repo / "app" / "main.py").write_text("one\nTWO\nthree\nfour\n", encoding="utf-8")
    (repo / "app" / "gone.py").unlink()
    (repo / "app" / "new.py").write_text("a\nb\n", encoding="utf-8")

    working = git_changes.folder_file_stats(repo)
    assert working.available
    by_path = {entry.path: (entry.added, entry.removed) for entry in working.files}
    assert by_path["app/main.py"] == (2, 1)
    assert by_path["app/gone.py"] == (0, 1)
    assert by_path["app/new.py"] == (2, 0)

    # Sub-folder workspace reports paths relative to that sub-folder.
    sub = git_changes.folder_file_stats(repo / "app")
    assert {entry.path: (entry.added, entry.removed) for entry in sub.files} == {
        "gone.py": (0, 1),
        "main.py": (2, 1),
        "new.py": (2, 0),
    }

    # Commit the changes with a controlled timestamp so commits + since_ms fallbacks work.
    env = dict(os.environ)
    env["GIT_AUTHOR_DATE"] = "1700000100 +0000"
    env["GIT_COMMITTER_DATE"] = "1700000100 +0000"
    _git(repo, "add", "-A")
    subprocess.run(["git", "commit", "-q", "-m", "landed"], cwd=repo, env=env, check=True)
    landed = _head_sha(repo)

    # Clean working tree without commits/since_ms reports no changes.
    assert git_changes.folder_file_stats(repo).files == []

    # Clean working tree with landed commit + root commit yields their stats.
    from_commits = git_changes.folder_file_stats(repo, commits=[landed[:10], root_sha])
    commit_map = {entry.path: (entry.added, entry.removed) for entry in from_commits.files}
    assert commit_map["app/main.py"] == (2, 1)
    assert commit_map["app/gone.py"] == (0, 1)
    assert commit_map["app/new.py"] == (2, 0)
    assert commit_map["top.txt"] == (1, 0)

    # Working-tree edit takes priority over an older commit for the same file.
    (repo / "app" / "main.py").write_text("one\n", encoding="utf-8")
    overridden = git_changes.folder_file_stats(repo, commits=[landed])
    overridden_map = {entry.path: (entry.added, entry.removed) for entry in overridden.files}
    assert overridden_map["app/main.py"] == (0, 3)
    assert overridden_map["app/new.py"] == (2, 0)

    # Clean working tree with since_ms reports commits landed after that timestamp.
    env["GIT_AUTHOR_DATE"] = "1700000200 +0000"
    env["GIT_COMMITTER_DATE"] = "1700000200 +0000"
    subprocess.run(["git", "commit", "-q", "-am", "second"], cwd=repo, env=env, check=True)
    since = git_changes.folder_file_stats(repo, since_ms=1_700_000_150_000)
    assert [(entry.path, entry.added, entry.removed) for entry in since.files] == [
        ("app/main.py", 0, 3)
    ]


def test_folder_file_stats_unavailable_for_plain_folder(tmp_path: Path) -> None:
    stats = git_changes.folder_file_stats(tmp_path)
    assert not stats.available
    assert stats.files == []


def test_folder_file_stats_route_forwards_commits_and_since_ms(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui.web import agentic_ide_git_routes

    (repo / "app" / "main.py").write_text("one\nTWO\nthree\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "route commit")
    sha = _head_sha(repo)

    monkeypatch.setattr(agentic_ide_git_routes, "allowed_thread_folder", lambda _folder: repo)
    payload = agentic_ide_git_routes.folder_file_stats(
        folder=str(repo), commits=sha[:10], since_ms=0
    )

    assert payload == {
        "available": True,
        "files": [{"path": "app/main.py", "added": 1, "removed": 1}],
    }


