"""Unit tests for workflow account isolation, workflow routes, and ToolExecutor account scope."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from fastapi import FastAPI

from dodaios.accounts import APPROVED_ACCOUNT_EMAILS, AccountRegistry
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.plugin_token_store import (
    InMemoryBackend,
    Tokens,
    TokenStore,
    active_token_account,
)
from dodaios.core.protocols import ToolResult
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.ui.web.workflows_routes import router as workflows_router
from dodaios.workflows import WorkflowRunner, WorkflowStore
from dodaios.workflows.schema import ManualTrigger, SpeakStep, ToolCallStep, WorkflowDef


@pytest.fixture
async def wf_store(tmp_path: Path) -> WorkflowStore:
    s = WorkflowStore(tmp_path / "wf.sqlite")
    await s.init()
    yield s
    await s.close()


class _CaptureTool:
    name = "probe_tool"
    description = "probe"
    risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
    schema: dict[str, Any] = {"type": "object", "properties": {}}

    def __init__(self) -> None:
        self.seen_configs: list[dict[str, Any]] = []
        self.seen_token_accounts: list[str | None] = []

    async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
        self.seen_configs.append(dict(ctx.config))
        self.seen_token_accounts.append(active_token_account())
        return ToolResult(success=True, output={"ok": True})


class _AskTool(_CaptureTool):
    name = "send_email_probe"
    risk_tier: Literal["safe", "monitor", "ask", "block"] = "ask"


def test_workflow_def_normalizes_account_email_and_agent_id() -> None:
    wf = WorkflowDef(
        name="Scoped",
        trigger=ManualTrigger(),
        steps=(SpeakStep(text="ok"),),
        account_email="  user@example.com  ",
        agent_id="  agent-1  ",
    )
    assert wf.account_email == "user@example.com"
    assert wf.agent_id == "agent-1"

    blank = WorkflowDef(
        name="Blank",
        trigger=ManualTrigger(),
        steps=(SpeakStep(text="ok"),),
        account_email="   ",
        agent_id="",
    )
    assert blank.account_email is None
    assert blank.agent_id is None


@pytest.mark.asyncio
async def test_workflow_runner_forwards_account_context_to_tool_executor(
    wf_store: WorkflowStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    acct = APPROVED_ACCOUNT_EMAILS[0]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct, profile_dir="Profile 3")
    reg.bind_agent_account("agent-wf", acct)

    recorded: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []

    class _FakeExecutor:
        async def execute(
            self,
            tool: Any,
            args: dict[str, Any],
            *,
            user_utterance: str = "",
            config_snapshot: dict[str, Any] | None = None,
        ) -> ToolResult:
            recorded.append((tool.name, dict(args), config_snapshot))
            return ToolResult(success=True, output={"done": True})

    tool = _CaptureTool()
    runner = WorkflowRunner(
        store=wf_store,
        bus=EventBus(),
        tool_registry={"probe_tool": tool},
        tool_executor=_FakeExecutor(),
    )

    wf = WorkflowDef(
        name="Agent Scoped",
        trigger=ManualTrigger(),
        steps=(ToolCallStep(tool_name="probe_tool", args={"x": "{{input.val}}"}),),
        agent_id="agent-wf",
    )
    wid = await wf_store.upsert_workflow(wf)
    run_id = await runner.trigger(wid, input_data={"val": "hello"})

    for _ in range(100):
        await asyncio.sleep(0.01)
        run = await wf_store.get_run(run_id)
        if run and run["state"] in ("completed", "failed"):
            break
    else:
        pytest.fail("Workflow run did not finish")

    assert run["state"] == "completed"
    assert len(recorded) == 1
    tool_name, args, snap = recorded[0]
    assert tool_name == "probe_tool"
    assert args == {"x": "hello"}
    assert snap is not None
    assert snap["agent_id"] == "agent-wf"
    assert snap["account_email"] == acct
    assert snap["chrome_profile_dir"] == "Profile 3"


@pytest.mark.asyncio
async def test_workflow_runner_handles_unapproved_account_gracefully(
    wf_store: WorkflowStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    recorded: list[dict[str, Any] | None] = []

    class _FakeExecutor:
        async def execute(
            self,
            _tool: Any,
            _args: dict[str, Any],
            *,
            user_utterance: str = "",
            config_snapshot: dict[str, Any] | None = None,
        ) -> ToolResult:
            recorded.append(config_snapshot)
            return ToolResult(success=True, output={"ok": True})

    runner = WorkflowRunner(
        store=wf_store,
        bus=EventBus(),
        tool_registry={"probe_tool": _CaptureTool()},
        tool_executor=_FakeExecutor(),
    )
    wf = WorkflowDef(
        name="Unapproved",
        trigger=ManualTrigger(),
        steps=(ToolCallStep(tool_name="probe_tool"),),
        account_email="stranger@example.com",
    )
    wid = await wf_store.upsert_workflow(wf)
    run_id = await runner.trigger(wid)

    for _ in range(100):
        await asyncio.sleep(0.01)
        run = await wf_store.get_run(run_id)
        if run and run["state"] in ("completed", "failed"):
            break
    else:
        pytest.fail("Workflow run did not finish")

    assert run["state"] == "completed"
    assert recorded == [{"account_email": "stranger@example.com"}]


@pytest.mark.asyncio
async def test_tool_executor_scopes_execute_and_execute_confirmed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    acct = APPROVED_ACCOUNT_EMAILS[1]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct, profile_dir="Profile 4")
    reg.bind_agent_account("agent-exec", acct)

    token_store = TokenStore(InMemoryBackend())
    token_store.save("gmail", Tokens(access="tok-scoped"), account=acct)

    bus = EventBus()
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="ask")),
        ApprovalWorkflow(bus),
    )

    safe_tool = _CaptureTool()
    res = await executor.execute(
        safe_tool,
        {},
        config_snapshot={"approval_surface": "interactive", "agent_id": "agent-exec"},
    )
    assert res.success is True
    assert safe_tool.seen_configs[0]["account_email"] == acct
    assert safe_tool.seen_configs[0]["chrome_profile_dir"] == "Profile 4"
    assert safe_tool.seen_token_accounts == [acct]
    assert active_token_account() is None

    from uuid import uuid4

    ask_tool = _AskTool()
    tid = uuid4()
    deferred = await executor.execute(
        ask_tool,
        {},
        trace_id=tid,
        config_snapshot={"voice_confirm": True, "agent_id": "agent-exec"},
    )
    assert deferred.success is False
    resumed = await executor.execute_confirmed(
        tid,
        config_snapshot={"agent_id": "agent-exec"},
    )
    assert resumed.success is True
    assert ask_tool.seen_configs[0]["account_email"] == acct
    assert ask_tool.seen_configs[0]["chrome_profile_dir"] == "Profile 4"
    assert ask_tool.seen_token_accounts == [acct]


@pytest.mark.asyncio
async def test_workflows_routes_crud_and_account_fields(wf_store: WorkflowStore) -> None:
    app = FastAPI()
    app.include_router(workflows_router)
    app.state.workflow_store = wf_store
    app.state.workflow_runner = WorkflowRunner(store=wf_store, bus=EventBus())

    acct = APPROVED_ACCOUNT_EMAILS[0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        create = await client.post(
            "/api/workflows",
            json={
                "name": "Morning Mail",
                "trigger": {"type": "manual"},
                "steps": [{"kind": "speak", "text": "done"}],
                "account_email": f"  {acct}  ",
                "agent_id": "  mail-agent ",
            },
        )
        assert create.status_code == 201, create.text
        wid = create.json()["id"]

        listed = await client.get("/api/workflows")
        assert listed.status_code == 200
        items = listed.json()["workflows"]
        assert len(items) == 1
        assert items[0]["account_email"] == acct
        assert items[0]["agent_id"] == "mail-agent"

        detail = await client.get(f"/api/workflows/{wid}")
        assert detail.status_code == 200
        assert detail.json()["account_email"] == acct
        assert detail.json()["agent_id"] == "mail-agent"

        integ = await client.get("/api/workflows/integrations")
        assert integ.status_code == 200
        assert "telegram" in integ.json()

        runs = await client.get("/api/workflows/runs/")
        assert runs.status_code == 200
        assert runs.json() == {"runs": [], "total": 0}
