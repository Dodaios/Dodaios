"""Unit tests for Lote 8.5: OpenRouter ZDR (data_collection='deny') and HTTP 429 fallback."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

import dodaios.plugins.brain.openrouter as openrouter_mod
from dodaios.core import config as cfg_mod
from dodaios.core.protocols import BrainDelta, BrainMessage, BrainRequest
from dodaios.plugins.brain.openrouter import DEFAULT_FREE_FALLBACK_MODELS, OpenRouterBrain


class _RateLimitError(RuntimeError):
    def __init__(self, message: str = "429 Too Many Requests", status_code: int = 429) -> None:
        super().__init__(message)
        self.status_code = status_code


def _req(*, reasoning_effort: Any = None) -> BrainRequest:
    return BrainRequest(
        messages=(BrainMessage(role="user", content="hello"),),
        reasoning_effort=reasoning_effort,
    )


def _patch_config(
    monkeypatch: pytest.MonkeyPatch,
    *,
    zdr: bool = False,
    fallbacks: list[str] | None = None,
) -> None:
    fake_cfg = SimpleNamespace(
        brain=SimpleNamespace(
            openrouter_zero_data_retention=zdr,
            openrouter_fallback_models=list(fallbacks or []),
        )
    )
    monkeypatch.setattr(cfg_mod, "load_config", lambda: fake_cfg)


def _brain(monkeypatch: pytest.MonkeyPatch, model: str = "x/model") -> OpenRouterBrain:
    brain = OpenRouterBrain(model)
    monkeypatch.setattr(brain, "_ensure_client", lambda: object())
    return brain


@pytest.mark.asyncio
async def test_zdr_attaches_provider_data_collection_deny_from_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_config(monkeypatch, zdr=True)
    seen: list[dict[str, Any] | None] = []

    async def fake_stream(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        seen.append(extra_body)
        yield BrainDelta(content="private ok")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream)
    brain = _brain(monkeypatch, "openai/gpt-5")

    deltas = [d async for d in brain.complete(_req())]
    assert seen == [{"provider": {"data_collection": "deny"}}]
    assert [d.content for d in deltas] == ["private ok"]


@pytest.mark.asyncio
async def test_zdr_merges_with_reasoning_and_survives_reasoning_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_config(monkeypatch, zdr=True)
    seen: list[dict[str, Any] | None] = []

    async def fake_stream(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        seen.append(extra_body)
        if extra_body and "reasoning" in extra_body:
            raise RuntimeError("400: unknown parameter 'reasoning'")
        yield BrainDelta(content="retried safely")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream)
    brain = _brain(monkeypatch, "google/gemini-3.5-flash")

    deltas = [d async for d in brain.complete(_req(reasoning_effort="none"))]
    assert seen == [
        {"reasoning": {"enabled": False}, "provider": {"data_collection": "deny"}},
        {"provider": {"data_collection": "deny"}},
    ]
    assert [d.content for d in deltas] == ["retried safely"]


@pytest.mark.asyncio
async def test_429_before_output_falls_back_through_configured_models_in_order(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _patch_config(
        monkeypatch,
        zdr=True,
        fallbacks=["vendor/backup-1", "vendor/backup-2"],
    )
    attempted: list[tuple[str, Any]] = []

    async def fake_stream(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        attempted.append((model, extra_body))
        if model in {"vendor/primary", "vendor/backup-1"}:
            raise _RateLimitError("rate limit exceeded")
        yield BrainDelta(content="from backup 2")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream)
    brain = _brain(monkeypatch, "vendor/primary")

    with caplog.at_level(logging.WARNING, logger="dodaios.plugins.brain.openrouter"):
        deltas = [d async for d in brain.complete(_req())]

    assert [m for m, _ in attempted] == ["vendor/primary", "vendor/backup-1", "vendor/backup-2"]
    assert all(eb == {"provider": {"data_collection": "deny"}} for _, eb in attempted)
    assert [d.content for d in deltas] == ["from backup 2"]
    assert "falling back to vendor/backup-1" in caplog.text
    assert "falling back to vendor/backup-2" in caplog.text


@pytest.mark.asyncio
async def test_free_model_uses_default_free_fallbacks_when_list_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_config(monkeypatch, zdr=False, fallbacks=[])
    attempted: list[str] = []

    async def fake_stream(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        attempted.append(model)
        if model == "nvidia/primary:free":
            raise _RateLimitError()
        yield BrainDelta(content=f"served by {model}")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream)
    brain = _brain(monkeypatch, "nvidia/primary:free")

    deltas = [d async for d in brain.complete(_req())]
    assert attempted == ["nvidia/primary:free", DEFAULT_FREE_FALLBACK_MODELS[0]]
    assert attempted[1].endswith(":free")
    assert [d.content for d in deltas] == [f"served by {DEFAULT_FREE_FALLBACK_MODELS[0]}"]


@pytest.mark.asyncio
async def test_free_model_never_silently_upgrades_to_paid_fallback(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _patch_config(
        monkeypatch,
        zdr=False,
        fallbacks=["anthropic/claude-opus-4.7", "meta-llama/safe:free"],
    )
    attempted: list[str] = []

    async def fake_stream(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        attempted.append(model)
        if model == "nvidia/primary:free":
            raise _RateLimitError()
        yield BrainDelta(content="still free")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream)
    brain = _brain(monkeypatch, "nvidia/primary:free")

    with caplog.at_level(logging.WARNING, logger="dodaios.plugins.brain.openrouter"):
        deltas = [d async for d in brain.complete(_req())]

    assert attempted == ["nvidia/primary:free", "meta-llama/safe:free"]
    assert "skipping paid fallback anthropic/claude-opus-4.7" in caplog.text
    assert [d.content for d in deltas] == ["still free"]


@pytest.mark.asyncio
async def test_429_after_output_delta_does_not_retry_mid_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_config(monkeypatch, fallbacks=["vendor/backup-1"])
    attempted: list[str] = []

    async def fake_stream(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        attempted.append(model)
        yield BrainDelta(content="partial chunk")
        raise _RateLimitError("429 mid-stream")

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_stream)
    brain = _brain(monkeypatch, "vendor/primary")

    received: list[str] = []
    with pytest.raises(_RateLimitError):
        async for delta in brain.complete(_req()):
            if delta.content:
                received.append(delta.content)

    assert received == ["partial chunk"]
    assert attempted == ["vendor/primary"]


@pytest.mark.asyncio
async def test_non_429_error_does_not_trigger_fallback_and_exhausted_429_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_config(monkeypatch, fallbacks=["vendor/backup-1"])
    attempted: list[str] = []

    async def fake_auth_error(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        attempted.append(model)
        raise RuntimeError("401 unauthorized")
        yield BrainDelta(content="never")  # pragma: no cover

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_auth_error)
    brain = _brain(monkeypatch, "vendor/primary")
    with pytest.raises(RuntimeError, match="401"):
        [d async for d in brain.complete(_req())]
    assert attempted == ["vendor/primary"]

    attempted.clear()

    async def fake_always_429(
        client: Any, model: str, req: BrainRequest, *, extra_body: Any = None, **_: Any
    ) -> AsyncIterator[BrainDelta]:
        attempted.append(model)
        raise _RateLimitError(f"429 on {model}")
        yield BrainDelta(content="never")  # pragma: no cover

    monkeypatch.setattr(openrouter_mod, "stream_complete", fake_always_429)
    with pytest.raises(_RateLimitError, match="vendor/backup-1"):
        [d async for d in brain.complete(_req())]
    assert attempted == ["vendor/primary", "vendor/backup-1"]
