"""What a Devin thread shows before a send, and the answers to its two dialogs.

Reading and answering never start Devin: only the folder, Git and the thread's
stored records are looked at. An answer counts only for exactly what was shown.
"""

from __future__ import annotations

import hashlib
from typing import Any, Final

from dodaios.agent_chat.devin_gates import (
    DevinCloudGitCheck,
    DevinFolderGate,
    DevinFolderGateStatus,
    accept_devin_folder_trust,
    check_devin_cloud_git,
    check_devin_cloud_history,
    check_local_devin_folder,
)
from dodaios.agent_chat.store import AgentChatStore
from dodaios.workspace import devin_cli

_WARNINGS: Final[tuple[tuple[str, str], ...]] = (
    ("folder_missing", "no_folder"),
    ("no_repository", "no_remote"),
    ("no_remote", "no_remote"),
    ("uncommitted", "uncommitted_changes"),
    ("untracked", "untracked_files"),
    ("unpushed_commits", "unpushed_commits"),
    ("branch_missing_on_remote", "branch_not_on_remote"),
    ("unavailable", "check_unavailable"),
)


def thread_state(store: AgentChatStore, session: Any) -> dict[str, Any]:
    """The gates and cloud state of one thread, as the API reports them."""
    state = store.devin_thread_state(session.session_id)
    gate = check_local_devin_folder(store, session.cwd)
    history = check_devin_cloud_history(store, session.session_id)
    ended = bool(state.cloud_end_confirmed_ms)
    may_work = bool(state.cloud_session_id) and not ended
    check = _new_session_check(session, may_work)
    unanswered = (
        check is not None
        and check.requires_consent
        and state.cloud_git_consent_digest != check.digest
    )
    account = devin_cli.auth_status()
    return {
        "mode": state.mode,
        # None when the CLI could not say.
        "signed_in": None if account is None else account.signed_in,
        "folder_trust": {
            "required": gate.status is DevinFolderGateStatus.TRUST_REQUIRED,
            "settings_digest": _folder_token(gate),
        },
        "cloud": {
            "session_id": state.cloud_session_id,
            "url": state.cloud_url,
            "end_confirmed": ended,
            "may_still_be_working": may_work,
            "history_choice": history.choice,
            "history_decided_through_seq": history.through_seq,
            "history_choice_required": history.needs_choice,
            "repository_warnings": _warnings(check),
            "repository_check_digest": _digest(check),
            "send_confirmation_required": history.needs_choice or unanswered,
        },
    }


def trust_folder(store: AgentChatStore, session: Any, shown: str) -> bool:
    """Trust the settings the person was shown; False when they have changed."""
    gate = check_local_devin_folder(store, session.cwd)
    if _folder_token(gate) != shown:
        return False
    if gate.status is DevinFolderGateStatus.READY:
        return True  # already trusted, or nothing to trust: a repeat is harmless
    accepted = accept_devin_folder_trust(store, session.cwd, gate)
    return accepted.status is DevinFolderGateStatus.READY


def record_cloud_consent(
    store: AgentChatStore,
    session: Any,
    *,
    history_choice: str,
    through_seq: int,
    warnings: list[str],
    check_digest: str,
) -> int | None:
    """Record the send dialog's answer; None when what it showed is out of date."""
    state = store.devin_thread_state(session.session_id)
    may_work = bool(state.cloud_session_id) and not state.cloud_end_confirmed_ms
    check = _new_session_check(session, may_work)
    history = check_devin_cloud_history(store, session.session_id)
    if (
        through_seq != history.through_seq
        or check_digest != _digest(check)
        or sorted(warnings) != sorted(_warnings(check))
    ):
        return None
    store.save_devin_thread_state(
        session.session_id,
        history_choice=history_choice,
        history_decided_through_seq=history.through_seq,
        cloud_git_consent_digest=None if check is None else check.digest,
    )
    return history.through_seq


def _new_session_check(session: Any, may_work: bool) -> DevinCloudGitCheck | None:
    """Git facts only matter before a new cloud session starts."""
    if session.provider != "devin-cloud" or may_work:
        return None
    return check_devin_cloud_git(session.cwd)


def _warnings(check: DevinCloudGitCheck | None) -> list[str]:
    if check is None:
        return []
    return list(dict.fromkeys(name for field, name in _WARNINGS if getattr(check, field)))


def _digest(check: DevinCloudGitCheck | None) -> str:
    return check.digest if check is not None else hashlib.sha256(b"no-new-session").hexdigest()


def _folder_token(gate: DevinFolderGate) -> str:
    """Names one folder's settings, so an answer cannot carry to another folder."""
    shown = f"{gate.folder_key}:{gate.settings_digest}"
    return hashlib.sha256(shown.encode("utf-8")).hexdigest()
