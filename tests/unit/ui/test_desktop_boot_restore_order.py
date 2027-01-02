"""What the window asks for is ready the moment the app can answer, not behind the voice gate.

After a restart every open pane asks for its terminal at once. Their
workspace used to be reopened only after the wake-model gate (up to twelve
seconds) and the whole of ``server.start``; until then each pane was told
"not ready". The same held for missions, sessions and tasks, which
``server.start`` brings up: they come before the gate too. What is heavy on
the processor and shows nothing (the ambient loops, the brain) still waits.

Once the gate opens, the brain is handed in at once: it does not wait for the
ambient loops, which queue behind route imports, scans and file-index walks.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.ui import desktop_boot


def _boot(
    order: list[str], *, wake_loaded: bool, ambient_s: float = 0.0
) -> desktop_boot.BackendBoot:
    wake = asyncio.Event()
    if wake_loaded:
        wake.set()

    class _Server:
        app = SimpleNamespace(state=SimpleNamespace())

        async def prepare_app(self) -> None:
            order.append("prepare_app")

        async def start(self, *, start_serving: bool, ambient_loops_in_background: bool) -> None:
            assert ambient_loops_in_background, "the window's stores waited for the ambient loops"
            order.append("server.start")

        async def wait_ambient_subscribers(self) -> None:
            order.append("subscribers")

        async def wait_ambient_loops(self) -> None:
            # The real loops are five boot-queue items that each rejoin the
            # queue behind whatever else waits there: they take a while.
            await asyncio.sleep(ambient_s)
            order.append("ambient_loops")

    async def _idle() -> None:
        return None

    async def _brain() -> None:
        order.append("brain")

    boot = object.__new__(desktop_boot.BackendBoot)
    boot.app = SimpleNamespace(
        _shutdown_done=False,
        _wake_model_loaded=wake,
        cfg=SimpleNamespace(ui=SimpleNamespace(admin_api_port=0)),
    )
    boot.loop = asyncio.get_running_loop()
    boot.server = _Server()
    boot.bootstrap = SimpleNamespace(set_app=lambda app: order.append("set_app"))
    boot.bp = False
    boot.bp_t0 = 0.0
    boot.db_mark = lambda name: None
    boot.build_brain_bg = _brain
    boot.start_enabled_mcps = _idle
    boot.bootstrap_workflows = _idle
    boot.bootstrap_conductor = _idle
    return boot


@pytest.fixture
def order(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(desktop_boot._da, "_write_meta", lambda port, pid: None)
    monkeypatch.setattr(desktop_boot._da, "_log_input_isolation", lambda: None)
    monkeypatch.setattr("dodaios.agentic_ide.host_mode.enable", lambda: None)
    monkeypatch.setattr(
        "dodaios.agentic_ide.session.schedule_boot_restore", lambda: seen.append("restore")
    )
    monkeypatch.setattr(
        "dodaios.ui.web.agent_chat_routes.schedule_turn_reattach",
        lambda state: seen.append("turn_reattach"),
    )
    return seen


def test_the_window_is_served_before_the_wake_gate_and_the_heavy_work_after_it(
    order: list[str],
) -> None:
    served = ["prepare_app", "set_app", "restore", "server.start", "turn_reattach"]

    async def run() -> None:
        boot = _boot(order, wake_loaded=False, ambient_s=0.3)
        task: asyncio.Task[Any] = asyncio.create_task(boot.heavy_backend())
        for _ in range(200):
            if order == served:
                break
            await asyncio.sleep(0.01)
        for _ in range(20):
            await asyncio.sleep(0)
        # Still waiting for the wake model: the panes are reattached and the
        # stores the window reads are up; the ambient loops and the brain wait.
        assert order == served
        boot.app._wake_model_loaded.set()
        await task
        for _ in range(20):
            await asyncio.sleep(0)

    asyncio.run(run())
    # The brain was built while the ambient loops were still coming up, but
    # only once learning, notify and triggers listened to the bus.
    assert order == [*served, "subscribers", "brain", "ambient_loops"]


def test_a_restore_that_cannot_be_scheduled_does_not_stop_the_backend(
    order: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _broken() -> None:
        raise RuntimeError("terminal host module failed to load")

    monkeypatch.setattr("dodaios.agentic_ide.session.schedule_boot_restore", _broken)

    async def run() -> None:
        await _boot(order, wake_loaded=True).heavy_backend()

    asyncio.run(run())
    assert order[:5] == ["prepare_app", "set_app", "server.start", "turn_reattach", "subscribers"]
