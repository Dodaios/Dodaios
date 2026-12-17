"""Receipt-only desktop activity from synthetic, local SQLite fixtures."""

import json
import unittest

from Tests import test_observation as fixtures
from station import observation


class ActivityTests(unittest.TestCase):
    def setUp(self):
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        store.now -= 30_000
        self.emit, self.feed = store.emit, store.feed
        self.uid = store.start()

    def actor(self, uid=None):
        return next(
            a for a in self.feed.roster()["agents"] if a["id"] == (uid or self.uid)
        )

    def pass_tail(self, count=390):
        self.store.db.execute("BEGIN")
        for _ in range(count):
            self.emit("reasoning", text="hidden")
        self.store.db.commit()

    def test_long_turn_preserves_real_ancestry_and_runner_without_old_evidence(self):
        self.emit("subagent_started", agent_id="a", runner="first-cli")
        self.emit("subagent_started", agent_id="b", parent_agent_id="a", runner="acp")
        self.store.write(
            "Write", {"path": "old.py", "content": "earlier()"}, agent_id="b"
        )
        initial = self.feed.roster()["agents"]
        parent = next(row for row in initial if row["parent_id"] == self.uid)
        child = next(row for row in initial if row["parent_id"] == parent["id"])
        self.assertEqual(self.feed.excerpt(child["id"])["lines"], ["earlier()"])
        self.pass_tail(2300)
        self.emit(
            "tool_call",
            agent_id="b",
            call_id="edit2",
            name="write_file",
            input={"path": "new.py", "content": "fresh()"},
        )
        frame = self.feed.frame([child["id"]])
        self.assertFalse(frame["excerpts"])
        self.assertEqual(len(frame["agents"]), 3)
        live = self.actor(child["id"])
        self.assertEqual(
            (live["runner"], live["parent_id"], live["receipt"]),
            ("acp", parent["id"], child["receipt"]),
        )
        self.assertTrue(live["limited"])
        self.assertEqual((live["activity"], live["files"]), ("writing", 0))
        self.assertEqual(self.actor()["activity"], "delegating")
        self.assertEqual(self.actor(parent["id"])["activity"], "delegating")
        self.emit("tool_result", agent_id="b", call_id="edit2", is_error=False)
        self.assertEqual(self.feed.excerpt(child["id"])["lines"], ["fresh()"])
        self.assertNotIn("earlier", str(self.feed.frame([child["id"]])))

    def test_earlier_finish_prevents_late_work_and_preserves_a_runner_change(self):
        self.emit("subagent_started", agent_id="c", runner="original-cli")
        self.emit("runner_switched", agent_id="c", to_runner="changed-cli")
        self.emit("subagent_finished", agent_id="c", status="done")
        self.emit("runner_switched", agent_id="c", to_runner="late-cli")
        self.pass_tail()
        self.store.write(
            "Write", {"path": "late.py", "content": "late()"}, agent_id="c"
        )
        row = next(a for a in self.feed.roster()["agents"] if a["id"] != self.uid)
        self.assertEqual((row["runner"], row["state"]), ("changed-cli", "done"))
        self.assertIsNone(self.feed.excerpt(row["id"]))
        self.assertEqual(
            (self.actor()["activity"], self.actor()["runner"]), ("thinking", "api")
        )

    def test_reused_turn_does_not_inherit_start_metadata(self):
        self.emit("subagent_started", agent_id="a", runner="earlier-cli")
        self.emit("turn_finished", status="done")
        self.emit("turn_started", runner="current-cli")
        self.pass_tail()
        self.emit("tool_call", agent_id="a", call_id="x", name="read")
        orphan = next(a for a in self.feed.roster()["agents"] if a["id"] != self.uid)
        self.assertEqual((orphan["parent_id"], orphan["runner"]), ("", "unknown"))
        self.assertEqual(self.actor()["activity"], "thinking")

    def test_missing_start_beyond_lifecycle_budget_does_not_forge_a_link(self):
        self.emit("subagent_started", agent_id="a", runner="earlier-cli")
        for _ in range(observation._LIFECYCLE_LIMIT):
            self.emit("runner_switched", to_runner="current-cli")
        self.pass_tail()
        self.emit("tool_call", agent_id="a", call_id="x", name="test")
        orphan = next(a for a in self.feed.roster()["agents"] if a["id"] != self.uid)
        self.assertEqual((orphan["parent_id"], orphan["runner"]), ("", "unknown"))
        self.assertEqual(self.actor()["activity"], "thinking")
        self.assertEqual(self.actor()["runner"], "current-cli")

    def test_malformed_start_cannot_claim_lead_or_its_runner(self):
        self.emit(
            "subagent_started", agent_id="bad-parent", parent_agent_id={"bad": True}
        )
        self.emit(
            "subagent_started",
            raw='{"turn_id":"t","agent_id":"ambiguous","parent_agent_id":"a","parent_agent_id":""}',
        )
        self.pass_tail()
        self.emit("tool_call", agent_id="ambiguous", call_id="x", name="test")
        peers = [a for a in self.feed.roster()["agents"] if a["id"] != self.uid]
        self.assertEqual(len(peers), 2)
        for peer in peers:
            self.assertEqual((peer["parent_id"], peer["runner"]), ("", "unknown"))
        self.assertEqual(self.actor()["activity"], "thinking")

    def test_sparse_sequences_cross_the_lifecycle_window_without_guessing(self):
        self.emit("subagent_started", agent_id="a", runner="first-cli")
        # Metadata at the first included sequence is still authoritative.
        self.store.seqs["main"] += observation._LIFECYCLE_WINDOW + observation._TAIL - 2
        self.emit("tool_call", agent_id="a", call_id="r", name="read")
        known = next(a for a in self.feed.roster()["agents"] if a["id"] != self.uid)
        self.assertEqual((known["runner"], known["parent_id"]), ("first-cli", self.uid))
        self.emit("tool_result", agent_id="a", call_id="r", is_error=False)
        unknown = self.actor(known["id"])
        self.assertEqual((unknown["runner"], unknown["parent_id"]), ("unknown", ""))
        self.assertTrue(unknown["limited"])
        self.assertEqual(unknown["recent"][0][:2], ["reading", "done"])

    def test_turn_finished_outside_tail_keeps_late_evidence_out(self):
        self.emit("subagent_started", agent_id="a", runner="child-cli")
        self.emit("turn_finished", status="done")
        self.pass_tail()
        self.store.write(
            "Write", {"path": "late.py", "content": "late()"}, agent_id="a"
        )
        self.assertEqual(self.actor()["state"], "done")
        peer = next(a for a in self.feed.roster()["agents"] if a["id"] != self.uid)
        self.assertEqual(peer["state"], "stale")
        self.assertFalse(self.feed.frame([self.uid, peer["id"]])["excerpts"])

    def test_only_the_four_newest_matched_receipts_in_sequence_order(self):
        stamp = self.store.now
        expected = []
        for i, (name, phase) in enumerate(
            (
                ("read_file", "reading"),
                ("search", "searching"),
                ("delegate", "delegating"),
                ("mcp__hidden__unrecognized", "working"),
                ("Write", "writing"),
                ("run_tests", "testing"),
                ("compile", "building"),
                ("Bash", "shell"),
            )
        ):
            self.emit(
                "tool_call",
                call_id="hidden",
                name=name,
                input={
                    "path": "hidden.py",
                    "command": "git hidden",
                    "content": "hidden()",
                },
            )
            self.assertEqual(self.actor()["recent"], expected[:4])
            outcome = ("done", "cancelled", "error")[i % 3]
            at = self.emit(
                "tool_result",
                call_id="hidden",
                output={"text": "hidden"},
                is_error=outcome == "error",
                status=outcome,
                at=stamp
                - i // 2,  # Equal or decreasing timestamps are not sequence IDs.
            )
            expected.insert(0, [phase, outcome, at])
            self.emit("reasoning", text="hidden")
            self.emit("assistant_text", text="hidden")
            self.assertEqual(self.actor()["recent"], expected[:4])
            self.assertNotIn("hidden", json.dumps(self.feed.roster()))
        self.emit("turn_finished", status="done")
        self.assertEqual(self.actor()["recent"], expected[:4])
        self.emit("tool_result", call_id="hidden", is_error=False)
        self.assertEqual(self.actor()["recent"], expected[:4])
        self.emit("turn_started", runner="api")
        self.assertEqual(self.actor()["recent"], [])

    def test_structured_and_encoded_outcomes_never_promote_nonfinal_or_failed_edits(
        self,
    ):
        for status, expected in (
            ({"status": "in_progress"}, "unknown"),
            ({"status": "unknown"}, "unknown"),
            ({"status": "waiting"}, "unknown"),
            ({"status": "timed_out"}, "error"),
            ({"status": "failed"}, "error"),
            ({"status": "INTERRUPTED"}, "cancelled"),
            ({"status": "declined"}, "cancelled"),
            ({"ok": False}, "error"),
            ({"success": False}, "error"),
            ({"is_error": True}, "error"),
            ({"exitCode": 7}, "error"),
            ({"exit_code": False}, "unknown"),
            ({"is_error": 0}, "unknown"),
            ({"success": "false"}, "unknown"),
            ({"ok": None}, "unknown"),
            ({"status": "succeeded", "exitCode": 0}, "done"),
        ):
            for output in (status, json.dumps(status)):
                with self.subTest(output=output):
                    self.emit("turn_started", runner="api")
                    self.emit(
                        "tool_call",
                        call_id="s",
                        name="Bash",
                        input={"command": "pytest hidden"},
                    )
                    at = self.emit(
                        "tool_result",
                        call_id="s",
                        is_error=False,
                        status="done",
                        exit_code=0,
                        output=output,
                    )
                    row = self.actor()
                    self.assertEqual(row["shell_state"], expected)
                    self.assertEqual(row["checks_passed"], int(expected == "done"))
                    self.assertEqual(row["checks_failed"], int(expected == "error"))
                    self.assertEqual(
                        row["recent"],
                        [] if expected == "unknown" else [["testing", expected, at]],
                    )
                    self.store.write(
                        "Write",
                        {"path": "safe.py", "content": "example()"},
                        result=output,
                    )
                    self.assertEqual(
                        bool(self.feed.excerpt(self.uid)), expected == "done"
                    )

    def test_ambiguous_failed_and_unmatched_receipts_never_claim_success(self):
        self.emit("tool_result", call_id="orphan", is_error=False)
        for raw in (
            '{"is_error":false,"is_error":true}',
            '{"is_error":false,"output":{"ok":true,"ok":false}}',
            '{"is_error":false,"output":"{\\"ok\\":true,\\"ok\\":false}"}',
            '{"is_error":false,"output":"{\\"status\\": "}',
            '{"is_error":false,"status":null}',
            '{"is_error":false,"exit_code":false}',
            '{"status":"done"}',
        ):
            self.emit("tool_call", call_id="a", name="test")
            self.emit("tool_result", raw='{"turn_id":"t","call_id":"a",' + raw[1:])
        self.emit("tool_call", call_id="b", name="read")
        self.emit("tool_result", call_id="b", is_error=False, at=-1)
        self.emit("tool_call", call_id="c", name="Edit")
        self.emit("tool_call", call_id="c", name="Edit")
        self.emit("tool_result", call_id="c", is_error=False)
        self.assertEqual(self.actor()["checks_passed"], 0)
        self.assertEqual(self.actor()["recent"], [])
        self.assertEqual(self.actor()["activity"], "thinking")

    def test_pending_tools_take_priority_and_only_live_direct_children_delegate(self):
        self.emit("subagent_started", agent_id="a")
        child = next(a["id"] for a in self.feed.roster()["agents"] if a["parent_id"])
        self.assertEqual(self.actor()["activity"], "delegating")
        self.assertEqual(self.actor(child)["activity"], "thinking")
        self.emit("subagent_started", agent_id="b", parent_agent_id="a")
        self.assertEqual(self.actor(child)["activity"], "delegating")
        self.emit("tool_call", agent_id="a", call_id="shared", name="read")
        self.emit("tool_call", call_id="shared", name="Edit")
        self.emit("reasoning", text="hidden")
        self.emit("assistant_text", agent_id="a", text="hidden")
        self.assertEqual(self.actor()["activity"], "writing")
        self.assertEqual(self.actor(child)["activity"], "reading")
        self.emit("approval_required", agent_id="a")
        self.assertEqual(self.actor(child)["activity"], "waiting")
        self.emit("approval_resolved", agent_id="a")
        self.assertEqual(self.actor(child)["activity"], "reading")
        at = self.emit("tool_result", agent_id="a", call_id="shared", is_error=False)
        self.assertEqual(self.actor(child)["activity"], "delegating")
        self.assertEqual(self.actor(child)["recent"], [["reading", "done", at]])
        self.assertEqual(self.actor()["recent"], [])
        self.emit("subagent_finished", agent_id="b", status="done")
        self.assertEqual(self.actor(child)["activity"], "thinking")
        self.assertEqual(self.actor()["activity"], "writing")
        self.emit("tool_result", call_id="shared", is_error=True)
        self.assertEqual(self.actor()["activity"], "delegating")
        self.emit("subagent_finished", agent_id="a", status="done")
        self.assertEqual(self.actor()["activity"], "thinking")

    def test_no_aliasing_with_cached_rows_or_cross_turn_data(self):
        self.emit("tool_call", call_id="s", name="search")
        at = self.emit("tool_result", call_id="s", is_error=False)
        for _ in range(2):
            recent = self.actor()["recent"]
            self.assertEqual(recent, [["searching", "done", at]])
            recent[0][0] = "injected"
            recent.clear()
        self.emit("conversation_cleared")
        self.assertEqual(self.actor()["recent"], [])
        self.assertEqual(self.actor()["activity"], "idle")

    def test_conflicting_second_receipts_retract_only_the_matching_call(self):
        self.emit("tool_call", call_id="s", name="Bash", input={"command": "pytest"})
        first = self.emit("tool_result", call_id="s", is_error=False)
        self.emit("tool_call", call_id="s", name="Bash", input={"command": "pytest"})
        self.emit("tool_result", call_id="s", is_error=False)
        self.store.write("Write", {"path": "src/example.py", "content": "example()"})
        self.assertEqual(self.actor()["checks_passed"], 2)
        self.assertTrue(self.feed.excerpt(self.uid))
        self.emit("tool_result", call_id="s", is_error=True)
        self.emit("tool_result", call_id="edit", is_error=True)
        self.assertEqual(self.actor()["checks_passed"], 1)
        self.assertEqual(self.actor()["checks_failed"], 0)
        self.assertEqual(self.actor()["recent"], [["testing", "done", first]])
        self.assertEqual(self.actor()["shell_state"], "unknown")
        self.assertIsNone(self.feed.excerpt(self.uid))

    def test_duplicate_identity_fields_cannot_cross_actor_boundaries(self):
        self.emit("tool_call", call_id="s", name="test")
        self.emit(
            "tool_result",
            raw='{"turn_id":"t","call_id":"s","agent_id":"","agent_id":"b","is_error":false}',
        )
        self.assertEqual(self.actor()["checks_passed"], 0)
        self.assertEqual(self.actor()["recent"], [])
        self.assertTrue(self.actor()["limited"])

    def test_nested_delegate_keeps_direct_parent_current_but_stale_children_do_not(
        self,
    ):
        old = self.store.now - 1_000_000
        self.emit("subagent_started", agent_id="a", at=old)
        self.emit("subagent_started", agent_id="b", parent_agent_id="a", at=old)
        child = next(
            a["id"] for a in self.feed.roster()["agents"] if a["parent_id"] == self.uid
        )
        self.assertEqual(self.actor()["activity"], "thinking")
        self.assertEqual(self.actor(child)["activity"], "stale")
        self.emit("tool_call", agent_id="b", call_id="r", name="read")
        self.assertEqual(self.actor(child)["activity"], "delegating")
        self.assertEqual(self.actor()["activity"], "delegating")
        self.emit("subagent_finished", agent_id="b", status="done")
        self.assertEqual(self.actor(child)["activity"], "thinking")
        self.emit("subagent_finished", agent_id="a", status="done")
        self.emit("subagent_started", agent_id="c", parent_agent_id="absent")
        self.assertEqual(self.actor()["activity"], "thinking")
