"""Synthetic session receipts and isolated local production only."""

import hashlib
import os
import time
import struct
import tempfile
import unittest
from pathlib import Path

from station.delivery import Shelf
from station.impressions import Impressions, PrintError
from station.ledger import Checkpoints, checkpoint
from station.objects import import_model, ModelError
from station.outputs import Deliveries
from station.production import Production
from Tests import test_observation as fixtures
from Tests.test_photos import png

PIECE = "o shape\nv 0 0 0\nv 0 1 1\nv 1 0 0\nf 1 2 3\n"
TEXT_STL = b"""solid shell
facet normal 0 0 1
 outer loop
  vertex 0 0 0
  vertex 0 1 1
  vertex 1 0 0
 endloop
endfacet
endsolid shell
"""


def item(i, fmt="obj"):
    return {"id": f"{i:024x}", "format": fmt}


def progress(job, fraction, **extras):
    return {
        "ticket": job.ticket,
        "fraction": fraction,
        "complete": fraction >= 1,
        **extras,
    }


class WorkTests(unittest.TestCase):
    def setUp(self):
        self.line = Production()

    def test_native_four_k_stock_preserves_pixels_and_bounds_large_squares(self):
        import io
        from PIL import Image
        from station.impressions import STOCK_PIXELS, _stock

        for size in ((3840, 2160), (2160, 3840), (3050, 3050), (4500, 800)):
            with self.subTest(size=size):
                packed = io.BytesIO()
                with Image.new("RGB", size, (17, 81, 103)) as source:
                    source.save(packed, "PNG", compress_level=1)
                packet, width, height = _stock(packed.getvalue(), "png")
                self.assertLessEqual(width * height, STOCK_PIXELS)
                self.assertLessEqual(max(width, height), 3840)
                self.assertLess(abs(width / height - size[0] / size[1]), 0.01)
                self.assertEqual(len(packet), 12 + 4 * width * height)
                if 2160 in size:
                    self.assertEqual((width, height), size)
                    self.assertEqual(packet[12:16], bytes((103, 81, 17, 255)))
                del packet

    def test_three_simultaneous_distinct_prints_queue_and_completion(self):
        line = self.line
        for i in range(1, 5):
            self.assertTrue(line.model(item(i)))
        self.assertEqual([x.uid for x in line.bays], [item(i)["id"] for i in (1, 2, 3)])
        self.assertEqual(line.public()["queued"], 1)
        a, b, c = line.bays
        self.assertTrue(line.model(item(3)))
        self.assertIs(line.bays[2], c)
        self.assertFalse(line.example())
        self.assertFalse(
            line.report(
                {"bays": [progress(a, 0.4), progress(b, 0.8), progress(c, 0.24)]}
            )
        )
        self.assertFalse(line.finished)
        self.assertTrue(
            line.report({"bays": [progress(a, 0.1), progress(b, 1), progress(c, 0.25)]})
        )
        self.assertEqual(line.finished, [b])
        self.assertEqual(line.bays[1].uid, item(4)["id"])
        self.assertAlmostEqual(a.fraction, 0.4)
        self.assertFalse(line.report({"bays": [None, progress(b, 1), None]}))
        self.assertEqual(line.completed, 1)
        self.assertTrue(
            line.report(
                {"bays": [progress(a, 1), progress(line.bays[1], 1), progress(c, 1)]}
            )
        )
        self.assertEqual(line.completed, 4)
        self.assertEqual(len(line.finished), 3)
        self.assertTrue(all(x is None for x in line.bays))

    def test_right_screen_tracks_authorship_across_media_and_completion(self):
        line = self.line
        owner = dict(source="agent", owner="a" * 20, receipt="b" * 20)
        line.model(item(1), **owner, key="1" * 20)
        line.image(item(2, "png"), **owner, key="2" * 20)
        line.image(item(3, "jpg"), **owner, key="3" * 20)
        line.model(item(4), "manual")
        self.assertEqual(line.desk_products(), [line.paper.wire()])
        line.report({"bays": [progress(line.bays[0], 1), None, None]})
        self.assertEqual(line.desk_products(), [line.paper.wire()])
        line.report({"bays": [None] * 3, "paper": progress(line.paper, 1)})
        self.assertEqual(line.desk_products(), [line.paper.wire()])
        self.assertEqual(line.desk_products()[0]["id"], item(3)["id"])
        line.select(item(1)["id"])
        self.assertEqual(line.desk_products(), [line.finished[0].wire()])
        line.model(item(5), **{**owner, "receipt": "c" * 20}, key="5" * 20)
        self.assertEqual(
            {p["receipt"] for p in line.desk_products()}, {"b" * 20, "c" * 20}
        )
        saved = checkpoint(line)
        for key in ("owner", "receipt", "desk_products", "order"):
            self.assertNotIn(key, str(saved))

    def test_receipt_identity_and_demo_are_not_fabricated_completions(self):
        line = self.line
        line.example()
        self.assertTrue(line.report({"bays": [progress(line.bays[0], 1), None, None]}))
        self.assertFalse(line.finished)
        self.assertEqual(line.completed, 0)
        record = dict(source="agent", owner="a" * 20, receipt="c" * 20, key="b" * 20)
        self.assertTrue(line.model(item(5), **record))
        self.assertFalse(line.model(item(5), **record))
        self.assertEqual(line.wire()["focus"]["owner"], record["owner"])
        self.assertFalse(
            line.report({"bays": [progress(line.bays[0], float("nan")), None, None]})
        )
        self.assertFalse(
            line.report(
                {
                    "bays": [
                        progress(
                            line.bays[0], 0.46, tip=[1, 2, "drop"], attacker="hidden"
                        ),
                        None,
                        None,
                    ]
                }
            )
        )
        self.assertNotIn("tip", line.public()["bays"][0])
        self.assertNotIn("hidden", str(line.public()))
        self.assertTrue(
            line.report(
                {"bays": [progress(line.bays[0], 0.46, failed=True), None, None]}
            )
        )
        self.assertEqual(line.errors, 1)
        self.assertEqual(line.completed, 0)

    def test_delayed_tool_result_can_claim_only_anonymous_matching_print(self):
        accepted = self.line.model(item(8), "inbox")
        self.assertTrue(accepted)
        job = self.line.bays[0]
        self.line.report(dict(bays=[progress(job, 0.42), None, None]))
        initial = job.ticket
        self.line.model(
            item(8), "agent", owner="b" * 20, receipt="a" * 20, key="d" * 20
        )
        self.assertEqual(self.line.bays[0].owner, "b" * 20)
        self.assertEqual(self.line.bays[0].fraction, 0.42)
        self.assertEqual(self.line.bays[0].ticket, initial)
        self.line.model(
            item(8), "agent", owner="c" * 20, receipt="d" * 20, key="e" * 20
        )
        self.assertEqual(self.line.bays[0].owner, "b" * 20)

    def test_reopening_revalidates_output_and_resumes_without_a_screen_grant(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            desk = Shelf(root)
            journal = Checkpoints(root)
            line = journal.load(desk)
            model = desk.receive(PIECE.encode(), "obj")
            model2 = desk.receive(TEXT_STL, "stl")
            sheet = desk.prints.receive(png(7, 4), "png")
            line.model(model, "agent", owner="a" * 20, receipt="b" * 20, key="e" * 20)
            line.model(model2)
            line.image(sheet)
            line.report(
                dict(
                    bays=[
                        progress(line.bays[0], 0.47),
                        progress(line.bays[1], 1),
                        None,
                    ],
                    paper=progress(line.paper, 0.34),
                )
            )
            journal.write(checkpoint(line))
            line.automatic = False
            journal.write(checkpoint(line))
            self.assertNotIn("a" * 20, journal.target.read_text())
            resume = Checkpoints(root).load(Shelf(root))
            self.assertFalse(resume.automatic)
            self.assertFalse(resume.bays[0].owner)
            self.assertEqual(resume.bays[0].fraction, 0.47)
            self.assertEqual(resume.finished[0].uid, model2["id"])
            self.assertEqual(resume.paper.fraction, 0.34)
            (desk.home / (model["id"] + ".cny")).write_bytes(b"changed")
            (desk.prints.home / (sheet["id"] + ".cpi")).write_bytes(b"changed")
            altered = Checkpoints(root).load(Shelf(root))
            self.assertIsNone(altered.paper)
            self.assertIsNone(altered.bays[0])
            self.assertEqual(altered.finished[0].uid, model2["id"])

    def test_press_freezes_proofs_until_the_sheet_clears(self):
        for i in range(4):
            self.line.image(item(i, "png"))
        self.assertEqual(self.line.public()["paperQueued"], 3)
        for i in range(4):
            current = self.line.paper
            self.assertEqual(current.uid, item(i, "png")["id"])
            self.assertFalse(
                self.line.report(
                    dict(bays=[None] * 3, paper=progress(current, 0.95, feeding=True))
                )
            )
            self.assertTrue(
                self.line.report(dict(bays=[None] * 3, paper=progress(current, 1)))
            )
        self.assertEqual(
            [x.uid for x in self.line.gallery],
            [item(i, "png")["id"] for i in [3, 2, 1]],
        )
        self.assertEqual(self.line.printed, 4)

    def test_binary_and_text_stl_are_fitted_without_labels(self):
        binary = b"private".ljust(80, b" ") + struct.pack(
            "<I12fH", 1, 0, 0, 1, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0
        )
        with tempfile.TemporaryDirectory() as tmp:
            for n, body in enumerate([TEXT_STL, binary]):
                path = Path(tmp) / f"{n}.cny"
                stats = import_model(body, "stl", path)
                self.assertEqual(stats["triangles"], 1)
                self.assertEqual(stats["format"], "stl")
                self.assertNotIn(b"private", path.read_bytes())
            for spoof in (
                binary[:-1],
                TEXT_STL.replace(b"1 0 0", b"nan 0 0"),
                b"solid broken",
            ):
                with self.assertRaises(ModelError):
                    import_model(spoof, "stl", Path(tmp) / "bad.cny")

    def test_print_stock_contains_only_pixel_channels_and_never_opens_sidecars(self):
        from Tests.test_photos import chunk

        with tempfile.TemporaryDirectory() as tmp:
            store = Impressions(Path(tmp).resolve())
            body = png(3, 3, extra=chunk(b"tEXt", b"name\0private"))
            receipt = store.receive(body, "png")
            packet = (store.home / (receipt["id"] + ".cpi")).read_bytes()
            self.assertEqual(packet[:12], struct.pack("<4sII", b"CPI1", 3, 3))
            self.assertEqual(len(packet), 12 + 3 * 3 * 4)
            self.assertNotIn(b"private", packet)
            self.assertTrue(store.verified(receipt["id"]))
            self.assertFalse(store.verified("../private"))
            self.assertEqual(store.receive(body, ".png"), receipt)
            for data, fmt in [
                (body, "jpg"),
                (b"<html>", "png"),
                (body, "svg"),
                (b"", "webp"),
            ]:
                with self.assertRaises(PrintError):
                    store.receive(data, fmt)

    def test_file_drop_dispatches_media_to_different_lanes(self):
        with tempfile.TemporaryDirectory() as tmp:
            shelf = Shelf(Path(tmp).resolve())
            for filename, data in [("model.stl", TEXT_STL), ("proof.png", png(8, 8))]:
                (shelf.tray / filename).write_bytes(data)
                self.assertIsNone(shelf.collect())
                outcome = shelf.collect()
                self.assertEqual(
                    outcome.get("print", outcome)["format"], filename.split(".")[1]
                )
                self.assertIsNone(shelf.collect())
            self.assertEqual(len(shelf.records), 1)


class Receipts(unittest.TestCase):
    def setUp(self):
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        self.root = store.root.resolve()
        self.workspace = self.root / "Work"
        self.workspace.mkdir()
        self.records = self.root / "Archive"
        store.db.execute("UPDATE agent_chat_sessions SET cwd=?", (str(self.workspace),))
        self.id = store.start()
        self.emit = store.emit
        self.since = store.now
        self.receiver = self.make()

    def make(self):
        return Deliveries(
            self.root, [self.workspace], since_ms=self.since, outputs=[self.records]
        )

    def write_at_receipt_time(self, path, body):
        # The fixture advances by one millisecond per event. Keep the actual
        # file on that clock even if a busy runner paused between statements.
        path.write_bytes(body)
        stamp = self.store.now * 1_000_000
        os.utime(path, ns=(stamp, stamp))

    def image(self, slug, filename, body):
        path = self.records / slug / "tasks/chat/artifacts/files" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        self.write_at_receipt_time(path, body)
        return (
            "/api/outputs/"
            + slug
            + "/files/tasks/chat/artifacts/files/"
            + filename
            + "/download"
        )

    def test_successful_blender_publication_must_have_a_matching_local_digest(self):
        tray = self.root / "Incoming"
        tray.mkdir()
        self.receiver.incoming = tray
        name = "a" * 32 + ".stl"
        path = tray / name
        self.write_at_receipt_time(path, TEXT_STL)
        sha = hashlib.sha256(TEXT_STL).hexdigest()
        for n, (target, digest, error) in enumerate(
            [
                (name, "f" * 64, False),
                ("../" + name, sha, False),
                (name, sha, True),
                (name, sha, False),
            ]
        ):
            self.emit(
                "tool_call",
                call_id=str(n),
                name="RunCommand",
                input={"command": "blender"},
            )
            self.emit(
                "tool_result",
                call_id=str(n),
                is_error=error,
                output=f"run\nCANOPY_EXPORT {target} {digest}\n[exit 0]",
            )
            item = self.receiver.poll()
            if n < 3:
                self.assertIsNone(item)
            else:
                self.assertEqual(item.body, TEXT_STL)
                self.assertEqual(item.owner, self.id)
                self.assertEqual(item.format, "stl")

    def test_last_modified_time_and_aliases_do_not_substitute_for_output(self):
        original = self.workspace / "part.stl"
        self.write_at_receipt_time(original, TEXT_STL)
        link = self.workspace / "alias.stl"
        os.link(original, link)
        for i, path in enumerate([link, original]):
            if i:
                link.unlink()
                before = time.time() - 9000
                os.utime(original, (before, before))
            self.emit(
                "tool_call",
                name="Edit",
                call_id=f"check{i}",
                input={"changes": [{"kind": "add", "path": str(path)}]},
            )
            self.emit(
                "tool_result",
                call_id=f"check{i}",
                is_error=False,
                output=f"add: {path}",
            )
            self.assertIsNone(self.receiver.poll())

    def test_new_native_image_reaches_only_its_source_owner(self):
        body = png(4, 4)
        identity = "1" * 20
        url = self.image(
            "20261214T104405__generated-image__" + identity[:16],
            "generated-image.png",
            body,
        )
        text = f"![generated-image.png]({url}?disposition=inline)\n\n[generated-image.png]({url})"
        self.emit("assistant_text", message_id="someone-else", text=text)
        self.emit("user_message", message_id="generated-image-" + identity, text=text)
        self.emit("assistant_text", message_id="generated-image-" + "2" * 20, text=text)
        self.assertIsNone(self.receiver.poll())
        self.emit("assistant_text", message_id="generated-image-" + identity, text=text)
        item = self.receiver.poll()
        self.assertEqual(
            (item.owner, item.receipt, item.format, item.body),
            (self.id, self.store.agent()["receipt"], "png", body),
        )
        self.assertIsNone(self.receiver.poll())

    def test_generator_result_is_scoped_and_inspection_is_never_publication(self):
        body = png(5, 5)
        for idx, (tool, owner, failed) in enumerate(
            [
                ("view_image", "main", False),
                ("image_gen", "other", False),
                ("image_gen", "main", True),
                ("image_gen", "main", False),
            ]
        ):
            key = hashlib.sha256(owner.encode() + body).hexdigest()[:24]
            ref = self.image("chat-media-" + key, "media.png", body)
            self.emit("tool_call", call_id=str(idx), name=tool, input={})
            self.emit(
                "tool_result",
                call_id=str(idx),
                is_error=failed,
                output={"image_url": ref + "?disposition=inline"},
            )
            sample = self.receiver.poll()
            if idx < 3:
                self.assertIsNone(sample)
            else:
                self.assertEqual(sample.body, body)

    def test_approved_mesh_requires_a_real_receipt_and_fresh_file(self):
        path = self.workspace / "part.stl"
        self.write_at_receipt_time(path, TEXT_STL)
        args = {"changes": [dict(kind="add", path=str(path))]}
        self.emit("tool_call", name="Edit", call_id="new", input=args)
        self.emit("tool_result", call_id="new", output=f"add: {path}", is_error=False)
        found = self.receiver.poll()
        self.assertEqual(found.body, TEXT_STL)
        self.assertEqual(found.owner, self.id)
        unapproved = Deliveries(
            self.root, [], since_ms=self.since, outputs=[self.records]
        )
        self.assertIsNone(unapproved.poll())
        self.emit("tool_call", name="Edit", call_id="newer", input=args)
        self.emit(
            "tool_result", call_id="newer", output=f"update: {path}", is_error=False
        )
        self.assertIsNone(self.receiver.poll())

    def test_whole_obj_is_authorized_but_remote_cleared_and_failed_events_are_not(self):
        for n in range(2):
            self.emit(
                "tool_call",
                name="Write",
                call_id=str(n),
                input={"path": "shape.obj", "content": PIECE},
            )
            self.emit(
                "tool_result", call_id=str(n), is_error=not n, output={"ok": True}
            )
        obj = self.receiver.poll()
        self.assertEqual(obj.body, PIECE.encode())
        self.assertIsNone(self.receiver.poll())
        self.store.db.execute(
            "ALTER TABLE agent_chat_sessions ADD COLUMN computer_id TEXT"
        )
        self.store.db.execute("UPDATE agent_chat_sessions SET computer_id='remote'")
        self.assertIsNone(self.make().poll())
        self.store.db.execute(
            "UPDATE agent_chat_sessions SET computer_id=NULL, cleared_seq=100"
        )
        self.assertIsNone(self.make().poll())
