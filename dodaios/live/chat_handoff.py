"""Post-hangup chat handoff helpers for live voice sessions."""

from __future__ import annotations

from typing import Any

from dodaios.core.voice_handoff import InflightVoiceWork, record_post_hangup_result
from dodaios.live.tasks import BackgroundTask
from dodaios.live.tools import take_images

_SKIP_TOOL_NAMES = frozenset({"end_call", "discover_tools", "task_status"})
_SKIP_TOOL_STATUSES = frozenset({"running_in_background", "cancelled", "superseded"})


def handoff_task_to_chat(session: Any, task: BackgroundTask) -> None:
    """Pass an undelivered live background task result to the Dodaios chat."""
    if task.status == "cancelled" or (
        task.cancel_token is not None and task.cancel_token.is_cancelled()
    ):
        return
    tools = getattr(session, "_tools", None)
    if task.obsolete_on_new_request and tools is not None and task.revision != tools.revision:
        return
    receipt = dict(task.result or {}) if isinstance(task.result, dict) else task.result
    if isinstance(receipt, dict):
        take_images(receipt)
    record_post_hangup_result(
        session.session_id,
        InflightVoiceWork(
            work_id=task.task_id,
            tool=task.tool,
            summary=task.summary,
            request_text=task.request_text,
            language=getattr(session, "_conversation_language", ""),
            settled=True,
            status=task.status,
            result=receipt,
            requires_followup=True,
            obsolete_on_new_request=task.obsolete_on_new_request,
        ),
    )


def flush_undelivered_tasks_to_chat(session: Any) -> None:
    """Preserve any finished-but-unspoken task reports before the call closes."""
    pending: list[BackgroundTask] = []
    told = getattr(session, "_task_report_told", None)
    if told is not None:
        pending.append(told)
    pending.extend(getattr(session, "_task_reports", ()))
    for task in pending:
        handoff_task_to_chat(session, task)


def handoff_tool_result_to_chat(
    session: Any,
    call_id: str,
    name: str,
    arguments: dict[str, Any],
    result: dict[str, Any],
) -> None:
    """Forward a tool call that finished after hangup to the Dodaios chat."""
    tools = getattr(session, "_tools", None)
    if (
        tools is None
        or not getattr(tools, "owner_on_line", True)  # not the owner's order to follow up
        or tools.cancel_token.is_cancelled()
        or name in _SKIP_TOOL_NAMES
        or result.get("pending")
        or result.get("status") in _SKIP_TOOL_STATUSES
    ):
        return
    resolved = tools._effect_of(name, arguments)
    receipt = dict(result)
    take_images(receipt)
    record_post_hangup_result(
        session.session_id,
        InflightVoiceWork(
            work_id=f"tool:{call_id}",
            tool=resolved[0],
            summary=tools._task_summary(*resolved),
            request_text=tools.request_text,
            language=getattr(session, "_conversation_language", ""),
            settled=True,
            status="done" if receipt.get("success") else "failed",
            result=receipt,
            requires_followup=True,
        ),
    )


def handoff_subscription_interrupted(
    session: Any,
    identifier: str,
    request_text: str,
    items: list[dict[str, Any]],
    *,
    application_event: bool,
) -> None:
    """Hand off an interrupted subscription reasoning turn to the Dodaios chat."""
    tools = getattr(session, "_tools", None)
    if application_event or tools is None or tools.cancel_token.is_cancelled():
        return
    tool_outputs = [
        item.get("output", "")
        for item in items
        if isinstance(item, dict) and item.get("type") == "function_call_output"
    ]
    record_post_hangup_result(
        session.session_id,
        InflightVoiceWork(
            work_id=f"sub-interrupted:{identifier}",
            tool="subscription_reasoning",
            request_text=request_text,
            language=getattr(session, "_conversation_language", ""),
            settled=True,
            status="interrupted_on_hangup",
            result={"tool_outputs": tool_outputs[-8:]} if tool_outputs else None,
            requires_followup=True,
        ),
    )


def handoff_subscription_reply(
    session: Any,
    identifier: str,
    text: str,
    language: str,
    *,
    application_event: bool,
    revision: int,
) -> None:
    """Forward a finished subscription answer when the user hung up mid-synthesis."""
    tools = getattr(session, "_tools", None)
    if (
        application_event
        or tools is None
        or not text.strip()
        or tools.cancel_token.is_cancelled()
        or revision != tools.revision
    ):
        return
    record_post_hangup_result(
        session.session_id,
        InflightVoiceWork(
            work_id=f"sub-reply:{identifier}",
            tool="subscription_reasoning",
            request_text=tools.request_text or tools.user_text,
            language=language,
            settled=True,
            status="done",
            reply_text=text.strip(),
            requires_followup=False,
        ),
    )


def task_report_current(session: Any, task: BackgroundTask) -> bool:
    """Whether a finished task may still be told on this live connection."""
    tools = getattr(session, "_tools", None)
    return bool(
        session.is_active
        and not session._recovering
        and tools is not None
        and task.epoch == session._wire_epoch
        and not (task.cancel_token is not None and task.cancel_token.is_cancelled())
        and not (task.obsolete_on_new_request and task.revision != tools.revision)
    )


def on_task_finished(session: Any, task: BackgroundTask, log: Any) -> None:
    """Queue a background task's receipt for the next pause, or hand to chat after hangup."""
    if task.status == "cancelled":
        return
    if session._closing:
        handoff_task_to_chat(session, task)
        return
    session._task_reports.append(task)
    if len(session._task_reports) > 16:
        dropped = session._task_reports.pop(0)
        log.warning(
            "Live task report queue full; the receipt of %s stays in the ledger",
            dropped.task_id,
        )
    session._notify_pause()


__all__ = [
    "flush_undelivered_tasks_to_chat",
    "handoff_subscription_interrupted",
    "handoff_subscription_reply",
    "handoff_task_to_chat",
    "handoff_tool_result_to_chat",
    "on_task_finished",
    "task_report_current",
]
