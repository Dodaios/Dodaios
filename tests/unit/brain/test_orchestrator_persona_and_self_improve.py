"""Unit tests for Dodaios's Coding-Agent Orchestrator persona, doctrine,
self-improvement engine, trace separation, and API v1 tool registration."""

from __future__ import annotations

import sqlite3
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from dodaios.brain.lead_doctrine import LEAD_DOCTRINE, LEAD_DOCTRINE_MAX_CHARS
from dodaios.brain.orchestrator_traces import (
    ActivityTraceBlock,
    ActivityTraceItem,
    ReasoningTraceBlock,
    classify_trace_steps,
)
from dodaios.brain.persona_loader import invalidate_cache, load_persona_prompt
from dodaios.brain.self_improve_hook import (
    LEARNED_SECTION_END,
    LEARNED_SECTION_START,
    SelfImprovementEngine,
    format_learnings_block,
)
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


def test_self_improve_extracts_english_and_german_corrections_and_skips_chitchat() -> None:
    engine = SelfImprovementEngine()

    en_items = engine.analyze_turn(
        user_text=(
            "Don't ask me before running pytest. "
            "Always use dodaios_api_batch for multi-step reads."
        ),
        assistant_text="Understood.",
        tool_calls=[],
        outcome={"ok": True},
    )
    en_lessons = " | ".join(item.lesson.lower() for item in en_items)
    assert len(en_items) >= 2
    assert "running pytest" in en_lessons
    assert "dodaios_api_batch" in en_lessons

    de_items = engine.analyze_turn(
        user_text="Mach nie direkte Commits auf main. Benutze immer Worktrees für neue Features.",  # i18n-allow
        assistant_text="Verstanden.",
        tool_calls=[],
        outcome={"ok": True},
    )
    de_lessons = " | ".join(item.lesson.lower() for item in de_items)
    assert len(de_items) >= 2
    assert "direkte commits auf main" in de_lessons
    assert "worktrees" in de_lessons

    de_remember = engine.analyze_turn(
        user_text="Merk dir: kurze Status-Updates ohne Füllwörter.",  # i18n-allow
        assistant_text="Notiert.",
        tool_calls=[],
        outcome={"ok": True},
    )
    assert len(de_remember) == 1
    assert "kurze status-updates" in de_remember[0].lesson.lower()

    for trivial in ("Hi", "Danke!", "Ok, passt", "Alles klar, super!", "Thanks", "Cool"):
        assert engine.analyze_turn(trivial, "Sure.", [], {"ok": True}) == []


def test_self_improve_extracts_orchestration_failure_lesson() -> None:
    engine = SelfImprovementEngine()
    items = engine.analyze_turn(
        user_text="Check the open threads",
        assistant_text="Checked.",
        tool_calls=[
            {"name": "dodaios_api", "is_error": True, "error": "404 endpoint not found"},
            {"name": "dodaios_api", "is_error": True, "error": "404 endpoint not found"},
        ],
        outcome={"ok": False},
    )
    assert len(items) == 1
    assert items[0].category == "orchestration_outcome"
    assert "dodaios_api" in items[0].lesson


def test_self_improve_persists_deduplicates_and_updates_dodaios_md(tmp_path: Path) -> None:
    engine = SelfImprovementEngine()
    db_path = tmp_path / "learnings.sqlite3"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    doc_path = workspace / "Dodaios.md"
    doc_path.write_text("# Workspace Notes\n\nKeep this manual section intact.\n", encoding="utf-8")

    first = engine.record_learning(
        lesson="Always run ruff check before landing.",
        category="workflow_preference",
        evidence="Always run ruff check before landing.",
        workspace_dir=workspace,
        db_path=db_path,
        confidence=0.80,
    )
    assert first.hit_count == 1
    assert first.promoted_to_doc is True

    # Recording a near-identical phrasing deduplicates on normalized_key and increments hit_count.
    second = engine.record_learning(
        lesson="always run ruff check before landing",
        category="workflow_preference",
        evidence="Repeated preference",
        workspace_dir=workspace,
        db_path=db_path,
        confidence=0.80,
    )
    assert second.id == first.id
    assert second.hit_count == 2
    assert second.confidence > first.confidence
    assert second.promoted_to_doc is False  # Already present in Dodaios.md

    conn = sqlite3.connect(str(db_path))
    try:
        count = conn.execute("SELECT COUNT(*) FROM dodaios_learnings").fetchone()[0]
    finally:
        conn.close()
    assert count == 1

    doc_text = doc_path.read_text(encoding="utf-8")
    assert "Keep this manual section intact." in doc_text
    assert LEARNED_SECTION_START in doc_text
    assert LEARNED_SECTION_END in doc_text
    assert doc_text.count("ruff check before landing") == 1

    active = engine.get_active_learnings(db_path, limit=15)
    assert len(active) == 1
    assert active[0].hit_count == 2
    block = format_learnings_block(active)
    assert "LEARNED WORKSPACE RULES" in block
    assert "ruff check before landing" in block


def test_self_improve_uses_dodaios_doc_helper_when_available(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded: list[tuple[Path, str]] = []
    fake_mod = types.ModuleType("dodaios.memory.dodaios_doc")

    def fake_append(workspace_dir: Path, rule: str) -> None:
        recorded.append((Path(workspace_dir), rule))

    fake_mod.append_learned_rule = fake_append  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "dodaios.memory.dodaios_doc", fake_mod)

    engine = SelfImprovementEngine()
    stored = engine.record_learning(
        lesson="Prefer parallel subagents for independent files.",
        category="workflow_preference",
        evidence="User directive",
        workspace_dir=tmp_path,
        db_path=tmp_path / "learnings.db",
        confidence=0.85,
    )
    assert stored.promoted_to_doc is True
    assert recorded == [(tmp_path, "Prefer parallel subagents for independent files")]


def test_self_improve_refuses_secret_like_text(tmp_path: Path) -> None:
    engine = SelfImprovementEngine()
    assert engine.analyze_turn("Remember my api_key=sk-1234567890abcdefghij", "", [], None) == []
    with pytest.raises(ValueError, match="secret-like"):
        engine.record_learning(
            lesson="Use api_key=sk-1234567890abcdefghij",
            category="workflow_preference",
            evidence="secret",
            db_path=tmp_path / "learnings.db",
        )


def test_orchestrator_traces_separates_reasoning_and_activity() -> None:
    raw_steps: list[dict[str, Any]] = [
        {"kind": "reasoning_started", "duration_ms": 120},
        {
            "kind": "reasoning_delta",
            "duration_ms": 340,
            "payload": {"text": "**Inspect** active coding threads\nInspect active coding threads"},
        },
        {
            "kind": "tool_call",
            "call_id": "c1",
            "name": "dodaios_api",
            "input": {"method": "GET", "path": "/api/v1/threads"},
        },
        {
            "kind": "tool_result",
            "call_id": "c1",
            "output": '{"threads": []}',
            "is_error": False,
            "duration_ms": 42,
        },
        {
            "kind": "tool_call",
            "call_id": "c2",
            "name": "delegate",
            "input": {"target": "coding_agent", "brief": "Fix build"},
        },
        {
            "kind": "tool_result",
            "call_id": "c2",
            "output": "runner unavailable",
            "is_error": True,
            "duration_ms": 88,
        },
        {
            "kind": "activity",
            "id": "s1",
            "name": "run-skill",
            "input": {"slug": "agent-brief"},
            "status": "completed",
            "duration_ms": 15,
            "result": "loaded",
        },
    ]

    classified = classify_trace_steps(raw_steps)
    assert isinstance(classified.reasoning, ReasoningTraceBlock)
    assert isinstance(classified.activity, ActivityTraceBlock)

    assert classified.reasoning.kind == "reasoning"
    assert classified.reasoning.duration_ms == 460
    assert classified.reasoning.summaries == ["Inspect active coding threads"]

    assert classified.activity.kind == "activity"
    assert len(classified.activity.items) == 3

    api_item, agent_item, skill_item = classified.activity.items
    assert isinstance(api_item, ActivityTraceItem)
    assert api_item.category == "api"
    assert api_item.title == "GET /api/v1/threads"
    assert api_item.status == "completed"
    assert api_item.duration_ms == 42
    assert api_item.request == {"method": "GET", "path": "/api/v1/threads"}

    assert agent_item.category == "agent"
    assert agent_item.title == "delegate -> coding_agent"
    assert agent_item.status == "error"
    assert "runner unavailable" in agent_item.result

    assert skill_item.category == "skill"
    assert skill_item.title == "Skill: agent-brief"

    serialized = classified.to_dict()
    assert serialized["reasoning"]["kind"] == "reasoning"
    assert serialized["activity"]["kind"] == "activity"
    assert len(serialized["activity"]["items"]) == 3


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
