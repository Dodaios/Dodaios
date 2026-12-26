"""Functional model inbox tests. Only synthetic, self-contained files."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from station.delivery import Shelf, catalogue_busy
from station.objects import ModelError

SAMPLE = b"o Road_Test\nv 0 0 0\nv 1 0 0\nv 0 1 1\nf 1 2 3\n"


class GalleryTests(unittest.TestCase):
    def setUp(self):
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        self.root = Path(cache.name)
        self.p = Shelf(self.root)

    def test_delivery_waits_for_stable_file_and_never_takes_source(self):
        src = self.p.tray / "personal name.obj"
        src.write_bytes(SAMPLE[:-10])
        self.assertIsNone(self.p.collect())
        src.write_bytes(SAMPLE)
        self.assertIsNone(self.p.collect())
        result = self.p.collect()
        self.assertTrue(result["delivered"])
        self.assertEqual(result["triangles"], 1)
        self.assertEqual(src.read_bytes(), SAMPLE)
        self.assertIsNone(self.p.collect())
        text = self.p.index.read_text()
        self.assertNotIn("personal name", text)
        self.assertNotIn("Road_Test", text)
        self.assertNotIn(self.root.name, text)
        self.assertEqual(len(list(self.p.home.glob("*.cny"))), 1)
        self.assertIsNone(Shelf(self.root).collect())

    def test_verified_choice_persists_across_sessions(self):
        m1 = self.p.receive(SAMPLE, "obj")
        m2 = self.p.receive(SAMPLE.replace(b"1 0 0", b"2 0 0"), "obj")
        self.assertNotEqual(m1["id"], m2["id"])
        self.assertEqual(len(self.p.records), 2)
        q = Shelf(self.root)
        self.assertEqual(q.choose(q.latest), m2)
        self.assertEqual(q.choose(m1["id"]), m1)
        self.assertEqual(Shelf(self.root).latest, m1["id"])
        self.assertEqual(self.p.receive(SAMPLE, "obj")["id"], m1["id"])
        self.assertEqual(len(self.p.records), 2)
        q.choose("")
        self.assertEqual(Shelf(self.root).latest, "")

    def test_malformed_upload_and_non_models_never_appear(self):
        (self.p.tray / "unknown.py").write_bytes(SAMPLE)
        (self.p.tray / ".edit.obj").write_bytes(SAMPLE)
        self.assertIsNone(self.p.collect())
        self.assertIsNone(self.p.collect())
        (self.p.tray / "absent.obj").write_bytes(b"mtllib ../../not-a-material\n")
        self.assertIsNone(self.p.collect())
        self.assertEqual(self.p.collect(), {"error": "invalid_model"})
        self.assertIsNone(self.p.collect())
        self.assertEqual(self.p.records, [])
        with self.assertRaises(ModelError):
            self.p.receive(b"invalid", "glb")

    def test_transient_windows_catalogue_lock_keeps_one_consistent_choice(self):
        first = self.p.receive(SAMPLE, "obj")
        second = self.p.receive(SAMPLE.replace(b"1 0 0", b"3 0 0"), "obj")
        denied = PermissionError("locked")
        denied.winerror = 5
        replace = Path.replace
        calls = []

        def eventually(source, target):
            calls.append(target)
            if len(calls) <= 2:
                raise denied
            return replace(source, target)

        with patch.object(Path, "replace", eventually):
            self.assertEqual(self.p.choose(first["id"]), first)
        self.assertEqual(calls, [self.p.index] * 3)
        self.assertEqual(Shelf(self.root).latest, first["id"])
        with patch.object(Path, "replace", side_effect=denied) as write:
            with self.assertRaises(PermissionError):
                self.p.choose(second["id"])
        self.assertEqual(write.call_count, 5)
        self.assertEqual(Shelf(self.root).latest, self.p.latest)
        self.assertEqual(self.p.latest, first["id"])
        self.assertFalse(any(self.p.home.glob(".model-*")))

    def test_catalogue_changed_during_retry_is_preserved(self):
        first = self.p.receive(SAMPLE, "obj")
        error = PermissionError("catalogue in use")
        error.winerror = 32

        def intervene(source, target):
            target.write_bytes(b"changed by another process")
            raise error

        with patch.object(Path, "replace", intervene):
            with self.assertRaisesRegex(OSError, "changed before publication"):
                self.p.choose("")
        self.assertEqual(self.p.index.read_bytes(), b"changed by another process")
        self.assertEqual(self.p.latest, first["id"])

    def test_choice_rechecks_the_verified_mesh_before_each_retry(self):
        denied = PermissionError("locked")
        denied.winerror = 32
        for change in ("removed", "linked", "resized", "modified", "replaced"):
            with self.subTest(change=change):
                shelf = Shelf(self.root / change)
                chosen = shelf.receive(SAMPLE, "obj")
                current = shelf.receive(SAMPLE.replace(b"1 0 0", b"2 0 0"), "obj")
                mesh = shelf.home / (chosen["id"] + ".cny")
                catalogue = shelf.index.read_bytes()
                before = mesh.stat()

                def intervene(delay):
                    if change == "removed":
                        mesh.unlink()
                    elif change == "linked":
                        os.link(mesh, self.root / "alias.cny")
                    elif change == "modified":
                        os.utime(
                            mesh, ns=(before.st_atime_ns, before.st_mtime_ns + 10**9)
                        )
                    else:
                        if change == "replaced":
                            replica = self.root / "replica.cny"
                            replica.write_bytes(mesh.read_bytes())
                            os.replace(replica, mesh)
                        else:
                            mesh.write_bytes(b"short")
                        os.utime(mesh, ns=(before.st_atime_ns, before.st_mtime_ns))

                with (
                    patch.object(Path, "replace", side_effect=denied) as write,
                    patch("station.delivery.time.sleep", side_effect=intervene),
                    self.assertRaisesRegex(OSError, "changed before publication"),
                ):
                    shelf.choose(chosen["id"])
                write.assert_called_once()
                self.assertEqual(shelf.latest, current["id"])
                self.assertEqual(shelf.index.read_bytes(), catalogue)
                self.assertFalse(any(shelf.home.glob(".model-*")))

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
    def test_replaced_new_mesh_survives_rollback_after_a_real_sharing_denial(self):
        current = self.p.receive(SAMPLE, "obj")
        existing = self.p.home / (current["id"] + ".cny")
        catalogue = self.p.index.read_bytes()
        replacement = self.root / "replacement.cny"
        replacement.write_bytes(b"other writer")
        changed = []

        def intervene(error):
            self.assertTrue(catalogue_busy(error))
            reader.close()
            (mesh,) = set(self.p.home.glob("*.cny")) - {existing}
            os.replace(replacement, mesh)
            changed.append(mesh)
            return True

        with (
            self.p.index.open("rb") as reader,
            patch("station.delivery.catalogue_busy", intervene),
            self.assertRaisesRegex(OSError, "changed before publication"),
        ):
            self.p.receive(SAMPLE.replace(b"1 0 0", b"2 0 0"), "obj")
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].read_bytes(), b"other writer")
        self.assertEqual(self.p.index.read_bytes(), catalogue)
        self.assertEqual(self.p.records, [current])
        self.assertEqual(self.p.latest, current["id"])
        self.assertFalse(any(self.p.home.glob(".model-*")))

    def test_catalogue_stamp_distinguishes_missing_and_unsafe_paths(self):
        self.assertIsNone(self.p.catalogue_stamp())
        self.assertFalse(self.p.home.exists())
        self.p.home.write_bytes(b"not a directory")
        with self.assertRaises(OSError):
            self.p.catalogue_stamp()
        self.p.home.unlink()
        self.p.home.mkdir()
        self.assertIsNone(self.p.catalogue_stamp())
        self.p.index.write_bytes(b"{}")
        self.assertIsNotNone(self.p.catalogue_stamp())
        os.link(self.p.index, self.root / "other.json")
        with self.assertRaises(OSError):
            self.p.catalogue_stamp()

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
    def test_windows_reader_can_release_a_real_catalogue_during_publication(self):
        chosen = self.p.receive(SAMPLE, "obj")
        self.p.receive(SAMPLE.replace(b"1 0 0", b"2 0 0"), "obj")
        blocked = threading.Event()

        def observe(error):
            busy = catalogue_busy(error)
            if busy:
                blocked.set()
            return busy

        # Keep a real handle open across the first filesystem operation.
        # Observe the OS error without replacing the writer or its clock.
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch("station.delivery.catalogue_busy", observe),
        ):
            with self.p.index.open("rb"):
                result = pool.submit(self.p.choose, chosen["id"])
                self.assertTrue(blocked.wait(5))
            self.assertEqual(result.result(timeout=5), chosen)
        self.assertEqual(Shelf(self.root).latest, chosen["id"])
        self.assertEqual(len(self.p.records), 2)

    def test_failed_incoming_persistence_does_not_consume_the_file(self):
        path = self.p.tray / "exhibit.obj"
        path.write_bytes(SAMPLE)
        self.assertIsNone(self.p.collect())
        with patch.object(Path, "replace", side_effect=OSError("disk full")) as write:
            self.assertIsNone(self.p.collect())
        self.assertEqual(write.call_count, 1)
        self.assertFalse(self.p.records)
        self.assertEqual(self.p.collect()["triangles"], 1)
        self.assertIsNone(self.p.collect())
        self.assertEqual(path.read_bytes(), SAMPLE)

    def test_delivered_page_uses_only_visible_text_and_does_not_change_models(self):
        model = self.p.receive(SAMPLE, "obj")
        src = self.p.tray / "index.html"
        src.write_text(
            "<h1>The courtyard</h1><script>doNotRun()</script>", encoding="utf-8"
        )
        self.assertIsNone(self.p.collect())
        output = self.p.collect()
        self.assertEqual(output["site"]["heading"], "The courtyard")
        self.assertNotIn("doNotRun", str(output))
        self.assertNotIn("The courtyard", self.p.index.read_text())
        self.assertEqual(self.p.latest, model["id"])
        self.assertIsNone(self.p.collect())
        self.assertTrue(src.exists())

    def test_untrusted_or_changed_cache_is_not_loaded(self):
        m = self.p.receive(SAMPLE, "obj")
        target = self.p.home / (m["id"] + ".cny")
        initial = target.read_bytes()
        target.write_bytes(initial[:-1] + bytes([255 - initial[-1]]))
        self.assertIsNone(self.p.choose(m["id"]))
        self.assertIsNone(self.p.choose("../other"))
        self.assertIsNone(self.p.choose("a" * 24))
        self.assertNotEqual(self.p.receive(SAMPLE, "obj")["id"], m["id"])
        self.assertNotEqual(target.read_bytes(), initial)
        self.p.index.write_text(json.dumps({"items": [{"id": "../../private"}]}))
        self.assertEqual(Shelf(self.root).records, [])

    def test_unreadable_catalogue_is_retained(self):
        self.p.home.mkdir(exist_ok=True)
        self.p.index.write_text("{", encoding="utf-8")
        other = Shelf(self.root)
        self.assertTrue(other.error)
        with self.assertRaises(OSError):
            other.receive(SAMPLE, "obj")
        self.assertEqual(self.p.index.read_text(), "{")


class ModelStagingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.shelf = Shelf(self.root)

    async def test_cancelled_conversion_drains_the_worker_before_cleanup(self):
        started, release, completed = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        prepare = self.shelf._prepare

        def delayed(*args):
            started.set()
            if not release.wait(5):
                raise AssertionError("Model import stalled")
            pending = prepare(*args)
            completed.set()
            return pending

        async def convert():
            async with self.shelf.stage(SAMPLE, "obj"):
                self.fail("A cancelled conversion cannot reach commit")

        with patch.object(self.shelf, "_prepare", side_effect=delayed):
            task = asyncio.create_task(convert())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                await asyncio.sleep(0)
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(completed.is_set())
        self.assertFalse(self.shelf.records)
        self.assertEqual(list(self.root.iterdir()), [self.shelf.tray])

    async def test_failed_catalogue_switch_rolls_back_only_the_prepared_mesh(self):
        first = self.shelf.receive(SAMPLE, "obj")
        previous = {p.name: p.read_bytes() for p in self.shelf.home.iterdir()}
        changed = SAMPLE.replace(b"1 0 0", b"2 0 0")
        async with self.shelf.stage(changed, "obj") as pending:
            with patch.object(Path, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    self.shelf.commit(pending)
        self.assertEqual(
            {p.name: p.read_bytes() for p in self.shelf.home.iterdir()}, previous
        )
        self.assertEqual(self.shelf.records, [first])
        self.assertEqual(Shelf(self.root).latest, first["id"])

    async def test_live_retry_cannot_overwrite_a_new_catalogue_after_denial(self):
        expected = self.shelf.catalogue_stamp()
        self.assertIsNone(expected)
        denied = PermissionError("locked")
        denied.winerror = 32
        async with self.shelf.stage(SAMPLE, "obj") as pending:
            with (
                patch.object(Path, "replace", side_effect=denied) as write,
                patch("station.delivery.time.sleep") as wait,
                self.assertRaises(PermissionError),
            ):
                self.shelf.commit(pending, expected_catalogue=expected)
            write.assert_called_once()
            wait.assert_not_called()
        self.assertFalse(any(self.shelf.home.iterdir()))
        other = Shelf(self.root)
        other.receive(SAMPLE.replace(b"1 0 0", b"2 0 0"), "obj")
        previous = {p.name: p.read_bytes() for p in other.home.iterdir()}
        async with self.shelf.stage(SAMPLE, "obj") as pending:
            with self.assertRaisesRegex(OSError, "changed before publication"):
                self.shelf.commit(pending, expected_catalogue=expected)
        self.assertEqual(
            {p.name: p.read_bytes() for p in other.home.iterdir()}, previous
        )
        self.assertFalse(self.shelf.records)
        self.assertEqual(self.shelf.latest, "")

    async def test_cached_choice_refuses_a_replaced_catalogue_with_matching_metadata(
        self,
    ):
        self.shelf.receive(SAMPLE, "obj")
        current = self.shelf.receive(SAMPLE.replace(b"1 0 0", b"2 0 0"), "obj")
        expected = self.shelf.catalogue_stamp()
        index = self.shelf.index
        before = index.stat()
        replica = self.root / "replica.json"
        replica.write_bytes(index.read_bytes())
        os.utime(replica, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replica, index)
        changed = self.shelf.catalogue_stamp()
        self.assertNotEqual(expected, changed)
        async with self.shelf.stage(SAMPLE, "obj") as pending:
            self.assertIsNone(pending.mesh)
            with self.assertRaisesRegex(OSError, "changed before publication"):
                self.shelf.commit(pending, expected_catalogue=expected)
        self.assertEqual(self.shelf.catalogue_stamp(), changed)
        self.assertEqual(self.shelf.latest, current["id"])

    async def test_cached_choice_is_only_applied_at_commit(self):
        first = self.shelf.receive(SAMPLE, "obj")
        second = self.shelf.receive(SAMPLE.replace(b"1 0 0", b"3 0 0"), "obj")
        async with self.shelf.stage(SAMPLE, "obj") as pending:
            self.assertIsNone(pending.mesh)
            self.assertEqual(self.shelf.latest, second["id"])
            self.assertEqual(Shelf(self.root).latest, second["id"])
            self.assertEqual(self.shelf.commit(pending), first)
        self.assertEqual(Shelf(self.root).latest, first["id"])
        self.assertEqual(len(self.shelf.records), 2)


if __name__ == "__main__":
    unittest.main()
