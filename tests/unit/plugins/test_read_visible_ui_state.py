"""Regression tests for ReadVisibleUIStateTool against real UIANode objects.

Covers the 2026-12-09 live voice incident (session 065539de):
``read_visible_ui_state`` read ``node.text`` on ``UIANode``, crashing with
``AttributeError: 'UIANode' object has no attribute 'text'`` because ``UIANode``
exposes ``name`` and ``value`` (plus ``is_password`` for redaction).
"""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dodaios.core.protocols import ExecutionContext, Observation, UIANode
from dodaios.plugins.tool.read_visible_ui_state import ReadVisibleUIStateTool


class _StubVisionSource:
    def __init__(self, obs: Observation) -> None:
        self._obs = obs

    async def observe(self) -> Observation:
        return self._obs


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(), user_utterance="", config={}, memory_read=None
    )


@pytest.mark.asyncio
async def test_read_visible_ui_state_reads_uia_node_name_and_value_without_crashing() -> None:
    obs = Observation(
        trace_id=uuid4(),
        timestamp_ns=1,
        screenshot_path=None,
        screenshot_hash="abc",
        nodes=(
            UIANode(role="Window", name="Google Cloud console"),
            UIANode(role="Edit", name="Search", value="my first project"),
            UIANode(role="Button", name="Delete", value="Delete"),
            UIANode(role="Edit", name="Password", value="s3cr3t-token", is_password=True),
            UIANode(role="Text", name="", value="N8N Workflow Test Demo"),
            UIANode(role="Pane", name="   ", value=""),
        ),
    )
    tool = ReadVisibleUIStateTool(vision_source=_StubVisionSource(obs))

    res = await tool.execute({"include_screenshot": False, "max_text_chars": 4000}, _ctx())

    assert res.success is True, res.error
    assert res.output["node_count"] == 6
    texts = res.output["visible_texts"]
    assert "Google Cloud console" in texts
    assert "Search: my first project" in texts
    assert "Delete" in texts
    assert "N8N Workflow Test Demo" in texts
    # Password field value must NEVER leak into visible_texts.
    assert "Password" in texts
    assert all("s3cr3t-token" not in item for item in texts)


@pytest.mark.asyncio
async def test_read_visible_ui_state_respects_max_text_chars_and_includes_screenshot(
    tmp_path: Path,
) -> None:
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
    shot = tmp_path / "screen.png"
    shot.write_bytes(png_bytes)

    obs = Observation(
        trace_id=uuid4(),
        timestamp_ns=2,
        screenshot_path=str(shot),
        screenshot_hash="def",
        nodes=(
            UIANode(role="Text", name="First visible label"),
            UIANode(role="Text", name="Second very long label that exceeds the small cap"),
        ),
    )
    tool = ReadVisibleUIStateTool(vision_source=_StubVisionSource(obs))

    res = await tool.execute({"include_screenshot": True, "max_text_chars": 25}, _ctx())

    assert res.success is True
    assert res.output["visible_texts"] == ["First visible label", "…"]
    assert len(res.artifacts) == 1
    assert res.artifacts[0]["type"] == "image"
    assert res.artifacts[0]["mime"] == "image/png"
    assert res.artifacts[0]["data"] == base64.b64encode(png_bytes).decode("ascii")


@pytest.mark.asyncio
async def test_read_visible_ui_state_still_accepts_legacy_text_doubles() -> None:
    obs = SimpleNamespace(
        window_title="Test Window",
        active_pid=42,
        screenshot_path=None,
        nodes=(SimpleNamespace(text="Legacy node text"),),
    )
    tool = ReadVisibleUIStateTool(vision_source=_StubVisionSource(obs))  # type: ignore[arg-type]

    res = await tool.execute({}, _ctx())

    assert res.success is True
    assert res.output["visible_texts"] == ["Legacy node text"]
