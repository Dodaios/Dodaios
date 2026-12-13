"""OpenRouterBrain forwards its per-model supports_vision flag to every stream call.

Regression guard for #6.8: OpenRouterBrain.__init__ resolves self.supports_vision
from the model catalog so text-only models drop images instead of HTTP 400ing,
but complete() previously omitted supports_vision=self.supports_vision on all
three stream_complete() calls.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

import dodaios.plugins.brain.openrouter as openrouter_mod
from dodaios.core.protocols import BrainDelta, BrainMessage, BrainRequest
from dodaios.plugins.brain.openrouter import OpenRouterBrain


def _make_brain(monkeypatch: pytest.MonkeyPatch, *, vision: bool) -> OpenRouterBrain:
    monkeypatch.setattr(
        "dodaios.brain.model_catalog.model_capabilities",
        lambda provider, model: {"vision": vision, "tools": True},
    )
    brain = OpenRouterBrain("vendor/model")
    monkeypatch.setattr(brain, "_ensure_client", lambda: object())
    return brain


@pytest.mark.asyncio
@pytest.mark.parametrize("vision", [False, True])
async def test_default_stream_path_forwards_supports_vision(
    monkeypatch: pytest.MonkeyPatch, vision: bool
) -> None:
    seen: list[bool | None] = []

    async def fake_stream_complete(
        client: Any,
        model: str,
        req: BrainRequest,
        *,
        supports_vision: bool | None = None,
        **_: Any,
    ) -> AsyncIterator[BrainDelta]:
        seen.append(supports_vision)
        yield BrainDelta(content="ok", finish_reason="stop")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream_complete)
    brain = _make_brain(monkeypatch, vision=vision)
    req = BrainRequest(messages=(BrainMessage(role="user", content="hello"),))

    deltas = [d async for d in brain.complete(req)]

    assert [d.content for d in deltas if d.content] == ["ok"]
    assert seen == [vision]


@pytest.mark.asyncio
async def test_reasoning_opt_out_and_retry_both_forward_supports_vision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[dict[str, Any] | None, bool | None]] = []

    async def fake_stream_complete(
        client: Any,
        model: str,
        req: BrainRequest,
        *,
        extra_body: dict[str, Any] | None = None,
        supports_vision: bool | None = None,
        **_: Any,
    ) -> AsyncIterator[BrainDelta]:
        seen.append((extra_body, supports_vision))
        if extra_body is not None:
            raise RuntimeError("400: unknown parameter 'reasoning'")
        yield BrainDelta(content="recovered", finish_reason="stop")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream_complete)
    brain = _make_brain(monkeypatch, vision=False)
    req = BrainRequest(
        messages=(BrainMessage(role="user", content="hello"),),
        reasoning_effort="none",
    )

    deltas = [d async for d in brain.complete(req)]

    assert [d.content for d in deltas if d.content] == ["recovered"]
    assert seen == [
        ({"reasoning": {"enabled": False}}, False),
        (None, False),
    ]
