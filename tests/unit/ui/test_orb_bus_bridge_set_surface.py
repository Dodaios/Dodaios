"""OrbBusBridge.set_surface repoints the bridge at a new overlay surface
(live style swap), and _on_mic_level routes live mic loudness to the active
surface only while LISTENING."""
from __future__ import annotations

from ui.orb.bus_bridge import OrbBusBridge


class FakeBus:
    def subscribe(self, *a, **k):
        return None

    async def publish(self, *a, **k):
        return None


class FakeSurface:
    def __init__(self):
        self.level = None
        self.mute_cb = None
        self.fb_cb = None

    def set_level(self, lv):
        self.level = lv

    def set_on_mute_toggle(self, cb):
        self.mute_cb = cb

    def set_feedback_publisher(self, cb):
        self.fb_cb = cb


def test_set_surface_repoints_and_injects_callbacks():
    old, new = FakeSurface(), FakeSurface()
    bridge = OrbBusBridge(bus=FakeBus(), orb=old)
    bridge.set_surface(new)
    assert bridge._orb is new
    assert new.mute_cb is not None  # mute-gesture publisher injected
    assert new.fb_cb is not None    # visible-feedback publisher injected


def test_mic_level_routes_to_surface_only_during_listening():
    surface = FakeSurface()
    bridge = OrbBusBridge(bus=FakeBus(), orb=surface)

    bridge._last_state = "IDLE"
    bridge._on_mic_level(0.7)
    assert surface.level is None  # not listening → ignored

    bridge._last_state = "LISTENING"
    bridge._on_mic_level(0.7)
    assert surface.level == 0.7  # listening → forwarded to the bars

    bridge._last_state = "SPEAKING"
    bridge._on_mic_level(0.3)
    assert surface.level == 0.7  # speaking uses the TTS level, not the mic


def test_tts_owns_the_bars_and_suppresses_the_silent_mic():
    import time

    surface = FakeSurface()
    bridge = OrbBusBridge(bus=FakeBus(), orb=surface)
    bridge._last_state = "LISTENING"

    # TTS just published an output level → it is making sound → mic suppressed
    # (the state label is LISTENING because continue-listening flips it while
    # the audio is still playing — exactly the bug this guards against).
    bridge._note_tts_level(0.6)
    bridge._on_mic_level(0.0)
    assert surface.level == 0.6  # silent mic must NOT clobber Jarvis's voice

    # Once TTS has been quiet for a while, the mic drives the bars again.
    bridge._last_tts_level_t = time.monotonic() - 1.0
    bridge._on_mic_level(0.3)
    assert surface.level == 0.3


def test_mic_level_follows_surface_after_swap():
    old, new = FakeSurface(), FakeSurface()
    bridge = OrbBusBridge(bus=FakeBus(), orb=old)
    bridge._last_state = "LISTENING"
    bridge.set_surface(new)
    bridge._on_mic_level(0.5)
    assert new.level == 0.5  # the new surface now receives the mic level
    assert old.level is None


def test_mic_level_routes_during_thinking_and_completion_wait():
    """User speech during THINKING or WAITING_FOR_COMPLETION reaches the bar."""
    surface = FakeSurface()
    bridge = OrbBusBridge(bus=FakeBus(), orb=surface)

    bridge._last_state = "THINKING"
    bridge._on_mic_level(0.42)
    assert surface.level == 0.42

    bridge._last_state = "WAITING_FOR_COMPLETION"
    bridge._on_mic_level(0.58)
    assert surface.level == 0.58


def test_user_speech_during_thinking_overrides_sweep_then_returns_to_thinking():
    """While Dodaios thinks, user speech takes priority, then falls back to thinking."""
    from dodaios.ui.dodaiosbar import overlay, renderer

    class _ClockSurface(FakeSurface):
        def __init__(self) -> None:
            super().__init__()
            self.now = 10.0
            self.last_audible_t = 0.0

        def set_level(self, level: float) -> None:
            super().set_level(level)
            if level >= overlay.AUDIBLE_LEVEL:
                self.last_audible_t = self.now

    surface = _ClockSurface()
    bridge = OrbBusBridge(bus=FakeBus(), orb=surface)
    bridge._last_state = "THINKING"

    # 1. Dodaios is thinking, user is silent → thinking sweep.
    bridge._on_mic_level(0.0)
    assert (
        renderer.visual_mode(
            "think",
            surface.now - surface.last_audible_t,
            hold_s=overlay.AUDIBLE_HOLD_S,
            playback_active=False,
        )
        == "think"
    )

    # 2. User talks while Dodaios is thinking → speaking bars take priority.
    surface.now = 12.0
    bridge._on_mic_level(0.45)
    assert surface.level == 0.45
    assert (
        renderer.visual_mode(
            "think",
            surface.now - surface.last_audible_t,
            hold_s=overlay.AUDIBLE_HOLD_S,
            playback_active=False,
        )
        == "speak"
    )

    # 3. User stops talking while Dodaios is still thinking → returns to thinking sweep.
    surface.now = 12.0 + overlay.AUDIBLE_HOLD_S + 0.05
    bridge._on_mic_level(0.0)
    assert (
        renderer.visual_mode(
            "think",
            surface.now - surface.last_audible_t,
            hold_s=overlay.AUDIBLE_HOLD_S,
            playback_active=False,
        )
        == "think"
    )

    # 4. Dodaios starts speaking → TTS owns the bars and suppresses mic updates.
    bridge._last_state = "SPEAKING"
    surface.now = 14.0
    bridge._note_tts_level(0.7)
    bridge._on_mic_level(0.2)
    assert surface.level == 0.7
    assert (
        renderer.visual_mode(
            "speak",
            surface.now - surface.last_audible_t,
            hold_s=overlay.AUDIBLE_HOLD_S,
            playback_active=True,
        )
        == "speak"
    )
