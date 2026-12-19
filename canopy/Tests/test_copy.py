"""Verify the low-delay recorder against a generated local AVC sequence."""

from pathlib import Path
import tempfile
import unittest

import av

from Tools.h264_copy import CLOCK, StreamCopy


class CopyTests(unittest.TestCase):
    def test_exact_pictures_and_variable_source_cadence(self):
        codec = av.CodecContext.create("libx264", "w")
        codec.width = 160
        codec.height = 90
        codec.pix_fmt = "yuv420p"
        codec.time_base = CLOCK
        codec.options = {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "crf": "18",
            "bf": "0",
        }
        timing = [0, 1470, 3042, 4981, 6217, 8121, 9302]
        units = []
        for i, t in enumerate(timing):
            image = av.VideoFrame(codec.width, codec.height, codec.pix_fmt)
            for plane, value in zip(image.planes, (39 + 16 * i, 101, 168)):
                plane.update(bytes([value]) * plane.buffer_size)
            image.time_base = CLOCK
            image.pts = t
            for packet in codec.encode(image):
                units.append((packet.pts + 4700, bytes(packet)))
        self.assertEqual(len(units), len(timing))
        decoder = av.CodecContext.create("h264", "r")
        reference = [f for _, data in units for f in decoder.decode(av.Packet(data))]
        reference += decoder.decode(None)
        self.assertEqual(len(reference), len(timing))
        with tempfile.TemporaryDirectory() as work:
            for ending in ("mkv", "mp4"):
                path = Path(work) / ("sample." + ending)
                copy = StreamCopy(path)
                try:
                    for part in units:
                        copy.write(part)
                finally:
                    copy.close()
                with av.open(str(path)) as clip:
                    frames = list(clip.decode(video=0))
                    self.assertEqual(len(frames), len(timing))
                    for f, g, t in zip(frames, reference, timing):
                        self.assertAlmostEqual(f.time, t / 90000, delta=0.001)
                        self.assertEqual(f.to_image().tobytes(), g.to_image().tobytes())

    def test_no_recording_can_begin_midstream(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "sample.mkv"
            with self.assertRaises(ValueError):
                StreamCopy(path).write((0, b"missing keyframe"))
            self.assertFalse(path.exists())
