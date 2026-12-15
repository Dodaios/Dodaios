"""A scripted audio source for the real isolated input pipe, without a microphone."""

import sys
from types import SimpleNamespace

from dodaios.audio.capture_host import _serve


class RawInputStream:
    latency = 0.032

    def __init__(self, *, callback, **kwargs):
        self.callback = callback

    def __enter__(self):
        # More than a pipe can hold. The parent cannot read until the stream
        # has started, so a callback doing synchronous I/O would deadlock.
        for i in range(600):
            self.callback(
                i.to_bytes(2, "little") * 512,
                512,
                SimpleNamespace(currentTime=1.032, inputBufferAdcTime=1.0),
                SimpleNamespace(input_overflow=False),
            )
        return self

    def __exit__(self, *_):
        return False


if __name__ == "__main__":
    _serve(sys.modules[__name__], sys.stdin.buffer, sys.stdout.buffer)
