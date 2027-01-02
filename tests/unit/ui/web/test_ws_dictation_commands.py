"""The composer's microphone commands, as the WebSocket hands them to the pipeline."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.core.events import ErrorOccurred
from dodaios.ui.web.server_parts.websocket import WebSocketMixin


class _Bus:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def publish(self, event: object) -> None:
        self.events.append(event)


class _Pipeline:
    def __init__(self, *, broken: bool = False) -> None:
        self.calls: list[object] = []
        self._broken = broken

    def start_dictation(self, *, target: str, source: str) -> bool:
        if self._broken:
            raise RuntimeError("no microphone")
        self.calls.append(("start", target, source))
        return True

    def stop_dictation(self) -> bool:
        self.calls.append("stop")
        return True

    def request_dictation_stop(self, *, discard: bool = False) -> bool:
        self.calls.append(("request_stop", discard))
        return True


async def _run(monkeypatch: pytest.MonkeyPatch, pipeline: _Pipeline, mode: str) -> _Bus:
    bus = _Bus()
    monkeypatch.setattr("dodaios.core.runtime_refs.get_speech_pipeline", lambda: pipeline)
    await WebSocketMixin._handle_dictation(SimpleNamespace(bus=bus), {"mode": mode})
    return bus


@pytest.mark.parametrize(
    ("mode", "call"),
    [
        ("start", ("start", "chat", "ws")),
        ("stop", "stop"),
        ("cancel", ("request_stop", True)),
        ("discard", ("request_stop", True)),
    ],
)
async def test_each_mode_reaches_its_own_pipeline_call(
    monkeypatch: pytest.MonkeyPatch, mode: str, call: object
) -> None:
    pipeline = _Pipeline()
    bus = await _run(monkeypatch, pipeline, mode)
    assert pipeline.calls == [call]
    assert bus.events == []


async def test_a_failed_command_closes_the_recording_pill(monkeypatch: pytest.MonkeyPatch) -> None:
    bus = await _run(monkeypatch, _Pipeline(broken=True), "start")
    [event] = bus.events
    assert isinstance(event, ErrorOccurred)
    assert (event.layer, event.recoverable) == ("ui.web.dictation", True)
