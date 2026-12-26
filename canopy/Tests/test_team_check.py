"""Verify the one-use team rehearsal without opening a socket or renderer."""

import contextlib
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Tools import team_check as qa
from station.control import Seats
from station.observation import StudioFeed


class TeamRehearsalTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.profile = self.root / "team"
        self.chat = self.profile / "agent_chat.db"

    def create(self, *, follow=False):
        with contextlib.redirect_stdout(io.StringIO()):
            qa.create(self.profile, follow=follow)
        return (self.profile / "studio-qa").read_text(encoding="ascii")

    def test_isolated_team_has_expected_desks_and_new_turn_keeps_the_same_ids(self):
        marker = self.create()
        feed = StudioFeed(self.profile)
        seats = Seats()
        before = seats.assign(feed.roster())
        self.assertEqual(qa.verify(feed.roster()), before)
        self.assertEqual(
            [i for i, row in enumerate(before) if row and row["active"]],
            [0, 1, 2, 3, 4],
        )
        self.assertEqual(
            [
                i
                for i, row in enumerate(before)
                if row and row["parent_id"] == before[1]["id"]
            ],
            [2, 5],
        )
        self.assertEqual(before[3]["parent_id"], before[2]["id"])
        self.assertEqual(before[3]["activity"], "waiting")
        self.assertEqual(before[5]["state"], "done")
        self.assertEqual(before[5]["checks_passed"], 1)
        self.assertEqual(feed.excerpt(before[0]["id"])["name"], "steering.cpp")
        self.assertEqual(feed.excerpt(before[3]["id"])["name"], "coordinates.py")
        self.assertEqual(feed.frame([])["excerpts"], {})
        qa.advance(self.profile, marker)
        after = seats.assign(feed.roster())
        self.assertEqual(after, qa.verify(feed.roster()))
        for i in [0, 1, 2, 3, 4, 5]:
            self.assertEqual(after[i]["id"], before[i]["id"])
            self.assertEqual(
                after[i]["receipt"] != before[i]["receipt"], i in (1, 2, 3, 5)
            )
        fingerprint = self.chat.read_bytes()
        with self.assertRaises(ValueError):
            qa.advance(self.profile, marker)
        self.assertEqual(self.chat.read_bytes(), fingerprint)

    def test_existing_or_non_temporary_profile_cannot_be_initialized(self):
        self.profile.mkdir()
        self.chat.write_bytes(b"untouched")
        with self.assertRaises(FileExistsError):
            qa.create(self.profile)
        with patch.object(qa.tempfile, "gettempdir", return_value=str(self.profile)):
            for path in (
                self.profile,
                self.root / "outside",
                self.profile / ".." / "outside",
            ):
                with self.assertRaises(ValueError):
                    qa.create(path)
                with self.assertRaises(ValueError):
                    qa.advance(path, "a" * 32)
        self.assertEqual(self.chat.read_bytes(), b"untouched")
        self.assertFalse((self.root / "outside").exists())

    def test_follow_profile_advances_from_connected_team_to_idle_then_solo(self):
        marker = self.create(follow=True)
        feed = StudioFeed(self.profile)
        seats = Seats()
        start = seats.assign(feed.roster())
        self.assertEqual(start, qa.verify(feed.roster(), follow=True))
        self.assertEqual(
            [a["activity"] for a in start if a],
            ["delegating", "building", "waiting", "done"],
        )
        self.assertEqual(start[2]["parent_id"], start[1]["id"])
        self.assertEqual(feed.excerpt(start[1]["id"])["name"], "assembly.py")
        self.assertEqual(start[1]["recent"][0][:2], ["writing", "done"])
        with self.assertRaises(FileNotFoundError):
            qa.advance(self.profile, marker)
        with self.assertRaises(FileNotFoundError):
            qa.advance(self.profile, marker, follow=True, resume=True)
        qa.advance(self.profile, marker, follow=True)
        idle = seats.assign(feed.roster())
        self.assertEqual([a["state"] for a in idle if a], ["done"] * 4)
        with self.assertRaises(ValueError):
            qa.advance(self.profile, marker, follow=True)
        qa.advance(self.profile, marker, follow=True, resume=True)
        solo = seats.assign(feed.roster())
        self.assertEqual([a["activity"] for a in solo if a], ["testing"])
        self.assertEqual(solo[0]["id"], start[0]["id"])
        self.assertNotEqual(solo[0]["receipt"], start[0]["receipt"])
        self.assertIsNone(feed.excerpt(solo[0]["id"]))
        with self.assertRaises(ValueError):
            qa.advance(self.profile, marker, follow=True, resume=True)

    def test_marker_fingerprint_and_single_file_identity_checked_before_sql(self):
        marker = self.create()
        before = self.chat.read_bytes()
        wrong = "0" * 32 if marker != "0" * 32 else "1" * 32
        with patch.object(
            qa.rehearsal, "open_test_profile", side_effect=AssertionError
        ):
            with self.assertRaises(ValueError):
                qa.advance(self.profile, wrong)
            self.assertEqual(self.chat.read_bytes(), before)
            self.chat.write_bytes(before + b"changed")
            with self.assertRaises(ValueError):
                qa.advance(self.profile, marker)
            self.assertEqual(self.chat.read_bytes(), before + b"changed")
            self.chat.write_bytes(before)
            os.link(self.chat, self.root / "alias")
            with self.assertRaises(ValueError):
                qa.advance(self.profile, marker)
        self.assertEqual(self.chat.read_bytes(), before)

    def test_standard_rehearsal_and_untrusted_database_id_cannot_be_advanced(self):
        with contextlib.redirect_stdout(io.StringIO()):
            qa.rehearsal.create(self.profile.resolve())
        marker = (self.profile / "studio-qa").read_text(encoding="ascii")
        with self.assertRaises(FileNotFoundError):
            qa.advance(self.profile, marker)
        with contextlib.closing(sqlite3.connect(self.chat)) as db:
            db.execute("PRAGMA application_id=0")
        (self.profile / "team-qa").write_bytes(
            qa._signature(self.profile, marker).encode("ascii")
        )
        before = self.chat.read_bytes()
        with self.assertRaises(ValueError):
            qa.advance(self.profile, marker)
        self.assertEqual(self.chat.read_bytes(), before)
