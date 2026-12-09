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


def test_ordinary_youtube_search_reroutes_to_default_browser(
    monkeypatch,
) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "search", "query": "python tutorials"},
        "search youtube for python tutorials",
    )
    assert name == "open_app"
    assert tool is loop._tools["open_app"]
    assert args == {
        "app_name": "https://www.youtube.com/results?search_query=python+tutorials",
    }


def test_play_on_youtube_is_not_intercepted_as_browser_search(
    monkeypatch,
) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ("spotify", "youtube_music"))
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "spotify")
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["spotify"],
        "spotify",
        {"action": "play", "query": "lofi beats", "type": "track"},
        "play lofi beats on YouTube",
    )
    assert name == "youtube_music"
    assert tool is loop._tools["youtube_music"]
    assert args == {"action": "play", "query": "lofi beats", "type": "song"}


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


def test_ordinary_youtube_resolves_open_app_from_internal_tools(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    visible_tools = {
        "youtube_music": _StubTool("youtube_music"),
        "spotify": _StubTool("spotify"),
        "media_control": _StubTool("media_control"),
    }
    internal_tools = {"open_app": _StubTool("open_app")}
    loop = ToolUseLoop(
        brain=_FakeBrain(),
        executor=_FakeExecutor(),
        tools=visible_tools,
        internal_tools=internal_tools,
    )
    tool, name, args = loop._reroute_music_tool(
        visible_tools["youtube_music"],
        "youtube_music",
        {"action": "search", "query": "lofi beats"},
        "search youtube for lofi beats",
    )
    assert name == "open_app"
    assert tool is internal_tools["open_app"]
    assert args == {
        "app_name": "https://www.youtube.com/results?search_query=lofi+beats",
    }


def test_spotify_connected_wins_over_disconnected_media_control(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ("spotify",))
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "auto")
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "pause"},
        "pause the music",
    )
    assert name == "spotify"
    assert tool is loop._tools["spotify"]
    assert args == {"action": "pause"}


def test_liked_songs_not_stripped_to_media_control_play(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "play", "type": "liked"},
        "play my liked songs",
    )
    assert name == "youtube_music"
    assert tool is loop._tools["youtube_music"]
    assert args == {"action": "play", "type": "liked"}


def test_media_tools_expose_read_only_and_describe_args() -> None:
    from dodaios.core.tool_read_only import allows_read
    from dodaios.plugins.tool.media_control import MediaControlTool
    from dodaios.plugins.tool.youtube_music_rest import YouTubeMusicRestTool

    mc = MediaControlTool()
    assert allows_read(mc, {"action": "now_playing"}) is True
    assert allows_read(mc, {"action": "list_sessions"}) is True
    assert allows_read(mc, {"action": "pause"}) is False
    assert mc.describe_args({"action": "now_playing", "target": "Spotify"}) == {
        "level": "read",
        "task": "Spotify",
    }

    ytm = YouTubeMusicRestTool()
    assert allows_read(ytm, {"action": "now_playing"}) is True
    assert allows_read(ytm, {"action": "search", "query": "Bach"}) is True
    assert allows_read(ytm, {"action": "play", "query": "Bach"}) is False
    assert ytm.describe_args({"action": "search", "query": "Bach"}) == {
        "level": "read",
        "task": "Bach",
    }


def test_live_tools_reroutes_ordinary_youtube_and_disconnected_control(monkeypatch) -> None:
    from types import SimpleNamespace

    from dodaios.live.tools import LiveTools

    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    live = LiveTools.__new__(LiveTools)
    live._recent_user = []
    live._hangup_confirmation = SimpleNamespace(pending_turn=None, is_pending=False)
    catalog = (
        SimpleNamespace(name="youtube_music"),
        SimpleNamespace(name="spotify"),
        SimpleNamespace(name="open_app"),
        SimpleNamespace(name="media_control"),
    )

    live.user_text = "search youtube for jazz"
    target, planned = live._maybe_reroute_music(
        "youtube_music", {"action": "search", "query": "jazz"}, catalog
    )
    assert target == "open_app"
    assert planned == {
        "app_name": "https://www.youtube.com/results?search_query=jazz",
    }

    live.user_text = "pause the video"
    target, planned = live._maybe_reroute_music(
        "youtube_music", {"action": "pause"}, catalog
    )
    assert target == "media_control"
    assert planned == {"action": "pause"}


def test_ordinary_youtube_search_does_not_fall_back_to_connected_youtube_music(
    monkeypatch,
) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ("youtube_music", "spotify"))
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "youtube_music")
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "search", "query": "lofi beats"},
        "search youtube for lofi beats",
    )
    assert name == "open_app"
    assert tool is loop._tools["open_app"]
    assert args == {
        "app_name": "https://www.youtube.com/results?search_query=lofi+beats",
    }


def test_play_on_youtube_when_ytmusic_disconnected_reroutes_to_open_app_not_spotify(
    monkeypatch,
) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ("spotify",))
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "spotify")
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "play", "query": "Timeless"},
        "play Timeless on YouTube",
    )
    assert name == "open_app"
    assert tool is loop._tools["open_app"]
    assert args == {"app_name": "https://www.youtube.com/results?search_query=Timeless"}


def test_search_and_play_when_ytmusic_disconnected_reroutes_to_open_app(
    monkeypatch,
) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ("spotify",))
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "spotify")
    loop = _loop()
    tool, name, args = loop._reroute_music_tool(
        loop._tools["youtube_music"],
        "youtube_music",
        {"action": "play", "query": "Timeless"},
        "search and play Timeless",
    )
    assert name == "open_app"
    assert tool is loop._tools["open_app"]
    assert args == {"app_name": "https://www.youtube.com/results?search_query=Timeless"}
