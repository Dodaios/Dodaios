"""Clean Reasoning vs. Activity trace separation for Dodaios's own chat UI.

Dodaios Chat displays two distinct trace surfaces per turn (separate from
Agentic IDE thread traces):
1. ``ReasoningTraceBlock`` (``kind="reasoning"``): total thinking duration plus
   concise 1-line reasoning summaries.
2. ``ActivityTraceBlock`` (``kind="activity"``): structured tool, API, skill,
   and coding-agent orchestration actions with status, timing, request payload,
   description, and result preview.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Literal

_REASONING_KINDS: Final[frozenset[str]] = frozenset(
    {"reasoning", "reasoning_started", "reasoning_delta", "thinking", "thought", "rationale"}
)
_TOOL_CALL_KINDS: Final[frozenset[str]] = frozenset({"tool_call", "action_proposed"})
_TOOL_RESULT_KINDS: Final[frozenset[str]] = frozenset({"tool_result", "action_executed"})
_ACTIVITY_KINDS: Final[frozenset[str]] = frozenset({"activity", "tool", "api", "agent", "skill"})

_API_TOOL_NAMES: Final[frozenset[str]] = frozenset(
    {"dodaios_api", "dodaios_api_batch", "dodaios_api_catalog"}
)
_AGENT_TOOL_NAMES: Final[frozenset[str]] = frozenset(
    {
        "delegate",
        "spawn_worker",
        "multi_spawn",
        "await_jobs",
        "job_status",
        "verify_delegate",
        "coding_agent",
    }
)
_MAX_SUMMARY_CHARS: Final[int] = 160
_MAX_RESULT_CHARS: Final[int] = 2_000


@dataclass(slots=True)
class ReasoningTraceBlock:
    """Aggregated reasoning trace for a single Dodaios turn."""

    kind: Literal["reasoning"] = "reasoning"
    duration_ms: int = 0
    summaries: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "duration_ms": int(self.duration_ms),
            "summaries": list(self.summaries),
        }


@dataclass(slots=True)
class ActivityTraceItem:
    """A single expandable tool, API, skill, or agent orchestration step."""

    id: str
    title: str
    tool_name: str
    category: str = "tool"
    status: str = "completed"
    duration_ms: int = 0
    request: dict[str, Any] | str | None = None
    description: str = ""
    result: str = ""
    kind: Literal["activity"] = "activity"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "category": self.category,
            "title": self.title,
            "tool_name": self.tool_name,
            "status": self.status,
            "duration_ms": int(self.duration_ms),
            "request": self.request,
            "description": self.description,
            "result": self.result,
        }


@dataclass(slots=True)
class ActivityTraceBlock:
    """Ordered list of activity steps executed during a Dodaios turn."""

    kind: Literal["activity"] = "activity"
    items: list[ActivityTraceItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(slots=True)
class ClassifiedTrace:
    """Separated reasoning and activity traces ready for the Dodaios Chat UI."""

    reasoning: ReasoningTraceBlock = field(default_factory=ReasoningTraceBlock)
    activity: ActivityTraceBlock = field(default_factory=ActivityTraceBlock)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reasoning": self.reasoning.to_dict(),
            "activity": self.activity.to_dict(),
        }


def _one_line_summary(text: str) -> str:
    cleaned = re.sub(r"[`*_#>\[\]]+", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    if len(cleaned) > _MAX_SUMMARY_CHARS:
        return cleaned[: _MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    return cleaned


def _categorize_tool(tool_name: str, explicit_category: str = "") -> str:
    if explicit_category in {"api", "agent", "skill", "tool"}:
        return explicit_category
    lower = tool_name.strip().lower()
    if lower in _API_TOOL_NAMES or lower.startswith("dodaios_api"):
        return "api"
    if lower in _AGENT_TOOL_NAMES or lower.startswith("society_"):
        return "agent"
    if lower == "run-skill" or lower.startswith("skill") or lower.endswith("_skill"):
        return "skill"
    return "tool"


def _api_default_title(tool_name: str, request: Mapping[str, Any]) -> str:
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or request.get("endpoint") or "")
    if method and path:
        return f"{method} {path}"
    if path:
        return f"API {path}"
    if tool_name == "dodaios_api_batch":
        reqs = request.get("requests")
        count = len(reqs) if isinstance(reqs, list) else 0
        return f"API batch ({count} calls)" if count else "API batch"
    return ""


def _agent_default_title(tool_name: str, request: Mapping[str, Any]) -> str:
    target = str(request.get("target") or request.get("agent") or "").strip()
    return f"{tool_name} -> {target}" if target else ""


def _skill_default_title(_tool_name: str, request: Mapping[str, Any]) -> str:
    slug = str(request.get("skill") or request.get("slug") or request.get("name") or "").strip()
    return f"Skill: {slug}" if slug else ""


_CATEGORY_TITLE_BUILDERS: Final[dict[str, Any]] = {
    "api": _api_default_title,
    "agent": _agent_default_title,
    "skill": _skill_default_title,
}


def _default_title(tool_name: str, category: str, request: Any) -> str:
    builder = _CATEGORY_TITLE_BUILDERS.get(category)
    if builder is not None and isinstance(request, Mapping):
        built = builder(tool_name, request)
        if built:
            return built
    return tool_name.replace("_", " ").replace("-", " ").strip() or "Activity"


def _describe_request(request: Any) -> str:
    if request is None or request == {} or request == "":
        return ""
    if isinstance(request, str):
        return _one_line_summary(request)
    if isinstance(request, Mapping):
        parts: list[str] = []
        for k, v in list(request.items())[:4]:
            rendered = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
            if len(rendered) > 60:
                rendered = rendered[:57] + "…"
            parts.append(f"{k}={rendered}")
        return ", ".join(parts)
    return _one_line_summary(str(request))


def _unwrap_step(step: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    kind = str(step.get("kind") or step.get("type") or "").strip().lower()
    payload = step.get("payload")
    if isinstance(payload, Mapping):
        merged = dict(step)
        for k, v in payload.items():
            merged.setdefault(k, v)
        return kind, merged
    return kind, step


def _record_reasoning_step(
    data: Mapping[str, Any],
    reasoning: ReasoningTraceBlock,
    seen_summaries: set[str],
) -> None:
    reasoning.duration_ms += max(0, int(data.get("duration_ms") or 0))
    raw_text = (
        data.get("summary")
        or data.get("text")
        or data.get("rationale")
        or data.get("content")
        or ""
    )
    for line in str(raw_text).splitlines():
        summary = _one_line_summary(line)
        if summary and summary not in seen_summaries:
            seen_summaries.add(summary)
            reasoning.summaries.append(summary)


def _extract_step_request(data: Mapping[str, Any], *, prefer_request: bool = False) -> Any:
    if prefer_request:
        return data.get("request") if "request" in data else data.get("input")
    req = data.get("input") if "input" in data else data.get("request")
    if req is None and "args" in data:
        return data.get("args")
    return req


def _record_tool_call_step(
    data: Mapping[str, Any],
    activity: ActivityTraceBlock,
    items_by_id: dict[str, ActivityTraceItem],
    open_by_name: dict[str, list[ActivityTraceItem]],
    auto_seq: int,
) -> int:
    auto_seq += 1
    call_id = str(data.get("call_id") or data.get("id") or f"act-{auto_seq}")
    tool_name = str(data.get("name") or data.get("tool_name") or data.get("tool") or "tool")
    category = _categorize_tool(tool_name, str(data.get("category") or ""))
    req = _extract_step_request(data)
    title = str(data.get("title") or "").strip() or _default_title(tool_name, category, req)
    description = str(data.get("description") or "").strip() or _describe_request(req)
    item = ActivityTraceItem(
        id=call_id,
        title=title,
        tool_name=tool_name,
        category=category,
        status=str(data.get("status") or "running"),
        duration_ms=max(0, int(data.get("duration_ms") or 0)),
        request=req,
        description=description,
        result="",
    )
    activity.items.append(item)
    items_by_id[call_id] = item
    open_by_name.setdefault(tool_name, []).append(item)
    return auto_seq


def _find_open_tool_item(
    call_id: str,
    tool_name: str,
    items_by_id: dict[str, ActivityTraceItem],
    open_by_name: dict[str, list[ActivityTraceItem]],
) -> ActivityTraceItem | None:
    target = items_by_id.get(call_id) if call_id else None
    if target is None and tool_name and open_by_name.get(tool_name):
        target = open_by_name[tool_name].pop(0)
    return target


def _build_orphan_tool_result(
    data: Mapping[str, Any],
    call_id: str,
    tool_name: str,
    *,
    is_error: bool,
    dur: int,
    output: str,
    auto_seq: int,
) -> ActivityTraceItem:
    name = tool_name or "tool"
    category = _categorize_tool(name, str(data.get("category") or ""))
    fallback_title = str(data.get("title") or "").strip() or _default_title(name, category, None)
    return ActivityTraceItem(
        id=call_id or f"act-{auto_seq}",
        title=fallback_title,
        tool_name=name,
        category=category,
        status="error" if is_error else "completed",
        duration_ms=dur,
        request=None,
        description=str(data.get("description") or "").strip(),
        result=output,
    )


def _record_tool_result_step(
    data: Mapping[str, Any],
    activity: ActivityTraceBlock,
    items_by_id: dict[str, ActivityTraceItem],
    open_by_name: dict[str, list[ActivityTraceItem]],
    auto_seq: int,
) -> int:
    call_id = str(data.get("call_id") or data.get("id") or "")
    tool_name = str(data.get("name") or data.get("tool_name") or data.get("tool") or "")
    target = _find_open_tool_item(call_id, tool_name, items_by_id, open_by_name)
    is_error = bool(data.get("is_error")) or str(data.get("status", "")).lower() == "error"
    output = str(data.get("output") or data.get("result") or data.get("error") or "")[
        :_MAX_RESULT_CHARS
    ]
    dur = max(0, int(data.get("duration_ms") or 0))
    if target is not None:
        target.status = "error" if is_error else "completed"
        target.duration_ms = dur or target.duration_ms
        target.result = output
        if tool_name and target in open_by_name.get(tool_name, []):
            open_by_name[tool_name].remove(target)
        return auto_seq

    auto_seq += 1
    activity.items.append(
        _build_orphan_tool_result(
            data,
            call_id,
            tool_name,
            is_error=is_error,
            dur=dur,
            output=output,
            auto_seq=auto_seq,
        )
    )
    return auto_seq


def _record_activity_step(
    kind: str,
    data: Mapping[str, Any],
    activity: ActivityTraceBlock,
    items_by_id: dict[str, ActivityTraceItem],
    auto_seq: int,
) -> int:
    auto_seq += 1
    item_id = str(data.get("id") or data.get("call_id") or f"act-{auto_seq}")
    tool_name = str(data.get("tool_name") or data.get("name") or data.get("tool") or kind)
    fallback_cat = kind if kind in {"api", "agent", "skill"} else ""
    category = _categorize_tool(tool_name, str(data.get("category") or fallback_cat))
    req = _extract_step_request(data, prefer_request=True)
    is_error = bool(data.get("is_error")) or str(data.get("status", "")).lower() == "error"
    status = "error" if is_error else str(data.get("status") or "completed")
    title = str(data.get("title") or "").strip() or _default_title(tool_name, category, req)
    description = str(data.get("description") or "").strip() or _describe_request(req)
    result = str(data.get("result") or data.get("output") or "")[:_MAX_RESULT_CHARS]
    item = ActivityTraceItem(
        id=item_id,
        title=title,
        tool_name=tool_name,
        category=category,
        status=status,
        duration_ms=max(0, int(data.get("duration_ms") or 0)),
        request=req,
        description=description,
        result=result,
    )
    activity.items.append(item)
    items_by_id[item_id] = item
    return auto_seq


def classify_trace_steps(steps: Iterable[Mapping[str, Any]]) -> ClassifiedTrace:
    """Separate raw turn trace steps into ``ReasoningTraceBlock`` and ``ActivityTraceBlock``."""
    reasoning = ReasoningTraceBlock()
    activity = ActivityTraceBlock()

    seen_summaries: set[str] = set()
    items_by_id: dict[str, ActivityTraceItem] = {}
    open_by_name: dict[str, list[ActivityTraceItem]] = {}
    auto_seq = 0

    for raw_step in steps:
        if not isinstance(raw_step, Mapping):
            continue
        kind, data = _unwrap_step(raw_step)

        if kind in _REASONING_KINDS:
            _record_reasoning_step(data, reasoning, seen_summaries)
        elif kind in _TOOL_CALL_KINDS:
            auto_seq = _record_tool_call_step(data, activity, items_by_id, open_by_name, auto_seq)
        elif kind in _TOOL_RESULT_KINDS:
            auto_seq = _record_tool_result_step(
                data, activity, items_by_id, open_by_name, auto_seq
            )
        elif kind in _ACTIVITY_KINDS:
            auto_seq = _record_activity_step(kind, data, activity, items_by_id, auto_seq)

    return ClassifiedTrace(reasoning=reasoning, activity=activity)


__all__ = [
    "ActivityTraceBlock",
    "ActivityTraceItem",
    "ClassifiedTrace",
    "ReasoningTraceBlock",
    "classify_trace_steps",
]
