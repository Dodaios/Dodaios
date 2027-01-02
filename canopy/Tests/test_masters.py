"""An artist's current scene takes priority over a procedural rebuild."""

import tempfile
import unittest
from pathlib import Path

from Tools.restore_masters import restore


class EditableSceneTests(unittest.TestCase):
    def test_existing_scene_is_not_opened_or_replaced(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            current = folder / "Redwood.blend"
            current.write_bytes(b"artist work")
            restore("unavailable-blender", folder, ["Redwood"])
            self.assertEqual(current.read_bytes(), b"artist work")

    def test_unknown_district_is_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "Masters"
            with self.assertRaises(ValueError):
                restore("unavailable-blender", target, ["../Scene"])
            self.assertFalse(target.exists())

    def test_unavailable_builder_leaves_no_partial_workspace(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            with self.assertRaises(OSError):
                restore(str(folder / "absent-program"), folder, ["Mesa"])
            self.assertEqual(list(folder.iterdir()), [])
