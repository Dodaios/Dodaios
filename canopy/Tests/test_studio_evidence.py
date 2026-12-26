"""Invariant checks for the native walkthrough and long-running QA route."""

from __future__ import annotations

from contextlib import closing, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from Tools import capture, district_reel, rehearsal, soak
from Tools.native_stillness import spatial_outliers
from station.control import parse_command
from station.observation import StudioFeed


class EvidenceTests(unittest.TestCase):
    def test_isolated_bright_pixel_is_separate_from_local_recurring_motion(self):
        counts = np.zeros((48, 72), dtype=np.uint8)
        brightest = np.zeros_like(counts)
        counts[25:28, 52:56] = 3
        brightest[25:28, 52:56] = 15
        counts[1, 3] = 1
        brightest[1, 3] = 127
        brightest[25, 52] = 35
        metrics = spatial_outliers(counts, brightest, 8)
        self.assertEqual(metrics["peak_xy"], [3, 1])
        self.assertEqual(metrics["densest_xy"], [48, 24])
        self.assertEqual(metrics["repeated_pixels"], 12)
        self.assertEqual(metrics["densest_count"], 12)
        self.assertEqual(metrics["repeated_above_32"], 1)

    def test_selected_desk_reads_only_committed_state_while_writing(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve() / "atelier"
            with redirect_stdout(StringIO()):
                rehearsal.create(folder)
            feed = StudioFeed(folder)
            uid = feed.roster()["agents"][0]["id"]
            original = feed.frame([uid])
            self.assertTrue(original["online"])
            self.assertIn(uid, original["excerpts"])
            writer, sid = rehearsal.open_test_profile(folder)
            with closing(writer):
                self.assertEqual(
                    writer.execute("PRAGMA journal_mode").fetchone(), ("wal",)
                )
                self.assertEqual(writer.execute("PRAGMA synchronous").fetchone(), (1,))
                writer.execute("BEGIN EXCLUSIVE")
                rehearsal.event(
                    writer,
                    sid,
                    5,
                    "tool_result",
                    call_id="check",
                    is_error=False,
                    output={"exit_code": 0},
                )
                during = feed.frame([uid])
                self.assertTrue(during["online"])
                self.assertEqual(during["excerpts"], original["excerpts"])
                writer.commit()
                after = feed.frame([uid])
                self.assertTrue(after["online"])
                self.assertNotEqual(after["agents"][0], original["agents"][0])

    def test_schedules_use_only_accepted_commands_in_order(self):
        for name, sequence, duration in (
            ("work", rehearsal.camera_route(), 86.5),
            ("work recording", rehearsal.camera_route(True), 86.5),
            ("travel", district_reel.schedule(), district_reel.DURATION),
            ("solar", soak.commands(), 830),
            ("repeat travel", soak.commands(True), 218),
            ("second screen", soak.hour_route(), 3600),
        ):
            with self.subTest(name=name):
                times = [point[0] for point in sequence]
                self.assertEqual(times, sorted(times))
                self.assertGreaterEqual(times[0], 0)
                self.assertLess(times[-1], duration)
                self.assertTrue(all(parse_command(command) for _, command in sequence))
                self.assertNotIn("photo", [cmd["type"] for _, cmd in sequence])

    def test_second_display_minute_and_travel_coverage(self):
        route = soak.hour_route()
        maps = [cmd["value"] for _, cmd in route if cmd["type"] == "map"]
        self.assertEqual(maps, [1, 2, 3, 0] * 4)
        switches = [
            (stamp, cmd["value"]) for stamp, cmd in route if cmd["type"] == "eco"
        ]
        self.assertEqual(switches, [(60, True), (3540, False)])
        for action in ("cycle", "pause", "drift"):
            switches = [cmd["value"] for _, cmd in route if cmd["type"] == action]
            self.assertIn(True, switches)
            self.assertIs(switches[-1], False)

    def test_installed_renderer_preempts_recording_without_controlling_it(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.dict(os.environ, {"LOCALAPPDATA": work}),
        ):
            with patch.object(soak, "renderer", return_value=None):
                soak.check_live()
            with patch.object(soak, "renderer", return_value=object()) as lookup:
                with self.assertRaisesRegex(
                    capture.CaptureError, "live_viewer_has_priority"
                ):
                    soak.check_live()
                lookup.assert_called_once_with(Path(work) / "Dodaios/Canopy")

    def test_both_emblem_approaches_are_animated_in_the_take(self):
        route = rehearsal.camera_route(True)
        for who in [0, 1]:
            views = [
                cmd
                for _, cmd in route
                if cmd["type"] in ("seat", "code") and cmd["value"] == who
            ]
            self.assertEqual([cmd["type"] for cmd in views[:2]], ["seat", "code"])
            self.assertFalse(views[1]["cut"])
