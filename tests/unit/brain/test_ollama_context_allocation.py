"""Use model capacity by default and retain explicit user/request limits."""

import pytest

from dodaios.core.config import OllamaModelOptions
from dodaios.core.protocols import BrainRequest
from dodaios.plugins.brain.ollama import OllamaBrain


async def test_ollama_really_allocates_the_advertised_context(monkeypatch):
    from dodaios.brain import ollama_profiles

    configured = OllamaModelOptions(temperature=0.2)
    brain = OllamaBrain(model="m")
    other = OllamaBrain(model="m")
    monkeypatch.setattr(brain, "_model_options", lambda model: configured)
    monkeypatch.setattr(brain, "_resolve_root", lambda: "http://local.invalid")
    seen = []

    async def profile(root, model, options, *, headers=None):
        seen.append(options)
        return "prepared-profile"

    monkeypatch.setattr(ollama_profiles, "ensure_profile", profile)
    # This is the already resolved limit; the resolver preserves user limits.
    brain.set_context_window(131072)
    model, _ = await brain._apply_model_options("m", BrainRequest(messages=()))
    assert model == "prepared-profile"
    assert seen[0].num_ctx == brain.context_window == 131072
    assert seen[0].temperature == 0.2
    assert configured.num_ctx is None  # no mutation of saved settings
    assert other._requested_context_window is None


async def test_a_new_user_limit_is_not_overwritten_by_an_older_plan(monkeypatch):
    brain = OllamaBrain(model="m")
    brain.set_context_window(131072)
    monkeypatch.setattr(brain, "_model_options", lambda model: OllamaModelOptions(num_ctx=16384))
    with pytest.raises(RuntimeError, match="context changed"):
        await brain._apply_model_options("m", BrainRequest(messages=()))


async def test_ollama_does_not_silently_serve_a_smaller_context(monkeypatch):
    from dodaios.brain import ollama_profiles

    brain = OllamaBrain(model="m")
    brain.set_context_window(131072)
    monkeypatch.setattr(brain, "_model_options", lambda model: None)
    monkeypatch.setattr(brain, "_resolve_root", lambda: "http://local.invalid")

    async def fail(*args):
        raise RuntimeError("provider-private-body")

    monkeypatch.setattr(ollama_profiles, "ensure_profile", fail)
    with pytest.raises(RuntimeError, match="Could not prepare") as caught:
        await brain._apply_model_options("m", BrainRequest(messages=()))
    assert "private" not in str(caught.value)
