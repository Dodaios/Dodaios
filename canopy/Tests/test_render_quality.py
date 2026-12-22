"""Verify that a full-resolution, high-contrast frame alone cannot pass visual parity."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
from Tools.qualify_native import (
    MATERIALS,
    appearance,
    compare_windows,
    request_exit,
    verify_profiles,
    verify_renderer,
)


class RenderQualityTests(unittest.TestCase):
    def test_shutdown_waits_only_for_an_active_package_operation(self):
        http = Mock()
        http.post.side_effect = [
            SimpleNamespace(ok=False, status=409),
            SimpleNamespace(ok=True, status=200),
            SimpleNamespace(ok=False, status=403),
        ]
        with patch("Tools.qualify_native.time.sleep") as wait:
            request_exit(http, "test")
            with self.assertRaisesRegex(RuntimeError, "403"):
                request_exit(http, "test")
        wait.assert_called_once_with(1)
        self.assertEqual(http.post.call_count, 3)

    def test_shader_evidence_is_required_for_every_renderer(self):
        complete = f"Canopy surfaces ready: {len(MATERIALS)} on METAL_SM6"
        paint = "Canopy entry: workstation paint confirmed"
        for line in (complete, paint, "Canopy missing surface River\n" + paint):
            with self.assertRaises(ValueError):
                verify_renderer(line)
        logs = complete + "\n" + paint
        verify_renderer(logs)
        with self.assertRaisesRegex(ValueError, "fallback"):
            verify_renderer(logs + "\nLogMaterial: Warning: Default Material will be used in game.")
        with self.assertRaisesRegex(ValueError, "marking overflow"):
            verify_renderer(
                logs + "\nLogRenderer: Warning: [VSM] Non-Nanite Marking Job Queue overflow."
            )
        with self.assertRaisesRegex(ValueError, "GPU fault"):
            verify_renderer(logs + "\nDevice 0 Removed: DXGI_ERROR_DEVICE_HUNG")

    def test_each_preset_has_its_expected_surface_inputs(self):
        base = (
            f"Canopy surfaces ready: {len(MATERIALS)} on METAL_SM6\nworkstation paint confirmed\n"
        )
        detail = "Canopy relief ready: timber 4096x4096, mineral 2048x2048\n"
        standard = [
            base + "Canopy graphics eco: Nanite=0",
            base + detail + "Canopy graphics balanced: Nanite=0",
            base + detail + "Canopy graphics ultra: Nanite=0",
        ]
        cinematic = (
            base + detail + "Canopy graphics cinematic: Nanite=1 virtual shadows=1 Lumen=1\n"
        )
        mesh = "\n".join(
            f"Canopy {name}: 2 Nanite meshes, 2 card sets, 2 distance fields"
            for name in ("campus", "loft", "redwood", "mesa")
        )
        verify_profiles([*standard, cinematic + mesh])
        verify_profiles([*standard, cinematic.replace("=1", "=0")])
        with self.assertRaisesRegex(ValueError, "profile"):
            verify_profiles(standard)
        with self.assertRaisesRegex(ValueError, "surface maps"):
            verify_profiles([*standard, cinematic.replace("4096", "256") + mesh])
        for missing in (
            "",
            mesh.splitlines()[0],
            mesh.replace("mesa: 2", "mesa: 0"),
            mesh + "\nCanopy reverting to runtime geometry for CP Eave",
        ):
            with self.assertRaisesRegex(ValueError, "architecture"):
                verify_profiles([*standard, cinematic + missing])
        for label in ("card sets", "distance fields"):
            partial = mesh.replace(f"2 {label}", f"1 {label}", 1)
            with self.assertRaisesRegex(ValueError, "Lumen"):
                verify_profiles([*standard, cinematic + partial])
            verify_profiles([*standard, cinematic.replace("Lumen=1", "Lumen=0") + partial])

    def test_unchanged_geometry_rejects_flat_or_discoloured_surfaces(self):
        y, x = np.indices((576, 1024))
        large_shapes = (x // 128 + y // 96) % 2 * 64 + 64
        texture = (x // 3 + y // 3) % 2 * 48 - 24
        pixels = np.repeat((large_shapes + texture)[:, :, None], 3, axis=2)

        def frame(rgb):
            return {
                "mode": "4k",
                "district": 0,
                "view": "home",
                "triangles": 111,
                "width": 3840,
                "height": 2160,
                "screenshot": "district.png",
                "appearance": appearance(Image.fromarray(rgb.astype(np.uint8))),
            }

        reference = {"platform": "Windows", "version": "1", "frames": [frame(pixels)]}
        compare_windows([frame(pixels + 2)], reference, "1")
        moving = pixels.copy()
        moving[:64, :64] = 220
        compare_windows([frame(moving)], reference, "1")
        for changed in (pixels - texture[:, :, None], pixels + [40, 0, 0]):
            self.assertGreater(changed.std(), 8)
            with self.assertRaisesRegex(ValueError, "surface detail"):
                compare_windows([frame(changed)], reference, "1")
        with self.assertRaisesRegex(ValueError, "triangles"):
            compare_windows([{**frame(pixels), "triangles": 23}], reference, "1")
        with self.assertRaisesRegex(ValueError, "Windows reference"):
            compare_windows([frame(pixels)], reference, "2")
        with self.assertRaises(ValueError):
            compare_windows([], reference, "1")
