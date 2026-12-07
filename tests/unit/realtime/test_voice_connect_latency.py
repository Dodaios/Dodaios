"""Tests covering voice-call startup latency optimizations across all providers."""

from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_list_events_for_voice_history_truncates_tool_results_and_filters_kinds(tmp_path):
    from dodaios.agent_chat.store import AgentChatStore

    store = AgentChatStore(tmp_path / "chat.sqlite3")
    try:
        created = store.create_session(
            title="Voice Perf",
            provider="openai",
            model="gpt-5",
            effort="medium",
            cwd=str(tmp_path),
        )
        sid = created["session_id"] if isinstance(created, dict) else created.session_id
        # Interleave non-dialogue noise events with real turns and a 40 KB tool output.
        for idx in range(5):
            store.append_event(sid, {"kind": "user_message", "payload": {"text": f"hello {idx}"}})
            store.append_event(sid, {"kind": "thinking", "payload": {"text": "internal thought"}})
            store.append_event(sid, {"kind": "tool_progress", "payload": {"status": "running"}})
            store.append_event(
                sid,
                {
                    "kind": "tool_result",
                    "payload": {
                        "call_id": f"c{idx}",
                        "name": "shell",
                        "output": "x" * 40_000,
                        "is_error": False,
                    },
                },
            )
            store.append_event(sid, {"kind": "assistant_text", "payload": {"text": f"reply {idx}"}})

        events = store.list_events_for_voice_history(sid, tail=15, tool_result_chars=256)
        # All 15 dialogue events (5 turns * 3 dialogue kinds) survive despite 10 noise events.
        assert len(events) == 15
        kinds = {e["kind"] for e in events}
        assert "thinking" not in kinds
        assert "tool_progress" not in kinds
        tool_results = [e for e in events if e["kind"] == "tool_result"]
        assert len(tool_results) == 5
        for tr in tool_results:
            assert len(tr["payload"]["output"]) <= 256

        # Respects after_seq cutoff.
        cutoff = events[-3]["seq"]
        newer = store.list_events_for_voice_history(sid, after_seq=cutoff, tail=15)
        assert [e["seq"] for e in newer] == [e["seq"] for e in events if e["seq"] > cutoff]
    finally:
        store.close()


def test_factory_build_realtime_session_skips_fallback_probe_for_live_primary(monkeypatch):
    from dodaios.realtime import factory

    probed_limits: list[int | None] = []

    class FakeLiveProvider:
        name = "grok-realtime"
        native_tool_orchestration = True
        continuous_conversation = False
        client_managed_delegation = False

    def fake_candidates(cfg, *, defer_external_login_probe=False, limit=None):
        del cfg, defer_external_login_probe
        probed_limits.append(limit)
        return [FakeLiveProvider()]

    monkeypatch.setattr(factory, "_provider_candidates", fake_candidates)
    cfg = SimpleNamespace(
        brain=SimpleNamespace(
            realtime=SimpleNamespace(provider="grok-realtime"),
            reply_language="en",
        ),
        live=SimpleNamespace(configured=False),
    )

    async def noop(*_a, **_kw):
        return None

    session = factory.build_realtime_session(
        cfg=cfg,
        bus=None,
        session_id="s-1",
        send_binary=noop,
        send_json=noop,
        surface="desktop",
    )
    assert session is not None
    # Only the limit=1 probe ran; fallback providers were never loaded/probed.
    assert probed_limits == [1]


def test_handshake_budget_skips_identified_candidates_when_no_property_budget(monkeypatch):
    from dodaios.realtime import factory

    class StaticBudgetProvider:
        name = "grok-realtime"
        supports_realtime = True
        handshake_budget_s = 12.0

    def forbidden(*_a, **_kw):
        raise AssertionError(
            "Should not probe keyring/login when no provider declares property budget"
        )

    monkeypatch.setattr(factory, "_configured_provider_ids", lambda _cfg: ["grok-realtime"])
    monkeypatch.setattr(factory, "_explicit_provider_ids", lambda _cfg: ["grok-realtime"])
    monkeypatch.setattr(factory, "load", lambda _grp, _pid, **_kw: StaticBudgetProvider)
    monkeypatch.setattr(factory, "_identified_provider_candidates", forbidden)
    cfg = SimpleNamespace(brain=SimpleNamespace(realtime=SimpleNamespace(provider="grok-realtime")))
    assert factory.realtime_handshake_budget_s(cfg) >= 12.0


def test_live_ledger_caches_schema_and_reinitializes_after_recreate(tmp_path, monkeypatch):
    from dodaios.live import state as state_mod

    db_path = tmp_path / "live.sqlite3"
    ddl_runs = 0
    real_connect = sqlite3.connect

    class CountingConn(sqlite3.Connection):
        def executescript(self, sql):
            nonlocal ddl_runs
            ddl_runs += 1
            return super().executescript(sql)

    monkeypatch.setattr(
        state_mod.sqlite3,
        "connect",
        lambda *a, **kw: real_connect(*a, factory=CountingConn, **kw),
    )

    first = state_mod.LiveLedger(db_path)
    mode = first._db.execute("PRAGMA journal_mode").fetchone()[0].lower()
    first.close()
    assert ddl_runs == 1
    assert mode == "wal"

    # Second open reuses cached schema key and skips DDL.
    second = state_mod.LiveLedger(db_path)
    second.close()
    assert ddl_runs == 1

    # Removing and recreating the file invalidates the inode key and runs DDL again.
    db_path.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = tmp_path / f"live.sqlite3{suffix}"
        if sidecar.exists():
            sidecar.unlink()
    third = state_mod.LiveLedger(db_path)
    third.close()
    assert ddl_runs == 2


@pytest.mark.asyncio
async def test_prestage_claim_and_discard_preserve_oneshot_seed(tmp_path, monkeypatch):
    from dodaios.live import prestage

    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "dodaios.live.identity.identity_parts",
        lambda _cfg: ("with-mem", "without-mem", "mem-only"),
    )
    monkeypatch.setattr("dodaios.core.brief_wishes.wishes_rule", lambda: "be brief")

    # 1. One-shot seed must NOT be popped by speculative prestage, and claim succeeds
    #    even when called immediately before _prepare_sync finishes.
    brain_with_oneshot = SimpleNamespace(_voice_history_seed=[{"role": "user", "content": "hi"}])
    cfg = SimpleNamespace(brain=SimpleNamespace(realtime=SimpleNamespace(provider="gemini-live")))
    prestage.start("sess-oneshot", cfg=cfg, brain=brain_with_oneshot)
    staged = await prestage.claim("sess-oneshot", expected_ledger_path=tmp_path / "live.sqlite3")
    assert staged is not None
    try:
        assert staged.ledger is not None
        assert staged.identity_with_memory == "with-mem"
        assert staged.identity_without_memory == "without-mem"
        assert staged.memory == "mem-only"
        assert staged.wishes == "be brief"
        assert staged.initial_seed is None
        assert "_voice_history_seed" in brain_with_oneshot.__dict__
    finally:
        staged.close_unused()

    # 2. Discard cancels and closes unclaimed context cleanly.
    prestage.start("sess-discard", cfg=cfg, brain=SimpleNamespace())
    prestage.discard("sess-discard")
    await asyncio.sleep(0.05)
    assert await prestage.claim("sess-discard") is None


@pytest.mark.asyncio
async def test_native_live_sends_audio_ready_before_slow_ready_bus_subscriber(
    tmp_path, monkeypatch
):
    from dodaios.core.bus import EventBus
    from dodaios.core.events import RealtimeSessionReady
    from dodaios.live import native as native_mod
    from dodaios.live import runtime as live_runtime
    from tests.fakes.fake_native_voice import FakeToolGateway

    monkeypatch.setattr(live_runtime, "_active", {})
    monkeypatch.setattr(live_runtime, "_opening", set())
    bus = EventBus()
    order: list[str] = []
    audio_ready_seen = asyncio.Event()
    bus_entered = asyncio.Event()
    release_bus = asyncio.Event()

    async def slow_subscriber(_event):
        order.append("bus_enter")
        bus_entered.set()
        await release_bus.wait()
        order.append("bus_done")

    bus.subscribe(RealtimeSessionReady, slow_subscriber)

    class FakeConn:
        session_id = "native-1"

        async def close(self):
            return None

    class FakeProvider:
        name = "grok-realtime"
        model = "grok-voice"
        input_sample_rate = 24_000
        output_sample_rate = 24_000

        async def open_session(self, _cfg):
            order.append("provider_open")
            return FakeConn()

    async def send_json(msg):
        if msg.get("type") == "audio_ready":
            order.append("audio_ready")
            audio_ready_seen.set()

    async def send_binary(_data):
        return None

    monkeypatch.setattr(native_mod, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(native_mod, "_identity", lambda _cfg, **_kw: "id")
    monkeypatch.setattr(native_mod, "_memory", lambda: "")
    monkeypatch.setattr(native_mod, "wishes_rule", lambda: "")
    monkeypatch.setattr(native_mod, "get_supervisor_tool_gateway", lambda: FakeToolGateway())
    monkeypatch.setattr(native_mod.NativeLiveVoiceSession, "_take_initial_context", lambda self: [])
    monkeypatch.setattr(native_mod.NativeLiveVoiceSession, "_pump", lambda self: asyncio.sleep(0))
    monkeypatch.setattr(
        native_mod.NativeLiveVoiceSession,
        "_refuse_unless_duplex_ready",
        lambda self: asyncio.sleep(0),
    )

    cfg = SimpleNamespace(
        brain=SimpleNamespace(
            reply_language="en",
            realtime=SimpleNamespace(provider="grok-realtime"),
            providers={},
        ),
        ui=SimpleNamespace(sound_effects=False),
    )
    session = native_mod.NativeLiveVoiceSession(
        session_id="native-order",
        send_binary=send_binary,
        send_json=send_json,
        providers=[FakeProvider()],
        config=cfg,
        bus=bus,
    )
    start_task = asyncio.create_task(
        session._start({"type": "audio_start", "sample_rate": 48000})
    )
    try:
        # audio_ready must reach the browser even while the RealtimeSessionReady subscriber blocks.
        await asyncio.wait_for(audio_ready_seen.wait(), timeout=2.0)
        await asyncio.wait_for(bus_entered.wait(), timeout=2.0)
        assert order[:3] == ["provider_open", "audio_ready", "bus_enter"]
        release_bus.set()
        await asyncio.wait_for(start_task, timeout=2.0)
    finally:
        release_bus.set()
        if not start_task.done():
            start_task.cancel()
        await asyncio.gather(start_task, return_exceptions=True)
        await session.end()


@pytest.mark.asyncio
async def test_live_transport_http_tls_cache_tcp_preconnect_and_http_pool(monkeypatch):
    from dodaios.core import tcp_prestage as tcp
    from dodaios.plugins.realtime import _live_transport as lt

    # 1. HTTP TLS context caching.
    monkeypatch.setattr(lt, "_http_tls_entry", None)
    ctx1 = lt._http_tls_context()
    ctx2 = lt._http_tls_context()
    assert ctx1 is ctx2

    # 2. Local loopback TCP preconnect transfers ownership cleanly and skips under proxy env.
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    try:
        for var in tcp._PROXY_ENV_VARS:
            monkeypatch.delenv(var, raising=False)
        async with lt.preparing_tcp_socket(
            "127.0.0.1", port, enabled=True, connect_timeout_s=2.0
        ) as pre:
            sock = await pre.take(wait_s=2.0)
            assert sock is not None
            assert sock.fileno() != -1
            # Second take returns None (single ownership).
            assert await pre.take() is None
            sock.close()

        # Untaken socket is automatically closed on context exit.
        async with lt.preparing_tcp_socket(
            "127.0.0.1", port, enabled=True, connect_timeout_s=2.0
        ) as pre:
            assert pre._task is not None
            sock_ref = await pre._task
            assert sock_ref.fileno() != -1
        assert sock_ref.fileno() == -1

        # Proxy env skips direct TCP preconnect.
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
        async with lt.preparing_tcp_socket(
            "127.0.0.1", port, enabled=True, connect_timeout_s=2.0
        ) as pre:
            assert await pre.take(wait_s=0.1) is None
        monkeypatch.delenv("HTTPS_PROXY", raising=False)

        # Staged TCP socket attach -> claim -> clear lifecycle.
        s1 = tcp.open_tcp_socket_sync("127.0.0.1", port, 2.0)
        tcp.attach_staged_tcp_socket("127.0.0.1", port, s1)
        claimed = lt.claim_staged_tcp_socket("127.0.0.1", port)
        assert claimed is s1
        assert lt.claim_staged_tcp_socket("127.0.0.1", port) is None
        claimed.close()
    finally:
        server.close()

    # 3. Per-loop HTTP pooling reuses the real httpx.AsyncClient.
    async with lt.preparing_http_client(timeout=httpx.Timeout(5.0)) as first_task:
        c1 = await first_task
    async with lt.preparing_http_client(timeout=httpx.Timeout(5.0)) as second_task:
        c2 = await second_task
    assert c1 is c2
    # Clean up pooled client on this test loop.
    loop = asyncio.get_running_loop()
    for _, _, client in list(lt._http_pool.pop(loop, {}).values()):
        await client.aclose()


@pytest.mark.asyncio
async def test_provider_warm_transport_primes_sdk_tls_and_dns_without_opening_session(monkeypatch):
    from dodaios.core import google_genai
    from dodaios.plugins.realtime import _live_transport as lt
    from dodaios.plugins.realtime import gemini_live, openai_realtime

    dns_targets: list[tuple[str, int]] = []
    shared_google_warms = 0
    shared_openai_warms = 0

    def fake_getaddrinfo(host, port, *_a, **_kw):
        dns_targets.append((str(host), int(port)))
        return []

    def fake_google_warm():
        nonlocal shared_google_warms
        shared_google_warms += 1

    async def fake_openai_warm():
        nonlocal shared_openai_warms
        shared_openai_warms += 1

    monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(google_genai, "warm_shared_transport", fake_google_warm)
    monkeypatch.setattr(lt, "warm_transport", fake_openai_warm)

    # Gemini Live warm primes SDK types + TLS + DNS.
    await gemini_live.GeminiLiveProvider.warm_transport()

    # Vertex Live warm primes SDK types + TLS + DNS even when ADC login is not ready (express mode).
    monkeypatch.setattr(
        gemini_live.VertexLiveProvider,
        "external_login_ready",
        staticmethod(lambda _cfg=None: False),
    )
    await gemini_live.VertexLiveProvider.warm_transport()

    # OpenAI Realtime warm primes AsyncOpenAI + TLS + DNS.
    await openai_realtime.OpenAIRealtimeProvider.warm_transport()
    assert dns_targets == [
        ("generativelanguage.googleapis.com", 443),
        ("aiplatform.googleapis.com", 443),
        ("api.openai.com", 443),
    ]
    assert shared_google_warms == 2
    assert shared_openai_warms == 1


@pytest.mark.asyncio
async def test_call_warmer_runs_transports_concurrently_with_slow_barge_detector(monkeypatch):
    import threading

    from dodaios.speech import call_warmup

    loop = asyncio.get_running_loop()
    barge_started = asyncio.Event()
    release_barge = threading.Event()
    transport_ran = asyncio.Event()

    def slow_barge():
        loop.call_soon_threadsafe(barge_started.set)
        release_barge.wait(timeout=5.0)

    async def fast_transport(_cfg):
        transport_ran.set()
        return True

    warmer = call_warmup.CallWarmer()
    monkeypatch.setattr(call_warmup, "_warm_barge_detector", slow_barge)
    monkeypatch.setattr(call_warmup, "_warm_imports", lambda: None)
    monkeypatch.setattr(warmer, "_warm_transports", fast_transport)

    task = asyncio.create_task(warmer.warm(pipeline=None, config=SimpleNamespace()))
    try:
        # Transports must finish while barge_detector is still blocked in its worker thread.
        await asyncio.wait_for(transport_ran.wait(), timeout=1.0)
        await asyncio.wait_for(barge_started.wait(), timeout=1.0)
        assert not task.done()
        release_barge.set()
        result = await asyncio.wait_for(task, timeout=1.0)
        assert result["transports"] is True
        assert result["barge_detector"] is True
    finally:
        release_barge.set()


@pytest.mark.asyncio
async def test_standby_immediate_nudge_skips_after_call_delay(monkeypatch):
    from dodaios.speech import google_call_standby as gcs

    refreshed = asyncio.Event()
    standby = gcs.Standby()
    monkeypatch.setattr(gcs, "FIRST_S", 60.0)
    monkeypatch.setattr(gcs, "AFTER_CALL_S", 60.0)
    monkeypatch.setattr(gcs, "_forget_left_behind", lambda: asyncio.sleep(0))

    async def fake_refresh(_pipe):
        refreshed.set()

    monkeypatch.setattr(standby, "_refresh", fake_refresh)
    standby.keep(SimpleNamespace(_config=SimpleNamespace()))
    await asyncio.sleep(0.02)
    started = time.monotonic()
    standby.nudge(immediate=True)
    await asyncio.wait_for(refreshed.wait(), timeout=1.0)
    assert time.monotonic() - started < 0.5
    await standby.close()


def test_voice_call_route_accepts_inline_chat_binding(monkeypatch):
    from dodaios.ui.web import agent_chat_routes
    from dodaios.ui.web import voice_call_routes as vcr

    bound_calls: list[tuple[str | None, str | None]] = []

    class FakeAgentChat:
        def bind_voice_chat(self, session_id=None, *, voice_session=None, voice_history=None):
            del voice_history
            bound_calls.append((session_id, voice_session))

    class FakePipe:
        def start_voice_session(self):
            return ""

    monkeypatch.setattr(vcr, "_pipeline", lambda: FakePipe())
    monkeypatch.setattr("dodaios.ui.web.surface_security.is_loopback_request", lambda _req: True)
    monkeypatch.setattr("dodaios.core.google_access.subscription_selected", lambda _cfg: False)
    monkeypatch.setattr(agent_chat_routes, "_service", lambda _req: FakeAgentChat())

    app = FastAPI()
    app.include_router(vcr.router)
    client = TestClient(app)

    # Empty body continues to work with zero bind calls.
    res_empty = client.post("/api/voice/call")
    assert res_empty.status_code == 200
    assert res_empty.json() == {"armed": True, "reason": ""}
    assert bound_calls == []

    # Inline binding executes before start_voice_session in one round-trip.
    res_bound = client.post(
        "/api/voice/call",
        content=json.dumps({"bind": True, "session_id": "chat-42", "voice_session_id": "v-7"}),
        headers={"Content-Type": "application/json"},
    )
    assert res_bound.status_code == 200
    assert res_bound.json() == {"armed": True, "reason": ""}
    assert bound_calls == [("chat-42", None)]


def test_live_transcript_preserves_turn_order_on_identical_clock_ticks(monkeypatch):
    from uuid import uuid4

    from dodaios.live.transcript import LiveTranscript

    # Simulate coarse Windows timer resolution where consecutive captions share
    # identical monotonic start_ms and wall-clock timestamp_ns values.
    monkeypatch.setattr("time.time_ns", lambda: 1_700_000_000_000_000_000)
    transcript = LiveTranscript()
    trace_id = uuid4()
    for idx, (user, answer) in enumerate(
        (
            ("I prefer golden notebooks.", "Understood."),
            ("Please always label the top left corner.", "I can do that."),
        )
    ):
        transcript.feed(
            session_id="win-tick",
            trace_id=trace_id,
            event_id=f"u-{idx}",
            role="user",
            text=user,
            start_ms=100,
            end_ms=100,
            snapshot=True,
        )
        transcript.finish("user")
        transcript.feed(
            session_id="win-tick",
            trace_id=trace_id,
            event_id=f"a-{idx}",
            role="assistant",
            text=answer,
            start_ms=100,
            end_ms=100,
            snapshot=False,
        )
        transcript.finish("assistant")

    turns = transcript.recent_turns(finalized_user_only=True)
    assert [(user, answer) for _, user, answer in turns] == [
        ("I prefer golden notebooks.", "Understood."),
        ("Please always label the top left corner.", "I can do that."),
    ]

