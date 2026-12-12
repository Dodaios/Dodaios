"""Interrupting speech and cancelling work are separate live session controls."""

from __future__ import annotations

import asyncio

import pytest

from dodaios.realtime.protocol import RealtimeEvent
from tests.fakes.fake_native_voice import FakeToolGateway, local_voice_like_provider
from tests.unit.live.test_background_tasks import _catalog, _in_call, _released


@pytest.mark.asyncio
async def test_cancel_stops_pending_work_and_accepts_a_new_order(tmp_path):
    gateway = FakeToolGateway(_catalog())
    session, wire = _in_call(local_voice_like_provider(), tmp_path, gateway)
    tools = session._tools
    try:
        job = await _released(tools, gateway)
        token = tools.cancel_token
        await session.handle_control({"type": "cancel_work"})
        await asyncio.gather(job.work, return_exceptions=True)
        assert token.is_cancelled()
        assert job.status == "cancelled" and not tools.tasks.running()
        assert not gateway.finished
        await session.handle_control({"type": "text_input", "text": "Check the current status"})
        assert not tools.cancel_token.is_cancelled()
        assert tools.user_text == "Check the current status"
        assert wire.names()[-1] == "send_text"
    finally:
        session._ledger.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("event", ["speech_started", "interrupted"])
async def test_a_speech_edge_clears_audio_without_cancelling_work(tmp_path, event):
    gateway = FakeToolGateway(_catalog())
    session, wire = _in_call(local_voice_like_provider(), tmp_path, gateway)
    tools = session._tools
    try:
        task = await _released(tools, gateway)
        session.playback_active = True
        await session._native_event(RealtimeEvent(type=event))
        assert not tools.cancel_token.is_cancelled()
        assert not task.work.done()
        if event == "speech_started":
            assert "interrupt" in wire.names()
        gateway.gates["brief-agent"].set()
        await asyncio.wait_for(task.work, timeout=5)
        assert task.status == "done"
        assert gateway.finished == ["brief-agent"]
    finally:
        await tools.cancel_work()
        session._ledger.close()


@pytest.mark.asyncio
async def test_cancel_while_idle_never_starts_an_action(tmp_path):
    gateway = FakeToolGateway(_catalog())
    session, wire = _in_call(local_voice_like_provider(), tmp_path, gateway)
    try:
        await session.handle_control({"type": "cancel_work"})
        assert not gateway.calls and not session._tools.tasks.running()
        assert not wire.tool_results
    finally:
        session._ledger.close()
