"""A pane's recap change reaches a connected window without the 4 s poll.

The Agentic-IDE view no longer re-reads its state every 4 s while the socket is
live. The recap line on each pane header used to arrive only through that
poll, so the notification sweep (every ``SWEEP_INTERVAL_S``) now checks for a
changed recap and sends one ``ide_state`` notice; the window reads once.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agentic_ide import cli_title, notifications, recap_engine, recap_feed
from dodaios.core import view_invalidation
from dodaios.core.events import UiViewInvalidated


@dataclass
class _Transcript:
    generation: int = 0

    def lines(self) -> list[str]:
        return []


@dataclass
class _Pane:
    key: str
    history_id: str
    words: str
    status: str = "live"
    prompts_sent: int = 0
    last_prompt_at: float | None = None
    last_submit_at: float | None = None
    transcript: _Transcript = field(default_factory=_Transcript)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch) -> Any:
    computed: list[str] = []

    def fake_recap(term: Any, *, lines: Any = None, explain: bool = True) -> Any:
        computed.append(term.key)
        return SimpleNamespace(headline=term.words, detail=term.words)

    monkeypatch.setattr(recap_engine, "recap_for", fake_recap)
    monkeypatch.setattr(cli_title, "title_for", lambda term: "")
    recap_feed.reset()
    view_invalidation.detach()
    yield computed
    view_invalidation.detach()
    recap_feed.reset()


def _registry(*panes: _Pane) -> Any:
    return SimpleNamespace(sessions=[SimpleNamespace(id="w1", terminals=list(panes))])


def test_only_a_changed_recap_counts_and_idle_panes_are_not_recomputed(
    _isolated: list[str],
) -> None:
    feed = recap_feed.RecapFeed()
    pane = _Pane("t1", "h1", "Reading the tests")
    panes = recap_feed.panes_of(_registry(pane))

    assert feed.changed(panes) is False  # first sight: announced when it opened
    assert feed.changed(panes) is False
    assert _isolated == ["t1"]  # nothing moved, nothing recomputed

    pane.transcript.generation += 1  # it printed, but the recap reads the same
    assert feed.changed(panes) is False

    pane.transcript.generation += 1
    pane.words = "Fixing the login test"
    assert feed.changed(panes) is True
    assert _isolated == ["t1", "t1", "t1"]


def test_a_model_written_or_pinned_recap_counts_without_new_output() -> None:
    feed = recap_feed.RecapFeed()
    pane = _Pane("t1", "h1", "Working")
    panes = recap_feed.panes_of(_registry(pane))
    feed.changed(panes)

    recap_engine.pin("h1", "Ship the release")
    pane.words = "Ship the release"
    try:
        assert feed.changed(panes) is True
    finally:
        recap_engine.unpin("h1")


async def test_a_recap_change_reaches_a_connected_window_within_one_sweep() -> None:
    sent: list[Any] = []
    arrived = asyncio.Event()

    async def publish(event: Any) -> None:
        sent.append(event)
        arrived.set()

    pane = _Pane("t1", "h1", "Reading the tests")
    registry = _registry(pane)
    view_invalidation.attach(publish, asyncio.get_running_loop())
    assert await recap_feed.announce_changes(registry) is False

    pane.transcript.generation += 1
    pane.words = "Fixing the login test"
    loop = asyncio.get_running_loop()
    started = loop.time()
    assert await recap_feed.announce_changes(registry) is True
    await asyncio.wait_for(arrived.wait(), timeout=2)

    assert [(type(e), e.topic) for e in sent] == [(UiViewInvalidated, "ide_state")]
    # The sweep runs every SWEEP_INTERVAL_S; the notice leaves within the
    # coalescing window after it: a recap is on screen within about 2.5 s.
    assert loop.time() - started <= view_invalidation.COALESCE_S + 0.2
    assert notifications.SWEEP_INTERVAL_S + view_invalidation.COALESCE_S <= 2.5


async def test_nothing_is_computed_while_no_window_is_connected(_isolated: list[str]) -> None:
    assert await recap_feed.announce_changes(_registry(_Pane("t1", "h1", "x"))) is False
    assert _isolated == []


async def test_a_failing_sweep_step_does_not_silence_recap_notices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agentic_ide import task_state

    async def broken(registry: Any) -> None:
        raise RuntimeError("one bad pane")

    checked = asyncio.Event()

    async def announce(registry: Any) -> bool:
        checked.set()
        return False

    monkeypatch.setattr(notifications, "SWEEP_INTERVAL_S", 0.01)
    monkeypatch.setattr(task_state, "refresh", broken)
    monkeypatch.setattr(recap_feed, "announce_changes", announce)
    task = asyncio.get_running_loop().create_task(
        notifications._run(_registry(_Pane("t1", "h1", "x")))
    )
    try:
        await asyncio.wait_for(checked.wait(), timeout=2)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
