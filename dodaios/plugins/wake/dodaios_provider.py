"""Streaming, CPU-only detector for the single bundled word Dodaios."""

from __future__ import annotations

import asyncio
import io
import logging
import math
import sys
import time
from collections.abc import AsyncIterator, Callable
from copy import copy
from typing import TYPE_CHECKING

import numpy as np

from dodaios.core.wake_constants import DODAIOS_WAKE_PHRASE as DEFAULT_WAKE_PHRASE
from dodaios.core.wake_constants import DODAIOS_WAKE_THRESHOLD as PRODUCTION_WAKE_THRESHOLD
from dodaios.core.wake_model import read_wake_model
from dodaios.plugins.wake.playback_reference import PlaybackReference

if TYPE_CHECKING:
    from dodaios.core.protocols import AudioChunk

RATE = 16_000
HOP = 240
FRAME = 400
STEPS = 64
WINDOW = HOP * (STEPS - 1) + FRAME
STRIDE = 4 * HOP


def _filters() -> np.ndarray:
    """Triangular filters equally spaced in mel from 80 Hz to 7600 Hz."""
    edges = np.geomspace(780, 8300, 34) - 700
    bins = np.fft.rfftfreq(512, 1 / RATE)[:, None]
    left = (bins - edges[:-2]) / (edges[1:-1] - edges[:-2])
    right = (edges[2:] - bins) / (edges[2:] - edges[1:-1])
    return np.maximum(0, np.minimum(left, right)).astype(np.float32)


_FILTERS = _filters()
_HANN = np.hanning(FRAME).astype(np.float32)


def features(pcm: np.ndarray) -> np.ndarray:
    """Identical front end for training and inference, including quiet mics."""
    frames = np.lib.stride_tricks.sliding_window_view(pcm, FRAME, axis=-1)[..., ::HOP, :]
    power = np.abs(np.fft.rfft(frames * _HANN, 512)) ** 2
    bands = np.log(1e-10 + power.astype(np.float32) @ _FILTERS)
    relative = bands - bands.max(axis=(-2, -1), keepdims=True)
    return (np.maximum(relative, -14) + 8) / 4


def predict(x: np.ndarray, params: list[tuple[np.ndarray, np.ndarray]]) -> float:
    """Evaluate the exported weights in time-major feature order."""
    for weight, bias in params[:-1]:
        # Same-padded temporal convolution, ReLU and max-pooling by two.
        padded = np.pad(x, ((1, 1), (0, 0)))
        patches = np.lib.stride_tricks.sliding_window_view(padded, 3, axis=0)
        x = patches.reshape(len(x), -1) @ weight + bias
        x = np.maximum(0, np.maximum(x[0::2], x[1::2]))
    weight, bias = params[-1]
    logit = (x.T.reshape(-1) @ weight + bias).item()
    return float(1 / (1 + np.exp(-np.clip(logit, -50, 50))))


def _output_active() -> bool:
    """Sample only default output activity metadata or peak, never playback audio."""
    if sys.platform == "darwin":
        from dodaios.plugins.wake.macos_output import macos_output_active

        return macos_output_active()
    if sys.platform != "win32":
        return False
    from _ctypes import COMError

    try:
        import comtypes

        def read_peak() -> bool:
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

            # eRender, eMultimedia. Resolve afresh on the detector worker so
            # device switches work and no COM pointers cross threads.
            device = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)
            interface = device.Activate(IAudioMeterInformation._iid_, comtypes.CLSCTX_ALL, None)
            return bool(interface.QueryInterface(IAudioMeterInformation).GetPeakValue() >= 0.01)

        comtypes.CoInitialize()
        try:
            return read_peak()
        finally:
            comtypes.CoUninitialize()
    except (ImportError, OSError, COMError, AttributeError, ValueError):
        logging.getLogger(__name__).debug("Wake output meter unavailable", exc_info=True)
        return False


def _has_voicing(pcm: np.ndarray, floor: int = 16) -> bool:
    """Check for sustained signal and periodic vowels before trusting a match."""
    # Relative log-mel features can promote a few tiny peaks to full scale.
    # Require 150 ms above the noise floor, not necessarily contiguous. Remove
    # DC per 30 ms frame so a microphone offset cannot satisfy either test.
    frames = pcm[-32 * 480 :].reshape(32, 480)
    frames = frames - frames.mean(axis=1, keepdims=True)
    energy = np.sum(frames * frames, axis=1)
    active = frames[energy >= 480 * (floor / 32768) ** 2]
    if len(active) < 5:
        return False
    # Two adjacent scores share 910 ms of audio. The same noise can fool
    # both. Look for a true local autocorrelation peak at voice pitches
    # (67-400 Hz, lags 40..240) plus speech-band dominance (250-4000 Hz,
    # bins 16..256 of the 1024-pt 16 kHz FFT) in at least three frames so
    # low-frequency rumble main-lobe tails at lag 40 cannot slip through.
    power = np.abs(np.fft.rfft(active, 1024)) ** 2
    corr = np.fft.irfft(power, 1024)
    mid = corr[:, 40:241]
    local_peak = (mid >= corr[:, 39:240]) & (mid >= corr[:, 41:242])
    zero_lag = corr[:, :1]
    has_pitch = np.any(local_peak & (zero_lag > 0.0) & (mid >= 0.30 * zero_lag), axis=1)
    total_power = power.sum(axis=1)
    speech_power = power[:, 16:257].sum(axis=1)
    in_speech_band = (total_power > 0.0) & (speech_power >= 0.40 * total_power)
    return bool(np.count_nonzero(has_pitch & in_speech_band) >= 3)


class Detector:
    """One second of audio, evaluated every 60 ms with two-hit confirmation."""

    def __init__(self, threshold: float = PRODUCTION_WAKE_THRESHOLD) -> None:
        self.reference: PlaybackReference | None = None
        self.output_active: Callable[[], bool] | None = None
        self.guard_unmonitored_output = False
        self.threshold = threshold
        data = read_wake_model()
        with np.load(io.BytesIO(data), allow_pickle=False) as archive:
            self.params = [(archive[f"w{i}"], archive[f"b{i}"]) for i in range(4)]
        self.reset()

    def reset(self) -> None:
        self.audio = np.zeros(WINDOW, np.float32)
        self.pending = b""
        self.last_score = 0.0
        self.unvoiced_windows = 0
        self.echo_windows = 0
        self.playback_windows = 0
        self._hold_samples = 0

    def score(self, pcm: np.ndarray) -> float:
        peak = float(np.max(np.abs(pcm)))
        if not math.isfinite(peak) or peak < 0.001:
            return 0.0
        score = predict(features(pcm), self.params)
        if not math.isfinite(score):
            return 0.0
        if score < self.threshold:
            return score
        if not _has_voicing(pcm):
            self.unvoiced_windows += 1
            return 0.0
        echo = self.reference.matches(pcm) if self.reference else False
        if echo:
            self.echo_windows += 1
            self._hold_samples = WINDOW
            return 0.0
        # If the monitor is unavailable or still opening (including macOS where
        # zero-permission output probing is metadata-only), a loud speaker copy
        # can pass the same voicing test as speech. Fall back to the output
        # probe for all candidates whenever no render reference can compare.
        unmonitored = echo is None or (self.reference is None and self.guard_unmonitored_output)
        if (
            not self._hold_samples
            and self.output_active
            and (unmonitored or not _has_voicing(pcm, floor=64))
            and self.output_active()
        ):
            self._hold_samples = WINDOW
        if self._hold_samples:
            self.playback_windows += 1
            return 0.0
        return score

    def feed(self, pcm: bytes) -> list[float]:
        """Accept arbitrary fragments of mono 16 kHz signed PCM16."""
        buf = self.pending + pcm
        used = len(buf) // (2 * STRIDE) * 2 * STRIDE
        self.pending = buf[used:]
        scores = []
        for block in np.frombuffer(buf[:used], dtype="<i2").reshape(-1, STRIDE):
            self.audio[:-STRIDE] = self.audio[STRIDE:]
            self.audio[-STRIDE:] = block / 32768.0
            self._hold_samples = max(0, self._hold_samples - STRIDE)
            current = self.score(self.audio)
            scores.append(min(current, self.last_score))
            self.last_score = current
        return scores


class DodaiosWakeProvider:
    name = "dodaios"
    coalesce_catchup_s = 0.24
    supported_keywords = (DEFAULT_WAKE_PHRASE,)
    _keywords = supported_keywords

    def __init__(
        self,
        *,
        activation_threshold: float = PRODUCTION_WAKE_THRESHOLD,
        cooldown_s: float = 2.0,
        compare_output: bool = False,
    ) -> None:
        self._compare_output = compare_output and sys.platform in ("win32", "linux")
        self._guard_unmonitored_output = compare_output and sys.platform == "darwin"
        self._echo_windows = 0
        self._threshold = activation_threshold
        self._cooldown_s = cooldown_s
        self._model: Detector | None = None
        self._scores: asyncio.Queue[float | None] = asyncio.Queue(maxsize=1)
        self._last_trigger = -float("inf")
        self._peak = 0.0
        self._frames = self._triggers = self._playback_windows = self._unvoiced_windows = 0

    async def start(self) -> None:
        if self._model is None:
            self._model = await asyncio.to_thread(Detector, self._threshold)

    async def stop(self) -> None:
        self._model = None
        self._publish_score(None)

    def _publish_score(self, score: float | None) -> None:
        if self._scores.full():
            self._scores.get_nowait()
        self._scores.put_nowait(score)

    def stats(self) -> dict[str, float]:
        return {
            "frames": self._frames,
            "max_score": self._peak,
            "triggers": self._triggers,
            "echo_windows": self._echo_windows,
            "playback_windows": self._playback_windows,
            "unvoiced_windows": self._unvoiced_windows,
        }

    async def detect(self, chunks: AsyncIterator[AudioChunk]) -> AsyncIterator[str]:
        await self.start()
        # A cancelled worker thread can finish after a capture handoff.
        # Only the read-only weights are shared between listening sessions.
        assert self._model is not None
        model = copy(self._model)
        model.reset()
        model.output_active = _output_active
        model.guard_unmonitored_output = self._guard_unmonitored_output
        if self._compare_output:
            model.reference = PlaybackReference()
        try:
            async for chunk in chunks:
                if model.reference:
                    model.reference.touch()
                echo_before = model.echo_windows
                before = model.unvoiced_windows
                playback_before = model.playback_windows
                scores = await asyncio.to_thread(model.feed, chunk.pcm)
                self._echo_windows += model.echo_windows - echo_before
                self._unvoiced_windows += model.unvoiced_windows - before
                self._playback_windows += model.playback_windows - playback_before
                for score in scores:
                    self._publish_score(score)
                    self._frames += 1
                    self._peak = max(score, self._peak)
                    now = time.monotonic()
                    if score >= self._threshold and now - self._last_trigger >= self._cooldown_s:
                        self._last_trigger = now
                        self._triggers += 1
                        yield DEFAULT_WAKE_PHRASE
        finally:
            if model.reference:
                model.reference.close()

    async def stream(self) -> AsyncIterator[float]:
        """Observe current confidence without opening a second microphone."""
        while (score := await self._scores.get()) is not None:
            yield score
