"""Reproduce the retry bug or create a fresh Git branch for a blind review."""

import argparse
import difflib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = '''"""The dispatcher assigns one job to one worker at a time."""

import sqlite3


class Queue:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, owner TEXT)")
        self.db.execute("INSERT INTO jobs (id) VALUES (42)")

    def assign(self, job, worker):
        """The dispatcher may reassign a job after a worker times out."""
        self.db.execute("UPDATE jobs SET owner = ? WHERE id = ?", (worker, job))

    def owner(self, job):
        row = self.db.execute("SELECT owner FROM jobs WHERE id = ?", (job,)).fetchone()
        return row[0]
'''

RETRY = '''
    def retry(self, job, worker):
        """A worker can return its own job to the queue for another attempt."""
        self.db.execute("UPDATE jobs SET owner = NULL WHERE id = ?", (job,))
'''

TESTS = """import unittest

from jobs import Queue


class Jobs(unittest.TestCase):
    def setUp(self):
        self.q = Queue()
        self.addCleanup(self.q.db.close)

    def test_new_job_has_no_owner(self):
        self.assertIsNone(self.q.owner(42))

    def test_assign(self):
        self.q.assign(42, "A")
        self.assertEqual(self.q.owner(42), "A")

    def test_reassign_after_timeout(self):
        self.q.assign(42, "A")
        self.q.assign(42, "B")
        self.assertEqual(self.q.owner(42), "B")

    def test_assigning_another_id_leaves_job_alone(self):
        self.q.assign(42, "A")
        self.q.assign(99, "B")
        self.assertEqual(self.q.owner(42), "A")
"""

OWNER_TEST = """
    def test_owner_can_retry(self):
        self.q.assign(42, "A")
        self.q.retry(42, "A")
        self.assertIsNone(self.q.owner(42))
"""

REGRESSION = """
    def test_late_retry(self):
        self.q.assign(42, "A")
        self.q.assign(42, "B")
        self.q.retry(42, "A")
        self.assertEqual(self.q.owner(42), "B")
"""

FIX = RETRY.replace(
    'WHERE id = ?", (job,)',
    'WHERE id = ? AND owner = ?", (job, worker)',
)


def write_project(folder, method, tests):
    (folder / "jobs.py").write_text(BASE + method, encoding="utf-8")
    (folder / "test_jobs.py").write_text(TESTS + tests, encoding="utf-8")


def create_branch(folder):
    """Make an isolated repository without a remote or a user identity."""
    folder.mkdir()  # Never reuse an existing directory.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(*args):
        subprocess.run(["git", *args], cwd=folder, env=env, check=True)

    def commit(message):
        git("add", "jobs.py", "test_jobs.py", ".gitignore")
        git(
            "-c",
            "user.name=Review example",
            "-c",
            "user.email=demo@example.invalid",
            "commit",
            "-q",
            "-m",
            message,
        )

    git("init", "-q", "-b", "main")
    (folder / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    write_project(folder, "", "")
    commit("Allow the dispatcher to reassign jobs")
    git("switch", "-q", "-c", "add-retry")
    write_project(folder, RETRY, OWNER_TEST)
    commit("Let workers return jobs for retry")
    print(f"Ready for review in {folder} on add-retry. Compare against main.")


def run_stage(folder, name, method, tests, count, failures):
    write_project(folder, method, tests)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "unittest"],
        cwd=folder,
        capture_output=True,
        text=True,
    )
    log = (result.stdout + result.stderr).replace(str(folder) + os.sep, "")
    print(f"\n{name}\n$ python -B -m unittest\n{log}", end="")
    expected = "FAILED (failures=1)" if failures else "OK"
    if (
        result.returncode != failures
        or f"Ran {count} tests " not in log
        or not log.rstrip().endswith(expected)
        or (
            failures
            and ("FAIL: test_late_retry" not in log or "AssertionError: None != 'B'" not in log)
        )
    ):
        raise RuntimeError(f"Unexpected test result in {name}")


def replay():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        run_stage(folder, "1. Branch", RETRY, OWNER_TEST, 5, 0)
        run_stage(folder, "2. Late retry", RETRY, OWNER_TEST + REGRESSION, 6, 1)
        print()
        print(
            "".join(
                difflib.unified_diff(
                    (BASE + RETRY).splitlines(True),
                    (BASE + FIX).splitlines(True),
                    fromfile="a/jobs.py",
                    tofile="b/jobs.py",
                    n=1,
                )
            ),
            end="",
        )
        run_stage(folder, "3. Ownership check", FIX, OWNER_TEST + REGRESSION, 6, 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--create",
        type=Path,
        metavar="NEW_DIRECTORY",
        help="Set up a local Git branch without revealing the fix.",
    )
    args = parser.parse_args()
    if args.create is None:
        replay()
    else:
        try:
            create_branch(args.create)
        except FileExistsError:
            parser.error("Choose a directory that does not exist.")
