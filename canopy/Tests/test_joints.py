"""The joint audit on tiny synthetic crossings. No Blender or game files needed."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from Tests.test_meshcheck import IDENTITY, geometry, write
from Tools import jointcheck

STONE = (180, 166, 145)
CEDAR = jointcheck.KERBS[0]


def slab(name, x0, y0, x1, y1, z=0.0, color=STONE):
    """A flat piece in centimetres of the exported scene, whose Y is mirrored."""
    a, b, c, d = (x0, -y0, z), (x1, -y0, z), (x1, -y1, z), (x0, -y1, z)
    return geometry(name, [(a, b, c), (a, c, d)], color=color)


class JointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def faults(self, *pieces, height=2):
        """A main walk along Y ends at x = 0, where a side walk leaves along X."""
        mark = {"t": [*IDENTITY[:7], 1.5, 1.5, 1], "w": 2.4, "h": height}
        write(self.root, "circuit", *pieces, anchors={"Joint Side at main": mark})
        write(self.root, "campus", slab("Hall", 9000, 9000, 9100, 9100))
        (joint,) = jointcheck.check(self.root, ("circuit",))
        self.assertEqual(joint.name, "Side at main")
        return joint.faults

    main = slab("Main", -400, -400, 0, 400)
    side = slab("Side", 0, -120, 400, 120)

    def test_one_surface_has_no_faults(self):
        self.assertEqual(self.faults(self.main, self.side), [])

    def test_gap_and_step_are_found_unless_stairs_begin_there(self):
        gap = self.faults(self.main, slab("Side", 30, -120, 400, 120))
        self.assertTrue(any(f.startswith("hole") for f in gap), gap)
        high = slab("Side", 0, -120, 400, 120, z=4)
        step = self.faults(self.main, high)
        self.assertTrue(any(f.startswith("step: 4.0 cm") for f in step), step)
        self.assertEqual(self.faults(self.main, high, height=3), [])

    def test_a_strip_laid_over_the_main_walk_is_found(self):
        over = slab("Side", -100, -120, 400, 120, z=0.1, color=(208, 195, 170))
        found = self.faults(self.main, over)
        self.assertTrue(any(f.startswith("stacked: Main / Side") for f in found), found)

    def test_kerbs_may_follow_a_way_but_never_enter_or_cross_another(self):
        edges = [
            slab("Edge", 0, y, 400, y + 6, z=0.5, color=CEDAR) for y in (-120, 114)
        ]
        self.assertEqual(self.faults(self.main, self.side, *edges), [])
        inside = slab("Edge", -150, 108, 400, 114, z=0.5, color=CEDAR)
        found = self.faults(self.main, self.side, inside)
        self.assertIn("kerb: the edge of one way lies inside the other", found)
        across = slab("Edge", -6, -200, 0, 200, z=0.5, color=CEDAR)
        found = self.faults(self.main, self.side, across)
        self.assertTrue(any(f.startswith("kerb: runs across") for f in found), found)

    def test_an_object_in_the_way_is_found(self):
        lamp = slab("Lamp", 40, -20, 80, 20, z=90, color=(30, 30, 30))
        found = self.faults(self.main, self.side, lamp)
        self.assertIn("object: Lamp stands in the way", found)

    def test_a_district_without_marks_is_no_pass(self):
        write(self.root, "circuit", self.main)
        write(self.root, "campus", self.side)
        with self.assertRaisesRegex(ValueError, "no marked joints"):
            jointcheck.check(self.root, ("circuit",))


if __name__ == "__main__":
    unittest.main()
