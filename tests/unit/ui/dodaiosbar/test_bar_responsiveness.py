"""Input should remain responsive even when the desktop or a pipe stalls."""

from __future__ import annotations

import json
import queue
import threading
from types import SimpleNamespace

import pytest

from dodaios.ui import desktop_app
from dodaios.ui.dodaiosbar import host, pacing
from dodaios.ui.dodaiosbar.bar_writer import BarWriter
from dodaios.ui.dodaiosbar.overlay import JarvisBarOverlay
from dodaios.ui.dodaiosbar.subprocess_overlay import SubprocessBarOverlay


class _Timers:
    def __init__(self):
        self.items = {}
        self.counter = 0

    def after(self, delay, fn):
        self.counter += 1
        self.items[self.counter] = (delay, fn)
        return self.counter

    def after_cancel(self, handle):
        del self.items[handle]


def _bar():
    bar = JarvisBarOverlay()
    bar._root = _Timers()
    bar._running = True
    bar._tk_thread_id = threading.get_ident()
    bar._is_settled_idle = True
    bar._frame_timer = bar._root.after(pacing.IDLE_FRAME_MS, bar._schedule_frame)
    return bar


def test_pointer_edges_replace_the_idle_timer_without_multiplying_frame_loops():
    bar = _bar()
    for _ in range(25):
        bar._on_enter()
        bar._on_leave()
    bar._on_enter()
    assert bar._hovered
    assert list(bar._root.items.values()) == [(1, bar._schedule_frame)]
    assert bar._root.counter == 2


def test_muting_from_another_thread_wakes_the_idle_frame_on_the_next_ui_poll():
    bar = _bar()
    thread = threading.Thread(target=bar.set_muted, args=(True,))
    thread.start()
    thread.join(2)
    assert list(bar._root.items.values()) == [(pacing.IDLE_FRAME_MS, bar._schedule_frame)]
    bar._schedule_ui_queue()
    assert (1, bar._schedule_frame) in bar._root.items.values()
    assert len(bar._root.items) == 2


def test_state_burst_yields_to_input_and_keeps_command_order():
    commands = queue.Queue()
    seen = []
    for n in range(100):
        commands.put(lambda n=n: seen.append(n))
    for command in pacing.batch(commands):
        command()
    assert 0 < len(seen) <= pacing.MAX_COMMANDS
    while not commands.empty():
        for command in pacing.batch(commands):
            command()
    assert seen == list(range(100))


def test_slow_command_yields_after_one_item(monkeypatch):
    commands = queue.Queue()
    now = [0.0]
    monkeypatch.setattr(pacing.time, "perf_counter", lambda: now[0])
    commands.put(lambda: now.__setitem__(0, 1.0))
    commands.put(lambda: None)
    for command in pacing.batch(commands):
        command()
    assert commands.qsize() == 1


class _SlowPipe:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.got_level = threading.Event()
        self.messages = []
        self.closed = False

    def write(self, text):
        self.entered.set()
        assert self.release.wait(5)
        message = json.loads(text)
        self.messages.append(message)
        if message["op"] == "set_level":
            self.got_level.set()

    def flush(self):
        pass

    def close(self):
        self.closed = True


def test_blocked_pipe_keeps_latest_level_and_prioritizes_controls():
    pipe = _SlowPipe()
    writer = BarWriter(pipe)
    try:
        writer.send({"op": "init"})
        assert pipe.entered.wait(2)
        for i in range(1000):
            writer.send({"op": "set_level", "level": i / 1000})
        writer.send({"op": "set_muted", "muted": True})
        writer.send({"op": "show", "mode": "listen"})
        writer.send({"op": "show", "mode": "listen"})
        writer.send({"op": "hide"})
        pipe.release.set()
        assert not pipe.got_level.wait(0.05)
        writer.ready()
        assert pipe.got_level.wait(3)
    finally:
        pipe.release.set()
        writer.send({"op": "stop"})
        writer._thread.join(2)
    assert pipe.closed
    assert [m["op"] for m in pipe.messages] == [
        "init",
        "set_muted",
        "show",
        "hide",
        "set_level",
        "stop",
    ]
    assert pipe.messages[-2]["level"] == 0.999


def test_position_saves_are_serial_and_newest_drop_wins(monkeypatch):
    saved = []
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def save(path, x, y, *, rel):
        saved.append((x, y, rel))
        entered.set()
        assert release.wait(5)
        if x == 3:
            finished.set()

    monkeypatch.setattr("dodaios.ui.dodaiosbar.interaction.save_jarvisbar_position", save)
    try:
        pacing.save_position(1, 0, (0.1, 0.0))
        assert entered.wait(2)
        pacing.save_position(2, 0, (0.2, 0.0))
        pacing.save_position(3, 0, (0.3, 0.0))
    finally:
        release.set()
    assert finished.wait(2)
    assert saved == [(1, 0, (0.1, 0.0)), (3, 0, (0.3, 0.0))]


def test_host_forwards_position_to_the_parent(monkeypatch):
    sent = []
    bar = JarvisBarOverlay()
    monkeypatch.setattr(host, "emit", lambda event, **data: sent.append({"event": event, **data}))
    monkeypatch.setattr(host, "_wire_drop_forwarding", lambda: None)
    host._wire_surface_events(bar)
    bar._save_position(-500, 300, (0.3, 0.7))
    saved = []
    monkeypatch.setattr(pacing, "save_position", lambda *args: saved.append(args))
    SubprocessBarOverlay()._dispatch_event(sent[0])
    assert saved == [(-500, 300, (0.3, 0.7))]


def test_hosted_reset_returns_to_the_window_thread():
    bar = _bar()
    thread = threading.Thread(target=host.dispatch, args=(bar, {"op": "reset_position"}))
    thread.start()
    thread.join(2)
    assert bar._ui_queue.get_nowait() == bar._on_reset_double_click


@pytest.mark.parametrize("spawn_ok", [True, False])
def test_windows_boot_uses_independent_bar_and_preserves_a_fallback(monkeypatch, spawn_ok):
    app = desktop_app.DesktopApp.__new__(desktop_app.DesktopApp)
    app.cfg = SimpleNamespace(ui=SimpleNamespace(bar_persistent=True, bar_accent="#e7c46e"))
    monkeypatch.setattr(desktop_app.sys, "platform", "win32")
    calls = []

    def spawn(self, timeout):
        calls.append(timeout)
        if spawn_ok:
            self._proc = object()
        return spawn_ok

    monkeypatch.setattr(SubprocessBarOverlay, "_spawn_process", spawn)
    monkeypatch.setattr(JarvisBarOverlay, "start_in_thread", lambda self: None)
    result = app._build_overlay_surface("jarvis_bar", gate_until_voice_ready=True)
    assert calls == [0]
    assert isinstance(result, SubprocessBarOverlay if spawn_ok else JarvisBarOverlay)
    assert result._startup_gated


def test_stop_can_interrupt_a_host_that_never_reaches_ready():
    pipe = _SlowPipe()
    pipe.release.set()
    writer = BarWriter(pipe)
    writer.send({"op": "init"})
    assert pipe.entered.wait(2)
    writer.send({"op": "show", "mode": "listen"})
    writer.send({"op": "stop"})
    writer._thread.join(2)
    assert pipe.closed
    assert [message["op"] for message in pipe.messages] == ["init", "stop"]


def test_host_tts_hint_expires_and_is_cleared_on_interruption(monkeypatch):
    from dodaios.audio import level_tap

    monkeypatch.setattr(level_tap, "_audible_until", 0.0)
    bar = JarvisBarOverlay()
    host.dispatch(bar, {"op": "set_level", "level": 0.45, "playing": True})
    assert level_tap.playback_active()
    assert bar._ext_level == 0.45
    host.dispatch(bar, {"op": "set_level", "level": 0, "playing": False})
    assert not level_tap.playback_active()
    assert bar._ext_level == 0
