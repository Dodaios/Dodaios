"""The model picker offers Claude's plan and API key only while each of them works."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios import claude_auth
from dodaios.agent_chat import model_access
from dodaios.core import config
from dodaios.ui.web import society_routes
from tests.fakes import fake_claude_cli


@pytest.fixture
def claude(monkeypatch, tmp_path):
    secrets: dict[str, str | None] = {"key": None}
    monkeypatch.setattr(config, "get_jarvis_agent_secret", lambda provider: None)
    monkeypatch.setattr(
        config,
        "resolve_provider_endpoint",
        lambda *args, **kwargs: SimpleNamespace(credential=secrets["key"]),
    )
    launcher = fake_claude_cli.install(tmp_path / "bin")
    monkeypatch.setattr(
        claude_auth.ClaudeAuthService, "_resolve_binary", lambda self: str(launcher)
    )
    default = tmp_path / "claude-default"
    default.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(default))
    claude_auth.clear_version_cache()
    yield SimpleNamespace(default=default, secrets=secrets)
    claude_auth.clear_version_cache()


def test_only_the_ways_that_work_are_offered(claude):
    assert model_access.access_choices() == {}

    claude_auth.clear_version_cache()
    fake_claude_cli.sign_in(claude.default, fake_claude_cli.SUBSCRIPTION)
    assert model_access.access_choices() == {"claude-api": ["subscription"]}

    claude.secrets["key"] = "sk-ant-api03-" + "fixture"
    assert model_access.access_choices() == {"claude-api": ["api", "subscription"]}


@pytest.mark.parametrize("state", [fake_claude_cli.LOGGED_OUT, fake_claude_cli.API_KEY])
def test_a_cli_without_a_plan_is_no_subscription(claude, state):
    fake_claude_cli.sign_in(claude.default, state)
    assert model_access.access_choices() == {}


def test_a_login_saved_in_the_key_slot_is_not_an_api_key(claude):
    claude.secrets["key"] = "sk-ant-oat01-" + "fixture"
    assert model_access.access_choices() == {}


def test_a_missing_cli_offers_the_key_alone(claude, monkeypatch):
    monkeypatch.setattr(claude_auth.ClaudeAuthService, "_resolve_binary", lambda self: None)
    claude.secrets["key"] = "sk-ant-api03-" + "fixture"
    assert model_access.access_choices() == {"claude-api": ["api"]}


def test_the_route_answers_without_the_society_running(monkeypatch):
    monkeypatch.setattr(model_access, "access_choices", lambda: {"claude-api": ["subscription"]})
    app = FastAPI()
    app.include_router(society_routes.router)
    reply = TestClient(app).get("/api/society/model-access", params={"refresh": True})
    assert reply.json() == {"access": {"claude-api": ["subscription"]}}
