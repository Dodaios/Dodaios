"""Unit tests for the read-only ``list-skills`` MCP/brain tool."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dodaios.core.protocols import ExecutionContext
from dodaios.skills import skill_context
from dodaios.skills.list_tool import ListSkillsTool
from dodaios.skills.schema import Skill, SkillFrontmatter, SkillLifecycleState


def _skill(
    name: str,
    description: str,
    *,
    state: SkillLifecycleState = SkillLifecycleState.ACTIVE,
    tags: tuple[str, ...] = (),
    category: str = "workflow",
    resources: dict[str, tuple[str, ...]] | None = None,
) -> Skill:
    fm = SkillFrontmatter(name=name, description=description, tags=list(tags), category=category)
    return Skill(
        path=Path(f"/skills/{name}/SKILL.md"),
        frontmatter=fm,
        body="Follow these steps.",
        state=state,
        resources=resources or {"references": (), "scripts": (), "assets": (), "agents": ()},
    )


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(),
        user_utterance="list skills",
        config={},
        memory_read=None,
    )


@pytest.mark.asyncio
async def test_list_skills_filters_runnable_query_and_builtin(monkeypatch) -> None:
    tool = ListSkillsTool()
    assert tool.risk_tier == "safe"
    assert tool.is_action_tool is False

    skills = [
        _skill("deploy-check", "Check release checklist", tags=("release", "ci")),
        _skill("draft-idea", "Unreviewed draft", state=SkillLifecycleState.DRAFT),
        _skill("old-skill", "Turned off", state=SkillLifecycleState.DISABLED),
        _skill("memory-save", "Built-in memory helper"),
    ]
    fake_ctx = SimpleNamespace(registry=SimpleNamespace(list_all=lambda: skills))
    monkeypatch.setattr("dodaios.skills.list_tool.try_get_skill_context", lambda: fake_ctx)

    ctx = _ctx()
    all_res = await tool.execute({}, ctx)
    assert all_res.success is True
    names = [row["name"] for row in all_res.output["skills"]]
    # User skills come before built-ins; drafts and disabled skills are excluded.
    assert names == ["deploy-check", "memory-save"]
    assert all_res.output["skills"][0]["is_builtin"] is False
    assert all_res.output["skills"][1]["is_builtin"] is True
    assert all_res.output["total"] == 2

    user_only = await tool.execute({"include_builtin": False}, ctx)
    assert [row["name"] for row in user_only.output["skills"]] == ["deploy-check"]

    queried = await tool.execute({"query": "release"}, ctx)
    assert [row["name"] for row in queried.output["skills"]] == ["deploy-check"]

    limited = await tool.execute({"limit": 1}, ctx)
    assert len(limited.output["skills"]) == 1
    assert limited.output["truncated"] is True


@pytest.mark.asyncio
async def test_list_skills_returns_empty_without_skill_context(monkeypatch) -> None:
    monkeypatch.setattr("dodaios.skills.list_tool.try_get_skill_context", lambda: None)
    res = await ListSkillsTool().execute({}, _ctx())
    assert res.success is True
    assert res.output == {"skills": [], "total": 0}
    assert skill_context is not None
