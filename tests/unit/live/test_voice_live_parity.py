"""Regression tests for voice/live parity fixes (#8.1 - #8.5)."""

from __future__ import annotations

import asyncio
import base64
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core.live_config import LiveConfig
from dodaios.live import identity as live_identity
from dodaios.live import native, runtime
from dodaios.live.native import NativeLiveVoiceSession
from dodaios.live.session import LiveVoiceSession
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.plugins.realtime.openai_realtime import _OpenAIRealtimeSession
from dodaios.realtime.protocol import RealtimeEvent, RealtimeSessionConfig
from tests.fakes.fake_native_voice import (
    FakeNativeConnection,
    FakeNativeProvider,
    FakeToolGateway,
    gemini_like_provider,
    local_voice_like_provider,
)


def _config(*, reply_language: str = "auto", stt_language: str = "unknown") -> Any:
    return SimpleNamespace(
        brain=SimpleNamespace(reply_language=reply_language, providers={}, realtime=None),
        stt=SimpleNamespace(language=stt_language),
        voice=SimpleNamespace(realtime_tool_declaration_budget_tokens=0),
        live=LiveConfig(configured=True, backend_model="gpt-5-mini"),
    )


async def _settle(session: Any) -> None:
    for _ in range(6):
        await asyncio.sleep(0)
    tasks = list(getattr(session, "_control_tasks", ()))
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def _open_native(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    provider: FakeNativeProvider,
    *,
    config: Any | None = None,
) -> tuple[NativeLiveVoiceSession, FakeNativeConnection]:
    monkeypatch.setattr(runtime, "_active", {})
    monkeypatch.setattr(runtime, "_opening", set())
    monkeypatch.setattr(native, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: FakeToolGateway())

    async def _noop(_frame: Any) -> None:
        return None

    session = NativeLiveVoiceSession(
        session_id="native-parity",
        send_json=_noop,
        send_binary=_noop,
        providers=[provider],
        config=config or _config(),
    )
    await session.handle_control({"type": "audio_start", "sample_rate": 48000})
    assert provider.connection is not None
    return session, provider.connection


# --- #8.1: NativeLiveVoiceSession composer attachments --------------------------------


@pytest.mark.parametrize(
    "make_provider",
    [gemini_like_provider, local_voice_like_provider],
    ids=["gemini-like", "local-voice-like"],
)
@pytest.mark.asyncio
async def test_native_composer_delivers_text_and_image_via_realtime_protocol(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, make_provider: Any,
) -> None:
    provider = make_provider()
    session, conn = await _open_native(monkeypatch, tmp_path, provider)
    try:
        assert session.composer_available is True
        raw_png = b"\x89PNG\r\n\x1a\nfake"
        data_url = "data:image/png;base64," + base64.b64encode(raw_png).decode("ascii")
        content = [
            {"type": "input_text", "text": "[Files] screenshot note"},
            {"type": "input_image", "image_url": data_url},
        ]
        await session.submit_composer(
            request_id="req-1",
            text="What is shown in this screenshot?",
            attachments=[("k1", content, "[Files] screenshot note")],
        )
        image_calls = [payload for name, payload in conn.calls if name == "send_image"]
        text_calls = [payload for name, payload in conn.calls if name == "send_text"]
        assert image_calls == [(raw_png, "image/png")]
        assert len(text_calls) == 1
        assert "[Files] screenshot note" in text_calls[0]
        assert "What is shown in this screenshot?" in text_calls[0]
    finally:
        await session.end()


@pytest.mark.asyncio
async def test_native_composer_handles_text_only_and_rejects_images_without_send_image(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    provider = FakeNativeProvider(
        "grok-realtime", creates_responses_automatically=True, input_sample_rate=24_000,
    )
    session, conn = await _open_native(monkeypatch, tmp_path, provider)
    conn.send_image = None  # type: ignore[assignment]
    try:
        await session.submit_composer(
            request_id="req-doc",
            text="Summarize the file",
            attachments=[
                ("doc-1", [{"type": "input_text", "text": "[File] Q3 revenue is up."}], "doc"),
            ],
        )
        text_calls = [payload for name, payload in conn.calls if name == "send_text"]
        assert len(text_calls) == 1
        assert "Q3 revenue is up." in text_calls[0]
        assert "Summarize the file" in text_calls[0]

        data_url = "data:image/png;base64," + base64.b64encode(b"img").decode("ascii")
        with pytest.raises(RuntimeError, match="cannot receive image attachments"):
            await session.submit_composer(
                request_id="req-img",
                text="Describe it",
                attachments=[
                    ("img-1", [{"type": "input_image", "image_url": data_url}], "img"),
                ],
            )
        assert "img-1" not in session._composer_attachments
        assert "req-img" not in session._composer_requests
    finally:
        await session.end()


@pytest.mark.asyncio
async def test_native_attach_composer_content_standalone_uses_send_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    provider = gemini_like_provider()
    session, conn = await _open_native(monkeypatch, tmp_path, provider)
    try:
        await session._attach_composer_content([{"type": "input_text", "text": "Attached body"}])
        assert ("send_text", "Attached body") in conn.calls
    finally:
        await session.end()


# --- #8.2: Per-turn recall, memory refresh, typed turns & local-realtime language -----


@pytest.mark.asyncio
async def test_auto_response_native_runs_recall_and_update_without_request_response(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    provider = FakeNativeProvider(
        "grok-realtime", creates_responses_automatically=True, input_sample_rate=24_000,
    )
    notebook = ["\n\nInitial memory."]
    monkeypatch.setattr(native, "_memory", lambda *, compact=False: notebook[0])

    async def fake_recall(text: str, *, compact: bool = False) -> str:
        assert compact is False
        return "## Possibly relevant memories (looked up for this message)\n- Azurite ships Thu."

    monkeypatch.setattr(native, "recall_memory", fake_recall)
    session, conn = await _open_native(monkeypatch, tmp_path, provider)
    try:
        notebook[0] = "\n\nUpdated mid-call memory."
        await session._native_event(
            RealtimeEvent(
                type="input_transcript",
                text="Wann wird das Azurite Paket verschickt?",  # i18n-allow: German speech fixture
                is_final=True,
            )
        )
        await _settle(session)
        assert "request_response" not in conn.names()
        updates = [payload for name, payload in conn.calls if name == "update_session"]
        assert len(updates) == 1
        assert updates[0]["language"] == "de"
        assert "Updated mid-call memory." in updates[0]["instructions"]
        assert "Azurite ships Thu." in updates[0]["instructions"]
        assert "Use German for spoken replies" in updates[0]["instructions"]
    finally:
        await session.end()


@pytest.mark.asyncio
async def test_native_typed_text_input_runs_recall_and_update_before_send_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    provider = local_voice_like_provider()
    monkeypatch.setattr(native, "_memory", lambda *, compact=False: "\n\nNotebook fact.")

    async def fake_recall(text: str, *, compact: bool = False) -> str:
        return "## Possibly relevant memories (looked up for this message)\n- Typed recall hit."

    monkeypatch.setattr(native, "recall_memory", fake_recall)
    session, conn = await _open_native(monkeypatch, tmp_path, provider)
    try:
        prompt = "Wie ist der Status des Projekts heute?"  # i18n-allow: German test fixture
        await session.handle_control({"type": "text_input", "text": prompt})
        names = conn.names()
        assert "update_session" in names and "send_text" in names
        assert names.index("update_session") < names.index("send_text")
        update_payload = next(payload for name, payload in conn.calls if name == "update_session")
        assert update_payload["language"] == "de"
        assert "Typed recall hit." in update_payload["instructions"]
        assert "Use German for spoken replies" in update_payload["instructions"]
    finally:
        await session.end()


@pytest.mark.asyncio
async def test_openai_realtime_update_session_applies_spoken_language_rule() -> None:
    updates: list[dict[str, Any]] = []

    class _FakeSessionEndpoint:
        async def update(self, *, session: dict[str, Any]) -> None:
            updates.append(dict(session))

    fake_conn = SimpleNamespace(
        session=_FakeSessionEndpoint(),
        __aiter__=lambda: iter(()),
    )
    contract = {"type": "realtime", "instructions": "Base local instructions."}
    rt_session = _OpenAIRealtimeSession(
        connection=fake_conn,
        connection_cm=SimpleNamespace(),
        client=SimpleNamespace(),
        session_id="local-rt-1",
        session_payload=contract,
    )

    await rt_session.update_session(language="de")
    assert len(updates) == 1
    de_rule = "Use German for spoken replies, progress updates and results."
    assert de_rule in updates[0]["instructions"]

    # Same language again dedups to zero wire updates.
    await rt_session.update_session(language="de")
    assert len(updates) == 1

    # Switching language replaces the previous suffix cleanly instead of stacking.
    await rt_session.update_session(language="es")
    assert len(updates) == 2
    es_rule = "Use Spanish for spoken replies, progress updates and results."
    assert es_rule in updates[1]["instructions"]
    assert "Use German for spoken replies" not in updates[1]["instructions"]


# --- #8.3: LiveVoiceSession recall, spoken language updates, reconnect refresh --------


class _FakeLiveWire:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.session_id = "live-wire-1"
        self.answer_sdp = ""

    async def send(self, event: dict[str, Any]) -> None:
        self.sent.append(event)

    async def receive(self) -> dict[str, Any]:
        return {"type": "session.started", "session": {"id": "replacement-1"}}

    async def close(self) -> None:
        return None


def _api_key_live_session(
    tmp_path: Any, *, reply_language: str = "auto",
) -> tuple[LiveVoiceSession, _FakeLiveWire]:
    wire = _FakeLiveWire()
    opened: list[Any] = []

    class _Provider:
        name = "openai-live"

        async def open_session(self, start: Any) -> _FakeLiveWire:
            opened.append(start)
            return wire

    async def _noop(_frame: Any) -> None:
        return None

    cfg = _config(reply_language=reply_language)
    session = LiveVoiceSession(
        session_id="api-live-test",
        send_binary=_noop,
        send_json=_noop,
        providers=[_Provider()],
        config=cfg,
    )
    session._opened = opened  # type: ignore[attr-defined]
    session._connection = wire
    ledger = LiveLedger(tmp_path / "api_live.sqlite3")
    session._ledger = ledger
    session._tools = LiveTools(
        FakeToolGateway(), ledger, "api-live-test", language="en", backend_model="gpt-5-mini",
    )
    return session, wire


@pytest.mark.asyncio
async def test_api_key_live_spoken_transcript_updates_language_and_recalls_memory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    session, wire = _api_key_live_session(tmp_path, reply_language="auto")

    async def fake_recall(text: str, *, compact: bool = False) -> str:
        return "## Possibly relevant memories (looked up for this message)\n- Berlin flight at 9."

    monkeypatch.setattr(live_identity, "recall_memory", fake_recall)
    try:
        utterance = "Wann startet mein Flug nach Berlin morgen?"  # i18n-allow: German fixture
        await session._event(
            {
                "type": "session.input_transcript.delta",
                "event_id": "u-1",
                "delta": utterance,
                "start_ms": 0,
                "end_ms": 1000,
            }
        )
        await _settle(session)
        assert session._conversation_language == "de"
        assert session._language == "de"
        thinking = [m["content"] for m in wire.sent if m.get("type") == "session.thinking.append"]
        assert any("Use German for spoken replies" in item for item in thinking)
        assert any("Berlin flight at 9." in item for item in thinking)
        items = [m for m in wire.sent if m.get("type") == "response.item.create"]
        assert any("Berlin flight at 9." in str(m) for m in items)
    finally:
        assert session._ledger is not None
        session._ledger.close()


@pytest.mark.asyncio
async def test_api_key_live_open_replacement_refreshes_identity_and_backend_language(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    import dodaios.live.session as live_session_mod

    session, _wire = _api_key_live_session(tmp_path, reply_language="auto")
    identity_text = ["Initial identity"]
    monkeypatch.setattr(live_session_mod, "_identity", lambda _cfg: identity_text[0])
    try:
        session._conversation_language = "de"
        session._language = "de"
        identity_text[0] = "Refreshed SOUL and mid-call memory"
        await session._open_replacement([])
        opened_start = session._opened[-1]  # type: ignore[attr-defined]
        cfg = opened_start.session
        assert "Refreshed SOUL and mid-call memory" in cfg["instructions"]
        assert "German" in cfg["instructions"]
        backend_instructions = cfg["delegation"]["responses"]["instructions"]
        assert "Refreshed SOUL and mid-call memory" in backend_instructions
        assert "German" in backend_instructions
    finally:
        assert session._ledger is not None
        session._ledger.close()


# --- #8.4: dodaios/live/identity.py partial fallback ----------------------------------


def test_live_identity_keeps_instructions_memory_and_initiative_when_identity_block_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import dodaios.brain.identity as brain_identity

    def _boom(*_args: Any, **_kwargs: Any) -> str:
        raise RuntimeError("identity fault")

    monkeypatch.setattr(brain_identity, "identity_block", _boom)
    monkeypatch.setattr(
        live_identity, "_instructions", lambda _cfg, *, compact=False: "\n\nSTANDING",
    )
    monkeypatch.setattr(live_identity, "_memory", lambda *, compact=False: "\n\nMEMORY")
    monkeypatch.setattr(
        live_identity, "_initiative", lambda _cfg, *, compact=False: "\n\nINITIATIVE",
    )

    with caplog.at_level(logging.WARNING, logger="dodaios.live.identity"):
        result = live_identity._identity(_config())

    assert "STANDING" in result
    assert "MEMORY" in result
    assert "INITIATIVE" in result
    assert not result.startswith("\n")
    assert any("identity block unavailable" in rec.message for rec in caplog.records)


# --- #8.5: input_language, compact mode, history snapshots, native reconnect ----------


@pytest.mark.asyncio
async def test_native_passes_input_language_compact_mode_history_snapshot_and_reconnects_fresh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    provider = FakeNativeProvider(
        "local-realtime", creates_responses_automatically=False, input_sample_rate=24_000,
    )
    provider.prefers_compact_instructions = True  # type: ignore[attr-defined]

    compact_calls: dict[str, list[bool]] = {"identity": [], "memory": [], "recall": []}
    identity_version = ["SOUL v1"]

    def fake_identity(_cfg: Any, *, include_memory: bool = True, compact: bool = False) -> str:
        compact_calls["identity"].append(compact)
        return identity_version[0]

    def fake_memory(*, compact: bool = False) -> str:
        compact_calls["memory"].append(compact)
        return "\n\nCompact notebook."

    async def fake_recall(_text: str, *, compact: bool = False) -> str:
        compact_calls["recall"].append(compact)
        return ""

    monkeypatch.setattr(native, "_identity", fake_identity)
    monkeypatch.setattr(native, "_memory", fake_memory)
    monkeypatch.setattr(native, "recall_memory", fake_recall)

    cfg = _config(reply_language="auto", stt_language="de-DE")
    session, conn = await _open_native(monkeypatch, tmp_path, provider, config=cfg)
    snapshots: list[tuple[dict[str, str], ...]] = []
    conn.set_history_snapshot = lambda h: snapshots.append(h)  # type: ignore[attr-defined]
    try:
        assert provider.opened_with[0].input_language == "de"
        assert compact_calls["identity"] == [True]
        assert compact_calls["memory"] == [True]

        user_de = "Wie wird das Wetter morgen in Hamburg?"  # i18n-allow: German speech fixture
        reply_de = "Morgen wird es sonnig."  # i18n-allow: German speech fixture
        await session._native_event(
            RealtimeEvent(type="input_transcript", text=user_de, is_final=True)
        )
        await _settle(session)
        assert compact_calls["recall"] == [True]
        await session._native_event(
            RealtimeEvent(type="output_transcript_delta", text=reply_de)
        )
        await session._native_event(RealtimeEvent(type="turn_complete"))
        assert snapshots[-1] == (
            {"role": "user", "text": user_de},
            {"role": "assistant", "text": reply_de},
        )

        # Mid-call SOUL edit + language switch must survive _open_replacement.
        identity_version[0] = "SOUL v2 updated mid-call"
        await session._open_replacement(
            [{"role": "user", "content": [{"type": "input_text", "text": "Earlier turn"}]}]
        )
        reopened: RealtimeSessionConfig = provider.opened_with[-1]
        assert reopened.language == "de"
        assert reopened.input_language == "de"
        assert "SOUL v2 updated mid-call" in reopened.instructions
        assert "Use German for spoken replies" in reopened.instructions
        assert compact_calls["identity"][-1] is True
    finally:
        await session.end()
