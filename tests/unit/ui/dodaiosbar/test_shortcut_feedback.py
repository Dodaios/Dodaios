"""An input gesture gets a visual acknowledgement without waiting for asyncio."""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from types import SimpleNamespace

import pytest

from dodaios.platform import self_input
from dodaios.trigger import hotkey
from dodaios.ui.dodaiosbar import host, shortcut_feedback
from dodaios.ui.dodaiosbar.overlay import JarvisBarOverlay
from dodaios.ui.dodaiosbar.qt_overlay import QtJarvisBarOverlay
from dodaios.ui.dodaiosbar.subprocess_overlay import SubprocessBarOverlay
from tests.fakes.fake_hotkey_backend import FakeHotkeyBackend


@pytest.fixture
def backend(monkeypatch):
    keyboard = FakeHotkeyBackend()
    monkeypatch.setattr(hotkey, "make_hotkey_backend", lambda: keyboard)
    self_input.reset()
    yield keyboard
    self_input.reset()


@pytest.mark.parametrize("bar_type", [JarvisBarOverlay, QtJarvisBarOverlay])
@pytest.mark.parametrize(
    ("edge", "mode", "look"),
    [
        ("call", "idle", "connect"),
        ("dictate_press", "idle", "connect"),
        ("dictate_release", "dictate", "think"),
        ("dictate_toggle", "idle", "connect"),
        ("dictate_toggle", "dictate", "think"),
        ("hangup", "listen", "think"),
    ],
)
async def test_bar_receives_the_edge_before_a_blocked_owner_loop(
    monkeypatch, backend, bar_type, edge, mode, look
):
    bar = bar_type(persistent=False)
    bar._mode = mode
    commands = queue.Queue()
    seen = []
    tk = bar_type is JarvisBarOverlay
    monkeypatch.setattr(bar, "_enqueue_ui" if tk else "_enqueue_if_started", commands.put)
    monkeypatch.setattr(bar, "_do_show" if tk else "_do_show_ui", lambda: seen.append(bar._mode))
    trigger = hotkey.HotkeyTrigger(
        {"dictate": ["f6"], "dictate_toggle": ["f7"], "call": ["f8"], "hangup": ["f9"]},
        push_to_talk={"dictate"},
    )
    trigger.edge_feedback = bar.note_shortcut
    fire = backend.fire_press if edge == "dictate_press" else backend.fire_release
    key = {"call": "f8", "hangup": "f9", "dictate_toggle": "f7"}.get(edge, "f6")
    async with trigger:
        # The owner thread cannot drain any scheduled callback until this returns.
        poller = threading.Thread(target=fire, args=(key,))
        poller.start()
        present = commands.get(timeout=2)
        poller.join(timeout=1)
        assert not poller.is_alive()
        assert trigger._queue.empty()
        present()
        assert seen == [mode]
        assert shortcut_feedback.frame(bar, mode, lambda: None)[0] == look
        assert bar._mode == mode
        delivered = await asyncio.wait_for(anext(trigger.events()), timeout=1)
        assert delivered == edge
        if edge.startswith("dictate"):
            assert 0 < delivered.observed_ns <= time.time_ns()


@pytest.mark.parametrize("bar_type", [JarvisBarOverlay, QtJarvisBarOverlay])
def test_hint_expires_and_cannot_override_a_newer_authoritative_mode(monkeypatch, bar_type):
    bar = bar_type(persistent=False)
    clock = SimpleNamespace(monotonic=lambda: 3.0)
    monkeypatch.setattr(shortcut_feedback, "time", clock)
    bar.note_shortcut("dictate_press", 3)
    assert shortcut_feedback.frame(bar, "idle", lambda: None) == ("connect", "connect")
    bar.show("listen")
    assert shortcut_feedback.frame(bar, "speak", lambda: None) == ("speak", "listen")
    bar.show("idle")
    bar.note_shortcut("call", 3)
    clock.monotonic = lambda: 10.0
    hides = []
    assert shortcut_feedback.frame(bar, "idle", lambda: hides.append(True)) == ("idle", "idle")
    assert hides == [True]
    bar.note_shortcut("call", 3)
    assert bar._shortcut is None


async def test_ignored_input_never_previews_and_bad_feedback_never_loses_release(backend):
    seen = []
    trigger = hotkey.HotkeyTrigger({"dictate": ["f6"]}, push_to_talk={"dictate"})

    def fail(edge, _when):
        seen.append(edge)
        raise RuntimeError("The bar is unavailable")

    trigger.edge_feedback = fail
    async with trigger:
        with self_input.synthetic_input():
            backend.fire_press("f6")
            backend.fire_release("f6")
        assert await asyncio.wait_for(anext(trigger.events()), timeout=1) == "dictate_release"
        assert seen == ["dictate_release"]


def test_host_forwards_the_observed_time_without_touching_a_cold_or_hidden_bar():
    messages = []
    proxy = SubprocessBarOverlay(persistent=True, accent="#abcdef")
    proxy._writer = SimpleNamespace(send=messages.append)
    observed = time.monotonic()
    proxy.note_shortcut("call", observed)
    assert messages == []
    proxy._ready.set()
    proxy.note_shortcut("call", observed)
    assert messages == [{"op": "shortcut", "edge": "call", "observed": observed}]
    bar = JarvisBarOverlay(startup_gated=True)
    assert host.dispatch(bar, messages[0])
    assert bar._shortcut is None
    bar.release_startup_gate()
    bar.set_chat_expanded(True)
    assert host.dispatch(bar, messages[0])
    assert bar._shortcut is None
    bar.set_chat_expanded(False)
    assert host.dispatch(bar, messages[0])
    assert bar._shortcut.observed == observed


def test_unconfirmed_solo_modifier_and_orphan_release_do_not_show_a_hint():
    for edge in ("dictate_early", "dictate_abandon", "dictate_cancel", "dictate_release"):
        assert shortcut_feedback.hint("idle", edge, time.monotonic()) is None


def test_release_before_start_is_acknowledged_without_claiming_capture():
    bar = JarvisBarOverlay()
    bar.note_shortcut("dictate_press", time.monotonic())
    bar.note_shortcut("dictate_release", time.monotonic())
    assert shortcut_feedback.frame(bar, "idle", lambda: None) == ("think", "connect")
    assert bar._mode == "idle"


@pytest.mark.parametrize("bar_type", [JarvisBarOverlay, QtJarvisBarOverlay, SubprocessBarOverlay])
@pytest.mark.parametrize("persistent", [False, True])
async def test_each_finished_recording_leaves_the_next_shortcut_ready(bar_type, persistent):
    from dodaios.core.events import DictationCompleted, DictationStarted, DictationTranscribing
    from ui.orb.bus_bridge import OrbBusBridge

    kwargs = {"accent": "#abcdef"} if bar_type is SubprocessBarOverlay else {}
    surface = bar_type(persistent=persistent, **kwargs)
    messages = []
    if bar_type is SubprocessBarOverlay:
        surface._send = messages.append
    bridge = OrbBusBridge(
        bus=SimpleNamespace(), orb=surface, hide_on_idle=not persistent,
        idle_animations_enabled=False,
    )
    for _ in range(3):
        assert shortcut_feedback.hint(surface._mode, "dictate_press", time.monotonic())
        await bridge._on_dictation_started(DictationStarted(target="insert"))
        assert surface._mode == "dictate"
        await bridge._on_dictation_transcribing(DictationTranscribing())
        assert surface._mode == "dictate_transcribing"
        surface.set_chat_expanded(True)
        await bridge._on_dictation_completed(DictationCompleted(outcome="inserted", text="done"))
        assert bridge._dictation_standdown_task is None
        assert surface._mode == "idle"
        surface.set_chat_expanded(False)
        assert surface._mode == "idle"
        if bar_type is SubprocessBarOverlay:
            assert messages[-2] == {"op": "show", "mode": "idle"}
            assert surface._visible is persistent
        elif bar_type is QtJarvisBarOverlay:
            assert surface._desired_visible is persistent
    await asyncio.sleep(0)


@pytest.mark.parametrize("start,stop", [
    ("dictate_press", "dictate_release"),
    ("dictate_toggle", "dictate_toggle"),
])
def test_native_meter_outlasts_owner_stall_without_reopening_on_late_start(
    monkeypatch, start, stop,
):
    bar = JarvisBarOverlay(persistent=False)
    clock = SimpleNamespace(monotonic=lambda: 1.0)
    monkeypatch.setattr(shortcut_feedback, "time", clock)
    bar.note_shortcut(start, 1)
    host.dispatch(bar, {"op": "show", "mode": "idle"})
    assert shortcut_feedback.frame(bar, "idle", lambda: None)[0] == "connect"
    for second in range(1, 7):
        clock.monotonic = lambda t=second: t
        host.dispatch(bar, {"op": "set_level", "level": 0.8, "dictation_at": 1})
        assert shortcut_feedback.frame(bar, "idle", lambda: None)[0] == "speak"
    bar.note_shortcut(stop, 6)
    clock.monotonic = lambda: 8.0
    # The preceding paste's deferred stand-down runs as the owner loop wakes,
    # just before the queued start and stop of this recording reach the host.
    host.dispatch(bar, {"op": "show", "mode": "idle"})
    assert shortcut_feedback.frame(bar, "idle", lambda: None)[0] == "think"
    host.dispatch(bar, {"op": "show", "mode": "dictate"})
    assert bar._mode == "dictate_transcribing"
    host.dispatch(bar, {"op": "set_level", "level": 1.0, "dictation_at": 1})
    # A previous tick computed "speak" before the arriving mode cleared its hint.
    assert shortcut_feedback.frame(bar, "speak", lambda: None) == ("think", "dictate_transcribing")
    bar.show("dictate_transcribing")
    bar.show("idle")
    bar.note_shortcut(start, 8)
    host.dispatch(bar, {"op": "set_level", "level": 1.0, "dictation_at": 1})
    assert shortcut_feedback.frame(bar, "idle", lambda: None)[0] == "connect"


def test_shortcut_preempts_settled_idle_without_polling_it_faster(monkeypatch):
    surface = JarvisBarOverlay()
    surface._running = True
    wakeups = []
    scheduled = []
    cancelled = []
    surface._root = SimpleNamespace(
        after=lambda delay, fn: scheduled.append((delay, fn)) or "armed",
        after_cancel=cancelled.append,
    )
    surface._frame_timer = "idle-heartbeat"
    surface._is_settled_idle = True
    monkeypatch.setattr(surface, "_wake_tk_loop", lambda: wakeups.append(True))
    monkeypatch.setattr(surface, "_do_show", lambda: None)
    surface.note_shortcut("dictate_press", time.monotonic())
    assert wakeups == [True]
    assert not scheduled
    surface._schedule_ui_queue()
    assert cancelled == ["idle-heartbeat"]
    assert scheduled[0] == (1, surface._schedule_frame)
