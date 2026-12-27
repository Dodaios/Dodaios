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
        "run_subagent",
        "subagent_task",
        "launch_agent",
        "dispatch_agent",
        "run_agent",
        "create_agent",
        "delegate_task",
        "delegate_to_agent",
        "delegate",
        "sessions_spawn",
        "spawn_worker",
        "agent_task",
        "subtask",
        "spawn_teammate",
        "team_spawn",
        "swarm",
        "workflow",
        "run_workflow",
    }
)

#: Shared sub-agent tracking capability contract across EVERY coding-agent runner
#: (``CLI_RUNNERS`` in ``runner_cli/plans.py``, ACP runtimes, ``api``, and ``brain``).
#: Routes and the Agentic IDE UI gate on this contract instead of hardcoding CLI names.
SUBAGENT_CAPABILITIES: Final[dict[str, dict[str, Any]]] = {
    "claude-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": True,
        "disk_discovery": True,
        "workflows": ("subagents", "ultracode_workflows", "agent_teams"),
        "max_depth": 4,
        "limits": (
            "Headless stream-json runs teammates as local agents; Ultra Code dynamic workflow "
            "steps report via task events and subagent JSONL transcripts."
        ),
    },
    "glm-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": True,
        "disk_discovery": True,
        "workflows": ("subagents",),
        "max_depth": 4,
        "limits": (
            "Uses the Claude Code stream protocol and subagent JSONL logs; Ultra Code dynamic "
            "workflows are not offered on the Z.ai GLM endpoint."
        ),
    },
    "codex-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": False,
        "disk_discovery": True,
        "workflows": ("subagents", "multi_agent_v2"),
        "max_depth": 4,
        "limits": (
            "codex exec --json does not stream child steps inline (and multi_agent_v2 omits "
            "spawn_agent stdout items); inner steps load from rollout JSONL files, and encrypted "
            "prompts cannot be decoded locally."
        ),
    },
    "agy-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": True,
        "disk_discovery": True,
        "workflows": ("subagents", "batch_subagents", "swarm"),
        "max_depth": 4,
        "limits": (
            "ACP streams child tool calls and /swarm workers live alongside local brain "
            "transcripts; remote cloud swarm workers appear once synced locally, and headless "
            "print mode cannot open the interactive /swarm board."
        ),
    },
    "grok-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": False,
        "disk_discovery": True,
        "workflows": ("subagents", "parallel_wait"),
        "max_depth": 4,
        "limits": (
            "streaming-messages-json reports spawn calls and TaskOutput wait results only; "
            "inner child steps load from $GROK_HOME/sessions subagent transcripts."
        ),
    },
    "opencode-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": False,
        "disk_discovery": True,
        "workflows": ("subagents", "nested_tasks"),
        "max_depth": 4,
        "limits": (
            "opencode run --format json streams parent task calls only; inner child steps load "
            "from opencode.db SQLite sessions, and parent cost totals exclude child spend."
        ),
    },
    "kimi-cli": {
        "supported": True,
        "mode": "stream_and_disk",
        "live_steps": False,
        "disk_discovery": True,
        "workflows": ("subagents",),
        "max_depth": 1,
        "limits": (
            "stream-json reports spawn calls only; inner steps load from ~/.kimi-code per-agent "
            "wire.jsonl logs (legacy ~/.kimi flat logs have no per-agent files), and Kimi limits "
            "subagents to nesting depth 1."
        ),
    },
    "devin-cli": {
        "supported": True,
        "mode": "stream",
        "live_steps": True,
        "disk_discovery": False,
        "workflows": ("subagents", "sidekick"),
        "max_depth": None,
        "limits": (
            "Streams run_subagent and cognition.ai/subagent_context updates live over ACP; "
            "router-selected models for unpinned profiles are not exposed and no local subagent "
            "transcript store is documented."
        ),
    },
    "cursor-cli": {
        "supported": True,
        "mode": "call_only",
        "live_steps": False,
        "disk_discovery": False,
        "workflows": ("subagents",),
        "max_depth": 1,
        "limits": (
            "cursor-agent -p --output-format stream-json reports spawn start and completion only, "
            "without inner step streaming or a documented local subagent store."
        ),
    },
    "dsh-cli": {
        "supported": False,
        "mode": "none",
        "live_steps": False,
        "disk_discovery": False,
        "workflows": (),
        "max_depth": None,
        "reason": (
            "dsh --profile headless outputs plain final text with no structured tool stream "
            "or session id, so spawned subagents cannot be tracked live or linked to disk logs."
        ),
        "limits": (
            "dsh --profile headless outputs plain final text with no structured tool stream "
            "or session id, so spawned subagents cannot be tracked live or linked to disk logs."
        ),
    },
    "custom-cli": {
        "supported": False,
        "mode": "none",
        "live_steps": False,
        "disk_discovery": False,
        "workflows": (),
        "max_depth": None,
        "reason": "Custom headless CLIs output plain text with no structured subagent protocol.",
        "limits": "Custom headless CLIs output plain text with no structured subagent protocol.",
    },
    "hermes-cli": {
        "supported": True,
        "mode": "stream",
        "live_steps": False,
        "disk_discovery": False,
        "workflows": ("subagents",),
        "max_depth": None,
        "limits": (
            "Tracks ACP spawn tool calls when delegated; no local subagent store is queried."
        ),
    },
    "openclaw-cli": {
        "supported": True,
        "mode": "stream",
        "live_steps": False,
        "disk_discovery": False,
        "workflows": ("subagents",),
        "max_depth": None,
        "limits": (
            "Tracks ACP sessions_spawn and delegation calls; inner child steps are not streamed."
        ),
    },
    "api": {
        "supported": True,
        "mode": "stream",
        "live_steps": True,
        "disk_discovery": False,
        "workflows": ("subagents",),
        "max_depth": None,
        "limits": "Tracks delegation calls within the Dodaios API runtime.",
    },
    "brain": {
        "supported": True,
        "mode": "stream",
        "live_steps": True,
        "disk_discovery": False,
        "workflows": ("subagents",),
        "max_depth": None,
        "limits": "Tracks delegation calls within the Dodaios brain runtime.",
    },
}

_CAMEL_BOUNDARY_RE: Final = re.compile(r"([a-z0-9])([A-Z])")
_AGY_CONVERSATION_RE: Final = re.compile(
    r"Created the following subagent:\s*\{.*?\"conversationId\"\s*:\s*\"([^\"]+)\"",
    re.DOTALL | re.IGNORECASE,
)
_AGY_CONVERSATION_ID_RE: Final = re.compile(r'"conversationId"\s*:\s*"([^"]+)"')
_GROK_BG_RECEIPT_RE: Final = re.compile(
    r"(?:Subagent started in background|moved to the background).*?subagent_id:\s*([\w-]+)",
    re.DOTALL | re.IGNORECASE,
)
_CLAUDE_BG_RECEIPT_RE: Final = re.compile(
    r"^\s*(?:Async agent launched|agentId:\s*([\w-]+))",
    re.IGNORECASE,
)
_CLAUDE_AGENT_ID_RE: Final = re.compile(r"\bagentId:\s*([\w-]+)", re.IGNORECASE)
_KIMI_AGENT_ID_RE: Final = re.compile(r"(?:^|\n)\s*agent_id:\s*([\w.-]+)", re.IGNORECASE)
_KIMI_BG_STATUS_RE: Final = re.compile(r"(?:^|\n)\s*status:\s*(?:running|started|queued)\b", re.I)
_TASK_RESULT_RE: Final = re.compile(r"<task_result>\s*(.*?)\s*</task_result>", re.DOTALL)


def subagent_capability_for_runner(runner: str) -> dict[str, Any]:
    """Return a JSON-serializable sub-agent capability descriptor for ``runner``."""
    raw = SUBAGENT_CAPABILITIES.get(runner)
    if raw is None:
        return {
            "runner": runner,
            "supported": False,
            "mode": "none",
            "live_steps": False,
            "disk_discovery": False,
            "workflows": [],
            "max_depth": None,
            "reason": "Unknown runner without a declared subagent protocol.",
            "limits": "Unknown runner without a declared subagent protocol.",
        }
    out = dict(raw)
    out["runner"] = runner
    out["workflows"] = list(raw.get("workflows") or ())
    return out


def _normalize_tool_name(name: str) -> str:
    raw = str(name or "").strip()
    if not raw:
        return ""
    bare = raw.rsplit("__", 1)[-1].rsplit(":", 1)[-1].strip()
    snake = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", bare).replace("-", "_").lower()
    if snake.endswith("_tool_call"):
        snake = snake[: -len("_tool_call")]
    return snake


def is_spawn_tool(name: str) -> bool:
    """True when ``name`` (with or without namespace/camelCase) spawns a sub-agent."""
    norm = _normalize_tool_name(name)
    return bool(norm) and norm in SPAWN_TOOLS


def is_swarm_tool(name: str) -> bool:
    """True when ``name`` invokes the Antigravity ``swarm`` coordinator tool."""
    return _normalize_tool_name(name) == "swarm"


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
        lowered,
        ("prompt", "brief", "message", "task", "instructions", "goal", "objective", "input"),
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
        lowered,
        (
            "subagent_type",
            "agent_type",
            "profile",
            "typename",
            "type_name",
            "agent",
            "role",
            "mode",
        ),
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


def extract_spawn_group(tool_input: Any) -> str:
    """Extract workflow phase, team name, or swarm group label from spawn arguments."""
    if not isinstance(tool_input, dict):
        return ""
    lowered = {str(k).strip().lower(): v for k, v in tool_input.items()}
    return _first_str(
        lowered, ("group", "team_name", "team", "phase", "workflow_name", "workflow_id")
    )


def extract_spawn_isolation(tool_input: Any) -> str:
    """Extract workspace isolation mode (``worktree`` / ``share`` / ``branch``), if any."""
    if not isinstance(tool_input, dict):
        return ""
    lowered = {str(k).strip().lower(): v for k, v in tool_input.items()}
    val = _first_str(lowered, ("isolation", "workspace"))
    return "" if val.lower() == "inherit" else val


def parse_swarm_action(tool_name: str, tool_input: Any) -> tuple[str, dict[str, Any]]:
    """Return ``(action, lowered_args)`` when ``tool_name`` is ``swarm``, else ``("", {})``."""
    if not is_swarm_tool(tool_name) or not isinstance(tool_input, dict):
        return "", {}
    lowered = {str(k).strip().lower(): v for k, v in tool_input.items()}
    action = str(lowered.get("action") or "").strip().lower()
    return action, lowered


def _swarm_add_entries(lowered: dict[str, Any], swarm_title: str) -> list[dict[str, Any]]:
    base = str(lowered.get("name") or "worker").strip() or "worker"
    brief = str(lowered.get("brief") or "").strip()
    model = _first_str(lowered, ("model", "model_id"))
    workspace = str(lowered.get("workspace") or "").strip()
    isolation = "" if workspace.lower() in ("", "inherit") else workspace
    group = swarm_title or "Swarm"
    raw_tasks = lowered.get("tasks")
    tasks = (
        [str(t).strip() for t in raw_tasks if str(t).strip()]
        if isinstance(raw_tasks, list)
        else []
    )
    if tasks:
        return [
            {
                "roster_name": f"{base}-{idx}",
                "description": f"{base}-{idx}",
                "agent_type": "swarm",
                "prompt": f"{brief}\n\nTarget: {target}".strip() if brief else target,
                "model": model,
                "background": True,
                "group": group,
                "isolation": isolation,
            }
            for idx, target in enumerate(tasks, 1)
        ]
    raw_n = lowered.get("n")
    if isinstance(raw_n, int) and not isinstance(raw_n, bool) and raw_n > 1:
        count = min(raw_n, 50)
    else:
        count = 1
    names = [f"{base}-{idx}" for idx in range(1, count + 1)] if count > 1 else [base]
    return [
        {
            "roster_name": worker,
            "description": worker,
            "agent_type": "swarm",
            "prompt": brief,
            "model": model,
            "background": True,
            "group": group,
            "isolation": isolation,
        }
        for worker in names
    ]


def _batch_subagent_entries(raw_items: list[Any], *, background: bool) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        meta = extract_spawn_meta(item)
        entries.append(
            {
                **meta,
                "background": True if background else meta["background"],
                "group": extract_spawn_group(item),
                "isolation": extract_spawn_isolation(item),
            }
        )
    return entries


def extract_spawn_entries(
    tool_name: str, tool_input: Any, *, swarm_title: str = ""
) -> list[dict[str, Any]]:
    """Expand a single, batch (``invoke_subagent.Subagents``), or ``swarm(add)`` call into rows."""
    norm = _normalize_tool_name(tool_name)
    if norm == "swarm":
        action, lowered = parse_swarm_action(tool_name, tool_input)
        return _swarm_add_entries(lowered, swarm_title) if action == "add" else []
    if isinstance(tool_input, dict):
        lowered = {str(k).strip().lower(): v for k, v in tool_input.items()}
        batch = lowered.get("subagents")
        if isinstance(batch, list) and batch:
            return _batch_subagent_entries(batch, background=norm == "invoke_subagent")
    meta = extract_spawn_meta(tool_input)
    bg = True if norm == "invoke_subagent" else meta["background"]
    group = extract_spawn_group(tool_input)
    is_workflow = norm in {"workflow", "run_workflow"}
    if not group and is_workflow:
        group = meta["description"] or "Workflow"
    return [
        {
            **meta,
            "agent_type": meta["agent_type"] or ("workflow" if is_workflow else ""),
            "background": bg,
            "group": group,
            "isolation": extract_spawn_isolation(tool_input),
        }
    ]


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


def extract_kimi_agent_id(output: str) -> str:
    """Return Kimi's ``agent_id: <id>`` header when present in a spawn tool result."""
    match = _KIMI_AGENT_ID_RE.search(unwrap_tool_text(output))
    return match.group(1).strip() if match else ""


def _json_launch_receipt(stripped: str) -> tuple[bool, list[str]]:
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return False, []
    try:
        obj = json.loads(stripped)
    except ValueError:  # plain text wrapped in braces is not a JSON receipt
        return False, []
    if not isinstance(obj, dict):
        return False, []
    status = str(obj.get("status") or "").strip().lower()
    cid = str(
        obj.get("conversationId") or obj.get("subagent_id") or obj.get("agent_id") or ""
    ).strip()
    if cid and status in {"running", "started", "queued", "launched", "background"}:
        return True, [cid]
    if cid and "conversationId" in obj and not status:
        return True, [cid]
    return False, []


def _agy_receipt_ids(text: str) -> tuple[bool, list[str]]:
    agy = _AGY_CONVERSATION_RE.search(text)
    if agy:
        matches = (m.group(1).strip() for m in _AGY_CONVERSATION_ID_RE.finditer(text))
        ids = list(dict.fromkeys(matches))
        return True, ids or [agy.group(1).strip()]
    lowered = text.lower()
    if "conversationid" in lowered and any(w in lowered for w in ("subagent", "swarm", "spawned")):
        matches = (m.group(1).strip() for m in _AGY_CONVERSATION_ID_RE.finditer(text))
        ids = list(dict.fromkeys(matches))
        if ids:
            return True, ids
    return False, []


def parse_launch_receipts(output: str) -> tuple[bool, list[str]]:
    """Return ``(is_receipt, child_ids)`` for single or batch background spawn receipts."""
    text = unwrap_tool_text(output)
    stripped = text.strip()
    if not stripped:
        return False, []
    ok, ids = _agy_receipt_ids(text)
    if ok:
        return True, ids
    grok = _GROK_BG_RECEIPT_RE.search(text)
    if grok:
        return True, [grok.group(1).strip()]
    claude = _CLAUDE_BG_RECEIPT_RE.match(text)
    if claude:
        found = claude.group(1) or ""
        if not found:
            m = _CLAUDE_AGENT_ID_RE.search(text)
            found = m.group(1) if m else ""
        return True, [found.strip()] if found.strip() else []
    kimi = _KIMI_AGENT_ID_RE.search(text)
    if kimi and _KIMI_BG_STATUS_RE.search(text):
        return True, [kimi.group(1).strip()]
    return _json_launch_receipt(stripped)


def parse_launch_receipt(output: str) -> tuple[bool, str]:
    """Return ``(is_receipt, child_id)`` when ``output`` is a background spawn receipt."""
    is_receipt, ids = parse_launch_receipts(output)
    return is_receipt, (ids[0] if ids else "")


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
    group: str = "",
    parent_agent_id: str = "",
    isolation: str = "",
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
    chosen_group = group or extract_spawn_group(tool_input)
    if chosen_group:
        payload["group"] = chosen_group
    if parent_agent_id:
        payload["parent_agent_id"] = parent_agent_id
    chosen_isolation = isolation or extract_spawn_isolation(tool_input)
    if chosen_isolation:
        payload["isolation"] = chosen_isolation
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
