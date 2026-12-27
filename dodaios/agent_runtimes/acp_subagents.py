"""Sub-agent routing helpers for Agent Client Protocol (ACP) turns.

Supports:
* Devin CLI ``_meta["cognition.ai/subagent_context"]`` and Fusion Sidekick ``sk::`` calls.
* Antigravity ``agy acp`` ``/swarm`` worker tool calls prefixed ``<childConvId>:<callId>``
  or ``...:tool:<childConvId>:<callId>``.
* Batch ``invoke_subagent(Subagents=[...])`` and ``swarm(action="add" | "kill" | "title")``.
"""

from __future__ import annotations

import re
from typing import Any, Final

_SWARM_TOOL_PREFIX_RE: Final = re.compile(
    r"(?:^|:tool:)([0-9a-fA-F-]{8,64}|[A-Za-z0-9_.-]{6,64}):([^:]+)$"
)
_TERMINAL_DONE: Final = frozenset({"completed", "complete", "done", "succeeded", "success"})
_TERMINAL_FAILED: Final = frozenset({"failed", "failure", "error", "errored"})
_TERMINAL_STOPPED: Final = frozenset({"cancelled", "canceled", "stopped", "killed", "aborted"})


def acp_terminal_status(raw: str) -> str:
    """Map an ACP sub-agent status string to ``done`` | ``failed`` | ``stopped``, or ``""``."""
    word = str(raw or "").strip().lower()
    if word in _TERMINAL_DONE:
        return "done"
    if word in _TERMINAL_FAILED:
        return "failed"
    if word in _TERMINAL_STOPPED:
        return "stopped"
    return ""


def _cognition_context(update: dict[str, Any]) -> dict[str, Any] | None:
    meta = update.get("_meta")
    if isinstance(meta, dict):
        ctx = meta.get("cognition.ai/subagent_context") or meta.get("subagent_context")
        if isinstance(ctx, dict):
            return ctx
    direct = update.get("subagentContext") or update.get("subagent_context")
    return direct if isinstance(direct, dict) else None


def _pick(mapping: dict[str, Any], *keys: str) -> str:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _normalized_cognition_ctx(
    ctx: dict[str, Any], child_threads: dict[str, str]
) -> tuple[str, dict[str, Any]]:
    raw_id = _pick(ctx, "subagentId", "subagent_id", "agentId", "agent_id")
    owner = child_threads.get(raw_id) or raw_id
    parent = _pick(ctx, "parentAgentId", "parent_agent_id")
    if parent:
        parent = child_threads.get(parent) or parent
    info = {
        "thread_id": raw_id,
        "parent_agent_id": parent,
        "description": _pick(ctx, "title", "description", "name"),
        "agent_type": _pick(ctx, "profile", "role", "type"),
        "model": _pick(ctx, "model"),
        "group": _pick(ctx, "group", "team"),
        "status": _pick(ctx, "status"),
        "summary": _pick(ctx, "summary"),
    }
    return owner, info


def extract_acp_subagent_owner(
    update: dict[str, Any],
    child_threads: dict[str, str],
    child_tool_owners: dict[str, str],
) -> tuple[str, dict[str, Any] | None]:
    """Return ``(agent_id, context_info)`` when an ACP update belongs to a child sub-agent."""
    ctx = _cognition_context(update)
    if ctx is not None:
        owner, info = _normalized_cognition_ctx(ctx, child_threads)
        if owner:
            return owner, info
    call_id = str(update.get("toolCallId") or "")
    if not call_id:
        return "", None
    if call_id in child_tool_owners:
        return child_tool_owners[call_id], None
    if call_id.startswith("sk::"):
        return "devin-sidekick", {
            "thread_id": "",
            "parent_agent_id": "",
            "description": "Sidekick",
            "agent_type": "sidekick",
            "model": "",
            "group": "Sidekick",
            "status": "",
            "summary": "",
        }
    if ":" in call_id:
        head = call_id.split(":", 1)[0]
        if head in child_threads:
            return child_threads[head], None
        match = _SWARM_TOOL_PREFIX_RE.search(call_id)
        if match:
            conv_id = match.group(1)
            if conv_id in child_threads:
                return child_threads[conv_id], None
            if ":tool:" in call_id:
                return f"swarm:{conv_id}", {
                    "thread_id": conv_id,
                    "parent_agent_id": "",
                    "description": conv_id[:12],
                    "agent_type": "swarm",
                    "model": "",
                    "group": "Swarm",
                    "status": "",
                    "summary": "",
                }
    return "", None
