"""The MCP surface a coding thread opens other coding agents with.

One tool (``dodaios.society.thread_spawn``) on a surface of its own,
``/api/control/mcp/threads``. The tools surface next to it carries the person's
mail, calendar and machine; most coding CLIs get none of that in a thread, and
opening an agent must not be the reason to hand it to them.

The calling thread is the one named in the request's session header, which the
harness writes into the CLI's configuration (``dodaios_harness.use_coding_thread``).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from dodaios.core.branding import MCP_THREADS_SERVER_NAME

log = logging.getLogger(__name__)


def build_server() -> Any:
    import mcp.types as types
    from mcp.server.lowlevel import Server

    from dodaios.society import thread_spawn

    server: Any = Server(MCP_THREADS_SERVER_NAME)

    @server.list_tools()  # type: ignore[misc, no-untyped-call]
    async def _list_tools() -> list[Any]:
        return [
            types.Tool(
                name=thread_spawn.TOOL_NAME,
                description=await thread_spawn.description(),
                inputSchema=thread_spawn.SCHEMA,
                annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=False),
                # Claude Code hides deferred tools behind a search; this one is asked for by name.
                _meta={"anthropic/alwaysLoad": True},
            )
        ]

    @server.call_tool()  # type: ignore[misc, no-untyped-call]
    async def _call_tool(name: str, arguments: dict[str, Any] | None) -> Any:
        from dodaios.mcp.agents.context import chat_service
        from dodaios.mcp.dodaios_tools_server import CHAT_SESSION_REF

        try:
            if name != thread_spawn.TOOL_NAME:
                raise ValueError(f"Unknown tool: {name}")
            receipt = await thread_spawn.open_threads(
                chat_service(), CHAT_SESSION_REF.get() or "", (arguments or {}).get("agents")
            )
            text, failed = json.dumps(receipt, ensure_ascii=False), False
        except ValueError as exc:  # the agent reads the reason and corrects its call
            text, failed = str(exc), True
        except Exception as exc:  # broad-except: a tool failure is data for the model
            log.warning("threads MCP: %s failed", name, exc_info=True)
            text, failed = f"{type(exc).__name__}: {exc}", True
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)], isError=failed
        )

    return server


__all__ = ["build_server"]
