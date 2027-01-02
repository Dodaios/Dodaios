"""Unit tests for the OAuth-free media_control tool and _media_call helpers."""

from __future__ import annotations

import uuid

import pytest

from dodaios.core.protocols import ExecutionContext
from dodaios.platform.media_session import MediaSessionCapability, NowPlaying
from dodaios.plugins.tool.media_control import MediaControlTool


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid.uuid4(),
        user_utterance="media control",
        config={},
        memory_read=None,
    )


class _FakeMedia:
    def __init__(
        self,
        cap: MediaSessionCapability,
        sessions: list[NowPlaying] | None = None,
    ) -> None:
        self._cap = cap
        self._sessions = list(sessions or [])
        self.calls: list[tuple[str, str | None]] = []

    async def capability(self) -> MediaSessionCapability:
        return self._cap

    async def list_sessions(self, *, query: str | None = None) -> list[NowPlaying]:
        self.calls.append(("list_sessions", query))
        if not query:
            return list(self._sessions)
        q = query.lower()
        return [s for s in self._sessions if q in s.title.lower() or q in s.app.lower()]

    async def now_playing(self, *, query: str | None = None) -> NowPlaying | None:
        self.calls.append(("now_playing", query))
        hits = await self.list_sessions(query=query)
        return hits[0] if hits else None

    async def play(self, *, query: str | None = None) -> bool:
        self.calls.append(("play", query))
        return True

    async def pause(self, *, query: str | None = None) -> bool:
        self.calls.append(("pause", query))
        return True

    async def toggle(self, *, query: str | None = None) -> bool:
        self.calls.append(("toggle", query))
        return True

    async def next(self, *, query: str | None = None) -> bool:
        self.calls.append(("next", query))
        return True

    async def previous(self, *, query: str | None = None) -> bool:
        self.calls.append(("previous", query))
        return True


def test_risk_tier_and_read_only_metadata() -> None:
    tool = MediaControlTool(media=_FakeMedia(MediaSessionCapability(True, True, "fake")))
    assert tool.risk_tier_for_args({"action": "now_playing"}) == "safe"
    assert tool.risk_tier_for_args({"action": "list_sessions"}) == "safe"
    assert tool.read_only_for_args({"action": "now_playing"}) is True
    assert tool.risk_tier_for_args({"action": "pause"}) == "monitor"
    assert tool.read_only_for_args({"action": "pause"}) is False
    assert tool.risk_tier_for_args({"action": "weird"}) == "ask"
    assert tool.describe_args({"action": "pause", "target": "Chrome"}) == {
        "level": "write",
        "task": "Chrome",
    }


@pytest.mark.asyncio
async def test_readable_media_list_now_playing_and_target_control() -> None:
    yt = NowPlaying(
        title="Python Tutorial",
        artist="Creator",
        album="",
        app="Google Chrome",
        status="playing",
        is_browser=True,
        can_pause=True,
        can_next=True,
    )
    spotify = NowPlaying(
        title="Karma Police",
        artist="Radiohead",
        album="OK Computer",
        app="Spotify",
        status="paused",
        can_play=True,
    )
    media = _FakeMedia(MediaSessionCapability(True, True, "winrt"), [yt, spotify])
    tool = MediaControlTool(media=media)

    listed = await tool.execute({"action": "list_sessions"}, _ctx())
    assert listed.success is True
    assert listed.output["count"] == 2

    current = await tool.execute({"action": "now_playing", "target": "Python"}, _ctx())
    assert current.success is True
    assert current.output["track"] == "Python Tutorial"
    assert current.output["backend"] == "winrt"

    paused = await tool.execute({"action": "pause", "target": "Python"}, _ctx())
    assert paused.success is True
    assert paused.output["verified"] is True
    assert ("pause", "Python") in media.calls

    missing = await tool.execute({"action": "pause", "target": "MissingTab"}, _ctx())
    assert missing.success is False
    assert "No active media session matching" in (missing.error or "")


@pytest.mark.asyncio
async def test_disabled_control_flag_and_toggle_fallback() -> None:
    locked = NowPlaying(
        title="Live Stream",
        artist="Channel",
        album="",
        app="Google Chrome",
        status="playing",
        can_pause=False,
        can_toggle=False,
    )
    tool = MediaControlTool(media=_FakeMedia(MediaSessionCapability(True, True, "winrt"), [locked]))
    res = await tool.execute({"action": "pause"}, _ctx())
    assert res.success is False
    assert "does not advertise 'pause'" in (res.error or "")

    toggle_ok = NowPlaying(
        title="Live Stream",
        artist="Channel",
        album="",
        app="Google Chrome",
        status="playing",
        can_pause=False,
        can_toggle=True,
    )
    tool2 = MediaControlTool(
        media=_FakeMedia(MediaSessionCapability(True, True, "winrt"), [toggle_ok])
    )
    res2 = await tool2.execute({"action": "pause"}, _ctx())
    assert res2.success is True


@pytest.mark.asyncio
async def test_blind_media_key_state_tracking() -> None:
    media = _FakeMedia(MediaSessionCapability(False, True, "media-keys", "install winrt"))
    tool = MediaControlTool(media=media)

    blocked_target = await tool.execute({"action": "pause", "target": "Chrome"}, _ctx())
    assert blocked_target.success is False

    blocked_play = await tool.execute({"action": "play"}, _ctx())
    assert blocked_play.success is False

    paused = await tool.execute({"action": "pause"}, _ctx())
    assert paused.success is True
    assert paused.output["verified"] is False

    resumed = await tool.execute({"action": "play"}, _ctx())
    assert resumed.success is True

    toggled = await tool.execute({"action": "toggle"}, _ctx())
    assert toggled.success is True
    # toggle flipped blind_pause_sent back to True, so play is allowed once more
    resumed2 = await tool.execute({"action": "play"}, _ctx())
    assert resumed2.success is True
