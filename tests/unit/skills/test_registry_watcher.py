"""The skill registry reloads when a skill file changes, and only then.

Its reload reads every skill file. Reloading on any observer event made it
reload itself about twice a second for as long as the app ran.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodaios.skills import registry as registry_module
from dodaios.skills.registry import SkillRegistry

pytestmark = pytest.mark.skipif(
    not registry_module._HAVE_WATCHDOG, reason="watchdog is not installed"
)

_SKILL = """---
name: {name}
description: A skill used by the watcher test.
---

# {name}

{body}
"""


def _write(root: Path, name: str, body: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "SKILL.md"
    file.write_text(_SKILL.format(name=name, body=body), encoding="utf-8")
    return file


async def _until(condition, within_s: float = 15.0) -> bool:
    deadline = asyncio.get_running_loop().time() + within_s
    while asyncio.get_running_loop().time() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


async def test_one_change_is_one_reload_and_the_reload_does_not_trigger_the_next(
    tmp_path: Path,
) -> None:
    for index in range(6):
        _write(tmp_path, f"skill-{index}", "first text")
    registry = SkillRegistry(root=tmp_path, bus=None, debounce_ms=100)
    registry.reload_sync()
    loaded = registry._generation
    assert registry.start_watcher(asyncio.get_running_loop())
    try:
        # Nothing changed: reading the files at start-up must not count.
        await asyncio.sleep(1.0)
        assert registry._generation == loaded

        _write(tmp_path, "skill-0", "second text")
        assert await _until(lambda: registry._generation > loaded), "the change was not noticed"

        # The reload read all six files. Give a self-triggered loop time to show.
        await asyncio.sleep(2.0)
        assert registry._generation - loaded <= 2, (
            f"{registry._generation - loaded} reloads followed one change"
        )
    finally:
        registry.stop_watcher()


async def test_a_new_skill_and_a_removed_skill_are_noticed(tmp_path: Path) -> None:
    _write(tmp_path, "kept", "text")
    registry = SkillRegistry(root=tmp_path, bus=None, debounce_ms=100)
    registry.reload_sync()
    assert registry.start_watcher(asyncio.get_running_loop())
    try:
        added = _write(tmp_path, "added", "text")
        assert await _until(lambda: "added" in {skill.name for skill in registry.list()})

        added.unlink()
        assert await _until(lambda: "added" not in {skill.name for skill in registry.list()})
    finally:
        registry.stop_watcher()
