"""B2 slice 2 — the /ws/audio route receive loop (fake WS, no real server).

Drives ``browser_voice_ws()`` directly with a fake WebSocket + an injected
session builder: binary frames dispatch to handle_audio_frame, JSON control
frames to handle_control, the AP-20 RuntimeError-break is terminal, and end()
runs in the finally. A realtime session that cannot start or fails ends the
call with its reason; nothing continues on another engine. The real socket +
AudioWorklet are browser-only (slice 3).
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect

import dodaios.browser_voice.route as route_mod
import dodaios.realtime.offer_broker as offer_broker_mod
from dodaios.browser_voice.route import browser_voice_ws, realtime_transport_ws
from dodaios.core.bus import EventBus
from dodaios.realtime.offer_broker import RealtimeTransportOfferBroker
from dodaios.ui.web.missions_auth import register_token, revoke_token

_VALID_TOKEN = "registered-session-token"  # noqa: S105 -- synthetic test token
_INVALID_TOKEN = "invalid-token"  # noqa: S105 -- synthetic test token
_BROKER_TOKEN = "desktop-broker-capability"  # noqa: S105 -- synthetic test token


@pytest.fixture(autouse=True)
def _session_from_state(monkeypatch):
    """Build the call's session from ``state.test_session_factory`` (see ``_state``)."""

    def build(*, state, **kwargs):
        return state.test_session_factory(**kwargs)

    monkeypatch.setattr(route_mod, "_build_browser_session", build)


@pytest.fixture(autouse=True)
def _registered_browser_token():
    register_token(_VALID_TOKEN)
    try:
        yield
    finally:
        revoke_token(_VALID_TOKEN)


class _RecSession:
    def __init__(self) -> None:
        self.audio: list[bytes] = []
        self.controls: list[dict] = []
        self.ended = False

    async def handle_audio_frame(self, data: bytes) -> None:
        self.audio.append(bytes(data))

    async def handle_control(self, msg: dict) -> None:
        self.controls.append(msg)

    async def end(self, reason: str = "") -> None:
        self.ended = True


class _FakeWS:
    def __init__(
        self,
        incoming,
        *,
        state,
        client_host: str = "127.0.0.1",
        token: str = _VALID_TOKEN,
    ) -> None:
        self._incoming = list(incoming)
        self.scope = {
            "app": SimpleNamespace(state=state),
            "client": (client_host, 50_000),
            "headers": (
                [(b"cookie", f"jarvis_session={token}".encode("ascii"))]
                if token
                else []
            ),
        }
        self.query_params = {}
        self.accepted = False
        self.sent_bytes: list[bytes] = []
        self.sent_json: list[dict] = []
        self.closed = None

    async def accept(self) -> None:
        self.accepted = True

    async def receive(self) -> dict:
        if self._incoming:
            return self._incoming.pop(0)
        raise WebSocketDisconnect()

    async def send_bytes(self, b) -> None:
        self.sent_bytes.append(bytes(b))

    async def send_json(self, m) -> None:
        self.sent_json.append(m)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = (code, reason)


class _QueueWS(_FakeWS):
    """Fake socket that can stay connected while the provider answers."""

    def __init__(self, incoming, *, state, **kwargs) -> None:
        super().__init__([], state=state, **kwargs)
        self._queue: asyncio.Queue[dict] = asyncio.Queue()
        for message in incoming:
            self._queue.put_nowait(message)

    async def receive(self) -> dict:
        return await self._queue.get()

    def feed(self, message: dict) -> None:
        self._queue.put_nowait(message)


async def _wait_for_json(
    ws: _FakeWS, message_type: str, *, offer_id: str | None = None
) -> dict:
    async def _wait() -> dict:
        while True:
            for message in ws.sent_json:
                if message.get("type") == message_type and (
                    offer_id is None or message.get("offer_id") == offer_id
                ):
                    return message
            await asyncio.sleep(0)

    return await asyncio.wait_for(_wait(), timeout=1.0)


def _state(session, cfg=None):
    return SimpleNamespace(
        config=cfg if cfg is not None else SimpleNamespace(),
        bus=None,
        test_session_factory=lambda **kw: session,
        realtime_transport_broker_token=_BROKER_TOKEN,
    )


def _broker_auth_message() -> dict[str, str]:
    return {
        "type": "websocket.receive",
        "text": (
            '{"type":"authenticate","desktop_capability":'
            f'"{_BROKER_TOKEN}"}}'
        ),
    }


def test_audio_queue_drops_oldest_without_blocking() -> None:
    queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=2)

    assert route_mod._enqueue_audio_frame(queue, b"one") is False
    assert route_mod._enqueue_audio_frame(queue, b"two") is False
    assert route_mod._enqueue_audio_frame(queue, b"three") is True
    assert queue.get_nowait() == b"two"
    assert queue.get_nowait() == b"three"


async def test_route_dispatches_binary_and_control_then_ends():
    rec = _RecSession()
    ws = _FakeWS(
        [
            {"type": "websocket.receive", "bytes": b"\x01\x00\x02\x00"},
            {"type": "websocket.receive", "text": '{"type":"barge_in"}'},
            {"type": "websocket.disconnect", "code": 1000},
        ],
        state=_state(rec),
    )
    await browser_voice_ws(ws)
    assert ws.accepted
    assert rec.audio == [b"\x01\x00\x02\x00"]
    assert rec.controls == [{"type": "barge_in"}]
    assert rec.ended  # end() ran in the finally


@pytest.mark.parametrize("client_host", ["127.0.0.1", "::1"])
async def test_loopback_route_rejects_missing_token(client_host: str) -> None:
    rec = _RecSession()
    ws = _FakeWS(
        [],
        state=_state(rec),
        client_host=client_host,
        token="",
    )

    await browser_voice_ws(ws)

    assert ws.closed == (4401, "unauthorized")
    assert rec.ended is False


@pytest.mark.parametrize("token", ["", "invalid-token"])
async def test_external_route_rejects_missing_or_invalid_token_before_session_build(
    token: str,
) -> None:
    rec = _RecSession()
    built = False
    state = _state(rec)

    def _factory(**_kwargs):
        nonlocal built
        built = True
        return rec

    state.test_session_factory = _factory
    ws = _FakeWS([], state=state, client_host="203.0.113.8", token=token)

    await browser_voice_ws(ws)

    assert ws.accepted is True
    assert ws.closed == (4401, "unauthorized")
    assert built is False
    assert rec.ended is False


async def test_external_route_accepts_registered_token() -> None:
    rec = _RecSession()
    ws = _FakeWS(
        [{"type": "websocket.disconnect", "code": 1000}],
        state=_state(rec),
        client_host="203.0.113.8",
        token=_VALID_TOKEN,
    )

    await browser_voice_ws(ws)

    assert ws.accepted is True
    assert ws.closed is None
    assert rec.ended is True


async def test_loopback_route_rejects_supplied_invalid_token() -> None:
    rec = _RecSession()
    ws = _FakeWS([], state=_state(rec), token=_INVALID_TOKEN)

    await browser_voice_ws(ws)

    assert ws.closed == (4401, "unauthorized")
    assert rec.ended is False


async def test_realtime_transport_rejects_missing_token_before_offer_registration(
    monkeypatch,
) -> None:
    broker = RealtimeTransportOfferBroker()
    monkeypatch.setattr(
        offer_broker_mod,
        "get_realtime_transport_offer_broker",
        lambda: broker,
    )
    cfg = SimpleNamespace(voice=SimpleNamespace(mode="realtime"))
    ws = _FakeWS([], state=_state(_RecSession(), cfg=cfg), token="")

    await realtime_transport_ws(ws)

    assert ws.closed == (4401, "unauthorized")
    assert await broker.pending_count() == 0


async def test_realtime_transport_rejects_invalid_desktop_capability(
    monkeypatch,
) -> None:
    broker = RealtimeTransportOfferBroker()
    monkeypatch.setattr(
        offer_broker_mod,
        "get_realtime_transport_offer_broker",
        lambda: broker,
    )
    cfg = SimpleNamespace(voice=SimpleNamespace(mode="realtime"))
    ws = _FakeWS(
        [
            {
                "type": "websocket.receive",
                "text": (
                    '{"type":"authenticate",'
                    '"desktop_capability":"wrong-capability"}'
                ),
            }
        ],
        state=_state(_RecSession(), cfg=cfg),
    )

    await realtime_transport_ws(ws)

    assert ws.closed == (4401, "invalid desktop capability")
    assert await broker.pending_count() == 0


async def test_realtime_transport_reports_missing_desktop_webrtc(
    monkeypatch,
) -> None:
    broker = RealtimeTransportOfferBroker()
    monkeypatch.setattr(
        offer_broker_mod,
        "get_realtime_transport_offer_broker",
        lambda: broker,
    )
    cfg = SimpleNamespace(voice=SimpleNamespace(mode="realtime"))
    state = _state(_RecSession(), cfg=cfg)
    ws = _FakeWS(
        [
            _broker_auth_message(),
            {
                "type": "websocket.receive",
                "text": (
                    '{"type":"unavailable",'
                    '"reason":"webrtc_offer_unavailable"}'
                ),
            },
        ],
        state=state,
    )

    await realtime_transport_ws(ws)

    assert ws.closed == (1011, "WebRTC offer unavailable")
    assert await broker.pending_count() == 0
    assert "cannot create the WebRTC offer" in state.realtime_transport_broker_error


async def test_realtime_transport_rejects_remote_offer_hijack_even_with_valid_token(
    monkeypatch,
) -> None:
    broker = RealtimeTransportOfferBroker()
    monkeypatch.setattr(
        offer_broker_mod,
        "get_realtime_transport_offer_broker",
        lambda: broker,
    )
    cfg = SimpleNamespace(voice=SimpleNamespace(mode="realtime"))
    ws = _FakeWS(
        [
            {
                "type": "websocket.receive",
                "text": (
                    '{"type":"offer","offer_id":"remote-hijack",'
                    '"webrtc_offer_sdp":"v=0\\r\\no=remote"}'
                ),
            }
        ],
        state=_state(_RecSession(), cfg=cfg),
        client_host="203.0.113.8",
        token=_VALID_TOKEN,
    )
    # Neither forwarded headers nor Origin can override the actual ASGI peer.
    ws.scope["headers"].extend(
        [
            (b"x-forwarded-for", b"127.0.0.1"),
            (b"origin", b"http://127.0.0.1"),
        ]
    )

    await realtime_transport_ws(ws)

    assert ws.closed == (4403, "local desktop transport required")
    assert await broker.pending_count() == 0


@pytest.mark.parametrize("client_host", ["127.0.0.1", "::1"])
async def test_realtime_transport_keeps_answer_live_then_releases_fresh_offers(
    monkeypatch,
    client_host: str,
) -> None:
    broker = RealtimeTransportOfferBroker()
    monkeypatch.setattr(
        offer_broker_mod,
        "get_realtime_transport_offer_broker",
        lambda: broker,
    )
    cfg = SimpleNamespace(voice=SimpleNamespace(mode="realtime"))
    ws = _QueueWS(
        [
            _broker_auth_message(),
            {
                "type": "websocket.receive",
                "text": (
                    '{"type":"offer","offer_id":"offer-1",'
                    '"webrtc_offer_sdp":"v=0\\r\\no=first"}'
                ),
            }
        ],
        state=_state(_RecSession(), cfg=cfg),
        client_host=client_host,
    )
    route_task = asyncio.create_task(realtime_transport_ws(ws))

    first_lease = await broker.acquire(timeout_s=1.0)
    assert first_lease is not None
    assert await first_lease.answer("v=0\r\no=first-answer") is True
    assert await _wait_for_json(ws, "answer", offer_id="offer-1") == {
        "type": "answer",
        "offer_id": "offer-1",
        "webrtc_answer_sdp": "v=0\r\no=first-answer",
    }
    await first_lease.release()
    await _wait_for_json(ws, "release", offer_id="offer-1")

    ws.feed(
        {
            "type": "websocket.receive",
            "text": (
                '{"type":"offer","offer_id":"offer-2",'
                '"webrtc_offer_sdp":"v=0\\r\\no=second"}'
            ),
        }
    )
    second_lease = await broker.acquire(timeout_s=1.0)
    assert second_lease is not None
    assert second_lease.offer_sdp == "v=0\r\no=second"
    assert await second_lease.answer("v=0\r\no=second-answer") is True
    await second_lease.release()
    await _wait_for_json(ws, "release", offer_id="offer-2")

    ws.feed({"type": "websocket.disconnect", "code": 1000})
    await asyncio.wait_for(route_task, timeout=1.0)

    assert ws.accepted is True
    assert await broker.pending_count() == 0


async def test_realtime_transport_disconnect_after_answer_cancels_live_lease(
    monkeypatch,
) -> None:
    broker = RealtimeTransportOfferBroker()
    monkeypatch.setattr(
        offer_broker_mod,
        "get_realtime_transport_offer_broker",
        lambda: broker,
    )
    cfg = SimpleNamespace(voice=SimpleNamespace(mode="realtime"))
    ws = _QueueWS(
        [
            _broker_auth_message(),
            {
                "type": "websocket.receive",
                "text": (
                    '{"type":"offer","offer_id":"offer-1",'
                    '"webrtc_offer_sdp":"v=0\\r\\no=first"}'
                ),
            }
        ],
        state=_state(_RecSession(), cfg=cfg),
    )
    route_task = asyncio.create_task(realtime_transport_ws(ws))
    lease = await broker.acquire(timeout_s=1.0)
    assert lease is not None
    assert await lease.answer("v=0\r\no=answer") is True
    await _wait_for_json(ws, "answer", offer_id="offer-1")

    ws.feed({"type": "websocket.disconnect", "code": 1000})
    await asyncio.wait_for(route_task, timeout=1.0)

    assert await lease.answer("v=0\r\no=late") is False
    assert await broker.pending_count() == 0


async def test_route_drops_stale_frames_when_provider_is_backpressured(
    monkeypatch,
) -> None:
    monkeypatch.setattr(route_mod, "_AUDIO_QUEUE_MAX_FRAMES", 2)
    release = asyncio.Event()

    class _SlowSession(_RecSession):
        async def handle_audio_frame(self, data: bytes) -> None:
            self.audio.append(bytes(data))
            if len(self.audio) == 1:
                await release.wait()

    session = _SlowSession()

    class _ReleaseOnDisconnect(_FakeWS):
        async def receive(self) -> dict:
            if self._incoming:
                return self._incoming.pop(0)
            release.set()
            raise WebSocketDisconnect()

    ws = _ReleaseOnDisconnect(
        [
            {"type": "websocket.receive", "bytes": bytes([index])}
            for index in range(10)
        ],
        state=_state(session),
    )

    await browser_voice_ws(ws)

    assert len(session.audio) <= 3
    assert session.audio[-1] == bytes([9])
    assert session.ended


@pytest.mark.parametrize(("preference", "with_bus", "mirror"), [
    (True, True, False), (False, True, True), ("true", True, True), (True, False, True),
])
async def test_only_event_consumers_can_decline_the_final_caption(preference, with_bus, mirror):
    class ReadySession(_RecSession):
        async def handle_control(self, msg):
            await super().handle_control(msg)
            await self.send_json({"type": "audio_transport", "output_transport": "timed_pcm",
                                  "webrtc_answer_sdp": "answer"})
            await self.send_json({"type": "audio_ready", "output_transport": "timed_pcm",
                                  "reuse_webrtc": True})
            await self.send_json({"type": "transcript", "event_id": "id", "role": "user",
                                  "is_final": True, "text": "Final."})
            await self.send_json({"type": "audio_clear", "epoch": 1})

    session = ReadySession()

    def factory(**kwargs):
        session.send_json = kwargs["send_json"]
        return session

    state = _state(session)
    state.bus = EventBus() if with_bus else None
    state.test_session_factory = factory
    start = {"type": "audio_start", "transcript_via_events": preference}
    ws = _FakeWS([{"type": "websocket.receive", "text": json.dumps(start)}], state=state)
    await browser_voice_ws(ws)
    assert session.ended and session.controls == [{"type": "audio_start"}]
    assert [f["type"] for f in ws.sent_json] == [
        "output_state", "audio_transport", "audio_ready",
        *(["transcript"] if mirror else []), "audio_clear",
    ]


async def test_route_serves_a_config_without_any_voice_table():
    # Issue #399: a host without a microphone (a VPS) holds every call in the
    # browser; no setting can switch the socket off.
    from dodaios.core.config import JarvisConfig

    class _ReadySession(_RecSession):
        def __init__(self) -> None:
            super().__init__()
            self.send_json = None

        async def handle_control(self, msg: dict) -> None:
            await super().handle_control(msg)
            if msg.get("type") == "audio_start" and self.send_json is not None:
                await self.send_json({"type": "audio_ready"})

    session = _ReadySession()

    def _factory(**kwargs):
        session.send_json = kwargs["send_json"]
        return session

    state = _state(session, cfg=JarvisConfig())
    state.test_session_factory = _factory
    ws = _FakeWS(
        [
            {"type": "websocket.receive", "text": '{"type":"audio_start","sample_rate":48000}'},
            {"type": "websocket.disconnect", "code": 1000},
        ],
        state=state,
    )

    await browser_voice_ws(ws)

    assert ws.closed is None
    assert [message["type"] for message in ws.sent_json] == ["output_state", "audio_ready"]
    assert session.ended is True


async def test_route_closes_with_the_reason_when_no_realtime_session_can_start():
    state = _state(None)
    ws = _FakeWS([], state=state)
    await browser_voice_ws(ws)
    assert ws.closed == (1011, "realtime access unavailable")
    # The reason reaches the person as the browser's error line, so it names
    # what to fix instead of an internal term.
    errors = [m["error"] for m in ws.sent_json if m.get("type") == "provider_error"]
    assert errors == [route_mod._SELECTED_VOICE_NOT_READY_DETAIL]
    assert "API Keys > Live calls" in errors[0]


async def test_route_breaks_on_runtimeerror():
    # AP-20: an unclean disconnect raises RuntimeError (not WebSocketDisconnect)
    # -> terminal break, end() still runs.
    rec = _RecSession()

    class _RaisingWS(_FakeWS):
        async def receive(self) -> dict:
            raise RuntimeError("WebSocket is not connected")

    ws = _RaisingWS([], state=_state(rec))
    await browser_voice_ws(ws)
    assert rec.ended


async def test_realtime_handshake_failure_ends_the_call_with_its_reason(monkeypatch):
    class _FailedRealtime(_RecSession):
        is_realtime = True

        async def handle_control(self, msg: dict) -> None:
            raise RuntimeError("simulated duplex handshake failure")

    failed = _FailedRealtime()
    ws = _FakeWS(
        [
            {
                "type": "websocket.receive",
                "text": '{"type":"audio_start","sample_rate":48000}',
            },
            {"type": "websocket.receive", "bytes": b"\x01\x00\x02\x00"},
            {"type": "websocket.disconnect", "code": 1000},
        ],
        state=_state(failed),
    )

    await browser_voice_ws(ws)

    assert failed.ended
    assert failed.audio == []  # the loop ended at the failed start
    assert ws.closed == (1011, "realtime voice failed")
    errors = [m["error"] for m in ws.sent_json if m.get("type") == "provider_error"]
    assert errors == [route_mod._VOICE_FAILED_DETAIL]
    assert not any(m.get("type") == "mode_fallback" for m in ws.sent_json)


async def test_dead_realtime_stream_ends_the_call_on_the_next_audio_frame():
    class _DeadRealtime(_RecSession):
        is_realtime = True
        failed = True
        failure_detail = "provider stream ended"

    dead = _DeadRealtime()
    ws = _FakeWS(
        [
            {
                "type": "websocket.receive",
                "text": '{"type":"audio_start","sample_rate":48000}',
            },
            {"type": "websocket.receive", "bytes": b"\x01\x00\x02\x00"},
            {"type": "websocket.disconnect", "code": 1000},
        ],
        state=_state(dead),
    )

    await browser_voice_ws(ws)

    assert dead.ended
    assert dead.audio == []
    assert ws.closed == (1011, "realtime voice failed")
    errors = [m["error"] for m in ws.sent_json if m.get("type") == "provider_error"]
    assert errors == [route_mod._VOICE_FAILED_DETAIL]


async def test_a_failure_is_reported_once_however_many_frames_hit_it():
    class _DeadRealtime(_RecSession):
        is_realtime = True
        failed = True
        failure_detail = "provider stream ended"

    dead = _DeadRealtime()
    ws = _FakeWS(
        [{"type": "websocket.receive", "bytes": bytes([index, 0])} for index in range(5)]
        + [{"type": "websocket.disconnect", "code": 1000}],
        state=_state(dead),
    )

    await browser_voice_ws(ws)

    assert [m for m in ws.sent_json if m.get("type") == "provider_error"] == [
        {"type": "provider_error", "error": route_mod._VOICE_FAILED_DETAIL}
    ]


class _StrictWS(_FakeWS):
    """Refuses writes after close, as the ASGI server does."""

    async def send_json(self, m) -> None:
        if self.closed is not None:
            raise RuntimeError("Unexpected ASGI message 'websocket.send'")
        self.sent_json.append(m)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed is not None:
            raise RuntimeError("Unexpected ASGI message 'websocket.close'")
        self.closed = (code, reason)


class _ClosingSession(_RecSession):
    """Tells the page the call is over while ending, like the live sessions."""

    def __init__(self, send_json) -> None:
        super().__init__()
        self._send_json = send_json

    async def end(self, reason: str = "") -> None:
        await super().end(reason=reason)
        await self._send_json({"type": "audio_closed"})


def _closing_state(**attributes):
    built: list[_ClosingSession] = []

    def factory(**kw):
        session = _ClosingSession(kw["send_json"])
        for name, value in attributes.items():
            setattr(session, name, value)
        built.append(session)
        return session

    state = _state(None)
    state.test_session_factory = factory
    return state, built


async def test_failure_reason_is_sent_before_the_page_is_told_the_call_closed() -> None:
    state, _built = _closing_state(is_realtime=True, failed=True, failure_detail="stream ended")
    ws = _StrictWS(
        [
            {"type": "websocket.receive", "bytes": b"\x01\x00"},
            {"type": "websocket.disconnect", "code": 1000},
        ],
        state=state,
    )
    await browser_voice_ws(ws)
    kinds = [m["type"] for m in ws.sent_json]
    assert kinds.index("provider_error") < kinds.index("audio_closed")
    assert ws.closed == (1011, "realtime voice failed")


async def test_ending_on_a_closed_socket_does_not_raise() -> None:
    state, built = _closing_state()
    ws = _StrictWS([{"type": "websocket.disconnect", "code": 1000}], state=state)
    ws.closed = (1006, "peer gone")
    await browser_voice_ws(ws)
    assert built[0].ended


async def test_stopped_sender_does_not_hold_the_teardown(monkeypatch, caplog) -> None:
    monkeypatch.setattr(route_mod, "_AUDIO_DRAIN_TIMEOUT_S", 30.0)
    monkeypatch.setattr(route_mod, "_TRANSPORT_SEND_TIMEOUT_S", 0.05)

    class _StuckSession(_RecSession):
        async def handle_audio_frame(self, data: bytes) -> None:
            await asyncio.sleep(30)

    session = _StuckSession()
    ws = _FakeWS(
        [{"type": "websocket.receive", "bytes": bytes([i, 0])} for i in range(4)]
        + [{"type": "websocket.disconnect", "code": 1000}],
        state=_state(session),
    )
    with caplog.at_level("WARNING", logger="dodaios.browser_voice.route"):
        await asyncio.wait_for(browser_voice_ws(ws), timeout=5)
    assert session.ended
    assert "TimeoutError" in caplog.text
    assert "audio sender stopped" in caplog.text


async def test_stalled_write_is_not_mistaken_for_a_closed_socket(monkeypatch) -> None:
    monkeypatch.setattr(route_mod, "_TRANSPORT_SEND_TIMEOUT_S", 0.01)

    class _StalledWS:
        async def send_bytes(self, _data: bytes) -> None:
            await asyncio.sleep(30)

    with pytest.raises(TimeoutError):
        await route_mod._SafeWebSocket(_StalledWS()).send_binary(b"x")
