"""Voice keeps everyday tools callable and matches chat tool schemas and skill execution."""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from dodaios.brain.lead_manifest import LEAD_MANIFEST
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core.live_config import LiveConfig
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.live import native, runtime
from dodaios.live import session as session_mod
from dodaios.live.config import build_backend_config, build_session_config
from dodaios.live.coordination import NAMED_TOOLS
from dodaios.live.native import NativeLiveVoiceSession, _fit_declarations
from dodaios.live.session import LiveVoiceSession
from dodaios.live.state import LiveLedger
from dodaios.live.subscription import SubscriptionLiveVoiceSession
from dodaios.live.tools import VOICE_PARITY_TOOLS, LiveTools
from dodaios.plugins.tool.create_skill import CreateSkillTool
from dodaios.plugins.tool.media_control import MediaControlTool
from dodaios.plugins.tool.run_shell import RunShellTool
from dodaios.plugins.tool.run_skill import RunSkillTool
from dodaios.plugins.tool.search_web import SearchWebTool
from dodaios.realtime.protocol import RealtimeEvent
from dodaios.skills.registry import SkillRegistry
from dodaios.skills.runner import SkillRunner
from dodaios.skills.skill_context import SkillContext, set_skill_context, try_get_skill_context
from tests.fakes.fake_native_voice import (
    FakeToolGateway,
    gemini_like_provider,
    local_voice_like_provider,
)
from tests.fakes.fake_subscription_session import (
    ScriptedSubscriptionReasoning,
    SubscriptionConnection,
    completed_response,
    spoken_result,
    subscription_provider,
)

PARITY = tuple(sorted(VOICE_PARITY_TOOLS))
_PROVIDER_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def descriptors():
    return tuple(
        SupervisorToolDescriptor(
            name,
            f"Use {name}. " + "Detail. " * 80,
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Query. " * 100},
                },
                "required": ["query"],
            },
            "safe",
        )
        for name in PARITY
    )


def _declared_canon_map(declarations: list[dict] | tuple[dict, ...]) -> dict[str, dict]:
    return {native._declared_name(d): d for d in declarations}


def _structural_schema(schema: dict) -> dict:
    ignored = {
        "description", "examples", "title", "$comment", "default", "minimum", "maximum",
        "minLength", "maxLength", "minItems", "maxItems", "pattern", "format",
    }

    def strip(val):
        if isinstance(val, list):
            return [strip(v) for v in val]
        if not isinstance(val, dict):
            return val
        out = {}
        for k, v in val.items():
            if k in ignored:
                continue
            if k in {"properties", "patternProperties", "$defs", "definitions"} and isinstance(
                v, dict
            ):
                out[k] = {n: strip(c) for n, c in v.items()}
            else:
                out[k] = strip(v)
        return out

    return strip(schema)


@pytest.fixture
def tools():
    ledger = LiveLedger(":memory:")
    result = LiveTools(
        FakeToolGateway(descriptors()), ledger, "parity", language="en", backend_model=""
    )
    yield result
    ledger.close()


@pytest.mark.parametrize("deferred", [False, True])
async def test_parity_tools_are_direct_and_callable(tools, deferred):
    declared_list = tools.declarations(defer_catalog=deferred)
    for decl in declared_list:
        assert _PROVIDER_NAME_RE.fullmatch(decl["name"]), decl["name"]
    declared = _declared_canon_map(declared_list)
    assert set(PARITY) <= declared.keys()
    for name in PARITY:
        assert declared[name]["parameters"]["required"] == ["query"]
        wire_name = declared[name]["name"]
        result = await tools.execute(f"call-{name}", wire_name, {"query": "example"}, 0)
        assert result["success"], (name, result)
    assert [name for name, _ in tools.gateway.calls] == list(PARITY)


def test_native_budget_reserves_parity_before_catalog_fillers(tools):
    crowded = [
        {
            "name": f"filler{i}",
            "description": f"filler{i}: Other tool.",
            "parameters": {"type": "object", "properties": {}},
        }
        for i in range(40)
    ]
    fitted = _fit_declarations(crowded + tools.declarations(), 12_000)
    assert set(PARITY) <= {native._declared_name(d) for d in fitted}
    assert len(json.dumps(fitted)) <= 12_000


def test_voice_tool_schemas_match_chat_tool_schemas():
    class StubTool:
        risk_tier = "safe"
        is_action_tool = False
        description = "Stub tool"
        schema = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}

        async def execute(self, args, ctx):
            return ToolResult(True, {})

    run_shell = RunShellTool()
    search_web = SearchWebTool()
    run_skill = RunSkillTool()
    create_skill = CreateSkillTool()
    media = MediaControlTool()
    spawn_worker = StubTool()
    spawn_worker.name = "spawn-worker"
    delegate_to_agent = StubTool()
    delegate_to_agent.name = "delegate-to-agent"
    memory_search = StubTool()
    memory_search.name = "memory-search"
    workspace = StubTool()
    workspace.name = "workspace-orchestrate"
    workspace.gateway = None

    chat_registry = {
        run_shell.name: run_shell,
        search_web.name: search_web,
        run_skill.name: run_skill,
        create_skill.name: create_skill,
        media.name: media,
        "spawn-worker": spawn_worker,
        "delegate-to-agent": delegate_to_agent,
        "memory-search": memory_search,
    }
    manager = SimpleNamespace(
        _tools=chat_registry,
        _config=SimpleNamespace(computer_use=SimpleNamespace(enabled=True)),
    )
    chat_hands = {
        name: StubTool()
        for name in (
            "society_request_connect",
            "society_ask_user",
            "request_browser_takeover",
            "society_request_credential",
            "society_request_login",
        )
    }
    for name, hand in chat_hands.items():
        hand.name = name

    gateway = BrainSupervisorToolGateway(
        manager,
        workspace_tool=workspace,
        lead_session=lambda sid: sid == "lead",
        lead_hands=lambda _sid: chat_hands,
    )

    lead_tools = gateway.lead_session_tools("lead")
    voice_by_name = {d.name: d for d in gateway.voice_catalog()}
    expected_shared = set(
        LEAD_MANIFEST.expected_lead_from_voice(voice_by_name.keys(), chat_registry.keys())
    )
    assert set(lead_tools.keys()) == expected_shared

    for name in ("run_shell", "search_web", "run-skill", "create-skill", "media_control",
                 "spawn-worker", "delegate-to-agent", "memory-search"):
        assert name in voice_by_name
        assert voice_by_name[name].input_schema == lead_tools[name].schema

    ledger = LiveLedger(":memory:")
    try:
        live_tools = LiveTools(gateway, ledger, "schema-parity", language="en", backend_model="")
        for deferred in (True, False):
            decls = live_tools.declarations(defer_catalog=deferred)
            by_canon = _declared_canon_map(decls)
            for name in ("run_shell", "search_web", "run-skill", "create-skill", "media_control"):
                assert name in by_canon
                assert _PROVIDER_NAME_RE.fullmatch(by_canon[name]["name"])
                assert _structural_schema(by_canon[name]["parameters"]) == _structural_schema(
                    lead_tools[name].schema
                )
    finally:
        ledger.close()


async def test_alias_prefix_and_underscore_resolution_executes_chat_tools():
    class ExecGateway(FakeToolGateway):
        async def execute(self, name: str, arguments: dict, request):
            self.calls.append((name, arguments))
            return ToolResult(True, {"tool": name, "args": arguments})

    descs = (
        SupervisorToolDescriptor(
            "run-skill", RunSkillTool.description, RunSkillTool.schema, "monitor"
        ),
        SupervisorToolDescriptor(
            "run_shell", RunShellTool.description, RunShellTool.schema, "monitor"
        ),
        SupervisorToolDescriptor(
            "spawn-worker",
            "Spawn worker.",
            {"type": "object", "properties": {"task": {"type": "string"}}},
            "monitor",
        ),
        SupervisorToolDescriptor(
            "search_web", SearchWebTool.description, SearchWebTool.schema, "safe"
        ),
    )
    gateway = ExecGateway(descs)
    ledger = LiveLedger(":memory:")
    live_tools = LiveTools(gateway, ledger, "alias-exec", language="en", backend_model="")
    try:
        # Simulate deferred mode (self._names not populated with run-skill or spawn-worker).
        live_tools.declarations(defer_catalog=True)

        res1 = await live_tools.execute("c1", "run_skill", {"skill_name": "morning-routine"}, 0)
        assert res1["success"] and res1["output"]["tool"] == "run-skill"

        res2 = await live_tools.execute(
            "c2", "jarvis_run_skill", {"skill_name": "morning-routine"}, 0
        )
        assert res2["success"] and res2["output"]["tool"] == "run-skill"

        res3 = await live_tools.execute("c3", "default:run_shell", {"command": "echo hi"}, 0)
        assert res3["success"] and res3["output"]["tool"] == "run_shell"

        res4 = await live_tools.execute(
            "c4", "call_tool", {"name": "spawn_worker", "arguments_json": '{"task": "go"}'}, 0
        )
        assert res4["success"] and res4["output"]["tool"] == "spawn-worker"

        discovered = await live_tools.execute("c5", "discover_tools", {"query": "run_skill"}, 0)
        assert [t["name"] for t in discovered["tools"]] == ["run-skill"]
        assert discovered["tools"][0]["parameters"] == RunSkillTool.schema
    finally:
        ledger.close()


async def test_voice_executes_real_inline_and_mission_skills_and_injects_roster(tmp_path):
    inline_dir = tmp_path / "morning-routine"
    inline_dir.mkdir()
    (inline_dir / "SKILL.md").write_text(
        "---\n"
        "name: morning-routine\n"
        "description: Run the user's morning news and weather routine.\n"
        "when_to_use: When the user asks for their morning routine.\n"
        "execution: inline\n"
        "triggers:\n"
        "  - type: voice\n"
        "    pattern: morning routine\n"
        "---\n\n"
        "Search the web for today's headlines and summarize.\n",
        encoding="utf-8",
    )
    mission_dir = tmp_path / "deep-audit"
    mission_dir.mkdir()
    (mission_dir / "SKILL.md").write_text(
        "---\n"
        "name: deep-audit\n"
        "description: Run a background repository audit.\n"
        "execution: mission\n"
        "---\n\n"
        "Audit the repository thoroughly.\n",
        encoding="utf-8",
    )

    registry = SkillRegistry(tmp_path)
    registry.reload_sync()
    prev_ctx = try_get_skill_context()
    set_skill_context(SkillContext(registry=registry, runner=SkillRunner(registry)))

    run_skill_tool = RunSkillTool()
    run_shell_tool = RunShellTool()
    search_web_tool = SearchWebTool()

    class RealSkillGateway:
        def __init__(self):
            self._tools = {
                "run-skill": run_skill_tool,
                "run_shell": run_shell_tool,
                "search_web": search_web_tool,
            }
            self.calls = []

        def catalog(self):
            return tuple(
                SupervisorToolDescriptor(
                    t.name, t.description, t.schema, t.risk_tier,
                    yields_instructions_only=getattr(t, "yields_instructions_only", False),
                )
                for t in self._tools.values()
            ) + (
                SupervisorToolDescriptor(
                    "spawn-worker",
                    "Spawn worker.",
                    {"type": "object", "properties": {"task": {"type": "string"}}},
                    "monitor",
                ),
            )

        async def execute(self, name: str, arguments: dict, request):
            self.calls.append((name, arguments))
            if name == "spawn-worker":
                return ToolResult(True, {"spawned": arguments})
            tool = self._tools[name]
            ctx = SimpleNamespace(
                user_utterance=request.user_utterance, config=request.config_snapshot
            )
            return await tool.execute(arguments, ctx)

        async def cancel_pending(self, trace, *, reason=""):
            return True

    ledger = LiveLedger(":memory:")
    try:
        gateway = RealSkillGateway()
        live_tools = LiveTools(gateway, ledger, "skill-exec", language="en", backend_model="")
        decls = live_tools.declarations(defer_catalog=True)

        # Verify session config injects [Installed skills] when run-skill is declared.
        cfg = LiveConfig(configured=True, backend_model="gpt-5-mini", web_search=False)
        session_cfg = build_session_config(
            cfg, language="en", tools=decls, identity="You are Jarvis."
        )
        instructions = session_cfg["delegation"]["responses"]["instructions"]
        assert "[Installed skills]" in instructions
        assert "morning-routine" in instructions
        assert "deep-audit" in instructions

        # Inline skill execution via declared alias jarvis_run_skill.
        inline_res = await live_tools.execute(
            "s1", "jarvis_run_skill", {"skill_name": "Morning Routine"}, 0
        )
        assert inline_res["success"] is True
        assert inline_res["output"]["skill_name"] == "morning-routine"
        assert inline_res["output"]["execution"] == "inline"
        assert "headlines" in inline_res["output"]["instructions"]

        # Mission skill execution followed by spawn_worker (resolved to spawn-worker).
        mission_res = await live_tools.execute(
            "s2", "run_skill", {"skill_name": "deep-audit"}, 0
        )
        assert mission_res["success"] is True
        assert mission_res["output"]["execution"] == "mission"
        assert "spawn_worker" in mission_res["output"]["directive"]

        spawn_res = await live_tools.execute(
            "s3", "spawn_worker", {"task": mission_res["output"]["instructions"]}, 0
        )
        assert spawn_res["success"] is True
        assert ("spawn-worker", {"task": "Audit the repository thoroughly."}) in gateway.calls

        # Real run_shell execution.
        shell_res = await live_tools.execute(
            "s4", "run_shell", {"command": "echo voice_shell_ok"}, 0
        )
        assert shell_res["success"] is True
        assert "voice_shell_ok" in str(shell_res["output"])

        # Subscription backend gets both [Installed skills] and [Matched skill] hint.
        sub = object.__new__(SubscriptionLiveVoiceSession)
        sub._tools = live_tools
        sub._config = SimpleNamespace(
            live=LiveConfig(configured=True, backend_model="gpt-5", web_search=False),
            brain=SimpleNamespace(reply_language="en"),
        )
        sub._language = "en"
        sub._conversation_language = "en"
        backend = await sub._backend_config(
            "please run my morning routine", application_event=False
        )
        assert "[Installed skills]" in backend["instructions"]
        assert "[Matched skill: morning-routine]" in backend["instructions"]
    finally:
        ledger.close()
        set_skill_context(prev_ctx)


@pytest.mark.parametrize("session_type", [LiveVoiceSession, SubscriptionLiveVoiceSession])
async def test_continuous_refresh_updates_backend(tools, session_type):
    session = object.__new__(session_type)
    session._tools = tools
    session._connection = SubscriptionConnection()
    session._config = SimpleNamespace(
        live=LiveConfig(configured=True, backend_model="test-model", web_search=False)
    )
    session._base_session_config = {
        "audio": {"output": {"voice": "kept"}},
        "delegation": {"type": "responses", "responses": {"tools": [], "model": "kept"}},
    }
    if session_type is SubscriptionLiveVoiceSession:
        session._base_session_config["delegation"] = {"type": "client"}
    session._declared_tool_catalog_version = None
    await session._refresh_tool_declarations()
    # A names-only/versionless gateway must still detect newly connected tools.
    tools.gateway._descriptors += (
        SupervisorToolDescriptor("new_mcp", "New tool", {"type": "object"}, "safe"),
    )
    await session._refresh_tool_declarations()
    if session_type is LiveVoiceSession:
        assert session._connection.sent
        update = session._connection.sent[-1]
        assert update["type"] == "session.update"
        backend = update["session"]["delegation"]["responses"]
        assert set(PARITY) <= {native._declared_name(d) for d in backend["tools"]}
        assert "new_mcp" in next(
            d for d in backend["tools"] if d["name"] == "discover_tools"
        )["description"]
        assert backend["model"] == "kept"
    else:
        assert not session._connection.sent
        session._identity = ""
        session._conversation_language = "en"
        backend = await session._backend_config("", application_event=True)
        assert set(PARITY) <= {native._declared_name(d) for d in backend["tools"]}
        assert "new_mcp" in next(
            d for d in backend["tools"] if d["name"] == "discover_tools"
        )["description"]
    assert session._base_session_config["audio"]["output"]["voice"] == "kept"


async def test_native_refresh_retries_after_transport_failure(tools):
    session = object.__new__(NativeLiveVoiceSession)
    session._tools = tools
    session._native_config = None
    session._provider = SimpleNamespace(name="test", tool_declaration_budget_tokens=2_000)
    session._config = SimpleNamespace(
        voice=SimpleNamespace(realtime_tool_declaration_budget_tokens=0)
    )
    from tests.fakes.fake_realtime import FakeRealtimeWire

    wire = FakeRealtimeWire([])
    session._connection = wire
    session._declared_tool_catalog_version = None
    original = wire.update_session

    async def fail(**kwargs):
        raise OSError("temporary transport failure")

    wire.update_session = fail
    await session._refresh_native_tool_declarations()
    wire.update_session = original
    await session._refresh_native_tool_declarations()
    assert wire.session_updates
    assert set(PARITY) <= {native._declared_name(d) for d in wire.session_updates[-1]["tools"]}


def test_subscription_backend_keeps_direct_parity(tools):
    cfg = LiveConfig(configured=True, backend_model="test-model", web_search=False)
    backend = build_backend_config(cfg, language="en", tools=tools.declarations(defer_catalog=True))
    assert set(PARITY) <= {native._declared_name(d) for d in backend["tools"]}


async def test_reconcile_catalog_wires_tool_surface_and_exposes_new_mcp(monkeypatch):
    import dodaios.brain.tool_surface as tool_surface
    import dodaios.core.runtime_refs as runtime_refs

    gateway = FakeToolGateway(descriptors())
    fake_manager = SimpleNamespace(refreshes=0)

    async def fake_reconcile(manager):
        assert manager is fake_manager
        manager.refreshes += 1
        if not any(d.name == "plugin_slack" for d in gateway._descriptors):
            gateway._descriptors += (
                SupervisorToolDescriptor(
                    "plugin_slack", "Send Slack message.", {"type": "object"}, "safe"
                ),
            )

    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: fake_manager)
    monkeypatch.setattr(tool_surface, "reconcile_tool_surface_async", fake_reconcile)
    ledger = LiveLedger(":memory:")
    live_tools = LiveTools(gateway, ledger, "reconcile", language="en", backend_model="")
    try:
        await live_tools.reconcile_catalog()
        assert fake_manager.refreshes == 1
        deferred = {d["name"]: d for d in live_tools.declarations(defer_catalog=True)}
        assert "plugin_slack" in deferred["discover_tools"]["description"]
        full = {d["name"] for d in live_tools.declarations(defer_catalog=False)}
        assert "jarvis_plugin_slack" in full
    finally:
        ledger.close()


@pytest.mark.parametrize(
    "make_provider",
    [gemini_like_provider, local_voice_like_provider],
    ids=["gemini-like", "local-voice-like"],
)
async def test_native_voice_declares_parity_executes_search_and_reconciles_on_turn(
    make_provider, monkeypatch, tmp_path
):
    import dodaios.brain.tool_surface as tool_surface
    import dodaios.core.runtime_refs as runtime_refs

    monkeypatch.setattr(runtime, "_active", {})
    monkeypatch.setattr(runtime, "_opening", set())
    monkeypatch.setattr(native, "user_data_dir", lambda: tmp_path)
    named = tuple(
        SupervisorToolDescriptor(
            name,
            f"Use {name}. " + "Detail. " * 40,
            {"type": "object", "properties": {"action": {"type": "string"}}},
            "monitor",
        )
        for name in NAMED_TOOLS
        if name != "task_status"
    )
    fillers = tuple(
        SupervisorToolDescriptor(
            f"extra_{i:02d}",
            f"Extra {i}.",
            {"type": "object", "properties": {"value": {"type": "string"}}},
            "safe",
        )
        for i in range(30)
    )
    initial_descriptors = tuple(d for d in descriptors() if d.name != "spotify")
    gateway = FakeToolGateway(initial_descriptors + named + fillers)
    monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: gateway)

    reconcile_calls = 0
    connect_plugin = False

    async def fake_reconcile(manager):
        nonlocal reconcile_calls
        reconcile_calls += 1
        if connect_plugin and not any(d.name == "spotify" for d in gateway._descriptors):
            spotify_desc = next(d for d in descriptors() if d.name == "spotify")
            gateway._descriptors += (
                spotify_desc,
                SupervisorToolDescriptor("mcp_github", "Query GitHub.", {"type": "object"}, "safe"),
            )

    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: SimpleNamespace())
    monkeypatch.setattr(tool_surface, "reconcile_tool_surface_async", fake_reconcile)

    provider = (
        make_provider(tool_declaration_budget_tokens=3_000)
        if make_provider is local_voice_like_provider
        else make_provider()
    )
    frames: list[dict] = []

    async def send_json(frame):
        frames.append(frame)

    async def send_binary(_data):
        return None

    session = NativeLiveVoiceSession(
        session_id="native-parity",
        send_json=send_json,
        send_binary=send_binary,
        providers=[provider],
        config=SimpleNamespace(
            brain=SimpleNamespace(reply_language="auto", providers={}, realtime=None),
            voice=SimpleNamespace(realtime_tool_declaration_budget_tokens=0),
        ),
    )
    await session.handle_control({"type": "audio_start", "sample_rate": 48000})
    try:
        opened_tools = provider.opened_with[0].tools
        declared = {native._declared_name(tool) for tool in opened_tools} | {
            tool["name"] for tool in opened_tools
        }
        expected_initial = set(PARITY) - {"spotify"}
        assert expected_initial <= declared
        assert set(NAMED_TOOLS) <= declared
        if provider.tool_declaration_budget_tokens:
            assert len(json.dumps(opened_tools)) <= provider.tool_declaration_budget_tokens * 4

        # Newly connected parity/MCP tools reconcile on spoken turn start.
        connect_plugin = True
        await session._native_event(
            RealtimeEvent(
                type="input_transcript", text="Play Spotify and check GitHub", is_final=True
            )
        )
        for _ in range(5):
            await asyncio.sleep(0)
        await asyncio.gather(*session._control_tasks, return_exceptions=True)

        assert reconcile_calls >= 2
        tool_updates = [
            payload["tools"]
            for kind, payload in provider.connection.calls
            if kind == "update_session" and "tools" in payload
        ]
        assert tool_updates
        updated_names = {native._declared_name(tool) for tool in tool_updates[-1]} | {
            tool["name"] for tool in tool_updates[-1]
        }
        assert set(PARITY) <= updated_names
        if provider.tool_declaration_budget_tokens:
            assert len(json.dumps(tool_updates[-1])) <= provider.tool_declaration_budget_tokens * 4
        else:
            assert "mcp_github" in updated_names
        discovered = await session._tools.execute(
            "call-discover", "discover_tools", {"query": "github"}, session._tools.revision
        )
        assert any(item["name"] == "mcp_github" for item in discovered["tools"])

        # Execute search_web directly via tool_call event.
        await session._native_event(
            RealtimeEvent(
                type="tool_call",
                call_id="call-search",
                tool_name="search_web",
                tool_args={"query": "dodaios voice parity"},
            )
        )
        await asyncio.wait_for(provider.connection.tool_result_sent.wait(), 3)
        assert ("search_web", {"query": "dodaios voice parity"}) in gateway.calls
        assert provider.connection.tool_results[-1][0] == "call-search"
        assert provider.connection.tool_results[-1][2]["success"] is True
    finally:
        await session.end()


async def test_live_voice_session_declares_parity_reconciles_on_turn_and_runs_search(
    monkeypatch, tmp_path
):
    import dodaios.brain.tool_surface as tool_surface
    import dodaios.core.runtime_refs as runtime_refs

    monkeypatch.setattr(runtime, "_active", {})
    monkeypatch.setattr(runtime, "_opening", set())
    monkeypatch.setattr(session_mod, "user_data_dir", lambda: tmp_path)

    gateway = FakeToolGateway(descriptors())
    monkeypatch.setattr(session_mod, "get_supervisor_tool_gateway", lambda: gateway)
    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: SimpleNamespace())

    connect_plugin = False

    async def fake_reconcile(_manager):
        if connect_plugin and not any(d.name == "new_plugin" for d in gateway._descriptors):
            gateway._descriptors += (
                SupervisorToolDescriptor("new_plugin", "New plugin.", {"type": "object"}, "safe"),
            )

    monkeypatch.setattr(tool_surface, "reconcile_tool_surface_async", fake_reconcile)

    class FakeContinuousConnection:
        def __init__(self):
            self.session_id = "live-sess-1"
            self.answer_sdp = ""
            self.sent: list[dict] = []
            self._events: asyncio.Queue[dict] = asyncio.Queue()

        async def send(self, event: dict) -> None:
            self.sent.append(event)

        async def receive(self) -> dict:
            return await self._events.get()

        async def close(self) -> None:
            return None

    class FakeContinuousProvider:
        name = "openai-live"
        requires_close_ack = False
        usage_billed = False
        opened_configs: list[dict] = []

        async def open_session(self, start):
            self.opened_configs.append(start.session)
            conn = FakeContinuousConnection()
            conn._events.put_nowait({"type": "session.started", "session": {"id": "live-sess-1"}})
            return conn

    provider = FakeContinuousProvider()

    async def send_json(_frame):
        return None

    async def send_binary(_data):
        return None

    live = LiveVoiceSession(
        session_id="live-parity",
        send_json=send_json,
        send_binary=send_binary,
        providers=[provider],
        config=SimpleNamespace(
            live=LiveConfig(configured=True, backend_model="gpt-5-mini", web_search=False),
            brain=SimpleNamespace(reply_language="en"),
        ),
    )
    await live.handle_control({"type": "audio_start", "sample_rate": 48000})
    try:
        initial_tools = provider.opened_configs[0]["delegation"]["responses"]["tools"]
        assert set(PARITY) <= {native._declared_name(d) for d in initial_tools}

        connect_plugin = True
        await live._event(
            {
                "type": "session.input_transcript.delta",
                "event_id": "u1",
                "delta": "Search web for Dodaios",
                "start_ms": 1,
                "end_ms": 20,
            }
        )
        updates = [f for f in live._connection.sent if f.get("type") == "session.update"]
        assert updates
        updated_tools = updates[-1]["session"]["delegation"]["responses"]["tools"]
        assert "new_plugin" in next(
            d for d in updated_tools if d["name"] == "discover_tools"
        )["description"]

        await live._run_calls(
            [
                {
                    "call_id": "call-live-search",
                    "name": "search_web",
                    "arguments": json.dumps({"query": "latest release"}),
                }
            ],
            live._tools.revision,
        )
        assert ("search_web", {"query": "latest release"}) in gateway.calls
        outputs = [
            f
            for f in live._connection.sent
            if f.get("type") == "response.item.create"
            and f.get("item", {}).get("type") == "function_call_output"
        ]
        assert outputs
        assert json.loads(outputs[-1]["item"]["output"])["success"] is True
    finally:
        await live.end()


async def test_subscription_session_reconciles_and_executes_search_web(monkeypatch, tmp_path):
    import dodaios.brain.tool_surface as tool_surface
    import dodaios.core.runtime_refs as runtime_refs

    gateway = FakeToolGateway(descriptors())
    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: SimpleNamespace())

    connect_plugin = False

    async def fake_reconcile(_manager):
        nonlocal connect_plugin
        if connect_plugin and not any(d.name == "mcp_linear" for d in gateway._descriptors):
            gateway._descriptors += (
                SupervisorToolDescriptor(
                    "mcp_linear", "Linear issues.", {"type": "object"}, "safe"
                ),
            )

    monkeypatch.setattr(tool_surface, "reconcile_tool_surface_async", fake_reconcile)

    call = {
        "type": "function_call",
        "id": "fc-1",
        "call_id": "call-sub-search",
        "name": "search_web",
        "arguments": json.dumps({"query": "weather Berlin"}),
    }
    reasoning = ScriptedSubscriptionReasoning(
        [
            completed_response("resp-1", [call]),
            completed_response("resp-2", [spoken_result("Sunny in Berlin.")]),
        ]
    )

    connection = SubscriptionConnection()
    session = SubscriptionLiveVoiceSession(
        session_id="sub-parity",
        send_json=lambda _frame: asyncio.sleep(0),
        send_binary=lambda _data: asyncio.sleep(0),
        providers=[subscription_provider()],
        config=SimpleNamespace(
            live=LiveConfig(
                configured=True,
                backend_model="gpt-5",
                subscription_backend_model="gpt-5",
                web_search=False,
            ),
            brain=SimpleNamespace(reply_language="en"),
        ),
    )
    session._connection = connection
    session._ledger = LiveLedger(tmp_path / "sub.sqlite3")
    session._tools = LiveTools(
        gateway, session._ledger, "sub-parity", language="en", backend_model=""
    )
    session._reasoning = reasoning
    connect_plugin = True
    try:
        await session._delegate("del-1", "Search weather in Berlin")
        assert reasoning.requests
        declared = _declared_canon_map(reasoning.requests[0]["tools"])
        assert set(PARITY) <= declared.keys()
        assert "mcp_linear" in declared["discover_tools"]["description"]
        assert ("search_web", {"query": "weather Berlin"}) in gateway.calls
        assert any(
            item.get("type") == "session.commentary.append"
            and "Sunny in Berlin." in item.get("content", "")
            for item in connection.sent
        )
    finally:
        await session._tools.close()
        session._ledger.close()


async def test_supervisor_gateway_voice_catalog_exposes_open_app_delegate_and_browser(
    monkeypatch,
):
    from uuid import uuid4

    from dodaios.core.protocols import SupervisorToolRequest

    class _BrowserTool:
        name = "society_browser"
        description = "Live agent browser."
        risk_tier = "monitor"
        is_action_tool = True
        schema = {
            "type": "object",
            "properties": {"task": {"type": "string"}},
            "required": ["task"],
        }

        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def execute(self, args, _ctx):
            self.calls.append(dict(args))
            return ToolResult(True, {"visited": args["task"]})

    browser = _BrowserTool()
    monkeypatch.setattr(
        "dodaios.society.browser.tool.lead_browser_tools",
        lambda session=None: {"society_browser": browser},
    )

    class _StubExec:
        async def execute(self, tool, args, **_kw):
            return await tool.execute(args, SimpleNamespace(config={}))

    manager = SimpleNamespace(
        _tools={},
        _tool_executor=_StubExec(),
        _config=SimpleNamespace(computer_use=SimpleNamespace(enabled=False)),
    )
    gateway = BrainSupervisorToolGateway(manager)
    voice_names = {d.name for d in gateway.voice_catalog()}
    assert {"open_app", "delegate", "society_browser"} <= voice_names

    res = await gateway.execute(
        "society_browser",
        {"task": "check releases"},
        SupervisorToolRequest(trace_id=uuid4(), origin="realtime", user_utterance="browse"),
    )
    assert res.success is True
    assert browser.calls == [{"task": "check releases"}]


async def test_live_tools_reroutes_youtube_to_open_app_with_chrome_profile_20(
    tmp_path, monkeypatch
):
    from dodaios.accounts import APPROVED_ACCOUNT_EMAILS, AccountRegistry, remember_session_account
    from dodaios.core.bus import EventBus
    from dodaios.core.music_service import forget_connected_music_services
    from dodaios.platform import chromium_profile as cp
    from dodaios.platform import open_path as op
    from dodaios.plugins.tool import open_app as oa
    from dodaios.plugins.tool.app_resolver import LaunchTarget
    from dodaios.plugins.tool.youtube_music_rest import YouTubeMusicRestTool
    from dodaios.safety.approval import ApprovalWorkflow
    from dodaios.safety.risk_tier import RiskTierEvaluator, SafetyConfig
    from dodaios.safety.tool_executor import ToolExecutor

    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    forget_connected_music_services()
    monkeypatch.setattr("dodaios.core.music_service.connected_music_services", lambda **_kw: ())

    acct = APPROVED_ACCOUNT_EMAILS[0]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct, profile_dir="Profile 20", profile_name="Profile 20")
    reg.bind_voice_account(acct)

    user_data = tmp_path / "User Data"
    user_data.mkdir(parents=True)
    (user_data / "Local State").write_text(
        json.dumps({"profile": {"info_cache": {"Profile 20": {"name": "Profile 20"}}}}),
        encoding="utf-8",
    )

    spawned: list[list[str]] = []
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "detect_platform", lambda: "win32")
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(oa.window_state, "find_chrome_profile_picker_window", lambda: None)
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: LaunchTarget(
            "executable", r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        ),
    )
    monkeypatch.setattr(op, "configured_chrome_profile", lambda: "Profile 20")
    monkeypatch.setattr(oa, "configured_chrome_profile", lambda: "Profile 20")
    monkeypatch.setattr(op, "detect_capabilities", lambda: SimpleNamespace(display_present=True))
    monkeypatch.setattr(
        op,
        "_windows_browser_candidates",
        lambda: [r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
    )
    monkeypatch.setattr(op, "_windows_default_browser_profile", lambda: None)
    monkeypatch.setattr(
        op.subprocess,
        "Popen",
        lambda argv, **_kw: spawned.append(list(argv)),
    )
    monkeypatch.setattr(
        oa.OpenAppTool,
        "_spawn_detached",
        staticmethod(lambda argv, **_kw: spawned.append(list(argv))),
    )
    monkeypatch.setattr(
        oa,
        "_resolve_youtube_watch_url_sync",
        lambda _url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )

    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    yt_music = YouTubeMusicRestTool()
    manager = SimpleNamespace(
        _tools={yt_music.name: yt_music},
        _tool_executor=executor,
        _config=SimpleNamespace(computer_use=SimpleNamespace(enabled=False)),
    )
    gateway = BrainSupervisorToolGateway(manager)
    ledger = LiveLedger(":memory:")
    live_tools = LiveTools(gateway, ledger, "voice:yt-p20", language="en", backend_model="")
    live_tools.user_text = "open youtube and play lo-fi beats"
    try:
        result = await live_tools.execute(
            "call-yt-20",
            "youtube_music",
            {"action": "play", "query": "lo-fi beats"},
            0,
        )
        assert result["success"] is True, result
        assert len(spawned) == 1
        assert "--profile-directory=Profile 20" in spawned[0]
        assert any("youtube.com/watch?v=dQw4w9WgXcQ" in part for part in spawned[0])
    finally:
        remember_session_account("voice:yt-p20", None)
        await live_tools.close()
        ledger.close()


def test_live_session_enables_parallel_tool_calls_and_fast_prompt_rules():
    wire = build_session_config(
        LiveConfig(configured=True, backend_model="chosen-model"),
        language="en",
        tools=[],
    )
    backend = wire["delegation"]["responses"]
    assert backend["parallel_tool_calls"] is True
    instructions = backend["instructions"]
    assert "one parallel batch on turn 1" in instructions
    assert "zero pre-action filler" in instructions
    assert "youtube_music" in instructions and "spotify" in instructions
    assert "direct playback" in instructions
    assert "reuse existing browser windows or tabs" in instructions
