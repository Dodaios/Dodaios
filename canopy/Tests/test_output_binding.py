"""Synthetic event timelines for competing saves and archived generator output."""

import hashlib
import json
import os
import unittest

from station.observation import _key
from station.outputs import Deliveries
from Tests import test_observation as fixtures
from Tests.test_photos import png
from Tests.test_workshop import TEXT_STL


class DeliveryBinding(unittest.TestCase):
    def setUp(self):
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        self.root = store.root.resolve()
        self.workspace = self.root / "Studio"
        self.workspace.mkdir()
        self.archive = self.root / "Archive"
        self.path = self.workspace / "wing.stl"
        store.db.execute("UPDATE agent_chat_sessions SET cwd=?", (str(self.workspace),))
        self.emit = store.emit
        self.lead = store.start()
        self.at = store.now + 50
        self.receiver = Deliveries(
            self.root, [self.workspace], since_ms=store.now, outputs=[self.archive]
        )

    def save(self, path=None):
        target = path or self.path
        target.write_bytes(TEXT_STL)
        os.utime(target, ns=(self.at * 1_000_000,) * 2)

    def call(self, name, at, path="wing.stl", *, sid="main", child="", action="update"):
        self.emit(
            "tool_call",
            name="Edit",
            at=at,
            sid=sid,
            agent_id=child,
            call_id=name,
            input={"changes": [{"kind": action, "path": str(path)}]},
        )

    def result(
        self,
        name,
        at,
        path="wing.stl",
        *,
        sid="main",
        child="",
        failed=False,
        action="update",
    ):
        self.emit(
            "tool_result",
            at=at,
            call_id=name,
            sid=sid,
            agent_id=child,
            output=f"{action}: {path}",
            is_error=failed,
        )

    def first(self):
        self.save()
        self.call("a", self.at - 1)
        self.result("a", self.at)

    def test_child_saves_after_lead_to_same_target(self):
        self.emit("subagent_started", agent_id="child", runner="api")
        self.first()
        self.call("b", self.at + 1, self.path, child="child")
        self.result("b", self.at + 3, self.path, child="child")
        item = self.receiver.poll()
        self.assertEqual(item.owner, _key("main", "t", "child"))
        self.assertEqual(item.receipt, _key(_key("work", "main", "t", "1"), "child"))
        self.assertEqual(item.body, TEXT_STL)
        self.assertIsNone(self.receiver.poll())

    def test_overlapping_workspaces_match_one_canonical_target(self):
        sub = self.workspace / "parts"
        sub.mkdir()
        self.save(sub / "wing.stl")
        self.store.session("worker", cwd=str(sub))
        self.emit("turn_started", runner="api", sid="worker")
        self.call("a", self.at - 1, "parts/wing.stl")
        self.result("a", self.at, "parts/wing.stl")
        self.call("b", self.at + 1, "./wing.stl", sid="worker")
        self.result("b", self.at + 2, "./wing.stl", sid="worker")
        self.assertEqual(self.receiver.poll().owner, _key("worker"))
        self.assertIsNone(self.receiver.poll())

    def test_equal_receipt_times_cannot_decide_the_writer(self):
        self.first()
        self.call("b", self.at, self.path, child="child")
        self.result("b", self.at, self.path, child="child")
        self.assertIsNone(self.receiver.poll())

    def test_pending_call_blocks_old_delivery_until_the_new_receipt(self):
        self.first()
        self.call("b", self.at + 1, child="child")
        self.assertIsNone(self.receiver.poll())
        self.result("b", self.at + 2, child="child")
        self.assertEqual(self.receiver.poll().owner, _key("main", "t", "child"))
        self.assertIsNone(self.receiver.poll())

    def test_failed_or_malformed_update_cannot_relabel_prior_bytes(self):
        self.first()
        self.call("b", self.at + 1, child="child")
        self.result("b", self.at + 2, child="child", failed=True)
        self.assertIsNone(self.receiver.poll())
        self.call("c", self.at + 3)
        self.result("c", self.at + 4)
        self.call("d", self.at + 5, child="child")
        self.result("d", self.at + 6, "not-wing.stl", child="child")
        self.assertIsNone(self.receiver.poll())

    def test_pending_patch_and_delete_veto_an_older_export(self):
        self.first()
        self.emit(
            "tool_call",
            name="apply_patch",
            call_id="edit",
            at=self.at + 1,
            input={
                "patch": "*** Begin Patch\n*** Update File: wing.stl\n@@\n*** End Patch"
            },
        )
        self.assertIsNone(self.receiver.poll())
        self.call("remove", self.at + 3, action="delete")
        self.result("remove", self.at + 4, action="delete")
        self.assertIsNone(self.receiver.poll())

    def test_same_basename_in_another_project_does_not_block(self):
        other = self.root / "Second"
        other.mkdir()
        self.store.session("other", cwd=str(other))
        self.emit("turn_started", runner="api", sid="other")
        self.first()
        self.call("other", self.at + 1, sid="other")
        self.assertEqual(self.receiver.poll().owner, self.lead)
        self.assertIsNone(self.receiver.poll())

    def test_conflict_only_blocks_the_affected_part_of_a_multi_save(self):
        body = TEXT_STL.replace(b"shell", b"landing_gear")
        gear = self.workspace / "gear.stl"
        self.save()
        gear.write_bytes(body)
        os.utime(gear, ns=(self.at * 1_000_000,) * 2)
        self.emit(
            "tool_call",
            name="file_change",
            at=self.at - 1,
            call_id="parts",
            input={
                "changes": [
                    {"path": "wing.stl", "kind": "add"},
                    {"path": "gear.stl", "kind": "add"},
                ]
            },
        )
        self.emit(
            "tool_result",
            at=self.at,
            call_id="parts",
            output="add: wing.stl\nadd: gear.stl",
            is_error=False,
        )
        self.call("wing", self.at + 1, child="wing")
        item = self.receiver.poll()
        self.assertEqual((item.owner, item.body), (self.lead, body))
        self.assertIsNone(self.receiver.poll())

    def test_cloud_session_cannot_claim_or_veto_a_local_asset(self):
        self.store.db.execute(
            "ALTER TABLE agent_chat_sessions ADD COLUMN computer_id TEXT"
        )
        self.store.db.execute(
            "INSERT INTO agent_chat_sessions VALUES('other','agent',?,?,0,'','remote')",
            (str(self.workspace), self.at),
        )
        self.store.seqs["other"] = 0
        self.emit("turn_started", runner="api", sid="other")
        self.first()
        self.call("b", self.at + 1, sid="other")
        self.result("b", self.at + 2, sid="other")
        self.assertEqual(self.receiver.poll().owner, self.lead)
        self.assertIsNone(self.receiver.poll())

    def test_deletion_and_overlapping_calls_veto_old_disk_bytes(self):
        self.first()
        self.call("delete", self.at + 1, action="delete")
        self.result("delete", self.at + 2, action="delete")
        self.assertIsNone(self.receiver.poll())
        self.call("b", self.at + 3)
        self.call("c", self.at + 4, child="child")
        self.result("b", self.at + 5)
        self.result("c", self.at + 6, child="child")
        self.assertIsNone(self.receiver.poll())

    def test_same_call_id_cannot_be_reassigned_to_a_different_target(self):
        self.save()
        self.call("same", self.at - 2, "other.stl")
        self.call("same", self.at - 1)
        self.result("same", self.at)
        self.assertIsNone(self.receiver.poll())

    def test_new_save_survives_a_busy_earlier_turn(self):
        for i in range(400):
            self.emit("reasoning", at=self.at - 3, text=f"work {i}")
        self.first()
        self.assertEqual(self.receiver.poll().owner, self.lead)
        self.assertIsNone(self.receiver.poll())

    def test_busy_peer_cannot_hide_a_newer_save_outside_the_checked_tail(self):
        self.store.session("worker", cwd=str(self.workspace))
        self.emit("turn_started", runner="api", sid="worker")
        self.first()
        self.call("b", self.at + 1, sid="worker")
        self.result("b", self.at + 2, sid="worker")
        for i in range(385):
            self.emit("reasoning", at=self.at + 4 + i, sid="worker", text=str(i))
        self.assertIsNone(self.receiver.poll())

    def test_older_busy_peer_without_an_overlap_does_not_block(self):
        self.store.session("worker", cwd=str(self.workspace))
        self.emit("turn_started", runner="api", sid="worker")
        for i in range(385):
            self.emit("reasoning", at=self.at - 500 + i, sid="worker", text=str(i))
        self.first()
        self.assertEqual(self.receiver.poll().owner, self.lead)
        self.assertIsNone(self.receiver.poll())

    def test_duplicated_relative_and_absolute_path_is_ambiguous(self):
        self.save()
        paths = ["wing.stl", str(self.path)]
        self.emit(
            "tool_call",
            name="Edit",
            call_id="multi",
            at=self.at,
            input={"changes": [{"kind": "add", "path": p} for p in paths]},
        )
        self.emit(
            "tool_result",
            call_id="multi",
            at=self.at + 1,
            is_error=False,
            output="\n".join(f"add: {p}" for p in paths),
        )
        self.assertIsNone(self.receiver.poll())

    def archive_image(self, body, sid="main"):
        digest = hashlib.sha256(sid.encode("utf-8") + body).hexdigest()[:24]
        slug = f"chat-media-{digest}"
        path = self.archive / slug / "tasks/chat/artifacts/files/media.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        os.utime(path, ns=(self.at * 1_000_000,) * 2)
        return f"/api/outputs/{slug}/files/tasks/chat/artifacts/files/media.png/download?disposition=inline"

    def image_result(self, tool, fields, *, request=None):
        ref = self.archive_image(png(3, 5))
        call = str(self.store.seqs["main"])
        self.emit("tool_call", name=tool, call_id=call, input={}, **(request or {}))
        self.emit(
            "tool_result",
            call_id=call,
            is_error=False,
            output={"reference": ref},
            **fields,
        )

    def test_generator_metadata_supersedes_references_for_all_host_names(self):
        target = png(9, 6)
        address = self.archive_image(target)
        for tool in ("image_gen", "mcp__tools__image_edit", "image_generation_call"):
            with self.subTest(tool=tool):
                self.image_result(
                    tool,
                    {"image_mode": "generate", "image_urls": [address]},
                    request={"image_mode": "generate"},
                )
                item = self.receiver.poll()
                self.assertEqual((item.owner, item.body), (self.lead, target))
                self.assertIsNone(self.receiver.poll())

    def test_inspection_and_incomplete_or_forged_records_never_fall_back_to_output(
        self,
    ):
        address = self.archive_image(png(9, 6))
        wrong = self.archive_image(png(3, 7), "other")
        typed = {"image_mode": "generate", "image_urls": [address]}
        for fields, request in (
            ({"image_mode": "inspect", "image_urls": [address]}, {}),
            ({"image_mode": "generate"}, {}),
            ({"image_urls": [address]}, {}),
            ({}, {"image_mode": "generate"}),
            (typed, {"image_mode": "inspect"}),
            ({**typed, "image_urls": address}, {}),
            ({**typed, "image_urls": []}, {}),
            ({**typed, "image_urls": [wrong]}, {}),
            ({**typed, "partial": True}, {}),
            ({**typed, "output_truncated": True}, {}),
            (typed, {"preview": True}),
            ({**typed, "image_urls": [address, None]}, {}),
            ({**typed, "image_urls": [f"![reference]({address})"]}, {}),
        ):
            with self.subTest(fields=fields, request=request):
                self.image_result("image_gen", fields, request=request)
                self.assertIsNone(self.receiver.poll())

    def test_two_confirmed_images_arrive_once_in_archive_order(self):
        first, second = png(12, 9), png(18, 12)
        a = self.archive_image(first)
        b = self.archive_image(second)
        self.image_result(
            "image_edit", {"image_mode": "generate", "image_urls": [a, b, a]}
        )
        pair = [self.receiver.poll(), self.receiver.poll()]
        self.assertEqual([x.body for x in pair], [first, second])
        self.assertNotEqual(pair[0].key, pair[1].key)
        self.assertIsNone(self.receiver.poll())

    def test_duplicate_generation_call_cannot_capture_an_inspection_receipt(self):
        self.emit("tool_call", name="view_image", call_id="ambiguous", input={})
        self.emit("tool_call", name="image_gen", call_id="ambiguous", input={})
        self.emit(
            "tool_result",
            call_id="ambiguous",
            is_error=False,
            image_mode="generate",
            image_urls=[self.archive_image(png(7, 5))],
            output="ok",
        )
        self.assertIsNone(self.receiver.poll())

    def test_duplicate_mode_is_rejected(self):
        url = self.archive_image(png(7, 5))
        self.emit("tool_call", name="image_gen", call_id="draw", input={})
        original = json.dumps(
            dict(
                turn_id="t",
                call_id="draw",
                output=url,
                is_error=False,
                image_urls=[url],
            )
        )
        self.emit(
            "tool_result",
            raw=original[:-1] + ',"image_mode":"generate","image_mode":"inspect"}',
        )
        self.assertIsNone(self.receiver.poll())

    def test_legacy_untyped_receipt_still_checks_the_session_digest(self):
        for sid in ("other", "main"):
            self.emit("tool_call", name="create_image", call_id=sid, input={})
            picture = png(14, 7)
            self.emit(
                "tool_result",
                call_id=sid,
                output={"image_url": self.archive_image(picture, sid)},
                is_error=False,
            )
            item = self.receiver.poll()
            if sid == "other":
                self.assertIsNone(item)
            else:
                self.assertEqual(item.body, picture)
