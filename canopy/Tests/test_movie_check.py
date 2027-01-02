"""Validate both the preserved stream and expected failure modes."""

from fractions import Fraction
import unittest

from Tools.movie_check import compare


class MovieTests(unittest.TestCase):
    def setUp(self):
        self.frames = [
            (Fraction(ms, 1000), Fraction(ms, 1000), i % 2 == 0, bytes([i]))
            for i, ms in enumerate([0, 17, 33, 54])
        ]

    def test_exact_pictures_survive_clock_rescaling(self):
        at_90k = [
            (Fraction(t * 90000, 90000), d, k, picture)
            for t, d, k, picture in self.frames
        ]
        result = compare(iter(self.frames), iter(at_90k), 4)
        self.assertEqual(result["median_gap_ms"], 17)
        self.assertEqual(result["maximum_gap_ms"], 21)
        self.assertEqual(result["random_access_points"], 2)

    def test_changes_to_data_clocks_markers_and_lengths(self):
        for field, altered in enumerate([Fraction(1, 60), Fraction(2, 60), True, b"x"]):
            frames = self.frames.copy()
            item = list(frames[1])
            item[field] = altered
            frames[1] = tuple(item)
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(self.frames, frames, 4)
        with self.assertRaises(ValueError):
            compare(self.frames, self.frames[:-1], 4)
        with self.assertRaises(ValueError):
            compare(self.frames, self.frames, 5)

    def test_missing_opening_and_nonmonotonic_packets(self):
        for case in (self.frames[1:], self.frames[:2] * 2, self.frames[:1], []):
            with self.assertRaises(ValueError):
                compare(case, case, len(case))
