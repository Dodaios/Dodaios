"""Thread features a grid pane already has: fork a conversation, adopt a CLI session.

* **Fork** — a new thread that starts from a copy of an existing one. The
  transcript is copied so the person sees what was said; the CLI's own
  conversation is forked where the vendor has a fork flag (Claude Code:
  ``--resume <id> --fork-session``). Codex' ``fork`` is interactive-only (there
  is no ``exec`` form), so a Codex fork starts a fresh CLI conversation under
  the copied transcript.
* **Adopt** — a thread created on a CLI session that already exists (a grid
  pane's), so the next turn resumes it.

A fork that has not run yet is stored as ``vendor_session = "fork:<source id>"``.
The Claude planner turns it into the fork argv and reports the new id, which
replaces the marker after the first turn.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dodaios.agent_chat.store import AgentChatSession

FORK_PREFIX = "fork:"

#: Runners whose CLI can fork a conversation in a headless turn.
FORKING_RUNNERS = frozenset({"claude-cli"})
#: Runners that resume a conversation by a plain UUID.
_UUID_RUNNERS = frozenset({"claude-cli", "codex-cli"})
_UUID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
#: Event kinds a fork copies: what was said, not what was running.
_COPIED_KINDS = frozenset(
    {
        "user_message",
        "turn_started",
        "turn_finished",
        "assistant_text",
        "reasoning",
        "tool_call",
        "tool_result",
        "subagent_started",
        "subagent_progress",
        "subagent_finished",
    }
)


def split_fork(resume: str | None) -> tuple[str | None, str | None]:
    """``(resume id, fork source)`` for a stored vendor session value."""
    if resume and resume.startswith(FORK_PREFIX):
        return None, resume[len(FORK_PREFIX) :] or None
    return resume, None


def clean_vendor_session(runner: str, raw: str) -> str:
    """A session id the runner can resume, or ``ValueError``."""
    value = (raw or "").strip()
    if not value:
        return ""
    if runner not in _UUID_RUNNERS:
        raise ValueError("Continuing an existing session is supported for Claude Code and Codex.")
    if not _UUID.match(value):
        raise ValueError("That is not a valid session id.")
    return value


#: Notice kinds carried across thread forks and handovers.
_COPIED_NOTICE_KINDS = frozenset({"context_handover", "model_fallback"})


def _copy_whole_turns(svc: Any, source_id: str, target_id: str) -> None:
    """Copy completed turns from ``source_id`` into ``target_id``."""
    events = svc.store.list_events(source_id)
    # Only whole turns: a turn still running (or cut off) in the source would
    # open a phantom turn in the copy.
    done = [i for i, e in enumerate(events) if e.get("kind") == "turn_finished"]
    for event in events[: done[-1] + 1] if done else []:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind in _COPIED_KINDS or (
            kind == "notice" and payload.get("kind") in _COPIED_NOTICE_KINDS
        ):
            svc.store.append_event(
                target_id,
                {
                    "kind": kind,
                    "payload": payload,
                    "ts_ms": event.get("ts_ms"),
                },
            )


def fork_session(
    svc: Any,
    source: AgentChatSession,
    *,
    runner: str,
    cwd: str | None = None,
    title: str = "",
) -> AgentChatSession:
    """A new thread carrying ``source``'s picks, transcript and (when local) conversation."""
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

    copy = svc.store.create_session(
        provider=source.provider,
        model=source.model,
        effort=source.effort,
        speed=source.speed,
        cwd=cwd or source.cwd,
        permission_mode=source.permission_mode,
        # A fork of a thread in Plan builds where its source would.
        build_mode=source.build_mode,
        title=title or source.title,
        surface=source.surface,
        account_id=source.account_id,
        runtime=source.runtime,
        computer_id=source.computer_id,
        cloud_repo=source.cloud_repo,
        cloud_branch=source.cloud_branch,
    )
    _copy_whole_turns(svc, source.session_id, copy.session_id)
    vendor = source.vendor_session or ""
    if vendor and runner in FORKING_RUNNERS and not is_cloud_target(source.computer_id):
        # An unforked source that is itself a pending fork forks its own source.
        _, pending = split_fork(vendor)
        marker = FORK_PREFIX + (pending or vendor)
        updated = svc.store.update_session(copy.session_id, vendor_session=marker)
        return updated or copy
    return svc.store.get_session(copy.session_id) or copy


def _local_folder_for(source: AgentChatSession) -> str:
    """The folder a cloud thread continues in on this computer.

    Its own folder when that exists here; else the connected folder of the
    GitHub repository the cloud worked on; else the folder as stored, which
    the next turn then reports as missing.
    """
    cwd = source.cwd or ""
    if cwd and Path(cwd).is_dir():
        return cwd
    repo = (source.cloud_repo or "").strip().lower()
    if repo:
        from dodaios.agentic_ide import github_clone

        linked = github_clone.linked_folders().get(repo, "")
        if linked and Path(linked).is_dir():
            return linked
    return cwd


def handover_placement(
    source: AgentChatSession, source_runner: str, target_runner: str
) -> tuple[str, str]:
    """``(computer_id, cwd)`` for the agent that takes over ``source``'s context.

    A provider cloud runs only its own provider's agent, so a cloud thread
    handed to another agent moves to that agent's cloud, or to this computer
    when it has none (:func:`~dodaios.agent_chat.runner_cli.cloud.handover_placement`).
    """
    from dodaios.agent_chat.runner_cli.cloud import handover_placement as cloud_placement
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

    placement = cloud_placement(source.computer_id, source_runner, target_runner)
    if is_cloud_target(source.computer_id) and not is_cloud_target(placement):
        return placement, _local_folder_for(source)
    return placement, source.cwd


def handover_session(
    svc: Any,
    source: AgentChatSession,
    *,
    provider: str,
    model: str = "",
    effort: str | None = None,
    speed: str = "",
    permission_mode: str = "",
    build_mode: str = "",
    cwd: str | None = None,
    title: str = "",
    computer_id: str = "",
) -> AgentChatSession:
    """Create a new coding thread on ``(provider, model)`` carrying ``source``'s history.

    ``vendor_session`` is intentionally left empty so the first turn on the new
    thread runs a portable context handover into a fresh native session of the
    target runner. ``computer_id`` is where the new thread runs; a thread that
    stays in a provider cloud keeps the repository and branch it worked on.
    """
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

    in_cloud = is_cloud_target(computer_id)
    copy = svc.create_session(
        computer_id=computer_id,
        cloud_repo=source.cloud_repo if in_cloud else "",
        cloud_branch=source.cloud_branch if in_cloud else "",
        provider=provider,
        model=model,
        effort=effort,
        speed=speed,
        cwd=cwd or source.cwd,
        permission_mode=permission_mode,
        build_mode=build_mode,
        title=title or source.title,
        surface=source.surface,
    )
    _copy_whole_turns(svc, source.session_id, copy.session_id)
    return svc.store.get_session(copy.session_id) or copy
