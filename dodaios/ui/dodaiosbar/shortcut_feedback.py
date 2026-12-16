"""Transient feedback for native voice shortcuts while the backend catches up."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from dodaios.ui.dodaiosbar.modes import ACTIVE_VOICE_MODES

log = logging.getLogger(__name__)

# A refused or lost edge must never leave a non-persistent window on screen.
_HINT_S = 1.5


@dataclass(frozen=True, slots=True)
class ShortcutHint:
    edge: str
    observed: float
    look: str
    last_frame: float = 0.0

    def expired(self) -> bool:
        age = time.monotonic() - (self.last_frame or self.observed)
        return not 0 <= age < (10.0 if self.look == "think" and self.edge != "hangup" else _HINT_S)

    def report(self) -> None:
        log.info(
            "Voice shortcut %s reached the native bar in %.1f ms",
            self.edge,
            1000 * (time.monotonic() - self.observed),
        )


def hint(mode: str, edge: str, observed: float) -> ShortcutHint | None:
    """Never imply an open microphone or change the real mode and click targets."""
    if mode == "idle" and edge in {"call", "dictate_press", "dictate", "dictate_toggle"}:
        look = "connect"
    elif mode == "dictate" and edge in {"dictate_release", "dictate", "dictate_toggle"}:
        look = "think"
    elif mode in ACTIVE_VOICE_MODES and edge == "hangup":
        look = "think"
    else:
        # Includes speculative modifier-only presses, taps and cancellations.
        return None
    pending = ShortcutHint(edge, observed, look)
    return None if pending.expired() else pending


def notify(
    surface: Any,
    edge: str,
    observed: float,
    enqueue: Callable[[Callable[[], None]], None],
    show: Callable[[], None],
) -> None:
    """The input thread only posts work. Visibility is owned by the UI thread."""
    if surface._startup_gated or getattr(surface, "_chat_expanded", False):
        return
    pulse = hint(surface._mode, edge, observed)
    pending = surface._shortcut
    if (
        edge in {"dictate_release", "dictate", "dictate_toggle"}
        and surface._mode == "idle"
        and pending is not None
        and pending.edge in {"dictate_press", "dictate", "dictate_toggle"}
        and pending.look != "think"
        and not pending.expired()
    ):
        # Both edges can precede the backend's first reply.
        pulse = hint("dictate", edge, observed)
    if pulse is None:
        return
    surface._shortcut = pulse

    def reveal() -> None:
        pulse.report()
        # A first level can reach the host before the Tk reveal runs.
        current = surface._shortcut
        if current and current.observed == pulse.observed and current.edge == pulse.edge:
            if not current.expired() and not getattr(surface, "_chat_expanded", False):
                show()

    enqueue(reveal)


def level(surface: Any, observed: float, value: float) -> None:
    """Only a measured frame of this press can replace a pending connect hint."""
    pending = getattr(surface, "_shortcut", None)
    if pending is None:
        if surface._mode == "dictate":
            surface.set_level(value)
        return
    if pending.observed != observed or pending.look == "think" or pending.expired():
        return
    surface.set_level(value)
    surface._shortcut = ShortcutHint(pending.edge, observed, "speak", time.monotonic())


def resolve_show(surface: Any, mode: str) -> str | None:
    """Reconcile a queued mode with a newer gesture already visible on the bar."""
    pulse = surface._shortcut
    if pulse is None or not pulse.edge.startswith("dictate") or pulse.expired():
        return mode
    # A previous result's dwell timer can fire before this press reaches the
    # owner loop. Repeating idle would erase the hint or hide a temporary bar.
    if mode == "idle" and surface._mode == "idle":
        return None
    if mode == "dictate" and pulse.look == "think":
        return "dictate_transcribing"
    return mode


def frame(surface: Any, look: str, hide: Callable[[], None]) -> tuple[str, str]:
    """A hint has no control or capture authority. A real mode update supersedes it."""
    pulse = surface._shortcut
    mode = surface._mode
    if mode == "dictate_transcribing":
        # The host can receive Stop between visual_mode() and this frame.
        return "think", mode
    if pulse is None:
        return look, mode
    if pulse.expired():
        surface._shortcut = None
        if not surface._persistent and mode == "idle":
            hide()
        return look, mode
    # Open the small resting pill for its animation. Hover retains the real controls.
    return pulse.look, "connect" if not surface._hovered and mode == "idle" else mode
