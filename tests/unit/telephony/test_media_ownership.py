"""Rejected media sockets never acquire call-registry authority."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.telephony.status import CallRecord, TelephonyManager
from dodaios.ui.web import telephony_routes

pytestmark = pytest.mark.no_auto_web_auth


def make_app():
    app = FastAPI()
    app.include_router(telephony_routes.router)
    app.state.config = SimpleNamespace(integrations=SimpleNamespace(twilio=None))
    app.state.telephony_manager = TelephonyManager()
    return app


def start(call_sid, secret):
    return {
        "event": "start",
        "start": {
            "callSid": call_sid,
            "streamSid": "stream",
            "customParameters": {"secret": secret},
        },
    }


@pytest.mark.parametrize("requested", ["known-active", "known-finished", "unknown"])
def test_invalid_secret_leaves_all_call_state_unchanged(requested, monkeypatch):
    app = make_app()
    mgr = app.state.telephony_manager
    active = object()
    mgr.register_active("known-active", active)
    mgr.register_pending("known-active", "valid-secret")
    pending = mgr.peek_pending("known-active")
    mgr.record_call(CallRecord(call_sid="known-finished", status="completed", turns=3))
    before = mgr.recent_calls()

    def never_build(**kwargs):
        pytest.fail("unauthenticated socket reached session factory")

    monkeypatch.setattr(telephony_routes, "_build_call", never_build)
    with TestClient(app) as client:
        with client.websocket_connect("/api/telephony/media") as ws:
            ws.send_json(start(requested, "invalid"))
            assert ws.receive()["code"] == 1008
    assert mgr.active_session("known-active") is active
    assert mgr.peek_pending("known-active") is pending
    assert mgr.recent_calls() == before


@pytest.mark.parametrize("frame", [
    '["x"]', "5", '{"event": "start", "start": "x"}',
    '{"event": "start", "start": {"customParameters": ["x"]}}',
    '{"event": "start", "start": {"callSid": ["x"]}}',
    '{"event": "start", "start": {"callSid": "known", "customParameters": {"secret": "\\u00e4"}}}',
    '{"event": "start", "start": {"callSid": "known", "customParameters": {"secret": "\\ud800"}}}',
    '{"event": "start", "start": {"callSid": "known", "customParameters": {"secret": 5}}}',
])
def test_a_strangers_malformed_frame_is_refused_not_a_crash(frame, caplog):
    app = make_app()
    app.state.telephony_manager.register_pending("known", "valid-secret")
    with TestClient(app) as client:
        with client.websocket_connect("/api/telephony/media") as ws:
            ws.send_text(frame)
            assert ws.receive()["code"] == 1008
    assert "crashed" not in caplog.text


@pytest.mark.parametrize("second_start", [False, True])
def test_valid_socket_records_its_identity_once(monkeypatch, second_start):
    app = make_app()
    mgr = app.state.telephony_manager
    mgr.register_pending("valid-call", "valid-secret", from_number="from", to_number="to")
    mgr.register_pending("other-call", "other-secret")
    ended = []

    class Call:
        ended = False
        status = "completed"
        duration_s = 1
        turns = 2
        from_number = "from"
        to_number = "to"

        async def start(self):
            return True

        async def end(self, **kwargs):
            self.ended = True
            ended.append(1)

        async def on_socket_closed(self, *, crashed=False):
            # The route settles a call whose socket went away through this hook.
            await self.end()

    monkeypatch.setattr(telephony_routes, "_build_call", lambda **kwargs: Call())
    with TestClient(app) as client:
        with client.websocket_connect("/api/telephony/media") as ws:
            ws.send_json(start("valid-call", "valid-secret"))
            ws.send_json(start("other-call", "other-secret") if second_start else {"event": "stop"})
            assert ws.receive()["type"] == "websocket.close"
    assert ended == [1]
    assert mgr.active_calls == 0
    assert mgr.peek_pending("other-call") is not None
    assert [record["call_sid"] for record in mgr.recent_calls()] == ["valid-call"]


class _InstantLoop(asyncio.SelectorEventLoop):
    """Advances its clock instead of waiting, so ten seconds cost nothing."""

    def __init__(self) -> None:
        super().__init__()
        self._now = 0.0
        select = self._selector.select

        def instant(timeout=None):
            self._now += timeout or 0.0
            return select(0)

        self._selector.select = instant

    def time(self) -> float:
        return self._now


def _close_time(gaps, frame, *, announced=True) -> tuple[float | None, int | None]:
    """Send ``frame`` after each gap; return when and how the server closed."""
    app = make_app()
    if announced:
        app.state.telephony_manager.register_pending("a-call", "its-secret")
    loop = _InstantLoop()
    pending = iter(gaps)
    closed: list[tuple[float, int]] = []
    connected = False

    async def receive():
        nonlocal connected
        if not connected:
            connected = True
            return {"type": "websocket.connect"}
        gap = next(pending, None)
        if gap is None:
            await asyncio.sleep(60)
            return {"type": "websocket.disconnect", "code": 1000}
        await asyncio.sleep(gap)
        return {"type": "websocket.receive", "text": json.dumps(frame)}

    async def send(message):
        if message["type"] == "websocket.close" and not closed:
            closed.append((loop.time(), message["code"]))

    scope = {
        "type": "websocket", "path": "/api/telephony/media", "raw_path": b"/api/telephony/media",
        "root_path": "", "scheme": "ws", "query_string": b"", "headers": [], "subprotocols": [],
        "client": ("198.51.100.7", 5000), "server": ("testserver", 80),
    }
    try:
        loop.run_until_complete(app(scope, receive, send))
    finally:
        loop.close()
    return closed[0] if closed else (None, None)


@pytest.mark.parametrize("frame", [{"event": "connected"}, {"event": "media"}, {}])
@pytest.mark.parametrize("gaps", [[], [9.0], [4.0] * 10])
def test_a_socket_without_a_valid_start_ends_after_ten_seconds(frame, gaps):
    closed_at, code = _close_time(gaps, frame)
    assert code == 1008
    assert closed_at == pytest.approx(10.0, abs=0.5)


def test_a_socket_nobody_announced_a_call_for_is_not_kept_open():
    closed_at, code = _close_time([4.0] * 10, {"event": "connected"}, announced=False)
    assert code == 1008
    assert closed_at == pytest.approx(0.0, abs=0.5)
