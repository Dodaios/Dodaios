"""Unit tests for the subscription no-paid-API fallback guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.agent_chat import model_fallback as mf
from dodaios.agent_chat.catalog import API_KEY_ACCOUNT, SUBSCRIPTION_ACCOUNT
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain.seat_health import allows_fallback_transition


@pytest.mark.parametrize(
    "origin_runner",
    ["claude-cli", "codex-cli", "agy-cli", "devin-cli", "grok-cli", "kimi-cli"],
)
@pytest.mark.parametrize("target_runner", ["api", "brain"])
def test_guard_blocks_silent_subscription_to_paid_api_fallback(
    origin_runner: str, target_runner: str
) -> None:
    with pytest.raises(mf.PaidFallbackBlockedError) as exc_info:
        mf.guard_paid_fallback(
            origin_runner,
            target_runner,
            target_provider="claude-api",
        )
    err = exc_info.value
    assert err.origin_runner == origin_runner
    assert err.target_runner == target_runner
    assert err.target_provider == "claude-api"
    notice = err.to_notice()
    assert notice["kind"] == mf.PAID_FALLBACK_BLOCKED_KIND
    assert notice["origin_runner"] == origin_runner
    assert notice["target_provider"] == "claude-api"


def test_guard_permits_explicit_override_same_runner_and_local_targets() -> None:
    # Explicit opt-in permits paid API fallback.
    mf.guard_paid_fallback(
        "claude-cli", "api", target_provider="claude-api", allow_paid_fallback=True
    )
    # Same-runner subscription model fallback is always allowed.
    mf.guard_paid_fallback("claude-cli", "claude-cli", target_provider="claude-api")
    # Keyless local targets are never meter-billed paid APIs.
    mf.guard_paid_fallback("claude-cli", "api", target_provider="ollama")
    mf.guard_paid_fallback("codex-cli", "brain", target_provider="local-openai")
    # Non-subscription origin is unaffected.
    mf.guard_paid_fallback("api", "api", target_provider="openai")


def test_candidates_enforces_paid_fallback_guard() -> None:
    mf.reset()
    # Same-runner candidates work normally.
    assert mf.candidates("claude-cli", "claude-fable-5-2") == [
        "claude-opus-5-5",
        "claude-sonnet-5-5",
    ]
    # Crossing from subscription runner to paid API raises PaidFallbackBlockedError.
    with pytest.raises(mf.PaidFallbackBlockedError):
        mf.candidates(
            "claude-cli",
            "claude-fable-5-2",
            target_runner="api",
            target_provider="claude-api",
        )
    # Explicit allow_paid_fallback=True permits evaluation.
    assert mf.candidates(
        "claude-cli",
        "claude-fable-5-2",
        target_runner="api",
        target_provider="claude-api",
        allow_paid_fallback=True,
    ) == ["claude-opus-5-5", "claude-sonnet-5-5"]


def test_seat_health_allows_fallback_transition() -> None:
    assert not allows_fallback_transition(
        "claude-cli", "claude-api", origin_runner="claude-cli", target_runner="api"
    )
    assert not allows_fallback_transition(
        "openai-codex", "openai", origin_runner="codex-cli", target_runner="brain"
    )
    assert allows_fallback_transition(
        "claude-cli",
        "claude-api",
        origin_runner="claude-cli",
        target_runner="api",
        allow_paid_fallback=True,
    )
    assert allows_fallback_transition(
        "claude-cli", "ollama", origin_runner="claude-cli", target_runner="api"
    )
    assert allows_fallback_transition("openai", "gemini", origin_runner="api", target_runner="api")


@pytest.mark.asyncio
async def test_send_blocks_silent_paid_fallback_on_subscription_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import service as svc_mod

    store = AgentChatStore(tmp_path / "chat.db")
    svc = AgentChatService(store)
    session = store.create_session(
        provider="claude-api",
        model="claude-opus-5-5",
        effort="medium",
        surface="agent",
        account_id=SUBSCRIPTION_ACCOUNT,
        cwd=str(tmp_path),
    )

    api_called = False

    async def fake_run_api_turn(*_args: object, **_kwargs: object) -> None:
        nonlocal api_called
        api_called = True

    monkeypatch.setattr(svc_mod, "session_runner", lambda _s: "api")
    monkeypatch.setattr(svc_mod, "supports_api_runner", lambda _p: True)
    monkeypatch.setattr(svc_mod, "run_api_turn", fake_run_api_turn)

    with pytest.raises(mf.PaidFallbackBlockedError):
        await svc.send(session.session_id, "hello")

    assert not api_called
    events = store.list_events(session.session_id)
    notices = [e for e in events if e["kind"] == "notice"]
    assert any(
        (n.get("payload") or {}).get("kind") == mf.PAID_FALLBACK_BLOCKED_KIND for n in notices
    )

    # Explicit opt-in allows the send through.
    turn_id = await svc.send(session.session_id, "hello with consent", allow_paid_fallback=True)
    assert turn_id
    run = svc._running.get(session.session_id)
    if run and run.task:
        await run.task
    assert api_called


@pytest.mark.asyncio
async def test_send_permits_explicit_api_key_account_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import service as svc_mod

    store = AgentChatStore(tmp_path / "chat_apikey.db")
    svc = AgentChatService(store)
    session = store.create_session(
        provider="claude-api",
        model="claude-sonnet-5-5",
        effort="medium",
        surface="agent",
        account_id=API_KEY_ACCOUNT,
        cwd=str(tmp_path),
    )

    api_called = False

    async def fake_run_api_turn(*_args: object, **_kwargs: object) -> None:
        nonlocal api_called
        api_called = True

    monkeypatch.setattr(svc_mod, "session_runner", lambda _s: "api")
    monkeypatch.setattr(svc_mod, "supports_api_runner", lambda _p: True)
    monkeypatch.setattr(svc_mod, "run_api_turn", fake_run_api_turn)

    turn_id = await svc.send(session.session_id, "api key turn")
    assert turn_id
    run = svc._running.get(session.session_id)
    if run and run.task:
        await run.task
    assert api_called
