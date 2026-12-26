"""Exercise the Agents Test button and typed chat down to the provider wire."""

from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import agent_provider_prefs
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain import model_catalog
from dodaios.brain.manager import BrainManager
from dodaios.core import config, runtime_refs
from dodaios.core.bus import EventBus
from dodaios.ui.web import agent_chat_routes, provider_routes
from tests.fakes.fake_secret_store import FakeSecretStore

NIM = "moonshotai/kimi-k3.1-pro"
RETIRED = "nvidia/nemotron-3-super-120b-a12b"
FREE = "nvidia/nemotron-3-ultra-550b-a55b:free"
DEPRECATED = "Functionality cannot be invoked: DEPRECATED function cannot be invoked"


class Gateway:
    def __init__(self):
        self.models = []
        self.calls = []
        self.gets = 0
        self.offline = False

    def respond(self, request):
        assert request.url.host in {"integrate.api.nvidia.com", "openrouter.ai"}
        if request.method == "GET":
            assert request.url.path.endswith("/models")
            self.gets += 1
            if self.offline:
                raise httpx.ConnectError("offline")
            return httpx.Response(
                200, json={"data": [{"id": m} if isinstance(m, str) else m for m in self.models]}
            )
        assert request.url.path.endswith("/chat/completions")
        model = json.loads(request.content)["model"]
        self.calls.append((request.url.host, model))
        if model == RETIRED:
            return httpx.Response(
                410,
                json={
                    "error": {
                        "message": (
                            f"The model '{model}' has reached its end of life "
                            "and is no longer available."
                        )
                    }
                },
            )
        if model == FREE:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": "Provider returned error",
                        "metadata": {"provider_name": "Nvidia", "raw": DEPRECATED},
                    }
                },
            )
        chunk = {"choices": [{"index": 0, "delta": {"content": "pong"}}]}
        return httpx.Response(
            200,
            text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
            headers={"content-type": "text/event-stream"},
        )


@pytest.fixture
def app(tmp_path, monkeypatch):
    gateway = Gateway()
    store = FakeSecretStore()
    for provider in ("openrouter", "nvidia"):
        store.set(f"{provider}_api_key", "synthetic-test-key")
    monkeypatch.setattr(config, "get_secret", lambda slot, *args, **kw: store.get(slot))
    monkeypatch.setattr(agent_provider_prefs, "_path", lambda: tmp_path / "prefs.json")
    monkeypatch.setattr(agent_provider_prefs, "_cache", None)
    catalog = model_catalog.ModelCatalog(tmp_path / "catalog.json")
    monkeypatch.setattr(model_catalog, "_shared_catalog", catalog)

    async def send(_self, request):
        return await httpx.MockTransport(gateway.respond).handle_async_request(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    cfg = config.JarvisConfig()
    app = FastAPI()
    app.include_router(provider_routes.router)
    app.include_router(agent_chat_routes.router)
    app.state.config = cfg
    app.state.brain = BrainManager(config=cfg, bus=EventBus())
    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: app.state.brain)
    app.state.agent_chat = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    with TestClient(app) as client:
        yield client, gateway, cfg
    app.state.agent_chat.store.close()


def test_listed_openrouter_model_can_fail_upstream_without_a_paid_retry(app):
    client, gateway, cfg = app
    gateway.models = ["vendor/paid", FREE]
    models = client.get("/api/providers/openrouter/models").json()
    assert models["source"] == "live"
    assert models["current_model"] == FREE
    result = client.post("/api/providers/openrouter/test").json()
    assert gateway.calls == [("openrouter.ai", FREE)]
    assert result["status"] == "model_unavailable"
    assert result["model"] == FREE
    assert "400" in result["detail"] and "Nvidia" in result["detail"]
    assert "DEPRECATED" in result["detail"]
    assert not cfg.brain.providers


def test_nim_retired_pin_stays_explicit_and_chat_pick_still_answers(app):
    client, gateway, cfg = app
    gateway.models = [RETIRED, NIM]
    cfg.brain.providers["nvidia"] = config.BrainProviderConfig(model=RETIRED)
    models = client.get("/api/providers/nvidia/models").json()
    assert [m["id"] for m in models["models"]] == [NIM]
    assert models["current_model"] == RETIRED
    result = client.post("/api/providers/nvidia/test").json()
    assert result["status"] == "model_unavailable"
    assert result["model"] == RETIRED
    assert "410" in result["detail"] and "end of life" in result["detail"]
    send_chat(client, "nvidia", NIM)
    assert gateway.calls == [("integrate.api.nvidia.com", mid) for mid in (RETIRED, NIM)]
    assert cfg.brain.providers["nvidia"].model == RETIRED


def send_chat(client, provider, model):
    chat = client.post(
        "/api/agent-chat/sessions",
        json={
            "surface": "jarvis",
            "provider": provider,
            "model": model,
        },
    )
    assert chat.status_code == 201, chat.text
    sid = chat.json()["session_id"]
    answer = client.post(f"/api/agent-chat/sessions/{sid}/messages", json={"text": "Hi"})
    assert answer.status_code == 202, answer.text
    service = client.app.state.agent_chat
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        events = service.store.list_events(sid)
        if any(e["kind"] == "turn_finished" for e in events):
            break
        time.sleep(0.02)
    assert any(e["kind"] == "assistant_text" and e["payload"]["text"] == "pong" for e in events), (
        events
    )


def test_openrouter_implicit_pick_uses_visible_free_catalog_on_test_and_chat(app):
    client, gateway, cfg = app
    gateway.models = [
        FREE,
        "vendor/paid",
        "second:free",
        "embedding:free",
        {"id": "conflict:free", "pricing": {"prompt": "0.1", "completion": "0"}},
    ]
    agent_provider_prefs.save(agent_provider_prefs.parse({"hidden_models": {"openrouter": [FREE]}}))
    models = client.get("/api/providers/openrouter/models").json()
    assert models["current_model"] == "second:free"
    assert not gateway.calls
    result = client.post("/api/providers/openrouter/test").json()
    assert (result["status"], result["model"]) == ("ok", "second:free")
    assert gateway.gets == 1
    send_chat(client, "openrouter", "")
    assert gateway.calls == [("openrouter.ai", "second:free")] * 2
    assert not cfg.brain.providers


@pytest.mark.parametrize("provider", ["nvidia", "openrouter"])
def test_no_implicit_charge_when_unpriced_or_offline(app, provider):
    client, gateway, cfg = app
    gateway.models = [NIM, "paid", {"id": "alias", "name": "misleading (free)"}]
    url = f"/api/providers/{provider}"
    assert client.get(url + "/models").json()["current_model"] == ""
    skipped = client.post(url + "/test").json()
    assert skipped["status"] == "model_unavailable"
    assert not skipped["integration_ok"] and not skipped["model"]
    gateway.offline = True
    model_catalog.shared_catalog()._ttl_seconds = 0
    assert client.get(url + "/models").json()["source"] == "cache"
    assert client.post(url + "/test").json()["status"] == "model_unavailable"
    assert not gateway.calls
    picked = client.put(url + "/model", json={"model": NIM, "persist": False}).json()
    assert picked["probe"]["status"] == "ok"
    result = client.post(url + "/test").json()
    assert (result["model"], result["status"]) == (NIM, "ok")
    assert [m for _, m in gateway.calls] == [NIM, NIM]
    assert cfg.brain.providers[provider].model == NIM


@pytest.mark.parametrize("expired", [True, False])
def test_stale_free_listing_cannot_authorize_an_implicit_request(app, expired):
    client, gateway, cfg = app
    gateway.models = [FREE]
    assert client.get("/api/providers/openrouter/models").json()["source"] == "live"
    gateway.offline = True
    if expired:
        model_catalog.shared_catalog()._ttl_seconds = 0
    else:
        refresh = client.get("/api/providers/openrouter/models?refresh=true").json()
        assert refresh["source"] == "cache" and not refresh["current_model"]
    result = client.post("/api/providers/openrouter/test").json()
    assert result["status"] == "model_unavailable"
    assert not gateway.calls
    cfg.brain.router = config.BrainTierConfig(provider="openrouter", model="my/private-alias")
    assert client.post("/api/providers/openrouter/test").json()["model"] == "my/private-alias"
    assert gateway.calls == [("openrouter.ai", "my/private-alias")]


def test_nim_boot_and_disk_cache_do_not_turn_a_default_into_a_pin(app, tmp_path, monkeypatch):
    client, gateway, cfg = app
    cfg.brain.providers["nvidia"] = config.BrainProviderConfig()
    cfg.brain.providers["openrouter"] = config.BrainProviderConfig(model="my:free")
    cfg.brain.router = config.BrainTierConfig(provider="nvidia", fallback_provider="openrouter")
    brain = BrainManager.from_tier_config("router", config=cfg, bus=EventBus())
    client.app.state.brain = brain
    assert not brain._config.brain.providers["nvidia"].model
    assert brain._config.brain.providers["openrouter"].model == "my:free"
    gateway.models = [RETIRED, {"id": NIM, "pricing": {"prompt": "0", "completion": "0"}}]
    listed = client.get("/api/providers/nvidia/models").json()
    assert listed["current_model"] == NIM
    catalog = model_catalog.ModelCatalog(tmp_path / "catalog.json")
    monkeypatch.setattr(model_catalog, "_shared_catalog", catalog)
    gateway.offline = True
    cached = client.get("/api/providers/nvidia/models").json()
    assert cached["source"] == "cache"
    assert [m["id"] for m in cached["models"]] == [NIM]
    assert client.post("/api/providers/nvidia/test").json()["model"] == NIM
    send_chat(client, "nvidia", "")
    assert gateway.calls == [("integrate.api.nvidia.com", NIM)] * 2
    assert gateway.gets == 1


def test_unrelated_gateway_errors_keep_their_original_status():
    from dodaios.brain.provider_test import ERROR, NO_CREDITS, classify_provider_error

    assert classify_provider_error("HTTP 400 Nvidia invalid parameter") == ERROR
    assert classify_provider_error("HTTP 410 page gone") == ERROR
    assert classify_provider_error("HTTP 400 insufficient credits") == NO_CREDITS
