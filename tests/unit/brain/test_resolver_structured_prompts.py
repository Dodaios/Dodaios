"""Regression tests ensuring resolver.py passes structured_prompts=True for CLI brains."""
from __future__ import annotations

from typing import Any

import pytest

from dodaios.brain import resolver
from dodaios.core.config import BrainProviderConfig, BrainTierConfig, JarvisConfig


class _CliBrain:
    def __init__(self, model: str | None = None, structured_prompts: bool = False) -> None:
        self.model = model
        self.structured_prompts = structured_prompts


class _ApiBrain:
    def __init__(self, model: str | None = None) -> None:
        self.model = model


class _RegistryWithClasses:
    def __init__(self) -> None:
        self._classes: dict[str, type] = {
            "cli-sub": _CliBrain,
            "api-prov": _ApiBrain,
        }
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def available(self) -> list[str]:
        return list(self._classes)

    def get_class(self, name: str) -> type:
        return self._classes[name]

    def instantiate(self, name: str, **kwargs: Any) -> Any:
        self.calls.append((name, dict(kwargs)))
        return self._classes[name](**kwargs)


@pytest.fixture(autouse=True)
def _clean_resolver() -> Any:
    resolver._reset_for_tests()
    yield
    resolver._reset_for_tests()


def test_resolve_frontier_brain_sets_structured_prompts_for_cli_brains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _RegistryWithClasses()
    monkeypatch.setattr(resolver, "_get_registry", lambda: registry)
    monkeypatch.setattr(resolver, "_resolve_chain", lambda cfg: [("cli-sub", "deep-m")])

    brain = resolver.resolve_frontier_brain(JarvisConfig())

    assert isinstance(brain, _CliBrain)
    assert brain.structured_prompts is True
    assert registry.calls == [("cli-sub", {"model": "deep-m", "structured_prompts": True})]


def test_frontier_brain_candidates_sets_structured_prompts_only_for_cli_brains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _RegistryWithClasses()
    monkeypatch.setattr(resolver, "_get_registry", lambda: registry)
    monkeypatch.setattr(
        resolver,
        "_resolve_chain",
        lambda cfg: [("cli-sub", "deep-m"), ("api-prov", "api-m")],
    )

    brains = list(resolver.frontier_brain_candidates(JarvisConfig()))

    assert len(brains) == 2
    assert isinstance(brains[0], _CliBrain) and brains[0].structured_prompts is True
    assert isinstance(brains[1], _ApiBrain)
    assert registry.calls == [
        ("cli-sub", {"model": "deep-m", "structured_prompts": True}),
        ("api-prov", {"model": "api-m"}),
    ]


def test_resolve_quality_brain_sets_structured_prompts_for_cli_brains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _RegistryWithClasses()
    monkeypatch.setattr(resolver, "_get_registry", lambda: registry)
    monkeypatch.setattr(resolver, "_resolve_chain", lambda cfg: [("cli-sub", "deep-m")])

    brain = resolver.resolve_quality_brain(JarvisConfig())

    assert isinstance(brain, _CliBrain)
    assert brain.structured_prompts is True


def test_resolve_tool_model_brain_sets_structured_prompts_for_cli_brains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _RegistryWithClasses()
    monkeypatch.setattr(resolver, "_get_registry", lambda: registry)
    cfg = JarvisConfig()
    cfg.brain.tool_model = BrainTierConfig(provider="cli-sub")
    cfg.brain.providers["cli-sub"] = BrainProviderConfig(tool_model="deep-m")

    brain = resolver.resolve_tool_model_brain(cfg)

    assert isinstance(brain, _CliBrain)
    assert brain.structured_prompts is True
    assert registry.calls == [("cli-sub", {"model": "deep-m", "structured_prompts": True})]
