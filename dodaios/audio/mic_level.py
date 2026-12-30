"""Process-local microphone-loudness channel for overlay equalizers.

The VAD frame loop (which already reads every captured frame for STT) feeds the
raw per-frame RMS via :func:`feed`; a stateful normalizer — adaptive noise
floor + logarithmic dB mapping + attack/release smoothing — turns it into a
reactive 0..1 level. Subscribers (the orb / jarvis-bar, via ``OrbBusBridge``)
render it as live bars that move with your voice.

Why this and not a second mic stream: the old path opened a SECOND
``sd.InputStream`` (on the default device) while the STT pipeline already had
the real mic open — fragile on Windows MME and never actually wired into the
LISTENING transition. Tapping the audio that is ALREADY flowing is what
commercial dictation overlays do, and it's a single stream, no device conflict.

Deliberately NOT the EventBus (same rationale as ``level_tap``): ~30 Hz level
samples would spam the flight-recorder. Zero-cost when nobody subscribes — the
caller gates on :func:`has_subscribers`.
"""

from __future__ import annotations

import logging
import math
import threading
from collections import deque
from collections.abc import Callable

_log = logging.getLogger("dodaios.audio.mic_level")
_lock = threading.Lock()
_subscribers: list[Callable[[float], None]] = []
_watchers: set[str] = set()
# Four seconds of display heights, never PCM. A busy renderer or socket
# can recover the intervening syllables on its next successful update.
_dictation_levels: deque[int] = deque(maxlen=125)


def publish_dictation(level: float) -> None:
    with _lock:
        _dictation_levels.append(round(level * 255))
    publish(level)


def dictation_active() -> bool:
    return bool(_dictation_levels)


def dictation_levels() -> list[int]:
    with _lock:
        return list(_dictation_levels)


def end_dictation() -> None:
    with _lock:
        _dictation_levels.clear()
    publish(0.0)

# The adaptive floor prevents room noise from animating the meter. The visual
# range below spans roughly -72 dBFS to -12 dBFS after gating. A logarithmic
# range is wide enough for a quiet laptop mic (speech around 0.002-0.006 RMS)
# and a high-gain headset without making either device load-bearing. Unlike an
# adaptive peak, it preserves the difference between quiet and loud speech.
_MIN_NOISE_FLOOR = 0.0004
_METER_FLOOR_RMS = 0.00025
_METER_CEILING_RMS = 0.25
_METER_LOG_SPAN = math.log(_METER_CEILING_RMS / _METER_FLOOR_RMS)
_METER_CURVE = 1.15
# Display squelch: mapped levels below this render as dead zero. Kept low enough
# that soft speech and opening syllables deflect immediately on frame 0 while
# quiet room murmur stays flat.
_DISPLAY_SQUELCH = 0.08
# Once the input is squelched, snap the decaying envelope straight to zero below
# this remainder instead of letting an invisible tail keep the bars animating.
_RELEASE_SNAP = 0.03


class LevelNormalizer:
    """Map RMS to a stable, volume-faithful 0..1 display level.

    Quiet frames adapt the noise gate to the current device and room. Samples
    above that gate are mapped over a fixed logarithmic range, so a transient
    cannot poison a peak reference and a soft sound cannot redefine itself as
    full scale. Attack/release smoothing keeps the bars lively without flicker.
    """

    def __init__(self, *, initial_floor: float = 0.001) -> None:
        # Start low enough that normal/quiet-mic speech (~0.004-0.010 RMS) is
        # visible from the very first frame without waiting 1-2 s of silence
        # for the floor to decay, while still keeping room murmur (<0.003) dark.
        self._initial_floor = initial_floor
        self._noise_floor = initial_floor
        self._smoothed = 0.0

    def push(self, rms: float) -> float:
        value = float(rms)
        if not math.isfinite(value) or value <= 0.0:
            value = 0.0
        else:
            value = min(1.0, value)

        if value < self._noise_floor * 1.5:
            self._noise_floor = 0.95 * self._noise_floor + 0.05 * value
        self._noise_floor = max(self._noise_floor, _MIN_NOISE_FLOOR)

        speech_threshold = self._noise_floor * 3.0
        gated = max(0.0, value - speech_threshold)
        if gated <= _METER_FLOOR_RMS:
            raw = 0.0
        elif gated >= _METER_CEILING_RMS:
            raw = 1.0
        else:
            position = math.log(gated / _METER_FLOOR_RMS) / _METER_LOG_SPAN
            raw = position**_METER_CURVE
        if raw < _DISPLAY_SQUELCH:
            raw = 0.0

        # The bars must move IN SYNC with the voice: near-instant attack, a
        # fast release that bridges syllable gaps, and a hard snap to zero so
        # silence reads as silence immediately instead of a ~300 ms wiggle-out.
        if raw > self._smoothed:
            self._smoothed = 0.10 * self._smoothed + 0.90 * raw
        else:
            self._smoothed = 0.40 * self._smoothed + 0.60 * raw
            if raw == 0.0 and self._smoothed < _RELEASE_SNAP:
                self._smoothed = 0.0
        return self._smoothed

    def clear(self) -> None:
        """Zero the display envelope, keeping the adapted noise floor."""
        self._smoothed = 0.0

    def reset(self) -> None:
        self._noise_floor = self._initial_floor
        self._smoothed = 0.0


_norm = LevelNormalizer()
_external_owner: str | None = None


def claim_external(owner: str) -> None:
    """A browser session owns the meter while its measurements are fresh."""
    global _external_owner
    with _lock:
        _external_owner = owner


def release_external(owner: str) -> None:
    """An older session cannot release a newer session's meter."""
    global _external_owner
    with _lock:
        if _external_owner == owner:
            _external_owner = None


def subscribe(sink: Callable[[float], None]) -> Callable[[], None]:
    """Register a level sink. Returns an unsubscribe callable."""
    with _lock:
        _subscribers.append(sink)

    def _unsub() -> None:
        with _lock:
            try:
                _subscribers.remove(sink)
            except ValueError:
                pass

    return _unsub


def watch(owner: str) -> None:
    """Show the level while Dodaios itself only waits for its wake word.

    A voice call with a coding agent runs in the agent's own terminal, which
    seldom says how loud the person speaks. ``owner`` is the call; end it with
    :func:`unwatch`. Opens no microphone.
    """
    _watchers.add(owner)


def unwatch(owner: str) -> None:
    _watchers.discard(owner)


def watched() -> bool:
    return bool(_watchers)


def has_subscribers() -> bool:
    with _lock:
        return bool(_subscribers)


def feed_as(rms: float, owner: str) -> None:
    """Like :func:`feed`, for the source that claimed the meter (``claim_external``)."""
    publish(_norm.push(float(rms)), owner=owner)


def feed(rms: float) -> None:
    """Normalize a raw per-frame RMS (float, [0,1] scale) and publish the 0..1
    level to all sinks. Swallows sink errors so a bad UI handler never breaks
    audio capture."""
    publish(_norm.push(float(rms)))


def publish(level: float, *, owner: str | None = None) -> None:
    """Publish an already normalized level from a browser-owned microphone."""
    level = max(0.0, min(1.0, float(level)))
    with _lock:
        if _external_owner != owner:
            return
        sinks = tuple(_subscribers)
    for sink in sinks:
        try:
            sink(level)
        except Exception:  # noqa: BLE001 — a bad sink must never break capture
            _log.debug("mic_level sink failed", exc_info=True)


def clear() -> None:
    """Drop the current level envelope, keeping the adapted noise floor.

    Called when the listening bar is revealed (wake candidate / wake word /
    session start): the wake word itself was loud, and its decaying envelope
    would otherwise render as a phantom swing the moment the bar appears —
    the user never sees the wake word, only their command."""
    _norm.clear()


def reset() -> None:
    """Reset the adaptive normalizer (e.g. at the start of a fresh session)."""
    _norm.reset()


def reset_for_tests() -> None:
    """Test helper: drop all subscribers and reset the normalizer."""
    global _external_owner
    with _lock:
        _subscribers.clear()
        _dictation_levels.clear()
        _external_owner = None
    _norm.reset()
