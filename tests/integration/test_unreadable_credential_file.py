"""A credential store that is stuck is named after a deletion, and never stops one halfway."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import keyring.backend
import keyring.core
import keyring.errors
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from keyring.backends import fail

import dodaios.core.config as cfg
from dodaios.clis.auth import CliAuthManager
from dodaios.core import control_key, credential_file, plugin_token_store
from dodaios.marketplace import catalog_data, publish
from dodaios.marketplace.community_install import install_plugin_spec
from dodaios.marketplace.publish import PUBLISHER_TOKEN_ID
from dodaios.marketplace.telegram_connect import on_telegram_connected
from dodaios.marketplace.token_store import Tokens, TokenStore
from dodaios.society import credentials
from dodaios.society.credential_tool import RequestCredentialTool
from dodaios.ui.web import (
    cli_routes,
    computers_routes,
    control_routes,
    custom_api_routes,
    marketplace_publish_routes,
    marketplace_routes,
    provider_routes,
    server_pairing_routes,
    settings_routes,
    slack_channel_routes,
    society_routes,
    trust_routes,
)

KEY = "jctl_test_key_12345"


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The real routes on a machine without an OS store, beside a kept damaged file."""
    monkeypatch.setattr(keyring.core, "_keyring_backend", fail.Keyring())
    monkeypatch.setattr(cfg, "_KEYRING_BACKEND_READY", False)
    monkeypatch.setattr(cfg, "_FILE_BACKEND_ACTIVE", False)
    monkeypatch.setattr(cfg, "_PLATFORM_KEYRING_BACKEND", None)
    monkeypatch.setattr(cfg, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_CONFIG", str(tmp_path / "jarvis.toml"))
    monkeypatch.setenv("JARVIS_CONTROL_API_KEY", KEY)
    control_key._clear_control_key_cache()
    monkeypatch.setattr(credential_file, "_LEFT", {})
    monkeypatch.setattr(catalog_data, "_DEFAULT_CATALOG_PATH", tmp_path / "plugin_catalog.json")
    catalog_data.clear_cache()
    plugin_token_store._invalidate_token_read_cache()
    (tmp_path / "jarvis.toml").touch()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "credentials.json").write_bytes(b'{"dodaios\\u0000groq_api_key": "G"')
    assert cfg.set_secret("gemini_api_key", "X")

    app, events = FastAPI(), []
    for routes in (
        cli_routes, server_pairing_routes, computers_routes, control_routes, custom_api_routes,
        marketplace_publish_routes, marketplace_routes, provider_routes, settings_routes,
        slack_channel_routes, society_routes, trust_routes,
    ):
        app.include_router(routes.router)

    async def publish(event: object) -> None:
        events.append((type(event).__name__, event.key, event.action))

    app.state.bus = SimpleNamespace(publish=publish)
    client = TestClient(app, headers={"Authorization": f"Bearer {KEY}"})
    [kept] = (tmp_path / "data").glob("credentials.json.unreadable-*")
    yield SimpleNamespace(client=client, app=app, events=events, kept=kept)
    catalog_data.clear_cache()
    control_key._clear_control_key_cache()


def _names(answer: object, file: str | Path) -> bool:
    """Whether an answer names ``file``: JSON doubles the backslashes of a Windows path."""
    return json.dumps(str(file), ensure_ascii=False)[1:-1] in answer.text


def test_a_disconnected_bot_is_switched_off(host: SimpleNamespace) -> None:
    TokenStore().save("telegram", Tokens(access="BOT"))
    on_telegram_connected("BOT", 42)
    answer = host.client.delete("/api/marketplace/plugins/telegram")
    assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, str(host.kept))
    assert cfg.get_secret("telegram_bot_token") is None
    assert cfg.load_config().integrations.telegram.enabled is False


def test_an_added_plugin_can_be_removed(host: SimpleNamespace) -> None:
    github = marketplace_routes.load_catalog().by_id("github")
    assert github is not None
    install_plugin_spec(github.model_copy(update={"id": "todo-fox", "source": "community"}))
    TokenStore().save("todo-fox", Tokens(access="A" * 2300))
    answer = host.client.delete("/api/marketplace/community/plugins/todo-fox")
    assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, str(host.kept))
    assert marketplace_routes.load_catalog().by_id("todo-fox") is None


@pytest.mark.parametrize(
    ("route", "status"),
    [("/api/secrets/gemini_api_key", 200), ("/api/control/secrets/gemini_api_key", 500)],
)
def test_the_running_app_hears_of_a_deleted_key(
    host: SimpleNamespace, route: str, status: int
) -> None:
    """The Control API stays a failure, because a script reads the status alone."""
    answer = host.client.delete(route)
    assert answer.status_code == status
    assert _names(answer, host.kept)
    assert host.events == [("SecretConfigured", "gemini_api_key", "delete")]


API = {
    "id": "a" * 32, "name": "Demo", "base_url": "https://api.example.com",
    "actions": [{"id": "list", "description": "List", "path": "/things"}],
}


def test_every_other_place_that_deletes_a_key_finishes_too(
    host: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = credentials.CredentialVault(tmp_path / "vault")
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    monkeypatch.setattr(credentials, "vault_for", lambda _data_dir: vault)
    _, owner = trust_routes._owner_vault()
    for agent in (owner, "ada"):
        vault.store(agent, "GH_TOKEN", "ghx_0123456789abcdef")
        vault.store_login(agent, "shop", "me", "password-1", url="https://shop.example")
    vault.store("ada", "JOB_TOKEN", "ghx_0123456789abcdef")
    cfg.set_secret("hetzner_api_token", "T")
    cfg.set_secret("slack_bot_token", "S")
    TokenStore().save(PUBLISHER_TOKEN_ID, Tokens(access="P"))
    spec = SimpleNamespace(
        name="demo", auth=SimpleNamespace(type="api_key", secret_keys=["gemini_api_key"])
    )

    async def refresh_status(_name: str) -> None: ...

    async def runtime(_request: object) -> SimpleNamespace:
        return SimpleNamespace(roster=SimpleNamespace(resolve=resolve), data_dir=tmp_path)

    async def resolve(agent_id: str) -> SimpleNamespace:
        return SimpleNamespace(agent_id=agent_id)

    async def removed(_id: str, **_options: bool) -> bool:
        return True

    connections = SimpleNamespace(remove=removed)
    monkeypatch.setattr(computers_routes, "get_service", lambda: connections)
    monkeypatch.setattr(server_pairing_routes, "get_pairing", lambda: connections)
    monkeypatch.setattr(society_routes, "_runtime", runtime)
    host.app.state.cli_registry = SimpleNamespace(
        catalog=lambda: {"demo": spec}, refresh_status=refresh_status,
        auth=lambda: CliAuthManager.__new__(CliAuthManager),
    )
    api, keyless = f"/api/custom-apis/{API['id']}", {"definition": API | {"auth": {"mode": "none"}}}
    with_key = {"definition": API, "credential": "demo-key-123456"}
    assert host.client.put(api, json=with_key).json()["has_credential"] is True
    answer = host.client.put(api, json=keyless)
    assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, str(host.kept))
    assert host.client.put(api, json=with_key).status_code == 200
    for method, route in (
        ("DELETE", api),
        ("DELETE", api),  # again: there is nothing left to do
        ("DELETE", "/api/computers/c1"),
        ("DELETE", "/api/computers/pairing/servers/s1"),
        ("DELETE", "/api/trust/vault/secrets/GH_TOKEN"),
        ("DELETE", "/api/trust/vault/logins/shop"),
        ("DELETE", "/api/society/agents/ada/credentials/GH_TOKEN"),
        ("DELETE", "/api/society/agents/ada/logins/shop"),
        ("DELETE", "/api/computers/cloud/hetzner/token"),
        ("DELETE", "/api/marketplace/publish/identity"),
        ("POST", "/api/channels/slack/disconnect"),
        ("POST", "/api/clis/demo/disconnect"),
    ):
        answer = host.client.request(method, route)
        assert answer.status_code == 200, (route, answer.text)
        assert answer.json()["unreadable_copy"] == str(host.kept), route
    tool = RequestCredentialTool(SimpleNamespace(), "ada", session_id="s")
    forgotten = asyncio.run(tool.execute({"env": "JOB_TOKEN", "forget": True}, None))
    assert str(host.kept) in forgotten.output["note"]
    assert b"demo-key" not in host.kept.with_name("credentials.json").read_bytes()
    for agent in (owner, "ada"):
        assert vault.list(agent) == vault.list_logins(agent) == []


def test_a_store_in_use_that_cannot_change_is_named_and_stops_nothing(
    host: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The keys are still in it, so the answer stays a failure; everything else is done."""
    TokenStore().save("telegram", Tokens(access="BOT"))
    on_telegram_connected("BOT", 42)
    github = marketplace_routes.load_catalog().by_id("github")
    install_plugin_spec(github.model_copy(update={"id": "todo-fox", "source": "community"}))
    TokenStore().save("todo-fox", Tokens(access="A" * 2300))
    cfg.set_secret("hetzner_api_token", "T")
    cfg.set_secret("slack_app_token", "S")
    api = f"/api/custom-apis/{API['id']}"
    host.client.put(api, json={"definition": API, "credential": "demo-key-123456"})
    vault = credentials.CredentialVault(tmp_path / "vault")
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    vault.store(trust_routes._owner_vault()[1], "GH_TOKEN", "ghx_0123456789abcdef")
    live, real_open = str(host.kept.with_name("credentials.json")), os.open

    def full(path: str | Path, *args: int, **kwargs: int) -> int:
        if str(path).startswith(live):
            raise OSError(28, "No space left on device", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(cfg.credential_file.os, "open", full)
    answer = host.client.put(api, json={"definition": API | {"auth": {"mode": "none"}}})
    assert answer.status_code == 503
    assert answer.json()["detail"].startswith("Saved, but") and _names(answer, live)
    assert host.client.get("/api/custom-apis").json()[0]["definition"]["auth"]["mode"] == "none"
    for route in (
        "/api/marketplace/plugins/telegram", "/api/secrets/gemini_api_key",
        "/api/control/secrets/gemini_api_key", "/api/computers/cloud/hetzner/token",
        "/api/trust/vault/secrets/GH_TOKEN", api, "/api/channels/slack/disconnect",
    ):
        method = "POST" if route.endswith("/disconnect") else "DELETE"
        answer = host.client.request(method, route)
        assert (answer.is_error, _names(answer, live)) == (True, True), (route, answer.text)
    assert cfg.load_config().integrations.telegram.enabled is False
    assert cfg.load_config().integrations.slack.enabled is False
    assert host.events == [("SecretConfigured", "gemini_api_key", "delete")] * 2
    answer = host.client.delete("/api/marketplace/community/plugins/todo-fox")
    assert (answer.status_code, live in answer.json()["token_kept"]) == (200, True)
    assert marketplace_routes.load_catalog().by_id("todo-fox") is None


def test_a_key_that_could_not_be_saved_is_not_called_saved(
    host: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The store refuses already while it clears the pieces of an interrupted write."""
    api = f"/api/custom-apis/{API['id']}"
    first = {"definition": API, "credential": "A" * 2300}
    assert host.client.put(api, json=first).status_code == 200
    for piece, value in (("extent", "2"), ("0", "half")):
        assert cfg.set_secret(f"plugin_custom-api-{API['id']}_tokens__b1_{piece}", value)
    live, real_open = str(host.kept.with_name("credentials.json")), os.open

    def full(path: str | Path, *args: int, **kwargs: int) -> int:
        if str(path).startswith(live):
            raise OSError(28, "No space left on device", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(cfg.credential_file.os, "open", full)
    second = {"definition": API | {"name": "Other"}, "credential": "B" * 2300}
    answer = host.client.put(api, json=second)
    assert answer.status_code == 503
    assert answer.json()["detail"].startswith("Nothing was saved") and _names(answer, live)
    assert host.client.get("/api/custom-apis").json()[0]["definition"]["name"] == "Demo"
    assert TokenStore().load(f"custom-api-{API['id']}").access == "A" * 2300


def _hold(patch: pytest.MonkeyPatch, live: Path) -> None:
    """Another program has the file: this account may read it, just not now."""
    real_read = Path.read_bytes

    def held(self: Path) -> bytes:
        if self == live:
            raise PermissionError(13, "in use", str(self))
        return real_read(self)

    os.utime(live, ns=(1, 1))  # not what the app read last
    patch.setattr(Path, "read_bytes", held)


class _LockedStore(keyring.backend.KeyringBackend):
    """An OS store that answers while ``locked`` is not set."""

    priority = 5  # type: ignore[assignment]

    def __init__(self) -> None:
        self.held: dict[tuple[str, str], str] = {}
        self.locked = False

    def _open(self) -> dict[tuple[str, str], str]:
        if self.locked:
            raise OSError("the collection is locked")
        return self.held

    def get_password(self, service: str, username: str) -> str | None:
        return self._open().get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._open()[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        if self._open().pop((service, username), None) is None:
            raise keyring.errors.PasswordDeleteError("not found")


@pytest.mark.parametrize("trouble", ["held file", "locked OS store"])
@pytest.mark.parametrize(
    ("agent", "route"),
    [("", "/api/trust/vault/logins/shop"), ("ada", "/api/society/agents/ada/logins/shop")],
)
def test_a_login_stays_listed_until_its_password_is_gone(
    host: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    trouble: str, agent: str, route: str,
) -> None:
    vault = credentials.CredentialVault(tmp_path / "vault")
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    monkeypatch.setattr(credentials, "vault_for", lambda _data_dir: vault)

    async def resolve(agent_id: str) -> SimpleNamespace:
        return SimpleNamespace(agent_id=agent_id)

    async def runtime(_request: object) -> SimpleNamespace:
        return SimpleNamespace(roster=SimpleNamespace(resolve=resolve), data_dir=tmp_path)

    monkeypatch.setattr(society_routes, "_runtime", runtime)
    agent = agent or trust_routes._owner_vault()[1]
    live, store = host.kept.with_name("credentials.json"), _LockedStore()
    host.kept.unlink()
    if trouble != "held file":
        monkeypatch.setattr(keyring.core, "_keyring_backend", store)
        monkeypatch.setattr(cfg, "_FILE_BACKEND_ACTIVE", False)
    vault.store_login(agent, "shop", "me", "password-1", url="https://shop.example")
    slot = vault._login_slot(agent, "shop", "password")
    with monkeypatch.context() as away:
        if trouble == "held file":
            _hold(away, live)
        store.locked = True
        cfg.clear_config_cache()
        answer = host.client.delete(route)
        named = str(live) if trouble == "held file" else credential_file.OS_STORE
        assert (answer.is_error, _names(answer, named)) == (True, True), answer.text
    store.locked = False
    credential_file.clear_cache()
    assert [login.key for login in vault.list_logins(agent)] == ["shop"]
    assert host.client.delete(route).status_code == 200
    assert vault.list_logins(agent) == []
    assert cfg.get_secret(slot) is None
    assert slot not in live.read_text(encoding="utf-8") and not store.held


def test_a_kept_sign_in_never_reaches_the_next_plugin_of_that_name(
    host: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its plugin was removed while another program had the file, which then looks empty."""
    github = marketplace_routes.load_catalog().by_id("github")
    fox = github.model_copy(update={"id": "todo-fox", "source": "community"})
    other = fox.model_copy(update={"publisher": "somebody-else"})
    install_plugin_spec(fox)
    TokenStore().save("todo-fox", Tokens(access="CANARY"))
    with monkeypatch.context() as away:
        _hold(away, host.kept.with_name("credentials.json"))
        cfg.clear_config_cache()
        answer = host.client.delete("/api/marketplace/community/plugins/todo-fox")
        assert answer.json()["token_kept"] and answer.json()["removed"]
        with pytest.raises(RuntimeError, match=r"credentials\.json did not let"):
            install_plugin_spec(other)
        assert marketplace_routes.load_catalog().by_id("todo-fox") is None
        install_plugin_spec(other.model_copy(update={"id": "new-fox"}))  # nobody had this name
    credential_file.clear_cache()
    assert TokenStore().load("todo-fox").access == "CANARY"
    install_plugin_spec(other)
    assert TokenStore().load("todo-fox") is None


def test_a_name_changes_hands_beside_a_damaged_file(host: SimpleNamespace) -> None:
    """The copy in it is no sign-in the app can read, so it holds up no install."""
    github = marketplace_routes.load_catalog().by_id("github")
    fox = github.model_copy(update={"id": "todo-fox", "source": "community"})
    install_plugin_spec(fox)
    TokenStore().save("todo-fox", Tokens(access="CANARY"))
    install_plugin_spec(fox.model_copy(update={"publisher": "somebody-else"}))
    assert marketplace_routes.load_catalog().by_id("todo-fox").publisher == "somebody-else"
    assert TokenStore().load("todo-fox") is None


def test_a_dead_publisher_sign_in_ends_beside_a_damaged_file(
    host: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def none(*_args: object) -> None: ...

    async def refused(_tokens: Tokens) -> Tokens:
        raise RuntimeError("revoked")

    TokenStore().save(PUBLISHER_TOKEN_ID, Tokens(access="P"))
    monkeypatch.setattr(publish, "fetch_identity", none)
    monkeypatch.setattr(publish, "make_device_handler", lambda: SimpleNamespace(refresh=refused))
    assert asyncio.run(publish.current_identity()) == {"signed_in": False}
    assert TokenStore().load(PUBLISHER_TOKEN_ID) is None


def test_a_token_is_saved_over_an_interrupted_write_beside_a_damaged_file(
    host: SimpleNamespace,
) -> None:
    TokenStore().save("todo-fox", Tokens(access="A" * 2300))
    for piece, value in (("extent", "2"), ("0", "half")):
        assert cfg.set_secret(f"plugin_todo-fox_tokens__b1_{piece}", value)
    TokenStore().save("todo-fox", Tokens(access="B" * 2300))
    assert TokenStore().load("todo-fox").access == "B" * 2300


def test_a_refused_save_names_the_file_and_offers_to_delete_it(
    host: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, real = tmp_path / "data" / "credentials.json", Path.read_bytes
    before = live.read_bytes()

    def held(self: Path) -> bytes:
        if self == live and live.exists() and real(self) == before:
            raise PermissionError(13, "in use", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", held)
    route = "/api/settings/unreadable-credentials"
    for method, save in (("POST", "/api/secrets/"), ("PUT", "/api/control/secrets/")):
        answer = host.client.request(method, f"{save}groq_api_key", json={"value": "gsk_1234567"})
        assert (answer.status_code, str(live) in answer.json()["detail"]) == (500, True)
    assert real(live) == before
    assert host.client.get(route).json() == {"unreadable_copy": str(live)}
    assert host.client.delete(route, params={"file": str(live)}).status_code == 200
    assert host.client.get(route).json() == {"unreadable_copy": None}
    answer = host.client.post("/api/secrets/groq_api_key", json={"value": "gsk_1234567"})
    assert (answer.status_code, cfg.get_secret("groq_api_key")) == (200, "gsk_1234567")


@pytest.mark.parametrize("trouble", ["damaged", "another account's"])
def test_a_healthy_file_in_use_is_never_named_or_deleted(
    host: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trouble: str
) -> None:
    """Also after a key was deleted while that file could not be read."""
    host.kept.unlink()
    vault = credentials.CredentialVault(tmp_path / "vault")
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    owner = trust_routes._owner_vault()[1]
    vault.store(owner, "DOOR_PIN", "ghx_0123456789abcdef")
    live, delete = host.kept.with_name("credentials.json"), "/api/settings/unreadable-credentials"
    whole, real_read, real_access = live.read_bytes(), Path.read_bytes, os.access

    def denied(self: Path) -> bytes:
        if self == live:
            raise PermissionError(13, "denied", str(self))
        return real_read(self)

    with monkeypatch.context() as foreign:
        if trouble == "damaged":
            live.write_bytes(whole[:-1])
        else:
            os.utime(live, ns=(1, 1))  # not what the app read last
            foreign.setattr(Path, "read_bytes", denied)
            foreign.setattr(os, "access", lambda p, mode: p != live and real_access(p, mode))
        for route in ("/api/secrets/gemini_api_key", "/api/trust/vault/secrets/DOOR_PIN"):
            answer = host.client.delete(route)
            assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, str(live))
    if trouble == "damaged":  # the app's own advice, then every key is entered again
        assert host.client.delete(delete, params={"file": str(live)}).status_code == 200
        assert cfg.set_secret("gemini_api_key", "X")
    assert cfg.set_secret("openai_api_key", "O")
    for env in ("DOOR_PIN", "OTHER"):
        vault.store(owner, env, "ghx_0123456789abcdef")
    answer = host.client.delete("/api/trust/vault/secrets/OTHER")
    assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, None)
    assert host.client.delete(delete, params={"file": str(live)}).status_code == 409
    assert len(json.loads(live.read_bytes())) == 3


def test_the_named_file_can_be_deleted_in_the_app(host: SimpleNamespace) -> None:
    route = "/api/settings/unreadable-credentials"
    live = host.kept.with_name("credentials.json")
    for other in (live, Path(__file__)):
        assert host.client.delete(route, params={"file": str(other)}).status_code == 409
        assert other.exists()
    live.write_bytes(b"{damaged")  # two of them: one after the other, the live one first
    answer = host.client.delete(route, params={"file": str(live)})
    assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, str(host.kept))
    answer = host.client.delete(route, params={"file": str(host.kept)})
    assert (answer.status_code, answer.json()["unreadable_copy"]) == (200, None)
    assert cfg.set_secret("gemini_api_key", "X") and cfg.delete_secret("gemini_api_key")


def test_what_a_held_file_may_hold_is_hidden_not_shown(
    host: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A vault that cannot read its values does not take them for lost."""
    value, real = "ghx_0123456789abcdef", Path.read_bytes
    credentials.CredentialVault(tmp_path / "vault").store("ada", "DOOR_PIN", value)
    live = host.kept.with_name("credentials.json")

    def held(self: Path) -> bytes:
        if self == live:
            raise PermissionError(13, "in use", str(self))
        return real(self)

    started = credentials.CredentialVault(tmp_path / "vault")
    with monkeypatch.context() as busy:
        busy.setattr(Path, "read_bytes", held)
        cfg.clear_config_cache()
        with pytest.raises(credentials.CredentialError, match="DOOR_PIN cannot be read"):
            started.redact("ada", f"it says {value}")
    credential_file.clear_cache()
    now = credentials.time.monotonic() + 60
    monkeypatch.setattr(credentials.time, "monotonic", lambda: now)
    assert started.redact("ada", f"it says {value}") == "it says [credential DOOR_PIN]"
