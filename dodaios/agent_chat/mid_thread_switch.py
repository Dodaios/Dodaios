"""In-place mid-thread runner and model switching for agent-chat sessions.

Allows a coding thread (or society/agent chat) to switch coding-agent runners,
ACP runtimes, or models mid-conversation while preserving the same
``session_id``, working directory / worktree, and event timeline.

When switching across CLI families, the previous CLI's native resume id
(``vendor_session``) is cleared and a portable ``<context_handover>`` packet
is built via :mod:`dodaios.agent_chat.context_handover` and stored as
``pending_handover`` on the session so the next turn starts with full context.
A ``runner_switched`` timeline event records the transition.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from dodaios.agent_chat import context_handover, thread_sessions
from dodaios.agent_chat.catalog import PROVIDER_ROWS, provider_row
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import PLAN_MODES, ladder_key, normalize_permission
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
EXTERNAL_RUNTIME_RUNNERS: frozenset[str] = frozenset()

from dodaios.agent_chat.service import (
    NoSuchSession,
    SessionBusy,
    resolve_runner,
    session_runner,
)
from dodaios.agent_chat.store import AgentChatSession
RUNNER_RUNTIMES: dict[str, str] = {}

log = logging.getLogger(__name__)

RUNNER_SWITCHED_EVENT: str = "runner_switched"


@dataclass(frozen=True, slots=True)
class SwitchResult:
    """Outcome of an in-place mid-thread runner/model switch."""

    session: AgentChatSession
    session_id: str
    from_runner: str
    to_runner: str
    from_provider: str
    to_provider: str
    from_model: str
    to_model: str
    cleared_vendor_session: bool
    carried_messages: int
    pending_handover: str

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable summary for the HTTP API."""
        return {
            "ok": True,
            "session_id": self.session_id,
            "from_runner": self.from_runner,
            "to_runner": self.to_runner,
            "from_provider": self.from_provider,
            "to_provider": self.to_provider,
            "from_model": self.from_model,
            "to_model": self.to_model,
            "carried_messages": self.carried_messages,
            "cleared_vendor_session": self.cleared_vendor_session,
            "session": self.session.to_dict(),
        }


def _current_runner(session: AgentChatSession) -> str:
    """Resolve the session's active runner, including ACP external runtimes."""
    runtime = str(getattr(session, "runtime", "") or "").strip().lower()
    if runtime in EXTERNAL_RUNTIME_RUNNERS:
        return EXTERNAL_RUNTIME_RUNNERS[runtime]
    resolved = session_runner(session)
    if resolved != "unknown":
        return resolved
    row = provider_row(session.provider)
    return row.runner if row is not None else session.provider


def _resolve_target(session: AgentChatSession, target: str) -> tuple[str, str, str]:
    """Map a requested runner id, ACP runtime, or provider id to ``(provider, runner, runtime)``."""
    raw = (target or "").strip().lower()
    if not raw:
        raise ValueError("Target runner is required.")

    # 1. ACP runtime runner id (e.g. from RUNNER_RUNTIMES)
    if raw in RUNNER_RUNTIMES:
        return session.provider, raw, RUNNER_RUNTIMES[raw]

    # 2. ACP runtime name (e.g. value in RUNNER_RUNTIMES)
    for runner_id, runtime_name in RUNNER_RUNTIMES.items():
        if raw == runtime_name:
            return session.provider, runner_id, runtime_name

    # 3. Registered CLI runner id from runner_cli/plans.py
    if raw in CLI_RUNNERS:
        matched = next((r for r in PROVIDER_ROWS if r.runner == raw), None)
        return (matched.id if matched is not None else raw), raw, ""

    # 4. Catalog provider id (CLI-backed or API-backed)
    row = provider_row(raw)
    if row is not None:
        resolved = resolve_runner(row.id, surface=session.surface)
        if resolved == "unknown":
            resolved = row.runner
        return row.id, resolved, ""

    raise ValueError(f"Unsupported runner or provider: {target!r}")


def carried_permissions(
    session: AgentChatSession, from_runner: str, to_runner: str
) -> tuple[str, str]:
    """Map the session's permission_mode and build_mode onto the target runner's ladder."""
    before_ladder = ladder_key(session.surface, from_runner)
    target_ladder = ladder_key(session.surface, to_runner)
    permission = normalize_permission(target_ladder, session.permission_mode, source=before_ladder)
    build = (
        normalize_permission(target_ladder, session.build_mode, source=before_ladder)
        if session.build_mode and permission in PLAN_MODES
        else ""
    )
    if build in PLAN_MODES:
        build = ""
    return permission, build


def _count_carried_messages(history: list[dict[str, Any]]) -> int:
    """Count user and assistant messages carried across the switch."""
    return sum(1 for ev in history if ev.get("kind") in ("user_message", "assistant_text"))


def active_request_index(history: list[dict[str, Any]], turn_id: str) -> int | None:
    """Find the initiating user event, written immediately before its turn starts.

    Queue notices can interleave and later steering is part of the work so far.
    Never remove an earlier turn just because it had the same text.
    """
    if not turn_id:
        return None
    started = False
    for i in reversed(range(len(history))):
        event = history[i]
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind == "turn_started":
            if started or payload.get("turn_id") != turn_id:
                return None
            started = True
        elif kind == "turn_finished":
            return None
        elif started and kind == "user_message" and not payload.get("steered"):
            return i
    return None


def _emit_sync(service: Any, session_id: str, event: dict[str, Any]) -> None:
    """Persist and broadcast an event synchronously through the service."""
    publish = getattr(service, "_publish_event", None)
    if callable(publish):
        publish(session_id, event)
        return
    service.store.append_event(session_id, event)


def switch_session_runner(
    service: Any,
    session_id: str,
    *,
    runner: str,
    model: str = "",
) -> SwitchResult:
    """Switch a session's runner and/or model in place without changing its session id or cwd."""
    is_running = getattr(service, "is_running", None)
    if callable(is_running) and is_running(session_id):
        raise SessionBusy(session_id)
    result = switch_session_runner_internal(
        service.store,
        session_id,
        runner=runner,
        model=model,
        reason="runner_switch",
        publish_event=getattr(service, "_publish_event", None),
    )
    # Manual switch supersedes any previously recorded automatic-failover home runner.
    try:
        from dodaios.agent_chat import provider_failover

        provider_failover.clear_home_runner(session_id)
    except (ImportError, OSError, RuntimeError):
        log.debug("agent chat %s: could not clear failover home runner", session_id, exc_info=True)
    return result


def _switch_update_fields(
    session: Any,
    *,
    from_provider: str,
    to_provider: str,
    to_model: str,
    to_runtime: str,
    permission: str,
    build: str,
    cross_family: bool,
    active_turn_id: str,
    pending_handover: str,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "provider": to_provider,
        "model": to_model,
        "runtime": to_runtime,
        "permission_mode": permission,
        "build_mode": build,
    }
    if not cross_family:
        return fields
    fields["vendor_session"] = ""
    existing_cli_title = str(getattr(session, "cli_title", "") or "")
    if existing_cli_title:
        fields["cli_title"] = existing_cli_title
    # A live failover consumes this packet immediately. Only an idle
    # switch needs to keep it for the next turn.
    fields["pending_handover"] = "" if active_turn_id else pending_handover
    if to_provider != from_provider:
        fields["account_id"] = ""
    return fields


def _switch_session_patch(updated: Any, *, cross_family: bool) -> dict[str, Any]:
    patch: dict[str, Any] = {
        "provider": updated.provider,
        "model": updated.model,
        "runtime": updated.runtime,
        "permission_mode": updated.permission_mode,
        "build_mode": updated.build_mode,
    }
    if cross_family:
        patch["vendor_session"] = ""
        if updated.cli_title:
            patch["cli_title"] = updated.cli_title
    return patch


def switch_session_runner_internal(
    store: Any,
    session_id: str,
    *,
    runner: str,
    model: str = "",
    reason: str = "runner_switch",
    publish_event: Any = None,
    active_turn_id: str = "",
) -> SwitchResult:
    """Switch a session's runner/model in place without checking ``is_running``.

    Used both by :func:`switch_session_runner` (after verifying the session is
    idle) and by automatic cross-provider failover inside a running turn.
    """
    session = store.get_session(session_id)
    if session is None:
        raise NoSuchSession(session_id)

    from_runner = _current_runner(session)
    from_provider = session.provider
    from_model = session.model
    to_provider, to_runner, to_runtime = _resolve_target(session, runner)
    to_model = model.strip()
    if not to_model and to_provider != from_provider:
        target_row = provider_row(to_provider)
        to_model = target_row.default_model if target_row is not None else ""
    elif not to_model and to_runner == from_runner:
        to_model = from_model

    cross_family = from_runner != to_runner
    history = store.list_events(session_id)
    if active_turn_id:
        # Failover sends the *complete* current order outside the budgeted
        # transcript, including any parts absent from the person's bubble.
        index = active_request_index(history, active_turn_id)
        if index is not None:
            history = history[:index] + history[index + 1:]
    carried = _count_carried_messages(history)

    pending_handover = ""
    if cross_family and history and not thread_sessions.has_fork_history(session):
        packet = context_handover.build_handover(
            history,
            to_provider=to_provider,
            to_model=to_model,
            runner=to_runner,
            active_prompt="",
            cwd=session.cwd,
            session_id=session_id,
            reason=reason,
            local=not bool(getattr(session, "computer_id", "")),
        )
        if packet is not None:
            pending_handover = packet.block

    permission, build = carried_permissions(session, from_runner, to_runner)
    fields = _switch_update_fields(
        session,
        from_provider=from_provider,
        to_provider=to_provider,
        to_model=to_model,
        to_runtime=to_runtime,
        permission=permission,
        build=build,
        cross_family=cross_family,
        active_turn_id=active_turn_id,
        pending_handover=pending_handover,
    )

    updated = store.update_session(session_id, **fields)
    if updated is None:
        raise NoSuchSession(session_id)

    def _emit(event: dict[str, Any]) -> None:
        if callable(publish_event):
            publish_event(session_id, event)
        else:
            store.append_event(session_id, event)

    _emit(make_event("session_updated", _switch_session_patch(updated, cross_family=cross_family)))

    switch_payload: dict[str, Any] = {
        "from_runner": from_runner,
        "to_runner": to_runner,
        "from_provider": from_provider,
        "to_provider": to_provider,
        "from_model": from_model,
        "to_model": to_model,
        "carried_messages": carried,
        "reason": reason,
    }
    _emit(make_event(RUNNER_SWITCHED_EVENT, switch_payload))

    log.info(
        "agent chat %s: mid-thread switch (%s) %s (%s) -> %s (%s), carried=%d, cleared_vendor=%s",
        session_id,
        reason,
        from_runner,
        from_model or "default",
        to_runner,
        to_model or "default",
        carried,
        cross_family,
    )
    return SwitchResult(
        session=updated,
        session_id=session_id,
        from_runner=from_runner,
        to_runner=to_runner,
        from_provider=from_provider,
        to_provider=to_provider,
        from_model=from_model,
        to_model=to_model,
        cleared_vendor_session=cross_family,
        carried_messages=carried,
        pending_handover=pending_handover,
    )


__all__ = [
    "RUNNER_SWITCHED_EVENT",
    "SwitchResult",
    "switch_session_runner",
    "switch_session_runner_internal",
]
