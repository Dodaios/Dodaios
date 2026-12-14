"""Free discovery, credential boundaries and snapshots for actual Live calls."""

from __future__ import annotations

import json
from functools import partial
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import config
from dodaios.core.live_config import SUBSCRIPTION_LIVE, LiveConfig
from dodaios.i18n.catalog import t
from dodaios.live import model_freshness as live
from dodaios.live.config import build_session_config, validate_live_config
from dodaios.live.subscription_auth import (
    SubscriptionAuth,
    SubscriptionAuthError,
    SubscriptionCredentials,
)
from dodaios.live.subscription_voice_status import identity
from dodaios.plugins.realtime.openai_live import OpenAILiveProvider
from dodaios.realtime import factory
from dodaios.ui.web import live_routes
from tests.fakes.fake_subscription_live_wire import FakeSubscriptionLiveWire

_API = "auto:gpt-live-1.1+gpt-6.1-sol"
_PLAN = f"auto:{SUBSCRIPTION_LIVE}+gpt-6.2-astra"


@pytest.fixture
def wire(monkeypatch):
    state = SimpleNamespace(
        now=10.0,
        status=200,
        seen=[],
        ids=["gpt-live-1.1", "gpt-6.1-sol", "gpt-6.3-astra", "gpt-6-luna"],
    )
    for name in ("_catalogs", "_attempts", "_used"):
        monkeypatch.setattr(live, name, {})
    monkeypatch.setattr(live, "time", SimpleNamespace(monotonic=lambda: state.now))
    monkeypatch.setattr(config, "get_secret_any", lambda slots: "project-key")

    async def serve(request):
        state.seen.append((str(request.url), request.method, request.headers.get("authorization")))
        if state.status == 0:
            raise httpx.ConnectError("private response")
        return httpx.Response(state.status, json={"data": [{"id": name} for name in state.ids]})

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(serve))
    )
    return state


def _config(**kwargs):
    return SimpleNamespace(
        brain=SimpleNamespace(providers={}, realtime=SimpleNamespace(provider="openai-live")),
        live=LiveConfig(configured=True, **kwargs),
        voice=SimpleNamespace(),
        ui=SimpleNamespace(language="de"),
    )


def _call(cfg):
    return factory.build_realtime_session(
        cfg=cfg,
        bus=None,
        send_json=None,
        send_binary=None,
        session_id="case",
    )


async def test_real_factory_snapshots_newer_pair_for_next_call_only(monkeypatch, wire):
    cfg = _config(backend_model=_API, auth_mode="chatgpt_subscription")
    monkeypatch.setattr(
        factory, "_provider_candidates", lambda *a, **k: [OpenAILiveProvider(api_key="project-key")]
    )
    await live.warm_models(cfg, OpenAILiveProvider)
    first = _call(cfg)
    assert first._config.live.backend_model == "gpt-6.1-sol"
    wire.ids.append("gpt-6.2-sol")
    await live.warm_models(cfg, OpenAILiveProvider)
    assert len(wire.seen) == 1
    wire.now += live._TTL
    await live.warm_models(cfg, OpenAILiveProvider)
    second = _call(cfg)
    assert second._config.live.backend_model == "gpt-6.2-sol"
    assert first._config.live.backend_model == "gpt-6.1-sol"
    assert cfg.live.backend_model == _API
    payload = build_session_config(second._config.live, language="en", tools=[])
    assert payload["model"] == "gpt-live-1.1"
    assert payload["delegation"]["responses"]["model"] == "gpt-6.2-sol"
    assert wire.seen == [("https://api.openai.com/v1/models", "GET", "Bearer project-key")] * 2
    assert "project-key" not in repr(live._catalogs)


async def test_simulated_new_versions_and_permissions(monkeypatch, wire):
    cfg = _config(backend_model=_API)
    wire.ids += ["gpt-live-1.9", "gpt-live-1.10", "gpt-6.10-sol", "gpt-6.9-sol"]

    async def verified(ids, **kwargs):
        # Trusted model-card results. The wire and parser have separate tests.
        return {key: ("medium",) for key in ids}

    monkeypatch.setattr(live, "verified_models", verified)
    await live.warm_models(cfg, OpenAILiveProvider)
    result = live.session_profile(cfg.live, key="project-key")
    assert (result.model, result.backend_model) == ("gpt-live-1.10", "gpt-6.10-sol")
    assert live.session_profile(cfg.live, key="different").backend_model == ""
    wire.ids.remove("gpt-6.10-sol")
    await live.refresh(key="project-key", force=True)
    for _ in range(2):
        with pytest.raises(ValueError, match="thinking model"):
            validate_live_config(live.session_profile(cfg.live, key="project-key"))
        wire.now += live._TTL


async def test_stale_catalog_never_promotes_or_crosses_a_price_class(wire):
    cfg = _config(backend_model=_API)
    wire.ids.append("gpt-6.2-sol")
    await live.refresh(key="project-key")
    wire.now += live._TTL
    wire.status = 0
    assert await live.refresh(key="project-key") is None
    assert live.session_profile(cfg.live, key="project-key").backend_model == "gpt-6.1-sol"
    assert await live.refresh(key="project-key") is None
    assert len(wire.seen) == 2  # retry backoff
    wire.status = 200
    await live.refresh(key="project-key", force=True)
    assert live.session_profile(cfg.live, key="project-key").backend_model == "gpt-6.2-sol"
    wire.now += live._TTL
    assert live.session_profile(cfg.live, key="project-key").backend_model == "gpt-6.2-sol"


@pytest.mark.parametrize("status", [401, 403])
async def test_authoritative_refusal_stops_before_billing(status, wire):
    cfg = _config(backend_model=_API)
    await live.refresh(key="project-key")
    wire.status = status
    await live.refresh(key="project-key", force=True)
    with pytest.raises(ValueError, match="thinking model"):
        validate_live_config(live.session_profile(cfg.live, key="project-key"))


@pytest.mark.parametrize("model", ["gpt-live-1", "gpt-live-1.1", "custom-pinned"])
async def test_explicit_choices_require_no_discovery(model, wire):
    cfg = _config(model=model, backend_model="gpt-6-luna")
    await live.warm_models(cfg, OpenAILiveProvider)
    assert live.session_profile(cfg.live, key="project-key") == cfg.live
    assert not wire.seen


async def test_login_specific_tools_efforts_and_exact_webrtc_contract(monkeypatch, wire):
    from dodaios.plugins.realtime.openai_subscription_live import OpenAISubscriptionLiveProvider

    async def plan(account):
        assert account == "home"
        return [
            {"id": "gpt-6.2-astra", "efforts": ["high"]},
            {"id": "gpt-6.3-astra", "efforts": ["medium"]},
            {"id": "gpt-6.2-sol", "efforts": ["high"]},
            {"id": "gpt-live-1.1", "efforts": ["high"]},
        ], identity("remote", "plan")

    monkeypatch.setattr(live, "_plan_models", plan)
    cfg = _config(
        auth_mode="chatgpt_subscription",
        subscription_account_id="home",
        backend_model="api-only",
        subscription_backend_model=_PLAN,
    )
    await live.warm_models(cfg, OpenAISubscriptionLiveProvider)
    assert not wire.seen
    transport = FakeSubscriptionLiveWire()
    provider = transport.provider()
    auth = SubscriptionAuth("home")
    provider.subscription_auth = auth
    monkeypatch.setattr(factory, "_provider_candidates", lambda *a, **k: [provider])
    session = _call(cfg)
    profile = session._config.live
    assert profile.for_session().model == SUBSCRIPTION_LIVE
    assert profile.for_session().backend_model == "gpt-6.3-astra"
    assert session._tool_model_selection.model == "gpt-6.3-astra"
    assert session._tool_model_selection.brain_override is not None
    assert auth.expected_catalog_identity == identity("remote", "plan")
    with pytest.raises(SubscriptionAuthError, match="plan changed"):
        auth._pin_identity(SubscriptionCredentials("token", "remote", "different"))
    high = cfg.live.model_copy(update={"subscription_reasoning_effort": "high"})
    assert live.session_profile(high, auth=auth).backend_model == "gpt-6.2-astra"
    await session._reasoning.aclose()
    await auth.aclose()


@pytest.mark.parametrize("model", ["gpt-live-1-codex", SUBSCRIPTION_LIVE])
async def test_legacy_and_current_wire_models_remain_endpoint_pinned(model):
    transport = FakeSubscriptionLiveWire()
    connection = await transport.provider().open_session(transport.config(model=model))
    payload = json.loads(transport.requests[0].content)["session"]
    assert payload["model"] == model
    assert payload["delegation"] == {"type": "client"}
    await connection.close()


def test_picker_offers_capable_pairs_and_refuses_unavailable_controls(monkeypatch, wire):
    app = FastAPI()
    app.include_router(live_routes.router)
    app.state.config = cfg = _config(model="gpt-live-1", backend_model="gpt-6-luna")
    writes = []
    monkeypatch.setattr("dodaios.core.config_writer.set_live_profile", writes.append)
    monkeypatch.setattr(
        "dodaios.speech.call_warmup.schedule_selected_transport_warm", lambda _: None
    )
    with TestClient(app) as client:
        opts = client.get("/api/live/options").json()
        assert opts["automatic_available"]
        assert [row["id"] for row in opts["models"][:3]] == [
            "auto:gpt-live-1.1+gpt-6.3-astra",
            _API,
            "auto:gpt-live-1.1+gpt-6-luna",
        ]
        assert opts["models"][0]["label"].startswith(t("live_model.automatic", "de"))
        assert cfg.live.model == "gpt-live-1" and cfg.live.backend_model == "gpt-6-luna"
        save = client.put("/api/live/profile", json={"configured": True, "backend_model": _API})
        assert save.status_code == 200 and save.json()["applies"] == "next_call"
        assert cfg.brain.realtime.model == "gpt-live-1.1"
        assert cfg.live.backend_model == _API
        wire.now += live._TTL
        wire.ids = ["gpt-realtime-2.1", "gpt-live-1.1-codex", "gpt-6.3-astra"]
        opts = client.get("/api/live/options").json()
        assert not opts["automatic_available"]
        assert opts["models"][0]["id"] == _API
        assert client.put("/api/live/profile", json=cfg.live.model_dump()).status_code == 409
        assert len(writes) == 1


async def test_active_account_alias_cannot_mix_accounts(monkeypatch, wire):
    from dodaios import agent_accounts

    cfg = _config(auth_mode="chatgpt_subscription", subscription_backend_model=_PLAN)
    current = SimpleNamespace(id="home")
    monkeypatch.setattr(agent_accounts, "active_account", lambda _: current)

    async def plan(account):
        if account == "denied":
            raise PermissionError
        return [{"id": "gpt-6.3-astra", "efforts": ["medium"]}], identity(account, "plan")

    monkeypatch.setattr(live, "_plan_models", plan)
    for selected in ("home", "other"):
        await live.refresh(account=selected, follow_active=True, force=True)
        auth = SimpleNamespace()
        assert live.session_profile(cfg.live, auth=auth).backend_model == "gpt-6.3-astra"
        assert auth.expected_catalog_identity == identity("home", "plan")
    current.id = "denied"
    await live.refresh(account="denied", follow_active=True, force=True)
    assert live.session_profile(cfg.live, auth=auth).backend_model == ""
    assert wire.seen == []


def test_native_catalog_applies_only_to_an_unpinned_instance(monkeypatch):
    from dodaios.live import google_model_catalog
    from dodaios.plugins.realtime.gemini_live import GeminiLiveProvider, VertexLiveProvider

    cfg = _config()
    monkeypatch.setattr(google_model_catalog, "latest_google_model", lambda _: "gemini-4.9-live")
    first = factory._provider_with_key("gemini-live", GeminiLiveProvider, cfg, "test")
    assert first.default_model == "gemini-4.9-live"
    cfg.brain.providers["gemini-live"] = SimpleNamespace(model="gemini-3.8-live")
    second = factory._provider_with_key("gemini-live", GeminiLiveProvider, cfg, "test")
    assert second.default_model == "gemini-4-live"
    assert first.default_model == "gemini-4.9-live"
    assert VertexLiveProvider.default_model == "gemini-3.8-live"


@pytest.mark.parametrize("subscription", [True, False])
async def test_default_is_available_sol_only_for_an_empty_profile(subscription, wire):
    wire.ids += ["gpt-6.2-sol"]
    profile = LiveConfig(auth_mode="chatgpt_subscription" if subscription else "api_key")
    eligible = await live.verified_models(set(wire.ids))
    catalog = live.Catalog("verified", wire.now, (), eligible, subscription)
    assert catalog.default_thinking_model(profile) == "gpt-6.2-sol"
    field = "subscription_backend_model" if subscription else "backend_model"
    for pinned in ("gpt-6.1-sol", "gpt-6-luna", "gpt-6.3-astra", "custom", _PLAN):
        assert not catalog.default_thinking_model(profile.model_copy(update={field: pinned}))
    eligible.pop("gpt-6.2-sol")
    assert catalog.default_thinking_model(profile) == "gpt-6.1-sol"
    eligible.pop("gpt-6.1-sol")
    assert not catalog.default_thinking_model(profile)
    eligible["gpt-6.2-sol"] = ("high",)
    assert not catalog.default_thinking_model(profile)
    wire.now += live._TTL
    assert not catalog.default_thinking_model(profile)


def test_user_pins_roundtrip_through_profile_writer_and_restart(tmp_path, monkeypatch, wire):
    from dodaios.core import config_writer

    path = tmp_path / "jarvis.toml"
    path.write_text("[brain]\n", encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    baseline.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config_writer, "_config_soll_path", lambda: baseline)  # i18n-allow
    profile = LiveConfig(
        configured=True,
        auth_mode="chatgpt_subscription",
        model="gpt-live-1",
        backend_model="gpt-6-luna",
        subscription_backend_model="gpt-6.1-sol",
        subscription_model=SUBSCRIPTION_LIVE,
    )
    config_writer.set_live_profile(profile.model_dump(), path=path)
    for _ in range(2):
        config.clear_config_cache()
        loaded = config.load_config(path)
        plan = live.session_profile(loaded.live)
        assert plan.backend_model == "gpt-6.1-sol"
        assert plan.model == SUBSCRIPTION_LIVE
        api = live.session_profile(loaded.live.model_copy(update={"auth_mode": "api_key"}))
        assert (api.model, api.backend_model) == ("gpt-live-1", "gpt-6-luna")
        assert loaded.live == profile
    assert not wire.seen


async def test_automatic_sol_roundtrip_reloads_on_same_login(tmp_path, monkeypatch, wire):
    from dodaios.core import config_writer

    async def plan(account):
        assert account == ""
        return [{"id": name, "efforts": ["medium"]} for name in wire.ids], identity("home", "plan")

    monkeypatch.setattr(live, "_plan_models", plan)
    path = tmp_path / "jarvis.toml"
    path.write_text("[brain]\n", encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    baseline.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(config_writer, "_config_soll_path", lambda: baseline)  # i18n-allow
    selection = f"auto:{SUBSCRIPTION_LIVE}+gpt-6.1-sol"
    profile = LiveConfig(
        configured=True,
        auth_mode="chatgpt_subscription",
        subscription_voice="cove",
        backend_model="gpt-6-luna",
        subscription_backend_model=selection,
    )
    assert await live.can_select(profile, existing=False)
    config_writer.set_live_profile(profile.model_dump(), path=path)
    config.clear_config_cache()
    loaded = config.load_config(path)
    assert loaded.live == profile
    assert loaded.brain.realtime.model == SUBSCRIPTION_LIVE
    wire.ids.append("gpt-6.2-sol")
    await live.refresh(account="", force=True)
    actual = live.session_profile(loaded.live, auth=SimpleNamespace())
    assert (actual.model, actual.backend_model) == (SUBSCRIPTION_LIVE, "gpt-6.2-sol")
    assert actual.voice == "cove" and actual.reasoning_effort == "medium"
    assert loaded.live.subscription_backend_model == selection


def test_catalog_credential_tags_only_match_the_same_process_and_service(monkeypatch):
    from dodaios.live import catalog_identity as tags

    key = "test-credential"
    first = tags.credential_tag("openai-live", key)
    assert first == tags.credential_tag("openai-live", key)
    assert first != tags.credential_tag("gemini-live", key)
    assert first != tags.credential_tag("openai-live", key + "-rotated")
    monkeypatch.setattr(tags, "_PROCESS_KEY", bytes(32))
    assert first != tags.credential_tag("openai-live", key)
