"""Call setup must make progress under unrelated desktop I/O pressure."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest


@pytest.mark.asyncio
async def test_handoff_does_not_wait_for_deadline_probe(monkeypatch):
    from dodaios.live import runtime
    from dodaios.realtime import factory
    from dodaios.speech.realtime_session_runner import RealtimeSessionRunner

    calls = []
    probe_entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    hangup = asyncio.Event()

    def blocked_budget(_config):
        loop.call_soon_threadsafe(probe_entered.set)
        release.wait(5)
        return 60

    async def publish(event):
        calls.append(event.action)

    monkeypatch.setattr(factory, "realtime_handshake_budget_s", blocked_budget)
    monkeypatch.setattr(runtime, "_active", {})
    pipe = SimpleNamespace(
        _session_browser_audio=True, _config=None, _bus=SimpleNamespace(publish=publish),
        _hangup_event=hangup, _current_voice_session_id="handoff",
    )
    runner = SimpleNamespace(pipe=pipe, input_buffer=None, outgoing=False)
    handoff = asyncio.create_task(RealtimeSessionRunner._browser_handover(runner))
    try:
        await asyncio.wait_for(probe_entered.wait(), 2)
        assert calls == ["start"]
        hangup.set()
        assert await asyncio.wait_for(handoff, 1) == (True, "hotkey")
        assert calls == ["start", "stop"]
    finally:
        release.set()
        hangup.set()
        await asyncio.gather(handoff, return_exceptions=True)


def test_context_and_recorder_start_even_when_all_default_workers_are_busy(tmp_path, monkeypatch):
    from dodaios.core.bus import EventBus
    from dodaios.core.events import VoiceSessionStarted, VoiceTurnStarted
    from dodaios.live import prestage
    from dodaios.sessions.recorder import SessionRecorder
    from dodaios.sessions.store import SessionStore

    calls = []

    def load(_cfg):
        calls.append("identity")
        return "identity", "identity", ""

    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: tmp_path)
    monkeypatch.setattr("dodaios.live.identity.identity_parts", load)
    monkeypatch.setattr("dodaios.core.brief_wishes.wishes_rule", lambda: "")
    store = SessionStore(tmp_path / "test.db")
    store.open()
    bus = EventBus()
    SessionRecorder(store).attach(bus)

    async def start():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        blocked = threading.Event()
        blocker = loop.run_in_executor(None, blocked.wait, 6)
        try:
            cfg = SimpleNamespace()
            async with asyncio.timeout(3):
                prestage.start("call", cfg=cfg, brain=SimpleNamespace())
                await bus.publish(VoiceSessionStarted(session_id="call", connecting=True))
                prestage.start("call", cfg=cfg, brain=SimpleNamespace())
                staged = await prestage.claim("call")
                assert staged is not None
                try:
                    assert staged.identity_with_memory == "identity"
                    assert calls == ["identity"]
                    await bus.publish(VoiceTurnStarted(session_id="call", turn_id="first"))
                    assert store.get_session("call") is not None
                    assert not blocker.done()
                finally:
                    staged.close_unused()
        finally:
            blocked.set()
            await blocker
            prestage.discard("call")

    try:
        asyncio.run(start())
    finally:
        store.close()


@pytest.mark.asyncio
async def test_cancelled_context_claim_does_not_open_a_second_context(monkeypatch):
    from dodaios.live import prestage

    started = asyncio.Event()
    closed = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def prepare(session_id, *_args):
        loop.call_soon_threadsafe(started.set)
        release.wait(4)
        ledger = SimpleNamespace(close=lambda: loop.call_soon_threadsafe(closed.set))
        return prestage.StagedContext(session_id, ledger=ledger)

    monkeypatch.setattr(prestage, "_prepare_sync", prepare)
    prestage.start("cancel", cfg=SimpleNamespace())
    try:
        await asyncio.wait_for(started.wait(), 2)
        claim = asyncio.create_task(prestage.claim("cancel"))
        await asyncio.sleep(0)
        claim.cancel()
        with pytest.raises(asyncio.CancelledError):
            await claim
    finally:
        release.set()
        prestage.discard("cancel")
    await asyncio.wait_for(closed.wait(), 2)
