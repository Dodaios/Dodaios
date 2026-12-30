"""A live alert can act only on its own still-running delegated turn."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.orchestrator.verification import live_watch
from dodaios.ui.web.agent_chat_routes import router
from tests.fakes.factory_orders import OrderLog
from tests.fakes.fake_agent_chat import FakeChatService

ACTION = "/api/agent-chat/sessions/lead/delegated/job_one/intervene"
ORDER = {"turn_id": "t1", "worker_session_id": "worker", "action": "pause"}


class _Worker(FakeChatService):
    _live_watch: Any

    add_event_listener = AgentChatService.add_event_listener
    _deliver_event = AgentChatService._deliver_event

    def __init__(self) -> None:
        super().__init__(AgentChatStore(":memory:"))
        self._running: dict[str, Any] = {}
        self._subscribers: dict[str, Any] = {}
        self._event_listeners: list[Any] = []
        self._society_send_queues = {"worker": SimpleNamespace(items=["next"], paused=False)}
        self.current = "t1"
        self.controls: list[tuple[str, str, str, str]] = []

    def running_turn_id(self, _sid: str) -> str:
        return self.current

    def can_steer(self, _sid: str) -> bool:
        return True

    async def cancel(self, sid: str, *, expected_turn_id: str) -> bool:
        self.controls.append(("pause", sid, expected_turn_id, ""))
        return expected_turn_id == self.current

    async def steer(self, sid: str, text: str, *, expected_turn_id: str, author: Any) -> bool:
        assert author is None
        self.controls.append(("steer", sid, expected_turn_id, text))
        return expected_turn_id == self.current


@pytest.fixture
async def alert():
    svc = _Worker()
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    events = OrderLog()
    with live_watch.watching(
        svc, run_id="job_one", session_id="worker", lead_session_id="lead", folder="/project",
    ):
        svc._deliver_event("worker", events.start_turn("t1"))
    for i in range(3):
        events.run(str(i), "pytest", "1 failed", is_error=True)
        for event in events.events[-2:]:
            svc._deliver_event("worker", event)
    await asyncio.gather(*svc._live_watch.tasks)
    assert svc.notices[0][1]["kind"] == "drift_detected"
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, svc
    finally:
        svc._deliver_event("worker", events.finish())
        await asyncio.gather(*svc._live_watch.tasks)
        svc.store.close()


async def test_pause_stops_the_cited_turn_and_holds_queued_messages(alert):
    client, svc = alert
    reply = await client.post(ACTION, json=ORDER)
    assert reply.json() == {"accepted": True}
    assert svc.controls == [("pause", "worker", "t1", "")]
    assert svc._society_send_queues["worker"].paused is True


async def test_steer_is_never_queued_into_a_later_turn(alert):
    client, svc = alert
    order = {**ORDER, "action": "steer"}
    assert (await client.post(ACTION, json=order)).status_code == 422
    reply = await client.post(ACTION, json={**order, "text": "Read the failure first."})
    assert reply.json() == {"accepted": True}
    assert svc.controls == [("steer", "worker", "t1", "Read the failure first.")]
    assert not svc._society_send_queues["worker"].paused
    assert not svc.sent


async def test_forged_ids_or_interactive_takeover_cannot_control_a_worker(alert):
    client, svc = alert
    for url, data in (
        (ACTION.replace("lead", "other"), ORDER),
        (ACTION.replace("job_one", "job_two"), ORDER),
        (ACTION, {**ORDER, "worker_session_id": "other"}),
        (ACTION, {**ORDER, "turn_id": "other"}),
    ):
        assert (await client.post(url, json=data)).status_code == 409
    svc.current = "interactive"
    assert (await client.post(ACTION, json=ORDER)).status_code == 409
    assert not svc.controls and not svc._society_send_queues["worker"].paused
