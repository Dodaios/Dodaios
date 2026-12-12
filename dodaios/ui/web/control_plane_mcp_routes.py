"""HTTP routes for the Agentic IDE control-plane MCP tools (``/api/agentic-ide/control-plane``).

All handlers are plain ``def`` functions because they perform synchronous
filesystem, subprocess, or CPU-bound HTML validation work and FastAPI runs
them in its worker threadpool without blocking the shared event loop.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from dodaios.agentic_ide.control_plane_mcp import (
    call_control_plane_tool,
    list_control_plane_tools,
    verify_visual_html,
)

router = APIRouter(prefix="/api/agentic-ide/control-plane", tags=["control-plane-mcp"])


class ControlPlaneCallBody(BaseModel):
    tool: str = Field(min_length=1, description="Control-plane MCP tool name.")
    arguments: dict[str, Any] = Field(
        default_factory=dict,
        description="JSON object of arguments for the tool.",
    )


class VisualVerifyBody(BaseModel):
    html: str = Field(description="Self-contained HTML or SVG visual reply markup.")


@router.get("/tools", openapi_extra={"x-jarvis-readonly": True})
def control_plane_list_tools() -> dict[str, Any]:
    """Return MCP tool schemas offered by the Agentic IDE control-plane."""
    tools = list_control_plane_tools()
    return {"tools": tools, "count": len(tools)}


@router.post("/call")
def control_plane_call_tool(body: ControlPlaneCallBody) -> dict[str, Any]:
    """Invoke one control-plane MCP tool by name."""
    arguments = body.arguments
    if body.tool.strip() in {"dodaios_project_read", "dodaios_project_run_action"}:
        from dodaios.agentic_ide.thread_folders import allowed_thread_folder

        raw = arguments.get("folder")
        if not isinstance(raw, str) or not raw.strip():
            raise HTTPException(status_code=422, detail="Project folder required.")
        folder = allowed_thread_folder(raw)
        if folder is None:
            raise HTTPException(status_code=403, detail="Select a connected project folder.")
        arguments = {**arguments, "folder": str(folder)}
    try:
        return call_control_plane_tool(body.tool, arguments)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown control-plane tool") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid control-plane arguments") from exc


@router.post("/verify-visual", openapi_extra={"x-jarvis-readonly": True})
def control_plane_verify_visual(body: VisualVerifyBody) -> dict[str, Any]:
    """Verify a self-contained HTML/SVG visual reply for safety, structure, and theme tokens."""
    return verify_visual_html(body.html)
