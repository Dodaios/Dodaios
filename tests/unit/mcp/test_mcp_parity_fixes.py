"""Regression tests for dodaios/mcp parity and reliability fixes."""

from __future__ import annotations

import contextlib
import json
import logging
import tomllib
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.core.protocols import ChatTurn, ExecutionContext, ToolResult, current_chat_turn
from dodaios.core.turn_language import TURN_LANGUAGE
from dodaios.mcp import dodaios_tools_server as tools_server
from dodaios.mcp.adapter import MCPToolAdapter
from dodaios.mcp.agents import bridge, export
from dodaios.mcp.claude_export import mcp_json_to_claude_servers
from dodaios.mcp.client import MCPClient
from dodaios.mcp.registry import MCPRegistry, MCPServerSpec
from dodaios.plugins.tool.search_web import _WRITTEN_ANSWER_INSTRUCTION, _answer_instruction_for

_TINY_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.asyncio
async def test_tools_server_passes_written_delivery_and_resolved_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.4: CLI seat tool calls get delivery='written' and resolved output_language."""
    import mcp.types as types

    from dodaios.agent_chat.tool_context import register_turn, unregister_turn

    captured: list[Any] = []
    tool_entry = SimpleNamespace(
        name="search_web",
        description="Search",
        risk_tier="safe",
        is_action_tool=False,
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )

    async def execute(name: str, args: dict[str, Any], request: Any) -> ToolResult:
        captured.append(request)
        return ToolResult(True, "ok")

    gateway = SimpleNamespace(catalog=lambda: [tool_entry], execute=execute)
    monkeypatch.setattr(tools_server, "_gateway", lambda: gateway)
    monkeypatch.setattr(
        "dodaios.core.config.load_config",
        lambda: SimpleNamespace(
            brain=SimpleNamespace(reply_language="auto"),
            ui=SimpleNamespace(language="en"),
        ),
    )

    instance = tools_server.build_server()
    req = types.CallToolRequest(
        params=types.CallToolRequestParams(name="search_web", arguments={"query": "weather"})
    )
    turn = ChatTurn(
        session_id="sess-lang",
        turn_id="t-1",
        user_text="Por favor busca el pronóstico del tiempo para mañana",  # i18n-allow: locale test
        direct_user=True,
        trace_id=str(uuid4()),
    )
    turn_tok = current_chat_turn.set(turn)
    ref_tok = tools_server.CHAT_SESSION_REF.set("sess-lang")
    lang_tok = TURN_LANGUAGE.set(None)
    registered = register_turn("sess-lang")
    try:
        await instance.request_handlers[types.CallToolRequest](req)
    finally:
        unregister_turn("sess-lang", registered)
        TURN_LANGUAGE.reset(lang_tok)
        tools_server.CHAT_SESSION_REF.reset(ref_tok)
        current_chat_turn.reset(turn_tok)

    assert len(captured) == 1
    snap = captured[0].config_snapshot
    assert snap["delivery"] == "written"
    assert snap["output_language"] == "es"
    ctx = ExecutionContext(trace_id=uuid4(), user_utterance="", config=snap, memory_read=None)
    assert _answer_instruction_for(ctx) == _WRITTEN_ANSWER_INSTRUCTION


def test_registry_loads_sse_and_implicit_url_only_http_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.6: load_from_mcp_json supports transport='sse' and URL-only implicit HTTP servers."""
    fake_cfg = {
        "mcpServers": {
            "sse-srv": {
                "transport": "sse",
                "url": "https://sse.example.test/events",
                "headers": {"Authorization": "Bearer $SSE_KEY"},
                "enabled": True,
            },
            "implicit-http": {
                "url": "https://http.example.test/mcp",
                "enabled": True,
            },
        }
    }
    monkeypatch.setattr("dodaios.mcp.state.load_config", lambda: fake_cfg)
    reg = MCPRegistry()
    reg.load_from_mcp_json()

    sse = reg.get_spec("sse-srv")
    assert sse is not None
    assert sse.transport == "sse"
    assert sse.url == "https://sse.example.test/events"
    assert sse.headers == {"Authorization": "Bearer $SSE_KEY"}

    implicit = reg.get_spec("implicit-http")
    assert implicit is not None
    assert implicit.transport == "http"
    assert implicit.url == "https://http.example.test/mcp"


def test_claude_export_resolves_secret_placeholders_in_http_and_sse_headers() -> None:
    """#17.6: HTTP/SSE headers resolve $SECRET placeholders and drop unresolvable ones."""
    servers = {
        "http-srv": {
            "url": "https://mcp.example.test/mcp",
            "transport": "http",
            "enabled": True,
            "headers": {
                "Authorization": "Bearer $API_TOKEN",
                "X-Static": "ok",
                "X-Missing": "Bearer $NO_SUCH_SECRET",
            },
        },
        "sse-srv": {
            "url": "https://mcp.example.test/sse",
            "transport": "sse",
            "enabled": True,
            "headers": {"X-Key": "$API_TOKEN"},
        },
    }
    out = mcp_json_to_claude_servers(
        servers, secret_resolver=lambda key: "tok-999" if key == "API_TOKEN" else None
    )
    assert out["http-srv"]["headers"] == {
        "Authorization": "Bearer tok-999",
        "X-Static": "ok",
    }
    assert out["sse-srv"]["type"] == "sse"
    assert out["sse-srv"]["headers"] == {"X-Key": "tok-999"}


@pytest.mark.asyncio
async def test_mcp_client_sse_passes_http_auth_and_resolves_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.6: SSE transport forwards self._http_auth and resolves headers without spec.url."""
    calls: dict[str, Any] = {}

    class _FakeSseCM:
        def __init__(self, url: str, headers: dict | None = None, **kw: Any) -> None:
            calls["url"] = url
            calls["headers"] = headers
            calls["auth"] = kw.get("auth")

        async def __aenter__(self):
            return ("R", "W")

        async def __aexit__(self, *a: object) -> bool:
            return False

    class _FakeSession:
        def __init__(self, *_a: object) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a: object) -> bool:
            return False

        async def initialize(self) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(tools=[])

    monkeypatch.setattr("mcp.client.sse.sse_client", _FakeSseCM, raising=False)
    monkeypatch.setattr("mcp.ClientSession", _FakeSession, raising=False)
    monkeypatch.setattr(
        "dodaios.mcp.client.get_secret",
        lambda name, env_fallback=None: "SEC" if name == "SSE_TOK" else None,
    )

    sentinel_auth = object()
    spec = MCPServerSpec(
        name="sse-legacy",
        display="SSE",
        description="",
        install_command=["https://sse.example.test/stream"],
        transport="sse",
        url=None,
        headers={"Authorization": "Bearer $SSE_TOK"},
    )
    client = MCPClient(spec)
    client._http_auth = sentinel_auth
    await client.start()
    try:
        assert calls["url"] == "https://sse.example.test/stream"
        assert calls["headers"] == {"Authorization": "Bearer SEC"}
        assert calls["auth"] is sentinel_auth
    finally:
        await client.stop()


def test_codex_snippet_emits_valid_toml_for_stdio_and_http(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#17.7: snippet('codex') must emit valid TOML parseable by tomllib.loads."""
    monkeypatch.setattr(export, "_home", lambda: tmp_path)
    stdio_tok = "tok-stdio"  # noqa: S105 - fake test token
    http_tok = "tok-http"  # noqa: S105 - fake test token

    stdio_toml = export.snippet(
        "codex", transport="stdio", token=stdio_tok, base_url="http://127.0.0.1:47821"
    )
    parsed_stdio = tomllib.loads(stdio_toml)
    srv_stdio = parsed_stdio["mcp_servers"][export.ENTRY_NAME]
    assert srv_stdio["args"] == ["-m", "dodaios.mcp.agents.bridge"]
    assert srv_stdio["env"]["JARVIS_API_URL"] == "http://127.0.0.1:47821"
    assert srv_stdio["env"]["JARVIS_MCP_TOKEN"] == stdio_tok

    http_toml = export.snippet(
        "codex", transport="http", token=http_tok, base_url="http://127.0.0.1:47821"
    )
    parsed_http = tomllib.loads(http_toml)
    srv_http = parsed_http["mcp_servers"][export.ENTRY_NAME]
    assert srv_http["url"] == "http://127.0.0.1:47821/api/control/mcp/agents"
    assert srv_http["http_headers"] == {"Authorization": f"Bearer {http_tok}"}


@pytest.mark.asyncio
async def test_mcp_adapter_maps_image_content_to_tool_result_artifacts() -> None:
    """#17.13: MCP ImageContent goes to ToolResult.artifacts, never raw base64 in output."""
    import mcp.types as types

    class _FakeClient:
        spec = MCPServerSpec(
            name="vision-mcp", display="Vision", description="", install_command=["x"]
        )

        def __init__(self, result: Any) -> None:
            self._result = result

        async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
            return self._result

    ctx = ExecutionContext(trace_id=uuid4(), user_utterance="", config={}, memory_read=None)

    # Text + image
    mixed = types.CallToolResult(
        content=[
            types.TextContent(type="text", text="Captured chart"),
            types.ImageContent(type="image", data=_TINY_PNG, mimeType="image/png"),
        ]
    )
    adapter = MCPToolAdapter(
        _FakeClient(mixed), {"name": "snap", "description": "Take a screenshot"}
    )
    res = await adapter.execute({}, ctx)
    assert res.success is True
    assert res.output == "Captured chart"
    assert _TINY_PNG not in str(res.output)
    assert res.artifacts == ({"type": "image", "mime": "image/png", "data": _TINY_PNG},)

    # Image only
    img_only = types.CallToolResult(
        content=[types.ImageContent(type="image", data=_TINY_PNG, mimeType="image/jpeg")]
    )
    adapter2 = MCPToolAdapter(
        _FakeClient(img_only), {"name": "snap2", "description": "Image only"}
    )
    res2 = await adapter2.execute({}, ctx)
    assert res2.success is True
    assert "image" in str(res2.output).lower()
    assert _TINY_PNG not in str(res2.output)
    assert res2.artifacts == ({"type": "image", "mime": "image/jpeg", "data": _TINY_PNG},)


@pytest.mark.asyncio
async def test_society_browser_failure_bounds_output_and_forwards_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.13: failed society_browser calls bound JSON output and still attach image artifacts."""
    import mcp.types as types

    tool = SimpleNamespace(
        name="society_browser",
        description="Browser",
        risk_tier="monitor",
        is_action_tool=True,
        input_schema={"type": "object"},
    )
    huge_output = {"ok": False, "dom_dump": "x" * 20_000}

    async def execute(name: str, args: dict[str, Any], request: Any) -> ToolResult:
        return ToolResult(
            False,
            huge_output,
            "Sign-in required",
            artifacts=({"type": "image", "mime": "image/png", "data": _TINY_PNG},),  # type: ignore[arg-type]
        )

    monkeypatch.setattr(
        tools_server, "_gateway", lambda: SimpleNamespace(catalog=lambda: [tool], execute=execute)
    )
    monkeypatch.setattr(tools_server, "mcp_max_output_chars", lambda: 1500)
    instance = tools_server.build_server()
    req = types.CallToolRequest(
        params=types.CallToolRequestParams(name="society_browser", arguments={"task": "Open"})
    )
    response = await instance.request_handlers[types.CallToolRequest](req)
    assert response.root.isError is True
    text = response.root.content[0].text
    assert len(text) <= 1500
    parsed = json.loads(text)
    assert parsed["truncated"] is True
    images = [c for c in response.root.content if c.type == "image"]
    assert len(images) == 1
    assert images[0].mimeType == "image/png"


@pytest.mark.asyncio
async def test_bridge_preserves_is_error_logs_resource_error_and_handles_offline_prompt(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """#17.15: bridge preserves isError, logs resource errors, handles offline get_prompt."""
    import mcp.types as types

    @dataclass
    class _UpstreamErr:
        content: list[Any]
        isError: bool = True

    class _Session:
        async def call_tool(self, name: str, args: dict[str, Any], **_kw: Any) -> Any:
            return _UpstreamErr(
                content=[types.TextContent(type="text", text="boom")], isError=True
            )

        async def read_resource(self, uri: Any) -> Any:
            raise ConnectionError("offline")

        async def get_prompt(self, name: str, args: dict[str, str]) -> Any:
            raise ConnectionError("offline")

    @contextlib.asynccontextmanager
    async def fake_upstream():
        yield _Session()

    monkeypatch.setattr(bridge, "_upstream", fake_upstream)
    srv = bridge.build_bridge_server()

    call_resp = await srv.request_handlers[types.CallToolRequest](
        types.CallToolRequest(params=types.CallToolRequestParams(name="agent_chat", arguments={}))
    )
    assert call_resp.root.isError is True
    assert call_resp.root.content[0].text == "boom"

    with caplog.at_level(logging.WARNING, logger="dodaios.mcp.agents.bridge"):
        read_resp = await srv.request_handlers[types.ReadResourceRequest](
            types.ReadResourceRequest(params=types.ReadResourceRequestParams(uri="dodaios://x"))  # type: ignore[arg-type]
        )
        assert "not reachable" in read_resp.root.contents[0].text
        prompt_resp = await srv.request_handlers[types.GetPromptRequest](
            types.GetPromptRequest(params=types.GetPromptRequestParams(name="hello", arguments={}))
        )
        assert "not reachable" in prompt_resp.root.messages[0].content.text
    assert any("read_resource" in r.message for r in caplog.records)
    assert any("get_prompt" in r.message for r in caplog.records)
