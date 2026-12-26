"""Keep an explicit shortcut aligned with the already open Windows wake input."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import numpy as np

from dodaios.audio.mic_level import LevelNormalizer
from dodaios.core.protocols import AudioChunk

log = logging.getLogger(__name__)
_TOGGLES = {"dictate", "dictate_toggle"}
# Before the loop confirms the gesture keep only a bounded opening. The
# detector's normal overlap is much shorter than a busy desktop can stall.
_PENDING_S = 10.0


class ShortcutCapture:
    """One wake lease. Neither opens a microphone nor authorizes a take."""

    def __init__(
        self, feedback: Callable[[str, float], None], meter: Callable[[float, float], None],
        available: Callable[[], bool], capacity: int,
    ) -> None:
        self.feedback = feedback
        self.meter = meter
        self.available = available
        self._lock = threading.Lock()
        self._opening: deque[AudioChunk] = deque(maxlen=capacity)
        self._pressed = self._released = 0
        self._observed = 0.0
        self._claimed = False
        self._level = LevelNormalizer(initial_floor=0.00055)

    def edge(self, edge: str, observed: float) -> None:
        """The poller stamps both edges before scheduling either on the loop."""
        stamp = getattr(edge, "observed_ns", 0)
        if stamp:
            with self._lock:
                if edge in ("dictate_cancel", "dictate_abandon"):
                    self._clear()
                elif edge == "dictate_release" or (edge in _TOGGLES and self._pressed):
                    if self._pressed and not self._released:
                        self._released = stamp
                elif (edge == "dictate_press" or edge in _TOGGLES) and self.available():
                    if not self._pressed:
                        self._pressed = stamp
                        self._observed = observed
        self.feedback(edge, observed)

    def _clear(self) -> None:
        self._opening.clear()
        self._pressed = self._released = 0
        self._claimed = False
        self._level.reset()

    def reject(self, pressed: int) -> None:
        with self._lock:
            if pressed == self._pressed and not self._claimed:
                self._clear()

    def close(self) -> None:
        with self._lock:
            self._clear()

    def stopped_at(self, pressed: int) -> int:
        return self._released if self._pressed == pressed else 0

    def claim(self, pressed: int) -> tuple[AudioChunk, ...]:
        """Only the recording approved for this exact press may consume it."""
        with self._lock:
            if not pressed or pressed != self._pressed or self._claimed:
                self._clear()
                return ()
            self._claimed = True
            frames = tuple(self._opening)
            self._opening.clear()
            return frames

    def __call__(self, chunk: AudioChunk) -> None:
        """Called on the isolated microphone reader, never the asyncio loop."""
        if not self._pressed:
            return
        with self._lock:
            if not self._pressed or chunk.timestamp_ns <= self._pressed:
                return
            if not self._claimed and time.monotonic() - self._observed >= _PENDING_S:
                self._clear()
                return
            if not self._claimed and (
                not self._released or not self._opening
                or self._opening[-1].timestamp_ns < self._released
            ):
                # Include the crossing block. The ordinary drain clips both edges.
                self._opening.append(chunk)
            if self._released:
                return
            observed = self._observed
        try:
            samples = np.frombuffer(chunk.pcm, dtype="<i2").astype(np.float32)
            if samples.size:
                rms = float(np.sqrt(np.mean(np.square(samples)))) / 32768
                self.meter(observed, self._level.push(rms))
        except Exception:  # broad-except: a broken UI callback must not kill the mic reader
            log.debug("Dictation shortcut meter unavailable", exc_info=True)


@asynccontextmanager
async def observe_wake(owner: Any, mic: Any, capacity: int) -> AsyncIterator[None]:
    """Bind the poller only for an existing, granted, isolated capture."""
    trigger = getattr(owner, "_hotkey_trigger", None)
    feedback = getattr(trigger, "edge_feedback", None)
    meter = getattr(owner, "hotkey_meter", None)
    if (
        sys.platform != "win32" or trigger is None
        or not callable(feedback) or not callable(meter)
    ):
        yield
        return

    def available() -> bool:
        return (
            owner._wake_enabled and not owner._muted and not owner.dictation_active()
            and owner._utterance_stt is not None
            and owner._state.name == "IDLE" and not owner._wake_handoff_ready.is_set()
        )

    tap = ShortcutCapture(feedback, meter, available, capacity)
    mic.shortcut_frame = tap
    owner._shortcut_capture = tap
    trigger.edge_feedback = tap.edge
    try:
        yield
    finally:
        trigger.edge_feedback = feedback
        owner._shortcut_capture = None
        mic.shortcut_frame = None
        tap.close()
