"""Unit tests for smart model selection modes and GET /api/agent-chat/smart-model."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.smart_model import (
    SMART_MODEL_MODES,
    is_valid_mode,
    normalize_mode,
    select_smart_model,
)
from dodaios.ui.web.agent_chat_routes import router as agent_chat_router


def test_mode_validation_and_normalization() -> None:
    assert SMART_MODEL_MODES == ("intelligent", "balanced", "fastest")
    assert is_valid_mode("INTELLIGENT")
    assert is_valid_mode("balanced")
    assert is_valid_mode("fastest")
    assert not is_valid_mode("turbo")
    assert normalize_mode("  Fastest ") == "fastest"
    assert normalize_mode("", default="balanced") == "balanced"
    with pytest.raises(ValueError, match="Unknown smart model mode"):
        normalize_mode("turbo")


def test_select_smart_model_distinguishes_modes_for_claude() -> None:
    models = [
        {
            "id": "claude-fable-5-2",
            "label": "Claude Fable 5.2",
            "efforts": ["low", "medium", "high", "max"],
        },
        {
            "id": "claude-opus-5-5",
            "label": "Claude Opus 5.5",
            "efforts": ["low", "medium", "high", "max"],
        },
        {
            "id": "claude-sonnet-5-5",
            "label": "Claude Sonnet 5.5",
            "efforts": ["low", "medium", "high"],
        },
        {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "efforts": []},
        {"id": "best", "label": "Best available", "note": "alias"},
    ]
    intelligent = select_smart_model(
        "claude-api", "intelligent", models=models, runner="claude-cli", respect_prefs=False
    )
    balanced = select_smart_model(
        "claude-api", "balanced", models=models, runner="claude-cli", respect_prefs=False
    )
    fastest = select_smart_model(
        "claude-api", "fastest", models=models, runner="claude-cli", respect_prefs=False
    )

    assert intelligent.model == "claude-fable-5-2"
    assert balanced.model == "claude-sonnet-5-5"
    assert fastest.model == "claude-haiku-5-5"
    assert intelligent.candidates_considered == 4  # alias skipped


def test_select_smart_model_works_across_multiple_providers_and_runners() -> None:
    # Gemini API
    gemini_fast = select_smart_model("gemini", "fastest", runner="api", respect_prefs=False)
    gemini_intel = select_smart_model("gemini", "intelligent", runner="api", respect_prefs=False)
    assert "flash" in gemini_fast.model or "hydrogen" in gemini_fast.model
    assert "neon" in gemini_intel.model or "pro" in gemini_intel.model

    # OpenCode live provider/model ids
    opencode_models = [
        {"id": "anthropic/claude-opus-5-5", "label": "claude-opus-5-5", "note": "anthropic"},
        {"id": "anthropic/claude-sonnet-5-5", "label": "claude-sonnet-5-5", "note": "anthropic"},
        {"id": "anthropic/claude-haiku-5-5", "label": "claude-haiku-5-5", "note": "anthropic"},
    ]
    oc_intel = select_smart_model(
        "opencode",
        "intelligent",
        models=opencode_models,
        runner="opencode-cli",
        respect_prefs=False,
    )
    oc_fast = select_smart_model(
        "opencode", "fastest", models=opencode_models, runner="opencode-cli", respect_prefs=False
    )
    assert oc_intel.model == "anthropic/claude-opus-5-5"
    assert oc_fast.model == "anthropic/claude-haiku-5-5"

    # Codex CLI fallback models
    codex_intel = select_smart_model(
        "openai-codex", "intelligent", runner="codex-cli", respect_prefs=False
    )
    codex_fast = select_smart_model(
        "openai-codex", "fastest", runner="codex-cli", respect_prefs=False
    )
    assert codex_intel.model
    assert codex_fast.model
    assert codex_intel.model != codex_fast.model


def test_select_smart_model_respects_exclusions_and_default_only_runner() -> None:
    models = [
        {"id": "claude-fable-5-2", "label": "Claude Fable 5.2"},
        {"id": "claude-opus-5-5", "label": "Claude Opus 5.5"},
    ]
    pick = select_smart_model(
        "claude-api",
        "intelligent",
        models=models,
        runner="claude-cli",
        excluded={"claude-fable-5-2"},
        respect_prefs=False,
    )
    assert pick.model == "claude-opus-5-5"

    # Kimi CLI manages its own config.toml models (no static catalog)
    kimi_pick = select_smart_model(
        "kimi", "balanced", models=[], runner="kimi-cli", respect_prefs=False
    )
    assert kimi_pick.model == ""
    assert kimi_pick.source == "default"
    assert kimi_pick.candidates_considered == 0


def test_smart_model_endpoint_get_valid_and_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.ui.web import agent_chat_routes

    monkeypatch.setattr(agent_chat_routes, "resolve_runner", lambda pid, surface="agent": "api")
    app = FastAPI()
    app.include_router(agent_chat_router)
    client = TestClient(app)

    resp = client.get(
        "/api/agent-chat/smart-model", params={"provider": "openai", "mode": "fastest"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "openai"
    assert data["mode"] == "fastest"
    assert data["model"]
    assert data["candidates_considered"] >= 1

    bad_mode = client.get(
        "/api/agent-chat/smart-model", params={"provider": "openai", "mode": "bogus"}
    )
    assert bad_mode.status_code == 400

    bad_provider = client.get(
        "/api/agent-chat/smart-model",
        params={"provider": "nonexistent-provider", "mode": "balanced"},
    )
    assert bad_provider.status_code == 400
