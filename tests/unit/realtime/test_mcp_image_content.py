"""Regression tests for MCP ImageContent delivery across Google Voice and Chat MCP.

Covers the 2026-12-09 live voice incident (session 065539de):
- ``computer`` and ``screen_snapshot`` attach screenshots in ``output["_image"]``,
  while ``read_visible_ui_state`` attaches screenshots in ``ToolResult.artifacts``.
- Previously ``RealtimeToolBridge._bounded_result`` left ``_image`` inside JSON
  text (causing >100 KB truncation) and dropped ``artifacts``; ``GoogleVoiceTools``
  emitted only ``TextContent``, forcing the client to spill outputs to disk and
  leaving the thinking model blind.
- Now images are stripped from text payloads and emitted as native MCP
  ``ImageContent`` blocks in both Google Voice calls and Chat MCP.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import mcp.types as types
import pytest

from dodaios.core import runtime_refs
from dodaios.core.config import JarvisConfig
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.mcp import dodaios_tools_server as chat_mcp
from dodaios.realtime.tools import RealtimeToolBridge, _bounded_result
from dodaios.speech.google_voice_tools import GoogleVoiceTools

_TINY_JPEG_B64 = base64.b64encode(b"\xff\xd8\xff\xe0fake-jpeg-data").decode("ascii")
_TINY_PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake-png-data").decode("ascii")


class _StubImageGateway:
    def __init__(self, responses: dict[str, ToolResult]) -> None:
        self._responses = responses
        self._descriptors = tuple(
            SupervisorToolDescriptor(
                name=name,
                description=f"Stub {name}",
                input_schema={"type": "object", "properties": {}},
                risk_tier="safe",
                is_action_tool=False,
            )
            for name in responses
        )

    def catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return self._descriptors

    def voice_catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return self._descriptors

    async def execute(
        self, name: str, _arguments: dict[str, Any], _request: Any
    ) -> ToolResult:
        return self._responses[name]

    async def publish_guard_denied(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def test_bounded_result_strips_large_image_before_size_check_and_keeps_artifacts() -> None:
    huge_b64 = "A" * 130_000
    res = _bounded_result(
        True,
        {"frame": {"frame_id": "f1"}, "front_window": "Chrome", "_image": {
            "mime": "image/jpeg", "data": huge_b64,
        }},
        None,
    )

    # Metadata must remain intact and untruncated despite >100 KB base64 image.
    assert res["success"] is True
    assert "truncated" not in res
    assert res["output"] == {"frame": {"frame_id": "f1"}, "front_window": "Chrome"}
    assert res["_images"] == [{"mime": "image/jpeg", "data": huge_b64}]

    art_res = _bounded_result(
        True,
        {"window_title": "Chrome", "visible_texts": ["Delete"]},
        None,
        artifacts=({"type": "image", "mime": "image/png", "data": _TINY_PNG_B64},),
    )
    assert art_res["output"] == {"window_title": "Chrome", "visible_texts": ["Delete"]}
    assert art_res["_images"] == [{"mime": "image/png", "data": _TINY_PNG_B64}]


@pytest.mark.asyncio
async def test_google_voice_mcp_emits_image_content_for_computer_and_strips_base64(
    tmp_path: Any, monkeypatch: Any
) -> None:
    from dodaios.live import identity

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    gateway = _StubImageGateway(
        {
            "computer": ToolResult(
                True,
                {
                    "success": True,
                    "executed": [],
                    "frame": {"frame_id": "f1-cc482eff", "width": 1366, "height": 768},
                    "front_window": "Google Cloud console - Google Chrome",
                    "_image": {"mime": "image/jpeg", "data": _TINY_JPEG_B64},
                },
            ),
            "read_visible_ui_state": ToolResult(
                True,
                {"window_title": "Google Chrome", "visible_texts": ["My First Project"]},
                artifacts=({"type": "image", "mime": "image/png", "data": _TINY_PNG_B64},),
            ),
        }
    )
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:call-cu",
    )
    tools = GoogleVoiceTools(JarvisConfig(), "call-cu", "de", bridge)
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)
    server = tools._server()

    # 1) computer screenshot (_image inside output)
    req1 = types.CallToolRequest(
        params=types.CallToolRequestParams(name="computer", arguments={})
    )
    resp1 = await server.request_handlers[types.CallToolRequest](req1)
    assert resp1.root.isError is False
    text_blocks = [c for c in resp1.root.content if c.type == "text"]
    image_blocks = [c for c in resp1.root.content if c.type == "image"]
    assert len(text_blocks) == 1
    assert len(image_blocks) == 1
    assert image_blocks[0].mimeType == "image/jpeg"
    assert image_blocks[0].data == _TINY_JPEG_B64
    parsed = json.loads(text_blocks[0].text)
    assert "_image" not in parsed["output"]
    assert "_images" not in parsed
    assert _TINY_JPEG_B64 not in text_blocks[0].text
    assert parsed["output"]["front_window"] == "Google Cloud console - Google Chrome"

    # 2) read_visible_ui_state screenshot (image inside ToolResult.artifacts)
    req2 = types.CallToolRequest(
        params=types.CallToolRequestParams(name="read_visible_ui_state", arguments={})
    )
    resp2 = await server.request_handlers[types.CallToolRequest](req2)
    assert resp2.root.isError is False
    images2 = [c for c in resp2.root.content if c.type == "image"]
    texts2 = [c for c in resp2.root.content if c.type == "text"]
    assert len(images2) == 1
    assert images2[0].mimeType == "image/png"
    assert images2[0].data == _TINY_PNG_B64
    assert _TINY_PNG_B64 not in texts2[0].text


@pytest.mark.asyncio
async def test_google_voice_mcp_delivers_recovery_screenshot_on_window_changed_error(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """When computer refuses because the front window changed, its fresh _image still ships."""
    from dodaios.live import identity

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    gateway = _StubImageGateway(
        {
            "computer": ToolResult(
                False,
                {
                    "success": False,
                    "executed": [],
                    "error": "The window in front changed since the last screenshot.",
                    "front_window": "Dodaios",
                    "_image": {"mime": "image/jpeg", "data": _TINY_JPEG_B64},
                },
                "The window in front changed since the last screenshot.",
            )
        }
    )
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:call-recovery",
    )
    tools = GoogleVoiceTools(JarvisConfig(), "call-recovery", "de", bridge)
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)
    server = tools._server()

    req = types.CallToolRequest(
        params=types.CallToolRequestParams(name="computer", arguments={})
    )
    resp = await server.request_handlers[types.CallToolRequest](req)
    assert resp.root.isError is True
    texts = [c for c in resp.root.content if c.type == "text"]
    images = [c for c in resp.root.content if c.type == "image"]
    assert len(images) == 1
    assert images[0].mimeType == "image/jpeg"
    assert images[0].data == _TINY_JPEG_B64
    assert "_image" not in texts[0].text
    assert _TINY_JPEG_B64 not in texts[0].text


@pytest.mark.asyncio
async def test_chat_mcp_strips_output_image_from_text_and_emits_image_content(
    monkeypatch: Any,
) -> None:
    previous = runtime_refs.get_supervisor_tool_gateway()
    gateway = _StubImageGateway(
        {
            "computer": ToolResult(
                True,
                {
                    "success": True,
                    "front_window": "Chrome",
                    "_image": {"mime": "image/jpeg", "data": _TINY_JPEG_B64},
                },
            )
        }
    )
    runtime_refs.set_supervisor_tool_gateway(gateway)
    try:
        server = chat_mcp.build_server()
        req = types.CallToolRequest(
            params=types.CallToolRequestParams(name="computer", arguments={})
        )
        resp = await server.request_handlers[types.CallToolRequest](req)
        assert resp.root.isError is False
        texts = [c for c in resp.root.content if c.type == "text"]
        images = [c for c in resp.root.content if c.type == "image"]
        assert len(texts) == 1
        assert "_image" not in texts[0].text
        assert _TINY_JPEG_B64 not in texts[0].text
        assert len(images) == 1
        assert images[0].mimeType == "image/jpeg"
        assert images[0].data == _TINY_JPEG_B64
    finally:
        runtime_refs.set_supervisor_tool_gateway(previous)
