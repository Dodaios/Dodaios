"""Every surface that runs without the owner says so, and then what cannot be undone waits.

``test_reversibility.py`` has the rule itself; here each layer that starts such work is run
against the real executor: a cron workflow, a scheduled agent task, a routine's chat turn, and
the same turn on a CLI seat, whose tool calls come back over HTTP in a context of their own.
"""

from __future__ import annotations

import asyncio
import contextvars
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import mcp.types as types
import pytest

from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant
from dodaios.agent_chat.tool_context import register_turn, restore_turn, unregister_turn
from dodaios.brain.manager import BrainManager
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyConfig
from dodaios.core.protocols import BrainDelta, ChatTurn, ToolResult, current_chat_turn
from dodaios.mcp import dodaios_tools_server as tools_server
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from dodaios.safety.reversibility import autonomy_origin, origin_refs, unattended_origin
from dodaios.safety.stop_hold import stop_holds
from dodaios.tasks.approval_bridge import TaskAutoApprover
from dodaios.tasks.runner import TaskRunner
from dodaios.tasks.schema import AgentAction, PluginGrant
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.schema import CronTrigger, ToolCallStep, WorkflowDef
from dodaios.workflows.store import WorkflowStore


class _Tool:
    description = "x"
    schema: dict[str, Any] = {"type": "object", "properties": {"path": {}}}

    def __init__(self, tier: str, reversibility: str) -> None:
        self.name = "notes_write"
        self.risk_tier = tier
        self.reversibility = reversibility
        self.calls: list[str | None] = []

    async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
        self.calls.append(ctx.approved_by)
        return ToolResult(True, "ok")


class _Brain:
    name = model = "fake"
    supports_tools = True
    context_window = 200_000
    asked = False

    async def complete(self, _request: Any) -> Any:
        if not self.asked:
            self.asked = True
            call = {"id": "1", "name": "notes_write", "input": {"path": "/x"}}
            yield BrainDelta(tool_call=call)
            yield BrainDelta(finish_reason="tool_use")
            return
        yield BrainDelta(content="done")
        yield BrainDelta(finish_reason="stop")


async def _cron_workflow(
    tool: _Tool, bus: EventBus, executor: ToolExecutor, tmp: Path, reason: str = "cron"
) -> None:
    store = WorkflowStore(tmp / "workflows.sqlite")
    await store.init()
    runner = WorkflowRunner(store=store, bus=bus)
    runner.attach_tools({tool.name: tool}, executor)
    step = ToolCallStep(tool_name=tool.name, args={"path": "/x"})
    workflow = WorkflowDef(name="n", trigger=CronTrigger(expression="0 9 * * *"), steps=(step,))
    workflow_id = await store.upsert_workflow(workflow)
    await runner.trigger(workflow_id, trigger_reason=reason)
    for _ in range(200):
        runs = await store.list_runs(workflow_id)
        if runs and runs[0]["state"] in ("completed", "failed"):
            await store.close()
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the workflow run did not end")


async def _scheduled_agent_task(
    tool: _Tool, bus: EventBus, executor: ToolExecutor, _tmp: Path
) -> None:
    manager = BrainManager(
        config=JarvisConfig(), bus=bus, tools={tool.name: tool}, tool_executor=executor
    )
    brain = _Brain()

    async def keep(attempts: Any, _selected: Any) -> Any:
        return attempts

    manager._get_brain = lambda _name, _model=None: brain  # type: ignore[method-assign]
    manager._task_provider_chain = lambda _intent: [("fake", "fake")]  # type: ignore[method-assign]
    manager._unattended_task_chain = keep  # type: ignore[method-assign]

    async def append_step(*_a: Any, **_k: Any) -> int:
        return 1

    runner = TaskRunner(
        store=SimpleNamespace(append_step=append_step), bus=bus, agent_brain=manager,
        auto_approver=TaskAutoApprover(bus),
    )
    action = AgentAction(
        prompt="write the file /x", plugin_grants=(PluginGrant(plugin_id=tool.name),)
    )
    await runner._run_agent("t1", action, None, {})


_ROUTINE_CHAT = "society:helper:routine:t1:r1"


def _arm_routine_chat(bus: EventBus, executor: ToolExecutor) -> str:
    async def deny(*_a: Any) -> str:
        return "deny"

    ref = f"agent-chat:{_ROUTINE_CHAT}"
    stance = "bypass" if executor._evaluator.bypass_permissions else "ask"
    ChatApprovalBridge(bus).arm(ref, ChatGrant(_ROUTINE_CHAT, "t", stance, set(), deny))
    return ref


async def _routine_on_a_brain_seat(
    tool: _Tool, bus: EventBus, executor: ToolExecutor, _tmp: Path
) -> None:
    snapshot = {"approval_surface": "interactive", "approval_ref": _arm_routine_chat(bus, executor)}
    with autonomy_origin("routine", task_id="t1", agent_id="helper"):  # as routine_runner does
        await executor.execute(tool, {"path": "/x"}, config_snapshot=snapshot)


async def _routine_on_a_cli_seat(
    tool: _Tool, bus: EventBus, executor: ToolExecutor, _tmp: Path
) -> None:
    _arm_routine_chat(bus, executor)
    runtime_refs.set_supervisor_tool_gateway(
        BrainSupervisorToolGateway(
            SimpleNamespace(_tool_executor=executor, _tools={tool.name: tool}, _config=None)
        )
    )
    handler = tools_server.build_server().request_handlers[types.CallToolRequest]

    async def request() -> None:  # the CLI calls back over HTTP: a context of its own
        tools_server.CHAT_SESSION_REF.set(_ROUTINE_CHAT)
        params = types.CallToolRequestParams(name=tool.name, arguments={"path": "/x"})
        await handler(types.CallToolRequest(method="tools/call", params=params))

    with autonomy_origin("routine", task_id="t1", agent_id="helper"):
        await asyncio.get_running_loop().create_task(request(), context=contextvars.Context())


@pytest.fixture(autouse=True)
def _restore_gateway() -> Any:
    previous = runtime_refs.get_supervisor_tool_gateway()
    yield
    runtime_refs.set_supervisor_tool_gateway(previous)


_SURFACES = pytest.mark.parametrize(
    "surface",
    [_cron_workflow, _scheduled_agent_task, _routine_on_a_brain_seat, _routine_on_a_cli_seat],
)


def _setup(
    tier: str, reversibility: str, mode: str = "bypass"
) -> tuple[_Tool, EventBus, ToolExecutor]:
    bus = EventBus()
    evaluator = RiskTierEvaluator(SafetyConfig(approval_mode=mode))
    executor = ToolExecutor(bus, evaluator, ApprovalWorkflow(bus), default_timeout_s=0.2)
    return _Tool(tier, reversibility), bus, executor


@_SURFACES
@pytest.mark.parametrize("tier", ["monitor", "ask"])
async def test_nothing_that_cannot_be_taken_back_runs_unasked(
    surface: Any, tier: str, tmp_path: Path
) -> None:
    tool, bus, executor = _setup(tier, "irreversible", mode="ask")
    await surface(tool, bus, executor, tmp_path)
    assert tool.calls == []


async def test_the_owners_stop_reaches_a_scheduled_task_that_is_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    complete = _Brain.complete

    async def stopped_while_it_thinks(self: Any, request: Any) -> Any:
        stop_holds().hold("everything", reason="the owner said stop")
        async for delta in complete(self, request):
            yield delta

    monkeypatch.setattr(_Brain, "complete", stopped_while_it_thinks)
    tool, bus, executor = _setup("monitor", "reversible")  # so only the stop can refuse it
    await _scheduled_agent_task(tool, bus, executor, tmp_path)
    assert tool.calls == []


@_SURFACES
async def test_what_can_be_taken_back_runs_on_every_surface(surface: Any, tmp_path: Path) -> None:
    tool, bus, executor = _setup("monitor", "reversible")
    await surface(tool, bus, executor, tmp_path)
    assert len(tool.calls) == 1


async def test_a_workflow_the_person_started_is_their_own_call(tmp_path: Path) -> None:
    tool, bus, executor = _setup("monitor", "irreversible")
    await _cron_workflow(tool, bus, executor, tmp_path, reason="manual")
    assert len(tool.calls) == 1


async def test_a_turns_origin_crosses_the_mcp_boundary() -> None:
    """A watchdog's turn in an ordinary chat, whose id says nothing about who started it."""
    turn = ChatTurn("chat-1", "t1", "check the job", False, "trace")
    seen: list[tuple[str, dict[str, str]]] = []

    async def request() -> None:
        with restore_turn("chat-1"):
            seen.append((unattended_origin(None), origin_refs()))
        seen.append((unattended_origin(None), origin_refs()))

    token = current_chat_turn.set(turn)
    with autonomy_origin("watchdog", session_id="chat-1"):
        registered = register_turn("chat-1")
    current_chat_turn.reset(token)
    try:
        await asyncio.get_running_loop().create_task(request(), context=contextvars.Context())
    finally:
        unregister_turn("chat-1", registered)
    assert seen == [("watchdog", {"session_id": "chat-1"}), ("", {})]


@pytest.mark.parametrize(("typed", "origin"), [(False, "routine"), (True, None)])
def test_only_a_turn_the_person_typed_makes_a_run_chat_theirs(
    typed: bool, origin: str | None
) -> None:
    turn = current_chat_turn.set(ChatTurn(_ROUTINE_CHAT, "t1", "go on", typed, "trace"))
    chat = tools_server.CHAT_SESSION_REF.set(_ROUTINE_CHAT)
    try:
        snapshot = tools_server.approval_snapshot()
    finally:
        tools_server.CHAT_SESSION_REF.reset(chat)
        current_chat_turn.reset(turn)
    assert snapshot.get("autonomy_origin") == origin
    if origin:
        assert (snapshot["agent_id"], snapshot["task_id"]) == ("helper", "t1")


@pytest.mark.parametrize("hint", [True, False, None])
def test_a_connected_tool_keeps_what_its_server_says_of_it(hint: bool | None) -> None:
    from dodaios.mcp.adapter import MCPToolAdapter
    from dodaios.mcp.client import _tool_to_dict

    tool = types.Tool(
        name="analyze_page", inputSchema={"type": "object"},
        annotations=None if hint is None else types.ToolAnnotations(readOnlyHint=hint),
    )
    client: Any = SimpleNamespace(spec=SimpleNamespace(name="service"))
    assert MCPToolAdapter(client, _tool_to_dict(tool)).says_read_only is hint
