"""A stop request can only target a specific activity in a specific turn."""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web.agent_chat_routes import router
from tests.fakes.fake_agent_chat import FakeChatService


def test_stop_activity_is_scoped_and_never_falls_back_to_cancelling_the_turn() -> None:
    requests: list[tuple[str, str, str]] = []

    class Service(FakeChatService):
        async def stop_activity(self, session_id: str, turn_id: str, task_id: str) -> bool:
            requests.append((session_id, turn_id, task_id))
            return requests[-1] == ("one", "live", "task")

    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = Service(SimpleNamespace(get_session={"one": 1, "two": 2}.get))
    path = "/api/agent-chat/sessions/{session_id}/activities/stop"
    assert app.openapi()["paths"][path]["post"]["x-jarvis-dangerous"] is True
    body = {"turn_id": "live", "task_id": "task"}
    with TestClient(app) as client:
        for bad in [{}, {"turn_id": "live"}, {**body, "task_id": " "}, {**body, "pid": 42}]:
            assert client.post(path.format(session_id="one"), json=bad).status_code == 422
        assert client.post(path.format(session_id="missing"), json=body).status_code == 404
        assert not requests
        one = path.format(session_id="one")
        other = path.format(session_id="two")
        assert client.post(other, json=body).json() == {"accepted": False}
        stale = client.post(one, json={**body, "turn_id": "stale"})
        assert stale.json() == {"accepted": False}
        assert client.post(one, json=body).json() == {"accepted": True}
    assert requests == [("two", "live", "task"), ("one", "stale", "task"), ("one", "live", "task")]
