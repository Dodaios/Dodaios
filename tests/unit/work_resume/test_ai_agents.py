"""The agent picker for AI front lines: the person picks the agent, the app the model."""

from __future__ import annotations

import types
from typing import Any

import pytest

from dodaios.work_resume import ai_agents
from dodaios.work_resume.service import WorkResumeService
from dodaios.work_resume.store import WorkResumeStore


def _config(**models: str) -> Any:
    providers = {name: types.SimpleNamespace(model=model) for name, model in models.items()}
    return types.SimpleNamespace(brain=types.SimpleNamespace(providers=providers))


def test_subscription_runs_on_its_fast_model_even_when_the_person_picked_a_flagship():
    config = _config(**{"claude-cli": "opus", "codex": "gpt-6-sol"})
    assert ai_agents.fast_model(config, "claude-cli", "subscription") == "haiku"
    assert ai_agents.fast_model(config, "codex", "subscription_or_api") == "gpt-6-luna"


def test_api_provider_runs_on_its_router_tier_model():
    from dodaios.brain.manager import get_tier_default_model

    config = _config(**{"claude-api": "claude-opus-5-5"})
    expected = get_tier_default_model("router", "claude-api")
    assert expected
    assert ai_agents.fast_model(config, "claude-api", "api") == expected


def test_local_model_is_the_persons_own_choice():
    assert ai_agents.fast_model(_config(ollama="qwen3.5:4b"), "ollama", "local") == "qwen3.5:4b"
    assert ai_agents.fast_model(_config(), "ollama", "local") == ai_agents.CLI_DEFAULT_MODEL


def test_unknown_subscription_falls_back_to_its_cli_default():
    assert ai_agents.fast_model(_config(), "some-new-cli", "subscription") == "default"


def _service_with_agents(monkeypatch: pytest.MonkeyPatch, agents: list[dict[str, Any]]):
    from dodaios.work_resume import service as svc_mod

    monkeypatch.setattr(svc_mod, "summary_agents", lambda state: agents)
    service = WorkResumeService(lambda: None)
    service._store = WorkResumeStore(":memory:")  # noqa: SLF001
    return service


_CLAUDE = {
    "id": "claude-cli",
    "label": "Claude",
    "model": "haiku",
    "billing": "included",
    "subscription": True,
}


def test_choosing_an_agent_stores_its_fast_model_and_cost(monkeypatch):
    service = _service_with_agents(monkeypatch, [_CLAUDE])
    settings = service.set_ai_front_lines(True, "claude-cli")["ai_front_lines"]
    assert settings == {
        "enabled": True,
        "provider": "claude-cli",
        "model": "haiku",
        "billing": "included",
    }


def test_an_agent_that_is_not_connected_is_refused(monkeypatch):
    service = _service_with_agents(monkeypatch, [_CLAUDE])
    with pytest.raises(ValueError):
        service.set_ai_front_lines(True, "codex")
    assert service.settings()["ai_front_lines"]["enabled"] is False


def test_turning_off_keeps_the_chosen_agent_for_next_time(monkeypatch):
    service = _service_with_agents(monkeypatch, [_CLAUDE])
    service.set_ai_front_lines(True, "claude-cli")
    service.set_ai_front_lines(False)
    again = service.set_ai_front_lines(True)["ai_front_lines"]
    assert (again["provider"], again["model"]) == ("claude-cli", "haiku")


def test_subscription_brain_is_built_in_structured_mode(monkeypatch):
    built: dict[str, Any] = {}

    class FakeRegistry:
        def instantiate(self, name: str, **kwargs: Any) -> str:
            built.update(name=name, **kwargs)
            return "brain"

    monkeypatch.setattr(ai_agents, "_brains", lambda: FakeRegistry())
    monkeypatch.setattr(ai_agents, "_is_subscription", lambda provider: True)
    brain, budget = ai_agents.summary_brain("claude-cli", "haiku")
    assert brain == "brain"
    assert built["name"] == "claude-cli"
    assert built["model"] == "haiku"
    assert built["structured_prompts"] is True
    assert budget > ai_agents.API_TIMEOUT_S
