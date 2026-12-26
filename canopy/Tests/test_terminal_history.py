"""Isolated receipt streams and a fake native datagram transport."""

from __future__ import annotations

import copy
import json
import unittest
from unittest.mock import patch

from Tests import test_observation as fixtures
from station.control import Tunnel
from station.observation import StudioFeed


class TerminalHistory(unittest.TestCase):
    def setUp(self):
        work = self.work = fixtures.ObservationTests()
        work.setUp()
        self.addCleanup(work.doCleanups)
        work.now -= 3000
        self.emit = work.emit
        self.agent = work.agent
        self.feed = work.feed
        self.uid = work.start()

    def call(self, operation="npm test", key="build", tool="RunCommand", **fields):
        args = operation if isinstance(operation, dict) else {"command": operation}
        return self.emit("tool_call", call_id=key, name=tool, input=args, **fields)

    def done(self, key="build", *, is_error=False, **fields):
        return self.emit("tool_result", call_id=key, is_error=is_error, **fields)

    def history(self):
        return self.agent()["terminal"]

    def test_interleaved_results_keep_call_order_and_current_shell(self):
        first = self.call(
            {"cmd": "python -m pytest -k hidden"}, "a", "functions.exec_command"
        )
        second = self.call({"CommandLine": "cmake --build private"}, "b")
        entries = [
            ["python -m pytest", "running", first, None],
            ["cmake --build", "running", second, None],
        ]
        self.assertEqual(self.history(), entries)
        self.done("b", output={"exitCode": 0, "stdout": "private"})
        entries[1][1::2] = ["done", 0]
        self.assertEqual(self.history(), entries)
        self.done("a", is_error=True, output='{"noise":"hidden"}' + "\n[exit -1]")
        entries[0][1::2] = ["error", -1]
        self.assertEqual(self.history(), entries)
        self.assertEqual(self.agent()["shell"], "cmake --build")
        self.assertEqual(self.agent()["shell_state"], "done")
        self.assertNotIn("hidden", str(self.feed.frame([self.uid])["agents"]))

    def test_no_inferred_exit_and_no_conflicting_code(self):
        expected = []
        for fields, state, code in (
            ({"status": "succeeded"}, "done", None),
            ({"output": "private\n[exit +32]"}, "error", 32),
            ({"is_error": True, "output": "failed"}, "error", None),
            ({"output": {"status": "interrupted"}}, "cancelled", None),
            ({"output": '{"exitCode":4,"stdout":"private"}'}, "error", 4),
            ({"exit_code": 6, "output": "[exit 5]"}, "error", None),
            ({"exitCode": 0, "is_error": True}, "error", None),
            ({"exit_code": 2**40}, "error", None),
            ({"exitCode": -2147483648}, "error", -2147483648),
            ({"exitCode": 4294967295}, "error", 4294967295),
        ):
            stamp = self.call("cargo check --hidden", tool="acp_terminal")
            self.done(**fields)
            expected.append(["cargo check", state, stamp, code])
            self.assertEqual(self.history(), expected[-6:])

    def test_rapid_operations_retain_the_last_six_eligible_commands(self):
        expected = []
        for i in range(10):
            stamp = self.call(
                ["npm", "run", "build", "--", "private"], f"n{i}", "execute"
            )
            self.done(f"n{i}", output={"exit_code": i})
            expected.append(["npm run build", "error" if i else "done", stamp, i])
        self.call("git status", key="bad")
        self.done("bad", is_error=0, exit_code=0)
        self.call("rg hidden", key="badexit")
        self.done("badexit", output={"exitCode": False})
        self.assertEqual(self.history(), expected[-6:])
        self.assertEqual(self.agent()["shell_state"], "unknown")

    def test_actors_with_shared_call_ids_never_share_history(self):
        self.emit("subagent_started", agent_id="delegate", runner="acp")
        first = self.call("ninja hidden")
        second = self.call("vitest private", agent_id="delegate")
        self.done(agent_id="delegate", output={"exitCode": 13})
        self.done(agent_id="unknown", output={"exitCode": 77})
        self.done(turn_id="earlier", output={"exitCode": 12})
        self.work.session("elsewhere")
        self.emit("turn_started", runner="api", sid="elsewhere")
        self.done(sid="elsewhere", output={"exitCode": 21})

        def people():
            people = self.feed.roster()["agents"]
            return {p["shell"]: p["terminal"] for p in people if p["shell"]}

        self.assertEqual(
            people(),
            {
                "ninja": [["ninja", "running", first, None]],
                "vitest": [["vitest", "error", second, 13]],
            },
        )
        self.done(exit_code=0)
        self.assertEqual(people()["ninja"], [["ninja", "done", first, 0]])
        self.emit("turn_started", runner="api")
        self.assertFalse(people())

    def test_duplicate_and_malformed_receipts_cannot_fabricate_history(self):
        self.call()
        self.done(exit_code=0)
        self.done(exit_code=22)
        self.assertEqual(self.history(), [])
        self.call("python3 -m unittest")
        self.call("go build")
        self.done()
        self.done()
        self.assertEqual(self.history(), [])
        self.call()
        self.emit(
            "tool_result",
            raw='{"turn_id":"t","call_id":"build","is_error":false,"exit_code":0,"exit_code":3}',
        )
        self.assertEqual(self.history(), [])
        self.call("npm run test", key="active")
        self.emit("tool_result", raw="{")
        self.assertEqual(self.history(), [])
        self.assertEqual(self.agent()["shell_state"], "unknown")

    def test_pending_calls_leave_on_stop_expiry_or_replacement(self):
        self.call("npm test")
        self.call("npm run build", key="other")
        self.emit("turn_finished", status="interrupted")
        self.done(exit_code=0)
        self.assertEqual(self.history(), [])
        self.emit("turn_started", runner="api")
        self.call()
        with patch(
            "station.observation.time.time",
            return_value=(self.work.now + 901000) / 1000,
        ):
            self.assertEqual(self.history(), [])
        self.emit("turn_started", runner="api")
        self.call()
        self.emit("runner_switched", to_runner="another-cli")
        self.done(exit_code=0)
        self.assertEqual(self.history(), [])

    def test_old_truncated_call_and_backdated_receipts_are_ineligible(self):
        self.call()
        self.work.db.execute("BEGIN")
        for _ in range(385):
            self.emit("reasoning", text="private")
        self.done(exit_code=0)
        self.work.db.commit()
        self.assertEqual(self.history(), [])
        stamp = self.call()
        self.done(exit_code=0, at=stamp - 1)
        self.assertEqual(self.history(), [])
        self.call(at=253402214399001)
        self.done(exit_code=2)
        self.assertEqual(self.history(), [])

    def test_filtered_labels_and_outputs_never_become_command_text(self):
        for command in (
            "curl https://hidden.invalid",
            "pytest || echo private",
            "python" + " a" * 280,
            "rm private",
            "ls --help",
            "npm test\ncat hidden",
        ):
            self.call(command)
            self.done(output="private\n[exit 0]")
            self.assertEqual(self.history(), [])
            self.assertEqual(self.agent()["shell"], "Shell")
        stamp = self.call(
            {"cmd": "git push https://hidden.invalid/path?secret=private"}
        )
        self.done(output='{"stdout":"hidden","stderr":"private"}')
        self.assertEqual(self.history(), [["git", "done", stamp, None]])
        frame = self.feed.frame([self.uid])
        steps = json.dumps(frame["work"])
        for fragment in ("https://", "secret", "stderr", "stdout", "exit 0"):
            self.assertNotIn(fragment, steps)
        data = json.dumps(frame["agents"])
        for fragment in (
            "private",
            "hidden",
            "https://",
            "push",
            "stderr",
            "stdout",
            "--help",
            "exit 0",
        ):
            self.assertNotIn(fragment, data)

    def test_conflicting_command_aliases_are_not_a_history_receipt(self):
        for args in (
            {"command": "ruff check", "cmd": "python -m build"},
            '{"cmd":"pytest","cmd":"git"}',
            '{"command_line":"cmake --build","CommandLine":"cargo test"}',
        ):
            with self.subTest(args=args):
                self.emit("turn_started", runner="api")
                self.emit("tool_call", call_id="a", name="RunCommand", input=args)
                self.assertEqual(self.history(), [])
                self.done("a", exitCode=0)
                self.assertEqual(self.history(), [])
                self.assertEqual(self.agent()["shell_state"], "done")

    def test_reused_identifier_after_a_conflict_requires_a_new_turn(self):
        self.call()
        self.done(exit_code=0)
        self.done(exit_code=44)
        self.call("mvn test")
        self.done(exit_code=0)
        self.assertEqual(self.history(), [])
        self.emit("turn_started", runner="api")
        stamp = self.call("mvn test")
        self.done(exit_code=0)
        self.assertEqual(self.history(), [["mvn test", "done", stamp, 0]])

    def test_previous_turn_timestamp_cannot_start_a_terminal_line(self):
        self.call(at=self.work.now - 200)
        self.done(exit_code=0)
        self.assertEqual(self.history(), [])

    def test_history_is_independent_of_cached_rows(self):
        stamp = self.call()
        self.done(exit_code=0)
        for _ in range(2):
            first = self.agent()
            first["terminal"][0][0] = "private"
            first["terminal"].clear()
            self.assertEqual(self.history(), [["npm test", "done", stamp, 0]])
        fresh = StudioFeed(self.work.root)
        self.assertEqual(fresh.roster(), self.feed.roster())


class FakeTransport:
    def __init__(self):
        self.sent = []

    def sendto(self, block, peer):
        self.sent.append(block)


class NativeHistoryBudget(unittest.TestCase):
    def setUp(self):
        self.channel = Tunnel(lambda _: None)
        self.transport = FakeTransport()
        self.channel.transport = self.transport
        self.channel.peer = ("127.0.0.1", 17291)

    def test_focus_hint_does_not_depend_on_an_open_file_or_an_old_connection(self):
        stamp = 1682000000000
        history = [["python3 -m ruff check", "done", stamp + i, 0] for i in range(6)]
        row = {"label": "Studio", "terminal": history, "shell": "python3 -m ruff check"}
        actors = [row.copy() for _ in range(38)]
        outgoing = {"type": "frame", "agents": actors, "padding": "x" * 54000}
        session = self.channel.nonce
        peer = self.channel.peer

        def packet(nonce, seat):
            return json.dumps(
                {"type": "stats", "nonce": nonce, "selected": seat}
            ).encode()

        def seats():
            self.channel.send(outgoing)
            block = self.transport.sent[-1]
            self.assertLessEqual(len(block), 61500)
            return [
                i
                for i, item in enumerate(json.loads(block)["agents"])
                if item.get("terminal")
            ]

        self.channel.datagram_received(packet(session, 21), peer)
        self.channel.datagram_received(packet("invalid", 5), peer)
        self.assertEqual(seats(), [21])
        self.channel.reset()
        self.channel.datagram_received(packet(session, 21), peer)
        self.assertIsNone(self.channel.peer)
        self.channel.datagram_received(packet(self.channel.nonce, -1), peer)
        self.assertEqual(seats(), [])
        self.assertTrue(all(item["terminal"] == history for item in actors))

    def test_secondary_history_yields_first_without_mutation(self):
        agent = {
            "id": "a" * 20,
            "receipt": "b" * 20,
            "thread": "c" * 64,
            "badge": "ABCDEF",
            "label": "𠮷" * 48,
            "runner": "𠮷" * 48,
            "project": "𠮷" * 80,
            "state": "running",
            "activity": "testing",
            "active": True,
            "updated_ms": 1700000000000,
            "shell": "python -m ruff check",
            "shell_state": "running",
            "checks_passed": 384,
            "checks_failed": 384,
            "files": 768,
            "limited": False,
            "recent": [
                ["delegating", "cancelled", 1700000000000 + i] for i in range(4)
            ],
            "terminal": [
                ["python3 -m ruff check", "cancelled", 1700000000000 + i, 4294967295]
                for i in range(6)
            ],
        }
        actors = [agent.copy() for _ in range(38)]
        actors[3]["excerpt"] = {
            "agent_id": agent["id"],
            "name": "𠮷" * 119 + ".html",
            "lines": ["𠮷" * 120] * 12,
            "kind": "code",
            "at_ms": 1700000000000,
        }
        outgoing = {
            "type": "frame",
            "agents": actors,
            "site": {"heading": "a" * 6400},
            "words": {"probe": "b" * 2800},
            "history": {"series": [4] * 7},
        }
        before = copy.deepcopy(outgoing)
        self.channel.send(outgoing)
        packet = self.transport.sent[-1]
        self.assertLessEqual(len(packet), 61500)
        received = json.loads(packet)
        self.assertEqual(received["agents"][3]["excerpt"], actors[3]["excerpt"])
        self.assertEqual(received["agents"][3]["terminal"], actors[3]["terminal"])
        for index, row in enumerate(received["agents"]):
            self.assertNotIn("thread", row)
            self.assertEqual(row["shell"], agent["shell"])
            self.assertEqual(row["recent"], agent["recent"])
            if index != 3:
                self.assertFalse(row.get("terminal"))
        self.assertEqual(outgoing, before)
