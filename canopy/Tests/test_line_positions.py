"""Line coordinates and format labels from synthetic, confirmed editing receipts."""

from __future__ import annotations

import codecs
import json
import os
import unittest

from Tests import test_observation as fixtures
from station.observation import StudioFeed


class PositionTests(unittest.TestCase):
    def setUp(self):
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        store.now -= 6000
        self.uid = store.start()

    def patch(self, diff):
        self.store.write("Edit", {"path": "src/guide.cpp", "diff": diff})
        return self.store.feed.excerpt(self.uid)

    def test_confirmed_result_follows_both_sides_of_each_hunk(self):
        path = "src/guide.cpp"
        diff = (
            "--- a/src/guide.cpp\r\n+++ b/src/guide.cpp\r\n"
            "@@ -100,3 +100,3 @@ void build()\r\n"
            " context\r\n-before()\r\n+after()\r\n tail\r\n"
            "@@ -500,2 +500,3 @@\r\n"
            "-former()\r\n+after2()\r\n+extra()\r\n unchanged\r\n"
            "@@ -900 +901 @@\r\n"
            "-old()\r\n\\ No newline at end of file\r\n"
            "+new()\r\n\\ No newline at end of file\r\n"
        )
        self.store.write(
            "Edit",
            {"path": path, "diff": "@@ -1 +1 @@\n-old\n+proposed"},
            result=json.dumps({"diffs": [{"path": path, "patch": diff}]}),
        )
        roster = self.store.feed.frame([])
        self.assertNotIn("positions", str(roster))
        self.assertNotIn("after2", str(roster))
        excerpt = self.store.feed.excerpt(self.uid)
        self.assertEqual(excerpt["offset"], 100)
        self.assertEqual(
            excerpt["lines"],
            [
                "-before()",
                "+after()",
                "-former()",
                "+after2()",
                "+extra()",
                "-old()",
                "+new()",
            ],
        )
        self.assertEqual(excerpt["positions"], [101, 101, 500, 500, 501, 900, 901])
        self.assertFalse(excerpt["truncated"])
        self.assertNotIn("encoding", excerpt)
        self.assertNotIn("eol", excerpt)

    def test_private_context_and_removed_secrets_do_not_shift_remaining_lines(self):
        excerpt = self.patch(
            "@@ -30,5 +70,6 @@\n"
            " context\n-password = 'redacted'\n-previous()\n"
            "+token = 'hidden'\n+accepted()\n+second()\n"
            " \n more\n"
        )
        self.assertEqual(excerpt["lines"], ["-previous()", "+accepted()", "+second()"])
        self.assertEqual(excerpt["positions"], [32, 72, 73])
        self.assertTrue(excerpt["truncated"])
        self.assertNotIn("redacted", str(excerpt))
        self.assertNotIn("hidden", str(excerpt))
        self.assertIsNone(self.patch("@@ -12 +12 @@\n-previous()\n+password = ("))

    def test_headers_are_not_changes_and_file_boundaries_stop_numbering(self):
        self.store.write(
            "apply_patch",
            {
                "patch": (
                    "--- a/src/guide.cpp\n+++ b/src/guide.cpp\n"
                    "@@ -10,2 +10,2 @@\n-previous()\n---x;\n+current()\n+++i;\n"
                    "--- a/src/other.cpp\n+++ b/src/other.cpp\n"
                    "@@ -92 +92 @@\n-second()\n+later()\n"
                )
            },
        )
        excerpt = self.store.feed.excerpt(self.uid)
        self.assertEqual(excerpt["name"], "guide.cpp")
        self.assertEqual(
            excerpt["lines"], ["-previous()", "---x;", "+current()", "+++i;"]
        )
        self.assertEqual(excerpt["positions"], [10, 11, 10, 11])

    def test_deletion_only_and_addition_only_keep_their_own_coordinates(self):
        for diff, expected in (
            ("@@ -419,2 +418,0 @@\n-one\n-two", [419, 420]),
            ("@@ -0,0 +1,2 @@\n+\n+next()", [1, 2]),
            ("@@ -42 +9999999 @@\n-x\n+y", [42, 9999999]),
            ("@@ -32,2 +32,2 @@\n--- removed comment\n-y\n+one\n+two", [33, 32, 33]),
        ):
            with self.subTest(diff=diff):
                excerpt = self.patch(diff)
                self.assertEqual(excerpt["positions"], expected)
                self.assertEqual(len(excerpt["lines"]), len(expected))

    def test_malformed_or_partial_ranges_do_not_fabricate_coordinates(self):
        for diff in (
            "@@\n-old\n+new",
            "@@ -3 +forty @@\n-old\n+new",
            "@@ -0 +4 @@\n-old\n+new",
            "@@ -1,2 +4,2 @@\n-old\n+new",
            "@@ -1 +4 @@\n-old\n+new\n+extra",
            "@@ -1,0 +4 @@\n-old\n+new",
            "@@ -1 +10000000 @@\n-old\n+new",
            "@@ -1 +9999999,2 @@\n-old\n+new\n+extra",
            "@@ -9 +40 @@bad\n-old\n+new",
            "@@ -9 +40 @@\n...omitted...\n-old\n+new",
            "@@ -4 +8 @@\n-old\n+new\n@@ -5 +8 @@\n-again\n+other",
            "@@ -4 +8 @@\n-old\n+new\n@@ -3 +9 @@\n-again\n+other",
        ):
            with self.subTest(diff=diff):
                self.assertNotIn("positions", self.patch(diff))
        redacted = self.patch("@@ -9 +40 @@\n-old\n+password = 'no'\n@@\n+other")
        self.assertEqual(redacted["positions"], [9, 0])
        mixed = self.patch(
            "@@ -2,5 +3,5 @@\n-lost()\n+contextLost()\n"
            "@@ -33 +44 @@\n-good()\n+better()\n@@\n+unanchored()"
        )
        self.assertEqual(mixed["positions"], [0, 0, 33, 44, 0])

    def test_excess_and_overlong_patch_rows_follow_existing_budget(self):
        diff = "@@ -1,0 +40,16 @@\n" + "\n".join(
            "+row_" + str(i) + " = " + "x " * 100 for i in range(16)
        )
        excerpt = self.patch(diff)
        self.assertTrue(excerpt["truncated"])
        self.assertEqual(len(excerpt["lines"]), 12)
        self.assertTrue(all(len(row) <= 120 for row in excerpt["lines"]))
        self.assertEqual(excerpt["positions"], list(range(40, 52)))

    def test_unanchored_content_has_no_format_or_positions(self):
        for inputs in (
            {"content": "first()\n\n\nlast()"},
            {"oldText": "old()", "newText": "new()"},
            {"patch": "@@\n-old()\n+new()"},
        ):
            self.store.write("Edit", {"path": "main.py", **inputs})
            excerpt = self.store.feed.excerpt(self.uid)
            self.assertTrue(excerpt["lines"])
            self.assertTrue({"positions", "encoding", "eol"}.isdisjoint(excerpt))

    def test_pending_or_failed_proposals_never_expose_new_rows(self):
        self.store.emit(
            "tool_call",
            name="Edit",
            call_id="pending",
            input={"path": "main.py", "patch": "@@ -45 +87 @@\n-old()\n+proposal()"},
        )
        self.assertIsNone(self.store.feed.excerpt(self.uid))
        self.store.emit("tool_result", call_id="pending", is_error=True)
        self.assertIsNone(self.store.feed.excerpt(self.uid))

    def test_format_comes_from_confirmed_file_bytes_and_includes_hidden_tail(self):
        folder = self.store.root.resolve() / "Project"
        folder.mkdir()
        self.store.db.execute("UPDATE agent_chat_sessions SET cwd=?", (str(folder),))
        path = folder / "guide.cpp"
        feed = StudioFeed(self.store.root, [folder])
        for raw, encoding, eol in (
            (b"next();\n", "utf8", "lf"),
            (codecs.BOM_UTF8 + b"start();\r\nend();", "utf8-bom", "crlf"),
            (b"start();\nend();\r\n", "utf8", None),
            (b"single();", "utf8", None),
            (b"single();\r", "utf8", None),
            (b"first();\r\nlast();\r", "utf8", None),
            ("first();\nnext();\u2028tail();".encode(), "utf8", None),
            (b"first();\n" * 50 + b"tail();\r\n", "utf8", None),
        ):
            with self.subTest(raw=raw[:30]):
                at = self.store.write(
                    "Edit",
                    {"changes": [{"kind": "update", "path": str(path)}]},
                    result=f"update: {path}",
                )
                path.write_bytes(raw)
                os.utime(path, ns=(at * 1_000_000, at * 1_000_000))
                excerpt = feed.excerpt(self.uid)
                self.assertTrue(excerpt["snapshot"])
                self.assertIn("offset", excerpt)
                self.assertNotIn("positions", excerpt)
                self.assertEqual(excerpt["encoding"], encoding)
                self.assertEqual(excerpt.get("eol"), eol)
                self.assertNotIn("\ufeff", "".join(excerpt["lines"]))
