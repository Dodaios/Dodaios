"""Read-only cloud send checks and local transcript consent."""

from __future__ import annotations

import subprocess
from pathlib import Path

from dodaios.agent_chat.devin_gates import (
    accept_devin_history_choice,
    check_devin_cloud_git,
    check_devin_cloud_history,
)
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return result.stdout.strip()


def test_cloud_git_check_distinguishes_missing_folder_and_no_remote(tmp_path: Path) -> None:
    missing = check_devin_cloud_git(tmp_path / "missing")
    assert missing.folder_missing and missing.requires_consent

    _git(tmp_path, "init", "-b", "main")
    (tmp_path / "tracked.txt").write_text("one", encoding="utf-8")
    _git(tmp_path, "add", "tracked.txt")
    _git(tmp_path, "commit", "-m", "first")
    no_remote = check_devin_cloud_git(tmp_path)
    assert no_remote.no_remote and no_remote.requires_consent
    assert no_remote.digest != missing.digest


def _repository_with_remote(root: Path) -> Path:
    work = root / "work"
    remote = root / "remote.git"
    work.mkdir()
    remote.mkdir()
    _git(remote, "init", "--bare")
    _git(work, "init", "-b", "main")
    _git(work, "remote", "add", "origin", str(remote))
    return work


def test_cloud_git_check_detects_unpushed_commits_and_untracked_files(tmp_path: Path) -> None:
    tmp_path = _repository_with_remote(tmp_path)
    (tmp_path / "tracked.txt").write_text("one", encoding="utf-8")
    _git(tmp_path, "add", "tracked.txt")
    _git(tmp_path, "commit", "-m", "first")
    without_branch = check_devin_cloud_git(tmp_path)
    assert without_branch.branch_missing_on_remote

    _git(tmp_path, "push", "-u", "origin", "main")
    clean = check_devin_cloud_git(tmp_path)
    assert not clean.requires_consent

    (tmp_path / "tracked.txt").write_text("two", encoding="utf-8")
    (tmp_path / "new.txt").write_text("new", encoding="utf-8")
    edited = check_devin_cloud_git(tmp_path)
    assert edited.uncommitted and edited.untracked and edited.requires_consent
    assert edited.digest != clean.digest

    _git(tmp_path, "add", "tracked.txt")
    _git(tmp_path, "commit", "-m", "second")
    (tmp_path / "new.txt").unlink()
    ahead = check_devin_cloud_git(tmp_path)
    assert ahead.unpushed_commits and ahead.requires_consent
    assert ahead.digest != edited.digest


def test_cloud_git_check_does_not_treat_a_local_upstream_as_pushed(tmp_path: Path) -> None:
    work = _repository_with_remote(tmp_path)
    (work / "tracked.txt").write_text("one", encoding="utf-8")
    _git(work, "add", "tracked.txt")
    _git(work, "commit", "-m", "first")
    _git(work, "push", "-u", "origin", "main")
    _git(work, "checkout", "-b", "topic")
    _git(work, "branch", "--set-upstream-to=main")

    check = check_devin_cloud_git(work)

    assert check.branch_missing_on_remote and check.requires_consent


def test_history_choice_is_separate_and_stales_after_another_local_turn(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    store.create_session(
        provider="devin",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="ask",
        session_id="thread",
    )
    first = check_devin_cloud_history(store, "thread")
    assert not first.needs_choice

    store.append_event("thread", make_event("turn_started", {"runner": "devin-cli"}))
    pending = check_devin_cloud_history(store, "thread")
    assert pending.needs_choice
    assert accept_devin_history_choice(store, "thread", pending, "omit")
    accepted = check_devin_cloud_history(store, "thread")
    assert not accepted.needs_choice and accepted.choice == "omit"

    store.append_event("thread", make_event("turn_started", {"runner": "devin-cloud-cli"}))
    assert not check_devin_cloud_history(store, "thread").needs_choice
    store.append_event("thread", make_event("turn_started", {"runner": "codex-cli"}))
    renewed = check_devin_cloud_history(store, "thread")
    assert renewed.needs_choice
    assert not accept_devin_history_choice(store, "thread", pending, "send")
    assert accept_devin_history_choice(store, "thread", renewed, "send")
    assert check_devin_cloud_history(store, "thread").choice == "send"
