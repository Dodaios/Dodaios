"""Coalesced "read this view again" notices (ADR-0049, item 7).

A view that polls slowly while the socket is live must still hear about every
change that used to show up through its fast poll. These tests pin the two
halves of that promise: the notice itself (one per topic per window, from any
thread, nothing when no window listens) and the places that change the state
the polled views read.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from dodaios.core import view_invalidation
from dodaios.core.events import UiViewInvalidated


@pytest.fixture(autouse=True)
def _detached() -> Any:
    view_invalidation.detach()
    yield
    view_invalidation.detach()


async def _collect() -> list[Any]:
    sent: list[Any] = []

    async def publish(event: Any) -> None:
        sent.append(event)

    view_invalidation.attach(publish, asyncio.get_running_loop())
    return sent


async def test_a_burst_of_changes_becomes_one_notice_per_topic() -> None:
    sent = await _collect()
    for _ in range(20):
        view_invalidation.invalidate(view_invalidation.TOPIC_IDE_STATE)
    view_invalidation.invalidate(view_invalidation.TOPIC_IDE_PROJECTS)
    await asyncio.sleep(view_invalidation.COALESCE_S + 0.1)

    assert all(isinstance(event, UiViewInvalidated) for event in sent)
    assert sorted(event.topic for event in sent) == ["ide_projects", "ide_state"]


async def test_a_change_after_the_window_closes_is_sent_again() -> None:
    sent = await _collect()
    view_invalidation.invalidate(view_invalidation.TOPIC_IDE_STATE)
    await asyncio.sleep(view_invalidation.COALESCE_S + 0.1)
    view_invalidation.invalidate(view_invalidation.TOPIC_IDE_STATE)
    await asyncio.sleep(view_invalidation.COALESCE_S + 0.1)

    assert [event.topic for event in sent] == ["ide_state", "ide_state"]


async def test_a_change_made_on_a_worker_thread_is_announced_on_the_loop() -> None:
    sent = await _collect()
    worker = threading.Thread(
        target=view_invalidation.invalidate, args=(view_invalidation.TOPIC_IDE_PROJECTS,)
    )
    worker.start()
    worker.join()
    await asyncio.sleep(view_invalidation.COALESCE_S + 0.1)

    assert [event.topic for event in sent] == ["ide_projects"]


async def test_nothing_is_sent_while_no_window_is_connected() -> None:
    sent = await _collect()
    view_invalidation.detach()
    view_invalidation.invalidate(view_invalidation.TOPIC_IDE_STATE)
    await asyncio.sleep(view_invalidation.COALESCE_S + 0.1)

    assert sent == []
    assert view_invalidation.attached() is False


async def test_a_deaf_bus_is_logged_not_raised() -> None:
    async def publish(event: Any) -> None:
        raise RuntimeError("bus gone")

    view_invalidation.attach(publish, asyncio.get_running_loop())
    view_invalidation.invalidate(view_invalidation.TOPIC_IDE_STATE)
    await asyncio.sleep(view_invalidation.COALESCE_S + 0.1)


# --------------------------------------------------------------------------- #
# The places that change what the polled views read                           #
# --------------------------------------------------------------------------- #


@pytest.fixture()
def announced(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    topics: list[str] = []
    monkeypatch.setattr(view_invalidation, "invalidate", lambda topic, key="": topics.append(topic))
    return topics


def test_a_project_saved_to_the_library_is_announced(tmp_path: Path, announced: list[str]) -> None:
    from dodaios.agentic_ide import library

    folder = tmp_path / "repo"
    folder.mkdir()
    project = library.ensure_project(folder)
    announced.clear()
    library.update_project(project.id, name="Renamed")

    assert view_invalidation.TOPIC_IDE_PROJECTS in announced


def test_a_new_or_read_notification_is_announced(announced: list[str]) -> None:
    from dodaios.agentic_ide.notifications import Notification, NotificationCenter

    center = NotificationCenter()
    entry = Notification(
        id="n1",
        kind="completed",
        workspace_id="w1",
        workspace="App",
        pane_key="t1",
        pane="T1",
        agent="shell",
        display_name="Shell",
        title="Done",
        detail="",
        created_at=0.0,
    )
    center.add(entry)
    assert announced == [view_invalidation.TOPIC_IDE_NOTIFICATIONS]

    center.mark_read()
    center.mark_read()  # nothing left to change: no second notice
    center.clear()
    assert announced == [view_invalidation.TOPIC_IDE_NOTIFICATIONS] * 3


async def test_every_grid_change_announces_the_state_and_the_tree(announced: list[str]) -> None:
    from dodaios.agentic_ide.session import Registry

    registry = Registry()
    await registry._persist()

    assert announced == [view_invalidation.TOPIC_IDE_STATE, view_invalidation.TOPIC_IDE_PROJECTS]
