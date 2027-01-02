"""Tests for the debounced shared-export trigger (SDD-AGENT-MEMORY-002)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from dodaios.memory.vault import export_hook


@pytest.fixture
def hook_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Point the hook at a fake memory.ps1 and capture export runs."""
    fake_ps1 = tmp_path / "memory.ps1"
    fake_ps1.write_text("", encoding="utf-8")
    monkeypatch.setattr(export_hook, "_MEMORY_PS1", fake_ps1)
    monkeypatch.setattr(export_hook, "_DEBOUNCE_SECONDS", 0.01)
    monkeypatch.setattr(export_hook, "_timer", None)
    calls: list[Path] = []
    monkeypatch.setattr(export_hook, "_run_export", calls.append)
    return calls


def test_memory_db_never_schedules(hook_env: list[Path]) -> None:
    export_hook.notify_vault_changed(":memory:")
    time.sleep(0.05)
    assert hook_env == []


def test_missing_runtime_never_schedules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_hook, "_MEMORY_PS1", tmp_path / "absent.ps1")
    monkeypatch.setattr(export_hook, "_timer", None)
    export_hook.notify_vault_changed(tmp_path / "data" / "memory" / "vault.db")
    time.sleep(0.05)
    assert export_hook._timer is None


def test_write_schedules_one_debounced_export(hook_env: list[Path], tmp_path: Path) -> None:
    db = tmp_path / "data" / "memory" / "vault.db"
    export_hook.notify_vault_changed(db)
    export_hook.notify_vault_changed(db)
    export_hook.notify_vault_changed(db)
    deadline = time.monotonic() + 2
    while not hook_env and time.monotonic() < deadline:
        time.sleep(0.01)
    assert hook_env == [tmp_path / "data"]
