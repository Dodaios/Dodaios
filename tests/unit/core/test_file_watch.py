"""A watcher whose reload reads the watched files must not take its own read for a change."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core.file_watch import READ_ONLY_EVENTS, ChangeFilter, watch_key


def _event(kind: str, src: Path | str, dest: Path | str = "", *, directory: bool = False):
    return SimpleNamespace(
        event_type=kind, src_path=str(src), dest_path=str(dest), is_directory=directory
    )


def _filter(root: Path) -> ChangeFilter:
    changes = ChangeFilter(lambda name: name.endswith(".md"))
    changes.remember([root])
    return changes


@pytest.fixture
def skill(tmp_path: Path) -> Path:
    file = tmp_path / "demo" / "SKILL.md"
    file.parent.mkdir()
    file.write_text("# Demo\n", encoding="utf-8")
    return file


@pytest.mark.parametrize("kind", sorted(READ_ONLY_EVENTS))
def test_a_read_reported_as_open_or_close_is_not_a_change(skill: Path, kind: str) -> None:
    assert _filter(skill.parents[1]).is_change(_event(kind, skill)) is False


def test_a_read_reported_as_modified_is_not_a_change(skill: Path) -> None:
    """macOS, and Windows on a volume that records access times, report a read this way."""
    changes = _filter(skill.parents[1])
    skill.read_text(encoding="utf-8")
    seen = skill.stat()
    os.utime(skill, ns=(seen.st_atime_ns + 5_000_000_000, seen.st_mtime_ns))

    assert changes.is_change(_event("modified", skill)) is False
    assert changes.is_change(_event("modified", skill)) is False


def test_new_bytes_are_a_change_once(skill: Path) -> None:
    changes = _filter(skill.parents[1])
    skill.write_text("# Demo\n\nA new line.\n", encoding="utf-8")

    assert changes.is_change(_event("modified", skill)) is True
    # The reload that follows reads the file; the events of that read are not another change.
    assert changes.is_change(_event("modified", skill)) is False
    assert changes.is_change(_event("opened", skill)) is False


def test_the_same_size_written_later_is_a_change(skill: Path) -> None:
    changes = _filter(skill.parents[1])
    seen = skill.stat()
    skill.write_text("# Deno\n", encoding="utf-8")
    os.utime(skill, ns=(seen.st_atime_ns, seen.st_mtime_ns + 2_000_000_000))

    assert changes.is_change(_event("modified", skill)) is True


def test_a_new_file_and_a_removed_file_are_changes(skill: Path) -> None:
    changes = _filter(skill.parents[1])
    added = skill.parent / "NOTES.md"
    added.write_text("notes\n", encoding="utf-8")

    assert changes.is_change(_event("created", added)) is True
    skill.unlink()
    assert changes.is_change(_event("deleted", skill)) is True
    # A second report about the file that is already gone says nothing new.
    assert changes.is_change(_event("deleted", skill)) is False


def test_a_file_moved_into_the_watched_name_is_a_change(skill: Path) -> None:
    changes = _filter(skill.parents[1])
    draft = skill.parent / "SKILL.md.tmp"
    draft.write_text("# Demo, rewritten by an editor that saves through a temp file\n", "utf-8")
    os.replace(draft, skill)

    assert changes.is_change(_event("moved", draft, skill)) is True


def test_other_files_and_folders_are_ignored(skill: Path) -> None:
    changes = _filter(skill.parents[1])
    script = skill.parent / "run.py"
    script.write_text("print('x')\n", encoding="utf-8")

    assert changes.is_change(_event("created", script)) is False
    assert changes.is_change(_event("modified", skill.parent, directory=True)) is False


def test_a_root_that_does_not_exist_yet_is_not_an_error(tmp_path: Path) -> None:
    changes = ChangeFilter(lambda name: name.endswith(".md"))
    changes.remember([tmp_path / "not-created-yet"])
    late = tmp_path / "late.md"
    late.write_text("late\n", encoding="utf-8")

    assert changes.is_change(_event("created", late)) is True


def test_a_path_is_one_key_however_the_observer_spells_it(tmp_path: Path) -> None:
    composed = str(tmp_path / "Café" / "SKILL.md")
    precomposed = str(tmp_path / "Café" / "SKILL.md")

    assert watch_key(composed) == watch_key(precomposed)
    assert watch_key(str(tmp_path / "a" / ".." / "a" / "SKILL.md")) == watch_key(
        str(tmp_path / "a" / "SKILL.md")
    )
