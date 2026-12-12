"""Unit tests for Dodaios's Coding-Agent Orchestrator persona, doctrine,
self-improvement engine, trace separation, and API v1 tool registration."""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from dodaios.brain.lead_doctrine import LEAD_DOCTRINE, LEAD_DOCTRINE_MAX_CHARS
from dodaios.brain.persona_loader import invalidate_cache, load_persona_prompt
from dodaios.brain.tool_surface import (
    API_V1_TOOL_NAMES,
    load_api_v1_brain_tools,
    register_api_v1_brain_tools,
)


def test_persona_fence_extraction_and_ending_section_contract() -> None:
    from dodaios.realtime.session import _realtime_persona

    invalidate_cache()
    try:
        prompt = load_persona_prompt()
    finally:
        invalidate_cache()

    assert prompt
    assert len(prompt) < 1200
    assert "You are Dodaios" in prompt
    assert "Coding-Agent Orchestrator" in prompt
    assert "dodaios_api" in prompt
    assert "dodaios_api_batch" in prompt
    assert "dodaios_api_catalog" in prompt
    assert "SPOKEN OUTPUT (voice turns)" in prompt
    assert "sound-alike" in prompt
    assert "REPORTING RESULTS" in prompt
    assert "JARVIS" not in prompt

    lines = prompt.rstrip().splitlines()
    heading_idx = lines.index("ENDING THE CALL")
    trailing = lines[heading_idx + 1 :]
    assert trailing
    assert all(line == line.lstrip() and not line.isupper() for line in trailing)
    assert "Voice hang-up always requires confirmation" in prompt
    assert "separate explicit yes" in prompt

    stripped = _realtime_persona(prompt)
    assert "ENDING THE CALL" not in stripped
    assert "REPORTING RESULTS" in stripped


def test_lead_doctrine_aligned_with_orchestrator_and_preserves_invariants() -> None:
    assert len(LEAD_DOCTRINE) <= LEAD_DOCTRINE_MAX_CHARS
    lowered = LEAD_DOCTRINE.lower()
    assert "coding-agent orchestrator" in lowered
    assert "dodaios_api" in lowered
    assert "dodaios_api_batch" in lowered
    assert "dodaios_api_catalog" in lowered
    assert "every configured runner" in lowered
    assert "voice companion" not in lowered
    for required in (
        "coordinator",
        "job id",
        "job_status",
        "await_jobs",
        "verify_delegate",
        "memory before you ask",
        "question card",
        "society_ask_user with all of them in one call",
        "never write them into your reply",
        "evidence",
        "never speak uncalled",
    ):
        assert required in lowered, required


def test_tool_surface_lazy_api_v1_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    # Missing module degrades cleanly to empty dict without raising.
    monkeypatch.setitem(sys.modules, "dodaios.api_v1.brain_tools", None)
    assert load_api_v1_brain_tools() == {}

    class _FakeTool:
        def __init__(self, name: str) -> None:
            self.name = name

    fake_mod = types.ModuleType("dodaios.api_v1.brain_tools")
    fake_mod.build_api_v1_brain_tools = lambda: {  # type: ignore[attr-defined]
        name: _FakeTool(name) for name in API_V1_TOOL_NAMES
    }
    monkeypatch.setitem(sys.modules, "dodaios.api_v1.brain_tools", fake_mod)

    loaded = load_api_v1_brain_tools()
    assert set(loaded.keys()) == set(API_V1_TOOL_NAMES)

    target: dict[str, Any] = {"existing": object()}
    register_api_v1_brain_tools(target)
    for name in API_V1_TOOL_NAMES:
        assert name in target
    assert "existing" in target
