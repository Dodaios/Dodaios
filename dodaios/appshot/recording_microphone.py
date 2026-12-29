"""The person's microphone in a screen recording, on every operating system.

Runs in the disposable recording process. The device work is the app's own
``MicrophoneCapture``: the same microphone choice, fallbacks, stall recovery and
permission watch as voice and dictation. This module puts its sound on the
recording's timeline.

A recording never fails because of the microphone. A computer without one still
gets its video, and :meth:`RecordingMicrophone.state` tells the person so.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import queue
import sys
import threading
import time
from collections.abc import Sequence
from typing import Any

from dodaios.appshot.recording_audio import BLOCK_FRAMES, SAMPLE_RATE

log = logging.getLogger(__name__)
#: Later than this without a block, the microphone counts as gone (unplugged).
_LOST_AFTER_S = 3.0
#: Blocks were lost when the clock and the sample count differ by more than this.
_RESYNC_FRAMES = SAMPLE_RATE // 4


def capability() -> dict[str, Any]:
    """Package readiness only; never open a device during a health poll."""
    capture = sys.modules.get("dodaios.audio.capture")
    # A package without its native PortAudio library imports as ``None`` there.
    installed = (
        capture.sd is not None if capture is not None
        else importlib.util.find_spec("sounddevice") is not None
    )
    return {"available": installed, "detail": "" if installed else (
        "Microphone recording requires the PortAudio audio library."
    )}


def source_from_config(config: object) -> dict[str, Any] | None:
    """The microphone chosen for the whole app, or ``None`` when it is set to none."""
    audio = getattr(config, "audio", None)
    device = str(getattr(audio, "input_device", "") or "auto-headset")
    if device == "none":
        return None
    return {"device": device, "priority": list(getattr(audio, "input_device_priority", ()) or ())}


def ask_access() -> None:
    """Let macOS ask before the first recording with sound; other systems never do.

    Blocking, for the recorder's worker thread. The answer is not needed here:
    the recording process reads the live grant when it opens the device.
    """
    from dodaios.platform.screen_access import permission_gate

    permission_gate().ensure("microphone", feature="appshot", interactive=True, wait_s=60)


class RecordingMicrophone:
    """One microphone capture on its own thread, for exactly one recording.

    Constructing it only loads the audio library, so the device opens without
    delay once the area is chosen. :meth:`start` opens the device.
    """

    def __init__(self, device: str, priority: Sequence[str] = ()) -> None:
        self.chunks: queue.Queue[tuple[Any, int]] = queue.Queue(maxsize=128)
        self.stopping = threading.Event()
        self.error = ""
        #: Peak of the newest block (0..1) for the recording bar.
        self.level = 0.0
        self._device = device
        self._priority = tuple(priority)
        self._epoch = 0.0
        self._last_block: float | None = None
        self._go = threading.Event()
        self._task: asyncio.Task[Any] | None = None
        self._thread = threading.Thread(target=self._run, name="appshot-microphone", daemon=True)
        self._thread.start()

    def start(self, epoch: float) -> None:
        self._epoch = epoch
        self._go.set()

    def state(self) -> str:
        """``starting``, ``on``, or ``unavailable`` (none, refused or unplugged)."""
        if self.error:
            return "unavailable"
        if self._last_block is None:
            return "starting"
        lost = time.perf_counter() - self._last_block > _LOST_AFTER_S
        return "unavailable" if lost else "on"

    def cancel(self) -> None:
        """Release the device without waiting for it."""
        self.stopping.set()
        self._go.set()
        task = self._task
        if task is not None:
            try:
                task.get_loop().call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The capture loop already ended by itself.

    def stop(self) -> None:
        self.cancel()
        self._thread.join(timeout=4)
        if self.held:
            log.warning("appshot: the microphone did not close in time")

    @property
    def held(self) -> bool:
        """The device is still open; only the end of this process releases it."""
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            reused = "dodaios.audio.capture" in sys.modules
            from dodaios.audio import capture, topology

            if reused:
                # PortAudio lists devices once. This process serves many recordings,
                # and a headset connected since the last one must be found.
                topology.refresh_audio_backend(None)
            self._go.wait()
            if not self.stopping.is_set():
                asyncio.run(self._capture(capture))
        except asyncio.CancelledError:
            pass  # The recording stopped.
        except Exception:  # broad-except: no audio driver may cost the person the video
            log.warning("appshot: recording without the microphone", exc_info=True)
            self.error = "The microphone could not be recorded."
        finally:
            self.level = 0.0

    async def _capture(self, capture: Any) -> None:
        import numpy as np

        self._task = asyncio.current_task()
        if self.stopping.is_set():
            return
        microphone = capture.MicrophoneCapture(
            device=self._device, sample_rate=SAMPLE_RATE, blocksize=BLOCK_FRAMES,
            device_priority=self._priority, permission_feature="appshot", resolve_on_open=True,
        )
        pts: int | None = None
        async with microphone:
            async for block in microphone.stream():
                mono = np.frombuffer(block.pcm, dtype="<i2").astype(np.float32) / 32768
                if not mono.size:
                    continue
                now = time.perf_counter()
                # The block was heard before it got here: queue delay plus device latency.
                age = min(5.0, max(0.0, (time.time_ns() - block.timestamp_ns) / 1e9))
                heard = now - self._epoch - age - capture.last_input_latency_s()
                clock = round(heard * SAMPLE_RATE) - mono.size
                if pts is None or abs(clock - pts) > _RESYNC_FRAMES:
                    pts = clock  # The first block, or the first one after a gap.
                try:
                    self.chunks.put_nowait((np.stack([mono, mono]), pts))
                except queue.Full:
                    log.debug("appshot: the encoder is behind; a microphone block was dropped")
                pts += mono.size
                self.level = float(np.abs(mono).max())
                self._last_block = now
