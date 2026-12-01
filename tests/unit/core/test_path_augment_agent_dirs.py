"""``path_augment`` keeps a table of agent folders and knows no product and no registry."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from dodaios.core import path_augment
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


@pytest.fixture(autouse=True)
def _clean_table(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(path_augment, "_AGENT_DIRS", {})


def test_the_setter_records_replaces_and_keeps_the_place() -> None:
    path_augment.set_agent_path_dirs("a", ("x",))
    path_augment.set_agent_path_dirs("b", ("y", "z"))
    path_augment.set_agent_path_dirs("a", ())
    path_augment.set_agent_path_dirs("a", ("w",))
    assert path_augment._registered_agent_dirs() == ["w", "y", "z"]
    assert list(path_augment._AGENT_DIRS) == ["a", "b"]


def test_the_setter_is_safe_across_threads() -> None:
    def work(n: int) -> None:
        for i in range(200):
            path_augment.set_agent_path_dirs(f"t{n}-{i}", (f"d{n}-{i}",))
            path_augment._registered_agent_dirs()

    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(path_augment._registered_agent_dirs()) == 800


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_the_shipped_folders_are_in_the_platform_tables(
    platform: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    listed = path_augment.candidate_dirs()
    assert str(tmp_path / ".local" / "bin") in listed
    assert str(tmp_path / ".grok" / "bin") in listed


def test_path_augment_loads_without_the_workspace_and_still_searches_the_shipped_folders(
    tmp_path: Path,
) -> None:
    for name in (".local/bin", ".grok/bin"):
        (tmp_path / name).mkdir(parents=True)
    code = (
        "import os, sys\n"
        "from dodaios.core import path_augment\n"
        "os.environ['PATH'] = ''\n"
        "added = path_augment.ensure_cli_paths()\n"
        "loaded = [m for m in sys.modules if m.startswith('dodaios.workspace')]\n"
        "assert not loaded, loaded\n"
        "print('|'.join(added))\n"
    )
    env = dict(os.environ)
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path))
    out = (
        subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", code],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        .stdout.strip()
        .split("|")
    )
    assert str(tmp_path / ".local" / "bin") in out
    assert str(tmp_path / ".grok" / "bin") in out
