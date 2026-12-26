"""Temporary projects exercise name-only edits from the local event protocol."""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from Tests import test_observation as fixtures
from station.observation import StudioFeed


class FileWindows(unittest.TestCase):
    def setUp(self):
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        # Keep synthetic times well behind the observer clock, including after
        # hundreds of inserted rows. Set disk times to the receipt explicitly.
        store.now -= 6000
        self.emit = store.emit
        self.db = store.db
        self.folder = store.root.resolve() / "Project"
        self.path = self.folder / "src" / "main.cpp"
        self.path.parent.mkdir(parents=True)
        self.db.execute("UPDATE agent_chat_sessions SET cwd=?", (str(self.folder),))
        self.feed = StudioFeed(store.root, [self.folder])
        self.uid = store.start()

    @staticmethod
    def save(path, text, at):
        path.write_text(text, encoding="utf-8")
        ns = at * 1_000_000
        os.utime(path, ns=(ns, ns))

    def edit(
        self,
        text,
        *,
        name=None,
        path=None,
        owner="",
        sid="main",
        call=None,
        action="update",
        success=True,
    ):
        path = path or self.path
        name = name or str(path)
        fields = {"sid": sid, "agent_id": owner, "call_id": call or str(self.store.now)}
        self.emit(
            "tool_call",
            name="Edit",
            input={"changes": [{"kind": action, "path": name}]},
            **fields,
        )
        at = self.emit(
            "tool_result", is_error=not success, output=f"{action}: {name}", **fields
        )
        self.save(path, text, at)
        return at

    def preview(self):
        return self.feed.excerpt(self.uid)

    def test_long_turn_uses_recent_local_receipt_without_whole_document_access(self):
        self.db.execute("BEGIN")
        for _ in range(385):
            self.emit("reasoning", text="unread")
        self.edit("float height = 3.25;")
        self.db.commit()
        frame = self.feed.frame([self.uid])
        self.assertTrue(frame["agents"][0]["limited"])
        self.assertEqual(frame["excerpts"][self.uid]["lines"], ["float height = 3.25;"])
        self.store.write(
            "Write", {"path": "site.html", "content": "<html><h1>Title</h1></html>"}
        )
        self.assertNotIn("artifact", self.preview())

    def test_visible_receipt_survives_twenty_five_sibling_and_owner_edits(self):
        self.emit("subagent_started", agent_id="assistant")
        self.db.execute("BEGIN")
        for i in range(25):
            self.store.write(
                "Write",
                {"path": f"widget{i}.py", "content": "other()"},
                agent_id="assistant",
            )
        self.edit("float length = 2.5;")
        self.db.commit()
        self.assertTrue(any(r["limited"] for r in self.feed.roster()["agents"]))
        self.assertEqual(self.preview()["lines"], ["float length = 2.5;"])
        for i in range(25):
            self.edit(f"float value = {i};")
        self.assertEqual(self.preview()["lines"], ["float value = 24;"])

    def test_latest_actor_sees_only_its_own_bytes_after_three_milliseconds(self):
        self.emit("subagent_started", agent_id="bot")
        first = self.edit("int first = 5;")
        self.assertEqual(self.preview()["lines"], ["int first = 5;"])
        self.emit("reasoning", agent_id="bot")
        later = self.edit("int second = 30;", owner="bot", name="src/main.cpp")
        self.assertEqual(later - first, 3)
        self.emit("subagent_finished", agent_id="bot", status="done")
        child = next(a["id"] for a in self.feed.roster()["agents"] if a["parent_id"])
        frame = self.feed.frame([self.uid, child])
        self.assertNotIn(self.uid, frame["excerpts"])
        self.assertEqual(frame["excerpts"][child]["lines"], ["int second = 30;"])
        self.edit("int third = 40;")
        self.assertNotIn("observed_change", self.preview())

    def test_cross_thread_ownership_checks_cached_finished_and_pending_calls(self):
        self.store.session("peer", cwd=str(self.folder))
        self.emit("turn_started", runner="other", sid="peer")
        self.edit("int owner = 1;")
        self.assertEqual(self.preview()["lines"], ["int owner = 1;"])
        self.emit(
            "tool_call",
            sid="peer",
            call_id="edit",
            name="Edit",
            input={"changes": [{"path": "src/main.cpp", "kind": "update"}]},
        )
        self.assertIsNone(self.preview())
        at = self.emit(
            "tool_result",
            sid="peer",
            call_id="edit",
            is_error=False,
            output="update: src/main.cpp",
        )
        self.save(self.path, "int owner = 2;", at)
        self.emit("turn_finished", sid="peer", status="done")
        self.feed.roster()  # A cached peer must still revoke the older claim.
        self.assertIsNone(self.preview())
        self.edit("int owner = 3;")
        self.assertNotIn("observed_change", self.preview())
        self.assertEqual(self.preview()["lines"], ["int owner = 3;"])

    def test_unrelated_absolute_or_remote_peer_does_not_claim_selected_target(self):
        other = self.folder / "module"
        (other / "src").mkdir(parents=True)
        self.store.session("peer", cwd=str(other))
        self.emit("turn_started", runner="other", sid="peer")
        self.edit("int owner = 1;")
        self.edit(
            "int owner = 2;",
            sid="peer",
            name="src/main.cpp",
            path=other / "src" / "main.cpp",
        )
        self.assertEqual(self.preview()["lines"], ["int owner = 1;"])
        self.db.execute("ALTER TABLE agent_chat_sessions ADD COLUMN computer_id TEXT")
        self.db.execute(
            "UPDATE agent_chat_sessions SET computer_id='remote' WHERE session_id='peer'"
        )
        self.store.write(
            "Write", {"path": str(self.path), "content": "remote()"}, sid="peer"
        )
        self.assertEqual(self.preview()["lines"], ["int owner = 1;"])
        self.db.execute("UPDATE agent_chat_sessions SET computer_id='remote'")
        self.assertIsNone(self.preview())
        self.assertFalse(self.feed._windows)

    def test_a_sibling_patch_or_deletion_also_hides_the_prior_snapshot(self):
        self.emit("subagent_started", agent_id="peer")
        for tool, args in (
            (
                "apply_patch",
                {
                    "input": "*** Begin Patch\n*** Update File: src/main.cpp\n@@\n+new()\n*** End Patch"
                },
            ),
            ("Write", {"filePath": "src/main.cpp", "content": "other()"}),
            ("delete_file", {"path": str(self.path)}),
        ):
            with self.subTest(tool=tool):
                self.edit("int owner = 1;")
                self.assertIsNotNone(self.preview())
                self.store.write(tool, args, agent_id="peer")
                self.assertIsNone(self.preview())

    def test_crossing_session_and_overlapping_calls_cannot_claim_current_bytes(self):
        self.emit("subagent_started", agent_id="peer")
        self.emit(
            "tool_call",
            name="Edit",
            call_id="open",
            agent_id="peer",
            input={"changes": [{"path": str(self.path), "kind": "update"}]},
        )
        self.edit("int value = 2;")
        self.assertIsNone(self.preview())
        self.emit(
            "tool_result",
            call_id="open",
            agent_id="peer",
            is_error=False,
            output=f"update: {self.path}",
        )
        self.assertIsNone(self.preview())
        self.edit("int value = 4;")
        self.assertIsNotNone(self.preview())
        self.emit(
            "tool_call", name="Edit", call_id="other", input={"path": "src/main.cpp"}
        )
        self.edit("int value = 5;")
        self.assertIsNone(self.preview())
        self.emit("tool_result", call_id="other", is_error=True)
        self.assertIsNone(self.preview())

    def test_waiting_interrupted_and_superseded_receipts_never_read_disk(self):
        self.edit("int displayed = 1;")
        self.assertIsNotNone(self.preview())
        with patch(
            "station.observation.read_local", side_effect=AssertionError("not selected")
        ):
            self.assertFalse(self.feed.frame([])["excerpts"])
            self.emit(
                "tool_call",
                name="Edit",
                call_id="later",
                input={"changes": [{"path": str(self.path), "kind": "update"}]},
            )
            self.assertIsNone(self.preview())
            self.emit("tool_result", call_id="later", is_error=True)
            self.assertIsNone(self.preview())
            self.edit("int value = 2;")
            self.emit("turn_finished", status="interrupted")
            self.assertIsNone(self.preview())
            self.emit("turn_started", runner="api")
            self.edit("int value = 3;", call="dup")
            self.emit(
                "tool_result",
                call_id="dup",
                is_error=False,
                output=f"update: {self.path}",
            )
            self.assertIsNone(self.preview())

    def test_out_of_window_peer_write_cannot_be_attributed_to_the_previous_actor(self):
        self.store.session("peer", cwd=str(self.folder))
        self.emit("turn_started", runner="api", sid="peer")
        self.edit("int owner = 1;")
        self.edit("int owner = 2;", sid="peer")
        self.db.execute("BEGIN")
        for _ in range(385):
            self.emit("reasoning", sid="peer")
        self.db.commit()
        self.assertIsNone(self.preview())
        self.edit("int owner = 3;")
        self.assertEqual(self.preview()["lines"], ["int owner = 3;"])

    def test_cutoff_peer_call_with_a_result_in_the_visible_tail_remains_ambiguous(self):
        self.store.session("peer", cwd=str(self.folder))
        self.emit("turn_started", runner="api", sid="peer")
        self.emit(
            "tool_call",
            sid="peer",
            call_id="edit",
            name="Edit",
            input={"changes": [{"kind": "update", "path": str(self.path)}]},
        )
        self.edit("int owner = 1;")
        at = self.emit(
            "tool_result",
            sid="peer",
            call_id="edit",
            is_error=False,
            output=f"update: {self.path}",
        )
        self.save(self.path, "int owner = 2;", at)
        self.db.execute("BEGIN")
        for _ in range(383):
            self.emit("reasoning", sid="peer")
        self.db.commit()
        self.assertIsNone(self.preview())

    @unittest.skipUnless(os.name == "nt", "Windows path aliases")
    def test_windows_relative_prefix_and_case_are_the_same_target(self):
        self.emit("subagent_started", agent_id="peer")
        self.edit("int owner = 1;", name=r".\src\main.cpp")
        self.assertEqual(self.preview()["lines"], ["int owner = 1;"])
        self.edit("int owner = 2;", owner="peer", name=r".\SRC\MAIN.CPP")
        self.assertIsNone(self.preview())
        self.edit("int owner = 3;", name=r"..\Project\src\main.cpp")
        self.assertIsNone(self.preview())

    def test_conflicting_aliases_in_one_receipt_fail_closed(self):
        changes = [
            {"kind": "add", "path": str(self.path)},
            {"kind": "delete", "path": "./src/main.cpp"},
        ]
        at = self.store.write(
            "Edit",
            {"changes": changes},
            result=f"add: {self.path}\ndelete: ./src/main.cpp",
        )
        self.save(self.path, "int value = 2;", at)
        self.assertIsNone(self.preview())
        changes[1]["path"] = "src/other.cpp"
        at = self.store.write(
            "Edit",
            {"changes": changes},
            result=f"add: {self.path}\ndelete: src/other.cpp",
        )
        self.save(self.path, "int value = 3;", at)
        self.assertEqual(self.preview()["lines"], ["int value = 3;"])

    def test_an_expired_call_cannot_cross_the_receipt_window_or_reuse_metadata(self):
        self.emit(
            "tool_call",
            name="Edit",
            call_id="drop",
            input={"changes": [{"kind": "update", "path": str(self.path)}]},
        )
        self.db.execute("BEGIN")
        for _ in range(384):
            self.emit("reasoning")
        self.db.commit()
        at = self.emit(
            "tool_result", call_id="drop", is_error=False, output=f"update: {self.path}"
        )
        self.save(self.path, "int owner = 1;", at)
        self.assertIsNone(self.preview())
        at = self.edit("int owner = 2;")
        self.assertEqual(self.preview()["lines"], ["int owner = 2;"])
        with patch("station.observation.time.time", return_value=at / 1000 + 901):
            self.assertIsNone(self.preview())
            self.assertFalse(self.feed._windows)

    def test_an_inflight_read_cannot_repopulate_revoked_history(self):
        from station.live_files import read_local

        self.edit("int value = 1;")
        self.preview()
        self.edit("int value = 2;")

        def detach(*args, **kwargs):
            self.feed.forget_windows()
            return read_local(*args, **kwargs)

        with patch("station.observation.read_local", side_effect=detach):
            self.preview()
        self.assertFalse(self.feed._windows)
        self.assertNotIn("observed_change", self.preview())

    def test_registration_refresh_preserves_only_equal_data_and_workspace_scopes(self):
        root = self.store.root
        other = self.folder / "tools"
        branch = self.folder / "scratch"
        self.assertFalse(self.feed.same_scope(None))
        self.assertFalse(self.feed.same_scope(StudioFeed(root, [])))
        self.assertFalse(self.feed.same_scope(StudioFeed(root / "peer", [self.folder])))
        self.assertTrue(self.feed.same_scope(StudioFeed(root, [self.folder])))
        first = StudioFeed(root, [self.folder, other], linked={self.folder: [branch]})
        reordered = StudioFeed(
            root, [other, self.folder], linked={self.folder: [branch]}
        )
        self.assertTrue(first.same_scope(reordered))
        self.assertTrue(reordered.same_scope(first))
        for changed in (
            StudioFeed(root, [self.folder, other]),
            StudioFeed(root, [self.folder, other], linked={self.folder: []}),
            StudioFeed(root, [self.folder, other], linked={other: [branch]}),
            StudioFeed(root, [self.folder], linked={self.folder: [branch]}),
        ):
            self.assertFalse(first.same_scope(changed))

    def test_utf16_width_is_checked_before_the_native_monitor_receives_the_row(self):
        source = "// " + "\U0001f331" * 70
        self.edit(source)
        snapshot = self.preview()
        self.assertTrue(snapshot["truncated"])
        self.assertEqual(snapshot["lines"], ["// " + "\U0001f331" * 58])
        self.store.write("Write", {"path": "screen.cpp", "content": source})
        self.assertEqual(self.preview()["lines"], snapshot["lines"])

    def test_disagreeing_and_duplicate_fields_never_authorize_a_local_read(self):
        escaped = json.dumps(str(self.path))
        fields = json.dumps([{"kind": "update", "path": str(self.path)}])
        inputs = (
            '{"changes":' + fields + ',"changes":' + fields + "}",
            '{"changes":' + fields + ',"path":"other.cpp"}',
            '{"changes":[{"kind":"update","path":'
            + escaped
            + ',"path":'
            + escaped
            + "}]}",
        )
        for i, body in enumerate(inputs):
            self.emit(
                "tool_call",
                raw='{"turn_id":"t","name":"Edit","call_id":"'
                + str(i)
                + '","input":'
                + body
                + "}",
            )
            at = self.emit(
                "tool_result",
                call_id=str(i),
                is_error=False,
                output=f"update: {self.path}",
            )
            self.save(self.path, "int tentative = 2;", at)
            self.assertIsNone(self.preview())
        self.edit("int tentative = 3;")
        self.db.execute(
            "UPDATE agent_chat_events SET payload=json_set(payload,'$.partial',json('true')) WHERE kind='tool_result'"
        )
        self.assertIsNone(self.preview())

    def test_confirmed_deep_edit_preserves_physical_offsets_and_first_changed_run(self):
        rows = [f"float scale_{i} = 1.0;" for i in range(1, 150)]
        rows[117] = ""
        rows[118] = 'password = "hidden"'
        self.edit("\n".join(rows), action="add")
        initial = self.preview()
        self.assertTrue(initial["snapshot"])
        self.assertEqual(initial["offset"], 1)
        self.assertNotIn("observed_change", initial)
        rows[119:121] = ["float height = 3.25;", "float span = 4.5;"]
        rows[126] = "float other = 9;"
        self.edit("\n".join(rows))
        changed = self.preview()
        self.assertTrue(changed["snapshot"])
        self.assertTrue(changed["observed_change"])
        self.assertEqual(changed["offset"] + changed["change_start"], 120)
        self.assertEqual(
            changed["lines"][changed["change_start"] : changed["change_end"]],
            rows[119:121],
        )
        self.assertLessEqual(len(changed["lines"]), 12)
        self.assertNotIn("hidden", str(changed))
        self.assertEqual(self.preview(), changed)
        for hidden in (
            "hidden",
            "height",
            "src/main.cpp",
            "main.cpp",
            str(self.folder),
        ):
            self.assertNotIn(hidden, repr(self.feed._windows))

    def test_pending_path_edit_keeps_fingerprints_but_never_exposes_uncommitted_text(
        self,
    ):
        rows = [f"float scale_{i} = 1.0;" for i in range(1, 150)]
        self.edit("\n".join(rows), action="add")
        self.assertTrue(self.preview()["snapshot"])
        self.emit(
            "tool_call",
            name="Edit",
            input={"changes": [{"kind": "update", "path": str(self.path)}]},
            call_id="revision",
        )
        self.assertIsNone(self.preview())
        rows[119] = "float drop = 0.125;"
        draft = self.path.with_name("draft.cpp")
        self.save(draft, "\n".join(rows), self.store.now)
        draft.replace(self.path)
        self.assertIsNone(self.preview())
        self.emit(
            "tool_result",
            call_id="revision",
            is_error=False,
            output=f"update: {self.path}",
        )
        changed = self.preview()
        self.assertTrue(changed["observed_change"])
        self.assertEqual(changed["offset"] + changed["change_start"], 120)
        self.assertEqual(changed["lines"][changed["change_start"]], rows[119])
        self.assertEqual(self.preview(), changed)

    def test_short_local_rows_use_more_context_under_the_same_text_budget(self):
        rows = [f"float scale_{i} = 1.0;" for i in range(1, 150)]
        self.edit("\n".join(rows), action="add")
        initial = self.preview()
        self.assertEqual(initial["lines"], rows[:26])
        rows[119] = "float height = 3.25;"
        self.edit("\n".join(rows))
        edit = self.preview()
        self.assertEqual(len(edit["lines"]), 26)
        self.assertEqual(edit["offset"] + edit["change_start"], 120)
        self.assertEqual(edit["change_end"] - edit["change_start"], 1)
        self.assertEqual(edit["lines"][edit["change_start"]], rows[119])
        self.assertLessEqual(len("\n".join(edit["lines"]).encode("utf-16-le")), 2880)
        self.assertEqual(edit, self.preview())
        self.edit("\n".join(f"const auto row{i} = " + "x " * 47 for i in range(150)))
        self.assertLessEqual(len(self.preview()["lines"]), 12)

    def test_one_insert_and_one_deletion_do_not_replay_following_lines(self):
        lines = [f"int item_{i};" for i in range(70)]
        self.edit("\n".join(lines))
        self.preview()
        lines.insert(50, "int added;")
        self.edit("\n".join(lines))
        new = self.preview()
        self.assertEqual(new["change_end"] - new["change_start"], 1)
        self.assertEqual(new["lines"][new["change_start"]], "int added;")
        lines.pop(50)
        self.edit("\n".join(lines))
        removed = self.preview()
        self.assertNotIn("observed_change", removed)
        self.assertIn("int item_50;", removed["lines"])
        self.edit("\n".join(lines))
        self.assertNotIn("observed_change", self.preview())

    def test_shifted_unchanged_context_is_not_animated_inside_a_batched_edit(self):
        for size in (70, 600):
            with self.subTest(size=size):
                lines = [f"int item_{i};" for i in range(size)]
                self.edit("\n".join(lines))
                self.preview()
                lines.insert(16, "int added;")
                lines[-2] = "int changed_later;"
                self.edit("\n".join(lines))
                change = self.preview()
                self.assertEqual(
                    change["lines"][change["change_start"] : change["change_end"]],
                    ["int added;"],
                )
                self.assertEqual(change["offset"] + change["change_start"], 17)

    def test_private_context_wins_over_previously_visible_hashes(self):
        self.edit("const int width = 8;\nint name = 1;")
        self.assertIsNotNone(self.preview())
        self.edit("const int width = 8;\nint name = 1;\npassword = (\nsecret()\n)")
        self.assertIsNone(self.preview())
        self.edit("const int width = 8;\nint name = 1; // API_KEY = hidden")
        self.assertEqual(self.preview()["lines"], ["const int width = 8;", ""])
        self.assertNotIn("observed_change", self.preview())

    def test_same_revision_cannot_substitute_a_different_file_within_clock_tolerance(
        self,
    ):
        at = self.edit("int prior = 1;")
        self.assertEqual(self.preview()["lines"], ["int prior = 1;"])
        self.save(self.path, "int forged = 2;", at + 2)
        self.assertIsNone(self.preview())
        self.save(self.path, "int prior = 1;", at)
        self.assertIsNone(self.preview())
        self.edit("int renewed = 3;")
        self.assertEqual(self.preview()["lines"], ["int renewed = 3;"])

    def test_history_is_specific_to_owner_and_exact_file_and_clears_on_deselection(
        self,
    ):
        self.edit("int shown = 1;")
        self.preview()
        other = self.folder / "main.cpp"
        self.edit("int shown = 2;", path=other)
        self.assertNotIn("observed_change", self.preview())
        self.feed.frame([])
        self.assertFalse(self.feed._windows)
        self.edit("int shown = 3;", path=other)
        self.assertNotIn("observed_change", self.preview())
        self.feed.forget_windows()
        self.assertFalse(self.feed._windows)
        self.edit("int shown = 4;", path=other)
        self.assertNotIn("observed_change", self.preview())
        self.emit("turn_started", runner="api")
        self.edit("int shown = 5;", path=other)
        self.assertNotIn("observed_change", self.preview())
        self.assertEqual(len(self.feed._windows), 1)
        for i in range(14):
            self.edit(f"int which = {i};", path=self.folder / f"part{i}.cpp")
            self.assertNotIn("observed_change", self.preview())
        self.assertLessEqual(len(self.feed._windows), 8)

    def test_snapshots_never_authorize_whole_document_or_private_content(self):
        page = self.folder / "site.html"
        at = self.edit("<html><h1>Title</h1></html>", path=page)
        self.assertNotIn("artifact", self.preview())
        receipt = self.feed.roster()["agents"][0]["receipt"]
        self.assertIsNone(self.feed.artifact(self.uid, receipt, at))
        for source in (
            'access_token = "hidden"',
            'password = """\nhidden\n"""',
            "int width;\0int height;",
            "x" * 4097,
        ):
            self.edit(source)
            self.assertIsNone(self.preview())
        self.edit("int safe = 1;")
        os.link(self.path, self.folder / "alias.cpp")
        self.assertIsNone(self.preview())


if __name__ == "__main__":
    unittest.main()
