"""The files a finished turn changed, however its agent wrote them."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from dodaios.agentic_ide.turn_files import TurnFiles, turn_file_diff, turn_files
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
        cwd=folder,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    (root / ".gitignore").write_text("*.log\n", encoding="utf-8")
    _git(root, "add", ".")
    past = "2020-01-01T00:00:00Z"
    subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-m", "init"],
        cwd=root,
        env={**os.environ, "GIT_COMMITTER_DATE": past, "GIT_AUTHOR_DATE": past},
        capture_output=True,
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return root.resolve()


class _Turn:
    """Records the calls of one turn around what they really do."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def _add(self, kind: str, ts: int, **payload: Any) -> None:
        self.events.append({"kind": kind, "ts_ms": ts, "payload": payload})

    def call(self, name: str, args: Any, output: str = "ok") -> None:
        now, call_id = int(time.time() * 1000), str(len(self.events))
        self._add("tool_call", now - 500, call_id=call_id, name=name, input=args)
        self._add("tool_result", now + 500, call_id=call_id, output=output)

    def shell(self, command: str, output: str = "ok") -> None:
        self.call("RunCommand", {"command": command}, output)


def _shown(found: TurnFiles) -> dict[str, tuple[int | None, int | None]]:
    return {item.path: (item.added, item.removed) for item in found.files}


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("Edit", lambda path: {"changes": [{"path": path, "kind": "update"}]}),  # Codex
        ("edit_file", lambda path: {"Path": path}),  # Antigravity
        ("Edit", lambda path: {"file_path": path, "old_string": "two", "new_string": "2"}),
    ],
)
def test_a_file_an_editing_call_names_is_counted_by_git(repo: Path, name: str, args: Any) -> None:
    (repo / "app.py").write_text("one\n2\nthree\n", encoding="utf-8")
    turn = _Turn()
    turn.call(name, args(str(repo / "app.py")))
    assert _shown(turn_files(repo, turn.events)) == {"app.py": (2, 1)}


def test_a_file_a_command_wrote_is_listed(repo: Path) -> None:
    turn = _Turn()
    (repo / "made.txt").write_text("a\nb\n", encoding="utf-8")
    turn.shell("python generate.py")
    found = turn_files(repo, turn.events)
    assert _shown(found) == {"made.txt": (2, 0)}
    assert not found.partial


def test_a_file_changed_outside_the_turns_commands_is_not_listed(repo: Path) -> None:
    (repo / "app.py").write_text("theirs\n", encoding="utf-8")
    os.utime(repo / "app.py", (time.time() - 3600,) * 2)
    turn = _Turn()
    turn.shell("git status")
    assert turn_files(repo, turn.events) == TurnFiles()


def test_a_shared_folder_needs_the_files_name_in_a_command(repo: Path) -> None:
    (repo / "mine.txt").write_text("m\n", encoding="utf-8")
    (repo / "theirs.txt").write_text("t\n", encoding="utf-8")
    turn = _Turn()
    turn.shell("echo m > mine.txt")
    found = turn_files(repo, turn.events, busy=[str(repo)])
    assert _shown(found) == {"mine.txt": (1, 0)}
    assert found.partial


def test_work_in_a_worktree_stays_readable_after_it_is_removed(repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-b", "topic", str(tree))
    (tree / "app.py").write_text("one\n", encoding="utf-8")
    said = _git(tree, "commit", "-am", "cut")
    turn = _Turn()
    turn.shell(f'git -C "{tree}" commit -am "cut"', said)
    before = turn_files(repo, turn.events)
    assert [(Path(f.folder), f.path, f.removed) for f in before.files] == [
        (tree.resolve(), "app.py", 1)
    ]
    _git(repo, "worktree", "remove", "--force", str(tree))
    _git(repo, "branch", "-D", "topic")
    # The turn may also end after the worktree is gone.
    assert _shown(turn_files(repo, turn.events)) == {"app.py": (0, 1)}
    _git(repo, "reflog", "expire", "--expire=now", "--all")
    _git(repo, "gc", "--prune=now")
    diff = turn_file_diff(repo, before.to_dict()["files"][0])
    assert diff is not None
    assert [line.text for hunk in diff.hunks for line in hunk.lines if line.kind == "del"] == [
        "two"
    ]


def test_the_next_turn_counts_only_its_own_lines(repo: Path) -> None:
    first = _Turn()
    (repo / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    first.call("Edit", {"file_path": "app.py"})
    earlier = turn_files(repo, first.events).to_dict()["files"]
    second = _Turn()
    (repo / "app.py").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    second.call("Edit", {"file_path": "app.py"})
    assert _shown(turn_files(repo, second.events, earlier=earlier)) == {"app.py": (1, 0)}


def test_an_undone_edit_is_named_and_an_ignored_file_is_left_to_its_call(repo: Path) -> None:
    turn = _Turn()
    (repo / "run.log").write_text("x\n", encoding="utf-8")
    turn.call("Write", {"file_path": str(repo / "scratch.py")})
    turn.call("Write", {"file_path": str(repo / "run.log")})
    found = turn_files(repo, turn.events)
    assert found.files == []
    assert [Path(path).name for path in found.undone] == ["scratch.py"]


def test_the_persons_index_is_left_alone(repo: Path) -> None:
    (repo / "app.py").write_text("one\n", encoding="utf-8")
    turn = _Turn()
    turn.call("Edit", {"file_path": "app.py"})
    turn_files(repo, turn.events)
    assert _git(repo, "diff", "--cached", "--name-only") == ""


def test_a_folder_without_git_has_no_reading(tmp_path: Path) -> None:
    turn = _Turn()
    turn.call("Write", {"file_path": str(tmp_path / "a.txt")})
    turn.shell("ls")
    assert turn_files(tmp_path, turn.events) == TurnFiles()
