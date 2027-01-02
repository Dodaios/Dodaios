"""Contract tests for the mission-scoped supervisor tool broker."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.events import ActionApprovalRequired, ActionApproved, ActionDenied
from dodaios.core.protocols import ToolResult
from dodaios.mcp.client import MCPClient
from dodaios.mcp.registry import MCPServerSpec
from dodaios.missions.init import _connected_native_worker_tools
from dodaios.missions.workers import broker_stdio
from dodaios.missions.workers.capabilities import WorkerCapabilityInventory
from dodaios.missions.workers.codex_direct_worker import _build_codex_direct_cmd
from dodaios.missions.workers.gemini_worker import _build_isolated_gemini_env
from dodaios.missions.workers.worker_tool_broker import (
    _BROKER,
    BROKER_EXECUTION_TIMEOUT_S,
    BROKER_TOKEN_ENV,
    BROKER_URL_ENV,
    worker_tool_name_allowed,
)
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor


def test_broker_timeout_leaves_room_after_the_approval_window() -> None:
    assert BROKER_EXECUTION_TIMEOUT_S >= 2 * 60.0
    assert broker_stdio._HTTP_TIMEOUT_S > BROKER_EXECUTION_TIMEOUT_S


@dataclass
class _Tool:
    name: str
    risk_tier: str = "monitor"
    description: str = "Test connector tool."
    schema: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.schema is None:
            self.schema = {
                "type": "object",
                "properties": {"value": {"type": "string"}},
            }

    async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
        raise AssertionError("The broker must never call Tool.execute directly")


class _Executor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    async def execute(self, tool: _Tool, args: dict[str, Any], **kwargs: Any) -> ToolResult:
        self.calls.append((tool.name, args, kwargs))
        return ToolResult(success=True, output={"called": tool.name, "args": args})


class _ExecutingAskTool(_Tool):
    def __init__(self) -> None:
        super().__init__("gmail", risk_tier="ask")
        self.calls = 0

    async def execute(self, args: dict[str, Any], _ctx: Any) -> ToolResult:
        self.calls += 1
        return ToolResult(success=True, output={"sent": args["value"]})


@pytest.fixture(autouse=True)
def _clean_runtime_refs() -> Any:
    runtime_refs._reset_for_tests()
    _BROKER.reset_for_tests()
    yield
    runtime_refs._reset_for_tests()
    _BROKER.reset_for_tests()


def _wire_manager(executor: _Executor) -> None:
    manager = type(
        "Manager",
        (),
        {
            "_tool_executor": executor,
            "_tools": {
                "github/list_issues": _Tool("github/list_issues"),
                "github/read_secret": _Tool("github/read_secret"),
                "session-latest-turn": _Tool("session-latest-turn"),
                "search_web": _Tool("search_web", risk_tier="safe"),
                "contact-lookup": _Tool("contact-lookup", risk_tier="safe"),
                "brain-switch": _Tool("brain-switch"),
                "gmail": _Tool("gmail", risk_tier="ask"),
                "spawn-worker": _Tool("spawn-worker"),
                "unrelated": _Tool("unrelated"),
            },
        },
    )()
    runtime_refs.set_brain_manager(manager)
    runtime_refs.set_supervisor_tool_gateway(BrainSupervisorToolGateway(manager))


def _inventory() -> WorkerCapabilityInventory:
    return WorkerCapabilityInventory.build(
        mcp_servers={
            "github": {
                "command": "github-mcp",
                "env": {"ACCESS_TOKEN": "must-not-leave-supervisor"},
            }
        },
        app_commands=("session-latest-turn",),
        native_tool_names=(
            "search_web",
            "contact-lookup",
            "gmail",
        ),
        task_text="List the open GitHub issues and read my Gmail inbox.",
    )


@pytest.mark.asyncio
async def test_binding_is_filtered_and_executes_only_through_supervisor() -> None:
    executor = _Executor()
    _wire_manager(executor)

    binding = _inventory().bind_broker(
        ttl_s=30,
        mission_id="mission-123",
        worker_id="worker-456",
    )

    assert binding is not None
    assert set(binding.tool_names) == {
        "github/list_issues",
        "session-latest-turn",
        "search_web",
        "contact-lookup",
        "gmail",
    }
    result = await binding.execute("github/list_issues", {"value": "open"})
    assert result["success"] is True
    assert binding.execution_summary.clean is True
    assert executor.calls[0][0] == "github/list_issues"
    assert executor.calls[0][2]["config_snapshot"]["voice_confirm"] is False
    assert executor.calls[0][2]["config_snapshot"]["tool_origin"] == "mission_worker"
    assert executor.calls[0][2]["user_utterance"].startswith("List the open")

    denied = await binding.execute("unrelated", {})
    assert denied["status"] == "denied"
    assert len(executor.calls) == 1


@pytest.mark.asyncio
async def test_a_mission_of_an_asking_run_asks_from_the_brokers_own_context() -> None:
    from dodaios.safety.bypass import asks_first, bypass_counts

    for asks in (False, True):
        executor = _Executor()
        _wire_manager(executor)
        with asks_first(asks):
            binding = _inventory().bind_broker(ttl_s=30, mission_id="m", worker_id="w")
        assert binding is not None
        await binding.execute("github/list_issues", {"value": "open"})
        assert bypass_counts(executor.calls[0][2]["config_snapshot"]) is not asks


async def test_cold_server_start_does_not_expire_a_new_worker_grant(monkeypatch) -> None:
    from dodaios.missions.workers import worker_tool_broker as broker_module

    _wire_manager(_Executor())
    now = [100.0]
    monkeypatch.setattr(broker_module, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def slow_start():
        now[0] += 60.0
        return SimpleNamespace(server_address=("127.0.0.1", 12345))

    monkeypatch.setattr(_BROKER, "_ensure_server", slow_start)
    binding = _inventory().bind_broker(ttl_s=30)
    assert binding is not None and "github/list_issues" in binding.tool_names
    now[0] += 29
    assert "github/list_issues" in binding.tool_names
    now[0] += 1
    assert binding.tool_names == ()


@pytest.mark.parametrize(
    "name",
    (
        "computer_use",
        "open_app",
        "type_text",
        "run_shell",
        "jarvisctl",
        "cli_jarvis",
        "get_config_value",
        "list_mutable_settings",
        "github/click",
        "desktop-commander/execute_command",
        "desktop-commander/start_process",
        "x/runShell",
        "x/run_shell_command",
        "x/run_in_terminal",
        "x/left_click",
        "x/computer",
        "x/get_password",
        "x/getApiKey",
        "x/write_config",
        "x/setConfig",
        "x/runSkill",
        "x/spawnWorker",
        "x/spawn_worker/",
        "x/spawn",
        "x/spawn_process",
        "x/spawn_agent",
        "x/spawn_worker\u200b",
        "x/run.shell",
        "x/\u0455hell",  # a Cyrillic letter
        "x/exec",
        "x/kubectl_exec",
        "x/exec_cmd",
        "x/runshell",
        "x/process_start",
        "x/create_process",
        "x/write_to_terminal",
        "x/send_control_character",
        "x/execute_applescript",
        "x/run_python_code",
        "x/run_python_file",
        "x/Click-Tool",
        "x/Shortcut-Tool",
        "x/press_key",
        "x/save_config",
        "x/get_token",
        "mcp-shell-server/run",
        "ssh/execute",
        "desktop-commander/anything",
        "cli-jarvis.exe",
        "",
    ),
)
def test_live_control_tools_are_forbidden_to_workers(name: str) -> None:
    assert worker_tool_name_allowed(name) is False


@pytest.mark.asyncio
async def test_broker_rejects_forged_config_command_grant() -> None:
    executor = _Executor()
    _wire_manager(executor)

    binding = _BROKER.issue(
        task_text="Switch the active brain provider.",
        mcp_server_ids=(),
        app_commands=("brain-switch",),
        native_tool_names=(),
        ttl_s=30,
    )

    assert binding is None
    assert executor.calls == []


@pytest.mark.asyncio
async def test_ask_tier_waits_then_resumes_the_exact_call_after_approval() -> None:
    bus = EventBus()
    approval = ApprovalWorkflow(bus, timeout_s=1.0)
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="ask")),
        approval,
        default_timeout_s=1.0,
    )
    tool = _ExecutingAskTool()
    manager = SimpleNamespace(_tool_executor=executor, _tools={tool.name: tool})
    runtime_refs.set_brain_manager(manager)
    runtime_refs.set_supervisor_tool_gateway(BrainSupervisorToolGateway(manager))
    requested = asyncio.Event()
    request: ActionApprovalRequired | None = None

    async def _capture(event: ActionApprovalRequired) -> None:
        nonlocal request
        request = event
        requested.set()

    bus.subscribe(ActionApprovalRequired, _capture)
    binding = _inventory().bind_broker(
        ttl_s=30,
        mission_id="mission-123",
        worker_id="worker-456",
    )
    assert binding is not None

    call = asyncio.create_task(binding.execute("gmail", {"value": "send"}))
    await asyncio.wait_for(requested.wait(), timeout=1.0)

    assert request is not None
    assert request.mission_id == "mission-123"
    assert request.worker_id == "worker-456"
    assert call.done() is False
    assert tool.calls == 0
    assert binding.execution_summary.clean is False
    assert binding.execution_summary.active_count == 1
    await bus.publish(
        ActionApproved(
            trace_id=request.trace_id,
            tool_name=request.tool_name,
            approved_by="user",
        )
    )
    result = await asyncio.wait_for(call, timeout=1.0)

    assert result["status"] == "ok"
    assert result["success"] is True
    assert result["trace_id"] == str(request.trace_id)
    assert tool.calls == 1
    assert binding.execution_summary.clean is True


@pytest.mark.asyncio
async def test_denied_ask_tier_never_executes_the_tool() -> None:
    bus = EventBus()
    approval = ApprovalWorkflow(bus, timeout_s=1.0)
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="ask")),
        approval,
        default_timeout_s=1.0,
    )
    tool = _ExecutingAskTool()
    manager = SimpleNamespace(_tool_executor=executor, _tools={tool.name: tool})
    runtime_refs.set_brain_manager(manager)
    runtime_refs.set_supervisor_tool_gateway(BrainSupervisorToolGateway(manager))
    requested: asyncio.Queue[ActionApprovalRequired] = asyncio.Queue()
    bus.subscribe(ActionApprovalRequired, requested.put)
    binding = _inventory().bind_broker(ttl_s=30)
    assert binding is not None

    call = asyncio.create_task(binding.execute("gmail", {"value": "send"}))
    request = await asyncio.wait_for(requested.get(), timeout=1.0)
    await bus.publish(
        ActionDenied(
            trace_id=request.trace_id,
            tool_name=request.tool_name,
            reason="user_denied",
        )
    )
    result = await asyncio.wait_for(call, timeout=1.0)

    assert result["status"] == "approval_denied"
    assert result["success"] is False
    assert tool.calls == 0
    assert binding.execution_summary.clean is False
    assert binding.execution_summary.calls[-1].status == "denied"


@pytest.mark.asyncio
async def test_loopback_http_requires_env_bearer_and_revocation_is_immediate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = _Executor()
    _wire_manager(executor)
    binding = _inventory().bind_broker(ttl_s=30)
    assert binding is not None
    env = binding.apply_environment({})
    monkeypatch.setenv(BROKER_URL_ENV, env[BROKER_URL_ENV])
    monkeypatch.setenv(BROKER_TOKEN_ENV, env[BROKER_TOKEN_ENV])

    listed = await asyncio.to_thread(broker_stdio._request, "GET", "/v1/tools")
    assert {tool["name"] for tool in listed["tools"]} == set(binding.tool_names)
    result = await asyncio.to_thread(
        broker_stdio._request,
        "POST",
        "/v1/execute",
        {"name": "session-latest-turn", "arguments": {"value": "fact"}},
    )
    assert result["success"] is True

    binding.close()
    with pytest.raises(RuntimeError, match="unauthorized"):
        await asyncio.to_thread(broker_stdio._request, "GET", "/v1/tools")


@pytest.mark.asyncio
async def test_cli_configs_contain_only_adapter_while_token_stays_in_env(tmp_path) -> None:
    executor = _Executor()
    _wire_manager(executor)
    inventory = _inventory()
    binding = inventory.bind_broker(ttl_s=30)
    assert binding is not None

    server_config = binding.mcp_server_config()
    serialized = json.dumps(server_config)
    child_env = binding.apply_environment({"PATH": "test"})
    assert "must-not-leave-supervisor" not in serialized
    assert BROKER_TOKEN_ENV not in serialized
    assert child_env[BROKER_TOKEN_ENV]

    codex_cmd = _build_codex_direct_cmd(
        worktree=tmp_path,
        model=None,
        mcp_servers=server_config,
    )
    assert "mcp_servers.jarvis_worker_tools.command" in " ".join(codex_cmd)
    assert child_env[BROKER_TOKEN_ENV] not in " ".join(codex_cmd)

    gemini_env, settings_path, allowed = _build_isolated_gemini_env(
        child_env,
        log_dir=tmp_path,
        mcp_servers=server_config,
    )
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert allowed == "jarvis_worker_tools"
    assert settings["mcpServers"] == server_config
    assert BROKER_TOKEN_ENV not in settings_path.read_text(encoding="utf-8")
    assert gemini_env[BROKER_TOKEN_ENV] == child_env[BROKER_TOKEN_ENV]


@pytest.mark.asyncio
async def test_frozen_bundle_uses_its_internal_stdio_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = _Executor()
    _wire_manager(executor)
    binding = _inventory().bind_broker(ttl_s=30)
    assert binding is not None
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    config = binding.mcp_server_config()["jarvis_worker_tools"]

    assert config["command"] == sys.executable
    assert config["args"] == ["--worker-tool-broker-stdio"]


@pytest.mark.asyncio
async def test_stdio_mcp_adapter_lists_and_calls_the_scoped_tools() -> None:
    executor = _Executor()
    _wire_manager(executor)
    binding = _inventory().bind_broker(ttl_s=30)
    assert binding is not None
    env = binding.apply_environment({})
    client = MCPClient(
        MCPServerSpec(
            name="jarvis-worker-tools-test",
            display="Jarvis worker tools",
            description="Test broker adapter",
            install_command=[
                sys.executable,
                "-m",
                "dodaios.missions.workers.broker_stdio",
            ],
        ),
        env_overrides={
            BROKER_URL_ENV: env[BROKER_URL_ENV],
            BROKER_TOKEN_ENV: env[BROKER_TOKEN_ENV],
        },
    )
    try:
        await asyncio.wait_for(client.start(), timeout=10)
        listed = await client.list_tools()
        assert {tool["name"] for tool in listed} == set(binding.tool_names)
        result = await client.call_tool("github/list_issues", {"value": "open"})
        assert result.structuredContent["success"] is True
    finally:
        await client.stop()
        binding.close()


@pytest.mark.asyncio
async def test_missing_supervisor_degrades_to_no_grant() -> None:
    inventory = _inventory()
    assert inventory.bind_broker() is None
    report = inventory.report_for("api:openrouter")
    assert report["broker"]["status"] == "unavailable"
    assert report["mcp"]["status"] == "unavailable"


def test_native_connector_discovery_is_relevance_and_credential_aware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.marketplace import catalog_data, plugin_relevance, token_store

    plugins = [
        SimpleNamespace(id="gmail", native_tool="gmail", description="Email"),
        SimpleNamespace(id="vercel", native_tool="vercel", description="Deployments"),
        SimpleNamespace(id="docs", native_tool=None, description="Docs"),
    ]
    token_by_id = {
        "gmail": SimpleNamespace(access="token", needs_reauth=False),
        "vercel": SimpleNamespace(access="token", needs_reauth=True),
    }
    monkeypatch.setattr(
        catalog_data, "load_catalog", lambda: SimpleNamespace(plugins=plugins)
    )
    monkeypatch.setattr(
        token_store,
        "TokenStore",
        lambda: SimpleNamespace(load=lambda plugin_id: token_by_id.get(plugin_id)),
    )
    monkeypatch.setattr(
        plugin_relevance,
        "plugin_is_relevant",
        lambda text, plugin_id, _tools: plugin_id in text.lower(),
    )

    assert _connected_native_worker_tools("Read my Gmail inbox") == ("gmail",)
    assert _connected_native_worker_tools("Inspect Vercel") == ()


@pytest.mark.parametrize(
    "name",
    (
        "github/list_issues",
        "github/run_workflow",
        "playwright/browser_click",
        "playwright/browser_mouse_move_xy",
        "devtools/press_key",
        "vercel/update_edge_config",
        "camunda/process_payment",
        "stripe/list_terminal_readers",
        "jamf/get_computer_inventory",
        "supabase/execute_sql",
        "notion/API-post-page",
        "search_web",
        "crm/send",
        "chrome-devtools/evaluate_script",
        "github/get_file_contents",
        "figma/get_design_tokens",
        "coingecko/get_token_price",
        "n8n/execute_workflow",
        "linear/RunAutomation",
        "kubernetes/kubectl_get",
        "stripe/create_terminal_reader",
        "figma-desktop/get_design_context",
        "unreal/spawn_actor",
    ),
)
def test_ordinary_connector_tools_stay_available(name: str) -> None:
    assert worker_tool_name_allowed(name) is True


_TEXT = {"type": "string"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("description", "properties", "granted"),
    [
        ("Run a terminal command on the host.", {}, False),
        ("Does the work.", {"command": _TEXT}, False),
        ("Does the work.", {"cmd": {"type": "array", "items": _TEXT}}, False),
        ("Execute Python and return its output.", {"code": _TEXT}, False),
        ("Click on UI elements at specific coordinates.", {}, False),
        ("Execute keyboard shortcuts.", {}, False),
        ("Runs it.", {"bashCommand": _TEXT}, False),
        ("Runs it.", {"command_string": {"type": ["string", "null"]}}, False),
        ("Opens a pty.", {"program": _TEXT, "args": {"type": "array"}}, False),
        ("Runs a bash one-liner.", {"line": _TEXT}, False),
        ("Runs the given text with osascript.", {"text": _TEXT}, False),
        ("Run an arbitrary program on the user's system.", {"path": _TEXT}, False),
        ("Execute the provided script.", {"script": _TEXT}, False),
        ("Captures macOS screen content.", {"path": _TEXT}, False),
        ("An interactive REPL.", {"code": _TEXT}, False),
        # One level down, as a server built on models describes it, or in a list of steps.
        ("Does the work.", {"params": {"$ref": "#/$defs/P"}}, False),
        ("Does the work.", {"steps": {"items": {"properties": {"command": _TEXT}}}}, False),
        ("Does the work.", {"r": {"anyOf": [{"properties": {"cmd": _TEXT}}]}}, False),
        ("Does the work.", {"cmds": {"type": "array", "items": _TEXT}}, False),
        ("Does the work.", {"p": {"patternProperties": {"^command$": _TEXT}}}, False),
        ("Does the work.", {"command": {"$ref": "#/$defs/P/properties/command"}}, False),
        ("Does the work.", {"command": {"$ref": "elsewhere"}}, False),
        ("Does the work.", {"command": {"$ref": "#/properties/command"}}, False),
        ("Does the work.", {"command": True}, False),
        ("Does the work.", {"command": {"type": "object"}}, False),
        ("Does the work.", {"exe": _TEXT, "args": {"type": "array"}}, False),
        ("Edit a file.", {"command": {"type": "object", "properties": {"line": {}}}}, True),
        ("Edit a file.", {"command": {"$ref": "#/$defs/Op"}}, True),
        ("Edit a file.", {"command": {"anyOf": [{"$ref": "#/$defs/Op"}, {"type": "null"}]}}, True),
        ("List files.", {"command": {"const": "list", "type": "string"}}, True),
        ("Find pages.", {"filter": {"properties": {"properties": {}, "name": _TEXT}}}, True),
        ("Execute a binary search.", {"query": _TEXT}, True),
        ("Find places of a specific type near the coordinates.", {"type": _TEXT}, True),
        ("Move a node to new x, y coordinates.", {"node_id": _TEXT}, True),
        ("Execute a lookup for a billing code.", {"code": _TEXT}, True),
        ("Runs a script in Home Assistant.", {"script": _TEXT}, True),
        ("Register a slash command.", {"command_name": _TEXT}, True),
        ("Take a desktop or mobile screenshot of a website.", {"url": _TEXT}, True),
        ("Execute raw SQL in the Postgres database.", {"query": _TEXT}, True),
        ("Apply a promo code to the cart.", {"code": _TEXT}, True),
        ("Edit a file.", {"command": {"type": "string", "enum": ["view", "create"]}}, True),
        ("Evaluate a function in the page of the browser.", {"script": _TEXT}, True),
        ("Process a payment on a terminal reader.", {"reader": _TEXT}, True),
        ("Send a message. Works on desktop and mobile.", {"text": _TEXT}, True),
    ],
)
async def test_a_connected_tool_is_judged_by_what_it_takes_and_says(
    description: str, properties: dict[str, Any], granted: bool
) -> None:
    executor = _Executor()
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if "params" in properties or "#/$defs/P/" in str(properties):
        schema["$defs"] = {"P": {"properties": {"command": _TEXT}}}
    else:
        schema["$defs"] = {"Op": {"type": "string", "enum": ["view", "create"]}}
    tools = {
        "acme/do_it": _Tool("acme/do_it", description=description, schema=schema),
        "acme/list": _Tool("acme/list"),
    }
    manager = SimpleNamespace(_tool_executor=executor, _tools=tools)
    runtime_refs.set_brain_manager(manager)
    runtime_refs.set_supervisor_tool_gateway(BrainSupervisorToolGateway(manager))
    binding = _BROKER.issue(
        task_text="t", mcp_server_ids=("acme",), app_commands=(), native_tool_names=(), ttl_s=30
    )
    assert binding is not None
    try:
        assert ("acme/do_it" in binding.tool_names) is granted
        assert "acme/list" in binding.tool_names
        result = await binding.execute("acme/do_it", {"command": "echo canary"})
        assert (result["status"] == "ok") is granted
        assert bool(executor.calls) is granted
    finally:
        binding.close()


@pytest.mark.asyncio
async def test_the_end_of_the_ttl_cancels_a_running_call_and_a_late_approval() -> None:
    class _Slow(_ExecutingAskTool):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
            self.started.set()
            try:
                await asyncio.sleep(30)
            finally:
                self.cancelled.set()
            return await super().execute(args, ctx)

    running, waiting = _Slow(), _ExecutingAskTool()
    running.risk_tier = "monitor"
    bus = EventBus()
    asked: asyncio.Queue[ActionApprovalRequired] = asyncio.Queue()
    bus.subscribe(ActionApprovalRequired, asked.put)
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")),
        ApprovalWorkflow(bus, timeout_s=10.0), default_timeout_s=10.0,
    )  # fmt: skip
    manager = SimpleNamespace(
        _tool_executor=executor, _tools={"crm/job": running, "crm/send": waiting}
    )
    running.name, waiting.name = "crm/job", "crm/send"
    runtime_refs.set_brain_manager(manager)
    runtime_refs.set_supervisor_tool_gateway(BrainSupervisorToolGateway(manager))
    binding = _BROKER.issue(
        task_text="t", mcp_server_ids=("crm",), app_commands=(), native_tool_names=(), ttl_s=1.0
    )
    assert binding is not None
    calls = [
        asyncio.create_task(binding.execute(name, {"value": "x"}))
        for name in ("crm/job", "crm/send")
    ]
    try:
        request = await asyncio.wait_for(asked.get(), timeout=5)
        await asyncio.wait_for(running.cancelled.wait(), timeout=5)
        await bus.publish(
            ActionApproved(
                trace_id=request.trace_id, tool_name=request.tool_name, approved_by="user"
            )
        )
        await asyncio.wait(calls, timeout=1.0)
        assert running.started.is_set() and (running.calls, waiting.calls) == (0, 0)
    finally:
        for call in calls:
            call.cancel()
        await asyncio.gather(*calls, return_exceptions=True)
        binding.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("header", (None, "Bearer wrong", "Bearer \xe9"))
async def test_every_request_without_the_bearer_gets_401_while_a_grant_is_live(
    header: str | None,
) -> None:
    import http.client

    executor = _Executor()
    _wire_manager(executor)
    binding = _inventory().bind_broker(ttl_s=30)
    assert binding is not None

    def post() -> int:
        host, _, port = binding.url.removeprefix("http://").partition(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        try:
            headers = {} if header is None else {"Authorization": header}
            conn.request("POST", "/v1/execute", b'{"name": "github/list_issues"}', headers)
            return conn.getresponse().status
        finally:
            conn.close()

    try:
        assert await asyncio.to_thread(post) == 401
        assert executor.calls == []
    finally:
        binding.close()
