"""Every start writes down how long it took."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodaios.core import startup_log


@pytest.fixture(autouse=True)
def _fresh() -> None:
    startup_log._reset_for_tests()
    yield
    startup_log._reset_for_tests()


def test_a_start_leaves_one_row_with_the_points_it_reached(tmp_path: Path) -> None:
    startup_log.begin()
    startup_log.mark("serving")
    startup_log.mark("interactive")
    startup_log.mark("serving")  # reached once; a second report changes nothing
    first = startup_log.marks()["serving"]
    row = startup_log.finish(tmp_path, kind="desktop")
    assert row is not None and row["kind"] == "desktop"
    assert row["serving"] == first
    assert 0 <= row["serving"] <= row["interactive"] < 5

    assert startup_log.finish(tmp_path, kind="desktop") is None  # once per start
    rows = [
        json.loads(line) for line in (tmp_path / startup_log.FILE_NAME).read_text().splitlines()
    ]
    assert len(rows) == 1 and set(rows[0]) == {"at", "kind", "pid", "serving", "interactive"}


def test_rows_of_earlier_starts_are_kept_up_to_a_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup_log, "KEEP_ROWS", 3)
    for n in range(5):
        startup_log._reset_for_tests()
        startup_log.begin()
        startup_log.mark(f"point{n}")
        startup_log.finish(tmp_path, kind="headless")
    rows = [
        json.loads(line) for line in (tmp_path / startup_log.FILE_NAME).read_text().splitlines()
    ]
    assert [next(k for k in row if k.startswith("point")) for row in rows] == [
        "point2",
        "point3",
        "point4",
    ]


def test_without_a_started_clock_nothing_is_marked_or_written(tmp_path: Path) -> None:
    startup_log.mark("serving")
    assert startup_log.marks() == {}
    assert startup_log.finish(tmp_path, kind="desktop") is None
    assert not (tmp_path / startup_log.FILE_NAME).exists()


def test_a_folder_that_cannot_be_written_does_not_raise(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", "utf-8")
    startup_log.begin()
    startup_log.mark("serving")
    row = startup_log.finish(blocker / "below", kind="desktop")
    assert row is not None and "serving" in row


def test_the_clock_starts_once(tmp_path: Path) -> None:
    startup_log.begin()
    startup_log.mark("a")
    startup_log.begin()
    startup_log.mark("b")
    got = startup_log.marks()
    assert got["b"] >= got["a"]
