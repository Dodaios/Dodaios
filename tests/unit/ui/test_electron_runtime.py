"""Unit tests for Electron desktop shell runtime discovery and selection."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from dodaios.ui import electron_runtime as rt


def _make_fake_binary(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho v45.6.1\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def test_env_var_executable_wins_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = _make_fake_binary(tmp_path / "custom-electron")
    monkeypatch.setenv(rt.BIN_ENV_VAR, str(custom))
    assert rt.find_electron_executable(tmp_path) == custom.resolve()


def test_managed_data_dir_binary_discovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(rt.BIN_ENV_VAR, raising=False)
    monkeypatch.setattr(rt, "shell_source_dir", lambda: tmp_path / "no-source-shell")
    monkeypatch.setattr(rt.shutil, "which", lambda _name, **_kw: None)

    managed_root = rt.managed_electron_root(tmp_path)
    binary = _make_fake_binary(rt._platform_electron_candidates(managed_root)[0])
    assert rt.find_electron_executable(tmp_path) == binary.resolve()


def test_resolve_desktop_shell_respects_override_and_auto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(rt.SHELL_ENV_VAR, raising=False)
    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: None)
    assert rt.resolve_desktop_shell(tmp_path) == "pywebview"

    fake_bin = tmp_path / "electron"
    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: fake_bin)
    assert rt.resolve_desktop_shell(tmp_path) == "electron"

    monkeypatch.setenv(rt.SHELL_ENV_VAR, "pywebview")
    assert rt.resolve_desktop_shell(tmp_path) == "pywebview"

    monkeypatch.setenv(rt.SHELL_ENV_VAR, "electron")
    assert rt.resolve_desktop_shell(tmp_path) == "electron"


def test_install_snapshot_reports_runtime_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(rt.SHELL_ENV_VAR, raising=False)
    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: None)
    snap = rt.install_snapshot(tmp_path)
    assert snap["electron_available"] is False
    assert snap["electron_path"] == ""
    assert snap["engine"] == "pywebview"
    assert snap["running"] is False
