"""Source texture tests run without the editor or a graphics device."""

import unittest

import numpy as np
from Tools.relief import field


class ReliefTests(unittest.TestCase):
    def test_linear_maps_have_distinct_repeatable_height_and_roughness(self):
        for wood in (True, False):
            with self.subTest(wood=wood):
                pixels = field(512, wood)
                self.assertEqual(pixels.shape, (512, 512, 4))
                self.assertEqual(pixels.dtype, np.uint8)
                np.testing.assert_array_equal(pixels, field(512, wood))
                self.assertTrue((pixels.std(axis=(0, 1)) > 4).all())
                # A non-neutral mean slope would bias the lighting of distant mips.
                np.testing.assert_allclose(pixels[:, :, 1:3].mean(axis=(0, 1)), 127.5, atol=1)
                for axis in (0, 1):
                    delta = np.diff(pixels.astype(np.float32), axis=axis)
                    seam = pixels.take(0, axis).astype(np.float32) - pixels.take(-1, axis)
                    self.assertLess(float(np.abs(seam).mean()), float(np.abs(delta).mean()) * 1.5)
                if wood:
                    self.assertGreater(pixels[:, :, 2].std(), 2 * pixels[:, :, 1].std())
