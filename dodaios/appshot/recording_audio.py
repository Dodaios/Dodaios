"""Opt-in output-loopback capture owned by the disposable recording process.

No microphone fallback: only the default playback device's loopback is opened
(the microphone is its own switch, ``recording_microphone``).
The device, recorder and native backend are confined to one capture thread.
"""

from __future__ import annotations

import importlib.util
import logging
import queue
import sys
import threading
import time
from fractions import Fraction
from typing import Any

log = logging.getLogger(__name__)
SAMPLE_RATE = 48000
BLOCK_FRAMES = 960
#: How far behind the clock a source may be before the mix goes on without it.
MIX_WAIT_FRAMES = SAMPLE_RATE * 3 // 2


def capability() -> dict[str, Any]:
    """Package/platform readiness only; never open a device during a health poll."""
    supported = sys.platform in {"win32", "linux"}
    installed = importlib.util.find_spec("soundcard") is not None
    reason = "" if supported and installed else (
        "System audio recording is not available on this operating system."
        if not supported else "System audio recording requires the desktop audio package."
    )
    return {"available": supported and installed, "detail": reason}


class SystemAudioCapture:
    """Bounded PCM queue; startup and shutdown are bounded by the sidecar owner."""

    def __init__(self, epoch: float) -> None:
        self.epoch = epoch
        self.chunks: queue.Queue[tuple[Any, int]] = queue.Queue(maxsize=128)
        self.ready = threading.Event()
        self.stopping = threading.Event()
        self.done = threading.Event()
        self.error = ""
        self._thread = threading.Thread(target=self._run, name="appshot-audio", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self._thread.join(timeout=2)
        if self._thread.is_alive():
            self.error = "System audio did not stop in time. The recording could not be saved."
            log.warning("appshot: loopback capture shutdown timed out")

    def _run(self) -> None:
        try:
            import numpy as np

            from dodaios.platform.soundcard_loader import import_soundcard

            sc = import_soundcard()

            speaker = sc.default_speaker()
            if speaker is None:
                raise RuntimeError("No default playback device.")
            # Exact identity matters: fuzzy matching must never select a microphone.
            loopbacks = sc.all_microphones(include_loopback=True)
            source = next((item for item in loopbacks
                           if item.isloopback and item.id == speaker.id), None)
            if source is None and sys.platform == "linux":
                source = next((item for item in loopbacks
                               if item.isloopback and item.id == f"{speaker.id}.monitor"), None)
            if source is None:
                raise RuntimeError("The default output has no loopback source.")
            with source.recorder(samplerate=SAMPLE_RATE, channels=2, blocksize=BLOCK_FRAMES) as mic:
                pts = max(0, round((time.perf_counter() - self.epoch) * SAMPLE_RATE))
                self.ready.set()
                while not self.stopping.is_set():
                    data = mic.record(numframes=BLOCK_FRAMES)
                    samples = np.ascontiguousarray(data.T, dtype=np.float32)
                    try:
                        self.chunks.put_nowait((samples, pts))
                    except queue.Full:
                        raise RuntimeError("The audio encoder cannot keep up.") from None
                    pts += samples.shape[1]
        except Exception:
            log.exception("appshot: system audio capture failed")
            self.error = (
                "System audio could not be recorded. Check the default output device "
                "or switch off system audio and try again."
            )
        finally:
            self.ready.set()
            self.done.set()


class AudioMixer:
    """Add several captures up on one timeline, as one track.

    One track on purpose: most players and the video editor play only the first.
    """

    def __init__(self, sources: int) -> None:
        self._ends = [0] * sources
        self._pending: list[tuple[Any, int]] = []
        self._position: int | None = None

    def add(self, source: int, samples: Any, pts: int) -> None:
        self._ends[source] = pts + samples.shape[1]
        self._pending.append((samples, pts))
        if self._position is None:
            self._position = max(0, pts)

    def take(self, clock: int, *, final: bool = False) -> tuple[Any, int] | None:
        """The next stretch (at most one second) and its position, or ``None``.

        ``clock`` is the recording's own time: a source that went silent, such
        as an unplugged microphone, leaves silence instead of holding the
        others back. ``final`` closes the track exactly at ``clock``.
        """
        import numpy as np

        if self._position is None and not final:
            return None
        start = self._position or 0
        end = clock if final else max(min(self._ends), clock - MIX_WAIT_FRAMES)
        end = min(end, start + SAMPLE_RATE)
        if end <= start:
            return None
        mixed = np.zeros((2, end - start), dtype=np.float32)
        waiting = []
        for samples, pts in self._pending:
            left, right = max(start, pts), min(end, pts + samples.shape[1])
            if right > left:
                mixed[:, left - start:right - start] += samples[:, left - pts:right - pts]
            if pts + samples.shape[1] > end:
                waiting.append((samples, pts))
        self._pending, self._position = waiting, end
        return np.clip(mixed, -1, 1), start


class AudioTrack:
    """The sound of one recording: its captures, their mix and the AAC stream.

    Requested system audio must work or the recording fails. The microphone
    (:class:`dodaios.appshot.recording_microphone.RecordingMicrophone`) is on by
    default, so a computer without one still gets its video.
    """

    def __init__(self, epoch: float, microphone: Any = None, *, system_audio: bool) -> None:
        self._epoch = epoch
        self._system: Any = SystemAudioCapture(epoch) if system_audio else None
        self._microphone = microphone
        self._sources = [item for item in (self._system, microphone) if item is not None]
        self._mixer = AudioMixer(len(self._sources))
        self._container: Any = None
        self._stream: Any = None

    @property
    def error(self) -> str:
        return self._system.error if self._system is not None else ""

    def _check(self) -> None:
        if self.error:
            raise RuntimeError(self.error)

    def start(self) -> None:
        if self._system is not None:
            self._system.start()
            if not self._system.ready.wait(timeout=5):
                raise RuntimeError("System audio startup timed out.")
            self._check()
        if self._microphone is not None:
            # Never waited for: a slow headset must not hold up the picture.
            self._microphone.start(self._epoch)

    def open(self, container: Any) -> None:
        """Add the stream to the new file, unless there is nothing to put in it."""
        if any(not item.error for item in self._sources):
            self._container = container
            self._stream = container.add_stream("aac", rate=SAMPLE_RATE)
            self._stream.layout = "stereo"
            self._stream.bit_rate = 192000

    def pump(self) -> None:
        """Encode what was heard so far. Before :meth:`open` it is only kept."""
        self._check()
        self._collect()
        self._write(time.perf_counter() - self._epoch)

    def finish(self, duration: float) -> None:
        """Release the devices and close the stream exactly where the picture ends."""
        self.stop()
        self._check()
        self._collect()
        self._write(duration, final=True)
        if self._stream is not None:
            for packet in self._stream.encode(None):
                self._container.mux(packet)

    def stop(self) -> None:
        for item in self._sources:
            if not item.stopping.is_set():
                item.stop()

    def _collect(self) -> None:
        for index, source in enumerate(self._sources):
            while True:
                try:
                    samples, pts = source.chunks.get_nowait()
                except queue.Empty:  # Everything this source has queued is in the mix.
                    break
                self._mixer.add(index, samples, pts)

    def _write(self, elapsed: float, *, final: bool = False) -> None:
        if self._stream is None:
            return
        import av

        clock = round(elapsed * SAMPLE_RATE)
        while (mixed := self._mixer.take(clock, final=final)) is not None:
            samples, pts = mixed
            frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="stereo")
            frame.sample_rate = SAMPLE_RATE
            frame.pts, frame.time_base = pts, Fraction(1, SAMPLE_RATE)
            for packet in self._stream.encode(frame):
                self._container.mux(packet)
