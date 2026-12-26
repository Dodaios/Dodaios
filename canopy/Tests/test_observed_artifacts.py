"""Synthetic event receipts. Never inspect a user's store or an edited file."""

from __future__ import annotations

import hashlib
import json
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from station.observation import StudioFeed

from Tests import test_observation as fixtures

_PAGE = "<!doctype html>\r\n<html><body><h1>Café</h1></body></html>\r\n"
_OBJ = "o Piece\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
_CWD = r"C:\Users\private\Studio"


class ObservedArtifactTests(unittest.TestCase):
    def setUp(self):
        # Reuse the read-only feed's temporary WAL fixture and real protocol.
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        store.now -= 30_000
        self.emit, self.db, self.feed = store.emit, store.db, store.feed
        self.uid = store.start()

    def write(
        self, name="Write", args=None, *, output=None, at=None, child="", **fields
    ):
        call = str(self.store.seqs["main"])
        if args is None:
            args = {"path": "site/index.html", "content": _PAGE}
        self.emit("tool_call", name=name, call_id=call, input=args, agent_id=child)
        return self.emit(
            "tool_result",
            at=at,
            call_id=call,
            agent_id=child,
            is_error=False,
            output=output,
            **fields,
        )

    def selected(self, uid=None):
        uid = uid or self.uid
        frame = self.feed.frame([uid])
        self.assertTrue(frame["online"])
        row = next(item for item in frame["agents"] if item["id"] == uid)
        self.assertNotIn("artifact", str(frame["agents"]))
        return row["receipt"], frame["excerpts"].get(uid, {})

    def button(self, at, kind="html", uid=None):
        uid = uid or self.uid
        receipt, excerpt = self.selected(uid)
        self.assertEqual(excerpt.get("artifact"), kind)
        self.assertEqual(excerpt["at_ms"], at)
        return uid, receipt, at

    def denied(self, at):
        receipt, excerpt = self.selected()
        self.assertNotIn("artifact", excerpt)
        self.assertIsNone(self.feed.artifact(self.uid, receipt, at))

    def stored_write(self, text, file="site.html", *, bound=True):
        body = text.encode("utf-8")
        sha = hashlib.sha256(body).hexdigest()
        path = self.store.root / "agent_chat_blobs" / sha[:2] / (sha + ".z")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(zlib.compress(body))
        preview = text[:2048] + f"\n[... {len(text) - 4096} chars not shown ...]\n" + text[-2048:]
        call = str(self.store.seqs["main"])
        self.emit(
            "tool_call", name="Write", call_id=call,
            input={"path": file, "content": preview},
            _blobs=[{"path": ["input", "content"], "sha": sha, "chars": len(text)}],
        )
        self.db.execute("CREATE TABLE IF NOT EXISTS agent_chat_blob_refs(sha,session_id,seq)")
        seq = self.store.seqs["main"]
        self.db.execute(
            "INSERT INTO agent_chat_blob_refs VALUES (?, 'main', ?)",
            (sha, seq if bound else seq - 1),
        )
        at = self.emit("tool_result", call_id=call, is_error=False, output={"ok": True})
        return at, path

    def test_selected_large_writes_require_exact_document_bytes(self):
        text = "<html>\n" + "<p>Café</p>\n" * 6500 + "</html>"
        at, path = self.stored_write(text)
        with patch("station.artifacts.read_local", side_effect=AssertionError("unselected")):
            self.assertTrue(self.feed.roster()["online"])
            self.assertFalse(self.feed.frame([])["excerpts"])
        button = self.button(at)
        with patch("station.artifacts.read_local", side_effect=AssertionError("repeat read")):
            self.assertEqual(self.button(at), button)
        self.assertEqual(self.feed.artifact(*button), ("html", text.encode()))
        path.write_bytes(zlib.compress(text.replace("Café", "Cake").encode()))
        self.assertIsNone(self.feed.artifact(*button))
        self.denied(at)
        model = _OBJ * 2500
        at, _ = self.stored_write(model, "piece.obj")
        self.assertEqual(self.feed.artifact(*self.button(at, "obj")), ("obj", model.encode()))

    def test_storage_errors_never_export_a_partial_document(self):
        text = "<html>\n" + "<p>Example</p>\n" * 5500 + "</html>"
        at, _ = self.stored_write(text, bound=False)
        self.denied(at)
        at, path = self.stored_write(text)
        for packed in (b"bad", path.read_bytes() + b"extra", zlib.compress(b"x" * 200_000)):
            path.write_bytes(packed)
            self.denied(at)
        path.unlink()
        self.denied(at)
        self.denied(self.stored_write(text.replace("<p>", "<p>界界界界界界界"))[0])
        self.denied(self.stored_write(text[:8000] + "<script>alert(1)</script>" + text[8000:])[0])
        self.assertTrue(self.feed.roster()["online"])

    def test_explicit_selection_and_exact_identity_no_file_or_network_access(self):
        source = "<html>\n" + "<p>Example</p>\n" * 24 + "<h1>Last word</h1>\n</html>"
        original_stat = Path.stat

        def guarded_stat(path, *args, **kwargs):
            self.assertEqual(path, self.store.root / "agent_chat.db")
            return original_stat(path, *args, **kwargs)

        with (
            patch.object(Path, "stat", guarded_stat),
            patch.object(Path, "open", side_effect=AssertionError("unexpected file")),
            patch("builtins.open", side_effect=AssertionError("unexpected file")),
            patch("socket.socket", side_effect=AssertionError("unexpected network")),
        ):
            at = self.write(args={"file_path": "site/index.HTML", "content": source})
            with patch(
                "station.artifacts.source", side_effect=AssertionError("unselected")
            ):
                roster = self.feed.roster()
                receipt = roster["agents"][0]["receipt"]
                self.assertIsNone(self.feed.artifact(self.uid, receipt, at))
                self.assertFalse(self.feed.frame([])["excerpts"])
                self.assertFalse(self.feed.frame(["f" * 20])["excerpts"])
            frame = self.feed.frame([self.uid])
            self.assertEqual(frame["agents"], roster["agents"])
            self.assertTrue(
                frame["excerpts"][self.uid]["truncated"]
            )  # Display cap only.
            self.assertNotIn("Last word", str((frame["agents"], frame["excerpts"])))
            self.assertNotIn("Last word", str(vars(self.feed)))
            button = self.uid, receipt, at
            for bad in (
                (None, receipt, at),
                (self.uid, None, at),
                ("b" * 20, receipt, at),
                (self.uid, "c" * 20, at),
                (self.uid, receipt, at + 1),
                (self.uid, receipt, float(at)),
                (self.uid, receipt, True),
                ([], receipt, at),
                (self.uid, receipt, str(at)),
            ):
                self.assertIsNone(self.feed.artifact(*bad))
            self.assertEqual(self.feed.artifact(*button), ("html", source.encode()))
            self.assertNotIn("Last word", str(vars(self.feed)))
            self.feed.frame([])
            self.assertIsNone(self.feed.artifact(*button))

    def test_explicit_whole_writes_and_single_attesting_receipts(self):
        path = _CWD + r"\site\index.htm"
        diffs = [{"path": "site/index.htm", "oldText": "", "newText": _PAGE}]
        for name, args, result in (
            ("Write", {"file_path": path, "content": _PAGE}, {}),
            (
                "create_file",
                {"Path": path, "Content": _PAGE},
                {"output": {"diffs": diffs}},
            ),
            (
                "fs/write_text_file",
                json.dumps({"path": path, "content": _PAGE}),
                {"output": json.dumps({"diffs": diffs})},
            ),
            (
                "write_to_file",
                {"TargetFile": path, "CodeContent": _PAGE},
                {"diffs": diffs},
            ),
        ):
            with self.subTest(tool=name):
                button = self.button(self.write(name, args, **result))
                self.assertEqual(self.feed.artifact(*button), ("html", _PAGE.encode()))

    def test_add_file_sources_and_attested_obj(self):
        source = (
            "*** Begin Patch\n*** Add File: models/piece.obj\n"
            + "".join("+" + line for line in _OBJ.splitlines(keepends=True))
            + "*** End Patch\n"
        )
        for args in (
            source,
            {"input": source},
            {"patch": source.replace("\n", "\r\n")},
        ):
            button = self.button(self.write("functions.apply_patch", args), "obj")
            self.assertEqual(self.feed.artifact(*button), ("obj", _OBJ.encode()))
        receipt = {"diffs": [{"path": "models/piece.obj", "patch": source}]}
        at = self.write("apply_patch", {"input": source}, output=receipt)
        self.assertEqual(
            self.feed.artifact(*self.button(at, "obj")), ("obj", _OBJ.encode())
        )
        patch_text = (
            "--- /dev/null\n+++ b/models/piece.obj\n@@ -0,0 +1,5 @@\n"
            + "".join("+" + line for line in _OBJ.splitlines(keepends=True))
        )
        receipt = {"diffs": [{"path": "models/piece.obj", "patch": patch_text}]}
        at = self.write(
            args={"path": "models/piece.obj", "content": _OBJ}, output=receipt
        )
        self.assertEqual(
            self.feed.artifact(*self.button(at, "obj")), ("obj", _OBJ.encode())
        )

    def test_focus_is_independent_for_child_and_lead(self):
        self.emit("subagent_started", agent_id="assistant")
        at = self.write(child="assistant", args={"path": "piece.obj", "content": _OBJ})
        lead_at = self.write()
        child = next(a for a in self.feed.roster()["agents"] if a["parent_id"])
        self.assertIsNone(self.feed.artifact(child["id"], child["receipt"], at))
        frame = self.feed.frame([child["id"], self.uid])
        self.assertEqual(frame["excerpts"][child["id"]]["artifact"], "obj")
        self.assertEqual(frame["excerpts"][self.uid]["artifact"], "html")
        lead = next(a for a in frame["agents"] if not a["parent_id"])
        self.assertIsNone(self.feed.artifact(child["id"], lead["receipt"], at))
        self.assertEqual(
            self.feed.artifact(child["id"], child["receipt"], at),
            ("obj", _OBJ.encode()),
        )
        self.assertEqual(
            self.feed.artifact(self.uid, lead["receipt"], lead_at),
            ("html", _PAGE.encode()),
        )

    def test_sibling_overwrite_or_deletion_revokes_only_the_same_target(self):
        self.emit("subagent_started", agent_id="assistant")
        for operation in ("Write", "delete_file"):
            button = self.button(self.write())
            self.write(child="assistant", args={"path": "other.html", "content": _PAGE})
            self.assertEqual(self.feed.artifact(*button), ("html", _PAGE.encode()))
            self.write(
                operation,
                child="assistant",
                args={"path": _CWD + r"\site\Index.HTML", "content": _PAGE},
            )
            self.assertIsNone(self.feed.artifact(*button))
            self.denied(button[-1])

    def test_sibling_overwrite_after_a_finished_child_removes_obj_preview(self):
        self.emit("subagent_started", agent_id="assistant")
        args = {"path": "one.obj", "content": "# Heading\no Project\n" + _OBJ}
        at = self.write(child="assistant", args=args)
        self.emit("subagent_finished", agent_id="assistant", status="done")
        child = next(a for a in self.feed.roster()["agents"] if a["parent_id"])
        button = self.button(at, "obj", child["id"])
        _, excerpt = self.selected(child["id"])
        self.assertNotIn("Heading", str(excerpt))
        self.assertNotIn("Project", str(excerpt))
        self.write(args=args)
        self.assertIsNone(self.feed.artifact(*button))
        self.assertNotIn(child["id"], self.feed.frame([child["id"]])["excerpts"])

    def test_completion_and_normal_polls_preserve_the_same_offer(self):
        button = self.button(self.write())
        for event, fields in (
            ("assistant_text", {"text": "ordinary output"}),
            ("tool_call", {"name": "read", "call_id": "read"}),
            ("tool_result", {"call_id": "read", "is_error": False}),
            ("turn_finished", {"status": "done"}),
        ):
            self.emit(event, **fields)
            self.assertEqual(button, self.button(button[-1]))
            self.assertEqual(self.feed.artifact(*button), ("html", _PAGE.encode()))
        self.emit("turn_started", runner="api")
        self.assertIsNone(self.feed.artifact(*button))

    def test_replaced_retracted_cleared_or_hidden_receipt(self):
        baseline = self.db.execute("SELECT * FROM agent_chat_sessions").fetchone()
        for sql in (
            "UPDATE agent_chat_events SET payload=json_set(payload,'$.is_error',json('true')) WHERE kind='tool_result'",
            "UPDATE agent_chat_sessions SET cleared_seq=1000",
            "DELETE FROM agent_chat_events WHERE kind='tool_result'",
            "UPDATE agent_chat_sessions SET surface='chat'",
            "UPDATE agent_chat_sessions SET cwd='/home/other/project'",
        ):
            with self.subTest(sql=sql):
                button = self.button(self.write())
                self.db.execute("BEGIN")
                self.db.execute(sql)
                self.assertEqual(self.feed.artifact(*button), ("html", _PAGE.encode()))
                self.db.execute("COMMIT")
                self.assertIsNone(self.feed.artifact(*button))
                self.db.execute(
                    "INSERT OR REPLACE INTO agent_chat_sessions VALUES(?,?,?,?,?,?)",
                    baseline,
                )
                self.emit("turn_started", runner="api")
        button = self.button(self.write())
        self.emit("conversation_cleared")
        self.assertIsNone(self.feed.artifact(*button))

    def test_rewrite_of_same_sequence_and_time_cannot_swap_document(self):
        button = self.button(self.write())
        self.db.execute(
            "UPDATE agent_chat_events SET payload=json_set(payload,'$.input.content',?) WHERE kind='tool_call'",
            ("<html><h1>Replacement</h1></html>",),
        )
        self.assertIsNone(self.feed.artifact(*button))
        self.denied(button[-1])
        self.denied(button[-1])
        self.assertEqual(
            self.feed.artifact(*self.button(self.write())), ("html", _PAGE.encode())
        )

    def test_expiration_future_times_and_unsuccessful_turns(self):
        at = self.write()
        self.emit("turn_finished", status="done")
        button = self.button(at)
        with patch("station.observation.time.time", return_value=at / 1000 + 901):
            self.assertIsNone(self.feed.artifact(*button))
            self.denied(at)
        self.emit("turn_started")
        self.denied(self.write(at=self.store.now + 100_000))
        for status in ("cancelled", "failed", "unknown"):
            self.emit("turn_started")
            button = self.button(self.write())
            self.emit("turn_finished", status=status)
            self.assertIsNone(self.feed.artifact(*button))
            self.denied(button[-1])

    def test_failed_pending_duplicate_or_overlapping_edit_revokes_previous_offer(self):
        button = self.button(self.write())
        self.emit(
            "tool_call", name="Edit", call_id="edit", input={"path": "site/index.html"}
        )
        self.assertIsNone(self.feed.artifact(*button))
        self.emit("tool_result", call_id="edit", is_error=True)
        self.denied(button[-1])
        button = self.button(self.write())
        self.emit(
            "tool_result", call_id=str(self.store.seqs["main"] - 2), is_error=False
        )
        self.assertIsNone(self.feed.artifact(*button))
        self.emit(
            "tool_call",
            name="Write",
            call_id="pending",
            input={"path": "site/index.html"},
        )
        self.denied(self.write())
        self.emit("tool_result", call_id="pending", is_error=False)
        self.denied(self.store.now)

    def test_same_timestamp_is_ambiguous_even_with_distinct_positive_calls(self):
        at = self.store.now + 100
        button = self.button(self.write(at=at))
        self.write(args={"path": "other.html", "content": _PAGE}, at=at)
        self.assertIsNone(self.feed.artifact(*button))
        self.denied(at)
        self.button(self.write(at=at + 1))

    def test_incomplete_turn_and_late_receipts_do_not_authorize_transfers(self):
        button = self.button(self.write())
        self.emit("turn_finished", status="done")
        self.emit("tool_result", call_id="late", is_error=False)
        self.assertIsNone(self.feed.artifact(*button))
        self.emit("turn_started", runner="api")
        for _ in range(25):
            at = self.write()
        self.assertTrue(self.feed.roster()["agents"][0]["limited"])
        self.denied(at)
        self.emit("turn_started", runner="api")
        self.emit("tool_call", raw="malformed")
        self.denied(self.write())

    def test_later_success_never_falls_back_to_an_older_document(self):
        for name, args in (
            ("Write", {"path": "data.json", "content": "{}"}),
            ("delete_file", {"path": "site/index.html"}),
            ("Edit", {"path": "site/index.html", "oldText": "old", "newText": _PAGE}),
            ("Write", {"path": "site/index.html", "content": "x" * 270_000}),
        ):
            button = self.button(self.write())
            at = self.write(name, args)
            self.assertIsNone(self.feed.artifact(*button))
            self.denied(at)

    def test_remote_flags_without_trust_configuration(self):
        button = self.button(self.write())
        for field in ("computer_id", "cloud_repo"):
            self.db.execute(f"ALTER TABLE agent_chat_sessions ADD COLUMN {field} TEXT")
            self.db.execute(f"UPDATE agent_chat_sessions SET {field}='elsewhere'")
            self.assertIsNone(self.feed.artifact(*button))
            self.denied(button[-1])
            self.db.execute(f"UPDATE agent_chat_sessions SET {field}=NULL")
            button = self.button(self.write())

    def test_cwd_must_be_a_local_project_not_a_profile_or_broad_folder(self):
        for cwd in (
            "",
            "relative",
            "/",
            "/tmp",
            "/home/person",
            "/home/person/Desktop",
            "C:\\",
            "C:\\Users\\person",
            "C:\\Users\\person\\Downloads",
            r"\\server\shared\workspace",
            "/home/person/.hidden/site",
            "/work/../bad",
        ):
            with self.subTest(cwd=cwd):
                self.db.execute("UPDATE agent_chat_sessions SET cwd=?", (cwd,))
                self.denied(self.write())
        self.db.execute("UPDATE agent_chat_sessions SET cwd='/home/person/project'")
        button = self.button(
            self.write(
                args={"path": "/home/person/project/index.html", "content": _PAGE}
            )
        )
        self.assertEqual(self.feed.artifact(*button), ("html", _PAGE.encode()))

    def test_no_trust_expansion_or_ambiguous_paths(self):
        other = Path("D:/Checkouts/Another")
        self.feed = StudioFeed(self.store.root, [other], linked={Path(_CWD): [other]})
        for path in (
            "D:/Checkouts/Another/index.html",
            _CWD + "2/index.html",
            "../other.html",
            r"\\network\folder\site.html",
            "NUL.html",
            "sub/./index.html",
            "vault/index.html",
            "secrets.html",
            ".hidden/index.html",
            "note.txt",
        ):
            with self.subTest(path=path):
                at = self.write(
                    args={"path": path, "content": _PAGE},
                    output={"diffs": [{"path": path, "oldText": "", "newText": _PAGE}]},
                )
                self.denied(at)

    def test_no_proposals_generic_output_or_partial_updates(self):
        self.emit(
            "tool_call",
            name="Write",
            input={"path": "p.html", "content": _PAGE},
            call_id="proposal",
        )
        self.denied(self.store.now)
        self.emit("tool_result", call_id="proposal", is_error=False, status="declined")
        self.denied(self.store.now)
        for name in (
            "Edit",
            "Bash",
            "append_file",
            "remote.Write",
            "multiedit",
            "file_change",
        ):
            self.denied(self.write(name))
        self.denied(
            self.write(
                args={"path": "p.html"},
                output={"diffs": [{"path": "p.html", "oldText": "", "newText": _PAGE}]},
            )
        )
        base = {"path": "site/index.html", "content": _PAGE}
        for extra in (
            {"truncated": True},
            {"append": True},
            {"partial": True},
            {"file_path": "other.html"},
            {"Content": _PAGE},
            {"changes": [base]},
            {"command": "view"},
        ):
            self.denied(self.write(args=base | extra))
        for patch_text in (
            "*** Begin Patch\n*** Update File: p.html\n@@\n+<h1>Added</h1>\n*** End Patch",
            "*** Begin Patch\n*** Add File: p.html\n+<h1>Added</h1>",
            "*** Begin Patch\n*** Add File: p.html\n+<h1>Added</h1>\n*** Add File: q.html\n+more\n*** End Patch",
            "*** Begin Patch\n*** Add File: p.html\n-removed\n+<h1>Added</h1>\n*** End Patch",
        ):
            self.denied(self.write("apply_patch", {"patch": patch_text}))

    def test_conflicting_clipped_malformed_and_unsuccessful_results(self):
        diff = {"path": "site/index.html", "oldText": "", "newText": _PAGE}
        for output in (
            {"diffs": [diff, diff]},
            {"diffs": [diff, None]},
            {"diffs": []},
            {"diffs": [diff | {"truncated": True}]},
            {"diffs": [diff | {"path": "other.html"}]},
            {"diffs": [diff | {"newText": "<h1>Replacement</h1>"}]},
            {"diffs": [diff], "truncated": True},
            {"is_error": True},
            {"success": False},
            {"ok": False},
            {"status": "waiting"},
            {"path": "other.html"},
            "Failed to write",
            '{"diffs":[',
            '{"diffs":[],"diffs":[]}',
            {
                "diffs": [
                    {
                        "path": diff["path"],
                        "patch": "--- /dev/null\n+++ b/other.html\n@@ -0,0 +1,1 @@\n+"
                        + _PAGE,
                    }
                ]
            },
        ):
            self.denied(self.write(output=output))
        self.denied(self.write(truncated=True))
        self.denied(self.write(diffs=[diff], output={"diffs": [diff]}))
        self.denied(
            self.write(
                args='{"path":"p.html","path":"q.html","content":"<h1>Sample</h1>"}'
            )
        )
        self.emit(
            "tool_call",
            name="Write",
            call_id="duplicate",
            input={"path": "p.html", "content": _PAGE},
        )
        at = self.emit(
            "tool_result",
            raw='{"turn_id":"t","call_id":"duplicate","is_error":false,"is_error":true}',
        )
        self.denied(at)

    def test_scan_entire_body_for_sensitive_or_clipped_content(self):
        prefix = "<html>\n" + "<p>Example</p>\n" * 14
        for line in (
            "token = hidden",
            "to&#107;en = hidden",
            "pass<span>word</span>",
            "api_key = hidden",
            "jo@example.org",
            "https://example.org",
            "a" * 64,
            "-----BEGIN KEY-----",
            "control\u202e",
            "\0",
            "\x1b[A",
            "[truncated]",
            "<script>test()</script>",
            "<input value='hidden'>",
            "…",
        ):
            with self.subTest(line=line):
                self.denied(
                    self.write(
                        args={"path": "p.html", "content": prefix + line + "\n</html>"}
                    )
                )
        for body in ("<html><h1>Incomplete</h1>", "text only", ""):
            self.denied(self.write(args={"path": "p.html", "content": body}))
        for body in (
            _OBJ + "# credential\n",
            "v 1 0 0\n",
            _OBJ + "mtllib other.mtl\n",
            _OBJ + "call program\n",
            _OBJ + "f x y z\n",
            _OBJ + "v words are invalid\n",
        ):
            self.denied(self.write(args={"path": "part.obj", "content": body}))

    def test_utf8_byte_limit_includes_bytes_beyond_display_excerpt(self):
        prefix = "<html>\n" + "<p>Café</p>\n" * 100
        remaining = 180_000 - len((prefix + "</html>").encode())
        body = prefix + ("<p>Text</p>\n" * 16_000)[:remaining] + "</html>"
        self.assertEqual(len(body.encode()), 180_000)
        at = self.write(args={"path": "site.html", "content": body})
        self.assertEqual(self.feed.artifact(*self.button(at)), ("html", body.encode()))
        self.denied(self.write(args={"path": "site.html", "content": body + " "}))
