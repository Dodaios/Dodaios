"""Commands, searches and opened files of a watched desk, from local fixtures."""

import json
import unittest

from Tests import test_observation as fixtures
from station.observation import _masked, _shown_command


class CommandTextTests(unittest.TestCase):
    def test_ordinary_commands_are_shown_as_typed(self):
        for command in (
            "git status --short",
            "python -m pytest tests/unit/test_store.py -q",
            "rg -n 'def build' src | head -20",
            "npm run build && npm test -- --watch=false",
            'git commit -m "Fix the save button"',
        ):
            with self.subTest(command=command):
                self.assertEqual(_shown_command(command), command)

    def test_runner_wrappers_reveal_only_the_inner_line(self):
        for raw in (
            "bash -lc 'git diff --stat'",
            '"C:\\Program Files\\PowerShell\\7\\pwsh.exe" -NoProfile -Command "git diff --stat"',
            json.dumps(["bash", "-lc", "git diff --stat"]),
            json.dumps({"CommandLine": "git diff --stat", "WaitMsBeforeAsync": 5}),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_shown_command(raw), "git diff --stat")

    def test_private_values_never_reach_a_desk(self):
        for command in (
            "curl -H 'Authorization: Bearer hunter2' https://example.com/v1",
            "curl -H Authorization: Bearer hunter2",
            "export API_TOKEN=hunter2",
            "$env:OPENAI_API_KEY = 'hunter2'",
            "mysql --password hunter2 -u root",
            "mysql --password=hunter2",
            "login --auth-token 'hunter2 hunter2'",
            "MY_SECRET='a hunter2 b' node app.js",
            "echo hunter2hunter2hunter2hunter2hunter2",
            "ssh hunter2@example.com",
            "cat C:\\Users\\hunter2\\notes.txt",
            "cat /home/hunter2",
            "cat C:\\Users\\Max hunter2\\notes.txt",
            'cat "C:\\Users\\Max hunter2\\notes.txt"',
            "cat /c/Users/hunter2/work/notes.txt",
            "printf '-----BEGIN KEY-----hunter2'",
            "git clone https://hunter2.example.com/repo.git",
            'bash -c "PASSWORD=hunter2 ./run.sh"',
        ):
            with self.subTest(command=command):
                self.assertNotIn("hunter2", _shown_command(command))

    def test_paths_keep_the_file_name(self):
        self.assertEqual(_masked("type C:\\work\\app\\main.py"), "type …/main.py")
        self.assertEqual(_masked("cat /c/Users/me/app/main.py"), "cat …/main.py")

    def test_long_scripts_are_bounded(self):
        text = _shown_command("\n".join(f"echo {i}" for i in range(9)))
        self.assertEqual(text, "echo 0\necho 1\necho 2\necho 3 …")
        wide = _shown_command("echo " + "🌿 " * 400)
        self.assertLessEqual(len(wide.encode("utf-16-le")), 480)
        self.assertTrue(wide.endswith("…"))


class WorkTests(unittest.TestCase):
    def setUp(self):
        store = self.store = fixtures.ObservationTests()
        store.setUp()
        self.addCleanup(store.doCleanups)
        self.emit, self.feed = store.emit, store.feed
        self.uid = store.start()

    def work(self):
        rows = self.feed.frame([self.uid])["work"][self.uid]
        return [(kind, state, code, text) for _, kind, state, _, code, text, _ in rows]

    def step(self, name, args, call="a", **result):
        self.emit("tool_call", call_id=call, name=name, input=args)
        if result:
            self.emit("tool_result", call_id=call, **result)

    def test_steps_follow_the_turn_in_order(self):
        self.step("Read", {"file_path": "src/app.py"}, is_error=False)
        self.step("Grep", {"pattern": "def main"}, is_error=False)
        self.step("Bash", {"command": "git status"}, is_error=False, output="hidden\n[exit 0]")
        self.step("Bash", {"command": "npm test"})
        self.assertEqual(
            self.work(),
            [
                ("open", "done", None, "app.py"),
                ("find", "done", None, "def main"),
                ("command", "done", 0, "git status"),
                ("command", "running", None, "npm test"),
            ],
        )
        self.assertNotIn("hidden", str(self.feed.frame([self.uid])["work"]))

    def test_only_a_watched_desk_receives_its_steps(self):
        self.step("Bash", {"command": "git log --oneline"}, is_error=False)
        frame = self.feed.frame([])
        self.assertEqual(frame["work"], {})
        self.assertNotIn("oneline", str(frame))

    def test_an_ambiguous_call_is_never_typed(self):
        self.step("Bash", {"command": "first"})
        self.step("Bash", {"command": "second"})
        self.emit("tool_result", call_id="a", is_error=False)
        self.assertEqual(self.work(), [])
        self.step("Bash", {"command": "ruff check", "cmd": "rm -r build"}, call="b")
        self.assertEqual(self.work(), [])

    def test_the_list_is_bounded_and_a_finished_turn_has_no_running_step(self):
        for i in range(9):
            self.step("Bash", {"command": f"echo {i}"}, call=str(i))
        self.emit("turn_finished", status="done")
        rows = self.work()
        self.assertEqual([row[3] for row in rows], [f"echo {i}" for i in range(3, 9)])
        self.assertEqual({row[1] for row in rows}, {"unknown"})

    def test_code_is_a_step_of_its_own_wherever_it_was_written(self):
        # A linked working copy lies outside of the session's own folder.
        self.step(
            "Edit",
            {"file_path": "D:/copies/one/app.py", "old_string": "a = 1", "new_string": "a = 2"},
            is_error=False,
        )
        self.step("Bash", {"command": "python - <<'E'\nprint(3)\nE"}, call="b")
        rows = self.feed.frame([self.uid])["work"][self.uid]
        self.assertEqual([row[1] for row in rows], ["code", "code", "command"])
        self.assertEqual(rows[0][6]["blocks"][0][1:3], ["a = 1", "a = 2"])
        self.assertEqual(rows[1][5], "script.py")
        self.assertEqual(rows[2][5], "python - <<'E' …")
        # The person sees code while the program still runs.
        self.assertEqual(rows[1][2], "running")

    def test_a_rejected_edit_never_reaches_the_editor(self):
        self.step("Write", {"path": "a.py", "content": "x = 1"}, is_error=True)
        self.assertEqual(self.work(), [])

    def test_the_editor_keeps_the_last_code_of_the_session(self):
        self.step("Write", {"path": "a.py", "content": "x = 1"}, is_error=False)
        self.step("Write", {"path": "b.py", "content": "x = 2"}, is_error=True)
        for i in range(400):
            self.emit("reasoning", text="hidden")
        self.step("Bash", {"command": "git status"}, call="b", is_error=False)
        rows = self.feed.frame([self.uid])["work"][self.uid]
        self.assertEqual([row[1] for row in rows], ["code", "command"])
        self.assertEqual(rows[0][6]["name"], "a.py")
        self.feed.forget_windows()
        self.assertEqual(self.feed._bench.history, {})


if __name__ == "__main__":
    unittest.main()
