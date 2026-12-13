"""LiteLLMBrain refreshes vision, tool, and context-window capabilities on lazy discovery.

Regression guard for #6.16: when LiteLLMBrain is constructed without an explicit
model, _resolve_model() discovers the first chat model lazily from /models and
must refresh supports_vision, supports_tools, and context_window for that model.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.plugins.brain.litellm import LiteLLMBrain


@pytest.mark.asyncio
async def test_lazy_resolve_model_refreshes_capabilities_and_context_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "dodaios.brain.model_catalog.model_capabilities",
        lambda provider, model: (
            {"vision": True, "tools": False}
            if (provider, model) == ("litellm", "gpt-4o-vision")
            else {"vision": None, "tools": None}
        ),
    )
    monkeypatch.setattr(
        "dodaios.brain.model_catalog.model_context_length",
        lambda provider, model: (
            128_000 if (provider, model) == ("litellm", "gpt-4o-vision") else None
        ),
    )
    monkeypatch.setattr(
        "dodaios.brain.local_context.known_window_for_model",
        lambda provider, model: None,
    )

    brain = LiteLLMBrain()
    assert brain.supports_vision is False
    assert brain.supports_tools is True
    assert brain.context_window == 32_768

    class _FakeModels:
        async def list(self) -> object:
            return SimpleNamespace(data=[SimpleNamespace(id="gpt-4o-vision")])

    client = SimpleNamespace(models=_FakeModels())
    resolved = await brain._resolve_model(client)

    assert resolved == "gpt-4o-vision"
    assert brain.supports_vision is True
    assert brain.supports_tools is False
    assert brain.can_call_tools() is False
    assert brain.context_window == 128_000


@pytest.mark.asyncio
async def test_lazy_resolve_model_prefers_observed_server_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "dodaios.brain.model_catalog.model_capabilities",
        lambda provider, model: {"vision": False, "tools": True},
    )
    monkeypatch.setattr(
        "dodaios.brain.model_catalog.model_context_length",
        lambda provider, model: 128_000,
    )
    monkeypatch.setattr(
        "dodaios.brain.local_context.known_window_for_model",
        lambda provider, model: (
            16_384 if (provider, model) == ("litellm", "local-qwen") else None
        ),
    )

    brain = LiteLLMBrain()

    class _FakeModels:
        async def list(self) -> object:
            return SimpleNamespace(data=[SimpleNamespace(id="local-qwen")])

    resolved = await brain._resolve_model(SimpleNamespace(models=_FakeModels()))

    assert resolved == "local-qwen"
    assert brain.context_window == 16_384
