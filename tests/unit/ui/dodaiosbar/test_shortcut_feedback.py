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
        assert await asyncio.wait_for(anext(trigger.events()), timeout=1) == edge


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
