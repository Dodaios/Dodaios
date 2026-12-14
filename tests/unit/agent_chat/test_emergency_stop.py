"""Global emergency STOP control across all active agent-chat turns."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.service import AgentChatService, _Running
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router


def _app(tmp_path: Path) -> tuple[FastAPI, AgentChatService]:
    svc = AgentChatService(
        AgentChatStore(tmp_path / "stop.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    return app, svc


def test_stop_all_returns_zero_when_idle(tmp_path: Path) -> None:
    app, _svc = _app(tmp_path)
    with TestClient(app) as client:
        res = client.post("/api/agent-chat/stop-all", headers={"x-jarvis-stop-via": "topbar"})
    assert res.status_code == 200, res.text
    assert res.json() == {"stopped": 0}


def test_stop_all_cancels_all_active_turns_without_closing_controls(tmp_path: Path) -> None:
    svc = AgentChatService(
        AgentChatStore(tmp_path / "stop_active.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    s1 = svc.store.create_session(
        provider="fakeprov", model="", effort="", cwd=str(tmp_path), surface="agent"
    )
    s2 = svc.store.create_session(
        provider="fakeprov", model="", effort="", cwd=str(tmp_path), surface="jarvis"
    )

    async def exercise() -> int:
        cancel1 = asyncio.Event()
        cancel2 = asyncio.Event()

        async def wait_until_cancelled(ev: asyncio.Event, sid: str) -> None:
            try:
                await ev.wait()
            finally:
                svc._running.pop(sid, None)

        task1 = asyncio.create_task(wait_until_cancelled(cancel1, s1.session_id))
        task2 = asyncio.create_task(wait_until_cancelled(cancel2, s2.session_id))
        run1 = _Running(turn_id="t-1", cancel=cancel1)
        run1.task = task1
        run2 = _Running(turn_id="t-2", cancel=cancel2)
        run2.task = task2
        svc._running[s1.session_id] = run1
        svc._running[s2.session_id] = run2

        assert svc.is_running(s1.session_id)
        assert svc.is_running(s2.session_id)

        stopped = await svc.cancel_all(shutdown=False)
        assert not svc.is_running(s1.session_id)
        assert not svc.is_running(s2.session_id)
        assert cancel1.is_set()
        assert cancel2.is_set()
        return stopped

    count = asyncio.run(exercise())
    assert count == 2


def test_stop_all_route_reports_stopped_count_and_is_marked_dangerous(tmp_path: Path) -> None:
    app, svc = _app(tmp_path)
    calls: list[bool] = []

    async def fake_cancel_all(*, shutdown: bool = True) -> int:
        calls.append(shutdown)
        return 3

    svc.cancel_all = fake_cancel_all  # type: ignore[method-assign]

    with TestClient(app) as client:
        res = client.post("/api/agent-chat/stop-all", headers={"x-jarvis-stop-via": "emergency"})
        schema = client.get("/openapi.json").json()

    assert res.status_code == 200, res.text
    assert res.json() == {"stopped": 3}
    assert calls == [False]
    stop_op = schema["paths"]["/api/agent-chat/stop-all"]["post"]
    assert stop_op.get("x-jarvis-dangerous") is True
