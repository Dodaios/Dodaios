"""Thread launch-option resolution and placement helpers for ``WorkspaceOrchestrator``."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

from dodaios.agent_chat.launch_models import (
    LaunchModelError,
    infer_cloud_cli,
    is_cloud_phrase,
    resolve_account,
    resolve_cloud_repo,
    resolve_computer,
    resolve_effort,
    resolve_permission_mode,
)
from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

_LOCAL_COMPUTER_WORDS: frozenset[str] = frozenset(
    {
        "local",
        "localhost",
        "this computer",
        "this machine",
        "this pc",
        "here",
        "lokal",
        "dieser computer",
        "dieser rechner",
        "hier",
    }
)


def is_remote_ssh_request(computer_raw: str) -> bool:
    """Whether ``computer_raw`` targets a paired SSH computer (neither local nor cloud)."""
    text = (computer_raw or "").strip()
    if not text or is_cloud_phrase(text):
        return False
    return text.casefold() not in _LOCAL_COMPUTER_WORDS


def raw_computer(entry: dict[str, Any], args: dict[str, Any]) -> str:
    """Read the computer target from ``entry`` or ``args`` (accepting ``computer_id``)."""
    return str(
        entry.get("computer")
        or entry.get("computer_id")
        or args.get("computer")
        or args.get("computer_id")
        or ""
    ).strip()


def raw_account(entry: dict[str, Any], args: dict[str, Any]) -> str:
    """Read the account target from ``entry`` or ``args`` (accepting ``account_id``)."""
    return str(
        entry.get("account")
        or entry.get("account_id")
        or args.get("account")
        or args.get("account_id")
        or ""
    ).strip()


def infer_cli_and_remote(
    entry: dict[str, Any], args: dict[str, Any], picks: dict[str, str],
) -> tuple[str, str, bool]:
    """Return ``(spoken_cli, computer_raw, is_remote_ssh)`` before provider lookup."""
    spoken = str(entry.get("cli") or args.get("cli") or "").strip()
    computer_raw = raw_computer(entry, args)
    cloud_repo_raw = str(entry.get("cloud_repo") or args.get("cloud_repo") or "").strip()
    cloud_branch_raw = str(entry.get("cloud_branch") or args.get("cloud_branch") or "").strip()
    if not computer_raw and (cloud_repo_raw or cloud_branch_raw):
        computer_raw = "cloud"
    if not spoken and not picks["model"] and computer_raw:
        inferred = infer_cloud_cli(computer_raw)
        if inferred:
            spoken = inferred
    return spoken, computer_raw, is_remote_ssh_request(computer_raw)


def resolve_group_options(
    entry: dict[str, Any],
    args: dict[str, Any],
    *,
    row: Any,
    picks: dict[str, str],
    computer_raw: str,
    folder: str,
    live: dict[str, list[dict[str, Any]]] | None,
) -> dict[str, Any] | None:
    """Populate resolved launch options into ``picks``; return a refusal receipt on error."""
    cloud_repo_raw = str(entry.get("cloud_repo") or args.get("cloud_repo") or "").strip()
    cloud_branch_raw = str(entry.get("cloud_branch") or args.get("cloud_branch") or "").strip()
    permission_raw = str(
        entry.get("permission_mode") or args.get("permission_mode") or ""
    ).strip()
    account_raw = raw_account(entry, args)
    try:
        if picks["effort"]:
            picks["effort"] = resolve_effort(
                picks["effort"], row=row, model=picks["model"], cwd=folder, live=live,
            )
        computer_id = resolve_computer(computer_raw, row=row, runner=row.runner)
        if computer_id:
            picks["computer_id"] = computer_id
        cloud_repo = resolve_cloud_repo(cloud_repo_raw, computer_id=computer_id, cwd=folder)
        if cloud_repo:
            picks["cloud_repo"] = cloud_repo
        if is_cloud_target(computer_id) and cloud_branch_raw:
            picks["cloud_branch"] = cloud_branch_raw
        if permission_raw:
            perm, build = resolve_permission_mode(permission_raw, runner=row.runner)
            picks["permission_mode"] = perm
            if build:
                picks["build_mode"] = build
        if account_raw:
            account_id = resolve_account(account_raw, row=row)
            if account_id:
                picks["account_id"] = account_id
    except LaunchModelError as exc:
        log.debug("thread_launch: option refused (%s): %s", exc.kind, exc)
        return exc.receipt()
    return None


def remote_folder_override(args: dict[str, Any], given: str) -> str | None:
    """Accept an absolute remote path on a paired SSH computer without local existence."""
    if not given:
        return None
    computer_raw = raw_computer(args, args)
    if is_remote_ssh_request(computer_raw) and (given.startswith("/") or Path(given).is_absolute()):
        return given
    return None


def cloud_fallback_folder(args: dict[str, Any], project_ref: str, workspace_ref: str) -> str | None:
    """Fallback folder when launching a cloud thread with ``cloud_repo`` and no local project."""
    cloud_repo_raw = str(args.get("cloud_repo") or "").strip()
    computer_raw = raw_computer(args, args)
    is_cloud = is_cloud_phrase(computer_raw) or bool(cloud_repo_raw)
    if not (is_cloud and cloud_repo_raw and not project_ref and not workspace_ref):
        return None
    from dodaios.agentic_ide import github_clone

    folders = github_clone.linked_folders()
    match = folders.get(cloud_repo_raw.lower())
    if match and Path(match).is_dir():
        return str(Path(match))
    return str(Path.home())


def resolve_explicit_folder(
    args: dict[str, Any], given: str, graph: dict[str, Any], place: dict[str, Any],
) -> dict[str, Any]:
    """Resolve an explicit ``folder`` argument for local or remote SSH threads."""
    remote_folder = remote_folder_override(args, given)
    if remote_folder is not None:
        return {**place, "folder": remote_folder}
    path = Path(given).expanduser()
    if not path.is_absolute() or not path.is_dir():
        return {
            "status": "needs_clarification",
            "kind": "folder",
            "reason": (
                f"The folder {given} does not exist. Give an absolute path or a "
                "known project; create a new folder first (find-app-action "
                "'create folder')."
            ),
            "candidates": [
                {"project": p["name"], "folder": p["path"]} for p in graph["projects"]
            ],
        }
    return {**place, "folder": str(path.resolve())}


def worktree_for_thread(folder: str, label: str, picks: dict[str, str]) -> Any:
    """Allocate a local git worktree only for local threads (never cloud or SSH)."""
    if picks.get("computer_id"):
        return None
    from dodaios.orchestrator.verification import workdir

    return workdir.for_new_thread(folder, label)


def ensure_local_project(folder: str, ensure_fn: Any) -> Any:
    """Register ``folder`` as a project only when it exists on this machine."""
    return ensure_fn(folder) if folder and Path(folder).is_dir() else None


def needs_local_runner_check(picks: dict[str, str]) -> bool:
    """Remote SSH threads run on the remote host and do not need a local CLI install."""
    computer_id = picks.get("computer_id", "")
    return not (computer_id and not is_cloud_target(computer_id))
