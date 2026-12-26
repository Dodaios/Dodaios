"""The backend build waits for the window's first paint only where it can hold the paint up.

An in-process window (pywebview) draws on a thread of the same interpreter as
the import storm of ``build_server``. The Electron shell is another process:
there the build used to sit idle until the paint report arrived, and for twelve
seconds when it never did.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core import startup_log
from dodaios.ui.desktop_boot import BackendBoot


class _Bootstrap:
    def __init__(self) -> None:
        self.painted = asyncio.Event()
        self.waits = 0

    async def wait_shell_painted(self, timeout: float) -> bool:  # noqa: ASYNC109 — mirrors FastBootstrap
        self.waits += 1
        try:
            await asyncio.wait_for(self.painted.wait(), timeout=timeout)
        except TimeoutError:
            return False
        return True


def _boot(
    loop: asyncio.AbstractEventLoop, *, electron: bool, monkeypatch
) -> tuple[Any, Any, list[str]]:
    bootstrap = _Bootstrap()
    boot = BackendBoot(SimpleNamespace(_bootstrap=bootstrap))
    boot.loop = loop
    prefetched: list[str] = []
    monkeypatch.setattr(boot, "_window_runs_in_own_process", lambda: electron)
    monkeypatch.setattr(boot, "_kick_voice_prefetch", lambda: prefetched.append("prefetch"))
    return boot, bootstrap, prefetched


@pytest.fixture
def marks(monkeypatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(startup_log, "mark", seen.append)
    return seen


def test_an_in_process_window_paints_before_the_build(monkeypatch, marks) -> None:
    monkeypatch.setenv("JARVIS_VOICE", "1")
    loop = asyncio.new_event_loop()
    try:
        boot, bootstrap, prefetched = _boot(loop, electron=False, monkeypatch=monkeypatch)
        loop.call_later(0.05, bootstrap.painted.set)

        boot.wait_for_shell_paint()

        assert bootstrap.painted.is_set(), "returned before the in-process window painted"
        assert marks == ["window_painted"]
        assert prefetched == []
        boot.start_prefetch()
        assert prefetched == ["prefetch"]
    finally:
        loop.close()


def test_the_electron_window_does_not_hold_the_build(monkeypatch, marks) -> None:
    monkeypatch.setenv("JARVIS_VOICE", "1")
    loop = asyncio.new_event_loop()
    try:
        boot, bootstrap, prefetched = _boot(loop, electron=True, monkeypatch=monkeypatch)

        boot.wait_for_shell_paint()

        # Nothing painted, nothing was waited for: the build may start now.
        assert not bootstrap.painted.is_set()
        assert marks == []
        boot.start_prefetch()
        assert prefetched == [], "the voice prefetch must follow the paint, not the build"

        # The paint arrives while the build runs: it is noted, and the prefetch follows it.
        loop.call_later(0.05, bootstrap.painted.set)
        loop.run_until_complete(asyncio.wait_for(boot._paint_watch_task, timeout=5))
        assert marks == ["window_painted"]
        assert prefetched == ["prefetch"]
    finally:
        loop.close()


def test_a_paint_that_never_arrives_releases_only_the_prefetch(monkeypatch, marks) -> None:
    monkeypatch.setenv("JARVIS_VOICE", "1")
    loop = asyncio.new_event_loop()
    try:
        boot, bootstrap, prefetched = _boot(loop, electron=True, monkeypatch=monkeypatch)

        async def never_painted(timeout: float) -> bool:  # noqa: ASYNC109 — mirrors FastBootstrap
            return False

        bootstrap.wait_shell_painted = never_painted  # type: ignore[method-assign]
        boot.wait_for_shell_paint()
        loop.run_until_complete(asyncio.wait_for(boot._paint_watch_task, timeout=5))

        assert marks == []
        assert prefetched == ["prefetch"]
    finally:
        loop.close()


def test_voice_off_starts_no_prefetch(monkeypatch, marks) -> None:
    monkeypatch.setenv("JARVIS_VOICE", "off")
    loop = asyncio.new_event_loop()
    try:
        bootstrap = _Bootstrap()
        bootstrap.painted.set()
        boot = BackendBoot(SimpleNamespace(_bootstrap=bootstrap))
        boot.loop = loop
        started: list[str] = []
        monkeypatch.setattr(boot, "_window_runs_in_own_process", lambda: True)
        monkeypatch.setitem(
            __import__("sys").modules,
            "dodaios.audio.device_init",
            SimpleNamespace(start_audio_device_prefetch=lambda: started.append("audio")),
        )
        monkeypatch.setitem(
            __import__("sys").modules,
            "dodaios.speech.warmup_prefetch",
            SimpleNamespace(start_tts_import_prefetch=lambda: started.append("tts")),
        )

        boot.wait_for_shell_paint()
        loop.run_until_complete(asyncio.wait_for(boot._paint_watch_task, timeout=5))
        boot.start_prefetch()

        assert marks == ["window_painted"]
        assert started == []
    finally:
        loop.close()


def test_without_a_bootstrap_there_is_nothing_to_wait_for(monkeypatch, marks) -> None:
    loop = asyncio.new_event_loop()
    try:
        boot = BackendBoot(SimpleNamespace(_bootstrap=None))
        boot.loop = loop
        boot.wait_for_shell_paint()
        assert marks == []
    finally:
        loop.close()


def test_the_shell_kind_is_asked_the_way_the_launcher_asks(monkeypatch) -> None:
    from dodaios.ui import electron_runtime

    boot = BackendBoot(SimpleNamespace(_bootstrap=None))
    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _dir=None: "electron")
    assert boot._window_runs_in_own_process() is True
    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _dir=None: "pywebview")
    assert boot._window_runs_in_own_process() is False

    def unreadable(_dir: Any = None) -> str:
        raise OSError("managed runtime folder unreadable")

    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", unreadable)
    assert boot._window_runs_in_own_process() is False
