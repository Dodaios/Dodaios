"""Unit tests for YouTube watch resolution, autoplay nudge, and fast browser+URL launches."""
from __future__ import annotations

import time
import types
from uuid import uuid4

import pytest

from dodaios.core.protocols import ExecutionContext
from dodaios.platform.media_session import MediaSessionCapability, NowPlaying
from dodaios.plugins.tool import open_app as oa
from dodaios.plugins.tool.open_app import (
    OpenAppTool,
    _is_plausible_app_name,
    _resolve_youtube_watch_url_sync,
    _should_resolve_youtube_watch,
)


def _ctx(utterance: str) -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(),
        user_utterance=utterance,
        config={},
        memory_read=None,
        approved_by="auto",
    )


class _FakeMedia:
    def __init__(self, sessions: list[NowPlaying]) -> None:
        self._sessions = list(sessions)
        self.play_calls: list[str | None] = []

    async def capability(self) -> MediaSessionCapability:
        return MediaSessionCapability(can_read=True, can_control=True, backend="fake")

    async def list_sessions(self, *, query: str | None = None) -> list[NowPlaying]:
        return list(self._sessions)

    async def now_playing(self, *, query: str | None = None) -> NowPlaying | None:
        return self._sessions[0] if self._sessions else None

    async def play(self, *, query: str | None = None) -> bool:
        self.play_calls.append(query)
        if self._sessions:
            s = self._sessions[0]
            self._sessions[0] = NowPlaying(
                title=s.title,
                artist=s.artist,
                album=s.album,
                app=s.app,
                status="playing",
                is_browser=s.is_browser,
            )
        return True


@pytest.mark.parametrize(
    "utterance",
    [
        "play Timeless on YouTube",
        "watch lo-fi beats on youtube",
        "listen to Jazz on youtube",
        "stream Timeless on YouTube",
        "search play Timeless",
        "Timeless laga youtube par",
        "Timeless bajao youtube pe",
        "Timeless chala youtube par",
        "spiel Timeless auf youtube",
    ],
)
def test_should_resolve_youtube_watch_matches_play_intents(utterance: str) -> None:
    url = "https://www.youtube.com/results?search_query=Timeless"
    assert _should_resolve_youtube_watch(url, utterance) is True


def test_should_resolve_youtube_watch_skips_plain_search() -> None:
    url = "https://www.youtube.com/results?search_query=cats"
    assert _should_resolve_youtube_watch(url, "search youtube for cats") is False


def test_resolve_youtube_watch_prioritizes_video_renderer_over_ad_videoid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = (
        '{"adSlotRenderer":{"videoId":"ADVIDEO1234"}}'
        '{"videoRenderer":{"videoId":"SONG1234567"}}'
    )

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self, _n: int) -> bytes:
            return html.encode("utf-8")

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: _Resp())
    resolved = _resolve_youtube_watch_url_sync(
        "https://www.youtube.com/results?search_query=Timeless"
    )
    assert resolved == "https://www.youtube.com/watch?v=SONG1234567&autoplay=1"


def test_long_youtube_query_url_is_plausible() -> None:
    long_url = (
        "https://www.youtube.com/results?search_query="
        "a+very+long+song+title+with+artist+and+remix+version+2026"
    )
    ok, _reason, kind = _is_plausible_app_name(long_url)
    assert ok is True
    assert kind == ""


async def test_bare_youtube_search_url_resolves_watch_and_nudges_paused_player(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[str] = []
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(oa, "configured_chrome_profile", lambda: None)
    monkeypatch.setattr(
        oa,
        "_resolve_youtube_watch_url_sync",
        lambda _url: "https://www.youtube.com/watch?v=5EpyN_6dqyk&autoplay=1",
    )
    monkeypatch.setattr(
        oa.os, "startfile", lambda target, *_a: started.append(target), raising=False
    )

    media = _FakeMedia(
        [
            NowPlaying(
                title="Timeless - The Weeknd",
                artist="The Weeknd",
                album="",
                app="Google Chrome",
                status="paused",
                is_browser=True,
            )
        ]
    )
    tool = OpenAppTool(media=media, playback_check_timeout_s=1.0)
    res = await tool.execute(
        {"app_name": "https://www.youtube.com/results?search_query=Timeless"},
        _ctx("play Timeless on YouTube"),
    )
    assert res.success is True
    assert started == ["https://www.youtube.com/watch?v=5EpyN_6dqyk&autoplay=1"]
    assert media.play_calls == ["Timeless - The Weeknd"]


async def test_multi_tab_chrome_url_launches_skip_raise_after_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spawned: list[list[str]] = []
    raise_calls: list[str] = []
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(oa, "configured_chrome_profile", lambda: None)
    monkeypatch.setattr(oa, "chrome_profile_launch_args", lambda *_a, **_k: [])
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(
            kind="executable", value=r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        ),
    )
    monkeypatch.setattr(oa.window_state, "find_chrome_profile_picker_window", lambda: None)

    def _slow_raise(name: str, **_k):
        raise_calls.append(name)
        time.sleep(2.0)
        return True, name

    monkeypatch.setattr(oa.window_state, "raise_after_launch", _slow_raise)
    monkeypatch.setattr(
        oa.OpenAppTool,
        "_spawn_detached",
        staticmethod(lambda argv, **_kw: spawned.append(argv)),
    )

    tool = OpenAppTool(playback_check_timeout_s=0.0)
    started = time.monotonic()
    for idx in range(4):
        res = await tool.execute(
            {"app_name": "chrome", "arguments": f"https://example.com/tab-{idx}"},
            _ctx("open example tabs"),
        )
        assert res.success is True
    elapsed = time.monotonic() - started
    assert elapsed < 1.0
    assert raise_calls == []
    assert len(spawned) == 4
    assert all("--new-window" not in argv for argv in spawned)
