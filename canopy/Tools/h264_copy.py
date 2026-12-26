"""Lossless remux of received, decodable H.264 frames for local QA.

The normal capture path can also re-encode decoded frames losslessly. This
path retains the original bitstream, avoids a second full 4K encode during
measurement and never reads from another program's screen or audio devices.
"""

from __future__ import annotations

from collections import deque
from fractions import Fraction
import io
from pathlib import Path
import re

import av

CLOCK = Fraction(1, 90000)
IDR = re.compile(b"\\x00\\x00\\x01[\\x05\\x25\\x45\\x65]")


class AccessUnits:
    """One receiver thread appends. One video consumer takes by media time."""

    def __init__(self):
        # A long lag is a failed shot, never a reason to buffer indefinitely.
        self.units = deque(maxlen=150)

    def wrap(self, decoder):
        output = self.units

        class Tap:
            def decode(self, incoming):
                output.append((incoming.timestamp, bytes(incoming.data)))
                return decoder.decode(incoming)

        return Tap()

    def take(self, frame):
        if frame.pts is None or frame.time_base is None:
            raise ValueError("Video frame lacks a source timestamp")
        stamp = round(frame.pts * frame.time_base / CLOCK)
        while self.units:
            saved, data = self.units.popleft()
            if stamp == saved:
                return saved, data
            if stamp < saved:
                break
        raise ValueError("Decoded picture has no matching access unit")


class StreamCopy:
    """A low-delay sender emits one presentation-ordered access unit per frame."""

    def __init__(self, path: Path):
        self.path = path
        self.file = None
        self.output = None
        self.stream = None
        self.start = None
        self.last = -1
        self.frames = 0

    def write(self, unit):
        timestamp, data = unit
        key = bool(IDR.search(data))
        if self.output is None:
            if not key:
                raise ValueError("Recording must start on a random access picture")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.file = self.path.open("xb")
            fmt = "matroska" if self.path.suffix.lower() == ".mkv" else "mp4"
            self.output = av.open(self.file, mode="w", format=fmt)
            with av.open(io.BytesIO(data), mode="r", format="h264") as init:
                template = init.streams.video[0]
                if (
                    not template.width
                    or not template.height
                    or not template.codec_context.extradata
                ):
                    raise ValueError("Incomplete H.264 stream parameters")
                self.stream = self.output.add_stream_from_template(template)
                self.stream.time_base = CLOCK
            self.start = timestamp
        pts = timestamp - self.start
        if pts <= self.last:
            raise ValueError("Reordered video cannot be remuxed as a low-delay stream")
        packet = av.Packet(data)
        packet.stream = self.stream
        packet.pts = packet.dts = pts
        packet.time_base = CLOCK
        packet.is_keyframe = key
        self.output.mux(packet)
        self.last = pts
        self.frames += 1

    def close(self):
        try:
            if self.output is not None:
                self.output.close()
        finally:
            if self.file is not None:
                self.file.close()
