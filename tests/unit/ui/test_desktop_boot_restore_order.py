"""Workspaces are reattached the moment the app can answer, not behind the voice gate.

After a restart every open pane asks for its terminal at once. Their
workspace used to be reopened only after the wake-model gate (up to twelve
seconds) and the whole of ``server.start``; until then each pane was told
"not ready".
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.ui import desktop_boot


def _boot(order: list[str], *, wake_loaded: bool) -> desktop_boot.BackendBoot:
    wake = asyncio.Event()
    if wake_loaded:
        wake.set()

    class _Server:
        app = SimpleNamespace(state=SimpleNamespace())

        async def prepare_app(self) -> None:
            order.append("prepare_app")

        async def start(self, *, start_serving: bool) -> None:
            order.append("server.start")

    async def _idle() -> None:
        return None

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
    boot.build_brain_bg = _idle
    boot.start_enabled_mcps = _idle
    boot.bootstrap_workflows = _idle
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


def test_restore_is_scheduled_before_the_wake_gate_and_server_start(order: list[str]) -> None:
    async def run() -> None:
        boot = _boot(order, wake_loaded=False)
        task: asyncio.Task[Any] = asyncio.create_task(boot.heavy_backend())
        for _ in range(20):
            await asyncio.sleep(0)
        # Still waiting for the wake model: the panes can already be reattached.
        assert order == ["prepare_app", "set_app", "restore"]
        boot.app._wake_model_loaded.set()
        await task

    asyncio.run(run())
    assert order == ["prepare_app", "set_app", "restore", "server.start", "turn_reattach"]


def test_a_restore_that_cannot_be_scheduled_does_not_stop_the_backend(
    order: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _broken() -> None:
        raise RuntimeError("terminal host module failed to load")

    monkeypatch.setattr("dodaios.agentic_ide.session.schedule_boot_restore", _broken)

    async def run() -> None:
        await _boot(order, wake_loaded=True).heavy_backend()

    asyncio.run(run())
    assert order == ["prepare_app", "set_app", "server.start", "turn_reattach"]
