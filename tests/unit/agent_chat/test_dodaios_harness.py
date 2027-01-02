"""The chat runs INSIDE the Jarvis harness — the wiring that makes that true.

Covers the three seams that decide whether a typed turn is Jarvis or a coding
agent in a folder: which tools are offered, how they are executed, and what the
spawned CLI is actually told.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

import pytest

from dodaios.agent_chat import dodaios_harness
from dodaios.core import runtime_refs
from dodaios.mcp import dodaios_tools_server as server


@dataclass
class _Result:
    success: bool = True
    output: Any = None
    error: str | None = None


@dataclass
class _Descriptor:
    name: str
    description: str = "a tool"
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})
    risk_tier: str = "safe"
    is_action_tool: bool = False


@dataclass
class _Gateway:
    names: tuple[str, ...] = ("open-app", "spawn-worker", "wiki-recall")
    calls: list[tuple[str, dict[str, Any], Any]] = field(default_factory=list)
    raises: bool = False

    def catalog(self) -> tuple[_Descriptor, ...]:
        return tuple(_Descriptor(name=n) for n in self.names)

    async def execute(self, name: str, arguments: dict[str, Any], request: Any) -> _Result:
        if self.raises:
            raise RuntimeError("boom")
        self.calls.append((name, arguments, request))
        return _Result(success=True, output={"ok": name})


@pytest.fixture(autouse=True)
def _clean_refs():
    yield
    runtime_refs._reset_for_tests()


def test_spawn_vehicles_are_never_offered_to_the_chat():
    """The session IS the worker; a spawn tool would only start another one (AP-5/AP-14)."""
    runtime_refs.set_supervisor_tool_gateway(_Gateway())
    offered = [entry.name for entry in server.offered_tools()]
    assert "open-app" in offered and "wiki-recall" in offered
    assert "spawn-worker" not in offered


def test_no_gateway_offers_nothing_instead_of_crashing():
    assert server.offered_tools() == []


def test_a_name_mcp_cannot_carry_is_dropped_not_renamed():
    runtime_refs.set_supervisor_tool_gateway(_Gateway(names=("fine-name", "not a name!")))
    assert [e.name for e in server.offered_tools()] == ["fine-name"]


def test_plugin_wire_names_are_stable_portable_and_unambiguous():
    canonical = "github/get_me"
    wire = server._wire_name(canonical)
    assert wire is not None and wire.startswith("github_get_me_")
    assert server._usable_name(wire) and len(wire) <= 64
    assert server._wire_name(canonical) == wire
    assert len(server._wire_name("a" * 128 + "/" + "b" * 128)) <= 64
    assert server._wire_name("github/not a tool") is None
    assert server._wire_name("github/get/me") is None
    assert server._wire_name("github_get_me") != wire
    assert server._wire_catalog([_Descriptor(canonical), _Descriptor(wire)]) == {}


@pytest.mark.asyncio
async def test_plugin_wire_listing_and_execution_preserve_canonical_gateway_name():
    import mcp.types as types

    gateway = _Gateway(names=("github/get_me", "spawn-worker"))
    runtime_refs.set_supervisor_tool_gateway(gateway)
    instance = server.build_server()
    listed = await instance.request_handlers[types.ListToolsRequest](types.ListToolsRequest())
    tools = listed.root.tools
    assert len(tools) == 1
    wire = tools[0].name
    assert "github/get_me" in tools[0].description
    request = types.CallToolRequest(params=types.CallToolRequestParams(name=wire, arguments={}))
    await instance.request_handlers[types.CallToolRequest](request)
    assert gateway.calls[-1][0] == "github/get_me"
    gateway.names = ()
    await instance.request_handlers[types.CallToolRequest](request)
    assert len(gateway.calls) == 1


@pytest.mark.asyncio
async def test_plugin_wire_catalog_rechecks_session_scope():
    class ScopedGateway(_Gateway):
        permitted = ("github/get_me",)

        async def session_catalog(self, session_id):
            assert session_id == "scoped-chat"
            return tuple(_Descriptor(name) for name in self.permitted)

    gateway = ScopedGateway(names=("github/get_me", "other/list"))
    runtime_refs.set_supervisor_tool_gateway(gateway)
    token = server.CHAT_SESSION_REF.set("scoped-chat")
    try:
        entries = await server._session_wire_catalog()
        assert [entry.name for entry in entries.values()] == ["github/get_me"]
        gateway.permitted = ()
        assert await server._session_wire_catalog() == {}
    finally:
        server.CHAT_SESSION_REF.reset(token)


@pytest.mark.asyncio
async def test_the_tool_list_hash_follows_what_the_session_is_offered():
    """A recorded lead turn keeps it: same list, same hash; any listed change moves it."""
    assert await server.tool_list_digest("lead-1") == ""  # no gateway yet

    class ScopedGateway(_Gateway):
        description = "a tool"

        async def session_catalog(self, session_id):
            assert session_id == "lead-1"
            return tuple(_Descriptor(n, description=self.description) for n in self.names)

    gateway = ScopedGateway(names=("open-app", "wiki-recall"))
    runtime_refs.set_supervisor_tool_gateway(gateway)
    first = await server.tool_list_digest("lead-1")
    assert len(first) == 64 and first == await server.tool_list_digest("lead-1")
    assert server.CHAT_SESSION_REF.get() is None  # the session is set for the read only
    gateway.description = "a tool, said otherwise"
    assert await server.tool_list_digest("lead-1") != first
    gateway.description, gateway.names = "a tool", ("open-app",)
    assert await server.tool_list_digest("lead-1") != first


def test_a_tool_result_becomes_text_the_model_can_read():
    assert server._render(_Result(success=True, output="plain")) == "plain"
    assert server._render(_Result(success=True, output={"a": 1})) == '{"a": 1}'
    assert server._render(_Result(success=True, output=None)) == "Done."
    assert "no reason given" in server._render(_Result(success=False))
    explained = server._render(_Result(success=False, output={"reason": "It exists."}))
    assert explained.startswith("Tool failed: ") and "It exists." in explained
    assert "went wrong" in server._render(_Result(success=False, error="went wrong"))


def test_the_config_is_withheld_until_the_app_can_actually_serve_it(monkeypatch):
    """Half a config is worse than none: the CLI would fail to connect mid-turn."""
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k")
    monkeypatch.setattr(dodaios_harness, "endpoint", lambda: None)
    assert dodaios_harness.mcp_config_json() is None  # no base URL yet
    assert dodaios_harness.codex_config_args() == []
    assert dodaios_harness.agy_mcp_server_entry() is None
    assert dodaios_harness.grok_mcp_server_entry() is None

    monkeypatch.setattr(
        dodaios_harness, "endpoint", lambda: "http://127.0.0.1:47821/api/control/mcp/"
    )
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: None)
    assert dodaios_harness.mcp_config_json() is None  # no key
    assert dodaios_harness.codex_config_args() == []
    assert dodaios_harness.agy_mcp_server_entry() is None
    assert dodaios_harness.grok_mcp_server_entry() is None


def test_the_key_travels_in_the_environment_never_in_argv(monkeypatch):
    """argv is readable by every process on the machine; the control key is the boundary."""
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "super-secret-key")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")

    config = dodaios_harness.mcp_config_json() or ""
    codex_args = " ".join(dodaios_harness.codex_config_args())
    grok = dodaios_harness.grok_mcp_server_entry("sess-g") or {}
    assert "super-secret-key" not in config
    assert "super-secret-key" not in codex_args
    assert "super-secret-key" not in json.dumps(grok)
    assert "${JARVIS_CONTROL_API_KEY}" in config
    assert "bearer_token_env_var" in codex_args
    assert grok["bearer_token_env_var"] == dodaios_harness.KEY_ENV_VAR

    env = dodaios_harness.apply_env({})
    assert env["JARVIS_CONTROL_API_KEY"] == "super-secret-key"


@pytest.mark.parametrize(
    ("chat", "named", "shape"),
    [("society:ada", "society:ada", "text"), ("society:ada", "society:ada", "acp"),
     ("th-1", None, "text"), ("th-2", "society:ada", "text")],
)
async def test_an_agents_cli_seat_names_its_chat(monkeypatch, tmp_path, chat, named, shape):
    """The seat holds the control key: without the chat its calls would count as the person's."""
    from types import SimpleNamespace

    from dodaios.agent_chat import runner_cli as rc
    from dodaios.agent_chat.runner_api import TurnHandle
    from dodaios.agent_chat.store import AgentChatSession, AgentChatStore
    from dodaios.agent_runtimes.acp import AcpTurn

    monkeypatch.delenv("JARVIS_CHAT_SESSION", raising=False)
    seen = tmp_path / "env.json"
    code = (
        "import json, os; "
        f"open({str(seen)!r}, 'w').write(json.dumps(os.environ.get('JARVIS_CHAT_SESSION')))"
    )
    acp = AcpTurn(turn_id="", cwd=str(tmp_path), prompt_text="hi") if shape == "acp" else None
    plan = rc.CliPlan(
        [sys.executable, "-c", code], dict(os.environ), None, shape, None, acp=acp
    )
    threads: list[str] = []

    def planner(**_: object) -> rc.CliPlan:
        threads.append(dodaios_harness._THREAD.get())
        return plan

    monkeypatch.setitem(rc._PLANNERS, "codex-cli", planner)

    async def nothing(*_: object) -> str:
        return "deny"

    session = AgentChatSession(
        session_id=chat, title="", provider="openai-codex", model="", effort="", cwd=str(tmp_path),
        permission_mode="", vendor_session=None, created_ms=0, updated_ms=0, message_count=0,
        preview="", surface="agent",
    )
    handle = TurnHandle(
        session=session, turn_id="t1", emit=nothing, request_approval=nothing,
        cancel=asyncio.Event(), control_service=SimpleNamespace(store=AgentChatStore(":memory:")),
    )
    # A coding thread an agent opened works for that agent.
    handle.control_service.store.set_thread_owner(
        "th-2", owner_session="society:ada", owner_agent="ada"
    )
    await rc.run_cli_turn(handle, "hi", "codex-cli")
    assert json.loads(seen.read_text()) == named
    # A turn without an identity is a coding thread's: its tool server learns which one.
    assert threads == [chat] and dodaios_harness._THREAD.get() == ""


def test_both_cli_shapes_point_at_the_same_endpoint(monkeypatch):
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47921/")
    url = "http://127.0.0.1:47921/api/control/assistant-tools/"
    local_claude = json.loads(dodaios_harness.mcp_config_json() or "{}")["mcpServers"]["dodaios"]
    assert local_claude["type"] == "stdio"
    assert "--url" in local_claude["args"] and url in local_claude["args"]
    assert local_claude["env"] == {"JARVIS_CONTROL_API_KEY": "${JARVIS_CONTROL_API_KEY}"}
    remote_claude = json.loads(dodaios_harness.mcp_config_json(remote=True) or "{}")["mcpServers"][
        "dodaios"
    ]
    assert remote_claude["type"] == "http" and remote_claude["url"] == url
    assert any(url in arg for arg in dodaios_harness.codex_config_args())
    agy = dodaios_harness.agy_mcp_server_entry("sess-9")
    assert agy is not None
    assert url in agy["serverUrl"]
    assert agy["headers"][dodaios_harness.HEADER_NAME] == "sess-9"
    grok = dodaios_harness.grok_mcp_server_entry("sess-9")
    assert grok is not None
    assert url in grok["url"]
    assert grok["headers"][dodaios_harness.HEADER_NAME] == "sess-9"


def test_the_preamble_names_the_prefix_the_tools_actually_get():
    """If the prefix drifts, the model is told to use tools it cannot see."""
    assert dodaios_harness._SERVER_NAME == "dodaios"
    assert "`mcp__dodaios__<tool>`" in dodaios_harness.SYSTEM_PREAMBLE
    assert "`dodaios__<tool>`" in dodaios_harness.SYSTEM_PREAMBLE
    assert "`mcp__dodaios__run_shell` / `dodaios__run_shell`" in dodaios_harness.SYSTEM_PREAMBLE
    assert "from the `dodaios` MCP server" in dodaios_harness.SYSTEM_PREAMBLE
    # The model is told one name: the one the tools are mounted under.
    assert "jarvis__" not in dodaios_harness.SYSTEM_PREAMBLE
    society = dodaios_harness.SOCIETY_PREAMBLE
    assert "`mcp__dodaios__<tool>`" in society and "`dodaios__<tool>`" in society
    assert "from the `dodaios` MCP server" in society
    assert "jarvis__" not in society


def test_the_lead_chains_apps_drafts_outgoing_parts_and_ends_with_one_card():
    """A request across apps runs to the end, sends nothing unasked, and shows a card."""
    acting = dodaios_harness.ACTING_PREAMBLE
    assert acting in dodaios_harness.SYSTEM_PREAMBLE
    assert "draft and not sent" in acting
    assert "show_result_card once" in acting
    # What the person keeps and looks at is a node; kept current, a node too.
    assert "make it with the node tool" in acting
    assert "is a node with keep_current" in acting
    assert "living_page" not in acting
    # Society seats keep their own closing block.
    assert acting not in dodaios_harness.SOCIETY_PREAMBLE


def test_the_assistants_own_chat_writes_short_messages_and_no_interim_reports():
    """Every text is a chat bubble, so the chat's rules ask for few, short messages.

    The complaint this guards (maintainer, 2026-11-12): one simple task filled the
    chat with interim reports, each a few paragraphs with bold labels, and the same
    question three times.
    """
    from dodaios.core.response_style import REPLY_STYLE

    rules = dodaios_harness.CHAT_MESSAGES
    assert rules in dodaios_harness.SYSTEM_PREAMBLE
    # How long a message is, is said once, by the reply style; a second length
    # rule here contradicted it (and the line before the first tool call).
    assert REPLY_STYLE in dodaios_harness.SYSTEM_PREAMBLE
    assert "characters" not in rules and "sentences" not in rules
    for phrase in (
        "also the text between two tool calls",
        # A long task may send the reply style's short status lines, nothing more.
        "write while you work only the status lines the reply style allows",
        "only when the work runs long",
        "how your tools behaved are not messages",
        "No interim summary",
        "never the same point twice in one turn",
        "not a description of what is in it",
        # A question is asked on the card, not written as a message.
        "A question you need answered before you can go on is not a message",
        "Only a question you do not wait for may ride in a status line",
        "question card (society_ask_user), all your questions in one call",
    ):
        assert phrase in rules, phrase
    # A coding thread and a society seat keep their own way of reporting.
    assert rules not in dodaios_harness.CODING_PREAMBLE
    assert rules not in dodaios_harness.SOCIETY_PREAMBLE


def test_every_cli_shape_mounts_the_server_under_the_one_name(monkeypatch):
    """Claude's JSON, Codex' overrides and the Grok block must agree on the name."""
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")

    assert list(json.loads(dodaios_harness.mcp_config_json("s") or "{}")["mcpServers"]) == [
        "dodaios"
    ]
    codex = dodaios_harness.codex_config_args("society:scout")
    assert codex[1::2] and all(arg.startswith("mcp_servers.dodaios.") for arg in codex[1::2])
    assert 'mcp_servers.dodaios.tools.society_browser.approval_mode="approve"' in codex
    assert 'mcp_servers.dodaios.default_tools_approval_mode="approve"' in codex
    block = dodaios_harness._grok_jarvis_block(dodaios_harness.grok_mcp_server_entry("s") or {})
    assert "[mcp_servers.dodaios]" in block and "[mcp_servers.dodaios.headers]" in block


def test_a_grok_block_written_under_the_earlier_name_is_replaced_not_joined():
    """A project file from an older version must not end up with two mounts."""
    older = "\n".join(
        [
            "[mcp_servers.linear]",
            'url = "https://mcp.linear.app/mcp"',
            "",
            "# BEGIN JARVIS HANDS",
            "[mcp_servers.jarvis]",
            'url = "http://127.0.0.1:47821/api/control/mcp/"',
            "# END JARVIS HANDS",
            "",
        ]
    )
    block = dodaios_harness._grok_jarvis_block(
        {"url": "http://127.0.0.1:47821/api/control/mcp/", "bearer_token_env_var": "K"}
    )
    merged = dodaios_harness._merge_grok_jarvis_block(older, block)

    assert "[mcp_servers.jarvis]" not in merged
    assert merged.count("[mcp_servers.dodaios]") == 1
    assert "[mcp_servers.linear]" in merged


def test_agy_plugin_is_skipped_when_the_app_is_not_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: None)
    assert dodaios_harness.install_agy_jarvis_plugin(tmp_path, "sess") is None
    assert not (tmp_path / ".agents").exists()
    assert dodaios_harness.install_grok_jarvis_mcp(tmp_path, "sess") is None
    assert not (tmp_path / ".grok").exists()


def test_claude_argv_carries_the_tools_and_the_identity(monkeypatch):
    from dodaios.agent_chat import runner_cli

    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")

    from pathlib import Path

    plan = runner_cli.plan_claude(
        prompt="hi",
        cwd=Path.cwd(),
        model="claude-opus-5",
        effort="high",
        permission_mode="ask",
        resume=None,
    )
    assert "--mcp-config" in plan.argv
    assert "--append-system-prompt" in plan.argv
    assert plan.env["JARVIS_CONTROL_API_KEY"] == "k"


def test_a_chat_without_a_ready_app_spawns_exactly_as_before(monkeypatch):
    """No tools to offer must never cost the person their turn."""
    from pathlib import Path

    from dodaios.agent_chat import runner_cli

    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: None)

    plan = runner_cli.plan_claude(
        prompt="hi",
        cwd=Path.cwd(),
        model="",
        effort="",
        permission_mode="ask",
        resume=None,
    )
    assert "--mcp-config" not in plan.argv
    assert "--append-system-prompt" not in plan.argv


@pytest.mark.asyncio
async def test_image_artifacts_reach_the_mcp_client_as_image_content():
    """A screenshot is useless to the chat if only "Screenshot captured" arrives (#1072)."""
    import base64

    import mcp.types as types

    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode("ascii")

    @dataclass
    class _ImageResult:
        success: bool = True
        output: Any = "Screenshot captured"
        error: str | None = None
        artifacts: tuple[Any, ...] = (
            {"type": "image", "mime": "image/png", "data": png},
            {"type": "file", "path": "C:/tmp/x.txt"},
            {"type": "image", "mime": "text/plain", "data": "aGVsbG8="},
            {"type": "image", "mime": "image/jpeg"},
            "not-a-dict",
        )

    class ImageGateway(_Gateway):
        async def execute(self, name, arguments, request):
            self.calls.append((name, arguments, request))
            return _ImageResult()

    runtime_refs.set_supervisor_tool_gateway(ImageGateway(names=("screenshot",)))
    instance = server.build_server()
    request = types.CallToolRequest(
        params=types.CallToolRequestParams(name="screenshot", arguments={})
    )
    response = await instance.request_handlers[types.CallToolRequest](request)
    content = response.root.content
    assert not response.root.isError
    assert content[0].type == "text" and content[0].text == "Screenshot captured"
    images = [c for c in content if c.type == "image"]
    assert len(images) == 1
    assert images[0].mimeType == "image/png" and images[0].data == png


def test_failed_results_and_oversized_images_are_handled():
    @dataclass
    class _R:
        success: bool
        artifacts: Any = None

    assert server._image_contents(_R(False, ({"type": "image", "data": "x"},))) == []
    assert server._image_contents(_R(True, None)) == []
    many = tuple({"type": "image", "mime": "image/png", "data": "aGk="} for _ in range(10))
    assert len(server._image_contents(_R(True, many))) == server._MCP_MAX_IMAGES
