from __future__ import annotations

import asyncio
import json
import tomllib
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain import provider_test
from dodaios.core import google_access as core_google_access
from dodaios.core.events import VoiceInputHeld, VoiceMuteChanged, VoiceSpeakerMuteChanged
from dodaios.core.google_access import set_google_live_access, subscription_selected
from dodaios.live import google_access
from dodaios.realtime import factory
from dodaios.speech import google_subscription_call
from dodaios.speech.google_voice_tools import GoogleVoiceTools


def config(mode: str = "api_key", primary: str = "gemini-live") -> SimpleNamespace:
    return SimpleNamespace(
        brain=SimpleNamespace(
            realtime=SimpleNamespace(
                provider=primary,
                fallback_provider="vertex-live",
                fallback_provider_2="openai-live",
            )
        ),
        google=SimpleNamespace(live_access=mode),
    )


def test_saved_subscription_survives_reload_and_preserves_key_profile(tmp_path):
    p = tmp_path / "settings.toml"
    p.write_text(
        '[brain.realtime]\nprovider="openai-live"\nfallback_provider="vertex-live"\n'
        '[google]\nvertex_location="eu"\n',
        encoding="utf-8-sig",
    )
    set_google_live_access("subscription", path=p)
    saved = tomllib.loads(p.read_text(encoding="utf-8-sig"))
    assert saved["brain"]["realtime"] == {
        "provider": "gemini-live",
        "fallback_provider": "vertex-live",
    }
    assert saved["google"] == {"vertex_location": "eu", "live_access": "subscription"}
    set_google_live_access("api_key", path=p)
    assert tomllib.loads(p.read_text(encoding="utf-8-sig"))["google"]["live_access"] == "api_key"
    with pytest.raises(ValueError):
        set_google_live_access("other", path=p)


def test_subscription_never_resolves_a_key_or_cloud_fallback(monkeypatch):
    cfg = config("subscription")
    monkeypatch.setattr(factory, "get_secret_any", lambda *a: pytest.fail("read a paid key"))
    assert subscription_selected(cfg)
    assert factory._identified_provider_candidates(cfg) == []
    assert not factory.realtime_implicit_usage_fallback_allowed(cfg)
    assert not factory.realtime_requires_webrtc_offer(cfg)
    assert not subscription_selected(config())
    assert not subscription_selected(config("subscription", "openai-live"))


@pytest.mark.parametrize(
    ("outcome", "expected_status"),
    [
        ("eligible", provider_test.OK),
        ("missing_cli", provider_test.NOT_CONFIGURED),
        ("update_cli", provider_test.NOT_CONFIGURED),
        ("sign_in", provider_test.NOT_CONFIGURED),
        ("plan_required", provider_test.NO_CREDITS),
        ("quota_exhausted", provider_test.NO_CREDITS),
        ("unavailable", provider_test.UNREACHABLE),
    ],
)
async def test_provider_test_subscription_uses_plan_check_without_api_probe(
    monkeypatch, outcome: str, expected_status: str
):
    spec = SimpleNamespace(id="gemini-live", tier="realtime", auth_mode="api_key")
    cfg = config("subscription")

    async def fake_check() -> str:
        return outcome

    async def forbidden_probe(*_a: Any, **_kw: Any) -> float:
        pytest.fail("must not run paid realtime API-key probe in subscription mode")

    monkeypatch.setattr(google_access, "check_subscription", fake_check)
    monkeypatch.setattr(
        provider_test,
        "_is_credential_present",
        lambda *_a: pytest.fail("must not check API key credential in subscription mode"),
    )
    result = await provider_test.run_provider_test(spec, cfg, realtime_probe=forbidden_probe)
    assert result.provider == "gemini-live"
    assert result.status == expected_status


async def test_provider_test_subscription_maps_runtime_error_to_unreachable(monkeypatch):
    spec = SimpleNamespace(id="gemini-live", tier="realtime", auth_mode="api_key")
    cfg = config("subscription")

    async def failing_check() -> str:
        raise RuntimeError("pty unavailable")

    monkeypatch.setattr(google_access, "check_subscription", failing_check)
    result = await provider_test.run_provider_test(spec, cfg)
    assert result.status == provider_test.UNREACHABLE
    assert "pty unavailable" in result.detail


class _FakeBus:
    def __init__(self) -> None:
        self.handlers: dict[type, list[Any]] = {}

    def subscribe(self, kind: type, handler: Any) -> None:
        self.handlers.setdefault(kind, []).append(handler)

    def unsubscribe(self, kind: type, handler: Any) -> None:
        if kind in self.handlers and handler in self.handlers[kind]:
            self.handlers[kind].remove(handler)

    async def emit(self, event: Any) -> None:
        for handler in list(self.handlers.get(type(event), ())):
            await handler(event)


class _FakePipe:
    def __init__(self, cfg: Any) -> None:
        self._config = cfg
        self._bus = _FakeBus()
        self._hangup_event = asyncio.Event()
        self._current_voice_session_id = "call-123"
        self._active_realtime_provider = ""
        self._active_realtime_model = ""
        self._voice_engine_transitioning = True
        self._last_realtime_start_error: dict[str, Any] | None = None
        self.is_muted = False
        self.is_speaker_muted = False
        self._tts_volume = 1.0
        self.transitions: list[str] = []
        self.turn_states: list[Any] = []

    def _output_language(self, *_a: Any) -> str:
        return "en"

    def get_tts_volume(self) -> float:
        return self._tts_volume

    async def _transition(self, state: str) -> None:
        self.transitions.append(state)

    async def _set_turn_state(self, state: Any) -> None:
        self.turn_states.append(state)


async def test_run_subscription_call_missing_cli_reports_error_without_fallback(monkeypatch):
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: None)

    reason = await google_subscription_call.run_subscription_call(pipe)
    assert reason == pl.HANGUP_ERROR
    assert pipe._last_realtime_start_error is not None
    assert pipe._last_realtime_start_error["provider"] == "gemini-live"
    assert pipe.transitions == []


async def test_run_subscription_call_active_controls_phases_and_hangup(monkeypatch):
    from contextlib import asynccontextmanager

    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        yield object()

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)

    mic_calls: list[bool] = []
    vol_calls: list[float] = []

    class _FakeControls:
        def mic(self, muted: bool) -> None:
            mic_calls.append(muted)

        def volume(self, value: float) -> None:
            vol_calls.append(value)

    started = asyncio.Event()

    async def fake_run_voice_client(
        _mgr: Any,
        _exe: str,
        report: Any,
        *,
        harness: Any = None,
        controls: Any = None,
        phase: Any = None,
    ) -> None:
        assert harness is not None
        controls(_FakeControls())
        await report("active")
        await phase("listening")
        await phase("thinking")
        await phase("speaking")
        started.set()
        await asyncio.sleep(30)

    from dodaios.live import antigravity_handoff

    monkeypatch.setattr(antigravity_handoff, "run_voice_client", fake_run_voice_client)

    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(started.wait(), timeout=2.0)

    assert pipe._active_realtime_provider == "gemini-live"
    assert pipe._voice_engine_transitioning is False
    assert "LISTENING" in pipe.transitions
    assert pipe.turn_states == [
        pl.TurnTakingState.LISTENING,
        pl.TurnTakingState.PROCESSING,
        pl.TurnTakingState.JARVIS_SPEAKING,
    ]

    await pipe._bus.emit(VoiceMuteChanged(muted=True))
    await pipe._bus.emit(VoiceInputHeld(held=True))
    await pipe._bus.emit(VoiceSpeakerMuteChanged(muted=True, volume=0.5))
    await pipe._bus.emit(VoiceSpeakerMuteChanged(muted=False, volume=0.4))
    assert mic_calls == [False, True, True]
    assert vol_calls == [0, 0.4]

    pipe._hangup_event.set()
    reason = await asyncio.wait_for(task, timeout=2.0)
    assert reason == pl.HANGUP_HOTKEY
    assert all(not hs for hs in pipe._bus.handlers.values())


async def test_google_voice_tools_auth_admit_invoke_and_revoke(tmp_path, monkeypatch):
    from dodaios.live import identity

    executed: list[tuple[str, dict[str, Any], str]] = []

    class _FakeBridge:
        declarations = (
            {
                "name": "get_weather",
                "description": "Read weather",
                "parameters": {"type": "object", "properties": {}},
            },
        )

        def allows_unprompted_read(self, name: str) -> bool:
            return name == "get_weather"

        async def execute_client_tool(
            self, name: str, arguments: dict[str, Any], *, client_prompt: str = ""
        ) -> tuple[str, dict[str, Any]]:
            executed.append((name, arguments, client_prompt))
            return name, {"success": True, "keyword": "Zitronenfalter"}

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", _FakeBridge())
    tools.url = "http://127.0.0.1:9999/mcp"

    # Refused before admit
    before = await tools.invoke("get_weather", {})
    assert before["success"] is False

    workspace = tmp_path / "conversation"
    workspace.mkdir()
    opts: dict[str, Any] = {}
    tools.configure(workspace, opts)
    assert "mcp(dodaios/get_call_context)" in opts["permissions"]["allow"]
    assert "mcp(dodaios/get_weather)" in opts["permissions"]["allow"]
    assert "command(*)" in opts["permissions"]["deny"]

    await tools.admit(workspace)
    ctx = await tools.invoke("get_call_context", {})
    assert ctx == {"success": True, "context": "Identity rules", "language": "de"}

    # Undeclared tool is rejected
    bad = await tools.invoke("delete_everything", {})
    assert bad["success"] is False

    # Declared tool executes with client_prompt read from tool-request.json
    (tmp_path / "tool-request.json").write_text(
        json.dumps({"toolCall": {"name": "mcp__dodaios__get_weather"}, "lastUserInput": "Wetter?"}),
        encoding="utf-8",
    )
    ok = await tools.invoke("get_weather", {"city": "Berlin"})
    assert ok == {"success": True, "keyword": "Zitronenfalter"}
    assert executed == [("get_weather", {"city": "Berlin"}, "Wetter?")]

    # Unauthorized HTTP call is rejected with 403
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await tools(
        {"type": "http", "path": "/mcp", "query_string": b"", "headers": []},
        receive,
        send,
    )
    assert sent[0]["status"] == 403

    # Revoked session refuses further tool calls
    tools.revoke()
    after = await tools.invoke("get_weather", {})
    assert after["success"] is False


async def test_realtime_switch_persists_subscription_even_when_sign_in_required(
    tmp_path, monkeypatch
):
    from fastapi import HTTPException

    from dodaios.ui.web import provider_routes, voice_runtime

    settings_file = tmp_path / "jarvis.toml"
    settings_file.write_text(
        '[brain.realtime]\nprovider="openai-live"\n[google]\n', encoding="utf-8-sig"
    )
    cfg = config("api_key", primary="openai-live")
    req = SimpleNamespace(
        scope={
            "type": "http",
            "client": ("127.0.0.1", 54321),
            "headers": [(b"host", b"127.0.0.1:8000")],
        },
        app=SimpleNamespace(state=SimpleNamespace(config=cfg)),
    )

    async def fake_check() -> str:
        return "sign_in"

    monkeypatch.setattr(google_access, "check_subscription", fake_check)
    monkeypatch.setattr(
        core_google_access,
        "set_google_live_access",
        lambda mode: set_google_live_access(mode, path=settings_file),
    )
    monkeypatch.setattr(voice_runtime, "reconnect_realtime", lambda *_a, **_kw: False)

    body = provider_routes.SwitchBody(
        provider="gemini-live", persist=True, gemini_access="subscription"
    )
    res = await provider_routes.realtime_switch(body, req)
    assert res["ok"] is True
    assert res["active"] == "gemini-live"
    assert res["access_status"] == "sign_in"
    assert cfg.google.live_access == "subscription"
    saved = tomllib.loads(settings_file.read_text(encoding="utf-8-sig"))
    assert saved["google"]["live_access"] == "subscription"
    assert saved["brain"]["realtime"]["provider"] == "gemini-live"

    # Invalid provider + gemini_access combination is rejected
    bad_body = provider_routes.SwitchBody(
        provider="openai-live", persist=False, gemini_access="subscription"
    )
    with pytest.raises(HTTPException) as exc:
        await provider_routes.realtime_switch(bad_body, req)
    assert exc.value.status_code == 400


async def test_voice_call_route_blocks_non_loopback_in_subscription_mode():
    from fastapi import HTTPException

    from dodaios.ui.web import voice_call_routes

    cfg = config("subscription")
    req = SimpleNamespace(
        scope={"type": "http", "client": ("192.168.1.50", 54321), "headers": []},
        app=SimpleNamespace(state=SimpleNamespace(config=cfg)),
    )
    with pytest.raises(HTTPException) as exc:
        await voice_call_routes.voice_call(req)
    assert exc.value.status_code == 403
    assert exc.value.detail == "google-voice-local-only"
