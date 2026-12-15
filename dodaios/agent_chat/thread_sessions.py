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

#: Runners whose CLI can fork a conversation in a headless turn
#: (Claude Code, plus GLM Coding Plan which drives the same binary).
FORKING_RUNNERS = frozenset({"claude-cli", "glm-cli"})


def fork_capability_for_runner(runner: str) -> dict[str, Any]:
    """Capability descriptor advertised per runner row in the agent-chat catalog.

    Every coding-agent runner supports thread forking:
    * ``"native"`` — CLI has a headless fork flag used when forking a local
      thread at its latest turn; mid-thread forks at an earlier turn use
      portable context handover so later turns never leak in.
    * ``"replay"`` — API runner replays the copied event log directly.
    * ``"handover"`` — CLI and ACP runtimes without a headless fork flag start
      a fresh native session seeded with a portable ``<context_handover>``
      packet from the copied transcript.
    """
    if runner in FORKING_RUNNERS:
        mode = "native"
    elif runner == "api":
        mode = "replay"
    else:
        mode = "handover"
    return {
        "supported": True,
        "mode": mode,
        "native": mode == "native",
        "at_turn": True,
    }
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


def select_fork_events(
    events: list[dict[str, Any]], *, up_to_turn_id: str = ""
) -> tuple[list[dict[str, Any]], bool]:
    """Slice ``events`` up to the target completed turn and report whether it is the latest.

    Returns ``(selected_events, is_latest)``. ``is_latest`` is True only when
    the slice covers every completed turn in ``events`` and no later turn has
    started, so a CLI's native fork flag will never carry unshown later turns.
    """
    done = [i for i, e in enumerate(events) if e.get("kind") == "turn_finished"]
    target = (up_to_turn_id or "").strip()
    if target:
        match = next(
            (
                i
                for i in done
                if str((events[i].get("payload") or {}).get("turn_id") or "") == target
            ),
            None,
        )
        if match is None:
            raise ValueError("Turn not found or not finished yet.")
        cutoff = match
        is_latest = bool(done) and cutoff == done[-1]
    else:
        cutoff = done[-1] if done else -1
        is_latest = True
    if cutoff >= 0 and any(e.get("kind") == "turn_started" for e in events[cutoff + 1 :]):
        is_latest = False
    selected = events[: cutoff + 1] if cutoff >= 0 else []
    return selected, is_latest


def _copy_selected_events(svc: Any, selected: list[dict[str, Any]], target_id: str) -> None:
    """Append the copyable subset of ``selected`` into ``target_id``."""
    for event in selected:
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


def _copy_whole_turns(svc: Any, source_id: str, target_id: str) -> None:
    """Copy completed turns from ``source_id`` into ``target_id``."""
    selected, _ = select_fork_events(svc.store.list_events(source_id))
    _copy_selected_events(svc, selected, target_id)


def fork_session(
    svc: Any,
    source: AgentChatSession,
    *,
    runner: str,
    cwd: str | None = None,
    title: str = "",
    up_to_turn_id: str = "",
    source_running: bool = False,
) -> AgentChatSession:
    """A new thread carrying ``source``'s picks, transcript and (when local) conversation."""
    from dodaios.agent_chat.events import now_ms
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

    selected, is_latest = select_fork_events(
        svc.store.list_events(source.session_id), up_to_turn_id=up_to_turn_id
    )
    if source_running:
        # Never reuse a live CLI session via native fork while a turn is active.
        is_latest = False
    copy = svc.store.create_session(
        provider=source.provider,
        model=source.model,
        effort=source.effort,
        speed="",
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
        forked_from=source.session_id,
    )
    _copy_selected_events(svc, selected, copy.session_id)
    vendor = source.vendor_session or ""
    updates: dict[str, Any] = {
        # Copying historical events rewinds last_message_ms and can inherit
        # started_by from a copied turn-1 author. A newly forked thread is
        # opened by the person now and belongs at the top of its project.
        "last_message_ms": now_ms(),
        "started_by": "",
    }
    if (
        is_latest
        and vendor
        and runner in FORKING_RUNNERS
        and not is_cloud_target(source.computer_id)
    ):
        # An unforked source that is itself a pending fork forks its own source.
        _, pending = split_fork(vendor)
        updates["vendor_session"] = FORK_PREFIX + (pending or vendor)
    updated = svc.store.update_session(copy.session_id, **updates)
    return updated or copy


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
