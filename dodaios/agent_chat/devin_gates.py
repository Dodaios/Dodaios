"""Closed-by-default gates before a local Devin process may start."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from dodaios.agent_chat.store import AgentChatStore

DEVIN_PROJECT_SETTINGS = (
    ".devin/config.json",
    ".devin/config.local.json",
    ".devin/mcp_config.json",
    ".devin/mcp_config.local.json",
)


class DevinFolderGateStatus(StrEnum):
    """The only states a local Devin turn may receive before process spawn."""

    READY = "ready"
    FOLDER_REQUIRED = "folder_required"
    SETTINGS_UNREADABLE = "settings_unreadable"
    TRUST_REQUIRED = "trust_required"
    TRUST_STALE = "trust_stale"


@dataclass(frozen=True, slots=True)
class DevinFolderGate:
    """A non-secret snapshot of the folder and its trust decision."""

    status: DevinFolderGateStatus
    folder_key: str = ""
    settings_digest: str = ""


@dataclass(frozen=True, slots=True)
class _SettingsSnapshot:
    folder_key: str
    settings_digest: str
    has_settings: bool


class _Digest(Protocol):
    def update(self, data: bytes, /) -> None: ...


def check_local_devin_folder(store: AgentChatStore, cwd: str | Path | None) -> DevinFolderGate:
    """Return the local-folder gate without launching or configuring Devin.

    Project settings are read as bytes so a change is detected even when the
    format is newer than Dodaios. A read error remains closed: its contents
    cannot be presented for trust and must never enable a process.
    """
    snapshot, status = _settings_snapshot(cwd)
    if status is not None:
        return DevinFolderGate(status)
    assert snapshot is not None
    if not snapshot.has_settings:
        return _gate(DevinFolderGateStatus.READY, snapshot)
    trust = store.devin_folder_trust(snapshot.folder_key)
    if trust is not None and trust.settings_digest == snapshot.settings_digest:
        return _gate(DevinFolderGateStatus.READY, snapshot)
    return _gate(DevinFolderGateStatus.TRUST_REQUIRED, snapshot)


def accept_devin_folder_trust(
    store: AgentChatStore, cwd: str | Path | None, presented: DevinFolderGate
) -> DevinFolderGate:
    """Accept a displayed trust request only if the current snapshot matches it."""
    snapshot, status = _settings_snapshot(cwd)
    if status is not None:
        return DevinFolderGate(status)
    assert snapshot is not None
    if (
        presented.status is not DevinFolderGateStatus.TRUST_REQUIRED
        or not snapshot.has_settings
        or snapshot.folder_key != presented.folder_key
        or snapshot.settings_digest != presented.settings_digest
    ):
        return _gate(DevinFolderGateStatus.TRUST_STALE, snapshot)
    store.save_devin_folder_trust(snapshot.folder_key, snapshot.settings_digest)
    return _gate(DevinFolderGateStatus.READY, snapshot)


def _gate(status: DevinFolderGateStatus, snapshot: _SettingsSnapshot) -> DevinFolderGate:
    return DevinFolderGate(status, snapshot.folder_key, snapshot.settings_digest)


def _settings_snapshot(
    cwd: str | Path | None,
) -> tuple[_SettingsSnapshot | None, DevinFolderGateStatus | None]:
    folder = _resolved_folder(cwd)
    if folder is None:
        return None, DevinFolderGateStatus.FOLDER_REQUIRED
    digest = hashlib.sha256()
    has_settings = False
    for relative_name in DEVIN_PROJECT_SETTINGS:
        path = folder / relative_name
        try:
            contents = path.read_bytes()
        except FileNotFoundError:  # An absent optional file is part of the trust digest.
            _digest_part(digest, relative_name, b"absent")
            continue
        except OSError:  # Refuse the turn when settings cannot be presented for trust.
            return None, DevinFolderGateStatus.SETTINGS_UNREADABLE
        has_settings = True
        _digest_part(digest, relative_name, contents)
    normalized = os.path.normcase(os.path.normpath(str(folder)))
    return (
        _SettingsSnapshot(
            folder_key=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            settings_digest=digest.hexdigest(),
            has_settings=has_settings,
        ),
        None,
    )


def _resolved_folder(cwd: str | Path | None) -> Path | None:
    if not cwd:
        return None
    try:
        folder = Path(cwd).resolve(strict=True)
    except (OSError, ValueError):  # An invalid folder is reported as required to the caller.
        return None
    return folder if folder.is_dir() else None


def _digest_part(digest: _Digest, name: str, contents: bytes) -> None:
    encoded_name = name.encode("utf-8")
    digest.update(len(encoded_name).to_bytes(2, "big"))
    digest.update(encoded_name)
    digest.update(len(contents).to_bytes(8, "big"))
    digest.update(contents)
