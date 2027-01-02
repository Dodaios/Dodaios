"""Unit tests for unified YouTube / music / media_control rerouting."""

from __future__ import annotations

from types import SimpleNamespace

from dodaios.brain.tool_use_loop import ToolUseLoop
from dodaios.core import music_service as ms
from dodaios.live.tools import LiveTools
from dodaios.realtime.tools import RealtimeToolBridge


class _StubTool:
    def __init__(self, name: str, risk_tier: str = "monitor") -> None:
        self.name = name
        self.risk_tier = risk_tier
        self.description = name
        self.schema = {"type": "object", "properties": {}}


def test_plan_music_reroute_ordinary_youtube_to_chrome(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "auto")

    target, args = ms.plan_music_reroute(
        "youtube_music",
        {"action": "search", "query": "lofi beats"},
        "search youtube for lofi beats",
        available=("youtube_music", "open_app", "media_control"),
    )
    assert target == "open_app"
    assert args == {
        "app_name": "chrome",
        "arguments": "https://www.youtube.com/results?search_query=lofi+beats",
    }

    target2, args2 = ms.plan_music_reroute(
        "youtube_music",
        {"action": "open"},
        "open youtube",
        available=("youtube_music", "open_app"),
    )
    assert target2 == "open_app"
    assert args2 == {"app_name": "chrome", "arguments": "https://www.youtube.com/"}


def test_plan_music_reroute_disconnected_control_uses_media_control(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "auto")

    target, args = ms.plan_music_reroute(
        "spotify",
        {"action": "pause", "query": "Chrome"},
        "pause the video",
        available=("spotify", "media_control"),
    )
    assert target == "media_control"
    assert args == {"action": "pause", "target": "Chrome"}

    # Liked songs / playlists stay on the music connector.
    t_liked, _ = ms.plan_music_reroute(
        "youtube_music",
        {"action": "play", "type": "liked"},
        "play my liked songs",
        available=("youtube_music", "media_control"),
    )
    assert t_liked == "youtube_music"

    t_pl, _ = ms.plan_music_reroute(
        "spotify",
        {"action": "play", "playlist": "Focus"},
        "play my Focus playlist",
        available=("spotify", "media_control"),
    )
    assert t_pl == "spotify"


def test_connected_service_is_not_hijacked_by_media_control(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ("spotify",))
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "auto")

    target, args = ms.plan_music_reroute(
        "spotify",
        {"action": "pause"},
        "pause spotify",
        available=("spotify", "media_control"),
    )
    assert target == "spotify"
    assert args == {"action": "pause"}


def test_tool_use_loop_resolves_internal_open_app(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "auto")

    yt_tool = _StubTool("youtube_music")
    open_app = _StubTool("open_app")
    loop = ToolUseLoop(
        SimpleNamespace(),  # type: ignore[arg-type]
        {"youtube_music": yt_tool},  # type: ignore[dict-item]
        SimpleNamespace(),  # type: ignore[arg-type]
        internal_tools={"open_app": open_app},  # type: ignore[dict-item]
    )
    resolved_tool, resolved_name, resolved_args = loop._reroute_music_tool(
        yt_tool,  # type: ignore[arg-type]
        "youtube_music",
        {"action": "open"},
        "open youtube",
    )
    assert resolved_tool is open_app
    assert resolved_name == "open_app"
    assert resolved_args["arguments"] == "https://www.youtube.com/"


def test_live_and_realtime_reroute_use_shared_planner(monkeypatch) -> None:
    monkeypatch.setattr(ms, "connected_music_services", lambda: ())
    monkeypatch.setattr(ms, "preferred_music_service", lambda: "auto")

    live = object.__new__(LiveTools)
    live._recent_user = [("", "pause the music")]
    catalog = (SimpleNamespace(name="spotify"), SimpleNamespace(name="media_control"))
    target, args = live._maybe_reroute_music("spotify", {"action": "pause"}, catalog)
    assert target == "media_control"
    assert args == {"action": "pause"}

    bridge = object.__new__(RealtimeToolBridge)
    bridge._last_user_text = "pause the music"
    bridge._descriptors = {"spotify": object(), "media_control": object()}
    rt_target, rt_args = bridge._maybe_reroute_music("spotify", {"action": "pause"})
    assert rt_target == "media_control"
    assert rt_args == {"action": "pause"}
