"""Synthetic SQLite protocol fixtures only. No product modules or live data."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from station.observation import StudioFeed


class ObservationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = sqlite3.connect(self.root / "agent_chat.db", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE agent_chat_sessions(
                session_id TEXT PRIMARY KEY, surface TEXT, cwd TEXT,
                updated_ms INTEGER, cleared_seq INTEGER, title TEXT
            );
            CREATE TABLE agent_chat_events(
                session_id TEXT, seq INTEGER, ts_ms INTEGER, kind TEXT, payload TEXT,
                PRIMARY KEY(session_id,seq)
            );
        """)
        self.feed = StudioFeed(self.root)
        self.now = int(time.time() * 1000)
        self.seqs = {}
        self.session("main")

    def session(self, sid, cwd=r"C:\Users\private\Studio", surface="agent"):
        self.db.execute(
            "INSERT INTO agent_chat_sessions VALUES(?,?,?,?,0,'hidden title')",
            (sid, surface, cwd, self.now),
        )
        self.seqs[sid] = 0

    def emit(self, kind, *, sid="main", at=None, raw=None, **payload):
        self.seqs[sid] += 1
        self.now += 1
        timestamp = at or self.now
        body = json.dumps({"turn_id": "t", **payload}) if raw is None else raw
        self.db.execute(
            "INSERT INTO agent_chat_events VALUES(?,?,?,?,?)",
            (sid, self.seqs[sid], timestamp, kind, body),
        )
        self.db.execute(
            "UPDATE agent_chat_sessions SET updated_ms=? WHERE session_id=?",
            (timestamp, sid),
        )
        return timestamp

    def start(self, runner="api", **kwargs):
        self.emit("turn_started", runner=runner, **kwargs)
        return self.agent()["id"]

    def agent(self):
        return self.feed.roster()["agents"][0]

    def write(self, name, args, *, result=None, **fields):
        self.emit("tool_call", call_id="edit", name=name, input=args, **fields)
        return self.emit(
            "tool_result", call_id="edit", is_error=False, output=result, **fields
        )

    def test_absence_and_bad_schema_leave_database_untouched(self):
        root = self.root / "absent"
        feed = StudioFeed(root)
        self.assertEqual(feed.roster(), {"online": False, "agents": []})
        self.assertEqual(
            feed.frame([]), {"online": False, "agents": [], "excerpts": {}, "work": {}}
        )
        self.assertIsNone(feed.excerpt("a" * 20))
        self.assertFalse(root.exists())
        root.mkdir()
        file = root / "agent_chat.db"
        file.write_bytes(b"invalid")
        with self.assertLogs("station.observation", level="DEBUG") as logs:
            self.assertFalse(feed.roster()["online"])
        self.assertNotIn(str(file), str(logs.output))
        self.assertEqual(file.read_bytes(), b"invalid")
        self.assertEqual(list(root.iterdir()), [file])

    def test_roster_suppresses_private_content_across_runners_and_surfaces(self):
        self.session("other", surface="chat")
        self.emit("turn_started", sid="other", runner="hidden")
        for runner in ("api", "sample-cli", "acp", "sample-2.0", "local"):
            with self.subTest(runner=runner):
                self.emit("user_message", text="hidden message")
                uid = self.start(runner)
                self.emit("reasoning", text="hidden thoughts")
                self.emit("assistant_text", text="hidden answer")
                for failure in (True, False):
                    self.emit("tool_call", name="run_tests", call_id="c")
                    self.emit(
                        "tool_result", call_id="c", is_error=failure, output="hidden"
                    )
                self.emit("approval_required", summary="hidden")
                self.emit("credential_required", text="hidden")
                self.emit("approval_resolved")
                (actor,) = self.feed.roster()["agents"]
                self.assertEqual(actor["state"], "waiting")
                self.assertEqual(actor["runner"], runner)
                self.assertEqual(actor["project"], "Studio")
                self.assertEqual(actor["badge"], uid[:6].upper())
                self.assertTrue(actor["active"])
                self.assertEqual(
                    (actor["checks_passed"], actor["checks_failed"]), (1, 1)
                )
                self.assertEqual(actor["files"], 0)
                self.assertNotIn("hidden", str(actor))
                self.assertNotIn("private", str(actor))
                self.assertIsNone(self.feed.excerpt(uid))
                self.emit("credential_resolved")
                self.assertEqual(self.agent()["state"], "running")
                self.emit("runner_switched", to_runner="other-cli")
                self.assertEqual(self.agent()["label"], "other")
                self.emit("turn_finished", status="done")
                self.assertEqual(self.agent()["state"], "done")
                self.assertFalse(self.agent()["active"])

    def test_session_turn_delegate_and_call_boundaries(self):
        lead_id = self.start()
        self.session("other")
        self.emit("turn_started", runner="api", sid="other")
        self.emit("subagent_started", agent_id="child", runner="acp", prompt="hidden")
        for who, name in (("", "one"), ("child", "two")):
            self.emit(
                "tool_call",
                agent_id=who,
                call_id="shared",
                name="Write",
                input={"path": f"src/{name}.py", "content": f"{name}()"},
            )
        self.emit("tool_result", call_id="shared", turn_id="previous", is_error=False)
        self.emit("tool_result", call_id="shared", sid="other", is_error=False)
        self.emit("tool_result", call_id="different", is_error=False)
        self.assertFalse(any(a["files"] for a in self.feed.roster()["agents"]))
        self.emit("tool_result", call_id="shared", agent_id="child", is_error=False)
        people = self.feed.roster()["agents"]
        self.assertEqual(len({a["id"] for a in people}), 3)
        child = next(a for a in people if a["parent_id"])
        self.assertEqual(child["parent_id"], lead_id)
        self.assertEqual(child["runner"], "acp")
        self.assertEqual(child["files"], 1)
        self.assertIsNone(self.feed.excerpt(lead_id))
        at = self.emit("tool_result", call_id="shared", is_error=False)
        self.assertEqual(self.feed.frame([])["excerpts"], {})
        self.assertEqual(
            self.feed.frame([child["id"]])["excerpts"][child["id"]]["lines"], ["two()"]
        )
        both = self.feed.frame(
            [child["id"], lead_id, child["id"], "../src/one.py", None]
        )
        self.assertEqual(set(both["excerpts"]), {child["id"], lead_id})
        first = both["excerpts"][lead_id]
        self.assertRegex(first["revision"], r"^[0-9a-f]{20}$")
        self.assertEqual(
            first,
            {
                "agent_id": lead_id,
                "name": "one.py",
                "revision": first["revision"],
                "op": "write",
                "paths": ["one.py"],
                "kind": "code",
                "lines": ["one()"],
                "at_ms": at,
                "truncated": False,
            },
        )
        for forbidden in ("one.py", "two()", "hidden"):
            self.assertNotIn(forbidden, str(both["agents"]))
        self.assertIsNone(self.feed.excerpt("../src/one.py"))
        self.emit("turn_started", turn_id="fresh", runner="api")
        self.assertEqual(self.feed.frame([child["id"], lead_id])["excerpts"], {})

    def test_receipt_must_be_unambiguous_and_positive(self):
        uid = self.start()
        args = {"path": "tools.py", "content": "proposed()"}
        for receipt in (
            {},
            {"is_error": True},
            {"is_error": 0},
            {"is_error": "false"},
            {"is_error": False, "status": "failed"},
            {"is_error": False, "status": "declined"},
            {"is_error": False, "status": "in_progress"},
            {"is_error": False, "exit_code": 1},
            {"is_error": False, "success": False},
            {"is_error": False, "ok": False},
            {"is_error": False, "output": {"success": False}},
            {"is_error": False, "output": '{"status":"failed","diffs":[]}'},
        ):
            with self.subTest(receipt=receipt):
                self.emit("tool_call", name="Write", input=args, call_id="w")
                self.emit("tool_result", call_id="w", **receipt)
                self.emit("tool_result", call_id="w", is_error=False)
                self.assertIsNone(self.feed.excerpt(uid))
        for _ in range(2):
            self.emit("tool_call", name="Write", input=args, call_id="a")
        self.emit("tool_result", call_id="a", is_error=False)
        self.assertIsNone(self.feed.excerpt(uid))
        self.write("Write", args, result=' { "diffs" : [')
        self.assertIsNone(self.feed.excerpt(uid))
        self.write("Write", args)
        self.assertTrue(self.feed.excerpt(uid))
        self.write("Write", {"path": "too_big.py", "content": "x" * 300_000})
        self.assertTrue(self.agent()["limited"])
        self.assertIsNone(self.feed.excerpt(uid))
        self.write("Write", args)
        self.emit("tool_result", raw="broken")
        self.assertIsNone(self.feed.excerpt(uid))
        self.write("delete_file", args)
        self.assertIsNone(self.feed.excerpt(uid))

    def test_editor_tabs_are_ordered_per_selected_worker_and_drop_removals(self):
        uid = self.start()
        for path in (
            "app/main.ts",
            "src/helper.py",
            "keys.py",
            "lib/helper.py",
            "app/main.ts",
        ):
            self.write("create_file", {"path": path, "content": "active()"})
        first = self.feed.excerpt(uid)
        self.assertEqual(first["paths"], ["main.ts", "helper.py"])
        self.assertEqual(first["op"], "create")
        self.assertNotIn("paths", self.agent())
        self.write("delete_file", {"path": "src/helper.py"})
        self.write(
            "Edit", {"path": "app/main.ts", "diff": "@@ -36,1 +37,1 @@\n-old()\n+new()"}
        )
        next_edit = self.feed.excerpt(uid)
        self.assertEqual(next_edit["offset"], 37)
        self.assertEqual(next_edit["op"], "edit")
        self.assertEqual(next_edit["paths"], ["main.ts"])
        self.assertNotEqual(first["revision"], next_edit["revision"])

    def test_workspace_snapshot_requires_matching_confirmed_recent_path_and_selection(
        self,
    ):
        import os

        # emit() advances one millisecond per event, even on a single clock tick.
        # Keep the whole sequence and the later disk edit in the past.
        self.now -= 6000
        folder = (self.root / "Project").resolve()
        folder.mkdir()
        self.db.execute("UPDATE agent_chat_sessions SET cwd=?", (str(folder),))
        uid = self.start()
        path = folder / "engine.py"
        path.write_text("def build():\n    return 17\n", encoding="utf-8")
        stamp = self.now * 1_000_000
        os.utime(path, ns=(stamp, stamp))
        arg = {"changes": [{"path": str(path), "kind": "add"}]}
        self.write("Edit", arg, result="done")
        feed = StudioFeed(self.root, workspaces=[folder])
        self.assertIsNone(feed.excerpt(uid))
        self.write("Edit", arg, result=f"add: {path}")
        self.assertIsNone(self.feed.excerpt(uid))
        self.assertFalse(feed.frame([])["excerpts"])
        preview = feed.excerpt(uid)
        self.assertEqual(preview["paths"], ["engine.py"])
        self.assertEqual(preview["op"], "create")
        self.assertTrue(preview["snapshot"])
        self.assertEqual(preview["lines"], ["def build():", "    return 17"])
        later = self.now / 1000 + 3
        os.utime(path, (later, later))
        self.assertIsNone(feed.excerpt(uid))

    def test_patch_and_acp_receipts_show_only_changed_lines(self):
        uid = self.start()
        source = (
            "*** Begin Patch\n*** Update File: src/app.py\n@@\n context\n-old()\n+new()\n"
            "*** Add File: src/other.py\n+other()\n*** End Patch"
        )
        self.write("functions.apply_patch", {"input": source})
        self.assertEqual(self.agent()["files"], 2)
        snippet = self.feed.excerpt(uid)
        self.assertEqual(snippet["kind"], "diff")
        self.assertEqual(snippet["name"], "app.py")
        self.assertEqual(snippet["lines"], ["-old()", "+new()"])
        result = {
            "diffs": [
                {
                    "path": "src/app.py",
                    "oldText": "old()\ncommon()",
                    "newText": "done()\ncommon()",
                }
            ]
        }
        for output in (result, json.dumps(result), json.dumps(result, indent=2)):
            self.write(
                "Edit", {"path": "src/app.py", "content": "proposed()"}, result=output
            )
            self.assertEqual(self.feed.excerpt(uid)["lines"], ["-old()", "+done()"])
            self.assertEqual(self.agent()["files"], 2)
        self.write(
            "Edit",
            {
                "changes": [
                    {
                        "path": "src/a.ts",
                        "diff": "--- a/src/a.ts\n+++ b/src/a.ts\n@@ -1 +1 @@\n-hello\n+bye",
                    }
                ]
            },
        )
        self.assertEqual(self.feed.excerpt(uid)["lines"], ["-hello", "+bye"])
        self.write(
            "replace_file_content",
            {
                "TargetFile": "test.py",
                "TargetContent": "one()",
                "ReplacementContent": "two()",
            },
        )
        self.assertEqual(self.feed.excerpt(uid)["lines"], ["-one()", "+two()"])
        self.db.execute(
            "UPDATE agent_chat_sessions SET cleared_seq=?", (self.seqs["main"],)
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.assertFalse(self.agent()["files"])

    def test_nested_edits_and_unchanged_sensitive_context(self):
        uid = self.start()
        self.write(
            "MultiEdit",
            {
                "file_path": "src/main.py",
                "edits": [{"old_string": "before()", "new_string": "after()"}],
            },
        )
        snippet = self.feed.excerpt(uid)
        self.assertEqual(snippet["name"], "main.py")
        self.assertEqual(snippet["lines"], ["-before()", "+after()"])
        self.write(
            "str_replace_editor",
            {"command": "view", "path": "src/two.py", "file_text": "hidden()"},
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.assertEqual(self.agent()["files"], 1)
        self.write(
            "Edit",
            {
                "path": "src/main.py",
                "oldText": 'password = """\nhidden\n"""',
                "newText": 'password = """\nother\n"""',
            },
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.write(
            "Edit",
            {"path": "keys.py", "diff": "--- a/keys.py\n+++ b/other.py\n@@\n+value"},
        )
        self.assertIsNone(self.feed.excerpt(uid))

    def test_path_scope_no_fallback_to_previous_snippet_or_workspace(self):
        uid = self.start()
        for path in (
            "../other.py",
            "keys/.env",
            "passwords.py",
            "dev/token_cache.py",
            "id_ed25519.py",
            "nested/private-key.pem",
            ".git/config.py",
            "data.csv",
            "notes.md",
            "report.json",
            "malicious\u202efile.py",
            "invalid\nfile.py",
            r"C:\Users\private\Studio2\other.py",
            "src/../../file.py",
            "src//folder/file.py",
            "/root/home.py",
            r"\\server\share\other.py",
        ):
            with self.subTest(path=path):
                self.write(
                    "fs/write_text_file",
                    {
                        "path": r"C:\Users\private\Studio\valid.py",
                        "content": "earlier()",
                    },
                )
                self.assertTrue(self.feed.excerpt(uid))
                self.write("Write", {"path": path, "content": "hidden()"})
                self.assertIsNone(self.feed.excerpt(uid))
        self.write("Edit", {"path": "valid.py"})
        with patch.object(
            Path, "open", side_effect=AssertionError("unexpected file read")
        ):
            self.assertIsNone(self.feed.excerpt(uid))

    def test_conflicting_paths_and_clear_events_fail_closed(self):
        uid = self.start()
        self.write(
            "Edit", {"file_path": "app.py", "path": "auth.py", "content": "hidden()"}
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.write(
            "Edit", {"diff": "--- a/auth.py\n+++ b/app.py\n@@\n-hidden()\n+visible()"}
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.write("Edit", {"diff": "--- /dev/null\n+++ b/app.py\n@@\n+visible()"})
        self.assertEqual(self.feed.excerpt(uid)["lines"], ["+visible()"])
        self.emit("conversation_cleared")
        self.assertFalse(self.feed.frame([uid])["excerpts"])
        self.assertFalse(self.agent()["files"])

    def test_explicit_worktree_requires_matching_call_result_and_patch(self):
        uid = self.start()
        root = Path(r"D:\Checkouts\Branch A")
        allowed = StudioFeed(self.root, workspaces=[root])
        target = r"D:\Checkouts\Branch A\src\app.py"
        event = {
            "path": target,
            "patch": f"--- a/{target}\n+++ b/{target}\n@@\n-old()\n+done()\n+password = 'hidden'\n",
            "added": 2,
            "removed": 1,
        }
        self.write(
            "Edit",
            {"Path": target, "Target": "old()", "Replacement": "proposal()"},
            result=json.dumps({"diffs": [event]}),
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.assertEqual(self.feed.roster(), allowed.roster())
        self.assertFalse(allowed.frame([])["excerpts"])
        self.assertIsNone(allowed.excerpt("a" * 20))
        with patch.object(
            Path, "open", side_effect=AssertionError("unexpected file read")
        ):
            frame = allowed.frame([uid])
        self.assertEqual(frame["agents"], allowed.roster()["agents"])
        excerpt = frame["excerpts"][uid]
        self.assertEqual(excerpt["name"], "app.py")
        self.assertEqual(excerpt["lines"], ["-old()", "+done()"])
        self.assertTrue(excerpt["truncated"])
        for forbidden in ("Branch A", "src/", "hidden"):
            self.assertNotIn(forbidden, str(frame))
        # The editor types what the agent wrote; the receipt stays the excerpt.
        self.assertIn("proposal", str(frame["work"]))
        self.assertNotIn("proposal", str((frame["agents"], frame["excerpts"])))
        self.write(
            "Edit",
            {"Path": target, "Edits": [{"Target": "before", "Replacement": "draft"}]},
            result={
                "diffs": [
                    {
                        "path": target.replace("\\", "/"),
                        "oldText": "old()",
                        "newText": "receipt()",
                    }
                ]
            },
        )
        self.assertEqual(allowed.excerpt(uid)["lines"], ["-old()", "+receipt()"])

    def test_explicit_worktree_never_broadens_unconfirmed_or_ambiguous_evidence(self):
        uid = self.start()
        allowed = StudioFeed(self.root, workspaces=[Path("D:/Checkouts/A")])
        target = "D:/Checkouts/A/src/app.py"
        for path in (
            "D:/Checkouts/Another/src/app.py",
            "D:/Checkouts/A/../src/app.py",
            "D:/Checkouts/A/./app.py",
            "D:/Checkouts/A//app.py",
            "D:Checkouts/A/src/app.py",
            "D:/Checkouts/A/config/app.py",
            "D:/Checkouts/A/link.py:extra.py",
            "D:/Checkouts/A/CON.py",
            "D:/Checkouts/A/notes.md",
            r"\\server\Checkouts\A\app.py",
        ):
            with self.subTest(path=path):
                self.write(
                    "Edit",
                    {"Path": path},
                    result={"diffs": [{"path": path, "oldText": "a", "newText": "b"}]},
                )
                self.assertIsNone(allowed.excerpt(uid))
        verified = {"diffs": [{"path": target, "oldText": "a", "newText": "b"}]}
        for args, result in (
            ({"Path": target, "Content": "proposal()"}, "done"),
            (
                {"Path": target},
                {"diffs": [{"path": target, "text": "ordinary output"}]},
            ),
            ({"Path": target}, {"diffs": [{"path": target, "patch": "@@\n+hidden()"}]}),
            (
                {"Path": target},
                {"diffs": [{"path": target, "patch": "+++ b/src/app.py\n+hidden()"}]},
            ),
            (
                {"Path": target},
                {
                    "diffs": [
                        {
                            "path": target,
                            "patch": f"--- a/other.py\n+++ b/{target}\n+hidden()",
                        }
                    ]
                },
            ),
            ({"Path": target, "path": "other.py"}, verified),
            ({"Path": "D:/Checkouts/A/src/different.py"}, verified),
            ({"Path": "src/app.py"}, verified),
            ({}, verified),
        ):
            self.write("Edit", args, result=result)
            self.assertIsNone(allowed.excerpt(uid))
        self.write("Bash", {"Path": target}, result=verified)
        self.assertIsNone(allowed.excerpt(uid))
        self.emit("tool_call", call_id="failed", name="Edit", input={"Path": target})
        self.emit("tool_result", call_id="failed", output=verified, is_error=True)
        self.assertIsNone(allowed.excerpt(uid))
        self.write("Edit", {"Path": target}, result=verified)
        self.assertTrue(allowed.excerpt(uid))
        overlap = StudioFeed(
            self.root, workspaces=[Path("D:/Checkouts"), Path("D:/Checkouts/A")]
        )
        self.assertIsNone(overlap.excerpt(uid))
        for root in ("D:/", "Checkouts/A", "D:/Checkouts/B/../A", r"\\server\A"):
            self.assertIsNone(
                StudioFeed(self.root, workspaces=[Path(root)]).excerpt(uid)
            )

    def test_uppercase_multi_edits_use_only_the_original_cwd(self):
        uid = self.start()
        edits = [{"Target": "a()", "Replacement": "b()"}]
        self.write("MultiEdit", {"Path": "app.py", "Edits": edits})
        self.assertEqual(self.feed.excerpt(uid)["lines"], ["-a()", "+b()"])
        self.write("MultiEdit", {"Path": "D:/Checkouts/A/app.py", "Edits": edits})
        self.assertIsNone(
            StudioFeed(self.root, workspaces=[Path("D:/Checkouts/A")]).excerpt(uid)
        )

    def test_explicit_worktree_is_not_shared_with_remote_sessions(self):
        uid = self.start()
        self.db.execute("ALTER TABLE agent_chat_sessions ADD COLUMN computer_id TEXT")
        self.db.execute("ALTER TABLE agent_chat_sessions ADD COLUMN cloud_repo TEXT")
        target = "D:/Checkouts/Local/app.py"
        self.write(
            "Edit",
            {"Path": target},
            result={
                "diffs": [{"path": target, "oldText": "old()", "newText": "next()"}]
            },
        )
        allowed = StudioFeed(self.root, workspaces=[Path("D:/Checkouts/Local")])
        self.assertIsNotNone(allowed.excerpt(uid))
        self.db.execute("UPDATE agent_chat_sessions SET computer_id='remote'")
        self.assertIsNone(allowed.excerpt(uid))
        self.db.execute(
            "UPDATE agent_chat_sessions SET computer_id=NULL, cloud_repo='hosted'"
        )
        self.assertIsNone(allowed.excerpt(uid))

    def test_cache_is_roster_only_and_changed_receipts_are_rechecked(self):
        uid = self.start()
        self.write("Write", {"path": "hidden.py", "content": "hidden()"})
        first = self.feed.roster()["agents"][0]
        self.assertEqual(first["files"], 1)
        first["runner"] = "modified-by-caller"
        with patch(
            "station.observation._thread",
            side_effect=AssertionError("unexpected rescan"),
        ):
            self.assertEqual(self.agent()["runner"], "api")
        self.assertEqual(self.feed.excerpt(uid)["lines"], ["hidden()"])
        self.assertNotIn("hidden", repr(self.feed._metadata))
        # A receipt corrected in place has the same high sequence. Selecting
        # it must still read the database and withhold the former excerpt.
        self.db.execute(
            "UPDATE agent_chat_events SET payload=json_set(payload,'$.is_error',json('true')) WHERE kind='tool_result'"
        )
        self.assertIsNone(self.feed.excerpt(uid))
        self.assertEqual(self.agent()["files"], 0)
        self.write("Write", {"path": "next.py", "content": "next()"})
        self.assertEqual(self.agent()["files"], 1)
        self.db.execute(
            "UPDATE agent_chat_sessions SET cleared_seq=?", (self.seqs["main"],)
        )
        self.assertEqual(self.agent()["files"], 0)

    def test_cached_status_expires_at_the_stale_boundary(self):
        self.start(at=self.now - 900_000 + 500)
        self.assertTrue(self.agent()["active"])
        with patch(
            "station.observation.time.time", return_value=(self.now + 600) / 1000
        ):
            self.assertEqual(self.agent()["state"], "stale")

    def test_finished_tools_do_not_keep_an_agent_actively_writing(self):
        self.start()
        self.emit(
            "tool_call",
            call_id="build",
            name="Bash",
            input={"command": "npm run build"},
        )
        self.emit("tool_call", call_id="edit", name="Edit", input={"Path": "main.py"})
        self.assertEqual(self.agent()["activity"], "writing")
        self.emit("tool_result", call_id="edit", is_error=False)
        self.assertEqual(self.agent()["activity"], "building")
        self.emit("tool_result", call_id="build", is_error=False)
        self.assertEqual(self.agent()["activity"], "thinking")
        self.assertEqual(self.agent()["shell_state"], "done")

    def test_selective_preview_bounds_redaction_and_control_sequences(self):
        uid = self.start()
        source = (
            "\x1b[32mgo\u202e()\x1b[0m\nAPI_KEY = 'hide'\nTo\u200bken = 'hide'\n"
            "user = 'hide@example.invalid'\nurl = 'https://hide.invalid'\n"
            "password = 'hide'\n" + "show() " * 85 + "\n" + "visible()\n" * 30
        )
        self.write(
            "write_to_file", {"TargetFile": "src/report.py", "CodeContent": source}
        )
        snippet = self.feed.excerpt(uid)
        self.assertEqual(len(snippet["lines"]), 12)
        self.assertTrue(snippet["truncated"])
        self.assertEqual(max(map(len, snippet["lines"])), 120)
        self.assertEqual(snippet["lines"][0], "go()")
        self.assertNotIn("hide", str(snippet))
        self.assertNotIn("visible()", str(self.agent()))
        self.write(
            "apply_patch",
            {
                "patch": (
                    "*** Begin Patch\n*** Add File: auth.py\n+hidden()\n"
                    "*** Add File: src/utils.py\n+\x1b]0;hidden\x07visible()\n*** End Patch"
                )
            },
        )
        self.assertEqual(self.feed.excerpt(uid)["lines"], ["+visible()"])

    def test_shell_allowlist_result_states_and_concurrency(self):
        uid = self.start()
        for tool, args, expected, phase in (
            (
                "RunCommand",
                {"CommandLine": "python -m pytest -k hidden"},
                "python -m pytest",
                "testing",
            ),
            (
                "functions.exec_command",
                {"cmd": "npm run build -- hidden"},
                "npm run build",
                "building",
            ),
            (
                "execute_command",
                {"command": "git push https://hidden.invalid"},
                "git",
                "shell",
            ),
            (
                "run_shell_command",
                {"command": ["cargo", "test", "--hidden"]},
                "cargo test",
                "testing",
            ),
            ("Bash", {"command": "hidden --secret"}, "Shell", "shell"),
            ("PowerShell", {"command": "Get-Content hidden"}, "Get-Content", "shell"),
            ("terminal", {"command": "echo hidden | pytest"}, "Shell", "shell"),
            ("shell", {"command": "pytest --version"}, "Shell", "shell"),
            ("shell", {"command": "ruff format hidden"}, "ruff", "shell"),
            (
                "run_terminal_cmd",
                {"command": "pytest || echo hidden"},
                "Shell",
                "shell",
            ),
            ("run_shell", {"cmd": "pytest -q\n echo hidden"}, "Shell", "shell"),
            ("exec_command", {"cmd": "pytest " + "x" * 600}, "Shell", "shell"),
            ("shell", {"command": "python -m hidden"}, "python", "shell"),
        ):
            with self.subTest(tool=tool):
                self.emit("tool_call", call_id="s", name=tool, input=args)
                actor = self.agent()
                self.assertEqual((actor["shell"], actor["activity"]), (expected, phase))
                self.assertEqual(actor["shell_state"], "running")
                self.emit("tool_result", call_id="s", is_error=False, output="hidden")
                self.assertEqual(self.agent()["shell_state"], "done")
                frame = self.feed.frame([uid])
                self.assertNotIn("hidden", str(frame["agents"]))
                self.assertFalse(frame["excerpts"])
        for receipt, expected in (
            ({"is_error": True}, "error"),
            ({"is_error": False, "exit_code": 2}, "error"),
            ({"is_error": False, "output": '{"exitCode":1,"text":"hidden"}'}, "error"),
            ({"is_error": False, "status": "cancelled"}, "cancelled"),
            ({"is_error": False, "output": {"status": "denied"}}, "cancelled"),
            ({"is_error": 0}, "unknown"),
            ({}, "unknown"),
        ):
            self.emit(
                "tool_call",
                call_id="s",
                name="Bash",
                input={"command": "pytest hidden"},
            )
            self.emit("tool_result", call_id="s", **receipt)
            self.assertEqual(self.agent()["shell_state"], expected)
        self.assertEqual(self.agent()["checks_passed"], 2)
        self.assertEqual(self.agent()["checks_failed"], 3)
        self.emit(
            "tool_call", call_id="a", name="Bash", input={"command": "pytest hidden"}
        )
        self.emit(
            "tool_call",
            call_id="b",
            name="Bash",
            input={"command": "cmake --build hidden"},
        )
        self.emit("tool_result", call_id="a", is_error=True)
        self.assertEqual(self.agent()["shell_state"], "running")
        self.emit("tool_result", call_id="b", is_error=False)
        self.assertEqual(self.agent()["shell_state"], "done")
        self.assertEqual(self.agent()["shell"], "cmake --build")
        self.emit(
            "tool_call", call_id="c", name="Bash", input={"command": "pytest hidden"}
        )
        self.emit("turn_finished", status="done")
        self.assertEqual(self.agent()["shell_state"], "unknown")

    def test_terminal_exit_trailer_never_exposes_output_or_authorizes_edits(self):
        uid = self.start()
        for trailer, error, expected in (
            ("[exit 1]", True, "error"),
            ("[exit -1]", False, "error"),
            ("[exit +5]", False, "error"),
            ("[exit 0]", True, "error"),
            ("[exit 0]", False, "done"),
            ("[exit 0]", None, "unknown"),
            ("[exit 1]\n[exit 0]", False, "done"),
            ("[exit 0] trailing", False, "unknown"),
            ("[exit 0.1]", False, "unknown"),
            ("[exit ٠]", False, "unknown"),
            ("[exit ]", False, "unknown"),
            ("[exit 0] trailing", True, "error"),
        ):
            with self.subTest(trailer=trailer, error=error):
                self.emit("turn_started", runner="api")
                self.emit(
                    "tool_call",
                    name="RunCommand",
                    call_id="s",
                    input={"command": "pytest -q"},
                )
                output = '{"result":"printed"}\n' + trailer
                self.emit(
                    "tool_result",
                    call_id="s",
                    output=output,
                    **({"is_error": error} if error is not None else {}),
                )
                frame = self.feed.frame([uid])
                row = frame["agents"][0]
                self.assertEqual(row["shell"], "pytest")
                self.assertEqual(row["shell_state"], expected)
                self.assertEqual(row["checks_passed"], int(expected == "done"))
                self.assertEqual(row["checks_failed"], int(expected == "error"))
                self.assertNotIn("printed", str(frame))
                self.write(
                    "Write", {"path": "tools.py", "content": "hidden()"}, result=output
                )
                self.assertIsNone(self.feed.excerpt(uid))
                frame = self.feed.frame([uid])
                self.assertNotIn("printed", str(frame))
                self.assertNotIn("hidden", str((frame["agents"], frame["excerpts"])))

    def test_execute_kind_uses_the_same_command_projection(self):
        self.start("acp")
        self.emit(
            "tool_call",
            name="execute",
            call_id="x",
            input={"command": "npm test -- hidden"},
        )
        self.assertEqual(self.agent()["activity"], "testing")
        self.assertEqual(self.agent()["shell"], "npm test")
        self.emit("tool_result", call_id="x", is_error=False, output="[exit 2]")
        self.assertEqual(self.agent()["checks_failed"], 1)

    def test_private_context_runner_project_and_stale_delegate_are_suppressed(self):
        self.db.execute("UPDATE agent_chat_sessions SET cwd='/home/hidden'")
        uid = self.start(runner="secret-hidden")
        self.assertEqual(self.agent()["project"], "")
        self.assertEqual(self.agent()["runner"], "unknown")
        # Build a non-key fixture in memory. Keep the same multiline boundaries
        # that the observer must withhold from every public projection.
        label = "PRIVATE KEY"
        for text in (
            "const passphrase = `\nhidden()\n`",
            "password = ( # multiline\nhidden()\n)",
            f"-----BEGIN {label}-----\nhidden()\n-----END {label}-----",
        ):
            self.write("write_file", {"path": "src/test.ts", "content": text})
            self.assertIsNone(self.feed.excerpt(uid))
        self.emit("turn_finished", status="done")
        self.emit("subagent_started", agent_id="late")
        self.write("Write", {"path": "a.py", "content": "hidden()"}, agent_id="late")
        self.assertEqual(len(self.feed.roster()["agents"]), 1)

    def test_nested_delegation_background_wait_and_structured_shell(self):
        uid = self.start()
        self.emit("subagent_started", agent_id="a", runner="acp")
        self.emit("subagent_started", agent_id="b", parent_agent_id="a")
        self.emit(
            "tool_call",
            agent_id="b",
            call_id="s",
            name="acp_terminal",
            input={"cmd": "cargo check --hidden"},
        )
        self.emit(
            "tool_result",
            agent_id="b",
            call_id="s",
            is_error=False,
            output={"exitCode": 0},
        )
        self.emit("background_wait", tasks=["hidden"])
        rows = self.feed.roster()["agents"]
        lead = next(a for a in rows if a["id"] == uid)
        first = next(a for a in rows if a["parent_id"] == uid)
        second = next(a for a in rows if a["parent_id"] == first["id"])
        self.assertEqual(lead["state"], "waiting")
        self.assertEqual(second["shell"], "cargo check")
        self.assertEqual(second["runner"], "acp")
        self.assertEqual(second["checks_passed"], 1)
        self.assertFalse(first["shell"])
        self.assertNotIn("hidden", str(rows))
        self.emit("background_wait", tasks=[])
        self.emit("turn_finished", status="done")
        self.assertEqual(
            sorted(a["state"] for a in self.feed.roster()["agents"]),
            ["done", "stale", "stale"],
        )

    def test_stale_status_and_bounded_tail(self):
        uid = self.start(at=self.now - 3600_000)
        self.assertEqual(self.agent()["state"], "stale")
        self.write("Write", {"path": "first.py", "content": "earlier()"})
        self.db.execute("BEGIN")
        for _ in range(390):
            self.emit("reasoning", text="hidden")
        self.db.commit()
        self.assertTrue(self.agent()["limited"])
        self.assertFalse(self.agent()["files"])
        self.assertIsNone(self.feed.excerpt(uid))

    def test_long_turn_remains_active_with_bounded_evidence(self):
        uid = self.start("local")
        self.db.execute("BEGIN")
        for _ in range(2300):
            self.emit("reasoning", text="unread")
        self.write("Write", {"path": "late.py", "content": "fresh()"})
        self.db.commit()
        frame = self.feed.frame([uid])
        actor = frame["agents"][0]
        self.assertTrue(actor["limited"])
        self.assertTrue(actor["active"])
        self.assertEqual(frame["excerpts"][uid]["name"], "late.py")
        self.assertNotIn("unread", str(frame))
        self.emit("turn_finished", status="done")
        self.assertEqual(self.agent()["state"], "done")

    def test_only_visible_agents_can_be_selected(self):
        uid = self.start()
        self.write("Write", {"path": "example.py", "content": "hidden()"})
        self.emit("turn_finished", status="done")
        self.assertTrue(self.feed.excerpt(uid))
        for n in range(38):
            sid = f"session-{n}"
            self.session(sid)
            self.emit("turn_started", runner="api", sid=sid)
        frame = self.feed.frame([uid])
        self.assertEqual(len(frame["agents"]), 38)
        self.assertNotIn(uid, {a["id"] for a in frame["agents"]})
        self.assertFalse(frame["excerpts"])
        self.assertIsNone(self.feed.excerpt(uid))

    def test_read_only_wal_snapshot_with_concurrent_clear(self):
        uid = self.start()
        self.write("Write", {"path": "example.py", "content": "present()"})
        connect = sqlite3.connect
        calls = []
        snapshots = []

        def observe(address, **kwargs):
            calls.append(address)
            self.assertTrue(kwargs["uri"])
            self.assertTrue(address.endswith("?mode=ro"))
            db = connect(address, **kwargs)

            def trace(statement):
                if "WITH pair AS" in statement:
                    snapshots.append(db.in_transaction)
                    self.db.execute(
                        "UPDATE agent_chat_sessions SET cleared_seq=?",
                        (self.seqs["main"],),
                    )

            db.set_trace_callback(trace)
            return db

        with patch("station.observation.sqlite3.connect", side_effect=observe):
            frame = self.feed.frame([uid])
        self.assertEqual(len(calls), 1)
        self.assertEqual(snapshots, [True])
        self.assertEqual(frame["agents"][0]["files"], 1)
        self.assertEqual(frame["excerpts"][uid]["lines"], ["present()"])
        self.assertFalse(self.feed.frame([uid])["excerpts"])


if __name__ == "__main__":
    unittest.main()
