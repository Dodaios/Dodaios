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

    def expired(self) -> bool:
        return not 0 <= time.monotonic() - self.observed < _HINT_S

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
        edge == "dictate_release"
        and surface._mode == "idle"
        and pending is not None
        and pending.edge == "dictate_press"
        and not pending.expired()
    ):
        # Both edges can precede the backend's first reply.
        pulse = hint("dictate", edge, observed)
    if pulse is None:
        return
    surface._shortcut = pulse

    def reveal() -> None:
        pulse.report()
        if surface._shortcut is pulse and not getattr(surface, "_chat_expanded", False):
            if not pulse.expired():
                show()

    enqueue(reveal)


def frame(surface: Any, look: str, hide: Callable[[], None]) -> tuple[str, str]:
    """A hint has no control or capture authority. A real mode update supersedes it."""
    pulse = surface._shortcut
    mode = surface._mode
    if pulse is None:
        return look, mode
    if pulse.expired():
        surface._shortcut = None
        if not surface._persistent and mode == "idle":
            hide()
        return look, mode
    # Open the small resting pill for its animation. Hover retains the real controls.
    return pulse.look, "connect" if not surface._hovered and mode == "idle" else mode
