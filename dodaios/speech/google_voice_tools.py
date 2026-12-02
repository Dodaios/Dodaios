"""Call-scoped Dodaios tools for the official Gemini Live client."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dodaios.core.branding import MCP_TOOLS_SERVER_NAME
from dodaios.core.mcp_names import cli_tool_name
from dodaios.core.voice_tool_context import voice_tool_scope

_CONTEXT = "get_call_context"


class GoogleVoiceTools:
    def __init__(self, cfg: Any, call_id: str, language: str, bridge: Any) -> None:
        self.cfg = cfg
        self.call_id = call_id
        self.language = language
        self.bridge = bridge
        self.token = secrets.token_urlsafe(32)
        self.url = ""
        self.admitted = False
        self.context = ""
        self._request_file: Path | None = None
        self._manager: Any = None

    def revoke(self) -> None:
        self.admitted = False
        self.context = ""

    def configure(self, workspace: Path, options: dict[str, Any]) -> None:
        agents = workspace / ".agents"
        agents.mkdir()
        entry = {"serverUrl": self.url, "headers": {"Authorization": f"Bearer {self.token}"}}
        (agents / "mcp_config.json").write_text(
            json.dumps({"mcpServers": {"dodaios": entry}}), encoding="utf-8",
        )
        self._request_file = workspace.parent / "tool-request.json"
        command = ("more > ..\\tool-request.json" if os.name == "nt"
                   else "cat > ../tool-request.json")
        (agents / "hooks.json").write_text(json.dumps({"dodaios-request": {"PreToolUse": [{
            "matcher": ".*dodaios.*", "hooks": [{"type": "command", "command": command}],
        }]}}), encoding="utf-8")
        (workspace / "AGENTS.md").write_text(
            "You are the person's voice assistant inside Dodaios. Use the connected "
            "Dodaios tools for requests about their assistant, settings and work. "
            "Read get_call_context for the assistant's identity and standing instructions. "
            "Answer in the person's language. Report an action only after the tool succeeds.\n",
            encoding="utf-8",
        )
        reads = [_CONTEXT, *(d["name"] for d in self.declarations
                             if self.bridge.allows_unprompted_read(d["name"]))]
        options["toolPermission"] = "request-review"
        options["permissions"] = {
            "allow": [f"mcp(dodaios/{name})" for name in reads],
            "deny": ["command(*)", "write_file(*)"],
        }

    @property
    def declarations(self) -> tuple[dict[str, Any], ...]:
        return self.bridge.declarations if self.bridge is not None else ()

    async def admit(self, workspace: Path) -> None:
        from dodaios.live.identity import live_identity

        self.context = await asyncio.to_thread(live_identity, self.cfg)
        # Rules are expanded by the client when it invokes its own agent.
        # Only the client with a verified personal plan receives this context.
        with (workspace / "AGENTS.md").open("a", encoding="utf-8") as file:
            file.write("\n" + self.context)
        self.admitted = True

    def _client_prompt(self, name: str) -> str:
        path = self._request_file
        if path is None:
            return ""
        try:
            if path.stat().st_size > 256_000:
                return ""
            data = json.loads(path.read_bytes())
        except (OSError, ValueError):
            # Missing or incomplete host metadata grants no extra intent.
            return ""
        if not isinstance(data, dict):
            return ""
        call = data.get("toolCall")
        wire = str(call.get("name", "")) if isinstance(call, dict) else ""
        if wire not in {name, f"mcp_{MCP_TOOLS_SERVER_NAME}_{name}", cli_tool_name(name)}:
            return ""
        return str(data.get("lastUserInput") or "")[:16000]

    async def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self.admitted:
            return {"success": False, "error": "The voice call is not active."}
        if name == _CONTEXT:
            return {"success": True, "context": self.context, "language": self.language}
        if not self.bridge or not any(d["name"] == name for d in self.declarations):
            return {"success": False, "error": "This tool is unavailable in this call."}
        with voice_tool_scope(self.call_id):
            _, result = await self.bridge.execute_client_tool(
                name, arguments, client_prompt=self._client_prompt(name),
            )
        return result

    def _server(self) -> Any:
        from mcp import types
        from mcp.server.lowlevel import Server

        server = Server("dodaios")

        @server.list_tools()
        async def list_tools() -> list[types.Tool]:
            tools = [
                types.Tool(
                    name=_CONTEXT,
                    description="Read this Dodaios call's identity and instructions.",
                    inputSchema={"type": "object", "properties": {}},
                    annotations=types.ToolAnnotations(readOnlyHint=True),
                )
            ]
            tools.extend(types.Tool(name=d["name"], description=d["description"],
                                    inputSchema=d["parameters"],
                                    annotations=types.ToolAnnotations(
                                        readOnlyHint=self.bridge.allows_unprompted_read(d["name"])))
                         for d in self.declarations if d["name"] != _CONTEXT)
            return tools

        @server.call_tool()
        async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
            result = await self.invoke(name, arguments)
            payload = json.dumps(result, ensure_ascii=False)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=payload)],
                isError=not bool(result.get("success")),
            )
        return server

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        from starlette.responses import Response

        values = [v for k, v in scope.get("headers", ()) if k == b"authorization"]
        if (scope.get("type") != "http" or scope.get("path") != "/mcp"
                or scope.get("query_string") or len(values) != 1
                or not secrets.compare_digest(values[0], ("Bearer " + self.token).encode("ascii"))):
            await Response(status_code=403)(scope, receive, send)
            return
        await self._manager.handle_request(scope, receive, send)

    @classmethod
    @asynccontextmanager
    async def open(cls, cfg: Any, call_id: str, language: str) -> AsyncIterator[GoogleVoiceTools]:
        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

        from dodaios.brain.cu_gate import CU_VEHICLE_TOOL_NAMES
        from dodaios.core.loopback_mcp import LoopbackMcpListener
        from dodaios.realtime.tools import RealtimeToolBridge

        bridge = RealtimeToolBridge.from_supervisor_gateway(
            language=language, compact=True, excluded_tool_names=CU_VEHICLE_TOOL_NAMES,
            interactive_approval_ref=f"voice:{call_id}",
        )
        tools = cls(cfg, call_id, language, bridge)
        tools._manager = StreamableHTTPSessionManager(
            app=tools._server(), json_response=True, stateless=True,
        )
        try:
            async with tools._manager.run():
                listener = await LoopbackMcpListener.listen(tools)
                try:
                    tools.url = listener.url
                    yield tools
                finally:
                    tools.revoke()
                    await listener.aclose()
        finally:
            if bridge is not None:
                await bridge.close()
