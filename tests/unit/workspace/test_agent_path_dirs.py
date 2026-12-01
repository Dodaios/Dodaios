"""The install folders a registered coding CLI declares are searched for its binary.

These tests describe behaviour that holds on the base too: they register agents through
``register_agent`` and read the result through ``candidate_dirs`` and ``ensure_cli_paths``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from dodaios.core import path_augment
from dodaios.workspace import agents
from dodaios.workspace.agents import WorkspaceAgent, register_agent


@pytest.fixture(autouse=True)
def _restore_registry(monkeypatch: pytest.MonkeyPatch):
    saved = dict(agents._AGENTS)
    table = getattr(path_augment, "_AGENT_DIRS", None)
    saved_table = dict(table) if table is not None else None
    monkeypatch.setattr(path_augment, "_settled_overflow", None)
    yield
    agents._AGENTS.clear()
    agents._AGENTS.update(saved)
    if table is not None and saved_table is not None:
        table.clear()
        table.update(saved_table)


def _agent(name: str, *dirs: str, kind: str = "cli") -> WorkspaceAgent:
    return WorkspaceAgent(name=name, display_name=name, kind=kind, extra_path_dirs=dirs)


def _extra(dirs_before: list[str]) -> list[str]:
    """The entries ``candidate_dirs()`` gained since ``dirs_before`` (platform part excluded)."""
    now = path_augment.candidate_dirs()
    return [d for d in now if d not in dirs_before]


def test_a_registered_agents_folder_is_a_candidate_and_goes_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "vendor-bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", "")
    before = path_augment.candidate_dirs()
    register_agent(_agent("zz-test-cli", str(folder)))
    assert str(folder) in path_augment.candidate_dirs()
    assert _extra(before) == [str(folder)]
    added = path_augment.ensure_cli_paths()
    assert str(folder) in added
    assert str(folder) in os.environ["PATH"].split(os.pathsep)


def test_replacing_an_agent_replaces_its_folders_and_keeps_its_place(tmp_path: Path) -> None:
    a, b, c = (str(tmp_path / n) for n in "abc")
    before = path_augment.candidate_dirs()
    register_agent(_agent("zz-first", a))
    register_agent(_agent("zz-second", b))
    assert _extra(before) == [a, b]
    register_agent(_agent("zz-first", c), replace=True)
    assert _extra(before) == [c, b]


def test_replacing_with_no_folders_removes_them_and_a_later_set_keeps_the_place(
    tmp_path: Path,
) -> None:
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    before = path_augment.candidate_dirs()
    register_agent(_agent("zz-first", a))
    register_agent(_agent("zz-second", b))
    register_agent(_agent("zz-first"), replace=True)
    assert _extra(before) == [b]
    register_agent(_agent("zz-first", a), replace=True)
    assert _extra(before) == [a, b]


def test_only_a_coding_agent_counts_also_when_it_changes_kind(tmp_path: Path) -> None:
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    before = path_augment.candidate_dirs()
    register_agent(_agent("zz-shell", a, kind="shell"))
    assert _extra(before) == []
    register_agent(_agent("zz-other", b))
    register_agent(_agent("zz-shell", a), replace=True)  # becomes a coding agent, keeps its place
    assert _extra(before) == [a, b]
    register_agent(_agent("zz-shell", a, kind="shell"), replace=True)
    assert _extra(before) == [b]


def test_a_rejected_registration_changes_nothing(tmp_path: Path) -> None:
    register_agent(_agent("zz-first", str(tmp_path / "a")))
    before = path_augment.candidate_dirs()
    with pytest.raises(ValueError):
        register_agent(_agent("zz-first", str(tmp_path / "other")))
    with pytest.raises(ValueError):
        register_agent(_agent("", str(tmp_path / "nameless")))
    assert path_augment.candidate_dirs() == before


def test_the_home_folder_is_read_on_every_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_agent(_agent("zz-home", "~/zz-vendor-bin"))
    for home in (tmp_path / "one", tmp_path / "two"):
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        assert os.path.expanduser("~/zz-vendor-bin") in path_augment.candidate_dirs()
    assert str(tmp_path / "one") not in " ".join(path_augment.candidate_dirs())


def _platform_dirs() -> list[str]:
    if sys.platform == "win32":
        return path_augment._windows_candidates()
    return path_augment._posix_candidates()


def test_one_bad_entry_empties_the_whole_registry_answer(tmp_path: Path) -> None:
    register_agent(_agent("zz-good", str(tmp_path / "good")))
    assert str(tmp_path / "good") in path_augment.candidate_dirs()
    bad = WorkspaceAgent(name="zz-bad", display_name="zz-bad", extra_path_dirs=(5,))  # type: ignore[arg-type]
    register_agent(bad)
    assert path_augment.candidate_dirs() == _platform_dirs()


def test_a_user_entry_with_the_same_name_wins_over_a_later_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.workspace import custom_clis

    folder = str(tmp_path / "shadowed-bin")
    custom = WorkspaceAgent(name="zz-shadow", display_name="zz-shadow", custom=True)
    monkeypatch.setattr(agents, "_custom_revision", custom_clis.revision())
    monkeypatch.setitem(agents._CUSTOM_AGENTS, "zz-shadow", custom)
    register_agent(_agent("zz-shadow", folder))
    assert folder not in path_augment.candidate_dirs()


def test_user_entries_never_declare_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from dodaios.workspace import custom_clis

    entry = SimpleNamespace(
        id="zz-user",
        display_name="zz user",
        command="zz-user --x",
        description="",
        binary="zz-user",
        file_reference="at",
    )
    monkeypatch.setattr(custom_clis, "logo_url", lambda _entry: "")
    assert agents._custom_agent(entry).extra_path_dirs == ()
