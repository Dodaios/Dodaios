from __future__ import annotations

import asyncio
import json
import re
import tomllib
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain import provider_test
from dodaios.core import google_access as core_google_access
from dodaios.core.events import VoiceInputHeld, VoiceMuteChanged, VoiceSpeakerMuteChanged
from dodaios.core.google_access import (
    CallOptions,
    set_google_live_access,
    subscription_selected,
)
from dodaios.live import google_access
from dodaios.realtime import factory
from dodaios.speech import google_subscription_call
from dodaios.speech.google_voice_tools import GoogleVoiceTools, spoken_request, tool_catalog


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
        self.cues = 0

    def _start_listening_cue(self) -> None:
        self.cues += 1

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

    cfg = config("subscription")
    cfg.google.live_voice = "Cleo"
    cfg.google.live_thinking_model = "gemini-4-neon-high"
    pipe = _FakePipe(cfg)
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
        call: Any = None,
        volume: Any = None,
    ) -> None:
        assert harness is not None
        assert call == CallOptions(voice="Cleo", thinking_model="gemini-4-neon-high")
        # The call starts at the app's volume; nothing needs typing for it.
        assert volume == 1.0
        controls(_FakeControls())
        # Nothing is listening yet: the call stays on "connecting", without a cue.
        assert pipe.transitions == [pl._REALTIME_CONNECTING_STATE]
        assert pipe.cues == 0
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
    assert pipe.transitions == [pl._REALTIME_CONNECTING_STATE, "LISTENING"]
    assert pipe.cues == 1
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
    # Only the person's own changes during the call are typed into the client.
    assert vol_calls == [0, 0.4]

    pipe._hangup_event.set()
    reason = await asyncio.wait_for(task, timeout=2.0)
    assert reason == pl.HANGUP_HOTKEY
    assert all(not hs for hs in pipe._bus.handlers.values())


@pytest.mark.parametrize(
    ("muted", "app_volume", "while_starting", "started_at", "typed"),
    [
        # Speaker off before the call: the client starts silent, nothing is typed.
        (True, 1.0, None, 0.0, []),
        (False, 0.6, None, 0.6, []),
        # Switched back on while the client was still starting.
        (True, 0.6, False, 0.0, [0.6]),
        (False, 1.0, True, 1.0, [0.0]),
    ],
)
async def test_the_call_starts_at_the_apps_speaker_volume(
    monkeypatch, muted, app_volume, while_starting, started_at, typed,
):
    """The client keeps a typed volume for good: a later call stayed silent."""
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff

    pipe = _FakePipe(config("subscription"))
    pipe.is_speaker_muted = muted
    pipe._tts_volume = app_volume
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")
    started: list[float] = []
    volumes: list[float] = []

    class _Controls:
        def mic(self, muted: bool) -> None:
            return None

        def volume(self, value: float) -> None:
            volumes.append(value)

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        yield object()

    async def client(_mgr: Any, _exe: str, report: Any, **options: Any) -> None:
        started.append(options["volume"])
        if while_starting is not None:
            pipe.is_speaker_muted = while_starting
        options["controls"](_Controls())
        await report("ended")

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", client)

    await google_subscription_call.run_subscription_call(pipe)
    assert started == [started_at]
    assert volumes == typed


async def test_a_hang_up_ends_the_call_at_once_while_the_client_closes_behind_it(monkeypatch):
    """The client needs a moment to confirm; the person's call must not wait for it."""
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")
    opened = asyncio.Event()
    released = asyncio.Event()
    closed: list[str] = []

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        try:
            yield object()
        finally:
            closed.append("tools")

    async def slow_to_close(_mgr: Any, _exe: str, report: Any, **_kw: Any) -> None:
        await report("active")
        opened.set()
        try:
            await asyncio.Event().wait()
        finally:
            await released.wait()
            closed.append("client")

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", slow_to_close)

    task = asyncio.create_task(google_subscription_call.run_subscription_call(pipe))
    await asyncio.wait_for(opened.wait(), timeout=2.0)
    pipe._hangup_event.set()
    assert await asyncio.wait_for(task, timeout=2.0) == pl.HANGUP_HOTKEY
    assert closed == []
    assert all(not handlers for handlers in pipe._bus.handlers.values())
    # The client is kept until it has hung up, then its tools are closed too.
    assert len(google_subscription_call._closing) == 1
    released.set()
    async with asyncio.timeout(2):
        while google_subscription_call._closing:  # noqa: ASYNC110 - a done-callback empties it
            await asyncio.sleep(0.01)
    assert closed == ["client", "tools"]


async def test_a_call_that_never_opens_gives_no_cue_and_names_the_reason(monkeypatch):
    from contextlib import asynccontextmanager

    from dodaios.live import antigravity_handoff
    from dodaios.speech import pipeline as pl

    pipe = _FakePipe(config("subscription"))
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")

    @asynccontextmanager
    async def fake_open(*_a: Any, **_kw: Any):
        yield object()

    async def refused(_mgr: Any, _exe: str, report: Any, **_kw: Any) -> None:
        await report("quota_exhausted")

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", fake_open)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", refused)

    assert await google_subscription_call.run_subscription_call(pipe) == pl.HANGUP_ERROR
    assert pipe.cues == 0
    assert pipe.transitions == [pl._REALTIME_CONNECTING_STATE]
    assert pipe._last_realtime_start_error["provider"] == "gemini-live"
    assert pipe._last_realtime_start_error["message"]


class _FakeBridge:
    """Stands in for the app's tool gateway: one read and one action."""

    declarations = (
        {
            "name": "get_weather",
            "description": "Read the weather\nfor one city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string"},
                    "unit": {"type": "string", "enum": ["c", "f"]},
                },
                "required": ["city"],
            },
        },
        {
            "name": "send_mail",
            "description": "Send a mail.",
            "parameters": {"type": "object", "properties": {"to": {"type": "string"}}},
        },
    )

    def __init__(self) -> None:
        self.executed: list[tuple[str, dict[str, Any], str]] = []

    def allows_unprompted_read(self, name: str) -> bool:
        return name == "get_weather"

    async def execute_client_tool(
        self, name: str, arguments: dict[str, Any], *, client_prompt: str = ""
    ) -> tuple[str, dict[str, Any]]:
        self.executed.append((name, arguments, client_prompt))
        return name, {"success": True, "keyword": "Zitronenfalter"}


def _briefing(*lines: str) -> str:
    """What the client hands its thinking model in a call."""
    return (
        "<voice_instructions>Complete the task for the agent.</voice_instructions>\n"
        "<talker_agent_context>\n" + "\n".join(lines) + "\n</talker_agent_context>"
    )


def _hook_note(tool: str, said: str, server: str = "dodaios") -> str:
    """The client's own note about the tool call it is about to make."""
    return json.dumps({
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {"ServerName": server, "ToolName": tool, "Arguments": {}},
        },
        "lastUserInput": said,
    })


async def test_google_voice_tools_auth_admit_invoke_and_revoke(tmp_path, monkeypatch):
    from dodaios.live import identity

    bridge = _FakeBridge()
    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", bridge)
    tools.url = "http://127.0.0.1:9999/mcp"

    # Refused before admit
    before = await tools.invoke("get_weather", {})
    assert before["success"] is False

    workspace = tmp_path / "conversation"
    workspace.mkdir()
    opts: dict[str, Any] = {"agentMode": "plan", "toolPermission": "strict"}
    tools.configure(workspace, opts)
    # Every declared tool is allowed in the client: its own question about a
    # tool is drawn in a window nobody sees and left the call waiting for good.
    # The app's approval card stays the gate for a tool that changes something.
    assert opts["permissions"]["allow"] == [
        "mcp(dodaios/get_call_context)",
        "mcp(dodaios/get_weather)",
        "mcp(dodaios/send_mail)",
    ]
    assert opts["permissions"]["deny"] == ["command(*)", "write_file(*)"]
    # Plan mode drafted a plan instead of calling a tool.
    assert opts["agentMode"] == ""
    rules = (workspace / "AGENTS.md").read_text(encoding="utf-8")
    assert "call_mcp_tool" in rules
    assert "- get_weather(city: string, unit?: c|f): Read the weather for one city." in rules
    assert "- send_mail(to?: string): Send a mail." in rules
    assert "Identity rules" not in rules

    await tools.admit(workspace)
    assert (workspace / "AGENTS.md").read_text(encoding="utf-8").endswith("\nIdentity rules")
    ctx = await tools.invoke("get_call_context", {})
    assert ctx == {"success": True, "context": "Identity rules", "language": "de"}

    # Undeclared tool is rejected
    bad = await tools.invoke("delete_everything", {})
    assert bad["success"] is False

    # The client's hook runs in the folder that holds hooks.json and names the
    # client's own tool; the person's words reach the app's checks from there.
    hooks = json.loads((workspace / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    hook = hooks["dodaios-request"]["PreToolUse"][0]
    assert re.fullmatch(hook["matcher"], "call_mcp_tool")
    assert hook["hooks"][0]["command"].endswith("> tool-request.json")
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note("get_weather", _briefing(
            '[12:00:01] user: "What is the weather like in Berlin?"',
            '[12:00:02] talker: "Let me look."',
        )),
        encoding="utf-8",
    )
    ok = await tools.invoke("get_weather", {"city": "Berlin"})
    assert ok == {"success": True, "keyword": "Zitronenfalter"}
    assert bridge.executed == [
        ("get_weather", {"city": "Berlin"}, "What is the weather like in Berlin?"),
    ]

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


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        # A note about another tool or another server says nothing about this call.
        (_hook_note("send_mail", "Schick die Mail"), ""),
        (_hook_note("get_weather", "Wetter?", server="other"), ""),
        (json.dumps({"toolCall": {"name": "run_command"}, "lastUserInput": "Wetter?"}), ""),
        ("not json", ""),
        # A typed request has no briefing around it and counts as it is.
        (_hook_note("get_weather", "Wetter in Berlin?"), "Wetter in Berlin?"),
        # The older direct tool names still count.
        (
            json.dumps({"toolCall": {"name": "mcp__dodaios__get_weather"}, "lastUserInput": "Hi"}),
            "Hi",
        ),
    ],
)
async def test_only_the_note_about_this_very_tool_call_carries_the_persons_words(
    tmp_path, monkeypatch, note, expected
):
    from dodaios.live import identity

    bridge = _FakeBridge()
    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(config("subscription"), "call-1", "de", bridge)
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)
    (workspace / ".agents" / "tool-request.json").write_text(note, encoding="utf-8")
    await tools.invoke("get_weather", {})
    assert bridge.executed == [("get_weather", {}, expected)]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # The voice's filler sentence comes after the request and is not part of it.
        (
            ('[1] user: "Switch the office light on."', '[2] talker: "Will do."'),
            "Switch the office light on.",
        ),
        # Only what the person said since the assistant last spoke is the request.
        (
            (
                '[1] user: "Start an agent for the tax return."',
                '[2] talker: "Done."',
                '[3] user: "And what will the"',
                '[4] user: "weather be tomorrow?"',
            ),
            "And what will the weather be tomorrow?",
        ),
        # A briefing without the person's words grants no request at all.
        (('[1] talker: "Hello, this is Nova."',), ""),
    ],
)
def test_the_request_is_what_the_person_said_last_not_the_briefing(lines, expected):
    text = _briefing(*lines)
    assert spoken_request(text) == expected
    # The briefing's own wording must never pass for the person's request.
    assert "agent" not in spoken_request(_briefing('[1] user: "What time is it?"'))
    assert spoken_request("What time is it?") == "What time is it?"


def test_the_tool_list_spares_the_model_a_lookup():
    assert tool_catalog(()) == ""
    listed = tool_catalog(_FakeBridge.declarations)
    assert listed.splitlines()[1:] == [
        "## Tools",
        "- get_weather(city: string, unit?: c|f): Read the weather for one city.",
        "- send_mail(to?: string): Send a mail.",
    ]


async def test_the_first_message_names_the_assistant_the_language_and_the_persons_rules(
    tmp_path, monkeypatch
):
    """The client's voice knows only the conversation: it introduced itself
    under the client's own name, in English, whatever the rules file said."""
    from dodaios.live import identity

    cfg = config("subscription")
    cfg.trigger = SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Nova"))
    cfg.google.live_instructions = "Keep  it short.\nNo filler phrases."
    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    tools = GoogleVoiceTools(cfg, "call-1", "de", _FakeBridge())
    opening = tools.opening()
    assert "you are Nova" in opening
    assert "say everything in German" in opening
    assert "The person's rules for calls: Keep it short. No filler phrases. " in opening
    # The greeting comes from the German catalog: the reply language is German.
    assert opening.endswith("Hallo, hier ist Nova. Was kann ich für dich tun?")  # i18n-allow

    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)
    rules = (workspace / "AGENTS.md").read_text(encoding="utf-8")
    assert rules.endswith(
        "\nIdentity rules\n\n## The person's rules for calls\nKeep  it short.\nNo filler phrases.\n"
    )

    plain = GoogleVoiceTools(config("subscription"), "call-2", "en", _FakeBridge())
    assert "rules for calls" not in plain.opening()
    assert "say everything in English" in plain.opening()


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
