"""Controlled failure cases for the real viewport acceptance probes."""

import unittest
import numpy as np
from Tools.production_checks import (
    MONITORS,
    SHEETS,
    EDITOR,
    appearance,
    edited_line,
    editor_transition,
    gutter_symbols,
    mechanics,
)


class ProductionChecks(unittest.TestCase):
    def setUp(self):
        self.dark = np.zeros((128, 128), dtype=np.uint8)
        pattern = (np.indices(self.dark.shape)[1] * 2).astype(np.uint8)
        self.monitors = {
            k: np.roll(pattern, i * 11, axis=1) for i, k in enumerate(MONITORS)
        }
        self.sheets = {
            k: np.where(pattern < n, 221, 12) for k, n in zip(SHEETS, (2, 60, 185))
        }
        self.editor = {k: self.dark.copy() for k in EDITOR}
        self.editor[EDITOR[1]][22:24, 32:110] = 192
        self.rows = [
            [i, j, j / 40, [j, 40 - j, j / 4], j, True, 40, 1200]
            for j in range(41)
            for i in range(3)
        ]

    def test_saved_picture_cannot_pass_with_an_old_diff_or_an_empty_body(self):
        diff = np.full((150, 300, 3), 24, dtype=np.uint8)
        saved = diff.copy()
        body = diff.copy()
        diff[:30] = (113, 24, 27)
        body[::8, :80] = (255, 202, 158)
        editor_transition(diff, saved, body)
        with self.assertRaisesRegex(ValueError, "still shows"):
            editor_transition(diff, diff, body)
        with self.assertRaisesRegex(ValueError, "still shows"):
            editor_transition(diff, saved, saved)
        with self.assertRaisesRegex(ValueError, "Missing changed"):
            editor_transition(saved, saved, body)

    def test_one_line_must_change_while_context_stays_visible(self):
        writing = self.dark.copy()
        writing[20:35] = 192
        edited_line(self.dark, self.dark, self.dark, writing)
        with self.assertRaisesRegex(ValueError, "different document"):
            edited_line(writing, self.dark, self.dark, writing)
        with self.assertRaisesRegex(ValueError, "glyphs"):
            edited_line(self.dark, self.dark, writing, writing)

    def test_gutter_requires_seven_signs_and_rejects_missing_font_boxes(self):
        screen = np.zeros((680, 2450), dtype=np.uint8)
        for i in range(5):
            y = 400 + i * 57
            if i < 2:
                screen[y : y + 3, 1019:1036] = 170
            screen[y : y + 3, 2357:2377] = 170
            screen[y - 8 : y + 11, 2365:2368] = 170
        self.assertEqual(gutter_symbols(screen), {"removed": 2, "added": 5})
        screen[391:412, 2357:2377] = 0
        with self.assertRaisesRegex(ValueError, "Missing comparison"):
            gutter_symbols(screen)
        screen[391:412, 2357:2377] = 170
        screen[393:410, 2359:2375] = 0
        with self.assertRaisesRegex(ValueError, "Unexpected added"):
            gutter_symbols(screen)

    def test_artwork_and_typing_reach_the_measured_space(self):
        self.assertIn(
            "tray_light_fraction", appearance(self.monitors, self.sheets, self.editor)
        )
        self.assertEqual(mechanics(self.rows)["concurrent_samples"], 39)

    def test_console_labels_cannot_hide_a_black_or_stale_monitor(self):
        for bad in (self.dark, self.dark + 255, self.monitors[MONITORS[1]]):
            self.monitors[MONITORS[0]] = bad
            with self.assertRaises(ValueError):
                appearance(self.monitors, self.sheets, self.editor)

    def test_paper_labels_or_one_static_editor_are_insufficient(self):
        with self.assertRaises(ValueError):
            appearance(self.monitors, dict.fromkeys(SHEETS, self.dark), self.editor)
        with self.assertRaises(ValueError):
            appearance(self.monitors, self.sheets, dict.fromkeys(EDITOR, self.dark))

    def test_unrelated_or_stationary_axes_are_rejected(self):
        for r in self.rows:
            if r[0] == 2:
                r[3][2] = 0
        with self.assertRaises(ValueError):
            mechanics(self.rows)
        with self.assertRaises(ValueError):
            mechanics([r for r in self.rows if r[0] != 2])
