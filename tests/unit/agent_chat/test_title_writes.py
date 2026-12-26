"""A blocked native-title commit must not stop desktop callbacks or reorder updates."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.runner_cli.title_writes import persist_title
from dodaios.agent_chat.runner_cli.titles import _sync_cli_title


@pytest.mark.asyncio
async def test_live_titles_yield_the_loop_and_serialize_only_their_own_session():
    loop = asyncio.get_running_loop()
    serving = threading.get_ident()
    started = asyncio.Event()
    release = threading.Event()
    committed = []
    emitted = []

    def save(sid, title):
        assert threading.get_ident() != serving
        if title == "First":
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
        committed.append((sid, title))
        return True

    async def emit(event):
        assert threading.get_ident() == serving
        emitted.append(event["payload"]["cli_title"])

    handle = SimpleNamespace(
        control_service=SimpleNamespace(store=SimpleNamespace(set_cli_title=save)), emit=emit
    )
    kept = [""]
    session = SimpleNamespace(session_id="one")
    first = asyncio.create_task(_sync_cli_title(handle, session, kept, "First"))
    try:
        await asyncio.wait_for(started.wait(), 3)
        second = asyncio.create_task(_sync_cli_title(handle, session, kept, "Second"))
        assert await asyncio.wait_for(persist_title(save, "two", "Other"), 3)
        assert committed == [("two", "Other")]
        assert not emitted
    finally:
        release.set()
    await asyncio.gather(first, second)
    assert committed[1:] == [("one", "First"), ("one", "Second")]
    assert emitted == ["First", "Second"]
    assert kept == ["Second"]


@pytest.mark.asyncio
async def test_cancelled_watcher_keeps_its_place_until_the_write_finishes():
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    written = []

    def save(_sid, title):
        if title == "First":
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
        written.append(title)
        return True

    first = asyncio.create_task(persist_title(save, "one", "First"))
    try:
        await asyncio.wait_for(started.wait(), 3)
        first.cancel()
        second = asyncio.create_task(persist_title(save, "one", "Second"))
        await asyncio.sleep(0)
        assert not first.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second
    assert written == ["First", "Second"]
