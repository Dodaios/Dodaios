"""Closed-by-default gates before a local Devin process may start."""

from __future__ import annotations

import hashlib
import json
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


@dataclass(frozen=True, slots=True)
class DevinCloudGitCheck:
    """Facts shown before a new Cloud session, without file names or contents."""

    digest: str
    folder_missing: bool = False
    no_repository: bool = False
    no_remote: bool = False
    branch_missing_on_remote: bool = False
    unpushed_commits: bool = False
    uncommitted: bool = False
    untracked: bool = False
    unavailable: bool = False

    @property
    def requires_consent(self) -> bool:
        return any(
            (
                self.folder_missing,
                self.no_repository,
                self.no_remote,
                self.branch_missing_on_remote,
                self.unpushed_commits,
                self.uncommitted,
                self.untracked,
                self.unavailable,
            )
        )


def check_devin_cloud_git(cwd: str | Path | None) -> DevinCloudGitCheck:
    """Read local Git facts without fetching or changing the index."""
    from dodaios.agentic_ide import git_local

    folder = _resolved_folder(cwd)
    if folder is None:
        return DevinCloudGitCheck(digest=_git_digest("missing"), folder_missing=True)
    folder_key = hashlib.sha256(os.path.normcase(str(folder)).encode("utf-8")).hexdigest()
    status = git_local.run_git(
        ["status", "--porcelain=v2", "--branch", "--untracked-files=normal"], folder
    )
    if status is None:
        return DevinCloudGitCheck(digest=_git_digest(folder_key, "unavailable"), unavailable=True)
    if status.returncode != 0:
        return DevinCloudGitCheck(
            digest=_git_digest(folder_key, "no-repository"), no_repository=True
        )
    remote = git_local.run_git(["remote"], folder)
    if remote is None or remote.returncode != 0:
        return DevinCloudGitCheck(
            digest=_git_digest(folder_key, status.stdout, "remote-unavailable"),
            unavailable=True,
        )
    has_remote = bool(remote.stdout.strip())
    tracking = _remote_tracking(folder) if has_remote else None
    if tracking is not None and tracking.ahead is None:
        return DevinCloudGitCheck(
            digest=_git_digest(folder_key, status.stdout, remote.stdout, "ahead-unavailable"),
            unavailable=True,
        )
    upstream = tracking.upstream if tracking is not None else ""
    ahead = tracking.ahead if tracking is not None else None
    lines = status.stdout.splitlines()
    return DevinCloudGitCheck(
        digest=_git_digest(folder_key, status.stdout, remote.stdout, upstream, str(ahead or 0)),
        no_remote=not has_remote,
        branch_missing_on_remote=has_remote and tracking is None,
        unpushed_commits=bool(ahead),
        uncommitted=any(line.startswith(("1 ", "2 ", "u ")) for line in lines),
        untracked=any(line.startswith("? ") for line in lines),
    )


@dataclass(frozen=True, slots=True)
class _RemoteTracking:
    upstream: str
    #: Commits the remote-tracking ref lacks; None when Git could not count them.
    ahead: int | None


def _remote_tracking(folder: Path) -> _RemoteTracking | None:
    """The current branch's remote-tracking ref; None when it has none.

    A branch may track another local branch, which says nothing about the remote.
    """
    from dodaios.agentic_ide import git_local

    upstream = git_local.run_git(["rev-parse", "--symbolic-full-name", "@{upstream}"], folder)
    if (
        upstream is None
        or upstream.returncode != 0
        or not upstream.stdout.startswith("refs/remotes/")
    ):
        return None
    counted = git_local.run_git(["rev-list", "--count", "@{upstream}..HEAD"], folder)
    if counted is None or counted.returncode != 0:
        return _RemoteTracking(upstream.stdout, None)
    return _RemoteTracking(upstream.stdout, int(counted.stdout.strip() or "0"))


def _git_digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DevinCloudHistoryCheck:
    """The local-turn boundary for sending or omitting thread history."""

    through_seq: int
    needs_choice: bool
    choice: str


def check_devin_cloud_history(store: AgentChatStore, session_id: str) -> DevinCloudHistoryCheck:
    """Ask again only after a new local turn, independent of the Git check."""
    state = store.devin_thread_state(session_id)
    local_seq = max(
        (
            int(event.get("seq") or 0)
            for event in store.list_events(session_id)
            if event.get("kind") == "turn_started"
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("runner") != "devin-cloud-cli"
        ),
        default=0,
    )
    needs_choice = bool(
        local_seq
        and (
            state.history_choice not in {"send", "omit"}
            or local_seq > state.history_decided_through_seq
        )
    )
    return DevinCloudHistoryCheck(
        through_seq=local_seq,
        needs_choice=needs_choice,
        choice="" if needs_choice else state.history_choice,
    )


def accept_devin_history_choice(
    store: AgentChatStore, session_id: str, presented: DevinCloudHistoryCheck, choice: str
) -> bool:
    """Persist a choice only for the local-turn boundary the person saw."""
    current = check_devin_cloud_history(store, session_id)
    if not current.needs_choice or current != presented or choice not in {"send", "omit"}:
        return False
    store.save_devin_thread_state(
        session_id,
        history_choice=choice,
        history_decided_through_seq=current.through_seq,
    )
    return True
