"""Several different wishes in one message all happen, and none happens twice.

"Open project A with an agent and start another one in project B" was refused:
a request could not open a workspace beside any other creation. Nothing here
starts a real agent: the registry and the coding sessions are fakes.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.protocols import ExecutionContext
from tests.contract import test_workspace_creation_claims as claims
from tests.contract import test_workspace_orchestration as support

rig = support.rig
runnable = support.runnable
live = claims.live
call_tool = claims.call_tool
panes = claims.panes

WISH = "Open Personal Jarvis with an agent and start another one in Other project."


def project(rig, name: str) -> dict[str, Any]:
    return next(p for p in rig[0].graph()["projects"] if p["name"] == name)


def context() -> ExecutionContext:
    config = {
        "live_session_id": "voice-test",
        "task_revision": 1,
        "workspace_user_utterance": WISH,
    }
    return ExecutionContext(uuid4(), WISH, config, None)


def opening(rig, **extra: Any) -> dict[str, Any]:
    folder = project(rig, "Personal Jarvis")["path"]
    return {"action": "open_workspace", "folder": folder, "mode": "grid", "cli": "codex", **extra}


def another(**extra: Any) -> dict[str, Any]:
    return {
        "action": "create", "project": "Other project", "mode": "grid", "cli": "codex", **extra,
    }


@pytest.mark.parametrize("order", ["open-first", "create-first", "parallel"])
@pytest.mark.parametrize("briefs", ["no-task", "same-task", "two-tasks"])
async def test_open_one_project_and_start_an_agent_in_another(rig, live, order, briefs):
    tasks = {"no-task": ("", ""), "same-task": ("Run the tests", "Run the tests"),
             "two-tasks": ("Fix the mute", "Update the page")}[briefs]
    first, second = opening(rig, prompt=tasks[0]), another(prompt=tasks[1])
    before, spaces = panes(rig), len(rig[1].sessions)
    live.user_text = WISH
    if order == "parallel":
        results = await asyncio.gather(call_tool(live, first), call_tool(live, second))
    else:
        calls = [first, second] if order == "open-first" else [second, first]
        results = [await call_tool(live, args) for args in calls]

    assert [result["success"] for result in results] == [True, True], results
    assert len(rig[1].sessions) == spaces + 1
    assert panes(rig) == before + 2
    assert sorted(c["prompt"] for c in rig[2].calls) == sorted(t for t in tasks if t)

    # Both wishes again, under new call IDs: nothing happens twice.
    for args in (second, first):
        assert (await call_tool(live, args))["success"]
    assert len(rig[1].sessions) == spaces + 1
    assert panes(rig) == before + 2


async def test_one_message_opens_two_different_projects(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    spaces = len(rig[1].sessions)
    for name in ("Personal Jarvis", "Other project"):
        args = opening(rig, folder=project(rig, name)["path"])
        result = await tool.execute(args, context())
        assert result.success, result
    assert len(rig[1].sessions) == spaces + 2


@pytest.mark.parametrize("place", ["project", "folder"])
async def test_opening_a_project_for_a_task_does_not_start_a_second_agent(rig, runnable, place):
    """The task for the agent that opened with the workspace belongs to that agent."""
    tool = WorkspaceOrchestrationTool(rig[0])
    home = project(rig, "Personal Jarvis")
    assert (await tool.execute(opening(rig), context())).success
    before = panes(rig)
    where = {"project": home["name"]} if place == "project" else {"folder": home["path"]}
    args = {"action": "create", "mode": "grid", "cli": "codex", "prompt": "Fix the mute", **where}
    refused = await tool.execute(args, context())
    assert refused.output["status"] == "request_conflict"
    assert "send" in refused.output["reason"]
    assert panes(rig) == before


async def test_a_workspace_can_open_with_one_task_beside_a_second_task(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    opened = await tool.execute(opening(rig, prompt="Fix the mute"), context())
    assert opened.success, opened
    before = panes(rig)
    same = {"action": "create", "mode": "grid", "cli": "codex",
            "workspace_id": opened.output["workspace_id"]}
    repeated = await tool.execute({**same, "prompt": "Fix the mute"}, context())
    assert repeated.output["status"] == "request_conflict"
    assert panes(rig) == before
    assert (await tool.execute({**same, "prompt": "Update the page"}, context())).success
    assert panes(rig) == before + 1


async def test_two_coding_clis_can_get_the_same_task(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    before = panes(rig)
    for cli in ("codex", "claude"):
        result = await tool.execute(another(cli=cli, prompt="Review the change"), context())
        assert result.success, result
    assert panes(rig) == before + 2
    # The same CLI under its spoken name is still the same wish.
    again = another(cli="Claude Code", prompt="Review the change")
    refused = await tool.execute(again, context())
    assert refused.output["status"] == "request_conflict"
    assert panes(rig) == before + 2
