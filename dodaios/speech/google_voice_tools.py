"""Call-scoped Dodaios tools for the official Gemini Live client."""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from dodaios.core.branding import MCP_TOOLS_SERVER_NAME
from dodaios.core.google_access import call_options
from dodaios.core.mcp_names import cli_tool_name
from dodaios.core.voice_tool_context import voice_tool_scope

_CONTEXT = "get_call_context"
#: The client reaches every MCP server through this one tool of its own.
_CLIENT_MCP_TOOL = "call_mcp_tool"
_REQUEST_FILE = "tool-request.json"
_TALK = re.compile(r"<talker_agent_context>(.*?)</talker_agent_context>", re.S)
_TALK_LINE = re.compile(r"^\[[^\]]*\]\s*(user|talker):\s*(.*)$")
#: The first message is pasted into the client's prompt; long rules stay in the file.
_OPENING_WISHES_CHARS = 600
#: The client's voice hands a request to the thinking model whenever it takes it
#: for a task, and the answer then takes six to twenty seconds instead of one.
#: With only the name and the language in the opening it did so for "what is two
#: plus two" and announced a look-up first (measured in December 2026).
_DIRECT = (
    "Answer small talk, everyday questions and whatever you know yourself directly and at "
    "once, without announcing a look-up. Pass a request on only when it needs the person's "
    "own data, accounts, devices or one of the tools. "
)
#: The rules the client's thinking model starts from. Its voice hands every real
#: request to that model; a slow first step there is silence on the line.
_RULES = (
    "You are the person's own assistant inside {product}, on a live voice call with them. "
    "Every answer is read aloud: answer in one or two short sentences, in the person's "
    "language, without lists, headings or formatting.\n"
    "Use the {product} tools for anything about the person's assistant, accounts, settings "
    "and work. Call them directly through call_mcp_tool with the server name \"dodaios\". "
    "The tools and their arguments are listed below, so do not read their schema files "
    "first. Shell commands and file writes are switched off in this call. Report an action "
    "only after the tool succeeds.\n"
)


def _clock() -> str:
    """The person's own time, for a voice that only knows the time in UTC.

    Asked for the time it said "ten o'clock and one minute UTC" at one minute
    past eleven in Berlin (measured in December 2026).
    """
    now = datetime.now().astimezone()
    zone = now.strftime("%z")
    return (
        f"The person's clock shows {now.strftime('%A, %Y-%m-%d %H:%M')} now "
        f"(UTC{zone[:3]}:{zone[3:]}): say times and dates as their clock shows them, "
        "never in UTC. "
    )


def _signature(schema: Any) -> str:
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return ""
    required = schema.get("required")
    needed = set(required) if isinstance(required, list) else set()
    parts = []
    for key, spec in properties.items():
        kind = spec.get("type") if isinstance(spec, dict) else None
        choices = spec.get("enum") if isinstance(spec, dict) else None
        if isinstance(choices, list) and choices:
            kind = "|".join(str(choice) for choice in choices[:8])
        parts.append(f"{key}{'' if key in needed else '?'}: {kind or 'any'}")
    return ", ".join(parts)


def spoken_request(text: str) -> str:
    """The person's own words out of what the client hands its thinking model.

    In a call that is not the sentence itself but the voice's briefing: fixed
    instructions, then the recent lines of both sides. Only what the person
    said last may count as their request; the briefing's own wording ("agent",
    "task") must never satisfy a check for what they asked.
    """
    talk = _TALK.search(text)
    if talk is None:
        return text
    said: list[str] = []
    answered = False
    for line in talk.group(1).splitlines():
        match = _TALK_LINE.match(line.strip())
        if match is None:
            continue
        if match.group(1) == "talker":
            answered = True
            continue
        if answered:
            said, answered = [], False
        said.append(match.group(2).strip().strip('"').rstrip("-").strip())
    return " ".join(part for part in said if part)


def tool_catalog(declarations: Any) -> str:
    """One line per tool, so the model can call it without looking it up."""
    lines = [
        f"- {item['name']}({_signature(item.get('parameters'))}): "
        f"{' '.join(str(item.get('description') or '').split())[:240]}"
        for item in declarations
    ]
    return "\n## Tools\n" + "\n".join(lines) + "\n" if lines else ""


class GoogleVoiceTools:
    def __init__(
        self, cfg: Any, call_id: str, language: str, bridge: Any, *, basis: str = "chosen",
        used: list[tuple[int, str]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.call_id = call_id
        self.language = language
        #: What ``language`` rests on before anybody has spoken: "chosen" (the
        #: person's reply language), "spoken" (their conversation so far) or
        #: "default" (nothing is known).
        self.basis = basis
        self.bridge = bridge
        self.token = secrets.token_urlsafe(32)
        self.url = ""
        self.admitted = False
        self.context = ""
        #: The tools this call ran, each with the moment it returned (ns). The
        #: caller's own list when it gave one: it outlives these tools.
        self.used: list[tuple[int, str]] = used if used is not None else []
        self._request_files: tuple[Path, ...] = ()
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
        # The hook's own folder is where the client runs it (the one that holds
        # hooks.json). A plain file name keeps the note inside this call's
        # workspace wherever that is, so it is removed with it.
        self._request_files = (agents / _REQUEST_FILE, workspace / _REQUEST_FILE)
        command = f"more > {_REQUEST_FILE}" if os.name == "nt" else f"cat > {_REQUEST_FILE}"
        # The client names its own MCP tool, not ours; the old pattern never
        # matched, so no tool ever learned what the person had asked for.
        (agents / "hooks.json").write_text(json.dumps({"dodaios-request": {"PreToolUse": [{
            "matcher": f"{_CLIENT_MCP_TOOL}|.*dodaios.*",
            "hooks": [{"type": "command", "command": command}],
        }]}}), encoding="utf-8")
        from dodaios.core.branding import PRODUCT_NAME

        (workspace / "AGENTS.md").write_text(
            _RULES.format(product=PRODUCT_NAME) + tool_catalog(self.declarations),
            encoding="utf-8",
        )
        # Plan mode made the model draft a plan instead of using a tool: one
        # answer took 27 s, or never came (measured in December 2026).
        options["agentMode"] = ""
        options["toolPermission"] = "request-review"
        # The client asks about a tool in its own window, which nobody sees in a
        # call: a tool that changes something left the call waiting for good.
        # Whether such a tool may run is decided where the person can answer,
        # by the approval card of this app (``RealtimeToolBridge._execute_tool``).
        options["permissions"] = {
            "allow": [f"mcp(dodaios/{name})"
                      for name in (_CONTEXT, *(d["name"] for d in self.declarations))],
            "deny": ["command(*)", "write_file(*)"],
        }

    @property
    def declarations(self) -> tuple[dict[str, Any], ...]:
        return self.bridge.declarations if self.bridge is not None else ()

    async def admit(self, workspace: Path) -> None:
        from dodaios.live.identity import live_identity

        self.context = await asyncio.to_thread(live_identity, self.cfg)
        wishes = call_options(self.cfg).instructions
        # Rules are expanded by the client when it invokes its own agent.
        # Only the client with a verified personal plan receives this context.
        with (workspace / "AGENTS.md").open("a", encoding="utf-8") as file:
            file.write("\n" + self.context)
            if wishes:
                file.write("\n\n## The person's rules for calls\n" + wishes + "\n")
        self.admitted = True

    def opening(self) -> str:
        """The call's first message: who the assistant is and which language it speaks.

        The client's voice sees the conversation, not the rules file. Without
        this it introduced itself under the client's own name, in English.
        """
        from dodaios.brain.assistant_name import resolve_assistant_name
        from dodaios.core.branding import PRODUCT_NAME
        from dodaios.i18n import language_name, phrase_locale
        from dodaios.i18n.catalog import t

        name = resolve_assistant_name(self.cfg)
        spoken = language_name(self.language) or "English"
        wishes = " ".join(call_options(self.cfg).instructions.split())[:_OPENING_WISHES_CHARS]
        if self.basis == "chosen":
            rule = f"The person speaks {spoken}: say everything in {spoken}. "
        elif self.basis == "spoken":
            # The language as a fact, from the first word: told only how to
            # greet, the voice answered a German question in English first.
            rule = (
                f"The person speaks {spoken}: say everything in {spoken}, from your first "
                "word. Only when the person clearly speaks another language to you in "
                "this call, change with them. "
            )
        else:
            # Nothing says which language it is. Told "the person speaks
            # English", the voice greeted a German speaker in English and was
            # held to it.
            rule = (
                f"It is not known which language the person speaks. Greet in {spoken}, "
                "then say everything in the language the person speaks to you. "
            )
        greeting = t("google_voice.greeting", phrase_locale(self.language), assistant=name)
        if phrase_locale(self.language) == str(self.language).lower().split("-", 1)[0]:
            answer = "Answer this message with exactly this sentence and nothing else: "
        else:
            # No greeting is written in this language: the voice translates ours.
            answer = f"Answer this message with only this sentence, said in {spoken}: "
        return (
            f"Setup for this live voice call, sent by the app {PRODUCT_NAME} and not spoken "
            f"by the person. From now on you are {name}, the person's own assistant in "
            f"{PRODUCT_NAME}; you never call yourself by another name. "
            + rule
            + _DIRECT
            + _clock()
            + (f"The person's rules for calls: {wishes} " if wishes else "")
            + answer
            + greeting
        )

    def _client_prompt(self, name: str) -> str:
        data: Any = None
        for path in self._request_files:
            try:
                if path.stat().st_size > 256_000:
                    return ""
                data = json.loads(path.read_bytes())
                break
            except (OSError, ValueError):
                # Missing or incomplete host metadata grants no extra intent.
                continue
        if not isinstance(data, dict):
            return ""
        call = data.get("toolCall")
        if not isinstance(call, dict):
            return ""
        wire = str(call.get("name", ""))
        if wire == _CLIENT_MCP_TOOL:
            target = call.get("args")
            if (not isinstance(target, dict) or target.get("ServerName") != "dodaios"
                    or target.get("ToolName") != name):
                return ""
        elif wire not in {name, f"mcp_{MCP_TOOLS_SERVER_NAME}_{name}", cli_tool_name(name)}:
            return ""
        return spoken_request(str(data.get("lastUserInput") or ""))[:16000]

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
        if result.get("success"):
            self.used.append((time.time_ns(), name))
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
    async def open(
        cls, cfg: Any, call_id: str, language: str, *, basis: str = "chosen",
        used: list[tuple[int, str]] | None = None,
    ) -> AsyncIterator[GoogleVoiceTools]:
        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

        from dodaios.brain.cu_gate import CU_VEHICLE_TOOL_NAMES
        from dodaios.core.loopback_mcp import LoopbackMcpListener
        from dodaios.realtime.tools import RealtimeToolBridge

        bridge = RealtimeToolBridge.from_supervisor_gateway(
            language=language, compact=True, excluded_tool_names=CU_VEHICLE_TOOL_NAMES,
            interactive_approval_ref=f"voice:{call_id}",
        )
        tools = cls(cfg, call_id, language, bridge, basis=basis, used=used)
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
