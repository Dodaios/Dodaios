"""The registry's monotonic reload counter.

Derived read-only caches (the relevance match index) key on
``(id(registry), generation)`` so a hot reload invalidates them lazily. That
indirection is deliberate: building the index *inside* the reload would put
CPU on the deferred boot scan (AP-26) and thrash while the watchdog fires on
every keystroke in an open SKILL.md.

The counter therefore has exactly one contract — it must change whenever the
skill set might have changed, and never go backwards. A reload that forgets to
bump it serves a stale index forever, which reads as "my edited skill still
doesn't match".
"""
from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.skills.registry import SkillRegistry

_SKILL = """---
schema_version: "1"
name: {name}
version: "1.0.0"
description: A test skill for the generation counter.
category: general
---

# {name}

Do the thing.
"""


def _write_skill(root: Path, name: str) -> None:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(_SKILL.format(name=name), encoding="utf-8")


def test_generation_starts_at_zero(tmp_path: Path) -> None:
    assert SkillRegistry(tmp_path).generation == 0


def test_sync_reload_bumps_the_generation(tmp_path: Path) -> None:
    _write_skill(tmp_path, "alpha")
    registry = SkillRegistry(tmp_path)

    registry.reload_sync()
    first = registry.generation
    assert first == 1

    registry.reload_sync()
    assert registry.generation == first + 1


async def test_async_reload_bumps_the_generation(tmp_path: Path) -> None:
    _write_skill(tmp_path, "alpha")
    registry = SkillRegistry(tmp_path)

    await registry.reload()
    first = registry.generation
    assert first == 1

    await registry.reload()
    assert registry.generation == first + 1


def test_generation_changes_when_a_skill_is_added(tmp_path: Path) -> None:
    """The case a cache actually depends on: new skill, new generation."""
    _write_skill(tmp_path, "alpha")
    registry = SkillRegistry(tmp_path)
    registry.reload_sync()
    before = registry.generation

    _write_skill(tmp_path, "beta")
    registry.reload_sync()

    assert registry.generation != before
    assert {s.name for s in registry.list()} == {"alpha", "beta"}


def test_generation_is_monotonic_and_read_only(tmp_path: Path) -> None:
    registry = SkillRegistry(tmp_path)
    seen = [registry.generation]
    for _ in range(5):
        registry.reload_sync()
        seen.append(registry.generation)
    assert seen == sorted(seen)
    assert len(set(seen)) == len(seen)

    with pytest.raises(AttributeError):
        registry.generation = 99  # type: ignore[misc]


async def test_debounced_reload_fires_once_after_burst_of_events(tmp_path: Path) -> None:
    """Two or more FS events inside the debounce window must trigger one reload, never zero."""
    import asyncio

    _write_skill(tmp_path, "alpha")
    registry = SkillRegistry(tmp_path, debounce_ms=40)
    await registry.reload()
    assert registry.generation == 1

    reloads = 0
    real_reload = registry.reload

    async def counting_reload():
        nonlocal reloads
        reloads += 1
        return await real_reload()

    registry.reload = counting_reload  # type: ignore[method-assign]
    registry._loop = asyncio.get_running_loop()

    _write_skill(tmp_path, "beta")
    registry._schedule_reload()
    await asyncio.sleep(0.015)
    registry._schedule_reload()
    await asyncio.sleep(0.015)
    registry._schedule_reload()

    # Wait past the final deadline.
    for _ in range(40):
        if reloads >= 1 and registry._pending_reload is None:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)

    assert reloads == 1
    assert registry.generation == 2
    assert registry._pending_reload is None
    assert {s.name for s in registry.list()} == {"alpha", "beta"}


async def test_debounced_reload_concurrent_tasks_never_drop_reload(tmp_path: Path) -> None:
    """Two overlapping _debounced_reload coroutines must coalesce into one reload."""
    import asyncio
    import time

    _write_skill(tmp_path, "alpha")
    registry = SkillRegistry(tmp_path, debounce_ms=30)
    await registry.reload()
    reloads = 0
    real_reload = registry.reload

    async def counting_reload():
        nonlocal reloads
        reloads += 1
        return await real_reload()

    registry.reload = counting_reload  # type: ignore[method-assign]
    _write_skill(tmp_path, "gamma")

    registry._pending_reload = time.monotonic() + 0.025
    first = asyncio.create_task(registry._debounced_reload())
    await asyncio.sleep(0.010)
    registry._pending_reload = time.monotonic() + 0.025
    second = asyncio.create_task(registry._debounced_reload())
    await asyncio.gather(first, second)

    assert reloads == 1
    assert registry._pending_reload is None
    assert {s.name for s in registry.list()} == {"alpha", "gamma"}
