"""A dictation engine that was in use before a restart is warm again after it.

Two dictations were lost on 2026-12-15 at 09:01 because the app had just
restarted and the on-device engine was cold. The engine is started at boot
only for somebody who was dictating shortly before.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.dictation import idle_release, recent_use
from dodaios.speech.pipeline import SpeechPipeline as Control


@pytest.fixture(autouse=True)
def _fresh_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recent_use, "_last_write", {})


def _set_last_use(folder: Path, seconds_ago: float) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / recent_use.FILE_NAME).write_text(f"{time.time() - seconds_ago:.0f}", "utf-8")


def test_a_dictation_is_remembered_and_counts_within_the_idle_window(tmp_path: Path) -> None:
    assert recent_use.was_in_use(tmp_path, 600.0) is False  # nobody ever dictated
    recent_use.note(tmp_path)
    assert recent_use.was_in_use(tmp_path, 600.0) is True

    _set_last_use(tmp_path, 600.0 + recent_use.RESTART_ALLOWANCE_S - 5)
    assert recent_use.was_in_use(tmp_path, 600.0) is True
    _set_last_use(tmp_path, 600.0 + recent_use.RESTART_ALLOWANCE_S + 5)
    assert recent_use.was_in_use(tmp_path, 600.0) is False


def test_without_an_idle_release_a_dictation_of_the_last_day_counts(tmp_path: Path) -> None:
    _set_last_use(tmp_path, 3600.0)
    assert recent_use.was_in_use(tmp_path, 0.0) is True
    _set_last_use(tmp_path, recent_use.WITHOUT_RELEASE_S + 60)
    assert recent_use.was_in_use(tmp_path, 0.0) is False


def test_an_unreadable_or_future_time_starts_cold(tmp_path: Path) -> None:
    (tmp_path / recent_use.FILE_NAME).write_text("not a number", "utf-8")
    assert recent_use.was_in_use(tmp_path, 600.0) is False
    _set_last_use(tmp_path, -3600.0)  # a clock that was set back
    assert recent_use.was_in_use(tmp_path, 600.0) is False


def test_the_file_is_written_at_most_once_per_interval(tmp_path: Path) -> None:
    recent_use.note(tmp_path)
    path = tmp_path / recent_use.FILE_NAME
    path.write_text("1", "utf-8")
    recent_use.note(tmp_path)  # within the interval: not written again
    assert path.read_text("utf-8") == "1"


def test_a_folder_that_cannot_be_written_is_not_an_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", "utf-8")
    recent_use.note(blocker / "below-a-file")
    assert recent_use.was_in_use(blocker / "below-a-file", 600.0) is False


class _Engine:
    def __init__(self) -> None:
        self.warmed = 0

    def warm_up(self) -> None:
        self.warmed += 1


def _pipeline(folder: Path, engine: _Engine) -> Any:
    pipe = object.__new__(Control)
    pipe._dictation_use_folder = folder
    pipe._dictation_cfg = SimpleNamespace(local_idle_minutes=10.0)
    pipe._dictation_resolution = lambda: SimpleNamespace(
        recognizers=(SimpleNamespace(id="faster-whisper", provider=engine),)
    )
    return pipe


def _boot_warmup(pipe: Any) -> None:
    async def run() -> None:
        pipe._schedule_dictation_warmup()
        task = getattr(pipe, "_dictation_warmup_task", None)
        if task is not None:
            await task

    asyncio.run(run())


def test_the_engine_is_warmed_at_start_for_somebody_who_was_dictating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JARVIS_DICTATION_BOOT_WARMUP", raising=False)
    monkeypatch.setattr(idle_release, "memory_is_ample", lambda: False)
    engine = _Engine()
    _boot_warmup(_pipeline(tmp_path, engine))
    assert engine.warmed == 0  # never dictated: no engine from boot

    _set_last_use(tmp_path, 90.0)  # dictated, then the app restarted
    _boot_warmup(_pipeline(tmp_path, engine))
    assert engine.warmed == 1

    _set_last_use(tmp_path, 3600.0)  # an hour ago: the engine had been given back
    _boot_warmup(_pipeline(tmp_path, engine))
    assert engine.warmed == 1


def test_spare_memory_warms_the_engine_for_a_dictation_of_the_last_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JARVIS_DICTATION_BOOT_WARMUP", raising=False)
    monkeypatch.setattr(idle_release, "memory_is_ample", lambda: True)
    engine = _Engine()
    _boot_warmup(_pipeline(tmp_path, engine))
    assert engine.warmed == 0  # never dictated: no engine, however much memory

    _set_last_use(tmp_path, 3600.0)
    _boot_warmup(_pipeline(tmp_path, engine))
    assert engine.warmed == 1

    _set_last_use(tmp_path, 3 * 24 * 3600.0)
    _boot_warmup(_pipeline(tmp_path, engine))
    assert engine.warmed == 1
