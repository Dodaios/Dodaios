"""The suite moves off a shared pytest temp folder it cannot read."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from tests import temproot


def _deny(monkeypatch: pytest.MonkeyPatch, denied: Path) -> None:
    real = os.scandir

    def scandir(path: Any) -> Any:
        if Path(path) == denied:
            raise PermissionError(13, "Access is denied", str(path))
        return real(path)

    monkeypatch.setattr(temproot.os, "scandir", scandir)


def test_readable_or_missing_shared_folder_is_kept(tmp_path: Path) -> None:
    assert temproot.fallback_temproot(tmp_path, "alice") is None
    (tmp_path / "pytest-of-alice").mkdir()
    assert temproot.fallback_temproot(tmp_path, "alice") is None


def test_unreadable_shared_folder_moves_to_a_private_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deny(monkeypatch, tmp_path / "pytest-of-alice")
    assert temproot.fallback_temproot(tmp_path, "alice") == tmp_path / "dodaios-pytest-alice"


def test_redirect_sets_the_temp_root_only_when_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(temproot.TEMPROOT_ENV, raising=False)
    monkeypatch.setattr(temproot.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(temproot, "_user", lambda: "alice")

    temproot.redirect_if_unreadable(None)
    assert temproot.TEMPROOT_ENV not in os.environ

    _deny(monkeypatch, tmp_path / "pytest-of-alice")
    temproot.redirect_if_unreadable("explicit-basetemp")
    assert temproot.TEMPROOT_ENV not in os.environ

    temproot.redirect_if_unreadable(None)
    target = tmp_path / "dodaios-pytest-alice"
    assert os.environ[temproot.TEMPROOT_ENV] == str(target)
    assert target.is_dir()
