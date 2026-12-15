"""Windows microphone callback isolation for wake and dictation capture.

The desktop interpreter can hold the GIL longer than PortAudio's input
buffer. Keep the device in a small process with no inference or UI. The
parent still owns permission, device selection, resampling and recovery.
Only the private pipes carry audio. Losing the parent closes the stream.
"""

from __future__ import annotations

import json
import logging
import queue
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

_log = logging.getLogger(__name__)
_HEADER = struct.Struct("<QII")  # capture end (ns), lost blocks, payload bytes
_MAX_BLOCK = 1024 * 1024
_BUFFER_SECONDS = 30


def _serve(source: Any, control: BinaryIO, output: BinaryIO) -> None:
    """Run one approved open. The callback never waits on the reader."""
    spec = json.loads(control.readline(8192).decode("utf-8"))
    device = spec["device"]
    expected = spec["name"]
    if expected and source.query_devices(device, "input")["name"] != expected:
        raise OSError("Microphone device table changed")
    rate, block = spec["rate"], spec["block"]
    pending: queue.Queue[bytes] = queue.Queue(
        maxsize=max(2, min(4096, _BUFFER_SECONDS * rate // max(1, block)))
    )
    lost = 0

    def receive(data: Any, frames: int, timing: Any, status: Any) -> None:
        nonlocal lost
        stamp = time.time_ns()
        # PortAudio and wall clocks have different epochs. Only their
        # relative delay matters for the block straddling a button edge.
        delay = timing.currentTime - timing.inputBufferAdcTime - frames / rate
        if timing.inputBufferAdcTime > 0 and 0 < delay < 0.5:
            stamp -= round(delay * 1_000_000_000)
        if status.input_overflow:
            lost += 1
        pcm = bytes(data)
        if not pcm:
            return
        try:
            pending.put_nowait(_HEADER.pack(stamp, lost, len(pcm)) + pcm)
            lost = 0
        except queue.Full:  # The next packet reports the loss. Logging here stalls the device.
            lost += 1

    def forward() -> None:
        try:
            while True:
                output.write(pending.get())
                output.flush()
        except (OSError, ValueError):
            _log.debug("Microphone output pipe closed", exc_info=True)
            return

    with source.RawInputStream(
        device=device,
        samplerate=rate,
        channels=spec["channels"],
        blocksize=block,
        dtype="int16",
        callback=receive,
    ) as stream:
        output.write(_HEADER.pack(0, round(stream.latency * 1_000_000), 0))
        output.flush()
        threading.Thread(target=forward, name="microphone-pipe", daemon=True).start()
        control.read(1)  # EOF includes an unexpected desktop exit.


def _python() -> str:
    exe = Path(sys.executable)
    if exe.stem.lower() in {"python", "pythonw", "python3"}:
        return str(exe)
    prefix = Path(sys.prefix)
    for folder in (exe.parent, prefix / "Scripts", prefix, Path(sys.base_prefix)):
        candidate = folder / "python.exe"
        if candidate.is_file():
            return str(candidate)
    raise OSError("No interpreter for isolated capture")


def _command() -> list[str]:
    return [_python(), "-X", "utf8", "-u", "-m", "dodaios.audio.capture_host"]


class CaptureHost:
    """One stream with the same start/abort/close lifecycle as InputStream."""

    def __init__(
        self,
        device: int | str | None,
        name: str,
        rate: int,
        block: int,
        channels: int,
        sink: Callable[[bytes, int, int], None],
    ) -> None:
        self.device = device
        self._spec = dict(device=device, name=name, rate=rate, block=block, channels=channels)
        self._sink = sink
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self.latency: float | None = None

    def start(self) -> None:
        from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

        # Binary PCM protocol. Explicitly encode the sole JSON control message.
        proc = subprocess.Popen(  # noqa: S603
            _command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        self._process = proc
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write((json.dumps(self._spec) + "\n").encode("utf-8"))
        proc.stdin.flush()
        self._reader = threading.Thread(
            target=self._read, args=(proc.stdout,), name="microphone-reader", daemon=True
        )
        self._reader.start()
        if not self._ready.wait(5) or self.latency is None:
            raise OSError("Isolated microphone did not start")

    def _read(self, pipe: BinaryIO) -> None:
        try:
            while not self._closed.is_set():
                header = pipe.read(_HEADER.size)
                if len(header) != _HEADER.size:
                    return
                stamp, count, size = _HEADER.unpack(header)
                if not stamp and not size and self.latency is None:
                    self.latency = count / 1_000_000
                    self._ready.set()
                    continue
                if self.latency is None or not stamp or not 0 < size <= _MAX_BLOCK:
                    return
                pcm = pipe.read(size)
                if len(pcm) != size or self._closed.is_set():
                    return
                self._sink(pcm, stamp, count)
        except (OSError, ValueError):
            # The capture watchdog owns recovery if this is not a close.
            _log.debug("Microphone reader ended", exc_info=True)
        finally:
            self._ready.set()
            if not self._closed.is_set():
                _log.warning("Isolated microphone stream ended unexpectedly")

    def abort(self) -> None:
        self._closed.set()
        proc = self._process
        if proc is not None and proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                _log.debug("Microphone control pipe already closed")

    def close(self) -> None:
        self.abort()
        proc = self._process
        if proc is None:
            return
        try:
            proc.wait(timeout=0.6)
        except subprocess.TimeoutExpired:
            _log.warning("Isolated microphone did not release in time, terminating it")
            proc.kill()
            proc.wait(timeout=1)
        if self._reader is not None and self._reader.ident is not None:
            self._reader.join(timeout=0.5)
        if proc.stdout is not None:
            proc.stdout.close()
        self._process = None


def open_input(
    feature: str,
    device: int | str | None,
    name: str,
    rate: int,
    block: int,
    channels: int,
    sink: Callable[[bytes, int, int], None],
) -> CaptureHost | None:
    """A dictation may borrow an existing wake microphone or open its own."""
    if feature not in {"wake_word", "dictation"}:
        return None
    host = CaptureHost(device, name, rate, block, channels, sink)
    try:
        host.start()
    except (OSError, RuntimeError, ValueError) as exc:
        host.close()
        _log.warning("Isolated input failed (%s), using native capture", type(exc).__name__)
        return None
    return host


if __name__ == "__main__":
    import sounddevice

    _serve(sounddevice, sys.stdin.buffer, sys.stdout.buffer)
