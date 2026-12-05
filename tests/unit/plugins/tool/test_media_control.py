"""Unit tests for the OAuth-free media_control tool."""
from __future__ import annotations

import tomllib
from pathlib import Path
from uuid import uuid4

from dodaios.core.protocols import ExecutionContext
from dodaios.platform.media_session import MediaSessionCapability, NowPlaying
from dodaios.plugins.tool.media_control import MediaControlTool


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(), user_utterance="pause video", config={}, memory_read=None
    )


class _FakeController:
    def __init__(
        self,
        sessions: list[NowPlaying],
        *,
        can_read: bool = True,
        can_control: bool = True,
        backend: str = "winrt",
    ) -> None:
        self.sessions = list(sessions)
        self.cap = MediaSessionCapability(can_read, can_control, backend, "")
        self.calls: list[tuple[str, str | None]] = []

    async def capability(self) -> MediaSessionCapability:
        return self.cap

    async def list_sessions(self, *, query: str | None = None) -> list[NowPlaying]:
        if query:
            q = query.lower()
            return [s for s in self.sessions if q in f"{s.title} {s.artist} {s.app}".lower()]
        return list(self.sessions)

    async def now_playing(self, *, query: str | None = None) -> NowPlaying | None:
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


def test_media_control_registered_in_router_and_shortlist() -> None:
    from dodaios.brain.factory import ROUTER_TOOLS
    from dodaios.brain.tool_shortlist import CORE_PRIORITY

    assert "media_control" in ROUTER_TOOLS
    assert "media_control" in CORE_PRIORITY
    repo = Path(__file__).resolve().parents[4]
    data = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
    assert "media_control" in data["project"]["entry-points"]["jarvis.tool"]


def test_media_control_risk_tiers() -> None:
    tool = MediaControlTool(media=_FakeController([]))
    assert tool.risk_tier_for_args({"action": "now_playing"}) == "safe"
    assert tool.risk_tier_for_args({"action": "list_sessions"}) == "safe"
    for act in ("play", "pause", "toggle", "next", "previous"):
        assert tool.risk_tier_for_args({"action": act}) == "monitor"
    assert tool.risk_tier_for_args({"action": "unknown"}) == "ask"


async def test_media_control_lists_and_steers_sessions_without_oauth() -> None:
    tab1 = NowPlaying(
        "Lofi Beats", "ChilledCow", "", "Google Chrome", "playing",
        is_browser=True, can_play=False, can_pause=True,
    )
    tab2 = NowPlaying(
        "Python Asyncio Tutorial", "Real Python", "", "Google Chrome", "paused",
        is_browser=True, can_play=True, can_pause=False,
    )
    ctrl = _FakeController([tab1, tab2])
    tool = MediaControlTool(media=ctrl)

    listed = await tool.execute({"action": "list_sessions"}, _ctx())
    assert listed.success is True
    assert listed.output["count"] == 2
    assert listed.output["sessions"][0]["controls"] == {"play": False, "pause": True}

    resumed = await tool.execute({"action": "play", "target": "python"}, _ctx())
    assert resumed.success is True
    assert resumed.output["track"] == "Python Asyncio Tutorial"
    assert ctrl.calls == [("play", "python")]

    # Disallowed control flag refuses cleanly without calling backend.
    refused = await tool.execute({"action": "pause", "target": "python"}, _ctx())
    assert refused.success is False
    assert "does not advertise 'pause'" in (refused.error or "")

    missing = await tool.execute({"action": "pause", "target": "nonexistent"}, _ctx())
    assert missing.success is False
    assert "No active media session matching" in (missing.error or "")
