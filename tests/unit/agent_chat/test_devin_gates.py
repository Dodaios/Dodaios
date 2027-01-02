"""Safety gate for project-scoped Devin settings."""

from __future__ import annotations

from pathlib import Path

from dodaios.agent_chat.devin_gates import (
    DevinFolderGateStatus,
    accept_devin_folder_trust,
    check_local_devin_folder,
)
from dodaios.agent_chat.store import AgentChatStore


def _settings(folder: Path, contents: str = '{"tools": ["example"]}') -> Path:
    path = folder / ".devin" / "config.json"
    path.parent.mkdir()
    path.write_text(contents, encoding="utf-8")
    return path


def test_local_devin_requires_an_existing_folder(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")

    missing = check_local_devin_folder(store, "")
    absent = check_local_devin_folder(store, tmp_path / "missing")

    assert missing.status is DevinFolderGateStatus.FOLDER_REQUIRED
    assert absent.status is DevinFolderGateStatus.FOLDER_REQUIRED


def test_local_devin_needs_no_trust_when_the_project_has_no_devin_settings(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")

    gate = check_local_devin_folder(store, tmp_path)

    assert gate.status is DevinFolderGateStatus.READY
    assert gate.settings_digest


def test_local_devin_requires_trust_and_acceptance_binds_the_current_digest(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    _settings(tmp_path)

    pending = check_local_devin_folder(store, tmp_path)
    accepted = accept_devin_folder_trust(store, tmp_path, pending)
    ready = check_local_devin_folder(store, tmp_path)

    assert pending.status is DevinFolderGateStatus.TRUST_REQUIRED
    assert accepted.status is DevinFolderGateStatus.READY
    assert ready.status is DevinFolderGateStatus.READY


def test_settings_change_after_the_prompt_makes_the_answer_stale(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    path = _settings(tmp_path, '{"tools": ["first"]}')
    pending = check_local_devin_folder(store, tmp_path)
    path.write_text('{"tools": ["second"]}', encoding="utf-8")

    result = accept_devin_folder_trust(store, tmp_path, pending)

    assert result.status is DevinFolderGateStatus.TRUST_STALE
    assert store.devin_folder_trust(pending.folder_key) is None


def test_settings_change_after_trust_requires_a_new_acceptance(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    path = _settings(tmp_path, '{"tools": ["first"]}')
    pending = check_local_devin_folder(store, tmp_path)
    assert accept_devin_folder_trust(store, tmp_path, pending).status is DevinFolderGateStatus.READY
    path.write_text('{"tools": ["second"]}', encoding="utf-8")

    renewed = check_local_devin_folder(store, tmp_path)

    assert renewed.status is DevinFolderGateStatus.TRUST_REQUIRED
    assert renewed.settings_digest != pending.settings_digest
