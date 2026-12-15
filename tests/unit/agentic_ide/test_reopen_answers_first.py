"""Reopening a closed workspace answers with its grid before the slow work.

Reported as "when I go to an old workspace it loads extremely long". The reopen
starts no agent, yet it used to wait for three things that have nothing to do
with drawing the grid: two writes of the restore point, a trust seed that
parses the coding CLI's whole config (megabytes on a long-lived install), and
the announcement to every other connected window. Each test below holds one of
those open and asks whether the answer still arrives.

Holding them is the point: a wall-clock threshold would pass on a fast disk and
fail on a slow one, while "the answer arrived while the save was still blocked"
is true or false on every machine.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agentic_ide import resume_store
from dodaios.agentic_ide import session as ide
from dodaios.ui.web import agentic_ide_routes as routes
from dodaios.workspace import trust
from tests.fakes.fake_pty_manager import FakePtyManager
from tests.unit.agentic_ide.test_pty_host_adoption import FakeHostedPool

# Generous: only reached when the answer really waits for the held work, which
# is exactly the regression these tests exist to catch.
_ANSWER_WITHIN_S = 5.0


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> ide.Registry:
    monkeypatch.setattr(ide, "agent_argv", lambda agent: (f"/usr/bin/{agent}",))
    instance = ide.Registry(pty_manager=FakePtyManager())
    monkeypatch.setattr(routes, "get_registry", lambda: instance)
    monkeypatch.setattr(ide, "_REGISTRY", instance)
    return instance


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    """Released at teardown whatever happened, so no worker thread is left hanging."""
    event = threading.Event()
    yield event
    event.set()


def _remember(folder: Path, *, panes: int = 3, ws_id: str = "ide_reopen00001") -> str:
    """A workspace that was open once and is closed now."""
    workspace = resume_store.SnapshotWorkspace(
        session_id=ws_id,
        folder=str(folder),
        terminals=[
            resume_store.SnapshotTerminal(
                key=f"t{i}", name=f"T{i}", agent="claude", history_id=f"hist-{i}", column=i
            )
            for i in range(1, panes + 1)
        ],
        saved_at=time.time() - 86_400,
    )
    resume_store.save(resume_store.snapshot_now([workspace]))
    return ws_id


def _request(bus: Any = None) -> SimpleNamespace:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bus=bus)))


async def _settle(registry: ide.Registry) -> None:
    """Let the work a reopen handed off finish."""
    while registry._after_restore:
        await asyncio.gather(*registry._after_restore, return_exceptions=True)
    # The restore point it staged is written behind; wait for the disk too.
    await registry.flush_saves()


async def _noop(*_args: Any, **_kwargs: Any) -> None:
    return None


async def test_the_reopen_answers_while_the_restore_point_write_is_held(
    registry: ide.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gate: threading.Event,
) -> None:
    ws_id = _remember(tmp_path)
    saves: list[resume_store.Snapshot] = []
    real_write = resume_store._write_locked

    def held_write(snapshot: resume_store.Snapshot, *args: Any) -> None:
        saves.append(snapshot)
        gate.wait(timeout=30)
        real_write(snapshot, *args)

    monkeypatch.setattr(resume_store, "_write_locked", held_write)

    answer = await asyncio.wait_for(
        routes.restore_saved_workspace(_request(), ws_id), timeout=_ANSWER_WITHIN_S
    )

    assert answer["session"]["id"] == ws_id
    assert [t["name"] for t in answer["session"]["terminals"]] == ["T1", "T2", "T3"]
    assert answer["state"]["active_id"] == ws_id
    # Still remembered: the write happens after the answer, and only ONCE —
    # it used to happen twice, both before it.
    gate.set()
    await _settle(registry)
    assert len(saves) == 1
    stored = resume_store.load()
    assert stored is not None
    assert stored.is_from_last_session(next(w for w in stored.workspaces if w.session_id == ws_id))


async def test_the_reopen_answers_while_the_trust_seed_is_held_and_no_agent_starts_before_it(
    registry: ide.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gate: threading.Event,
) -> None:
    ws_id = _remember(tmp_path)
    seeded: list[tuple[Path, list[str]]] = []

    def held_trust(root: Path, agents: list[str], **_kwargs: Any) -> list[trust.TrustResult]:
        gate.wait(timeout=30)
        seeded.append((root, list(agents)))
        return [trust.TrustResult(agent, True, "noop", "already trusted") for agent in agents]

    monkeypatch.setattr(trust, "ensure_trusted", held_trust)

    session = await asyncio.wait_for(registry.restore_workspace(ws_id), timeout=_ANSWER_WITHIN_S)
    assert seeded == []  # answered while the seed was still parsing

    # A pane connecting now must not start its agent before the seed landed:
    # it would open on the trust dialog and race its CLI for the same file.
    first = session.terminals[0]
    attach = asyncio.create_task(
        registry.attach("pane:" + first.history_id, 100, 30, _noop, _noop, workspace_id=ws_id)
    )
    await asyncio.sleep(0.05)
    assert registry._pty.spawns == []
    assert not attach.done()

    gate.set()
    await asyncio.wait_for(attach, timeout=_ANSWER_WITHIN_S)
    assert seeded == [(tmp_path, ["claude"])]
    assert len(registry._pty.spawns) == 1


async def test_reopening_the_same_folder_again_does_not_parse_the_config_again(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Path] = []

    def counting_trust(root: Path, agents: list[str], **_kwargs: Any) -> list[trust.TrustResult]:
        calls.append(root)
        return [trust.TrustResult(agent, True, "noop", "already trusted") for agent in agents]

    monkeypatch.setattr(trust, "ensure_trusted", counting_trust)
    ws_id = _remember(tmp_path)
    await registry.restore_workspace(ws_id)
    await _settle(registry)
    await registry.end(ws_id)
    await registry.restore_workspace(ws_id)
    await _settle(registry)

    assert calls == [tmp_path]


async def test_the_reopen_answers_before_other_windows_are_told(
    registry: ide.Registry, tmp_path: Path
) -> None:
    ws_id = _remember(tmp_path)
    release = asyncio.Event()
    told: list[Any] = []

    class StalledBus:
        """A window whose socket stopped draining (a sleeping browser tab)."""

        async def publish(self, event: Any) -> None:
            await release.wait()
            told.append(event)

    answer = await asyncio.wait_for(
        routes.restore_saved_workspace(_request(StalledBus()), ws_id), timeout=_ANSWER_WITHIN_S
    )
    assert answer["ok"] is True
    assert told == []

    release.set()
    await asyncio.gather(*routes._announcing)
    assert [event.reason for event in told] == ["restored"]
    assert told[0].session_id == ws_id


async def test_running_agents_are_rejoined_together_not_one_after_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reopen that finds its agents still running in the host waits for all
    of the re-joins; one after another, that was the sum of every round trip."""
    monkeypatch.setattr(ide, "agent_argv", lambda agent: (f"/usr/bin/{agent}",))
    ws_id = _remember(tmp_path, panes=4)
    every_adopt_started = asyncio.Event()
    in_flight = 0
    widest = 0

    class SlowHost(FakeHostedPool):
        async def adopt(self, terminal_id: str, on_output: Any, on_closed: Any) -> Any:
            nonlocal in_flight, widest
            in_flight += 1
            widest = max(widest, in_flight)
            if widest == 4:
                every_adopt_started.set()
            try:
                # Only returns once all four are in flight at the same time;
                # one after another, the first would wait here forever.
                await asyncio.wait_for(every_adopt_started.wait(), timeout=_ANSWER_WITHIN_S)
                return await FakeHostedPool.adopt(self, terminal_id, on_output, on_closed)
            finally:
                in_flight -= 1

    pool = SlowHost()
    for i in range(1, 5):
        pool.add_hosted(f"h-{i}", history_id=f"hist-{i}", replay=f"agent {i} kept working")

    async def connect(*, start: bool) -> Any:
        return pool

    monkeypatch.setattr(ide, "_connect_pty_host", connect)
    registry = ide.Registry(pty_manager=None)
    registry._host_enabled = True

    session = await registry.restore_workspace(ws_id)

    assert widest == 4
    assert [t.pty_id for t in session.terminals] == ["h-1", "h-2", "h-3", "h-4"]
    assert all(t.status == "live" for t in session.terminals)
    assert pool.spawns == []


async def test_a_rejoined_agent_is_live_before_its_task_clock_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    """The clock is read from the pane's whole conversation file, tens of
    megabytes for a long one; the re-joined pane must not wait for it."""
    from dodaios.agentic_ide import work_timing
    from dodaios.agentic_ide.agent_sessions import ResumeHandle

    monkeypatch.setattr(ide, "agent_argv", lambda agent: (f"/usr/bin/{agent}",))
    started = time.time() - 600
    read: list[str] = []

    def held_clock(agent: str, session_id: str, home: Path | None) -> float:
        gate.wait(timeout=30)
        read.append(session_id)
        return started

    monkeypatch.setattr(work_timing, "recover_start", held_clock)
    workspace = resume_store.SnapshotWorkspace(
        session_id="ide_reopen_clock",
        folder=str(tmp_path),
        terminals=[
            resume_store.SnapshotTerminal(
                key="t1",
                name="T1",
                agent="claude",
                history_id="hist-1",
                resume=ResumeHandle("claude_session", "conv-1", started),
            )
        ],
        saved_at=time.time() - 86_400,
    )
    resume_store.save(resume_store.snapshot_now([workspace]))
    pool = FakeHostedPool()
    pool.add_hosted("h-1", history_id="hist-1", replay="still working")

    async def connect(*, start: bool) -> Any:
        return pool

    monkeypatch.setattr(ide, "_connect_pty_host", connect)
    registry = ide.Registry(pty_manager=None)
    registry._host_enabled = True

    session = await asyncio.wait_for(
        registry.restore_workspace("ide_reopen_clock"), timeout=_ANSWER_WITHIN_S
    )
    term = session.terminals[0]
    assert term.status == "live" and term.pty_id == "h-1"
    assert read == []

    gate.set()
    await asyncio.wait_for(asyncio.gather(*session.lookups), timeout=_ANSWER_WITHIN_S)
    assert read == ["conv-1"]
    assert term.work_started_at == started
