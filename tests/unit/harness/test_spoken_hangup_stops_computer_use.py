"""A spoken hang-up stops Computer Use, like the hotkey and the close button do."""
import asyncio
from types import SimpleNamespace

import pytest

import dodaios.speech.pipeline as pipeline_mod
from dodaios.core.bus import EventBus
from dodaios.core.protocols import HarnessResult, HarnessTask
from dodaios.cu import direct
from dodaios.harness import computer_use_context as cu_context
from dodaios.live.session import LiveVoiceSession
from dodaios.plugins.harness import computer_use as harness
from tests.unit.cu.test_direct import _computer, _shoot
from tests.unit.speech.test_realtime_mode import _pipe, _SilentMic


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr("dodaios.cu.geometry.list_monitors", lambda: [])
    monkeypatch.setattr(harness, "_DESKTOP_LOCK", asyncio.Lock())
    cu_context.clear_cu_suppression()
    cu_context.register_active_cu_token(None)
    yield
    cu_context.clear_cu_suppression()
    cu_context.register_active_cu_token(None)


class _SpokenHangup(LiveVoiceSession):
    """The real session; only the provider connection is left out."""

    async def handle_control(self, message):
        await self._send_json(
            {
                "type": "audio_ready",
                "provider": "fake",
                "input_sample_rate": 16_000,
                "output_sample_rate": 24_000,
            }
        )
        # What handle_live_voice_hangup does once the person confirmed.
        self._ending = asyncio.create_task(self.end(reason="voice_pattern"))

    async def handle_audio_frame(self, _pcm):
        return None


@pytest.mark.asyncio
async def test_spoken_hangup_stops_a_running_mission_and_opens_the_window(monkeypatch):
    clicks = []
    clicking = asyncio.Event()

    def loop(task, ctx, cancel_token=None):
        async def run():
            while True:
                clicks.append(1)
                clicking.set()
                yield HarnessResult(stdout="click", is_final=False)
                await asyncio.sleep(0.02)

        return run()

    config = SimpleNamespace(live=SimpleNamespace(), brain=SimpleNamespace(reply_language="en"))
    monkeypatch.setattr(
        "dodaios.realtime.factory.build_realtime_session",
        lambda **k: _SpokenHangup(
            session_id="s1",
            send_binary=k["send_binary"],
            send_json=k["send_json"],
            providers=[SimpleNamespace(name="fake")],
            config=config,
        ),
    )
    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", lambda **_k: _SilentMic())
    monkeypatch.setattr(harness, "_resolve_run_cu_loop", lambda: loop)
    ctx = cu_context.ComputerUseContext(object(), object(), object(), bus=EventBus())

    async def drain():
        task = HarnessTask(prompt="m", timeout_s=20)
        return [chunk async for chunk in harness.ComputerUseHarness(ctx).invoke(task)]

    mission = asyncio.create_task(drain())
    try:
        await asyncio.wait_for(clicking.wait(), 10)
        reason = await asyncio.wait_for(_pipe()._active_realtime_session(), 10)
        assert reason == "voice_pattern"
        assert not cu_context.cu_mission_active()
        assert cu_context.cu_recently_cancelled()
    finally:
        cu_context.cancel_active_cu("test end")
        await mission


@pytest.mark.asyncio
async def test_a_hangup_during_the_first_input_call_presses_nothing(monkeypatch):
    computer, actuator, _, _ = _computer()
    shot = await _shoot(computer, revision=1)

    def readiness(*args, **kwargs):
        # The person hangs up while the call still checks the permissions.
        _pipe().request_voice_hangup()
        return None

    monkeypatch.setattr(direct, "readiness", readiness)
    await computer.run(
        "s1",
        {
            "frame_id": shot["frame"]["frame_id"],
            "steps": [{"action": "click", "x": 5, "y": 5}],
        },
        revision=1,
    )
    assert cu_context.cu_recently_cancelled()
    assert actuator.events == []
