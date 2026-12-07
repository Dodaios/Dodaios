"""Corrupt core_memory.json files log warnings on load and reload instead of failing silently."""

from __future__ import annotations

import logging
from pathlib import Path

from dodaios.memory.core_memory import CoreMemory


def test_corrupt_json_logs_warning_on_load_and_backs_up(tmp_path: Path, caplog) -> None:
    path = tmp_path / "core_memory.json"
    path.write_text("{corrupt json", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="dodaios.memory.core_memory"):
        cm = CoreMemory.load(path)

    assert cm.get_section("persona")["role"]
    assert path.with_suffix(".corrupted.json").exists()
    assert any(
        r.levelno == logging.WARNING and "corrupt JSON" in r.getMessage() for r in caplog.records
    )


def test_corrupt_json_logs_warning_on_reload_and_keeps_state(tmp_path: Path, caplog) -> None:
    path = tmp_path / "core_memory.json"
    cm = CoreMemory.load(path)
    cm.add_fact("prefers concise answers", category="style")
    path.write_text("{broken reload", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="dodaios.memory.core_memory"):
        cm.reload()

    assert "prefers concise answers" in cm.get_section("user_facts")["style"]
    assert any(
        r.levelno == logging.WARNING and "reload" in r.getMessage() for r in caplog.records
    )
