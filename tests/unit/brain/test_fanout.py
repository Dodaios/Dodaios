"""Unit tests for multi-engine fan-out service and POST /api/brain/fanout route."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.brain.fanout import (
    FanOutTarget,
    classify_destination_locality,
    run_fanout,
)
from dodaios.ui.web.brain_fanout_routes import router as brain_fanout_router


def test_classify_destination_locality_uses_real_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    assert classify_destination_locality("ollama") == "local"
    assert classify_destination_locality("openai") == "remote"
    assert classify_destination_locality("claude-api") == "remote"
    assert classify_destination_locality("unknown-cloud") == "remote"

    # Remote OLLAMA_HOST makes ollama honestly remote.
    monkeypatch.setenv("OLLAMA_HOST", "http://10.0.0.42:11434")
    assert classify_destination_locality("ollama") == "remote"

    # Explicit loopback base_url override makes a provider local.
    fake_cfg = SimpleNamespace(
        team_proxy=SimpleNamespace(enabled=False, url="", local_providers=()),
        brain=SimpleNamespace(
            providers={
                "local-openai": SimpleNamespace(base_url="http://127.0.0.1:1234/v1"),
                "openai": SimpleNamespace(base_url="http://localhost:4000/v1"),
            }
        ),
    )
    assert classify_destination_locality("local-openai", config=fake_cfg) == "local"
    assert classify_destination_locality("openai", config=fake_cfg) == "local"


@pytest.mark.asyncio
async def test_run_fanout_executes_concurrently_with_summary() -> None:
    seen: list[str] = []

    async def fake_caller(target: FanOutTarget, prompt: str) -> str:
        seen.append(target.provider)
        await asyncio.sleep(0.08)
        return f"Answer from {target.provider} ({target.model or 'default'}) for: {prompt}"

    targets = [
        FanOutTarget(provider="openai", model="gpt-5.4"),
        FanOutTarget(provider="gemini", model="gemini-4-carbon"),
        FanOutTarget(provider="claude-api", model="claude-sonnet-5-5"),
    ]
    t0 = time.monotonic()
    result = await run_fanout("Compare approaches", targets, engine_caller=fake_caller)
    elapsed = time.monotonic() - t0

    assert elapsed < 0.22  # concurrent (~0.08s), not sequential (~0.24s)
    assert len(result.answers) == 3
    assert result.succeeded_count == 3
    assert result.blocked_count == 0
    assert [a.provider for a in result.answers] == ["openai", "gemini", "claude-api"]
    assert result.summary is not None
    assert "Completed 3/3 engines" in result.summary


@pytest.mark.asyncio
async def test_run_fanout_local_only_blocks_remote_without_calling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    called: list[str] = []

    async def fake_caller(target: FanOutTarget, _prompt: str) -> str:
        called.append(target.provider)
        return f"local reply from {target.provider}"

    targets = [
        FanOutTarget(provider="ollama", model="llama3.2"),
        FanOutTarget(provider="openai", model="gpt-5.4"),
    ]
    result = await run_fanout(
        "Private prompt",
        targets,
        local_only=True,
        engine_caller=fake_caller,
    )

    assert called == ["ollama"]
    assert result.succeeded_count == 1
    assert result.blocked_count == 1
    assert result.answers[0].status == "ok"
    assert result.answers[0].locality == "local"
    assert result.answers[1].status == "blocked"
    assert result.answers[1].locality == "remote"


@pytest.mark.asyncio
async def test_run_fanout_per_engine_timeout_and_cancellation_cleanup() -> None:
    cancelled_children = 0

    async def slow_or_fast(target: FanOutTarget, _prompt: str) -> str:
        nonlocal cancelled_children
        if target.provider == "slow":
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled_children += 1
                raise
        return "quick answer"

    # Per-engine timeout isolates the slow engine without failing the fast one.
    result = await run_fanout(
        "Hello",
        [FanOutTarget("fast"), FanOutTarget("slow")],
        timeout_s=1.0,
        engine_caller=slow_or_fast,
    )
    assert result.answers[0].status == "ok"
    assert result.answers[1].status == "timeout"

    # Outer cancellation cancels child tasks cleanly.
    cancelled_children = 0

    async def all_slow(_target: FanOutTarget, _prompt: str) -> str:
        nonlocal cancelled_children
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            cancelled_children += 1
            raise
        return "never"

    outer = asyncio.create_task(
        run_fanout(
            "Cancel me",
            [FanOutTarget("a"), FanOutTarget("b")],
            timeout_s=5.0,
            engine_caller=all_slow,
        )
    )
    await asyncio.sleep(0.05)
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    assert cancelled_children == 2


@pytest.mark.asyncio
async def test_run_fanout_validates_bounds() -> None:
    async def noop(_t: FanOutTarget, _p: str) -> str:
        return "ok"

    with pytest.raises(ValueError, match="between 2 and 4"):
        await run_fanout("hi", [FanOutTarget("openai")], engine_caller=noop)
    with pytest.raises(ValueError, match="between 2 and 4"):
        await run_fanout(
            "hi",
            [FanOutTarget(f"p{i}") for i in range(5)],
            engine_caller=noop,
        )
    with pytest.raises(ValueError, match="Prompt must not be empty"):
        await run_fanout("   ", [FanOutTarget("a"), FanOutTarget("b")], engine_caller=noop)


def test_post_brain_fanout_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    app = FastAPI()
    app.include_router(brain_fanout_router)

    async def stub_caller(target: FanOutTarget, prompt: str) -> str:
        return f"{target.provider}: {prompt}"

    app.state.fanout_engine_caller = stub_caller
    client = TestClient(app)

    resp = client.post(
        "/api/brain/fanout",
        json={
            "prompt": "Explain CAP theorem",
            "targets": [
                {"provider": "ollama", "model": "qwen3"},
                {"provider": "openai", "model": "gpt-5.4"},
            ],
            "local_only": True,
            "timeout_s": 5.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["succeeded_count"] == 1
    assert body["blocked_count"] == 1
    assert body["answers"][0]["status"] == "ok"
    assert body["answers"][1]["status"] == "blocked"

    # Reject > 4 engines via strict schema validation.
    too_many = client.post(
        "/api/brain/fanout",
        json={
            "prompt": "Too many",
            "targets": [{"provider": f"p{i}"} for i in range(5)],
        },
    )
    assert too_many.status_code == 422
