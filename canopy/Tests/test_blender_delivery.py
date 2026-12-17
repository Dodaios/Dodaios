"""Offline Canopy Link tests. Set CANOPY_BLENDER to add the Blender 5 round trip."""

from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

from station.delivery import Shelf
from station.objects import import_model
from Tools.BlenderLink import blender_delivery as link


def _single_triangle():
    batch = link._Primitive()
    batch.low, batch.high = [0, 0, -2], [1, 0, 0]
    for x, z in ((0, 0), (1, 0), (0, -2)):
        batch.data.extend(struct.pack("<6f", x, 0, z, 0, 1, 0))
    return link._encode({(0.9, 0.24, 0.06, 0.32, 0.5): batch})


def _picture():
    buffer = BytesIO()
    Image.new("RGBA", (16, 8), (44, 141, 112, 200)).save(buffer, "PNG")
    return buffer.getvalue()


class PublicationTests(unittest.TestCase):
    def setUp(self):
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        self.root = Path(cache.name).resolve()
        self.station = self.root / "Dodaios" / "Canopy"
        self.shelf = Shelf(self.station)

    def test_only_completed_files_are_visible_and_attested(self):
        for kind, blob in (("glb", _single_triangle()), ("png", _picture())):
            with self.subTest(kind=kind):

                def publish(path):
                    self.assertTrue(path.name.startswith("."))
                    self.assertTrue(path.parent.name.startswith("."))
                    self.assertEqual(path.parent.parent, self.shelf.tray)
                    path.write_bytes(blob)
                    self.assertIsNone(self.shelf.collect())
                    self.assertIsNone(self.shelf.collect())

                output = StringIO()
                with (
                    patch.dict(os.environ, LOCALAPPDATA=str(self.root)),
                    redirect_stdout(output),
                ):
                    path = link._publish(None, kind, publish)
                self.assertEqual(path.parent, self.shelf.tray)
                self.assertRegex(path.name, rf"^[0-9a-f]{{32}}\.{kind}$")
                self.assertEqual(path.read_bytes(), blob)
                self.assertEqual(path.stat().st_nlink, 1)
                self.assertFalse(any(self.shelf.tray.glob(".*")))
                self.assertEqual(
                    output.getvalue(),
                    f"CANOPY_EXPORT {path.name} {hashlib.sha256(blob).hexdigest()}\n",
                )
                self.assertIsNone(self.shelf.collect())
                item = self.shelf.collect()
                if kind == "glb":
                    self.assertTrue(item["delivered"])
                    self.assertEqual(item["triangles"], 1)
                    self.assertEqual(item["length"], 4)
                else:
                    self.assertEqual(item["print"]["width"], 16)
                self.assertIsNone(self.shelf.collect())

    def test_collision_never_overwrites_or_issues_a_receipt(self):
        name = "a" * 32
        path = self.shelf.tray / (name + ".glb")
        path.write_bytes(b"existing")
        capture = StringIO()
        with (
            patch.object(link.secrets, "token_hex", return_value=name),
            redirect_stdout(capture),
            self.assertRaises(FileExistsError),
        ):
            link._publish(
                self.station, "glb", lambda file: file.write_bytes(_single_triangle())
            )
        self.assertEqual(capture.getvalue(), "")
        self.assertEqual(list(self.shelf.tray.iterdir()), [path])
        self.assertEqual(path.read_bytes(), b"existing")

    def test_no_missing_remote_relative_or_parent_paths(self):
        def forbidden(_):
            self.fail("An unverified inbox must not call the writer")

        for root in (
            self.root / "absent",
            self.root / "Dodaios" / ".." / "Dodaios" / "Canopy",
            Path("relative"),
            Path("//host/share"),
            Path(r"\\host\share"),
        ):
            with self.subTest(root=root), self.assertRaises(ValueError):
                link._publish(root, "png", forbidden)
        self.assertFalse((self.root / "absent").exists())

    def test_rejects_directory_links_in_the_parent_chain(self):
        alias = self.root / "alias"
        if os.name == "nt":
            # Junctions need no developer-mode symlink permission on Windows.
            import _winapi

            _winapi.CreateJunction(str(self.root / "Dodaios"), str(alias))
        else:
            alias.symlink_to(self.root / "Dodaios", target_is_directory=True)
        with self.assertRaises(ValueError):
            link._publish(alias / "Canopy", "png", self.fail)
        self.assertEqual(list(self.shelf.tray.iterdir()), [])

    def test_failed_writer_and_invalid_images_do_not_publish(self):
        def fail(path):
            path.write_bytes(b"partial")
            raise RuntimeError("no finished render")

        invalid = (
            b"",
            b"not a png" * 4,
            _picture()[:16] + struct.pack(">II", 7000, 7000),
            _picture()[:16] + struct.pack(">II", 1, 1024),
        )
        capture = StringIO()
        with redirect_stdout(capture):
            with self.assertRaises(RuntimeError):
                link._publish(self.station, "png", fail)
            for blob in invalid:
                with self.assertRaises(ValueError):
                    link._publish(
                        self.station, "png", lambda file: file.write_bytes(blob)
                    )
            with patch.dict(link._CAPS, png=8), self.assertRaises(ValueError):
                link._publish(
                    self.station, "png", lambda file: file.write_bytes(_picture())
                )
        self.assertEqual(capture.getvalue(), "")
        self.assertEqual(list(self.shelf.tray.iterdir()), [])

    def test_shared_or_changed_staging_file_is_refused(self):
        existing = self.root / "untouched.png"
        existing.write_bytes(_picture())
        with self.assertRaises(ValueError):
            link._publish(self.station, "png", lambda file: os.link(existing, file))
        self.assertEqual(existing.read_bytes(), _picture())
        self.assertEqual(existing.stat().st_nlink, 1)
        self.assertEqual(list(self.shelf.tray.iterdir()), [])

    def test_installable_archive_is_deterministic_and_self_contained(self):
        first = link.build_package(self.root / "one.zip")
        second = link.build_package(self.root / "two.zip")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with zipfile.ZipFile(first) as package:
            self.assertEqual(
                set(package.namelist()),
                {
                    "blender_manifest.toml",
                    "blender_delivery.py",
                    "__init__.py",
                },
            )
            manifest = tomllib.loads(package.read("blender_manifest.toml").decode())
            self.assertEqual(manifest["id"], "canopy_link")
            self.assertEqual(set(manifest["permissions"]), {"files"})
        with self.assertRaises(FileExistsError):
            link.build_package(first)


# This optional test runs in a virgin Blender process. Only the test geometry and
# the inert 96 x 64 fixture cross the private, temporary station boundary.
_BLENDER_SCRIPT = """
import bpy
import os
from pathlib import Path
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[-1])
import canopy_link as BlenderLink
from canopy_link import blender_delivery as link
base = Path(sys.argv[-1])
os.environ['LOCALAPPDATA'] = str(base)
tray = base / 'Dodaios' / 'Canopy' / 'Incoming'
assert tray.is_dir()
BlenderLink.register()
cube = bpy.context.active_object
cube.name = 'private source label'
cube.scale = (-0.5, 1.0, 0.25)
cube.location = (0.25, 0.5, 0.125)
modifier = cube.modifiers.new('copies', 'ARRAY')
modifier.count = 2
modifier.relative_offset_displace = (0, 1.5, 0)
warm = bpy.data.materials.new('private finish')
warm.use_nodes = True
shader = warm.node_tree.nodes.get('Principled BSDF')
shader.inputs['Base Color'].default_value = (0.81, 0.25, 0.0625, 1.0)
shader.inputs['Roughness'].default_value = 0.4
shader.inputs['Metallic'].default_value = 0.8
cool = bpy.data.materials.new('private finish 2')
cool.diffuse_color = (0.04, 0.64, 0.16, 1.0)
cube.data.materials.clear()
cube.data.materials.append(warm)
cube.data.materials.append(cool)
cube.data.polygons[0].material_index = 1
assert bpy.ops.canopy.send_selection() == {'FINISHED'}
assert len(list(tray.glob('*.glb'))) == 1
assert cube.select_get() and cube.modifiers[0].count == 2
assert list(tray.glob('*.png')) == []
for mode in ('empty', 'singular', 'limit'):
    cube.scale.x = 0 if mode == 'singular' else -0.5
    link.MAX_TRIANGLES = 20 if mode == 'limit' else 150000
    try:
        link.send_selection([] if mode == 'empty' else [cube])
    except ValueError:
        pass
    else:
        raise AssertionError('Expected validation failure: ' + mode)
link.MAX_TRIANGLES = 150000
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
if os.environ.get('CANOPY_REQUIRE_OPTIX') == '1':
    devices = bpy.context.preferences.addons['cycles'].preferences
    devices.compute_device_type = 'OPTIX'
    devices.refresh_devices()
    for device in devices.devices:
        device.use = device.type == 'OPTIX'
    assert any(d.use for d in devices.devices)
    scene.cycles.device = 'GPU'
else:
    scene.cycles.device = 'CPU'
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = 96
scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
options = scene.render.image_settings
options.file_format = 'JPEG'
options.compression = 42
scene.render.use_stamp = True
def state():
    return (options.file_format, options.compression, options.color_mode,
            options.color_depth, scene.render.use_stamp, scene.render.filepath)
before = state()
bpy.ops.render.render()
assert not list(tray.glob('*.png'))
assert bpy.ops.canopy.send_render() == {'FINISHED'}
assert state() == before
BlenderLink.unregister()
assert len(list(tray.iterdir())) == 2
"""


@unittest.skipUnless(
    os.environ.get("CANOPY_BLENDER"), "Set CANOPY_BLENDER for Blender 5"
)
class BlenderIntegrationTests(unittest.TestCase):
    def run_blender(self, *args):
        run = subprocess.run(
            [
                os.environ["CANOPY_BLENDER"],
                "--background",
                "--threads",
                "2",
                "--factory-startup",
                "--python-exit-code",
                "1",
                *args,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=120,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return run.stdout

    def test_commission_models_fit_the_station_without_fallbacks(self):
        generator = Path(__file__).resolve().parents[1] / "Art" / "commission.py"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            self.run_blender(
                "--python", str(generator), "--", "--out", str(root), "--save"
            )
            self.assertEqual(
                {p.name for p in root.iterdir()},
                {"Solstice.glb", "Fernhouse.glb", "Skimmer.glb", "Redwood.blend"},
            )
            layouts = set()
            for path in root.glob("*.glb"):
                with self.subTest(model=path.stem):
                    model = import_model(
                        path.read_bytes(), "glb", path.with_suffix(".cny")
                    )
                    self.assertLessEqual(model["triangles"], 150_000)
                    self.assertGreaterEqual(model["materials"], 10)
                    self.assertEqual(model["skipped"], 0)
                    self.assertFalse(model["fallback"])
                    self.assertFalse(model["textures_ignored"])
                    self.assertFalse(model["alpha_ignored"])
                    size = model["width"], model["length"], model["height"]
                    self.assertTrue(
                        all(0 < dim <= cap for dim, cap in zip(size, (2, 4.78, 1.65)))
                    )
                    layouts.add(size)
            self.assertEqual(len(layouts), 3)

    def test_real_extension_geometry_and_print_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            shelf = Shelf(root / "Dodaios" / "Canopy")
            with zipfile.ZipFile(link.build_package(root / "edition.zip")) as package:
                package.extractall(root / "canopy_link")
            output = self.run_blender("--python-expr", _BLENDER_SCRIPT, "--", str(root))
            receipts = re.findall(
                r"^CANOPY_EXPORT ([a-f0-9]{32}\.(?:png|glb)) ([a-f0-9]{64})$",
                output,
                flags=re.MULTILINE,
            )
            self.assertEqual(len(receipts), 2)
            for filename, digest in receipts:
                blob = (shelf.tray / filename).read_bytes()
                self.assertEqual(hashlib.sha256(blob).hexdigest(), digest)
                if filename.endswith(".glb"):
                    self.check_glb(blob)
            self.assertIsNone(shelf.collect())
            jobs = [shelf.collect(), shelf.collect()]
            model = next(row for row in jobs if "triangles" in row)
            image = next(row["print"] for row in jobs if "print" in row)
            self.assertEqual(model["triangles"], 24)
            self.assertEqual(model["materials"], 2)
            self.assertFalse(model["fallback"])
            self.assertEqual(model["skipped"], 0)
            self.assertAlmostEqual(model["length"] / model["width"], 5)
            self.assertAlmostEqual(model["width"] / model["height"], 2)
            self.assertEqual((image["width"], image["height"]), (96, 64))
            self.assertTrue(shelf.prints.verified(image["id"]))

    def check_glb(self, blob):
        length = struct.unpack_from("<I", blob, 12)[0]
        doc = json.loads(blob[20 : 20 + length])
        self.assertNotIn(b"private", blob)
        self.assertNotIn(b'"uri"', blob)
        self.assertNotIn("extensionsRequired", doc)
        colors = [m["pbrMetallicRoughness"] for m in doc["materials"]]
        surface = max(colors, key=lambda p: p["baseColorFactor"][0])
        self.assertAlmostEqual(surface["baseColorFactor"][0], 0.81)
        self.assertAlmostEqual(surface["metallicFactor"], 0.8)
        self.assertAlmostEqual(surface["roughnessFactor"], 0.4)
        # Reversed triangle order after a mirror must agree with the split normals.
        for start in range(28 + length, len(blob), 72):
            a, b, c = struct.iter_unpack("<6f", blob[start : start + 72])
            u = [b[i] - a[i] for i in range(3)]
            v = [c[i] - a[i] for i in range(3)]
            signed = sum(
                a[3 + i]
                * (u[(i + 1) % 3] * v[(i + 2) % 3] - u[(i + 2) % 3] * v[(i + 1) % 3])
                for i in range(3)
            )
            self.assertGreater(signed, 0)


if __name__ == "__main__":
    unittest.main()
