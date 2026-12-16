"""An evidence report must fail closed on missing video or incomplete capture."""

import json
import unittest

from Tools.performance import summarize


def demo():
    return {
        "error": None,
        "codec": "H264",
        "decoder": "cuda",
        "decoder_engaged": True,
        "webrtc": {"state": "connected"},
        "frame_size": [3840, 2160],
        "elapsed_s": 12,
        "decoded_frames": 678,
        "recorded_frames": 678,
        "secret": "PRIVATE",
        "transport": {"mbit_s": 43.4, "description": "PRIVATE"},
        "stats": [
            {
                "ready": True,
                "time_s": t,
                "map": 0,
                "target": limit,
                "fps": fps,
                "gpu_ms": 13.6,
                "view": view,
                "name": "PRIVATE",
            }
            for t, limit, fps, view in [
                (0, 60, 1, "seat"),
                (1, 60, 55, "seat"),
                (2, 60, 57, "seat"),
                (3, 30, 30, "home"),
                (4, 30, 9, "PRIVATE"),
            ]
        ],
    }


class PerformanceTests(unittest.TestCase):
    def test_numeric_only_and_separate_budgets(self):
        report = summarize(demo())
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertEqual(len(report["views"]), 2)
        caps = report["samples_by_limit"]
        self.assertEqual(caps["60"]["fps"]["median"], 56)
        self.assertEqual(caps["30"]["fps"]["median"], 30)
        self.assertEqual(caps["30"]["gpu_ms"]["n"], 1)
        self.assertNotIn("render_ms", caps["30"])

    def test_incomplete_or_unverified_data_is_rejected(self):
        for fault in (
            {"webrtc": {"state": "disconnected"}},
            {"error": "stalled"},
            {"recorded_frames": 45},
            {"stats": []},
            {"decoder_engaged": False},
            {"frame_size": [1, "PRIVATE"]},
        ):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                summarize({**demo(), **fault})
