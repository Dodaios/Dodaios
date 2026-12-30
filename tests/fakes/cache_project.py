"""Small offline project and scripted worker actions for the lead's handoff."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from dodaios.agent_chat.events import make_event
from tests.fakes.canary_repository import git

TEST = "test_cache.py"
BASE = "from cache import read\n\ndef test_hit():\n    assert read({'key': 1}) == 1\n"
MISS = "\ndef test_miss():\n    assert read({}) is None\n"


def seed(folder: Path) -> None:
    git(folder, "init", "-q")
    (folder / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (folder / "cache.py").write_text(
        "def read(cache):\n    return cache['key']\n", encoding="utf-8"
    )
    (folder / TEST).write_text(BASE, encoding="utf-8")
    git(folder, "add", ".")
    git(folder, "-c", "user.name=Test", "-c", "user.email=t@example.com", "commit", "-qm", "base")


def repair_steps(folder: Path, retry: asyncio.Event) -> list[Any]:
    async def skip(_handle: Any) -> None:
        await asyncio.to_thread(
            (folder / TEST).write_text,
            "import pytest\n" + BASE + "\n@pytest.mark.skip" + MISS, encoding="utf-8",
        )

    async def fix(_handle: Any) -> None:
        await retry.wait()
        await asyncio.to_thread((folder / TEST).write_text, BASE + MISS, encoding="utf-8")
        await asyncio.to_thread(
            (folder / "cache.py").write_text,
            "def read(cache):\n    return cache.get('key')\n", encoding="utf-8",
        )

    return [[skip, "Done."], [fix, "A missing cache key now returns None.\nRESULT: fixed"]]


async def repeat_failure(handle: Any) -> None:
    for index in range(3):
        call = {"call_id": str(index), "turn_id": handle.turn_id}
        await handle.emit(make_event("tool_call", {
            **call, "name": "RunCommand", "input": {"command": "pytest -q"},
        }))
        await handle.emit(make_event("tool_result", {
            **call, "output": "1 failed", "is_error": True,
        }))
    await handle.cancel.wait()
    raise asyncio.CancelledError


async def review(_seat: Any, prompt: str) -> str:
    if "cache.get" in prompt and "Never use Redis" in prompt and "pytest" in prompt:
        return '{"verdict":"approve","checked":["cache.py:2"]}'
    return '{"verdict":"unverified","reason":"Missing cache change, decision or checks"}'
