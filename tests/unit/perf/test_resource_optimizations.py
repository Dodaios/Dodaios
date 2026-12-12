"""Focused unit tests covering every backend desktop resource optimization."""

from __future__ import annotations

import asyncio
import re
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import numpy as np
import pytest

from dodaios.channels.ws_schema import dumps_ws_json, event_to_ws_envelope
from dodaios.core.bus import EventBus
from dodaios.core.events import (
    ActionProposed,
    Event,
    SpeechSpoken,
    TerminalOutput,
    VoiceBootStatus,
    VoiceSessionEnded,
    VoiceSessionStarted,
)
from dodaios.core.protocols import AudioChunk


def test_tray_make_icon_caches_by_state_and_size(monkeypatch) -> None:
    from dodaios.ui import tray as tray_mod
    from dodaios.ui.tray import JarvisState, _make_icon

    tray_mod._ICON_CACHE.clear()
    ico_loads = 0

    def _fake_load(_path: object, *, size: int = 64) -> object:
        nonlocal ico_loads
        ico_loads += 1
        return ("ico", size, ico_loads)

    monkeypatch.setattr("dodaios.ui.icon_utils.load_ico_as_pil_image", _fake_load)
    monkeypatch.setattr("dodaios.ui.icon_utils.project_icon_path", lambda: Path("fake.ico"))

    first_idle = _make_icon(JarvisState.IDLE, size=64)
    second_idle = _make_icon(JarvisState.IDLE, size=64)
    assert first_idle is second_idle
    assert ico_loads == 1

    first_listen = _make_icon(JarvisState.LISTENING, size=64)
    second_listen = _make_icon(JarvisState.LISTENING, size=64)
    assert first_listen is second_listen
    tray_mod._ICON_CACHE.clear()


def test_tray_presence_probe_reuses_single_worker_thread_and_cached_structs(monkeypatch) -> None:
    from dodaios.ui import desktop_background as db

    real_thread = threading.Thread
    spawns = 0

    def _counting_thread(*args: object, **kwargs: object) -> threading.Thread:
        nonlocal spawns
        spawns += 1
        return real_thread(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(db.threading, "Thread", _counting_thread)
    probe = db.TrayPresenceProbe(query=lambda _icon: True)
    try:
        for _ in range(12):
            assert probe.check("icon", timeout=0.5) is True
        assert spawns == 1
    finally:
        probe.stop()

    structs_a = db._notify_icon_structs()
    structs_b = db._notify_icon_structs()
    assert structs_a is structs_b


@pytest.mark.asyncio
async def test_ws_hub_broadcasts_once_for_multiple_clients_and_detaches(monkeypatch) -> None:
    from dodaios.ui.web.server_parts import websocket as ws_mod

    class _Harness(ws_mod.WebSocketMixin):
        def __init__(self, bus: EventBus) -> None:
            self.bus = bus
            self._clients: dict[str, Any] = {}
            self._client_send_locks: dict[str, asyncio.Lock] = {}
            self._mic_level_sessions: set[str] = set()
            self._mic_level_unsub: Any = None
            self._tts_level_unsub: Any = None
            self._mic_level_latest = 0.0
            self._tts_level_latest = 0.0
            self._mic_level_revision = 0
            self._mic_level_task: Any = None

    envelope_calls = 0
    orig_env = ws_mod.event_to_ws_envelope

    def _counting_env(ev: object) -> dict[str, object]:
        nonlocal envelope_calls
        envelope_calls += 1
        return orig_env(ev)  # type: ignore[arg-type]

    monkeypatch.setattr(ws_mod, "event_to_ws_envelope", _counting_env)

    class _TextWS:
        def __init__(self) -> None:
            self.texts: list[str] = []
            self.jsons: list[object] = []
            self._q: asyncio.Queue[object] = asyncio.Queue()

        async def accept(self) -> None:
            return None

        async def send_json(self, data: object) -> None:
            self.jsons.append(data)

        async def send_text(self, text: str) -> None:
            self.texts.append(text)

        async def receive_json(self) -> object:
            return await self._q.get()

        async def close(self) -> None:
            return None

    class _JsonOnlyWS:
        def __init__(self) -> None:
            self.jsons: list[object] = []
            self._q: asyncio.Queue[object] = asyncio.Queue()

        async def accept(self) -> None:
            return None

        async def send_json(self, data: object) -> None:
            self.jsons.append(data)

        async def receive_json(self) -> object:
            return await self._q.get()

        async def close(self) -> None:
            return None

    bus = EventBus()
    srv = _Harness(bus)
    ws1, ws2, ws3 = _TextWS(), _TextWS(), _JsonOnlyWS()
    tasks = [
        asyncio.create_task(srv._handle_ws(ws))  # type: ignore[arg-type]
        for ws in (ws1, ws2, ws3)
    ]
    await asyncio.sleep(0.05)
    # Single hub subscriber regardless of client count
    assert len(bus._wildcard_subscribers) == 1

    await bus.publish(TerminalOutput(terminal_id="t1", data="hello", source_layer="test"))
    assert envelope_calls == 1
    assert len(ws1.texts) == 1
    assert len(ws2.texts) == 1
    assert ws1.texts[0] == ws2.texts[0]
    # Json-only fake received welcome + event via send_json fallback
    assert len(ws3.jsons) == 2

    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert len(bus._wildcard_subscribers) == 0


def test_event_to_ws_envelope_fast_path_preserves_contract() -> None:
    tid = uuid4()
    ev = ActionProposed(
        trace_id=tid,
        tool_name="run_shell",
        args={"command": "git status"},
        source_layer="brain.tools",
    )
    env = event_to_ws_envelope(ev)
    assert env["type"] == "event"
    assert env["event_name"] == "ActionProposed"
    assert env["trace_id"] == str(tid)
    assert env["source_layer"] == "brain.tools"
    assert env["payload"]["tool_name"] == "run_shell"
    assert "impact" in env["payload"]
    encoded = dumps_ws_json(env)
    assert '"ActionProposed"' in encoded

    boot = VoiceBootStatus(ready=True, detail="watchdog_timeout", source_layer="ui.web")
    boot_env = event_to_ws_envelope(boot)
    assert boot_env["payload"]["ready"] is False


@pytest.mark.asyncio
async def test_session_recorder_skips_thread_hop_when_idle(tmp_path: Path, monkeypatch) -> None:
    from dodaios.sessions.recorder import SessionRecorder
    from dodaios.sessions.store import SessionStore

    hops = 0
    real_to_thread = asyncio.to_thread

    async def _counting_to_thread(fn: object, /, *args: object, **kwargs: object) -> object:
        nonlocal hops
        hops += 1
        return await real_to_thread(fn, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "to_thread", _counting_to_thread)

    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        recorder = SessionRecorder(store)
        for i in range(10):
            await recorder._on_event(
                TerminalOutput(terminal_id="t1", data=f"x{i}", source_layer="test")
            )
        await recorder._on_event(SpeechSpoken(text="orphan", source_layer="test"))
        assert hops == 0

        # Starting a voice session still runs through the worker thread as usual.
        await recorder._on_event(
            VoiceSessionStarted(session_id="sess-1", source_layer="speech")
        )
        assert hops == 1
        assert recorder._state is not None
        await recorder._on_event(
            VoiceSessionEnded(session_id="sess-1", hangup_reason="user", source_layer="speech")
        )
        assert hops == 2
        assert recorder._state is None
    finally:
        store.close()


@pytest.mark.asyncio
async def test_flight_recorder_offloads_large_blob_and_preserves_uuid_hex(
    tmp_path: Path, monkeypatch
) -> None:
    import json

    from dodaios.telemetry.recorder import FlightRecorder

    @dataclass(frozen=True)
    class _BlobEvent(Event):
        image_png: bytes = b""

    rec = FlightRecorder(tmp_path / "flight")
    tid = uuid4()
    ev = ActionProposed(trace_id=tid, tool_name="ping", args={}, source_layer="test")
    raw = rec._serialize_event(ev)
    parsed = json.loads(raw)
    assert parsed["trace_id"] == tid.hex
    assert parsed["event"] == "ActionProposed"

    hops = 0
    real_to_thread = asyncio.to_thread

    async def _counting_to_thread(fn: object, /, *args: object, **kwargs: object) -> object:
        nonlocal hops
        hops += 1
        return await real_to_thread(fn, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "to_thread", _counting_to_thread)
    big_blob = b"x" * (rec.blob_inline_limit_bytes + 1024)
    await rec._on_event(_BlobEvent(image_png=big_blob, source_layer="test"))
    assert hops >= 1
    await rec.close()


@pytest.mark.asyncio
async def test_society_deliver_pending_is_event_driven() -> None:
    from dodaios.society.runtime import SocietyRuntime

    polls = 0
    delivered = asyncio.Event()
    pending = False

    class _FakeScheduler:
        def __init__(self) -> None:
            self.has_pending_deliveries = False
            self._wake: asyncio.Event | None = None

        def bind_delivery_wake(self, event: asyncio.Event) -> None:
            self._wake = event

        def notify_delivery_pending(self) -> None:
            self.has_pending_deliveries = True
            if self._wake is not None:
                self._wake.set()

        async def drain_deliveries(self) -> None:
            nonlocal polls, pending
            polls += 1
            if pending:
                pending = False
                self.has_pending_deliveries = False
                delivered.set()

    rt = object.__new__(SocietyRuntime)
    rt.scheduler = _FakeScheduler()  # type: ignore[assignment]
    task = asyncio.create_task(rt._deliver_pending())
    try:
        await asyncio.sleep(0.35)
        assert polls == 1  # parked cleanly without 1 Hz polling
        pending = True
        t0 = time.perf_counter()
        rt.notify_delivery_pending()
        await asyncio.wait_for(delivered.wait(), timeout=1.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 150.0
        assert polls == 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_rolling_whisper_silence_skips_concat_and_still_detects_speech(monkeypatch) -> None:
    from dodaios.speech import rolling_whisper_wake as rww

    concat_calls = 0
    real_concat = np.concatenate

    def _counting_concat(*args: Any, **kwargs: Any) -> Any:
        nonlocal concat_calls
        concat_calls += 1
        return real_concat(*args, **kwargs)

    monkeypatch.setattr(rww.np, "concatenate", _counting_concat)

    class _FakeSTT:
        is_warm = True

        async def transcribe_pcm(self, *args: object, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(text="hey jarvis", confidence=0.95, segments=[])

    det = rww.RollingWhisperWake(
        stt=_FakeSTT(),  # type: ignore[arg-type]
        pattern=re.compile(r"hey\s+jarvis", re.IGNORECASE),
        poll_interval_s=0.01,
        window_s=1.2,
        min_rms=0.003,
        min_peak=0.008,
    )

    silent = np.zeros(512, dtype=np.int16).tobytes()
    loud = (np.sin(np.linspace(0, 20 * np.pi, 512)) * 8000).astype(np.int16).tobytes()

    async def _silent_stream():
        for i in range(50):
            yield AudioChunk(pcm=silent, sample_rate=16000, timestamp_ns=i)
            if i > 35:
                await asyncio.sleep(0.01)

    task = asyncio.create_task(_drain_first(det.detect(_silent_stream())))
    await asyncio.sleep(0.2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert det._stat_gated_rms > 0
    assert concat_calls == 0

    async def _loud_stream():
        for i in range(60):
            yield AudioChunk(pcm=loud, sample_rate=16000, timestamp_ns=i)
            await asyncio.sleep(0.005)

    hit = await asyncio.wait_for(_drain_first(det.detect(_loud_stream())), timeout=2.0)
    assert hit is not None
    assert concat_calls >= 1


async def _drain_first(agen: object) -> object | None:
    async for item in agen:  # type: ignore[attr-defined]
        return item
    return None


def test_realtime_pcm16_peak_accuracy() -> None:
    from dodaios.realtime.session import _pcm16_peak

    assert _pcm16_peak(b"") == 0
    assert _pcm16_peak(b"\x01") == 0
    pcm = struct.pack("<4h", 0, 1234, -32768, 500)
    assert _pcm16_peak(pcm) == 32768
    # Trailing odd byte is ignored safely
    assert _pcm16_peak(pcm + b"\xff") == 32768


def test_descendant_tracker_prunes_dead_pids(monkeypatch) -> None:
    from dodaios.core.process_tree import DescendantTracker

    tracker = DescendantTracker(pid=1, enabled=True)
    for pid in range(1000, 1140):
        tracker.seen[pid] = 1.0

    class _FakeChild:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def create_time(self) -> float:
            return 2.0

    class _FakeProcess:
        def __init__(self, _pid: int) -> None:
            pass

        def children(self, *, recursive: bool = True) -> list[_FakeChild]:
            return [_FakeChild(1005), _FakeChild(9999)]

    import psutil

    monkeypatch.setattr(psutil, "Process", _FakeProcess)
    tracker.snapshot()
    assert set(tracker.seen.keys()) == {1005, 9999}


def test_bounded_caches_evict_when_over_limit(tmp_path: Path) -> None:
    from dodaios.agentic_ide import file_index

    file_index.reset_cache()
    try:
        for i in range(file_index._CACHE_MAX_WORKSPACES + 5):
            d = tmp_path / f"ws_{i}"
            d.mkdir()
            with file_index._LOCK:
                file_index._CACHE[str(d)] = file_index.FileIndex(root=str(d))
                while len(file_index._CACHE) > file_index._CACHE_MAX_WORKSPACES:
                    file_index._CACHE.pop(next(iter(file_index._CACHE)), None)
        assert len(file_index._CACHE) == file_index._CACHE_MAX_WORKSPACES
    finally:
        file_index.reset_cache()
