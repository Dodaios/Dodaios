"""A Slack connect or disconnect that something gets in the way of: the start of
the app, a write that fails, a credential store that is locked."""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest


def _slack_app(monkeypatch) -> tuple[Any, Any, Any]:
    from fastapi import FastAPI

    import dodaios.core.config_writer as writer
    import dodaios.ui.web.slack_channel_routes as routes
    from dodaios.core.config import IntegrationsConfig, SlackChannelConfig

    state: dict[str, Any] = {
        "config": SlackChannelConfig(
            enabled=True,
            team_id="T0OLDPLACE",
            allowed_user_ids=["U0OTHER001"],
            pair_on_first_dm=False,
        ),
        "secrets": {"slack_bot_token": "old", "slack_app_token": "old"},
    }

    def write(**fields: Any) -> None:
        state["config"] = state["config"].model_copy(
            update={k: v for k, v in fields.items() if v is not None}
        )

    monkeypatch.setattr(
        routes,
        "load_config",
        lambda: types.SimpleNamespace(integrations=IntegrationsConfig(slack=state["config"])),
    )
    monkeypatch.setattr(routes, "set_secret", lambda k, v: state["secrets"].update({k: v}) or True)
    monkeypatch.setattr(routes, "get_secret", lambda k, env_fallback=None: state["secrets"].get(k))
    monkeypatch.setattr(routes, "delete_secret", lambda k: state["secrets"].pop(k, None) or True)
    monkeypatch.setattr(writer, "set_slack_channel", write)

    app = FastAPI()
    app.include_router(routes.router)
    return app, routes, state


async def test_a_disconnect_during_app_start_stops_the_live_channel(monkeypatch, tmp_path) -> None:
    import httpx

    import dodaios.channels.manager as manager_mod
    import dodaios.core.config as config
    import dodaios.marketplace.channel_runtime as runtime
    from dodaios.channels.bootstrap import shutdown_channels
    from dodaios.core.bus import EventBus
    from dodaios.ui.web.server_parts.boot_stacks import BootStacksMixin

    app, routes, _state = _slack_app(monkeypatch)
    monkeypatch.setattr(runtime, "load_config", routes.load_config)
    monkeypatch.setattr(config, "load_config", routes.load_config)
    app.state.channel_manager = None
    up, release = asyncio.Event(), asyncio.Event()
    built: list[Any] = []

    class Base:
        def __init__(self, bus: Any = None, cfg: Any = None) -> None:
            self.cfg, self.active = cfg, False

        async def stop(self) -> None:
            self.active = False

        async def messages(self):
            await asyncio.Event().wait()
            yield

    class Slack(Base):
        name = "slack"

        @classmethod
        def from_context(cls, ctx: Any) -> Slack:
            built.append(cls(cfg=ctx.config["slack_config"]))
            return built[-1]

        async def start(self) -> None:
            self.active = self.cfg.enabled
            up.set()

    class SlowTelegram(Base):  # a bot login that is still on its way
        name = "telegram"

        async def start(self) -> None:
            await release.wait()

    def load(self: Any) -> None:
        self._classes, self._loaded = {"slack": Slack, "telegram": SlowTelegram}, True

    monkeypatch.setattr(manager_mod.ChannelManager, "_load_classes", load)

    class Host(BootStacksMixin):
        def __init__(self) -> None:
            self.app, self.bus = app, EventBus()
            self.cfg = types.SimpleNamespace(
                memory=types.SimpleNamespace(data_dir=str(tmp_path)),
                integrations=routes.load_config().integrations.model_copy(deep=True),
            )

    boot = asyncio.create_task(Host()._init_channel_stack())
    await asyncio.wait_for(up.wait(), 10)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        request = asyncio.create_task(client.post("/api/channels/slack/disconnect"))
        await asyncio.sleep(0.3)
        release.set()
        response = await asyncio.wait_for(request, 10)
    await asyncio.wait_for(boot, 10)
    await asyncio.sleep(0.1)
    active = [channel.active for channel in built]
    await app.state.channel_chat_bridge.stop()
    await shutdown_channels(app.state.channel_manager, app.state.friend_registry)
    assert response.json()["enabled"] is False
    assert not any(active), "the switched-off channel still runs"


def test_a_disconnect_says_so_when_a_key_could_not_be_deleted(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    app, routes, state = _slack_app(monkeypatch)
    monkeypatch.setattr(routes, "delete_secret", lambda _k: False)  # a locked keychain
    with TestClient(app) as client:
        response = client.post("/api/channels/slack/disconnect")
    assert state["secrets"], "precondition: both keys are still stored"
    assert response.status_code == 500


@pytest.mark.parametrize("fail_at", [0, 1, 2, 3, "bot key", "app key"])
def test_an_interrupted_connect_leaves_no_bot_on_with_the_wrong_owner_or_none(
    monkeypatch, fail_at: int | str
) -> None:
    from fastapi.testclient import TestClient

    import dodaios.core.config_writer as writer

    app, routes, state = _slack_app(monkeypatch)

    async def check_keys(_bot: str, _app: str, *, api: Any) -> Any:
        return types.SimpleNamespace(team_id="T0NEWPLACE", team_name="new")

    async def no_sign_in(_team: str, _api: Any) -> str:
        return ""

    monkeypatch.setattr(routes, "check_keys", check_keys)
    monkeypatch.setattr(routes, "_owner_from_own_sign_in", no_sign_in)
    write, calls = writer.set_slack_channel, []

    def flaky(**fields: Any) -> None:
        calls.append(fields)
        if len(calls) - 1 == fail_at:
            raise OSError(28, "No space left on device")
        write(**fields)

    refused = {"bot key": "slack_bot_token", "app key": "slack_app_token"}.get(str(fail_at))
    monkeypatch.setattr(
        routes,
        "set_secret",
        lambda k, v: k != refused and (state["secrets"].update({k: v}) or True),
    )
    monkeypatch.setattr(writer, "set_slack_channel", flaky)
    with TestClient(app, raise_server_exceptions=False) as client:
        keys = {"bot_token": "new-b", "app_token": "new-a"}
        response = client.post("/api/channels/slack/connect", json=keys)
    if refused:
        assert "switched off" in response.json()["detail"]["message"]
    cfg = state["config"]
    new_keys = state["secrets"].get("slack_bot_token") == "new-b"
    assert not (new_keys and cfg.enabled and "U0OTHER001" in cfg.allowed_user_ids)
    # Nor is the old bot left on for whoever writes to it first.
    assert new_keys or not (cfg.enabled and cfg.pair_on_first_dm)


@pytest.mark.parametrize("stored", [True, False])
def test_a_connect_that_drops_an_owner_leaves_the_old_bot_off_when_it_fails(
    monkeypatch, stored: bool
) -> None:
    """The same workspace, but whoever paired before is not the person who signs in."""
    from fastapi.testclient import TestClient

    app, routes, state = _slack_app(monkeypatch)

    async def check_keys(_bot: str, _app: str, *, api: Any) -> Any:
        return types.SimpleNamespace(team_id="T0OLDPLACE", team_name="old")

    async def signed_in(_team: str, _api: Any) -> str:
        return "U0PERSON01"

    monkeypatch.setattr(routes, "check_keys", check_keys)
    monkeypatch.setattr(routes, "_owner_from_own_sign_in", signed_in)
    monkeypatch.setattr(routes, "set_secret", lambda _k, _v: stored)
    with TestClient(app) as client:
        keys = {"bot_token": "new-b", "app_token": "new-a"}
        response = client.post("/api/channels/slack/connect", json=keys)
    assert response.status_code == (200 if stored else 500)
    assert state["config"].allowed_user_ids == ["U0PERSON01"]
    assert state["config"].enabled is stored
