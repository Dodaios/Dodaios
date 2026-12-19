"""Disposable synthetic histories only, including the read-only feed fixture."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path
from unittest.mock import patch

from station.history import History
from station.observation import StudioFeed


def at(day: int) -> int:
    return int(datetime.combine(date.fromordinal(day), time(12)).timestamp() * 1000)


def actor(receipt: str, day: int, state="done", checks=0, failed=0, files=0):
    return {
        "id": "redacted-seat",
        "receipt": receipt,
        "updated_ms": at(day),
        "state": state,
        "checks_passed": checks,
        "checks_failed": failed,
        "files": files,
        "project": "forbidden-project",
        "shell": "forbidden-command",
    }


def frame(*actors):
    return {
        "online": True,
        "agents": list(actors),
        "excerpts": {"private": "forbidden-content"},
    }


class HistoryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.file = self.base / "History.sqlite"
        self.history = History(self.base)
        self.today = date(2026, 3, 17).toordinal()
        clock = patch("station.history._day", side_effect=lambda: self.today)
        clock.start()
        self.addCleanup(clock.stop)

    def test_guest_first_open_and_reopen_add_visits_not_work(self):
        self.assertFalse(self.file.exists())
        report = self.history.sample({"online": False, "agents": []})
        self.assertEqual(
            (report["visits"], report["days"], report["completed"]), (1, 1, 0)
        )
        self.assertEqual(report["series"], [0] * 7)
        self.assertTrue(report["saved"] and report["guest"])
        self.assertEqual(self.history.sample({}), report)
        reopened = History(self.base).sample(frame())
        self.assertEqual(
            (reopened["visits"], reopened["days"], reopened["checks"]), (2, 1, 0)
        )
        self.today += 1
        self.assertEqual(self.history.sample(None)["days"], 2)

    def test_first_sample_tally_series_changes_and_duplicate_receipts(self):
        first = actor("first", self.today - 6, checks=3, failed=1, files=2)
        second = actor("second", self.today - 2, files=1)
        third = actor("third", self.today, checks=2)
        very_old = actor("old", self.today - 80)
        batch = frame(first, second, second, third, very_old)
        report = self.history.sample(batch)
        self.assertEqual(report["completed"], 4)
        self.assertEqual(report["today"], 1)
        self.assertEqual(report["series"], [1, 0, 0, 0, 1, 0, 1])
        self.assertEqual(
            (report["checks"], report["failed"], report["files"]), (5, 1, 3)
        )
        self.assertEqual(report["days"], 4)
        self.assertFalse(report["guest"])
        self.assertEqual(report, self.history.sample(batch))
        self.assertEqual(report, self.history.sample(frame()))
        first["updated_ms"] = at(self.today)
        self.assertEqual(report, self.history.sample(batch))
        report["series"][0] = 97
        self.assertEqual(self.history.sample(batch)["series"][0], 1)
        self.today += 1
        tomorrow = self.history.sample(batch)
        self.assertEqual(tomorrow["completed"], 4)
        self.assertEqual(tomorrow["today"], 0)
        self.assertEqual(tomorrow["series"], [0, 0, 0, 1, 0, 1, 0])

    def test_turn_high_water_marks_do_not_replay_stale_windows(self):
        def sample(state, checks, files):
            return self.history.sample(
                frame(actor("turn", self.today, state, checks, 0, files))
            )

        running = sample("running", 2, 1)
        self.assertEqual(
            (running["checks"], running["files"], running["completed"]), (2, 1, 0)
        )
        self.today += 1
        sample("waiting", 1, 3)
        sample("stale", 0, 0)
        done = sample("done", 3, 2)
        self.assertEqual((done["checks"], done["files"], done["completed"]), (3, 3, 1))
        self.assertEqual(sample("running", 2, 3), done)
        self.assertEqual(sample("done", 3, 1), done)
        with closing(sqlite3.connect(self.file)) as db:
            days = db.execute(
                "SELECT completed,checks,files FROM days ORDER BY day"
            ).fetchall()
        self.assertEqual(days, [(0, 2, 1), (1, 1, 2)])

    def test_studio_feed_separates_successive_turns_and_delegates(self):
        with closing(
            sqlite3.connect(self.base / "agent_chat.db", isolation_level=None)
        ) as db:
            db.executescript("""
                CREATE TABLE agent_chat_sessions(
                    session_id TEXT PRIMARY KEY, surface TEXT, cwd TEXT,
                    updated_ms INTEGER, cleared_seq INTEGER
                );
                CREATE TABLE agent_chat_events(
                    session_id TEXT, seq INTEGER, ts_ms INTEGER, kind TEXT, payload TEXT,
                    PRIMARY KEY(session_id,seq)
                );
            """)
            db.execute(
                "INSERT INTO agent_chat_sessions VALUES('private-id','agent','/private/location',?,0)",
                (at(self.today),),
            )
            feed = StudioFeed(self.base)
            receipts = set()
            seats = set()
            for n in range(2):
                for i, (kind, fields) in enumerate(
                    (
                        ("turn_started", {"runner": "api"}),
                        ("subagent_started", {"agent_id": "child"}),
                        ("subagent_finished", {"agent_id": "child", "status": "done"}),
                        ("turn_finished", {"status": "done"}),
                    )
                ):
                    db.execute(
                        "INSERT INTO agent_chat_events VALUES('private-id',?,?,?,?)",
                        (
                            n * 10 + i + 1,
                            at(self.today),
                            kind,
                            json.dumps({"turn_id": "private-turn", **fields}),
                        ),
                    )
                snapshot = feed.frame([])
                for row in snapshot["agents"]:
                    self.assertRegex(row["receipt"], "^[a-f0-9]{20}$")
                    receipts.add(row["receipt"])
                    if not row["parent_id"]:
                        seats.add(row["id"])
                for _ in range(3):
                    report = self.history.sample(snapshot)
                    self.assertEqual(report["completed"], 2 * (n + 1))
        self.assertEqual(len(seats), 1)
        self.assertEqual(len(receipts), 4)
        restored = History(self.base).sample(snapshot)
        self.assertEqual(restored["completed"], 4)
        self.assertEqual(restored["visits"], 2)

    def test_archive_has_no_content_paths_raw_ids_or_timestamps(self):
        report = self.history.sample(
            frame(actor("forbidden-receipt", self.today, checks=2, files=5))
        )
        self.assertNotIn("forbidden", str(report))
        data = self.file.read_bytes()
        for value in (
            b"forbidden",
            b"redacted-seat",
            str(self.base).encode(),
            str(at(self.today)).encode(),
        ):
            self.assertNotIn(value, data)
        with closing(sqlite3.connect(self.file)) as db:
            row = db.execute(
                "SELECT typeof(receipt),length(receipt) FROM work"
            ).fetchone()
            self.assertEqual(row, ("blob", 16))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_empty_malformed_offline_and_cancelled_are_not_successes(self):
        for invalid in (
            {},
            None,
            {"agents": "text"},
            frame(None, {}, {"receipt": [], "state": "done"}),
            {"online": False, "agents": [actor("ignored", self.today)]},
            frame(actor("stale", self.today, "stale", -1, True, 10**80)),
            frame(
                actor("error", self.today, "error"),
                actor("cancel", self.today, "cancelled"),
            ),
        ):
            report = self.history.sample(invalid)
            self.assertEqual(
                (
                    report["completed"],
                    report["checks"],
                    report["failed"],
                    report["files"],
                ),
                (0, 0, 0, 0),
            )
        fallback = self.history.sample(
            frame({"receipt": "current", "state": "done", "updated_ms": -1})
        )
        self.assertEqual(fallback["today"], 1)

    def test_locked_archive_queues_each_receipt_once_and_recovers(self):
        self.history.sample(frame(actor("before", self.today)))
        pending = frame(actor("during", self.today, files=3))
        with closing(sqlite3.connect(self.file)) as busy:
            busy.execute("BEGIN EXCLUSIVE")
            with self.assertLogs("station.history", level="WARNING") as logs:
                for _ in range(3):
                    unavailable = self.history.sample(pending)
                    self.assertFalse(unavailable["saved"])
                    self.assertEqual(unavailable["completed"], 1)
            self.assertEqual(len(logs.output), 1)
            busy.rollback()
        result = self.history.sample(frame())
        self.assertTrue(result["saved"])
        self.assertEqual(
            (result["completed"], result["files"], result["visits"]), (2, 3, 1)
        )

    def test_damaged_file_is_not_replaced_or_deleted(self):
        original = b"unrecognized data that must be preserved"
        self.file.write_bytes(original)
        pending = frame(actor("turn", self.today, checks=2, files=3))
        with self.assertLogs("station.history", level="WARNING") as logs:
            report = self.history.sample(pending)
            self.assertEqual(self.history.sample(pending), report)
        self.assertFalse(report["saved"])
        self.assertEqual(
            (report["completed"], report["files"], report["checks"]), (1, 3, 2)
        )
        self.assertNotIn(str(self.base), str(logs.output))
        self.assertEqual(self.file.read_bytes(), original)
        # Simulate the owner moving the damaged file aside outside the station.
        self.file.rename(self.base / "untouched")
        restored = self.history.sample(frame())
        self.assertTrue(restored["saved"])
        self.assertEqual(restored["completed"], 1)
        self.assertEqual((self.base / "untouched").read_bytes(), original)

    def test_refuses_unrelated_valid_database(self):
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("CREATE TABLE unrelated(n INTEGER)")
        original = self.file.read_bytes()
        with self.assertLogs("station.history", level="WARNING"):
            result = self.history.sample(frame())
        self.assertFalse(result["saved"])
        self.assertEqual(self.file.read_bytes(), original)

    def test_external_hard_link_is_never_used_for_history(self):
        other = self.base / "other.sqlite"
        other.touch()
        self.file.hardlink_to(other)
        with self.assertLogs("station.history", level="WARNING"):
            result = self.history.sample(frame(actor("event", self.today)))
        self.assertFalse(result["saved"])
        self.assertEqual(result["completed"], 1)
        self.assertEqual(other.read_bytes(), b"")

    def test_two_instances_cannot_increment_the_same_completed_turn(self):
        instances = [self.history, History(self.base)]
        snapshot = frame(actor("same-turn", self.today, checks=3, files=2))
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda history: history.sample(snapshot), instances))
        for instance in instances:
            report = instance.sample(snapshot)
            self.assertTrue(report["saved"])
            self.assertEqual(report["completed"], 1)
            self.assertEqual((report["checks"], report["files"]), (3, 2))
        self.assertEqual(instances[0].sample(snapshot)["visits"], 2)

    def test_worker_calls_are_serialized_and_deduplicated(self):
        def poll(i):
            return self.history.sample(
                frame(actor(f"work-{i % 3}", self.today, checks=i))
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            reports = list(pool.map(poll, range(16)))
        self.assertTrue(all(result["saved"] for result in reports))
        result = self.history.sample(frame())
        self.assertEqual(
            (result["completed"], result["checks"], result["visits"]),
            (3, 15 + 14 + 13, 1),
        )


if __name__ == "__main__":
    unittest.main()
