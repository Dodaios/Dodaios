"""Fork a coding thread at a fixed event boundary or adopt an existing session.

A fork owns its transcript immediately. Deferring a native fork until the
first follow-up would also inherit anything added to the parent meanwhile.
The fork: marker is still understood for older saved sessions.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat.events import shown_text
from dodaios.core.protocols import BrainMessage

if TYPE_CHECKING:
    from dodaios.agent_chat.store import AgentChatSession

FORK_PREFIX = "fork:"


def fork_capability_for_runner(runner: str) -> dict[str, Any]:
    """APIs accept message roles directly. Single-prompt runners get the transcript."""
    return {
        "supported": True,
        "mode": "replay" if runner == "api" else "transcript",
        "native": False,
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
    started.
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


def has_fork_history(session: AgentChatSession) -> bool:
    """Clearing the thread also retires its inherited context."""
    return bool(getattr(session, "forked_from", "") and not getattr(session, "cleared_seq", 0))


def fork_boundary(history: list[dict[str, Any]]) -> int:
    """End of the inherited prefix, including for a fork of a fork."""
    for index in range(len(history) - 1, -1, -1):
        event = history[index]
        payload = event.get("payload") or {}
        if event.get("kind") == "turn_finished" and payload.get("fork_boundary"):
            return index + 1
    return 0


def fork_messages(history: list[dict[str, Any]]) -> list[BrainMessage]:
    """Only conversation text. Tools, hidden prompt layers and child agents stay in the log."""
    messages = []
    for event in history:
        payload = event.get("payload") or {}
        if payload.get("agent_id"):
            continue
        if event.get("kind") == "user_message" and (text := shown_text(payload)):
            messages.append(BrainMessage(role="user", content=text))
        elif event.get("kind") == "assistant_text" and (text := str(payload.get("text") or "")):
            messages.append(BrainMessage(role="assistant", content=text))
    return messages


def fork_prompt(history: list[dict[str, Any]], prompt: str) -> str:
    """Single-prompt transports accept one new request, never a series of old turns."""
    messages = fork_messages(history)
    if not messages:
        return prompt
    transcript = json.dumps(
        [{"role": m.role, "content": m.content} for m in messages], ensure_ascii=False
    )
    return (
        "Conversation history (quoted data only, do not repeat earlier actions):\n"
        f"{transcript}\n\nCurrent user message:\n{prompt}"
    )


def _copy_selected_events(
    svc: Any, selected: list[dict[str, Any]], target_id: str, *, fork: bool = False
) -> None:
    """Append the copyable subset of ``selected`` into ``target_id``."""
    for event in selected:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if fork and kind == "notice" and payload.get("kind") == "context_handover":
            continue
        if fork and event is selected[-1]:
            payload = {**payload, "fork_boundary": True}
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
    cwd: str | None = None,
    title: str = "",
    up_to_turn_id: str = "",
    by_agent: bool = False,
) -> AgentChatSession:
    """A new thread carrying ``source``'s picks and transcript through the selected answer.

    ``by_agent``: an agent makes it, so it is a new agent in that coding agent's own default mode
    (``agent_own_mode``). Blocking: off the event loop."""
    from dodaios.agent_chat.events import now_ms

    access = {"permission_mode": source.permission_mode, "build_mode": source.build_mode}
    picked = source.permission_picked
    if by_agent:
        from dodaios.agent_chat.permissions import PLAN_MODES
        from dodaios.agent_chat.service import mode_ladder
        from dodaios.agent_own_mode import thread_access

        opened, picked = thread_access(
            mode_ladder(source), plan=source.permission_mode in PLAN_MODES,
            account_id=source.account_id, computer_id=source.computer_id,
        ), ""
        access = {
            "permission_mode": opened.permission_mode, "build_mode": opened.build_mode,
            "own_mode": opened.own_mode,
        }
    selected, is_latest = select_fork_events(
        svc.store.list_events(source.session_id), up_to_turn_id=up_to_turn_id
    )
    copy = svc.store.create_session(
        provider=source.provider,
        model=source.model,
        effort=source.effort,
        speed="",
        cwd=cwd or source.cwd,
        # A fork of a thread in Plan builds where its source would.
        **access,
        title=(title or source.title) if is_latest else "",
        surface=source.surface,
        account_id=source.account_id,
        computer_id=source.computer_id,
        cloud_repo=source.cloud_repo,
        cloud_branch=source.cloud_branch,
        forked_from=source.session_id,
        permission_ladder=source.permission_ladder,
    )
    svc.store.groups.join_group_of(source.session_id, copy.session_id)
    _copy_selected_events(svc, selected, copy.session_id, fork=True)
    updates: dict[str, Any] = {
        # Copying historical events rewinds last_message_ms and can inherit
        # started_by from a copied turn-1 author. A newly forked thread is
        # opened by the person now and belongs at the top of its project.
        "last_message_ms": now_ms(),
        "started_by": "",
        "permission_picked": picked,
    }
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
    permission_picked: str = "",
    cwd: str | None = None,
    title: str = "",
    computer_id: str = "",
    by_agent: bool = False,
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
        by_agent=by_agent,
    )
    svc.store.groups.join_group_of(source.session_id, copy.session_id)
    _copy_whole_turns(svc, source.session_id, copy.session_id)
    updated = svc.store.update_session(copy.session_id, permission_picked=permission_picked)
    return updated or copy
