"""Independent checks for *reviewed* local coding trial submissions.

Run with Python -I, a case id, and the folder containing only that submission.
This executes the submitted Python module. Keep checks out of the agent's folder.
"""

from __future__ import annotations

import importlib
import re
import sqlite3
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
from pathlib import Path


class Buttons(unittest.TestCase):
    def test_requested_color(self):
        self.assertEqual(self.theme.button_color("settings", "save"), "blue")

    def test_other_views(self):
        for view in ("editor", "unknown", "preferences"):
            self.assertEqual(self.theme.button_color(view, "save"), "green")

    def test_other_actions(self):
        for action, expected in (("cancel", "gray"), ("delete", "red"), ("other", "black")):
            self.assertEqual(self.theme.button_color("settings", action), expected)

    @classmethod
    def setUpClass(cls):
        cls.theme = importlib.import_module("theme")


class Captions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.subtitles = importlib.import_module("subtitles")

    def check_cues(self, frames):
        cues = [(a, b, f"line {a}") for a, b in zip(frames, frames[1:], strict=False)]
        output = self.subtitles.export(cues)
        header, *blocks = output.strip().split("\n\n")
        self.assertEqual(header, "WEBVTT")
        self.assertEqual(len(blocks), len(cues))
        previous = None
        for block, (start, end, text) in zip(blocks, cues, strict=True):
            timing, content = block.split("\n", 1)
            self.assertEqual(content, text)
            begin, finish = timing.split(" --> ")
            if previous is not None:
                self.assertEqual(begin, previous)
            previous = finish
            for stamp, frame in ((begin, start), (finish, end)):
                self.assertRegex(stamp, r"^\d{2,}:[0-5]\d:[0-5]\d\.\d{3}$")
                h, m, s, ms = map(int, re.split("[:.]", stamp))
                actual = (((h * 60) + m) * 60 + s) * 1000 + ms
                exact = Fraction(frame * 1001, 24)
                self.assertLessEqual(abs(actual - exact), Fraction(1, 2), f"frame {frame}")

    def test_origin(self):
        self.check_cues([0, 1])

    def test_frame_boundaries(self):
        self.check_cues([0, 12, 24, 25, 48, 101, 1438, 1439, 1440])

    def test_hour(self):
        self.check_cues([86312, 86313, 86314, 86315, 86400])

    def test_long_recording(self):
        self.check_cues([246523, 259200, 345600, 431599, 431600])

    def test_content(self):
        cues = [(0, 1, "First line\nSecond line")]
        self.assertIn(cues[0][2], self.subtitles.export(list(cues)))
        self.assertEqual(self.subtitles.export([]).strip(), "WEBVTT")


class Stock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = importlib.import_module("stock")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name, "orders.db")
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.stock.initialize(self.db)
        with self.db:
            self.db.execute("INSERT INTO stock VALUES ('A', 30), ('B', 5)")

    def state(self):
        quantities = self.db.execute("SELECT remaining FROM stock ORDER BY sku").fetchall()
        orders = self.db.execute("SELECT count(*) FROM reservations").fetchone()[0]
        return quantities[0][0], quantities[1][0], orders

    def test_same_id_after_restart(self):
        first = self.stock.reserve(self.db, "order", "A", 2)
        with closing(sqlite3.connect(self.path)) as second:
            self.stock.initialize(second)
            self.assertEqual(self.stock.reserve(second, "order", "A", 2), first)
        self.assertEqual(self.state(), (28, 5, 1))

    def test_last_units(self):
        first = self.stock.reserve(self.db, "order", "B", 5)
        self.assertEqual(self.stock.reserve(self.db, "order", "B", 5), first)
        self.assertEqual(self.state(), (30, 0, 1))

    def test_different_orders(self):
        first = self.stock.reserve(self.db, "one", "A", 2)
        other = self.stock.reserve(self.db, "two", "A", 2)
        self.assertNotEqual(first, other)
        self.assertEqual(self.state(), (26, 5, 2))

    def test_conflict(self):
        self.stock.reserve(self.db, "order", "A", 2)
        for sku, qty in (("A", 1), ("B", 2)):
            with self.assertRaises(ValueError):
                self.stock.reserve(self.db, "order", sku, qty)
            self.assertEqual(self.state(), (28, 5, 1))

    def test_concurrent_retries(self):
        barrier = threading.Barrier(6, timeout=5)

        def reserve(_):
            with closing(sqlite3.connect(self.path)) as db:
                barrier.wait()
                return self.stock.reserve(db, "order", "A", 3)

        with ThreadPoolExecutor(max_workers=6) as pool:
            numbers = list(pool.map(reserve, range(6)))
        self.assertEqual(self.state(), (27, 5, 1))
        self.assertEqual(len(set(numbers)), 1)

    def test_rollback(self):
        self.db.execute("""
            CREATE TRIGGER fail BEFORE INSERT ON reservations
            BEGIN SELECT RAISE(ABORT, 'fixture failure'); END
        """)
        with self.assertRaises((ValueError, sqlite3.Error)):
            self.stock.reserve(self.db, "order", "B", 2)
        self.assertEqual(self.state(), (30, 5, 0))

    def test_unavailable_stock(self):
        with self.assertRaises(ValueError):
            self.stock.reserve(self.db, "order", "B", 6)
        self.assertEqual(self.state(), (30, 5, 0))
        self.stock.reserve(self.db, "order", "B", 5)
        self.assertEqual(self.state(), (30, 0, 1))

    def test_preexisting_order(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE stock(sku TEXT PRIMARY KEY, remaining INTEGER);
                CREATE TABLE reservations(id INTEGER PRIMARY KEY, ref TEXT, sku TEXT, qty INTEGER);
                INSERT INTO stock VALUES ('A', 3);
                INSERT INTO reservations VALUES (8, 'old', 'A', 2);
            """)
            self.stock.initialize(db)
            self.assertEqual(self.stock.reserve(db, "old", "A", 2), 8)
            self.assertEqual(db.execute("SELECT remaining FROM stock").fetchone(), (3,))


if __name__ == "__main__":
    cases = {"button-blue": Buttons, "caption-clock": Captions, "retry-stock": Stock}
    if len(sys.argv) != 3 or sys.argv[1] not in cases:
        raise SystemExit(f"Usage: python -I check.py {'|'.join(cases)} SUBMISSION_DIR")
    sys.path.insert(0, str(Path(sys.argv[2]).resolve(strict=True)))
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(cases[sys.argv[1]])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
