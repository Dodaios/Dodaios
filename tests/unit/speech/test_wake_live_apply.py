"""Live opt-in, disabled boot and non-primary isolation."""

import asyncio

import pytest

from dodaios.speech import pipeline as pl
from tests.unit.speech.test_pipeline_lightweight_wake import FakeTTS


@pytest.mark.asyncio
async def test_switch_arms_parked_loop_and_disarms_immediately(monkeypatch):
    monkeypatch.setattr(pl, "_owns_ambient_duties", lambda: True)
    pipe = pl.SpeechPipeline(tts=FakeTTS(), enable_wake=False, enable_local_whisper=False)
    parked = asyncio.create_task(pipe._wait_while_wake_disabled())
    await asyncio.sleep(0)
    assert not parked.done()
    pipe.set_wake_activation(True)
    await asyncio.wait_for(parked, timeout=1)
    assert pipe._wake_listening_enabled()
    assert pipe._stt is None
    pipe.set_wake_activation(False)
    assert not pipe._wake_listening_enabled()
    assert pipe._wake_reload_event.is_set()


def test_secondary_instance_cannot_arm(monkeypatch):
    monkeypatch.setattr(pl, "_owns_ambient_duties", lambda: False)
    pipe = pl.SpeechPipeline(tts=FakeTTS(), enable_wake=True, enable_local_whisper=False)
    pipe.set_wake_activation(True)
    assert not pipe._wake_listening_enabled()
