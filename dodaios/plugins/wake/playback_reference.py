"""Short-lived, in-memory render reference for idle wake detection."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque

import numpy as np

log = logging.getLogger(__name__)
_RATE = 16000
_BLOCK = 640  # 40 ms
# The capture library waits for frames by polling the device about every
# millisecond, taking the interpreter lock each time. Sleeping most of a block
# first lets it find the block ready; the larger device buffer absorbs a late wake.
_PACE = 0.035
_BUFFER = _BLOCK * 5
_HISTORY = 50  # two seconds, including microphone queue and device latency


def _envelope_match(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Correlate 10 ms RMS contours even when the two sample clocks drift."""
    hop = _RATE // 100

    def contour(samples: np.ndarray) -> np.ndarray:
        frames = samples[..., : samples.shape[-1] // hop * hop].reshape(
            *samples.shape[:-1], -1, hop
        )
        return np.sqrt(np.mean(frames**2, axis=-1))

    near = contour(x)
    far = np.lib.stride_tricks.sliding_window_view(contour(y), len(near), axis=-1)
    near = near - near.mean()
    far = far - far.mean(axis=-1, keepdims=True)
    norm = np.linalg.norm(near) * np.linalg.norm(far, axis=-1)
    return (norm > 1e-8) & ((far @ near) > 0.85 * norm)


def matches_output(mic: np.ndarray, stereo: np.ndarray) -> bool:
    """Compare a candidate with either render channel, independent of gain and polarity."""
    # Speech and output streams do not start on the same clock. Slide the
    # whole candidate over the output, allowing partial overlap at both ends.
    # Pre-emphasis reduces spurious matches from sustained bass or DC.
    x = np.diff(mic)
    energy = float(x @ x)
    if energy <= 0 or len(stereo) < _BLOCK or len(mic) < _BLOCK:
        return False
    y = np.diff(stereo, axis=0).T
    if not np.any(y):
        return False
    margin = _RATE // 5
    padding = ((0, 0), (margin + max(0, len(x) - y.shape[1]), margin))
    y = np.pad(y, padding)
    n = 1 << (len(x) + y.shape[1] - 2).bit_length()
    product = np.fft.rfft(y, n) * np.fft.rfft(x, n).conj()
    corr = np.fft.irfft(product, n)[:, : y.shape[1] - len(x) + 1]
    # Normalize per alignment so a louder sound before or after a word
    # cannot dilute the match. Ignore effectively silent reference windows.
    sums = np.pad(np.cumsum(y * y, axis=1, dtype=np.float64), ((0, 0), (1, 0)))
    power = sums[:, len(x) :] - sums[:, : -len(x)]
    if np.any((power > 1e-8) & (corr**2 > 0.35**2 * energy * power)):
        return True
    # Even small resampling differences can destroy waveform correlation.
    # Require both the full-band and high-frequency contours to agree at
    # the same offset on the same channel, not just a similar overall level.
    raw = np.pad(stereo[:-1].T, padding)
    return bool(np.any(_envelope_match(mic[:-1], raw) & _envelope_match(x, y)))


class PlaybackReference:
    """Own a render-only loopback while microphone chunks are arriving."""

    def __init__(self) -> None:
        self._blocks: deque[np.ndarray] = deque(maxlen=_HISTORY)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_input = 0.0
        self._thread: threading.Thread | None = None
        self._retry_after = 0.0

    def touch(self) -> None:
        self._last_input = time.monotonic()
        if self._thread is not None and self._thread.is_alive():
            return
        if self._last_input < self._retry_after or self._stop.is_set():
            return
        self._thread = threading.Thread(target=self._run, name="wake-render", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._blocks.clear()

    def matches(self, pcm: np.ndarray) -> bool | None:
        """None means we lack a full window and need the device meter."""
        with self._lock:
            blocks = tuple(self._blocks)
        if not blocks:
            return None
        output = np.concatenate(blocks)
        if matches_output(pcm, output):
            return True
        return False if len(output) >= len(pcm) else None

    def _run(self) -> None:
        try:
            if sys.platform == "win32":
                import comtypes

                comtypes.CoInitialize()
                try:
                    self._capture()
                finally:
                    comtypes.CoUninitialize()
            else:
                self._capture()
        except Exception:  # broad-except: native audio thread boundary, including COM driver errors
            self._retry_after = time.monotonic() + 30
            log.warning("Wake render reference unavailable, using level guard", exc_info=True)
        finally:
            with self._lock:
                self._blocks.clear()

    def _capture(self) -> None:
        from dodaios.platform.soundcard_loader import import_soundcard

        sc = import_soundcard()

        speaker = sc.default_speaker()
        if speaker is None:
            raise RuntimeError("No default output")
        ids = {speaker.id}
        if sys.platform == "linux":
            ids.add(f"{speaker.id}.monitor")
        source = next(
            (m for m in sc.all_microphones(include_loopback=True) if m.isloopback and m.id in ids),
            None,
        )
        if source is None:
            raise RuntimeError("No monitor for the default output")
        with source.recorder(samplerate=_RATE, channels=2, blocksize=_BUFFER) as stream:
            log.info("Wake render reference active")
            check_at = time.monotonic() + 2
            while not self._stop.is_set() and time.monotonic() - self._last_input < 1:
                asked = time.perf_counter()
                block = stream.record(numframes=_BLOCK)
                caught_up = time.perf_counter() - asked > 0.001
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._blocks.append(block)
                if caught_up:
                    # A block that was already waiting means a backlog: read on at once.
                    self._stop.wait(_PACE)
                if time.monotonic() >= check_at:
                    current = sc.default_speaker()
                    if current is None or current.id != speaker.id:
                        return
                    check_at = time.monotonic() + 2
