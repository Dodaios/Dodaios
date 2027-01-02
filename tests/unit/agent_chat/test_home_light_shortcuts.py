"""Lighting commands reach the real chat lifecycle without starting any model."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from dodaios.agent_chat.home_lights import HomeLightShortcuts
from dodaios.agent_chat.runner_api import messages_from_events
from dodaios.agent_chat.service import SessionBusy
from dodaios.core.home_lights_config import HomeLightsConfig, LightCommand
from dodaios.i18n import t
from dodaios.plugins.tool import home_assistant_rest as ha
from tests.unit.agent_chat.send_rig import Rig

# i18n-allow: exact user-input vocabulary, not runtime response text
OFF = "apagar a luz do quarto"
ON = "acender a luz do quarto"


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    value = Rig(monkeypatch, tmp_path)
    value.language = "pt"
    yield value
    value.close()


@pytest.fixture
def lights(rig: Rig, monkeypatch: pytest.MonkeyPatch):
    config = HomeLightsConfig(
        enabled=True,
        commands={
            OFF: LightCommand(entity_id="light.bedroom", action="off"),
            ON: LightCommand(entity_id="light.bedroom", action="on"),
        },
    )
    router = HomeLightShortcuts(lambda: config)
    rig.svc._home_lights = router
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        state = request.url.path.rsplit("_", 1)[-1]
        return httpx.Response(200, json=[{"entity_id": "light.bedroom", "state": state}])

    monkeypatch.setattr(ha, "_default_connection", lambda: ("http://home.test", "fake-token"))
    router._tool = ha.HomeAssistantRestTool(
        connection_provider=lambda: router._connection,
        transport=httpx.MockTransport(handler),
    )
    return config, router, seen


def test_shortcuts_are_opt_in_and_have_no_personal_defaults() -> None:
    from dodaios.core.config import JarvisConfig

    assert JarvisConfig().home_lights == HomeLightsConfig()
    assert HomeLightsConfig().match(OFF) is None


@pytest.mark.parametrize(
    "entity,action",
    [
        ("lock.front_door", "on"),
        ("switch.heater", "off"),
        ("light.bedroom,light.hall", "on"),
        ("light.x/../../lock", "off"),
        ("light.bedroom", "toggle"),
        ("light.bedroom", "unlock"),
    ],
)
def test_configuration_cannot_authorize_other_actions(entity: str, action: str) -> None:
    with pytest.raises(ValidationError):
        LightCommand(entity_id=entity, action=action)


@pytest.mark.parametrize("phrase", ["", "turn off?", "turn off\nnow", "'turn off'"])
def test_invalid_phrases_cannot_be_registered(phrase: str) -> None:
    with pytest.raises(ValidationError):
        HomeLightsConfig(commands={phrase: {"entity_id": "light.bedroom", "action": "off"}})


def test_normalized_collisions_are_rejected() -> None:
    command = LightCommand(entity_id="light.bedroom", action="off")
    with pytest.raises(ValidationError):
        HomeLightsConfig(commands={"turn off": command, "TURN  OFF!": command})


@pytest.mark.parametrize("surface", ["agent", "jarvis", "society"])
@pytest.mark.parametrize("phrase,action", [(OFF, "off"), (ON, "on")])
async def test_direct_message_is_one_request_without_a_model(
    rig: Rig,
    lights: Any,
    surface: str,
    phrase: str,
    action: str,
) -> None:
    _, router, seen = lights
    session = rig.session(surface, provider="unavailable-provider", vendor_session="keep-me")
    tid = await rig.svc.send(session.session_id, phrase)
    await rig.svc.wait_turn(session.session_id)
    events = rig.store.list_events(session.session_id)
    assert rig.calls == []
    assert rig.completions == []
    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path == f"/api/services/light/turn_{action}"
    assert json.loads(seen[0].content) == {"entity_id": "light.bedroom"}
    assert [
        e["kind"]
        for e in events
        if e["kind"]
        in {
            "user_message",
            "turn_started",
            "tool_call",
            "tool_result",
            "assistant_text",
            "turn_finished",
        }
    ] == [
        "user_message",
        "turn_started",
        "tool_call",
        "tool_result",
        "assistant_text",
        "turn_finished",
    ]
    start = next(e["payload"] for e in events if e["kind"] == "turn_started")
    assert start["runner"] == "home-light"
    finish = next(e["payload"] for e in events if e["kind"] == "turn_finished")
    assert finish["turn_id"] == tid
    assert finish["status"] == "done"
    assert finish["usage"] == {}
    assert finish["cost_usd"] == 0
    assert next(e["payload"]["text"] for e in events if e["kind"] == "assistant_text") == t(
        f"home_lights.{action}", "pt"
    )
    assert rig.store.get_session(session.session_id).vendor_session == "keep-me"
    assert not rig.svc.is_running(session.session_id)
    assert session.session_id not in rig.svc._preparing
    assert "fake-token" not in json.dumps(events)
    assert messages_from_events(events)
    await router.close()


@pytest.mark.parametrize(
    "text",
    [
        "nao " + OFF,
        "como " + OFF,
        f'"{OFF}"',
        f"`{OFF}`",
        OFF + "?",
        OFF + " amanhã",
        "se eu sair " + OFF,
        OFF + " e abra a porta",  # i18n-allow: input vocabulary
        "explique: " + OFF,
        OFF + "\n" + ON,
        OFF + "; whoami",
        "luz",  # i18n-allow: input vocabulary
    ],
)
async def test_noncommands_follow_the_normal_runner(rig: Rig, lights: Any, text: str) -> None:
    _, router, seen = lights
    session = rig.session()
    await rig.svc.send(session.session_id, text)
    await rig.svc.wait_turn(session.session_id)
    assert len(rig.calls) == 1
    assert seen == []
    await router.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"direct_user": False},
        {"read_only": True},
        {"control_owned": True},
        {"routine_run": True},
        {"native_goal": True},
        {"author": {"name": "delegate", "kind": "agent"}},
        {"display_text": "a quoted example"},
    ],
)
async def test_only_direct_unrestricted_user_messages_can_act(
    rig: Rig,
    lights: Any,
    kwargs: dict[str, Any],
) -> None:
    _, router, seen = lights
    session = rig.session()
    await rig.svc.send(session.session_id, OFF, **kwargs)
    await rig.svc.wait_turn(session.session_id)
    assert seen == []
    assert rig.calls
    await router.close()


@pytest.mark.parametrize("mode", ["plan", "read-only"])
async def test_restricted_session_never_uses_shortcut(rig: Rig, lights: Any, mode: str) -> None:
    _, _, seen = lights
    session = rig.session(permission_mode=mode)
    await rig.svc.send(session.session_id, OFF)
    await rig.svc.wait_turn(session.session_id)
    assert seen == []
    assert rig.calls


@pytest.mark.parametrize(
    "status,body,outcome",
    [
        (200, [], "accepted"),
        (200, [{"entity_id": "light.other", "state": "off"}], "accepted"),
        (200, [{"entity_id": "light.bedroom", "state": "unavailable"}], "unconfirmed"),
        (200, [{"entity_id": "light.bedroom", "state": "on"}], "unconfirmed"),
        (401, {"error": "secret-detail"}, "failed"),
        (500, {"error": "secret-detail"}, "failed"),
    ],
)
async def test_failure_or_missing_state_never_claims_success_or_retries(
    rig: Rig,
    lights: Any,
    status: int,
    body: Any,
    outcome: str,
) -> None:
    _, router, seen = lights

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    router._tool = ha.HomeAssistantRestTool(
        connection_provider=lambda: router._connection,
        transport=httpx.MockTransport(handler),
    )
    session = rig.session()
    await rig.svc.send(session.session_id, OFF)
    await rig.svc.wait_turn(session.session_id)
    events = rig.store.list_events(session.session_id)
    assert len(seen) == 1
    assert not rig.calls
    assert next(e["payload"]["text"] for e in events if e["kind"] == "assistant_text") == t(
        f"home_lights.{outcome}", "pt"
    )
    assert "secret-detail" not in json.dumps(events)
    await router.close()


async def test_disconnected_plugin_is_a_local_error_not_an_agent_retry(
    rig: Rig,
    lights: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, seen = lights
    monkeypatch.setattr(ha, "_default_connection", lambda: (None, None))
    session = rig.session()
    await rig.svc.send(session.session_id, OFF)
    await rig.svc.wait_turn(session.session_id)
    assert seen == []
    assert not rig.calls
    assert any(
        e["payload"].get("text") == t("home_lights.not_connected", "pt")
        for e in rig.store.list_events(session.session_id)
    )


async def test_pending_commands_serialize_and_revocation_stops_the_second(
    rig: Rig,
    lights: Any,
) -> None:
    config, router, seen = lights
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        entered.set()
        await release.wait()
        return httpx.Response(200, json=[])

    router._tool = ha.HomeAssistantRestTool(
        connection_provider=lambda: router._connection,
        transport=httpx.MockTransport(handler),
    )
    first, second = rig.session(), rig.session()
    await rig.svc.send(first.session_id, OFF)
    await asyncio.wait_for(entered.wait(), 2)
    with pytest.raises(SessionBusy):
        await rig.svc.send(first.session_id, ON)
    await rig.svc.send(second.session_id, ON)
    config.enabled = False
    release.set()
    await rig.svc.wait_turn(first.session_id)
    await rig.svc.wait_turn(second.session_id)
    assert len(seen) == 1
    assert not rig.calls
    assert any(
        e["payload"].get("text") == t("home_lights.blocked", "pt")
        for e in rig.store.list_events(second.session_id)
    )
    await router.close()


@pytest.mark.parametrize("normalized", [OFF.upper(), "  " + OFF + "!  ", OFF.replace(" ", "   ")])
def test_whole_phrase_normalization(lights: Any, normalized: str) -> None:
    config, _, _ = lights
    assert config.match(normalized) == config.commands[OFF]


async def test_timeout_does_not_replay_or_start_an_agent(rig: Rig, lights: Any) -> None:
    _, router, seen = lights

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        raise httpx.ReadTimeout("private upstream detail")

    router._tool = ha.HomeAssistantRestTool(
        connection_provider=lambda: router._connection,
        transport=httpx.MockTransport(handler),
    )
    session = rig.session()
    await rig.svc.send(session.session_id, OFF)
    await rig.svc.wait_turn(session.session_id)
    assert len(seen) == 1
    assert not rig.calls
    events = rig.store.list_events(session.session_id)
    assert any(e["payload"].get("text") == t("home_lights.timeout", "pt") for e in events)
    assert "private upstream detail" not in json.dumps(events)
    await router.close()


async def test_stop_cancels_pending_http_and_releases_the_chat(rig: Rig, lights: Any) -> None:
    _, router, seen = lights
    entered, stopped = asyncio.Event(), asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        entered.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    router._tool = ha.HomeAssistantRestTool(
        connection_provider=lambda: router._connection,
        transport=httpx.MockTransport(handler),
    )
    session = rig.session()
    await rig.svc.send(session.session_id, OFF)
    await asyncio.wait_for(entered.wait(), 2)
    await asyncio.wait_for(rig.svc.cancel(session.session_id), 2)
    assert stopped.is_set()
    assert len(seen) == 1
    assert not rig.calls
    assert not rig.svc.is_running(session.session_id)
    events = rig.store.list_events(session.session_id)
    finish = next(e["payload"] for e in events if e["kind"] == "turn_finished")
    assert finish["status"] == "cancelled"
    assert not any(e["kind"] == "assistant_text" for e in events)
    assert any("cancelled_state_unknown" in str(e["payload"]) for e in events)
    await router.close()


async def test_unmodified_chat_service_uses_the_configured_shortcut(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agent_chat import service
    from dodaios.agent_chat.store import AgentChatStore

    config = HomeLightsConfig(
        enabled=True,
        commands={
            OFF: LightCommand(entity_id="light.bedroom", action="off"),
        },
    )
    store = AgentChatStore(":memory:")
    svc = service.AgentChatService(store, home_lights=lambda: config)
    monkeypatch.setattr(ha, "_default_connection", lambda: ("http://home.test", "fake-token"))
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"entity_id": "light.bedroom", "state": "off"}])

    svc._home_lights._tool = ha.HomeAssistantRestTool(
        connection_provider=lambda: svc._home_lights._connection,
        transport=httpx.MockTransport(handler),
    )

    def no_runner(*args: Any, **kwargs: Any) -> None:
        pytest.fail("A direct light shortcut must never select a model runner")

    monkeypatch.setattr(service, "session_runner", no_runner)
    try:
        session = store.create_session(
            provider="unavailable-provider",
            model="offline",
            effort="high",
            cwd=str(tmp_path),
            surface="jarvis",
        )
        await svc.send(session.session_id, OFF, output_language="pt")
        await svc.wait_turn(session.session_id)
        events = store.list_events(session.session_id)
        assert len(seen) == 1
        assert any(e["payload"].get("text") == t("home_lights.off", "pt") for e in events)
        assert any(
            e["kind"] == "turn_finished" and e["payload"]["status"] == "done" for e in events
        )
    finally:
        await svc.cancel_all()
        store.close()


@pytest.mark.parametrize("environment", [None, "sandbox"])
async def test_sandboxed_agents_cannot_execute_host_light_actions(
    rig: Rig,
    lights: Any,
    environment: str | None,
) -> None:
    _, _, seen = lights
    rig.environment = environment
    session = rig.session("society")
    await rig.svc.send(session.session_id, OFF)
    await rig.svc.wait_turn(session.session_id)
    assert seen == []
    assert not rig.calls
    assert any(
        e["payload"].get("text") == t("home_lights.blocked", "pt")
        for e in rig.store.list_events(session.session_id)
    )
