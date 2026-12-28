"""The joint audit on tiny synthetic crossings. No Blender or game files needed."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from Tests.test_meshcheck import geometry, write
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

    def faults(self, *pieces, height=2, turn=0.0, width=2.4, deck=None):
        """A main walk along Y ends at x = 0, where a side walk leaves along X."""
        # The exporter mirrors Y, which turns the rotation the other way.
        spin = [0, 0, -math.sin(turn / 2), math.cos(turn / 2)]
        mark = {"t": [0, 0, 0, *spin, 1.5, 1.5, 1], "w": width, "h": height}
        write(self.root, "circuit", *pieces, anchors={"Joint Side at main": mark})
        write(self.root, "campus", slab("Hall", 9000, 9000, 9100, 9100))
        write(self.root, "kestrel", deck or slab("Pad", 9000, 9000, 9100, 9100))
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

    def test_the_way_to_a_flight_of_stairs_is_still_checked(self):
        high = slab("Side", 0, -120, 400, 120, z=15)
        for name, main in (
            ("hole", slab("Main", -60, -400, 0, 400)),
            ("step", slab("Main", -400, -400, -80, 400)),
        ):
            more = [slab("Rest", -80, -400, 0, 400, z=5)] if name == "step" else []
            found = self.faults(main, high, *more, height=3)
            self.assertTrue(any(f.startswith(name) for f in found), found)
        post = slab("Post", -80, -20, -60, 20, z=90)
        self.assertIn(
            "object: Post stands in the way",
            self.faults(self.main, high, post, height=3),
        )

    def test_a_step_that_crosses_the_way_at_an_angle_is_found(self):
        for degrees in range(-40, 41, 5):
            lean = 400 * math.tan(math.radians(degrees))
            low = [(-400, 400), (-400, -400), (60 - lean, -400), (60 + lean, 400)]
            high = [(60 + lean, 400), (60 - lean, -400), (900, -400), (900, 400)]
            parts = []
            for name, ring, z in (("Low", low, 0), ("High", high, 4)):
                a, b, c, d = ((x, -y, z) for x, y in ring)
                parts.append(geometry(name, [(a, b, c), (a, c, d)], color=STONE))
            found = self.faults(*parts)
            self.assertTrue(
                any(f.startswith("step: 4.0 cm") for f in found), (degrees, found)
            )

    def test_the_whole_width_of_a_road_is_checked(self):
        wide = slab("Side", 0, -400, 400, 400)
        self.assertEqual(self.faults(self.main, wide, width=8), [])
        low = slab("Side", 0, -400, 400, 180), slab("Low", 0, 180, 400, 400, z=-10)
        found = self.faults(self.main, *low, width=8)
        self.assertTrue(any("ledge" in f for f in found), found)

    def test_the_mark_turns_with_its_way(self):
        north = slab("Side", -120, 0, 120, 400)
        south = slab("Main", -400, -400, 400, 0)
        self.assertEqual(self.faults(south, north, turn=math.pi / 2), [])
        self.assertTrue(self.faults(south, north, turn=-math.pi / 2 + 0.6))

    def test_narrow_faults_are_found_but_board_gaps_are_not(self):
        boards = [slab("Deck", x, -120, x + 19, 120) for x in range(0, 400, 20)]
        self.assertEqual(self.faults(self.main, *boards), [])
        gap = self.faults(self.main, slab("Side", 9, -120, 400, 120))
        self.assertTrue(
            any(f.startswith("step") or f.startswith("hole") for f in gap), gap
        )
        lip = self.faults(self.main, self.side, slab("Lip", 50, -130, 54, 130, z=5))
        self.assertTrue(any(f.startswith("step: 5.0 cm") for f in lip), lip)
        ledge = self.faults(
            self.main, slab("Side", 0, -120, 400, 0), slab("Low", 0, 0, 400, 120, z=-6)
        )
        self.assertTrue(any("ledge" in f for f in ledge), ledge)

    def test_a_wall_and_a_post_are_found(self):
        wall = geometry(
            "Wall",
            [
                ((90, -200, -10), (90, 200, -10), (90, 200, 300)),
                ((90, -200, -10), (90, 200, 300), (90, -200, 300)),
            ],
        )
        self.assertIn(
            "object: Wall stands in the way", self.faults(self.main, self.side, wall)
        )
        post = geometry(
            "Post",
            [
                ((90, 10, 0), (90, 20, 0), (90, 20, 90)),
                ((90, 10, 0), (90, 20, 90), (90, 10, 90)),
            ],
        )
        self.assertIn(
            "object: Post stands in the way", self.faults(self.main, self.side, post)
        )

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

    def test_a_leg_of_the_landing_deck_is_found_where_the_game_puts_it(self):
        x, y, z = (100 * value for value in jointcheck.PLACES["kestrel"])
        foot = [
            ((90 - x, -y, -z), (90 - x, 40 - y, -z), (90 - x, 40 - y, 150 - z)),
            ((90 - x, -y, -z), (90 - x, 40 - y, 150 - z), (90 - x, -y, 150 - z)),
        ]
        mirrored = [tuple((a, -b, c) for a, b, c in triangle) for triangle in foot]
        found = self.faults(self.main, self.side, deck=geometry("Leg", mirrored))
        self.assertIn("object: Leg stands in the way", found)

    def test_a_district_without_marks_is_no_pass(self):
        write(self.root, "circuit", self.main)
        write(self.root, "campus", self.side)
        with self.assertRaisesRegex(ValueError, "no marked joints"):
            jointcheck.check(self.root, ("circuit",))


if __name__ == "__main__":
    unittest.main()
