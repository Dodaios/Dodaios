"""Focused tests for fast voice coding-agent spawning."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat.launch_models import catalog_scope_for_launch
from dodaios.agentic_ide.dispatch_intent import dispatch_context
from dodaios.agentic_ide.orchestration import _coding_cli
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.briefs import done, gate, handoff, repo_facts
from dodaios.briefs.model import Recipient
from dodaios.core.protocols import ExecutionContext


@pytest.fixture(autouse=True)
def _clean_gate() -> None:
    gate.forget_pending()


@pytest.mark.parametrize(
    "heading",
    [
        "Method and done criteria:",
        "Done criteria:",
        "Success criteria:",
        "Exit criteria:",
        "Verification criteria:",
    ],
)
def test_done_part_recognizes_common_criteria_headings(heading: str) -> None:
    brief = (
        "Reduce desktop app CPU usage without slowing startup.\n\n"
        f"{heading}\n"
        "1. Benchmark shows lower idle CPU with equal or faster startup.\n"
        "2. Run `pytest tests/unit/briefs` and confirm exit 0.\n"
    )
    passage = done.done_part(brief)
    assert "Benchmark shows lower idle CPU" in passage
    assert not done.is_generic(passage)


async def test_voice_handoff_skips_slow_repo_lookup(
    tmp_path: Path, briefs_on: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []

    def fail_if_called(folder: str | Path, *_a: Any, **_kw: Any) -> repo_facts.RepoFacts:
        if str(folder or ""):
            called.append(str(folder))
            raise AssertionError("repo_facts.lookup should not run on voice fast-path")
        return repo_facts.RepoFacts(folder="")

    monkeypatch.setattr(repo_facts, "lookup", fail_if_called)
    monkeypatch.setattr(gate, "_REVISION_MIN_AGE_S", 0.0)

    decision = await handoff.check(
        {
            "prompt": (
                "Reduce desktop app CPU usage without slowing startup.\n\n"
                "Done when: benchmark shows lower idle CPU and `pytest` exits 0."
            ),
            "_skip_repo_lookup": True,
            "_conversation_scope": "conv-1",
        },
        [Recipient(cli="antigravity", folder=str(tmp_path))],
    )
    assert decision.send is True
    assert called == []


async def test_voice_revision_not_bounced_twice_when_turn_id_changes(
    tmp_path: Path, briefs_on: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gate, "_REVISION_MIN_AGE_S", 0.0)
    monkeypatch.setattr(
        repo_facts,
        "lookup",
        lambda folder, *_a, **_kw: repo_facts.RepoFacts(folder=str(folder or "")),
    )

    ctx1 = dispatch_context(
        "Spawn a new agent",
        {"live_session_id": "voice-session-1", "turn_id": "turn-1"},
        "trace-1",
    )
    ctx2 = dispatch_context(
        "How long does this take?",
        {"live_session_id": "voice-session-1", "turn_id": "turn-2"},
        "trace-2",
    )
    assert ctx1["_dispatch_scope"] != ctx2["_dispatch_scope"]
    assert ctx1["_conversation_scope"] == ctx2["_conversation_scope"]

    first = await handoff.check(
        {"prompt": "As discussed earlier, make the app faster.", "_skip_repo_lookup": True, **ctx1},
        [Recipient(cli="antigravity", folder=str(tmp_path))],
    )
    assert first.send is False

    second = await handoff.check(
        {
            "prompt": "As discussed earlier, make the app noticeably faster.",
            "_skip_repo_lookup": True,
            **ctx2,
        },
        [Recipient(cli="antigravity", folder=str(tmp_path))],
    )
    assert second.send is True
    assert second.revised is True


async def test_workspace_tool_marks_voice_calls_to_skip_repo_lookup() -> None:
    seen: list[dict[str, Any]] = []

    class _Gateway:
        async def run(self, args: dict[str, Any], *, trace_id: str) -> dict[str, Any]:
            seen.append(args)
            return {"status": "created", "success": True, "agents": [{"terminal_id": "thread:1"}]}

    tool = WorkspaceOrchestrationTool(_Gateway())  # type: ignore[arg-type]
    ctx = ExecutionContext(
        uuid4(),
        "Start a new Antigravity agent",
        {"voice_confirm": True, "live_session_id": "call-42"},
        None,
    )
    result = await tool.execute(
        {"action": "create", "cli": "antigravity", "prompt": "Fix bug.\n\nDone when: tests pass."},
        ctx,
    )
    assert result.success is True
    assert seen and seen[0].get("_skip_repo_lookup") is True
    assert seen[0].get("_conversation_scope")


def test_catalog_scope_limits_live_catalog_to_requested_cli() -> None:
    installed = {"antigravity": True, "claude": True, "codex": True, "opencode": True}
    scoped = catalog_scope_for_launch(
        {"action": "create", "cli": "antigravity", "model": "Gemini 4 Neon"},
        installed,
        _coding_cli,
    )
    assert scoped == {"antigravity": True}

    unscoped = catalog_scope_for_launch(
        {"action": "create", "model": "Gemini 4 Neon"},
        installed,
        _coding_cli,
    )
    assert unscoped == installed


def test_house_checks_cache_reuses_disk_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "AGENTS.md").write_text("Run `pytest -q` before you commit.\n", encoding="utf-8")
    repo_facts._HOUSE_CHECKS_CACHE.clear()
    first = repo_facts.house_checks(tmp_path)
    assert "pytest -q" in first

    # Even if AGENTS.md is removed within the TTL, the cached disk result is returned.
    (tmp_path / "AGENTS.md").unlink()
    second = repo_facts.house_checks(tmp_path)
    assert second == first
