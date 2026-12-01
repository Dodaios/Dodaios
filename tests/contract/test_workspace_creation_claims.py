"""One user request may start several agents; its retries never start one twice.

Live 2026-11-30: "start an agent for each of these issues" opened the first
agent. Every other create of that turn failed with "Call ID reused with
different arguments.", sent in parallel, one after another, with a fresh
request_id, and again in the next turn. Nothing here starts a real agent: the
registry and the coding sessions are fakes.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agentic_ide.orchestration import WorkspaceOrchestrator
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.protocols import ExecutionContext
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from tests.contract import test_workspace_orchestration as support

rig = support.rig
runnable = support.runnable

CONFLICT = "Call ID reused with different arguments."
ORDER = "Start an agent for each of these issues."


def context(revision: int = 1) -> ExecutionContext:
    return ExecutionContext(
        uuid4(),
        ORDER,
        {
            "live_session_id": "voice-test",
            "task_revision": revision,
            "workspace_user_utterance": ORDER,
        },
        None,
    )


def order(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "action": "create",
        "workspace": "Personal Jarvis",
        "cli": "codex",
        "name": name,
        "prompt": f"Fix {name}",
        **extra,
    }


def panes(rig) -> int:
    return sum(len(owner.terminals) for owner in rig[1].sessions)


def agent_ids(results: list[Any]) -> set[str]:
    return {agent["terminal_id"] for result in results for agent in result.output["agents"]}


@pytest.fixture
def live(rig, runnable, tmp_path):
    """The voice session's own dispatch, down to the orchestrator."""

    class Executor:
        async def execute(self, tool, args, **kwargs):
            ctx = ExecutionContext(
                kwargs["trace_id"], kwargs["user_utterance"], kwargs["config_snapshot"], None
            )
            return await tool.execute(args, ctx)

    gateway = BrainSupervisorToolGateway(
        SimpleNamespace(_tools={}, _tool_executor=Executor()),
        workspace_tool=WorkspaceOrchestrationTool(rig[0]),
    )
    ledger = LiveLedger(tmp_path / "live.db")
    tools = LiveTools(gateway, ledger, "voice", language="en", backend_model="")
    tools.user_text = ORDER
    tools.revision = 1
    yield tools
    ledger.close()


async def call_tool(live: LiveTools, args: dict[str, Any]) -> dict[str, Any]:
    """One call as the model makes it: a fresh call ID, the tool wrapped in call_tool."""
    wrapped = {"name": "workspace-orchestrate", "arguments_json": json.dumps(args)}
    return await live.execute(uuid4().hex, "call_tool", wrapped, live.revision)


@pytest.mark.parametrize("parallel", [True, False], ids=["parallel", "sequential"])
async def test_call_tool_starts_every_agent_of_one_request(rig, live, parallel):
    before = panes(rig)
    orders = [order(name) for name in ("Telegram", "Updater", "Installer")]
    if parallel:
        results = await asyncio.gather(*(call_tool(live, args) for args in orders))
    else:
        results = [await call_tool(live, args) for args in orders]

    assert [result["success"] for result in results] == [True, True, True], results
    assert panes(rig) == before + 3
    assert len({r["output"]["agents"][0]["terminal_id"] for r in results}) == 3
    assert sorted(call["prompt"] for call in rig[2].calls) == sorted(
        args["prompt"] for args in orders
    )

    # Each retry arrives under a new call ID and reads its own receipt.
    again = await asyncio.gather(*(call_tool(live, args) for args in orders))
    assert [r["output"] for r in again] == [r["output"] for r in results]
    assert panes(rig) == before + 3
    assert len(rig[2].calls) == 3


async def test_call_tool_starts_several_agents_again_in_the_next_turn(rig, live):
    assert (await call_tool(live, order("Telegram")))["success"]
    live.revision = 2
    # As live: the model now also sent a request_id of its own.
    results = [
        await call_tool(live, order("Credentials")),
        await call_tool(live, order("Updater", request_id="fix-updater-a")),
        await call_tool(live, order("Repair", request_id="repair-a")),
    ]
    assert all(result["success"] for result in results), results
    assert len(rig[2].calls) == 4


async def test_parallel_identical_calls_open_one_agent(rig, live):
    before = panes(rig)
    results = await asyncio.gather(*(call_tool(live, order("Telegram")) for _ in range(4)))
    assert panes(rig) == before + 1
    assert len(rig[2].calls) == 1
    # The calls that did not create it answer with a receipt, never an error.
    assert all(
        result["success"] or result["output"]["status"] == "uncertain" for result in results
    )


async def test_a_call_with_one_call_id_and_other_arguments_is_still_refused(rig, live):
    first = {"name": "workspace-orchestrate", "arguments_json": json.dumps(order("Telegram"))}
    other = {"name": "workspace-orchestrate", "arguments_json": json.dumps(order("Updater"))}
    assert (await live.execute("call-1", "call_tool", first, 1))["success"]
    refused = await live.execute("call-1", "call_tool", other, 1)
    assert refused == {"success": False, "error": CONFLICT}
    assert len(rig[2].calls) == 1


async def test_a_typed_turn_with_one_trace_starts_several_agents(rig, runnable):
    # The brain's tool loop runs every call of a turn under the turn's trace ID.
    ctx = ExecutionContext(uuid4(), ORDER, {}, None)
    tool = WorkspaceOrchestrationTool(rig[0])
    results = [await tool.execute(order(name), ctx) for name in ("Telegram", "Updater")]
    assert all(result.success for result in results), results
    assert len(agent_ids(results)) == 2
    assert (await tool.execute(order("Updater"), ctx)).output == results[1].output
    assert len(rig[2].calls) == 2


async def test_receipts_of_several_creations_survive_a_restart(rig, runnable):
    orchestrator, registry, sessions = rig
    tool = WorkspaceOrchestrationTool(orchestrator)
    orders = [order("Telegram"), order("Updater", request_id="updater-a")]
    first = [await tool.execute(args, context()) for args in orders]
    before = panes(rig)

    reopened = WorkspaceOrchestrationTool(
        WorkspaceOrchestrator(registry, sessions, orchestrator.ledger)
    )
    again = [await reopened.execute(args, context()) for args in orders]
    assert [r.output for r in again] == [r.output for r in first]
    assert panes(rig) == before
    assert len(sessions.calls) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"count": 1},
        {"mode": "chat"},
        {"image_refs": []},
        {"model": ""},
        {"prompt": "  Fix Telegram\n"},
        {"request_id": "added-on-the-retry"},
    ],
    ids=lambda changes: next(iter(changes)),
)
async def test_a_retry_that_only_spells_out_defaults_reads_the_receipt(rig, runnable, changes):
    tool = WorkspaceOrchestrationTool(rig[0])
    first = await tool.execute(order("Telegram"), context())
    again = await tool.execute(order("Telegram", **changes), context())
    assert again.output == first.output
    assert len(rig[2].calls) == 1


async def test_an_own_request_id_cannot_move_to_other_work(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    before = panes(rig)
    first = await tool.execute(order("Telegram", request_id="job-a"), context())
    assert first.success
    receipt_id = first.output["request_id"]
    for reused in ("job-a", receipt_id):
        refused = await tool.execute(order("Updater", request_id=reused), context())
        assert not refused.success
        assert refused.output["status"] == "request_conflict"
        assert refused.output["error"] == CONFLICT
        assert refused.output["executed"] is False
        assert refused.output["creation"] == first.output
    assert panes(rig) == before + 1
    assert len(rig[2].calls) == 1
    # The refusal does not spend the work: without the foreign ID it starts.
    assert (await tool.execute(order("Updater"), context())).success


async def test_parallel_calls_cannot_share_one_own_request_id(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    results = await asyncio.gather(*(
        tool.execute(order(name, request_id="job-a"), context())
        for name in ("Telegram", "Updater")
    ))
    assert sorted(result.success for result in results) == [False, True]
    assert len(rig[2].calls) == 1


async def test_the_request_id_of_a_resolve_does_not_name_a_creation(rig, runnable):
    # One resolve finds the workspace; every create after it may carry its ID.
    resolved = await rig[0].run({"action": "resolve", "workspace": "Personal Jarvis"})
    tool = WorkspaceOrchestrationTool(rig[0])
    results = [
        await tool.execute(order(name, request_id=resolved["request_id"]), context())
        for name in ("Telegram", "Updater")
    ]
    assert all(result.success for result in results), results
    assert len(agent_ids(results)) == 2


@pytest.mark.parametrize(
    "changes",
    [{"prompt": "Correction: Fix Telegram another way"}, {"name": "Other name"}, {"count": 2}],
    ids=["same-name", "same-brief", "more-agents"],
)
async def test_a_changed_retry_is_not_a_second_task(rig, runnable, changes):
    tool = WorkspaceOrchestrationTool(rig[0])
    before = panes(rig)
    first = await tool.execute(order("Telegram"), context())
    refused = await tool.execute({**order("Telegram"), **changes}, context())
    assert not refused.success
    assert refused.output["status"] == "request_conflict"
    assert refused.output["creation"] == first.output
    assert panes(rig) == before + 1
    # A deliberate extra agent says so with an ID of its own.
    extra = await tool.execute(
        {**order("Telegram", request_id="extra"), **changes}, context()
    )
    assert extra.success, extra


async def test_a_new_request_id_cannot_repeat_work_whose_outcome_is_unknown(rig, runnable):
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow(args):
        entered.set()
        await release.wait()
        return {"delivery": "accepted", "submitted": True}

    rig[2].run = slow
    tool = WorkspaceOrchestrationTool(rig[0])
    task = asyncio.create_task(tool.execute(order("Telegram"), context()))
    await asyncio.wait_for(entered.wait(), 5)
    before = panes(rig)
    refused = await tool.execute(
        order("Telegram", model="gpt-6.2-sol", request_id="retry-b"), context()
    )
    assert refused.output["status"] == "request_conflict"
    assert refused.output["creation"]["status"] == "uncertain"
    assert panes(rig) == before
    # Other work of the same request does not wait for it.
    other = asyncio.create_task(tool.execute(order("Updater"), context()))
    release.set()
    results = await asyncio.gather(task, other)
    assert all(result.success for result in results), results
    assert panes(rig) == before + 1


async def test_a_new_request_id_cannot_repeat_an_unconfirmed_delivery(rig, runnable):
    rig[2].fail = True
    tool = WorkspaceOrchestrationTool(rig[0])
    first = await tool.execute(order("Telegram"), context())
    assert first.output["status"] == "created"
    assert [d["status"] for d in first.output["deliveries"]] == ["uncertain"]
    before = panes(rig)
    refused = await tool.execute(
        order("Telegram", model="gpt-6.2-sol", request_id="retry-b"), context()
    )
    assert refused.output["status"] == "request_conflict"
    assert panes(rig) == before


async def test_a_refused_creation_does_not_block_its_corrected_call(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    refused = await tool.execute(order("Telegram", cli="no such cli"), context())
    assert refused.output["status"] == "needs_clarification"
    corrected = await tool.execute(order("Telegram"), context())
    assert corrected.success, corrected
    assert len(rig[2].calls) == 1


async def test_every_created_agent_keeps_its_own_delivery(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    briefed = await tool.execute(order("Telegram"), context())
    empty = await tool.execute(order("Updater", prompt=""), context())

    def send(creation, prompt):
        return tool.execute(
            {
                "action": "send",
                "project_id": creation.output["project_id"],
                "workspace_id": creation.output["workspace_id"],
                "terminal_id": creation.output["agents"][0]["terminal_id"],
                "prompt": prompt,
            },
            context(),
        )

    # The first agent's brief belongs to its creation, although it is not the latest one.
    owned = await send(briefed, "Correction: another task")
    assert owned.output["status"] == "delivery_already_owned"
    assert owned.output["creation"] == briefed.output
    assert (await send(empty, "Fix Updater")).success
    assert not (await send(empty, "Correction: another task")).success
    assert len(rig[2].calls) == 2


async def test_a_task_given_out_in_a_folder_does_not_also_open_it_as_a_workspace(rig, runnable):
    tool = WorkspaceOrchestrationTool(rig[0])
    project = next(
        p for p in rig[0].graph()["projects"] if p["name"] == "Personal Jarvis"
    )
    opened = len(rig[1].sessions)
    assert (await tool.execute(order("Telegram"), context())).success
    refused = await tool.execute(
        {"action": "open_workspace", "folder": project["path"], "name": "Updater"}, context()
    )
    assert refused.output["status"] == "request_conflict"
    assert len(rig[1].sessions) == opened


async def test_every_new_task_of_a_request_has_its_brief_checked(rig, runnable, monkeypatch):
    checked = []

    async def gate(args, action):
        checked.append(args["prompt"])
        return args, None

    monkeypatch.setattr(rig[0], "_brief_gate", gate)
    tool = WorkspaceOrchestrationTool(rig[0])
    for name in ("Telegram", "Updater", "Telegram"):
        assert (await tool.execute(order(name), context())).success
    # The second task is checked too; the retry at the end is not.
    assert checked == ["Fix Telegram", "Fix Updater"]
