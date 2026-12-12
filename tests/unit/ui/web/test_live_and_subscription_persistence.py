"""Regression tests for Live profile, Gemini subscription health, and subscription logout routes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.brain import provider_health_ledger as ledger
from dodaios.brain import provider_test as pt
from dodaios.core import google_access
from dodaios.core.config import BrainTierConfig
from dodaios.core.events import SecretConfigured
from dodaios.core.live_config import LiveConfig
from dodaios.ui.web import (
    agent_accounts_routes,
    antigravity_routes,
    claude_routes,
    grok_build_routes,
    live_routes,
    provider_routes,
)
from dodaios.ui.web.provider_spec import get_spec


class _Bus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


def test_save_live_profile_preserves_fallbacks_emits_event_and_clears_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    app.include_router(live_routes.router)
    bus = _Bus()
    app.state.bus = bus
    app.state._section_health_cache = ("stale", 0.0, None)
    app.state.config = SimpleNamespace(
        live=LiveConfig(auth_mode="chatgpt_subscription", configured=True),
        brain=SimpleNamespace(
            realtime=BrainTierConfig(
                provider="gemini-live",
                model="stale-model",
                fallback_provider="grok-realtime",
                fallback_provider_2="vertex-live",
            ),
            worker=None,
        ),
    )

    store = ledger.ProviderHealthLedger(None)
    ledger.set_ledger(store)
    store.record("openai-live", ledger.MODALITY_REALTIME, pt.BAD_KEY)
    store.record("gemini-live", ledger.MODALITY_REALTIME, pt.UNREACHABLE)

    saved: list[dict[str, Any]] = []
    monkeypatch.setattr("dodaios.core.config_writer.set_live_profile", lambda v: saved.append(v))
    monkeypatch.setattr(
        "dodaios.speech.call_warmup.schedule_selected_transport_warm", lambda _c: None
    )

    try:
        with TestClient(app) as client:
            resp = client.put(
                "/api/live/profile",
                json={
                    "auth_mode": "api_key",
                    "voice": "gleam",
                    "backend_model": "gpt-6-luna",
                    "configured": True,
                },
            )
        assert resp.status_code == 200
        assert saved
        assert app.state.config.brain.realtime.provider == "openai-live"
        assert app.state.config.brain.realtime.fallback_provider == "grok-realtime"
        assert app.state.config.brain.realtime.fallback_provider_2 == "vertex-live"
        assert app.state._section_health_cache is None
        assert any(
            isinstance(e, SecretConfigured) and e.key == "brain.realtime.provider"
            for e in bus.events
        )
        # Auth mode changed -> even credential failures on openai-live are cleared;
        # transient outcome on previous provider gemini-live is cleared too.
        assert store.effective("openai-live", ledger.MODALITY_REALTIME) is None
        assert store.effective("gemini-live", ledger.MODALITY_REALTIME) is None
    finally:
        ledger.set_ledger(None)


def test_realtime_switch_clears_stale_model_and_access_mode_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    app.include_router(provider_routes.router)
    app.state.config = SimpleNamespace(
        google=SimpleNamespace(live_access="api_key"),
        brain=SimpleNamespace(
            realtime=BrainTierConfig(provider="openai-live-subscription", model="gpt-live-1-codex"),
            providers={},
        ),
    )
    store = ledger.ProviderHealthLedger(None)
    ledger.set_ledger(store)
    store.record("gemini-live", ledger.MODALITY_REALTIME, pt.BAD_KEY)

    async def _fake_verify(_spec: Any, _body: Any, _req: Any) -> str:
        return ""

    monkeypatch.setattr(provider_routes, "_verify_realtime_access", _fake_verify)
    monkeypatch.setattr(google_access, "set_google_live_access", lambda _mode: None)
    monkeypatch.setattr(provider_routes, "_realtime_provider_requires_offer", lambda _p: False)
    monkeypatch.setattr(
        "dodaios.ui.web.voice_runtime.reconnect_realtime", lambda _r, reason="": False
    )

    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/realtime/switch",
                json={"provider": "gemini-live", "gemini_access": "subscription", "persist": True},
            )
        assert resp.status_code == 200
        assert app.state.config.google.live_access == "subscription"
        assert app.state.config.brain.realtime.provider == "gemini-live"
        assert app.state.config.brain.realtime.model == ""
        assert store.effective("gemini-live", ledger.MODALITY_REALTIME) is None
    finally:
        ledger.set_ledger(None)


def test_gemini_live_subscription_reports_configured_and_healthy_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = get_spec("gemini-live")
    assert spec is not None
    cfg = SimpleNamespace(
        google=SimpleNamespace(live_access="subscription"),
        brain=SimpleNamespace(realtime=SimpleNamespace(provider="gemini-live"), providers={}),
        live=LiveConfig(),
    )
    monkeypatch.setattr(google_access, "client_path", lambda: "/usr/bin/agy")
    monkeypatch.setattr(provider_routes, "_is_credential_present", lambda _s, _b=None: False)
    monkeypatch.setattr(provider_routes.cfg_mod, "get_secret", lambda _k, _e=None: None)
    monkeypatch.setattr(provider_routes.cfg_mod, "get_provider_secret", lambda _a: None)

    from dodaios.ui.web.realtime_switch_access import google_live_subscription_ready

    store = ledger.ProviderHealthLedger(None)
    ledger.set_ledger(store)
    try:
        payload = provider_routes._spec_to_payload(
            spec,
            active_brain=None,
            active_tts=None,
            active_stt=None,
            active_realtime="gemini-live",
            google_live_subscription_ready=google_live_subscription_ready(cfg),
        )
        assert payload["configured"] is True
        assert payload["secrets_effective"] == {"realtime_gemini_api_key": False}

        health = asyncio.run(
            provider_routes._tier_section_health(
                cfg, spec, modality=ledger.MODALITY_REALTIME
            )
        )
        assert health.status == "ok"
        assert health.reason == "connected"

        # Without the Google client binary, subscription mode reports not configured.
        monkeypatch.setattr(google_access, "client_path", lambda: None)
        missing_health = asyncio.run(
            provider_routes._tier_section_health(
                cfg, spec, modality=ledger.MODALITY_REALTIME
            )
        )
        assert missing_health.status == "needs_setup"
        assert missing_health.reason == "not_configured"
    finally:
        ledger.set_ledger(None)


def test_section_health_fingerprint_tracks_google_and_live_auth_modes() -> None:
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    subjects = {key: None for key in provider_routes._SECTION_HEALTH_KEYS}
    cfg_a = SimpleNamespace(
        google=SimpleNamespace(live_access="api_key"),
        live=LiveConfig(auth_mode="api_key", subscription_account_id=""),
    )
    cfg_b = SimpleNamespace(
        google=SimpleNamespace(live_access="subscription"),
        live=LiveConfig(auth_mode="api_key", subscription_account_id=""),
    )
    cfg_c = SimpleNamespace(
        google=SimpleNamespace(live_access="subscription"),
        live=LiveConfig(auth_mode="chatgpt_subscription", subscription_account_id="codex:work"),
    )
    fp_a = provider_routes._section_health_fingerprint(req, cfg_a, subjects)
    fp_b = provider_routes._section_health_fingerprint(req, cfg_b, subjects)
    fp_c = provider_routes._section_health_fingerprint(req, cfg_c, subjects)
    assert fp_a != fp_b
    assert fp_b != fp_c


def test_subscription_logout_and_account_switch_invalidate_section_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    app.include_router(provider_routes.router)
    app.include_router(claude_routes.router)
    app.include_router(antigravity_routes.router)
    app.include_router(grok_build_routes.router)
    app.include_router(agent_accounts_routes.router)

    fake_status = SimpleNamespace(installed=True)

    class _FakeAuth:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def status(self) -> Any:
            return fake_status

        def logout_blocking(self) -> tuple[bool, str]:
            return True, ""

    monkeypatch.setattr(provider_routes, "CodexAuthService", _FakeAuth)
    monkeypatch.setattr(provider_routes.background_policy, "forget", lambda _p: None)
    monkeypatch.setattr(claude_routes, "_service", lambda: _FakeAuth())
    monkeypatch.setattr(claude_routes.background_policy, "forget", lambda _p: None)
    monkeypatch.setattr(antigravity_routes, "GoogleCliAuthService", _FakeAuth)
    monkeypatch.setattr(antigravity_routes.background_policy, "forget", lambda _p: None)
    monkeypatch.setattr(grok_build_routes, "GrokBuildAuthService", _FakeAuth)
    monkeypatch.setattr(grok_build_routes.background_policy, "forget", lambda _p: None)

    fake_account = SimpleNamespace(id="codex:two", label="Work")
    monkeypatch.setattr(agent_accounts_routes, "platforms", lambda: ("codex",))
    monkeypatch.setattr(
        agent_accounts_routes.agent_accounts, "set_active", lambda _p, _id: fake_account
    )
    monkeypatch.setattr(
        agent_accounts_routes.agent_accounts,
        "delete_account",
        lambda _id, remove_files=False: fake_account,
    )
    monkeypatch.setattr(
        agent_accounts_routes, "_collect", lambda *, bypass_cache=False: {"platforms": []}
    )

    with TestClient(app) as client:
        for method, path, body in (
            ("POST", "/api/codex/logout", None),
            ("POST", "/api/claude/logout", None),
            ("POST", "/api/antigravity/logout", None),
            ("POST", "/api/grok-build/logout", None),
            ("PUT", "/api/agent-accounts/active", {"platform": "codex", "account_id": "codex:two"}),
            ("DELETE", "/api/agent-accounts/codex:two", None),
        ):
            app.state._section_health_cache = ("cached", 1.0, None)
            resp = client.request(method, path, json=body)
            assert resp.status_code == 200, f"{method} {path} failed: {resp.text}"
            assert app.state._section_health_cache is None, f"{method} {path} did not clear cache"
