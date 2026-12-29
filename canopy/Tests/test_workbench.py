"""The code on a watched desk, from calls and small local working copies."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from station.observation import _step_rows
from station.workbench import (
    MASK,
    ROWS,
    Workbench,
    compare,
    edited,
    file_name,
    reading,
    screen,
    script,
    shown,
    written,
)


def text(sheet):
    return "\n".join(block[2] for block in sheet["blocks"] if block[4])


class MaskTests(unittest.TestCase):
    def test_ordinary_code_stays_readable(self):
        for line in (
            "def refresh(session_id: str, token_url: str) -> None:",
            "    token = read_token(path)",
            'if status == "running":',
            "export const useSession = () => store.session;",
            "for key, value in settings.items():",
        ):
            with self.subTest(line=line):
                self.assertEqual(shown(line), line)

    def test_values_that_unlock_or_identify_are_masked(self):
        for line in (
            'API_KEY = "hunter2hunter2"',
            "password: 'hunter2x'",
            "const token = `hunter2hunter2`;",
            "export GITHUB_TOKEN=hunter2hunter2",
            'headers = {"Authorization": "Bearer hunter2"}',
            "ghp_hunter2hunter2hunter2",
            "url = 'https://hunter2.example.com/a?b=c'",
            "mail hunter2@example.com",
            "open('C:/Users/hunter2/notes.py')",
            r'open("C:\\Users\\hunter2\\notes.py")',
            "cd /home/hunter2",
            "blob = hunter2hunter2hunter2hunter2hunter2",
        ):
            with self.subTest(line=line):
                self.assertNotIn("hunter2", shown(line))
                self.assertIn(MASK, shown(line))

    def test_a_secret_on_the_next_line_is_masked(self):
        rows = screen(["API_SECRET = (", '    "hunter2hunter2"', ")", 'name = "visible"'])
        self.assertNotIn("hunter2", "\n".join(rows))
        self.assertEqual(rows[-1], 'name = "visible"')

    def test_only_readable_file_names_leave_a_path(self):
        self.assertEqual(file_name(r"C:\work\app\login.py"), "login.py")
        for path in (".env", "a/credentials.json", "id_rsa", "photo.png", "auth.json", "x/.npmrc"):
            with self.subTest(path=path):
                self.assertEqual(file_name(path), "")


class ScriptTests(unittest.TestCase):
    def test_a_written_file_is_code_and_not_a_command(self):
        name, body, shell = script("cat > src/app.py <<'EOF'\nimport os\nprint(1)\nEOF")
        self.assertEqual((name, body, shell), ("src/app.py", "import os\nprint(1)", ""))

    def test_a_piped_program_keeps_its_command(self):
        name, body, shell = script("cd app\npython - <<'E'\nprint(1)\nE\ngit status")
        self.assertEqual((name, body), ("script.py", "print(1)"))
        self.assertEqual(shell, "cd app\npython - <<'E' …\ngit status")

    def test_here_strings_and_inline_programs(self):
        command = "$py='x'; @'\nimport json\nprint(2)\n'@ | & $py -"
        name, body, shell = script(command)
        self.assertEqual((name, body), ("script.py", "import json\nprint(2)"))
        self.assertNotIn("json", shell)
        name, body, _ = script("@'\nlet a = 1;\n'@ | Set-Content -Encoding utf8 'web/a.ts'")
        self.assertEqual((name, body), ("web/a.ts", "let a = 1;"))
        self.assertEqual(script('python -c "import os\nprint(os.name)"')[0], "script.py")

    def test_messages_are_not_code(self):
        self.assertIsNone(script("git commit -m \"$(cat <<'EOF'\nFix it\nEOF\n)\""))
        self.assertIsNone(script("git status"))

    def test_reading_commands_name_their_file_and_line(self):
        for command, expected in (
            ("sed -n '40,80p' src/app.py", ("src/app.py", 39)),
            (
                "Get-Content -LiteralPath 'src/app.py' | Select-Object -Skip 12 -First 9",
                ("src/app.py", 12),
            ),
            ("cd x && cat README.md", ("README.md", 0)),
            ("head -n 20 src/app.py", ("src/app.py", 0)),
        ):
            with self.subTest(command=command):
                self.assertEqual(reading(command), expected)
        for command in ("cat $FILE", "Get-Content .env", "echo src/app.py"):
            with self.subTest(command=command):
                self.assertIsNone(reading(command))


class SheetTests(unittest.TestCase):
    def test_a_change_has_context_and_real_line_numbers(self):
        before = [f"line {i}" for i in range(1, 41)]
        after = [*before[:19], "new a", "new b", *before[20:]]
        sheet = compare("a.py", "edit", before, after)
        self.assertEqual(sheet["blocks"][0][0], 15)
        self.assertEqual(sheet["blocks"][1][:3], [-1, "line 20", "new a\nnew b"])
        self.assertTrue(sheet["partial"])
        self.assertIsNone(compare("a.py", "edit", before, before))

    def test_long_files_are_bounded(self):
        sheet = written("a.py", "create", "\n".join("value = 1" for _ in range(900)))
        self.assertEqual(text(sheet).count("\n") + 1, ROWS)
        self.assertTrue(sheet["partial"])
        wide = written("a.py", "create", "\n".join("word " * 40 for _ in range(60)))
        self.assertLessEqual(len(text(wide)), 2400)


PRIVATE_DATA = ("passwords.txt", "password.md", "apikey.txt", "api_keys2.json", "credentials2.json",
        "authToken.txt", "id_rsa.txt")
PRIVATE_SOURCE = ("secrets.py", "credentials.ts", "passwords.py", "secrets.sh")


class PrivateNameTests(unittest.TestCase):
    def test_a_private_name_is_never_a_readable_file(self):
        for name in PRIVATE_DATA + PRIVATE_SOURCE:
            with self.subTest(name=name):
                self.assertEqual(file_name(f"src/{name}"), "")

    def test_ordinary_names_stay_readable(self):
        for name in ("login.py", "auth.ts", "keyboard.py", "tokenizer.py", "README.md"):
            with self.subTest(name=name):
                self.assertEqual(file_name(f"src/{name}"), name)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_opening_one_puts_nothing_on_the_desk(self):
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "init", "-q", folder], check=True)
            for name in PRIVATE_DATA + PRIVATE_SOURCE:
                Path(folder, name).write_text("ADMIN_PIN = 4711\n", encoding="utf-8")
                step = (1, "open", "done", 0, None)
                rows = _step_rows(Workbench(), folder, step, json.dumps({"file_path": name}))
                with self.subTest(name=name):
                    self.assertNotIn("4711", json.dumps(rows))


@unittest.skipUnless(shutil.which("git"), "Needs Git")
class WorkingCopyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "project"
        self.root.mkdir()
        self.git("init", "-q")
        self.file = self.root / "app.py"
        self.file.write_bytes(b"import os\n\n\ndef run():\n    return 1\n")
        self.git("add", "app.py")
        self.git("-c", "user.name=t", "-c", "user.email=t", "commit", "-qm", "x", "--no-verify")
        self.bench = Workbench()
        self.cwd = str(self.root)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def change(self, path="app.py", kind="update", done=True):
        return edited(self.bench, {"changes": [{"path": path, "kind": kind}]}, "", self.cwd, done)

    def test_an_edit_without_text_is_read_from_its_file(self):
        self.assertIsNone(self.change(done=False))
        self.file.write_bytes(b"import os\n\n\ndef run():\n    return 2\n")
        first = self.change(path=str(self.file))
        self.assertEqual(first["blocks"][-1][:3], [-1, "    return 1", "    return 2"])
        self.assertFalse(first["partial"])
        # The next edit is compared with the version that was just shown.
        self.file.write_bytes(b"import sys\n\n\ndef run():\n    return 2\n")
        second = self.change()
        self.assertEqual(second["blocks"][0][:3], [1, "import os", "import sys"])

    def test_an_edit_with_text_gets_its_place_in_the_file(self):
        self.file.write_bytes(b"import os\n\n\ndef run():\n    return 3\n")
        args = {"file_path": str(self.file), "old_string": "return 1", "new_string": "return 3"}
        sheet = edited(self.bench, args, "", "", True)
        self.assertEqual(sheet["blocks"][0][0], 1)
        self.assertEqual(sheet["blocks"][1][:3], [-1, "    return 1", "    return 3"])
        gone = {**args, "file_path": "Z:/gone/app.py"}
        self.assertEqual(edited(self.bench, gone, "", "", True)["blocks"][0][0], 0)

    def test_nothing_outside_a_project_is_opened(self):
        loose = self.root.parent / "loose.py"
        loose.write_text("x = 1\n")
        for path in (str(loose), "../loose.py", "//server/share/app.py", ".git/config"):
            with self.subTest(path=path):
                self.assertIsNone(self.bench.opened(path, self.cwd, 0))
        self.assertEqual(self.bench.opened("app.py", self.cwd, 3)["blocks"][0][0], 4)
        # Notes from elsewhere stay private even if the call carries the text.
        note = {"file_path": str(self.root.parent / "diary.md"), "content": "dear diary"}
        self.assertIsNone(edited(self.bench, note, "", self.cwd, True))

    def test_files_that_the_project_ignores_are_not_opened(self):
        (self.root / ".gitignore").write_text("data/\n")
        (self.root / "data").mkdir()
        for name in ("data/app.py", "new.py"):
            (self.root / name).write_text("x = 1\n")
        self.assertIsNone(self.bench.opened("data/app.py", self.cwd, 0))
        self.assertIsNone(self.change(path="data/app.py"))
        self.assertIsNotNone(self.bench.opened("new.py", self.cwd, 0))

    def test_key_material_is_never_opened(self):
        self.file.write_text("KEY = '''-----BEGIN KEY-----'''\n")
        self.assertIsNone(self.bench.opened("app.py", self.cwd, 0))
        self.assertIsNone(self.change())

    def test_patches_in_both_formats(self):
        patch = "*** Begin Patch\n*** Update File: app.py\n@@\n def run():\n-    return 1\n+    return 4\n*** End Patch"
        sheet = edited(self.bench, None, patch, self.cwd, True)
        self.assertEqual(
            [b[1:3] for b in sheet["blocks"]],
            [["def run():"] * 2, ["    return 1", "    return 4"]],
        )
        unified = {
            "path": "app.py",
            "patch": "--- a/app.py\n+++ b/app.py\n@@ -5 +5 @@\n-    return 1\n+    return 5\n",
        }
        self.assertEqual(edited(self.bench, unified, "", self.cwd, True)["blocks"][0][0], 5)


if __name__ == "__main__":
    unittest.main()
