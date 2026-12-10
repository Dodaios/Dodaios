#!/usr/bin/env python
"""Repeatable resource-usage benchmark for the Dodaios desktop backend.

Measures CPU time, wall latency (p50/p95), memory allocations (tracemalloc),
thread spawns, and idle wakeup/poll counts across desktop shell, WebSocket
fan-out, event-bus observers, wake silence gating, society delivery, and
realtime audio/transcript hot paths.

Usage:
    python scripts/bench/resource_profile.py --json path/to/out.json
    python scripts/bench/resource_profile.py --compare baseline.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import threading
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def bench_tray_icons(iterations: int = 300) -> dict[str, Any]:
    from dodaios.ui.tray import JarvisState, _make_icon

    states = (
        JarvisState.IDLE,
        JarvisState.LISTENING,
        JarvisState.THINKING,
        JarvisState.SPEAKING,
        JarvisState.PAUSED,
        JarvisState.ERROR,
    )
    # Warm import once so benchmark reflects steady-state transitions.
    _make_icon(JarvisState.LISTENING)
    tracemalloc.start()
    t0_wall = time.perf_counter()
    t0_cpu = time.process_time()
    for i in range(iterations):
        _make_icon(states[i % len(states)])
    cpu_ms = (time.process_time() - t0_cpu) * 1000.0
    wall_ms = (time.perf_counter() - t0_wall) * 1000.0
    current_b, peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "iterations": iterations,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
        "retained_kb": round(current_b / 1024.0, 1),
    }


def bench_tray_presence_probe(iterations: int = 80) -> dict[str, Any]:
    from dodaios.ui import desktop_background as db

    real_thread = threading.Thread
    spawn_count = 0

    def _counting_thread(*args: Any, **kwargs: Any) -> threading.Thread:
        nonlocal spawn_count
        spawn_count += 1
        return real_thread(*args, **kwargs)

    class _FakeIcon:
        _hwnd = 12345

    icon = _FakeIcon()
    probe = db.TrayPresenceProbe(query=lambda _icon: True)
    db.threading.Thread = _counting_thread  # type: ignore[assignment,misc]
    try:
        tracemalloc.start()
        t0_wall = time.perf_counter()
        t0_cpu = time.process_time()
        latencies_us: list[float] = []
        for _ in range(iterations):
            s = time.perf_counter()
            ok = probe.check(icon, timeout=0.25)
            latencies_us.append((time.perf_counter() - s) * 1_000_000.0)
            if not ok:
                raise RuntimeError("TrayPresenceProbe returned False in benchmark")
        cpu_ms = (time.process_time() - t0_cpu) * 1000.0
        wall_ms = (time.perf_counter() - t0_wall) * 1000.0
        _, peak_b = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    finally:
        probe.stop()
        db.threading.Thread = real_thread  # type: ignore[misc]

    return {
        "iterations": iterations,
        "threads_spawned": spawn_count,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "p50_us": round(statistics.median(latencies_us), 1),
        "p95_us": round(_percentile(latencies_us, 95), 1),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
    }


async def bench_ws_fanout(num_clients: int = 4, num_events: int = 800) -> dict[str, Any]:
    from dodaios.channels import ws_schema
    from dodaios.core.bus import EventBus
    from dodaios.core.events import TerminalOutput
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

    bus = EventBus()
    server = _Harness(bus)

    json_calls = 0
    text_calls = 0
    env_calls = 0
    orig_env = ws_schema.event_to_ws_envelope

    def _counted_env(event: Any) -> dict[str, Any]:
        nonlocal env_calls
        env_calls += 1
        return orig_env(event)

    class _FakeWS:
        def __init__(self) -> None:
            self._q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def accept(self) -> None:
            return None

        async def send_json(self, data: Any) -> None:
            nonlocal json_calls
            json_calls += 1
            json.dumps(data)

        async def send_text(self, text: str) -> None:
            nonlocal text_calls
            text_calls += 1
            _ = len(text)

        async def receive_json(self) -> Any:
            return await self._q.get()

        async def close(self) -> None:
            return None

    # Patch event_to_ws_envelope in websocket module too if imported directly.
    from dodaios.ui.web.server_parts import websocket as ws_mod

    orig_ws_env = ws_mod.event_to_ws_envelope
    ws_schema.event_to_ws_envelope = _counted_env
    ws_mod.event_to_ws_envelope = _counted_env

    ws_tasks: list[asyncio.Task[None]] = []
    try:
        for _ in range(num_clients):
            fake = _FakeWS()
            ws_tasks.append(asyncio.create_task(server._handle_ws(fake)))  # type: ignore[arg-type]
        await asyncio.sleep(0.05)

        # Reset counters after welcome frames
        json_calls = 0
        text_calls = 0
        env_calls = 0

        events = [
            TerminalOutput(
                terminal_id=f"term-{i % 4}",
                data=f"line {i}: compiling module dodaios/core/example_{i}.py ... ok\r\n",
                source_layer="ui.web.terminal",
            )
            for i in range(num_events)
        ]

        tracemalloc.start()
        t0_wall = time.perf_counter()
        t0_cpu = time.process_time()
        latencies_us: list[float] = []
        for ev in events:
            s = time.perf_counter()
            await bus.publish(ev)
            latencies_us.append((time.perf_counter() - s) * 1_000_000.0)
        cpu_ms = (time.process_time() - t0_cpu) * 1000.0
        wall_ms = (time.perf_counter() - t0_wall) * 1000.0
        _, peak_b = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    finally:
        for t in ws_tasks:
            t.cancel()
        await asyncio.gather(*ws_tasks, return_exceptions=True)
        ws_schema.event_to_ws_envelope = orig_env
        ws_mod.event_to_ws_envelope = orig_ws_env

    return {
        "clients": num_clients,
        "events": num_events,
        "envelope_builds": env_calls,
        "send_json_calls": json_calls,
        "send_text_calls": text_calls,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "p50_us": round(statistics.median(latencies_us), 1),
        "p95_us": round(_percentile(latencies_us, 95), 1),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
    }


async def bench_session_recorder_idle(num_events: int = 1000) -> dict[str, Any]:
    import tempfile

    from dodaios.core.events import TerminalOutput
    from dodaios.sessions.recorder import SessionRecorder
    from dodaios.sessions.store import SessionStore

    to_thread_calls = 0
    orig_to_thread = asyncio.to_thread

    async def _counted_to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
        nonlocal to_thread_calls
        to_thread_calls += 1
        return await orig_to_thread(func, *args, **kwargs)

    with tempfile.TemporaryDirectory() as tmp:
        store = SessionStore(Path(tmp) / "sessions.db")
        recorder = SessionRecorder(store)
        events = [
            TerminalOutput(
                terminal_id="term-1",
                data=f"chunk {i}\n",
                source_layer="ui.web.terminal",
            )
            for i in range(num_events)
        ]

        asyncio.to_thread = _counted_to_thread
        try:
            tracemalloc.start()
            t0_wall = time.perf_counter()
            t0_cpu = time.process_time()
            latencies_us: list[float] = []
            for ev in events:
                s = time.perf_counter()
                await recorder._on_event(ev)
                latencies_us.append((time.perf_counter() - s) * 1_000_000.0)
            cpu_ms = (time.process_time() - t0_cpu) * 1000.0
            wall_ms = (time.perf_counter() - t0_wall) * 1000.0
            _, peak_b = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        finally:
            asyncio.to_thread = orig_to_thread
            store.close()

    return {
        "events": num_events,
        "to_thread_hops": to_thread_calls,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "p50_us": round(statistics.median(latencies_us), 1),
        "p95_us": round(_percentile(latencies_us, 95), 1),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
    }


def bench_flight_recorder_serialize(num_events: int = 1000) -> dict[str, Any]:
    import tempfile

    from dodaios.core.events import ActionProposed
    from dodaios.telemetry.recorder import FlightRecorder

    with tempfile.TemporaryDirectory() as tmp:
        rec = FlightRecorder(Path(tmp))
        events = [
            ActionProposed(
                tool_name="run_shell",
                args={"command": f"git status --short && echo {i}", "cwd": "C:/repo"},
                source_layer="brain.tools",
            )
            for i in range(num_events)
        ]
        tracemalloc.start()
        t0_wall = time.perf_counter()
        t0_cpu = time.process_time()
        for ev in events:
            rec._serialize_event(ev)
        cpu_ms = (time.process_time() - t0_cpu) * 1000.0
        wall_ms = (time.perf_counter() - t0_wall) * 1000.0
        _, peak_b = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    return {
        "events": num_events,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
    }


async def bench_society_idle_delivery(duration_s: float = 2.2) -> dict[str, Any]:
    from dodaios.society.runtime import SocietyRuntime

    polls = 0
    delivered = asyncio.Event()
    has_pending = False

    class _FakeScheduler:
        def __init__(self) -> None:
            self._delivery_event = asyncio.Event()

        async def drain_deliveries(self) -> int:
            nonlocal polls, has_pending
            polls += 1
            if has_pending:
                has_pending = False
                delivered.set()
                return 1
            return 0

        def notify_delivery(self) -> None:
            self._delivery_event.set()

    rt = object.__new__(SocietyRuntime)
    rt.scheduler = _FakeScheduler()  # type: ignore[assignment]
    task = asyncio.create_task(rt._deliver_pending())
    try:
        await asyncio.sleep(duration_s)
        idle_polls = polls
        # Measure enqueue -> delivery wakeup latency.
        has_pending = True
        t0 = time.perf_counter()
        notify = getattr(rt, "notify_delivery_pending", None)
        if callable(notify):
            notify()
        await asyncio.wait_for(delivered.wait(), timeout=2.0)
        delivery_latency_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    return {
        "idle_window_s": duration_s,
        "idle_polls": idle_polls,
        "enqueue_delivery_latency_ms": round(delivery_latency_ms, 2),
    }


async def bench_rolling_whisper_silence(polls: int = 80) -> dict[str, Any]:
    import re

    from dodaios.core.protocols import AudioChunk
    from dodaios.speech.rolling_whisper_wake import RollingWhisperWake

    class _NoopSTT:
        is_warm = True

        def transcribe_pcm(self, *args: Any, **kwargs: Any) -> str:
            raise AssertionError("Silence should never reach STT")

    det = RollingWhisperWake(
        stt=_NoopSTT(),  # type: ignore[arg-type]
        pattern=re.compile(r"hey\s+jarvis", re.IGNORECASE),
        poll_interval_s=0.005,
        window_s=1.8,
        min_rms=0.003,
        min_peak=0.008,
    )

    silent_pcm = np.zeros(512, dtype=np.int16).tobytes()

    async def _stream() -> Any:
        # Feed 60 chunks immediately to fill the 1.8s rolling window, then feed
        # new quiet chunks so every poll sees a fresh revision.
        for i in range(60):
            yield AudioChunk(pcm=silent_pcm, sample_rate=16000, timestamp_ns=i)
        for i in range(60, 60 + polls * 2 + 20):
            yield AudioChunk(pcm=silent_pcm, sample_rate=16000, timestamp_ns=i)
            await asyncio.sleep(0.005)

    tracemalloc.start()
    t0_wall = time.perf_counter()
    t0_cpu = time.process_time()

    async def _run() -> None:
        async for _ in det.detect(_stream()):
            break

    task = asyncio.create_task(_run())
    try:
        deadline = time.perf_counter() + 5.0
        for _ in range(1000):
            if det._stat_windows_polled >= polls or time.perf_counter() >= deadline:
                break
            await asyncio.sleep(0.005)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    cpu_ms = (time.process_time() - t0_cpu) * 1000.0
    wall_ms = (time.perf_counter() - t0_wall) * 1000.0
    _, peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "windows_polled": det._stat_windows_polled,
        "gated_rms": det._stat_gated_rms,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
    }


def bench_realtime_hotpaths(audio_frames: int = 5000) -> dict[str, Any]:
    from dodaios.realtime import session as rt_session

    # 20 ms of 16 kHz int16 audio = 640 bytes
    rng = np.random.default_rng(42)
    pcm = rng.integers(-4000, 4000, size=320, dtype=np.int16).tobytes()

    tracemalloc.start()
    t0_wall = time.perf_counter()
    t0_cpu = time.process_time()
    peak_sum = 0
    for _ in range(audio_frames):
        peak_sum += rt_session._pcm16_peak(pcm)
    cpu_ms = (time.process_time() - t0_cpu) * 1000.0
    wall_ms = (time.perf_counter() - t0_wall) * 1000.0
    _, peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "audio_frames": audio_frames,
        "checksum": peak_sum,
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "peak_alloc_kb": round(peak_b / 1024.0, 1),
    }


def bench_windows_pipe_idle(duration_s: float = 0.5) -> dict[str, Any]:
    """Measure idle poll wakeup rate of _windows_pipe_reader on a quiet pipe."""
    import os

    from dodaios.voice_engine import worker

    if sys.platform != "win32":
        return {"skipped": True}

    r_fd, w_fd = os.pipe()
    peeks = 0
    real_sleep = worker.time.sleep

    def _counting_sleep(sec: float) -> None:
        nonlocal peeks
        peeks += 1
        real_sleep(sec)

    worker.time.sleep = _counting_sleep  # type: ignore[assignment]
    try:
        with os.fdopen(r_fd, "rb", buffering=0) as r_file:
            reader = worker._windows_pipe_reader(r_file)
            if reader is None:
                return {"skipped": True, "reason": "not a pipe"}
            result: list[bytes] = []
            t_write = 0.0
            t_read = 0.0

            def _run_read() -> None:
                nonlocal t_read
                data = reader()
                t_read = time.perf_counter()
                result.append(data)

            th = threading.Thread(target=_run_read, daemon=True)
            th.start()
            real_sleep(duration_s)
            idle_wakeups = peeks
            t_write = time.perf_counter()
            os.write(w_fd, b"ping")
            th.join(timeout=2.0)
            os.close(w_fd)
            wake_latency_ms = (t_read - t_write) * 1000.0 if t_read >= t_write else 0.0
    finally:
        worker.time.sleep = real_sleep

    return {
        "idle_window_s": duration_s,
        "idle_wakeups": idle_wakeups,
        "wakeups_per_sec": round(idle_wakeups / duration_s, 1),
        "first_byte_latency_ms": round(wake_latency_ms, 2),
    }


async def run_all() -> dict[str, Any]:
    return {
        "tray_icon_transitions": bench_tray_icons(),
        "tray_presence_probe": bench_tray_presence_probe(),
        "ws_envelope_and_fanout": await bench_ws_fanout(),
        "session_recorder_idle_bus": await bench_session_recorder_idle(),
        "flight_recorder_serialize": bench_flight_recorder_serialize(),
        "society_idle_delivery": await bench_society_idle_delivery(),
        "rolling_whisper_silence_gate": await bench_rolling_whisper_silence(),
        "realtime_audio_hotpath": bench_realtime_hotpaths(),
        "windows_pipe_reader_idle": bench_windows_pipe_idle(),
    }


def _print_comparison(baseline: dict[str, Any], current: dict[str, Any]) -> None:
    print("\n=== BEFORE vs AFTER COMPARISON ===")
    for section, cur_vals in current.items():
        base_vals = baseline.get(section, {})
        print(f"\n[{section}]")
        for key, cur_v in cur_vals.items():
            if not isinstance(cur_v, (int, float)) or isinstance(cur_v, bool):
                continue
            base_v = base_vals.get(key)
            if isinstance(base_v, (int, float)) and not isinstance(base_v, bool) and base_v != 0:
                delta_pct = ((cur_v - base_v) / base_v) * 100.0
                print(f"  {key:30s}: {base_v:>10} -> {cur_v:>10}  ({delta_pct:+.1f}%)")
            else:
                print(f"  {key:30s}: {base_v!s:>10} -> {cur_v:>10}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Dodaios desktop resource benchmark")
    parser.add_argument("--json", type=Path, default=None, help="Write JSON results to file")
    parser.add_argument("--compare", type=Path, default=None, help="Compare against baseline JSON")
    args = parser.parse_args()

    results = asyncio.run(run_all())
    print(json.dumps(results, indent=2))
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    if args.compare is not None and args.compare.is_file():
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        _print_comparison(baseline, results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
