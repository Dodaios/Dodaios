"""Shared sub-agent spawn detection and event builders across all coding CLIs.

Every runner translates its CLI's own tool calls into the single agent-chat
vocabulary (``dodaios/agent_chat/events.py``). Keeping the spawn-tool table,
argument normalization, background launch-receipt parsing and event builders in
one place guarantees that every coding agent in the Agentic IDE gets consistent
sub-agent tracking rather than each runner inventing its own subset.
"""

from __future__ import annotations

import json
import re
from typing import Any, Final

from dodaios.agent_chat.events import make_event

#: Tool names that spawn a sub-agent across coding CLIs and ACP runtimes.
#: Kept in sync with ``SPAWN_TOOLS`` in ``src/components/agentic/threads/subagents.ts``.
SPAWN_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "task",
        "agent",
        "spawn_agent",
        "spawnagent",
        "subagent",
        "sub_agent",
        "spawn_subagent",
        "invoke_subagent",
        "create_subagent",
        "call_subagent",
        "subagent_task",
        "launch_agent",
        "dispatch_agent",
        "run_agent",
        "delegate_task",
        "delegate_to_agent",
        "delegate",
        "sessions_spawn",
        "spawn_worker",
        "agent_task",
    }
)

_AGY_CONVERSATION_RE: Final = re.compile(
    r"Created the following subagent:\s*\{.*?\"conversationId\"\s*:\s*\"([^\"]+)\"",
    re.DOTALL | re.IGNORECASE,
)
_GROK_BG_RECEIPT_RE: Final = re.compile(
    r"(?:Subagent started in background|moved to the background).*?subagent_id:\s*([\w-]+)",
    re.DOTALL | re.IGNORECASE,
)
_CLAUDE_BG_RECEIPT_RE: Final = re.compile(
    r"^\s*(?:Async agent launched|agentId:\s*([\w-]+))",
    re.IGNORECASE,
)
_CLAUDE_AGENT_ID_RE: Final = re.compile(r"\bagentId:\s*([\w-]+)", re.IGNORECASE)
_TASK_RESULT_RE: Final = re.compile(r"<task_result>\s*(.*?)\s*</task_result>", re.DOTALL)


def is_spawn_tool(name: str) -> bool:
    """True when ``name`` (with or without MCP/namespace prefix) spawns a sub-agent."""
    raw = str(name or "").strip()
    if not raw:
        return False
    bare = raw.rsplit("__", 1)[-1].rsplit(":", 1)[-1].strip().lower()
    return bare in SPAWN_TOOLS


def _first_str(lowered: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = lowered.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _first_bool(lowered: dict[str, Any], keys: tuple[str, ...]) -> bool:
    return any(bool(lowered.get(key)) for key in keys)


def _assignment_text(lowered: dict[str, Any]) -> str:
    prompt = _first_str(
        lowered, ("prompt", "message", "task", "instructions", "goal", "objective", "input")
    )
    if prompt:
        return prompt
    for key in ("prompt", "message", "items"):
        parts = lowered.get(key)
        if isinstance(parts, list):
            text = "\n".join(
                part["text"]
                for part in parts
                if isinstance(part, dict)
                and part.get("type") in ("text", "input_text")
                and isinstance(part.get("text"), str)
            ).strip()
            if text:
                return text
    return ""


def extract_spawn_meta(tool_input: Any) -> dict[str, Any]:
    """Normalize spawn call arguments across CLIs (case-insensitive)."""
    if not isinstance(tool_input, dict):
        return {
            "description": "",
            "agent_type": "",
            "prompt": "",
            "model": "",
            "background": False,
        }
    lowered = {str(k).strip().lower(): v for k, v in tool_input.items()}
    description = _first_str(
        lowered, ("description", "title", "name", "role", "label", "summary", "subject")
    )
    agent_type = _first_str(
        lowered, ("subagent_type", "agent_type", "typename", "type_name", "agent", "role", "mode")
    )
    if agent_type and agent_type == description and "role" in lowered and "typename" not in lowered:
        agent_type = ""
    prompt = _assignment_text(lowered)
    model = _first_str(lowered, ("model", "model_id", "modelid"))
    background = _first_bool(lowered, ("run_in_background", "background", "async", "detached"))
    return {
        "description": description,
        "agent_type": agent_type,
        "prompt": prompt,
        "model": model,
        "background": background,
    }


def unwrap_tool_text(output: str) -> str:
    """Extract readable text from CLI-wrapped tool outputs (Grok JSON, OpenCode XML)."""
    raw = str(output or "")
    stripped = raw.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
        except ValueError:  # plain-text output that happens to sit in braces stays raw
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("text"), str):
            raw = obj["text"]
    match = _TASK_RESULT_RE.search(raw)
    if match:
        return match.group(1).strip()
    return raw


def parse_launch_receipt(output: str) -> tuple[bool, str]:
    """Return ``(is_receipt, child_id)`` when ``output`` is a background spawn receipt."""
    text = unwrap_tool_text(output)
    if not text.strip():
        return False, ""
    agy = _AGY_CONVERSATION_RE.search(text)
    if agy:
        return True, agy.group(1).strip()
    grok = _GROK_BG_RECEIPT_RE.search(text)
    if grok:
        return True, grok.group(1).strip()
    claude = _CLAUDE_BG_RECEIPT_RE.match(text)
    if claude:
        found = claude.group(1) or ""
        if not found:
            m = _CLAUDE_AGENT_ID_RE.search(text)
            found = m.group(1) if m else ""
        return True, found.strip()
    return False, ""


def make_subagent_started(
    turn_id: str,
    agent_id: str,
    tool_input: Any = None,
    *,
    background: bool | None = None,
    thread_id: str = "",
    task_id: str = "",
    description: str = "",
    agent_type: str = "",
    prompt: str = "",
    model: str = "",
) -> dict[str, Any]:
    """Build a canonical ``subagent_started`` event from normalized spawn metadata."""
    meta = extract_spawn_meta(tool_input)
    payload: dict[str, Any] = {
        "turn_id": turn_id,
        "agent_id": agent_id,
        "description": description or meta["description"],
        "agent_type": agent_type or meta["agent_type"],
        "prompt": prompt or meta["prompt"],
        "background": meta["background"] if background is None else background,
    }
    if thread_id:
        payload["thread_id"] = thread_id
    if task_id:
        payload["task_id"] = task_id
    chosen_model = model or meta["model"]
    if chosen_model:
        payload["model"] = chosen_model
    return make_event("subagent_started", payload)


def make_subagent_finished(
    turn_id: str,
    agent_id: str,
    *,
    is_error: bool = False,
    status: str = "",
    summary: str = "",
    duration_ms: int | None = None,
    tokens: int | None = None,
    tool_uses: int | None = None,
) -> dict[str, Any]:
    """Build a canonical ``subagent_finished`` event."""
    resolved = status or ("failed" if is_error else "done")
    payload: dict[str, Any] = {
        "turn_id": turn_id,
        "agent_id": agent_id,
        "status": resolved,
        "summary": unwrap_tool_text(summary) if summary else "",
    }
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    if tokens is not None:
        payload["tokens"] = tokens
    if tool_uses is not None:
        payload["tool_uses"] = tool_uses
    return make_event("subagent_finished", payload)
