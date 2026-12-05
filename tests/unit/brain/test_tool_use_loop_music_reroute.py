"""Tests for ToolUseLoop._reroute_music_tool separating YouTube & OAuth-free media_control."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dodaios.brain.tool_use_loop import ToolUseLoop
from dodaios.core import music_service as ms
from dodaios.core.protocols import ToolResult


@dataclass
class _StubTool:
    name: str
    description: str = ""
    schema: dict[str, Any] | None = None
    risk_tier: str = "monitor"

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        return ToolResult(success=True, output=args)


class _FakeBrain:
    async def complete(self, req: Any):  # pragma: no cover
        raise NotImplementedError


class _FakeExecutor:
    async def execute(self, *args: Any, **kwargs: Any):  # pragma: no cover
        raise NotImplementedError


def _loop() -> ToolUseLoop:
    tools = {
        "youtube_music": _StubTool("youtube_music"),
        "spotify": _StubTool("spotify"),
        "open_app": _StubTool("open_app"),
        "media_control": _StubTool("media_control"),
    }
    return ToolUseLoop(brain=_FakeBrain(), executor=_FakeExecutor(), tools=tools)


def test_ordinary_youtube_reroutes_disconnected_youtube_music_to_open_app_chrome(
    monkeypatch,
) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "play", "query": "python tutorials"},
        "pull up python tutorials on youtube",
    )
    assert name == "open_app"
    assert tool is loop._tools["open_app"]
    assert args == {
        "app_name": "chrome",
        "arguments": "https://www.youtube.com/results?search_query=python+tutorials",
    }


def test_disconnected_local_media_control_reroutes_to_media_control(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "pause", "query": "python"},
        "pause the python video",
    )
    assert name == "media_control"
    assert tool is loop._tools["media_control"]
    assert args == {"action": "pause", "target": "python"}


def test_explicit_youtube_music_stays_on_youtube_music(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "play", "query": "Radiohead"},
        "play Radiohead on youtube music",
    )
    assert name == "youtube_music"
    assert tool is loop._tools["youtube_music"]
    assert args == {"action": "play", "query": "Radiohead"}
