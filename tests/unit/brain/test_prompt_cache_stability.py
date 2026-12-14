"""Tests for prompt-cache stability: canonical tool schemas, date-only context, clean history."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from dodaios.brain.manager import BrainManager
from dodaios.brain.manager_parts.prompt import format_prompt_date_context
from dodaios.brain.tool_marker import sanitize_history_content, sanitize_history_messages
from dodaios.brain.tool_shortlist import (
    DEFAULT_DIRECT,
    canonical_direct_schemas,
    order_direct,
    plan_surface,
)
from dodaios.core.config import load_config
from dodaios.core.protocols import BrainMessage, ToolResult


@dataclass
class _StubTool:
    name: str
    description: str = "stub tool"
    schema: dict[str, Any] = field(default_factory=dict)
    risk_tier: str = "safe"
    is_mcp_tool: bool = False

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        return ToolResult(success=True, output={"ran": self.name, "args": args})


def test_canonical_direct_schemas_byte_identical_regardless_of_registration_order() -> None:
    tool_a = _StubTool(
        "zeta_custom",
        description="Zeta helper",
        schema={
            "properties": {"b": {"type": "string"}, "a": {"type": "integer"}},
            "type": "object",
        },
    )
    tool_b = _StubTool(
        "alpha_custom",
        description="Alpha helper",
        schema={
            "type": "object",
            "properties": {"z": {"type": "boolean"}, "m": {"type": "string"}},
        },
    )
    tool_c = _StubTool(
        "search_web",
        description="Search the web",
        schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )
    tool_d = _StubTool(
        "remember",
        description="Remember a fact",
        schema={"type": "object", "properties": {"fact": {"type": "string"}}},
    )

    order_one = {
        "zeta_custom": tool_a,
        "remember": tool_d,
        "alpha_custom": tool_b,
        "search_web": tool_c,
    }
    order_two = {
        "alpha_custom": tool_b,
        "search_web": tool_c,
        "zeta_custom": tool_a,
        "remember": tool_d,
    }

    assert list(order_direct(order_one, DEFAULT_DIRECT)) == list(
        order_direct(order_two, DEFAULT_DIRECT)
    )
    assert list(order_direct(order_one, DEFAULT_DIRECT)) == [
        "search_web",
        "remember",
        "alpha_custom",
        "zeta_custom",
    ]

    wire_one = json.dumps(canonical_direct_schemas(order_one), ensure_ascii=False)
    wire_two = json.dumps(canonical_direct_schemas(order_two), ensure_ascii=False)
    assert wire_one == wire_two


def test_plan_surface_is_deterministic_across_dict_permutations() -> None:
    names = ["extra_z", "extra_a", "extra_m", "remember", "search_web"]
    tools_a = {n: _StubTool(n) for n in names}
    tools_b = {n: _StubTool(n) for n in reversed(names)}

    plan_a = plan_surface(tools_a, keep={"extra_z", "extra_a"}, max_direct=4)
    plan_b = plan_surface(tools_b, keep={"extra_a", "extra_z"}, max_direct=4)

    assert list(plan_a.direct) == list(plan_b.direct)
    assert list(plan_a.deferred) == list(plan_b.deferred)


def test_prompt_date_context_is_date_only_by_default_and_stable_across_minutes() -> None:
    morning = datetime(2026, 12, 14, 9, 5, 12)
    evening = datetime(2026, 12, 14, 22, 47, 59)

    ctx_morning = format_prompt_date_context(morning)
    ctx_evening = format_prompt_date_context(evening)

    assert ctx_morning == "[Current date: Monday, 2026-12-14]"
    assert ctx_morning == ctx_evening
    assert not re.search(r"\d{2}:\d{2}", ctx_morning)

    # Explicit opt-in still formats time when requested
    with_time = format_prompt_date_context(morning, include_time=True)
    assert with_time == "[Current date and time: Monday, 2026-12-14 09:05]"


def test_turn_context_uses_date_only_not_minute_timestamp() -> None:
    m = BrainManager.__new__(BrainManager)
    m._soul = None
    m._user_profile = None
    m._people = None
    m._core_memory = None
    m._system_prompt_extra = ""
    m._memory_context_suffix = ""
    m._reply_language = "auto"
    cfg = load_config()
    cfg.performance.cache_optimized_prompt = True
    m._config = cfg

    ctx = m._build_turn_context()
    assert "[Current date:" in ctx
    assert "[Current date and time:" not in ctx
    assert not re.search(r"\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}\b", ctx)


def test_sanitize_history_strips_synthetic_used_tool_markers() -> None:
    raw = (
        "[used tool search_web: python release]\n"
        "[used tool memory_search]\n"
        "Python 3.13 shipped in Oct 2024."
    )
    assert sanitize_history_content(raw) == "Python 3.13 shipped in Oct 2024."
    assert sanitize_history_content(raw, strip_markers=False) == raw

    messages = [
        BrainMessage(role="user", content="When did Python 3.13 ship?"),
        BrainMessage(role="assistant", content=raw),
    ]
    cleaned = sanitize_history_messages(messages)
    assert cleaned[0].content == "When did Python 3.13 ship?"
    assert cleaned[1].content == "Python 3.13 shipped in Oct 2024."
    assert "[used tool" not in str(cleaned[1].content)
