"""Going back a turn never loses what the person had, whatever filters a folder names."""

# ruff: noqa: F811 - pytest hands the imported fixtures over by name
from __future__ import annotations

import json
import os
from importlib import import_module
from pathlib import Path

import pytest

from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    filtered,
    git,
    person_home,
)


def test_a_checkpoint_neither_holds_nor_touches_what_a_filter_keeps_back(filtered: Path) -> None:
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    secret, note = filtered / "docs" / "a.key", filtered / "docs" / "note.txt"
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    assert git(filtered, "show", f"{made.ref}:docs/a.key") == "kept made-up secret\n"
    secret.write_text("another secret\n")
    note.write_text("edit\n")
    assert turns.diff_checkpoint_to_head(filtered, made.ref) == ["docs/note.txt"]
    done = turns.restore_checkpoint(filtered, made.ref)
    assert (done.files_restored, done.not_restored) == (["docs/note.txt"], ["docs/a.key"])
    assert note.read_text() == "one\n"
    assert secret.read_text() == "another secret\n"
    assert git(filtered, "show", f"{done.safety_ref}:docs/a.key") == "kept made-up secret\n"
    objects = git(filtered, "cat-file", "--batch-all-objects", "--batch")
    assert "another secret" not in objects and "\nmade-up secret" not in objects


def test_a_checkpoint_knows_which_edits_it_lacks(filtered: Path) -> None:
    """The person had edited the file when it was taken, and committed it since."""
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    forks = import_module("dodaios.agentic_ide.fork")
    secret, note = filtered / "docs" / "a.key", filtered / "docs" / "note.txt"
    git(filtered, "status")
    whole = turns.capture_turn_checkpoint(filtered, "session", "zero")
    secret.write_text("another secret\n")
    note.write_text("edit\n")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    assert turns.get_turn_checkpoint_diff(filtered, "session", "one").left_out == ["docs/a.key"]
    git(filtered, "commit", "-qam", "two")
    note.write_text("edit again\n")

    assert turns.diff_checkpoint_to_head(filtered, made.ref) == ["docs/note.txt"]
    done = turns.restore_checkpoint(filtered, made.ref)
    assert (done.files_restored, done.not_restored) == (["docs/note.txt"], ["docs/a.key"])
    assert (secret.read_text(), note.read_text()) == ("another secret\n", "edit\n")
    fork = forks.create_worktree(filtered, "work", checkpoint_ref=made.ref)
    assert fork.not_restored == ("docs/a.key",)
    assert (fork.root / "docs" / "a.key").read_text() == "made-up secret\n"
    assert forks.create_worktree(filtered, "plain").not_restored == ()

    # This one was taken when nothing was edited, so all of it comes back.
    done = turns.restore_checkpoint(filtered, whole.ref)
    assert (done.files_restored, done.not_restored) == (["docs/a.key", "docs/note.txt"], [])
    assert (secret.read_text(), note.read_text()) == ("made-up secret\n", "one\n")


def test_a_deleted_file_comes_back_as_it_was_last_staged(filtered: Path) -> None:
    """Without the edit that no checkpoint holds, so the answer still names it."""
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    secret, note = filtered / "docs" / "a.key", filtered / "docs" / "note.txt"
    secret.write_text("another secret\n")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    secret.unlink()
    note.write_text("edit\n")
    assert turns.diff_checkpoint_to_head(filtered, made.ref) == ["docs/a.key", "docs/note.txt"]
    done = turns.restore_checkpoint(filtered, made.ref)
    assert done.files_restored == ["docs/a.key", "docs/note.txt"]
    assert done.not_restored == ["docs/a.key"]
    assert (secret.read_text(), note.read_text()) == ("made-up secret\n", "one\n")


def test_a_name_that_is_no_utf8_stops_no_answer(filtered: Path, tmp_path: Path) -> None:
    try:
        secret = filtered / "docs" / os.fsdecode(b"\xff.key")
        secret.write_text("made-up secret\n")
    except (OSError, UnicodeError):
        pytest.skip("this file system takes no such name")
    other = filtered / "docs" / os.fsdecode(b"\xff.txt")
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    other.write_text("new\n")
    answers = [
        turns.get_turn_checkpoint_diff(filtered, "session", "one").to_dict(),
        turns.restore_checkpoint(filtered, made.ref).to_dict(),
    ]
    assert json.dumps(answers, ensure_ascii=False).encode()
    assert answers[0]["left_out"] == answers[1]["not_restored"] == ["docs/?.key", "docs/a.key"]
    assert secret.is_file() and not other.exists()
    archive = import_module("dodaios.missions.controller.orchestrator_parts.archive")._ArchiveMixin
    done = archive._archive_task_artifacts(
        object(), worktree=filtered, mission_dir=tmp_path / "mission", task_id="t"
    )
    assert (done / "files" / "docs" / secret.name).is_file()


def test_a_checkpoint_leaves_a_file_that_was_new_to_the_filter(filtered: Path) -> None:
    """Such a file is in no checkpoint, so going back to one must not delete it."""
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    later = filtered / "docs" / "later.key"
    later.write_text("made-up secret\n")
    git(filtered, "add", "--all")
    later.write_text("another secret\n")
    turns.restore_checkpoint(filtered, made.ref)
    assert later.read_text() == "another secret\n"


#: Git puts this name in quotes. Windows allows none that needs them.
QUOTED = "b 'quoted'.book" if os.name == "nt" else 'b "quoted".book'


@pytest.fixture
def notebooks(filtered: Path) -> Path:
    """One that git has looked at, so it calls the file unchanged, and one that is new to it."""
    git(filtered, "config", "--remove-section", "filter.own")
    git(filtered, "config", "--global", "filter.strip.clean", "sed '/^output/d'")
    git(filtered, "config", "--global", "filter.strip.smudge", "cat")
    git(filtered, "config", "--global", "filter.strip.required", "true")
    (filtered / ".gitattributes").write_text("*.book filter=strip\n")
    (filtered / "a.book").write_text("source\noutput 1\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    os.utime(filtered / "a.book", (1_600_000_000, 1_600_000_000))
    git(filtered, "status")
    assert git(filtered, "show", "HEAD:a.book") == "source\n"
    (filtered / "docs" / QUOTED).write_text("source\noutput 1\n")
    return filtered


def test_going_back_brings_back_what_a_filter_of_the_person_strips(
    notebooks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr("dodaios.core.git_safe._config")  # Git before 2.26 has no answer for it
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    books = [notebooks / "a.book", notebooks / "docs" / QUOTED]
    other = notebooks / "c.book"
    made = turns.capture_turn_checkpoint(notebooks / "docs", "session", "one")
    for text in ("source\noutput 2\n", "edit\noutput 2\n", None):
        for book in books:
            book.unlink() if text is None else book.write_text(text)
        other.write_text("new\noutput 2\n")
        done = turns.restore_checkpoint(notebooks, made.ref)
        assert done.files_restored == ["a.book", "c.book", f"docs/{QUOTED}"]
        assert done.not_restored == [] and not other.exists()
        assert [book.read_text() for book in books] == ["source\noutput 1\n"] * 2
        # Going back can be undone as well.
        turns.restore_checkpoint(notebooks, done.safety_ref)
        assert [book.read_text() if book.exists() else None for book in books] == [text] * 2
        assert other.read_text() == "new\noutput 2\n"
    fork = import_module("dodaios.agentic_ide.fork").create_worktree(
        notebooks, "work", checkpoint_ref=made.ref
    )
    assert (fork.root / "a.book").read_text() == "source\noutput 1\n"


def test_going_back_and_forth_keeps_what_was_stripped_by_rules_that_are_gone(
    notebooks: Path,
) -> None:
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    book = notebooks / "a.book"
    made = turns.capture_turn_checkpoint(notebooks, "session", "one")
    (notebooks / ".gitattributes").write_text("")
    done = turns.restore_checkpoint(notebooks, made.ref)
    turns.restore_checkpoint(notebooks, done.safety_ref)
    assert (notebooks / ".gitattributes").read_text() == ""
    assert book.read_text() == "source\noutput 1\n"


def test_going_back_names_what_a_filter_of_the_repository_strips(notebooks: Path) -> None:
    """Git calls each version of the file unchanged, and no checkpoint has the output."""
    git(notebooks, "config", "--global", "--remove-section", "filter.strip")
    git(notebooks, "config", "filter.strip.clean", "sed '/^output/d'")
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    book = notebooks / "a.book"
    made = turns.capture_turn_checkpoint(notebooks, "session", "one")
    book.write_text("edit\noutput 2\n")
    git(notebooks, "commit", "-qam", "three")
    os.utime(book, (1_600_000_000, 1_600_000_000))
    git(notebooks, "status")
    assert "a.book" not in turns.diff_checkpoint_to_head(notebooks, made.ref)
    done = turns.restore_checkpoint(notebooks, made.ref)
    assert "a.book" in done.not_restored and "a.book" not in done.files_restored
    assert book.read_text() == "edit\noutput 2\n"


def test_going_back_reads_the_rules_of_the_checkpoint(filtered: Path) -> None:
    """The agent dropped them in the turn, and git reads them only once per call."""
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    git(filtered, "config", "filter.strip.clean", "sed '/^output/d'")
    git(filtered, "config", "--global", "filter.mine.clean", "sed 's/^/mine /'")
    git(filtered, "config", "--global", "filter.mine.smudge", "sed 's/^mine //'")
    rules = filtered / ".gitattributes"
    rules.write_text("*.book filter=strip\n*.txt filter=mine\n")
    first, book, text = filtered / ".editorconfig", filtered / "a.book", filtered / "a.txt"
    for path in (first, book, text):
        path.write_text("one\noutput 1\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    text.write_text("two\n")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    for path in (first, rules, book, text):
        path.write_text("edit\n")
    done = turns.restore_checkpoint(filtered, made.ref)
    assert text.read_text() == "two\n"
    assert "a.book" in done.not_restored and "a.book" not in done.files_restored
    assert book.read_text() == "edit\n"


@pytest.mark.parametrize("step", [["status"], ["add", "--all"], ["commit", "-qam", "work"]])
def test_undoing_single_edits_names_what_no_snapshot_has(filtered: Path, step: list[str]) -> None:
    """The person had cells that were not committed when the agent wrote or deleted the file."""
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    git(filtered, "config", "filter.strip.clean", "sed '/^output/d'")
    git(filtered, "config", "--global", "filter.mine.clean", "sed 's/^/mine /'")
    git(filtered, "config", "--global", "filter.mine.smudge", "sed 's/^mine //'")
    git(filtered, "config", "--global", "filter.cut.clean", "sed '/^output/d'")
    (filtered / ".git" / "info" / "attributes").write_text(
        "*.book filter=strip\n*.mine filter=mine\n*.cut filter=cut\n"
    )
    names = ["committed.book", "gone.book", "gone.cut", "gone.mine", "replaced.book", "same.book"]
    for name in (*names, "marked.txt"):
        (filtered / name).write_text("cell\noutput 1\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    git(filtered, "update-index", "--assume-unchanged", "marked.txt")
    for name in ("gone.book", "gone.cut", "gone.mine", "new.book", "replaced.book"):
        (filtered / name).write_bytes(b"cell\nnew cell\noutput 2\n")
    start = turns.TurnStart()
    start.capture(str(filtered))
    for name in ("committed.book", "gone.book", "gone.cut", "gone.mine", "new.book"):
        (filtered / name).unlink()
    (filtered / "replaced.book").write_text("edit\noutput 3\n")
    (filtered / "docs" / "note.txt").write_text("edit\n")
    (filtered / "marked.txt").write_text("edit\n")
    git(filtered, *step)
    made = turns.capture_turn_checkpoint(filtered, "session", "one", start)
    start.close()
    named = turns.get_turn_checkpoint_diff(filtered, "session", "one").left_out
    assert named == ["committed.book", "gone.book", "marked.txt", "new.book", "replaced.book"]
    # Nothing brings the older text of one back as if that was all of it, or a filtered one.
    book = import_module("dodaios.agentic_ide.change_history").history(
        str(filtered), "session", "one", made.to_dict(), "turn"
    )
    whole = {change.path: change.before for change in book.changes if not change.blocked}
    assert whole == {"docs/note.txt": "one\n", "gone.cut": "cell\nnew cell\noutput 2\n"}
    assert {"gone.book", "gone.mine"} <= {change.path for change in book.changes}
    # The checkpoint itself is as the turn left the folder.
    assert "gone.book" not in turns.restore_checkpoint(filtered, made.ref).not_restored


@pytest.mark.parametrize("dropped", ["rules", "filter"])
def test_undoing_single_edits_leaves_what_only_lost_its_filter(
    filtered: Path, dropped: str
) -> None:
    """Git then sees another text in files that nobody wrote in the turn."""
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    git(filtered, "config", "filter.strip.clean", "sed '/^output/d'")
    git(filtered, "config", "--global", "filter.mine.clean", "sed 's/^/mine /'")
    git(filtered, "config", "--global", "filter.mine.smudge", "sed 's/^mine //'")
    (filtered / ".gitattributes").write_text("*.book filter=strip\n*.mine filter=mine\n")
    for name in ("a.book", "a.mine"):
        (filtered / name).write_text("cell\n")
    git(filtered, "add", "--all")
    git(filtered, "commit", "-qm", "two")
    for name in ("a.book", "new.book"):
        (filtered / name).write_text("cell\nnew cell\n")
    start = turns.TurnStart()
    start.capture(str(filtered))
    if dropped == "rules":
        (filtered / ".gitattributes").write_text("")
        os.utime(filtered / "a.mine", (1_600_000_000, 1_600_000_000))
    else:
        git(filtered, "config", "--remove-section", "filter.strip")
    made = turns.capture_turn_checkpoint(filtered, "session", "one", start)
    start.close()
    book = import_module("dodaios.agentic_ide.change_history").history(
        str(filtered), "session", "one", made.to_dict(), "turn"
    )
    blocked = {change.path for change in book.changes if change.blocked}
    assert blocked == {"a.book", "new.book"} | ({"a.mine"} if dropped == "rules" else set())
    assert {"a.book", "new.book"} <= turns.left_out_files(filtered, made.ref)


def test_going_back_leaves_what_no_checkpoint_knows(filtered: Path) -> None:
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    note, own = filtered / "docs" / "note.txt", filtered / "own.env"
    git(filtered, "update-index", "--assume-unchanged", "docs/note.txt")
    note.write_text("only here\n")
    (filtered / ".gitignore").write_text("*.env\n")
    own.write_text("KEY=made-up\n")
    (filtered / "real").mkdir()
    (filtered / "real" / "x.txt").write_text("one\n")
    link = filtered / "link"
    git(filtered, "config", "core.symlinks", "true")  # off on Windows, where git then makes none
    try:
        link.symlink_to("real")
    except OSError:
        pytest.skip("this system makes no links")
    made = turns.capture_turn_checkpoint(filtered, "session", "one")
    (filtered / ".gitignore").write_text("")
    link.unlink()
    link.mkdir()
    (link / "x.txt").write_text("a copy\n")
    (filtered / "new.txt").symlink_to("own.env")
    done = turns.restore_checkpoint(filtered, made.ref)
    assert "own.env" not in done.files_restored and own.read_text() == "KEY=made-up\n"
    assert note.read_text() == "only here\n" and "docs/note.txt" in done.not_restored
    assert link.is_symlink() and (filtered / "real" / "x.txt").read_text() == "one\n"
    assert not os.path.lexists(filtered / "new.txt")
