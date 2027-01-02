"""Tests for automatic cross-provider failover across Agentic IDE coding threads."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import context_handover, dodaios_harness, runner_cli
from dodaios.agent_chat import model_fallback as mf
from dodaios.agent_chat import provider_failover as pf
from dodaios.agent_chat.runner_cli import turn as turn_mod


@dataclass
class _FakeWindow:
    kind: str
    percent: float
    resets_at: str | None = None


@dataclass
class _FakeUsage:
    status: str = "ok"
    source: str = "live"
    as_of: float | None = None
    windows: list[_FakeWindow] = field(default_factory=list)


@dataclass
class _FakeAccount:
    id: str
    platform: str
    label: str = "Main"


@dataclass
class _FakeSnapshot:
    account: _FakeAccount
    connected: bool = True
    mode: str = "subscription"


@dataclass
class _FakeSession:
    session_id: str = "sess-1"
    surface: str = "agent"
    provider: str = "codex"
    model: str = "gpt-6.2-sol"
    runtime: str = ""
    cwd: str = ""
    computer_id: str = ""
    account_id: str = ""
    vendor_session: str = "vs-1"
    permission_mode: str = "auto"
    build_mode: str = ""
    pending_handover: str = ""
    own_mode: str = ""


@pytest.fixture(autouse=True)
def _clean_failover_state(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(pf, "_state_path", lambda: tmp_path / "provider_failover_state.json")
    pf.reset(clear_disk=True)
    mf.reset()
    yield
    mf.reset()


def _patch_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    order: list[str] | None = None,
    thresholds: dict[str, float] | None = None,
    weekly_thresholds: dict[str, float] | None = None,
    return_policy: str = "stay",
    wait_s: int = 180,
    snapshots_by_platform: dict[str, list[_FakeSnapshot]] | None = None,
) -> None:
    ide = SimpleNamespace(
        provider_failover=enabled,
        provider_failover_order=order if order is not None else ["codex", "claude"],
        provider_failover_thresholds=thresholds if thresholds is not None else {},
        provider_failover_weekly_thresholds=(
            weekly_thresholds if weekly_thresholds is not None else {}
        ),
        provider_failover_return_policy=return_policy,
        provider_failover_wait_if_reset_under_s=wait_s,
    )
    monkeypatch.setattr(pf, "_ide_config", lambda: ide)
    snaps = (
        snapshots_by_platform
        if snapshots_by_platform is not None
        else {
            "codex": [_FakeSnapshot(_FakeAccount("cx-1", "codex"))],
            "claude": [_FakeSnapshot(_FakeAccount("cl-1", "claude"))],
        }
    )
    monkeypatch.setattr(pf, "_subscription_platforms", lambda: list(snaps.keys()))
    monkeypatch.setattr(
        pf,
        "_has_connected_subscription",
        lambda platform: any(
            s.connected and s.mode == "subscription" for s in snaps.get(platform, [])
        ),
    )
    monkeypatch.setattr(pf, "_collect_usage_for_platforms", lambda _platforms: {})


@pytest.mark.parametrize("surface", ["jarvis", "side", "society"])
def test_cli_subscription_surfaces_fail_over_across_providers(
    monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    """A spent subscription seat must not become a hard error outside coding threads."""
    _patch_env(monkeypatch)

    decision = pf.choose_reactive_target(
        _FakeSession(surface=surface, provider="claude-api", model="claude-haiku-5-5"),
        current_runner="claude-cli",
        error="You've hit your weekly limit · resets Dec 31, 4am",
        signal=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
        usage_by_platform={},
        now=10_000.0,
    )

    assert decision is not None
    assert decision.action == "switch"
    assert decision.to_runner == "codex-cli"


@pytest.mark.asyncio
async def test_a_jarvis_seat_failover_keeps_the_jarvis_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The front-page chat must continue as Jarvis when its subscription seat moves."""
    _patch_env(monkeypatch, wait_s=0)
    monkeypatch.setattr(mf, "enabled", lambda: False)
    monkeypatch.setattr(pf, "capture_git_checkpoint", lambda *_a: "")
    monkeypatch.setattr(pf, "target_model_for", lambda _runner, _src="": "gpt-6-sol")

    identity = dodaios_harness.Identity(
        session_id="sess-1", text="Jarvis identity", compact="Jarvis"
    )
    calls: list[tuple[str, object]] = []

    async def fake_run_once(
        _handle: Any,
        _prompt: str,
        runner: str,
        conversation: str | None,
        *,
        identity: object = None,
        bridge: object = None,
    ) -> turn_mod._Outcome:
        calls.append((runner, identity))
        if runner == "claude-cli":
            return turn_mod._Outcome(
                status="error",
                error="You've hit your weekly limit · resets Dec 31, 4am",
                usage={},
                cost_usd=None,
                vendor_session=conversation or "claude-vs",
                limit=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
            )
        return turn_mod._Outcome(
            status="done",
            error=None,
            usage={},
            cost_usd=None,
            vendor_session="codex-vs",
        )

    monkeypatch.setattr(runner_cli, "_run_cli_once", fake_run_once)
    session = _FakeSession(surface="jarvis", provider="claude-api", model="claude-haiku-5-5")

    async def emit(_event: dict[str, Any]) -> None:
        return None

    handle = SimpleNamespace(
        session=session,
        turn_id="turn-jarvis-failover",
        cancel=asyncio.Event(),
        emit=emit,
        control_service=None,
        history=[{"kind": "user_message", "payload": {"text": "Responda sem erro"}}],
        continuation=False,
        tools_disabled=False,
    )
    recovery = SimpleNamespace(
        had_tool_calls=True, declined=False, blocked=False, hint=lambda: None
    )

    outcome, _moved, final_runner, _ident = await turn_mod._run_outcome_with_recovery(
        handle,  # type: ignore[arg-type]
        "Responda sem erro",
        "claude-cli",
        "claude-vs",
        ident=identity,
        bridge=None,
        recovery=recovery,
        output_seen=[True],
        raw_prompt="Responda sem erro",
        identity=True,
        prompt_override=None,
        identity_user_text="Responda sem erro",
        turn_seats={},
        session=session,
    )

    assert outcome.status == "done"
    assert final_runner == "codex-cli"
    assert [runner for runner, _ in calls] == ["claude-cli", "codex-cli"]
    assert calls[-1][1] is identity


@pytest.mark.asyncio
async def test_a_failover_into_claude_carries_the_full_identity_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """A non-Claude seat failing over to Claude must not drop Jarvis' private layers."""
    _patch_env(monkeypatch, wait_s=0)
    monkeypatch.setattr(mf, "enabled", lambda: False)
    monkeypatch.setattr(pf, "capture_git_checkpoint", lambda *_a: "")
    monkeypatch.setattr(pf, "target_model_for", lambda _runner, _src="": "claude-opus-5-5")
    identity_path = tmp_path / "identity.md"

    def write_identity(text: str, *, turn_id: str) -> Any:
        identity_path.write_text(text, encoding="utf-8")
        return identity_path

    monkeypatch.setattr(dodaios_harness, "write_identity_file", write_identity)
    original = dodaios_harness.Identity(
        session_id="sess-1",
        text="Jarvis private layers\n\nTranscript",
        compact="Jarvis",
        transcript="Transcript",
    )
    seen: list[tuple[object, str | None]] = []

    async def fake_run_once(
        _handle: Any,
        _prompt: str,
        runner: str,
        conversation: str | None,
        *,
        identity: object = None,
        bridge: object = None,
    ) -> turn_mod._Outcome:
        identity_file_text = None
        identity_path_value = getattr(identity, "path", None)
        if identity_path_value is not None:
            identity_file_text = identity_path_value.read_text(encoding="utf-8")
        seen.append((identity, identity_file_text))
        if runner == "codex-cli":
            return turn_mod._Outcome(
                status="error",
                error="You've hit your usage limit.",
                usage={},
                cost_usd=None,
                vendor_session=conversation or "codex-vs",
                limit=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
            )
        return turn_mod._Outcome(
            status="done", error=None, usage={}, cost_usd=None, vendor_session="claude-vs"
        )

    monkeypatch.setattr(runner_cli, "_run_cli_once", fake_run_once)
    session = _FakeSession(surface="jarvis", provider="openai-codex", model="gpt-6-sol")

    async def emit(_event: dict[str, Any]) -> None:
        return None

    handle = SimpleNamespace(
        session=session,
        turn_id="turn-claude-target",
        cancel=asyncio.Event(),
        emit=emit,
        control_service=None,
        history=[{"kind": "user_message", "payload": {"text": "Continue"}}],
        continuation=False,
        tools_disabled=False,
    )
    recovery = SimpleNamespace(
        had_tool_calls=True, declined=False, blocked=False, hint=lambda: None
    )

    outcome, _moved, final_runner, _ident = await turn_mod._run_outcome_with_recovery(
        handle,  # type: ignore[arg-type]
        "Continue",
        "codex-cli",
        "codex-vs",
        ident=original,
        bridge=None,
        recovery=recovery,
        output_seen=[True],
        raw_prompt="Continue",
        identity=True,
        prompt_override=None,
        identity_user_text="Continue",
        turn_seats={},
        session=session,
    )

    assert outcome.status == "done"
    assert final_runner == "claude-cli"
    assert len(seen) == 2
    target_identity, identity_file_text = seen[-1]
    assert target_identity is original
    assert target_identity.text == original.text
    assert target_identity.path == identity_path
    assert identity_file_text == original.text
    # The file stays through the turn: run_cli_turn's normal cleanup (or its
    # hosted-restart retention) owns it, not the one-shot failover attempt.
    assert identity_path.exists()


@pytest.mark.asyncio
async def test_a_jarvis_seat_can_switch_before_a_turn_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A known-spent seat is left before the person pays another refused turn."""
    decision = pf.FailoverDecision(
        action="switch",
        reason="limit",
        from_runner="claude-cli",
        from_platform="claude",
        to_runner="codex-cli",
        to_platform="codex",
        to_model="gpt-6-sol",
    )
    monkeypatch.setattr(pf, "check_preemptive_switch", lambda *_a, **_kw: decision)
    session = _FakeSession(surface="jarvis", provider="claude-api", model="claude-haiku-5-5")

    async def emit(_event: dict[str, Any]) -> None:
        return None

    handle = SimpleNamespace(
        session=session,
        turn_id="turn-jarvis-preemptive",
        cancel=asyncio.Event(),
        emit=emit,
        control_service=None,
        continuation=False,
    )

    moved, runner, resume = await turn_mod._failover_before_turn(
        handle,  # type: ignore[arg-type]
        "claude-cli",
        "claude-vs",
    )

    assert runner == "codex-cli"
    assert resume is None
    assert moved.session.provider == "openai-codex"
    assert moved.session.model == "gpt-6-sol"


def test_cross_provider_failover_is_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fresh install must use the spare subscriptions the person already connected."""
    from dodaios.core.config import AgenticIdeConfig

    monkeypatch.setattr(pf, "_ide_config", lambda: AgenticIdeConfig())
    snaps = {
        "codex": [_FakeSnapshot(_FakeAccount("cx-1", "codex"))],
        "claude": [_FakeSnapshot(_FakeAccount("cl-1", "claude"))],
    }
    monkeypatch.setattr(pf, "_subscription_platforms", lambda: list(snaps.keys()))
    monkeypatch.setattr(
        pf,
        "_has_connected_subscription",
        lambda platform: any(
            snap.connected and snap.mode == "subscription" for snap in snaps.get(platform, [])
        ),
    )

    decision = pf.choose_reactive_target(
        _FakeSession(provider="codex"),
        current_runner="codex-cli",
        error="Usage limit reached",
        signal=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
        usage_by_platform={},
        now=10_000.0,
    )

    assert decision is not None
    assert decision.to_runner == "claude-cli"


@pytest.mark.asyncio
async def test_failover_walks_every_connected_subscription_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three spent providers must not hide a fourth subscription that can still run."""
    snapshots = {
        platform: [_FakeSnapshot(_FakeAccount(f"{platform}-1", platform))]
        for platform in ("codex", "claude", "grok-build", "antigravity")
    }
    _patch_env(
        monkeypatch,
        order=["codex", "claude", "grok-build", "antigravity"],
        wait_s=0,
        snapshots_by_platform=snapshots,
    )
    monkeypatch.setattr(pf, "capture_git_checkpoint", lambda *_a: "")
    monkeypatch.setattr(
        pf,
        "target_model_for",
        lambda runner, _src="": {
            "claude-cli": "claude-opus-5-5",
            "grok-cli": "grok-4.7",
            "agy-cli": "gemini-4-neon",
        }.get(runner, ""),
    )
    calls: list[str] = []

    async def emit(_event: dict[str, Any]) -> None:
        return None

    async def fake_run(
        handle: Any, _prompt: str, target_runner: str, _conversation: str | None
    ) -> turn_mod._Outcome:
        calls.append(target_runner)
        if target_runner in {"claude-cli", "grok-cli"}:
            return turn_mod._Outcome(
                status="error",
                error="Usage limit reached",
                usage={},
                cost_usd=None,
                vendor_session=f"{target_runner}-session",
                limit=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
            )
        return turn_mod._Outcome(
            status="done",
            error=None,
            usage={},
            cost_usd=None,
            vendor_session=f"{target_runner}-session",
        )

    session = _FakeSession(session_id="many-fallbacks", provider="codex", model="gpt-6.2-sol")
    handle = SimpleNamespace(
        session=session,
        turn_id="t-many-fallbacks",
        cancel=asyncio.Event(),
        emit=emit,
        control_service=None,
        history=[{"kind": "user_message", "payload": {"text": "Continue"}}],
    )
    failed = turn_mod._Outcome(
        status="error",
        usage={},
        cost_usd=None,
        vendor_session="codex-session",
        error="Usage limit reached",
        limit=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
    )

    out, moved_handle, final_runner = await turn_mod._continue_on_fallback_provider(
        handle,  # type: ignore[arg-type]
        failed,
        "codex-cli",
        started_work=lambda: True,
        run_on_runner=fake_run,
        raw_prompt="Continue",
        resume="codex-session",
    )

    assert calls == ["claude-cli", "grok-cli", "agy-cli"]
    assert final_runner == "agy-cli"
    assert out.status == "done"
    assert moved_handle.session.model == "gemini-4-neon"


def test_grok_and_single_login_subscriptions_participate_in_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single-login subscriptions (Antigravity, GLM) and Grok Build resolve cleanly."""
    from dodaios import agent_accounts, agent_usage

    assert pf.platform_for_id("grok-cli") == "grok-build"
    assert pf.platform_for_id("grok-build") == "grok-build"
    assert pf.platform_for_id("grok") == "grok-build"
    assert pf.runner_for_platform("grok-build") == "grok-cli"
    assert pf.runner_for_platform("grok") == "grok-cli"
    assert pf.platform_for_id("glm-cli") == "glm"
    assert pf.runner_for_platform("glm") == "glm-cli"

    monkeypatch.setattr(
        agent_accounts, "platforms", lambda: ("claude", "codex", "devin", "grok-build")
    )
    platforms = pf._subscription_platforms()
    assert "grok-build" in platforms
    assert "antigravity" in platforms
    assert "glm" in platforms

    agy_seat = _FakeSnapshot(_FakeAccount("antigravity:default", "antigravity"))
    monkeypatch.setattr(
        pf,
        "_single_login_subscription_seat",
        lambda p: agy_seat if p == "antigravity" else None,
    )
    assert pf._has_connected_subscription("antigravity") is True

    monkeypatch.setattr(agent_usage, "supports_usage", lambda p: p == "antigravity")
    accounts = pf._usage_accounts_for_platforms(["antigravity"])
    assert [a.id for a in accounts] == ["antigravity:default"]


def test_reactive_failover_recovers_from_rate_limit_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rate-limit refusals (like Devin free-tier caps or 429s) switch instead of erroring."""
    snapshots = {
        "devin": [_FakeSnapshot(_FakeAccount("dv-1", "devin"))],
        "antigravity": [_FakeSnapshot(_FakeAccount("ag-1", "antigravity"))],
    }
    _patch_env(
        monkeypatch,
        order=["devin", "antigravity"],
        wait_s=0,
        snapshots_by_platform=snapshots,
    )
    session = _FakeSession(provider="devin", model="swe-2.1")
    devin_msg = (
        "Reached free model rate limit. Upgrade to Max for higher limits, or switch "
        "to a different model. Your limit will reset in 1 minute (at 21:05 UTC)."
    )
    decision = pf.choose_reactive_target(
        session,
        current_runner="devin-cli",
        error=devin_msg,
        usage_by_platform={},
        now=10_000.0,
    )
    assert decision is not None
    assert decision.action == "switch"
    assert decision.to_runner == "agy-cli"

    # A burst 429 without a reset time uses the short rate cooldown, not a 1-hour ban.
    pf.reset(clear_disk=True)
    decision_429 = pf.choose_reactive_target(
        session,
        current_runner="devin-cli",
        error="429 rate limit exceeded",
        usage_by_platform={},
        now=10_000.0,
    )
    assert decision_429 is not None
    assert decision_429.to_runner == "agy-cli"
    until = pf.exhausted_until("devin", now=10_000.0)
    assert until == pytest.approx(10_000.0 + pf.RATE_EXHAUSTED_S)


@pytest.mark.asyncio
async def test_wait_guard_runs_at_most_once_per_runner_then_switches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If a runner is still rate-limited after waiting once, fall through to another provider."""
    _patch_env(monkeypatch, order=["codex", "claude"], wait_s=180)
    monkeypatch.setattr(pf, "capture_git_checkpoint", lambda *_a: "")
    monkeypatch.setattr(pf, "target_model_for", lambda *_a: "claude-opus-5-5")
    waits: list[float] = []

    async def fake_wait(_handle: Any, seconds: float) -> bool:
        waits.append(seconds)
        return True

    monkeypatch.setattr(turn_mod, "_wait_for_reset", fake_wait)
    calls: list[str] = []

    async def fake_run(
        _handle: Any, _prompt: str, target_runner: str, _conversation: str | None
    ) -> turn_mod._Outcome:
        calls.append(target_runner)
        if target_runner == "codex-cli":
            return turn_mod._Outcome(
                status="error",
                error="Usage limit reached",
                usage={},
                cost_usd=None,
                vendor_session="cx-1",
                limit=mf.LimitSignal(usage_limit=True, resets_at=pf._now() + 30.0),
            )
        return turn_mod._Outcome(
            status="done", error=None, usage={}, cost_usd=None, vendor_session="cl-1"
        )

    async def emit(_ev: dict[str, Any]) -> None:
        return None

    session = _FakeSession(session_id="wait-once", provider="codex", model="gpt-6.2-sol")
    handle = SimpleNamespace(
        session=session,
        turn_id="t-wait-once",
        cancel=asyncio.Event(),
        emit=emit,
        control_service=None,
        history=[{"kind": "user_message", "payload": {"text": "Continue"}}],
    )
    failed = turn_mod._Outcome(
        status="error",
        usage={},
        cost_usd=None,
        vendor_session="cx-1",
        error="Usage limit reached",
        limit=mf.LimitSignal(usage_limit=True, resets_at=pf._now() + 30.0),
    )

    out, _moved, final_runner = await turn_mod._continue_on_fallback_provider(
        handle,  # type: ignore[arg-type]
        failed,
        "codex-cli",
        started_work=lambda: False,
        run_on_runner=fake_run,
        raw_prompt="Continue",
        resume="cx-1",
    )

    assert len(waits) == 1
    assert calls == ["codex-cli", "claude-cli"]
    assert final_runner == "claude-cli"
    assert out.status == "done"


def test_exhausted_seat_models_and_non_agent_family_limits_fail_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seat-scoped model exhaustion and non-agent family limits must not block provider switch."""
    _patch_env(monkeypatch, order=["claude", "codex"], wait_s=0)
    monkeypatch.setattr(mf, "enabled", lambda: True)
    sig = mf.LimitSignal(rejected=True, rate_limited=True, resets_at=1_900_000_000.0)
    hit = mf.LimitHit(kind="usage", family="Opus", resets_at=1_900_000_000.0)
    # Mark every fallback model spent on the active seat (claude:default).
    for model in ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5"):
        mf.note_limited("claude-cli", "claude:default", model, hit)

    coding_session = _FakeSession(
        surface="agent", provider="claude-api", model="claude-fable-5-2"
    )
    decision = pf.choose_reactive_target(
        coding_session,
        current_runner="claude-cli",
        error="Usage limit reached on every model this thread can use (Fable).",
        signal=sig,
        usage_by_platform={},
        now=10_000.0,
        seat="claude:default",
    )
    assert decision is not None
    assert decision.to_runner == "codex-cli"

    # On jarvis surface, same-runner model fallback does not run, so a family
    # limit must switch provider instead of stalling.
    mf.reset()
    pf.reset(clear_disk=True)
    jarvis_session = _FakeSession(
        surface="jarvis", provider="claude-api", model="claude-fable-5-2"
    )
    jarvis_decision = pf.choose_reactive_target(
        jarvis_session,
        current_runner="claude-cli",
        error="You've hit your Fable limit · resets Nov 17 at 12am",
        signal=sig,
        usage_by_platform={},
        now=10_000.0,
    )
    assert jarvis_decision is not None
    assert jarvis_decision.to_runner == "codex-cli"
    assert not pf.is_exhausted("claude", now=10_000.0)


def test_antigravity_other_group_window_does_not_mask_healthy_gemini_budget() -> None:
    """Antigravity's secondary vendor group at 100% must not hide healthy Gemini Models quota."""
    agy_usage = [
        _FakeUsage(
            windows=[
                _FakeWindow("session", 12.0),
                _FakeWindow("other", 100.0),
            ]
        )
    ]
    overall, _weekly, _reset = pf.evaluate_platform_usage("antigravity", agy_usage, now=10_000.0)
    assert overall == pytest.approx(12.0)

    # Devin's 'other' window represents a total ACU/$ cap and still counts toward overall usage.
    devin_usage = [
        _FakeUsage(
            windows=[
                _FakeWindow("session", 10.0),
                _FakeWindow("other", 100.0),
            ]
        )
    ]
    devin_overall, _, _ = pf.evaluate_platform_usage("devin", devin_usage, now=10_000.0)
    assert devin_overall == pytest.approx(100.0)


def test_failover_model_comes_from_target_accounts_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        runner_cli,
        "read_codex_models",
        lambda **_kwargs: [
            {"id": "gpt-6-astra"},
            {"id": "gpt-6-sol"},
            {"id": "gpt-6-luna"},
        ],
    )

    assert pf.target_model_for("codex-cli", "claude-opus-5-6") == "gpt-6-sol"
    assert pf.target_model_for("codex-cli", "claude-sonnet-5-6") == "gpt-6-astra"
    assert pf.target_model_for("codex-cli", "claude-haiku-5-6") == "gpt-6-luna"


def test_failover_uses_runner_default_when_catalog_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda **_kwargs: None)

    assert pf.target_model_for("codex-cli", "claude-opus-5-6") == ""

    def unavailable(**_kwargs: Any) -> None:
        raise RuntimeError("CLI unavailable")

    monkeypatch.setattr(runner_cli, "read_codex_models", unavailable)
    assert pf.target_model_for("codex-cli", "claude-opus-5-6") == ""


def test_failover_peer_tier_and_skips_limited_models(monkeypatch: pytest.MonkeyPatch) -> None:
    assert pf.target_model_for("claude-cli", "gpt-6-sol") == "claude-opus-5-5"
    assert pf.target_model_for("claude-cli", "gpt-6-astra") == "claude-sonnet-5-5"
    assert pf.target_model_for("claude-cli", "claude-fable-5-2") == "claude-fable-5-2"
    assert pf.target_model_for("claude-cli", "") == "claude-fable-5-2"

    hit = mf.LimitHit(kind="usage", family="Fable", resets_at=9_999_999_999.0, source="stream")
    mf.note_limited("claude-cli", "", "claude-fable-5-2", hit)
    assert pf.target_model_for("claude-cli", "claude-fable-5-2") == "claude-opus-5-5"
    assert pf.target_model_for("claude-cli", "") == "claude-opus-5-5"


def test_family_only_limit_does_not_poison_whole_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_env(monkeypatch, order=["claude", "codex"], wait_s=0)
    session = _FakeSession(provider="claude-api", model="claude-fable-5-2")
    msg = (
        "Fable 5.2 requires usage credits. Switch to another model, or manage usage credits "
        "at https://claude.ai/settings/usage?from=cc_cli_limit_message, to continue."
    )
    sig = mf.LimitSignal(rejected=True, rate_limited=True, resets_at=1_900_000_000.0)
    monkeypatch.setattr(mf, "enabled", lambda: True)

    decision = pf.choose_reactive_target(
        session,
        current_runner="claude-cli",
        error=msg,
        signal=sig,
        usage_by_platform={},
        now=10_000.0,
    )
    assert decision is None
    assert not pf.is_exhausted("claude", now=10_000.0)
    assert mf.limited_until("claude-cli", "", "claude-fable-5-2") is not None

    # Even with same-runner fallback disabled, a single-family limit must not ban all of Claude.
    mf.reset()
    monkeypatch.setattr(mf, "enabled", lambda: False)
    decision_disabled = pf.choose_reactive_target(
        session,
        current_runner="claude-cli",
        error=msg,
        signal=sig,
        usage_by_platform={},
        now=10_000.0,
    )
    assert decision_disabled is not None
    assert decision_disabled.to_runner == "codex-cli"
    assert not pf.is_exhausted("claude", now=10_000.0)


@pytest.mark.asyncio
async def test_failover_target_runs_same_runner_model_fallback_before_bouncing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_env(monkeypatch, order=["codex", "claude", "grok-build"], wait_s=0)
    monkeypatch.setattr(mf, "enabled", lambda: True)
    monkeypatch.setattr(pf, "capture_git_checkpoint", lambda *_a: "")
    monkeypatch.setattr(
        pf,
        "target_model_for",
        lambda runner, _src="": "claude-fable-5-2" if runner == "claude-cli" else "grok-4.7",
    )
    calls: list[tuple[str, str]] = []
    emitted: list[dict[str, Any]] = []

    async def fake_emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    async def fake_run(
        handle: Any, _prompt: str, target_runner: str, _conversation: str | None
    ) -> turn_mod._Outcome:
        calls.append((target_runner, handle.session.model))
        if target_runner == "claude-cli" and handle.session.model == "claude-fable-5-2":
            return turn_mod._Outcome(
                status="error",
                error="Fable 5.2 requires usage credits. Switch to another model.",
                usage={},
                cost_usd=None,
                vendor_session="cl-vs-1",
                limit=mf.LimitSignal(rejected=True, rate_limited=True, resets_at=1_900_000_000.0),
            )
        return turn_mod._Outcome(
            status="done",
            error=None,
            usage={},
            cost_usd=None,
            vendor_session="cl-vs-1",
        )

    session = _FakeSession(session_id="bounce-sess", provider="codex", model="gpt-6-sol")
    handle = SimpleNamespace(
        session=session,
        turn_id="t-bounce",
        cancel=asyncio.Event(),
        emit=fake_emit,
        control_service=None,
        history=[{"kind": "user_message", "payload": {"text": "Continue"}}],
    )
    failed = turn_mod._Outcome(
        status="error",
        usage={},
        cost_usd=None,
        vendor_session="cx-1",
        error="Usage limit reached",
        limit=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
    )

    out, moved_handle, final_runner = await turn_mod._continue_on_fallback_provider(
        handle,  # type: ignore[arg-type]
        failed,
        "codex-cli",
        started_work=lambda: True,
        run_on_runner=fake_run,
        raw_prompt="Continue",
        resume="cx-1",
    )

    assert out.status == "done"
    assert final_runner == "claude-cli"
    assert moved_handle.session.model == "claude-opus-5-5"
    assert calls == [
        ("claude-cli", "claude-fable-5-2"),
        ("claude-cli", "claude-opus-5-5"),
    ]
    assert not pf.is_exhausted("claude")


def test_preemptive_switch_respects_per_provider_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_env(monkeypatch, thresholds={"codex": 90.0, "claude": 95.0})
    session = _FakeSession(provider="codex", model="gpt-6.2-sol")
    usages = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 91.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 25.0)])],
    }

    decision = pf.check_preemptive_switch(
        session, current_runner="codex-cli", usage_by_platform=usages, now=10_000.0
    )

    assert decision is not None
    assert decision.action == "switch"
    assert decision.reason == "threshold"
    assert decision.to_runner == "claude-cli"
    assert decision.to_platform == "claude"
    assert decision.to_model == "claude-opus-5-5"  # peer tier matched (tier 1)


def test_fresh_healthy_usage_retries_legacy_exhausted_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_env(monkeypatch, order=["claude", "codex"])
    pf.mark_exhausted("claude", 20_000.0, now=10_000.0)
    usages = {
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 0.0), _FakeWindow("weekly", 41.0)])],
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 10.0)])],
    }

    decision = pf.check_preemptive_switch(
        _FakeSession(provider="claude-api", model="claude-opus-5-6"),
        current_runner="claude-cli",
        usage_by_platform=usages,
        now=10_100.0,
    )

    assert decision is None
    assert not pf.is_exhausted("claude", now=10_100.0)


def test_preemptive_switch_weekly_threshold_split(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_env(
        monkeypatch,
        thresholds={"codex": 95.0},
        weekly_thresholds={"codex": 80.0},
    )
    session = _FakeSession(provider="codex", model="gpt-6.2-sol")
    usages = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 40.0), _FakeWindow("weekly", 82.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 20.0), _FakeWindow("weekly", 30.0)])],
    }

    decision = pf.check_preemptive_switch(
        session, current_runner="codex-cli", usage_by_platform=usages, now=10_000.0
    )

    assert decision is not None
    assert decision.reason == "weekly_threshold"
    assert decision.to_runner == "claude-cli"


def test_stale_cached_usage_never_triggers_preemptive_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_env(monkeypatch, thresholds={"codex": 90.0})
    session = _FakeSession(provider="codex")
    now = 100_000.0
    usages = {
        "codex": [
            _FakeUsage(
                source="cached",
                as_of=now - pf.MAX_CACHED_AGE_S - 60.0,
                windows=[_FakeWindow("session", 99.0)],
            )
        ],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 10.0)])],
    }

    decision = pf.check_preemptive_switch(
        session, current_runner="codex-cli", usage_by_platform=usages, now=now
    )
    assert decision is None


def test_billing_safety_never_routes_to_api_key_account(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_env(
        monkeypatch,
        thresholds={"codex": 90.0},
        snapshots_by_platform={
            "codex": [_FakeSnapshot(_FakeAccount("cx-1", "codex"), mode="subscription")],
            "claude": [_FakeSnapshot(_FakeAccount("cl-1", "claude"), mode="api_key")],
        },
    )
    session = _FakeSession(provider="codex")
    usages = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 95.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 5.0)])],
    }

    decision = pf.check_preemptive_switch(
        session, current_runner="codex-cli", usage_by_platform=usages, now=10_000.0
    )
    assert decision is None


def test_manual_stop_blocks_preemptive_and_reactive_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_env(monkeypatch, thresholds={"codex": 90.0})
    session = _FakeSession(session_id="stopped-sess", provider="codex")
    pf.mark_user_stopped("stopped-sess")

    usages = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 98.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 10.0)])],
    }
    assert (
        pf.check_preemptive_switch(
            session, current_runner="codex-cli", usage_by_platform=usages
        )
        is None
    )

    sig = mf.LimitSignal(usage_limit=True, resets_at=20_000.0)
    assert (
        pf.choose_reactive_target(
            session,
            current_runner="codex-cli",
            error="Usage limit reached",
            signal=sig,
            usage_by_platform=usages,
            now=10_000.0,
        )
        is None
    )

    # New user message clears manual stop
    pf.clear_user_stopped("stopped-sess")
    decision = pf.choose_reactive_target(
        session,
        current_runner="codex-cli",
        error="Usage limit reached",
        signal=sig,
        usage_by_platform=usages,
        now=10_000.0,
    )
    assert decision is not None
    assert decision.to_runner == "claude-cli"


def test_reactive_wait_guard_when_reset_is_imminent(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_env(monkeypatch, wait_s=180)
    session = _FakeSession(provider="codex")
    sig = mf.LimitSignal(usage_limit=True, resets_at=10_120.0)

    decision = pf.choose_reactive_target(
        session,
        current_runner="codex-cli",
        error="Usage limit reached",
        signal=sig,
        usage_by_platform={},
        now=10_000.0,
    )
    assert decision is not None
    assert decision.action == "wait"
    assert decision.wait_seconds == pytest.approx(120.0)


def test_circuit_breaker_prevents_ping_pong_loops(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_env(monkeypatch, wait_s=0)
    session = _FakeSession(provider="claude")
    sig = mf.LimitSignal(usage_limit=True, resets_at=20_000.0)
    usages = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 10.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 99.0)])],
    }

    # Already visited codex-cli in this turn -> must not bounce back
    decision = pf.choose_reactive_target(
        session,
        current_runner="claude-cli",
        error="Usage limit reached",
        signal=sig,
        visited_runners={"codex-cli", "claude-cli"},
        usage_by_platform=usages,
        now=10_000.0,
    )
    assert decision is None


def test_return_on_reset_respects_hysteresis(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_env(monkeypatch, thresholds={"codex": 90.0}, return_policy="return_on_reset")
    session = _FakeSession(session_id="home-sess", provider="claude", model="claude-opus-5-5")
    pf.record_home_runner("home-sess", "codex-cli")

    # At 88% (within 5% hysteresis below 90%) -> do NOT bounce back yet
    usages_near = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 88.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 40.0)])],
    }
    assert (
        pf.check_preemptive_switch(
            session, current_runner="claude-cli", usage_by_platform=usages_near, now=10_000.0
        )
        is None
    )

    # After reset (10% spent) -> return cleanly to home runner
    usages_reset = {
        "codex": [_FakeUsage(windows=[_FakeWindow("session", 10.0)])],
        "claude": [_FakeUsage(windows=[_FakeWindow("session", 40.0)])],
    }
    decision = pf.check_preemptive_switch(
        session, current_runner="claude-cli", usage_by_platform=usages_reset, now=10_000.0
    )
    assert decision is not None
    assert decision.reason == "return_on_reset"
    assert decision.to_runner == "codex-cli"


def test_context_handover_strips_nested_handover_blocks(tmp_path: Any) -> None:
    nested_user_msg = (
        "<context_handover>\nOLD HANDOVER CONTENT\n</context_handover>\n\n"
        "Please finish refactoring the router."
    )
    history = [
        {"kind": "user_message", "payload": {"text": nested_user_msg}},
        {"kind": "assistant_text", "payload": {"text": "I updated routes.py."}},
    ]
    packet = context_handover.build_handover(
        history,
        to_provider="claude",
        to_model="claude-opus-5-5",
        runner="claude-cli",
        active_prompt="Continue",
        cwd=str(tmp_path),
        session_id="s-1",
        reason="provider_failover",
        local=False,
    )
    assert packet is not None
    assert "OLD HANDOVER CONTENT" not in packet.block
    assert "Please finish refactoring the router." in packet.block


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stop_at", [None, "selection", "checkpoint", "switch", "handover", "reset"]
)
async def test_reactive_failover_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    stop_at: str | None,
) -> None:
    _patch_env(monkeypatch, wait_s=0)
    emitted: list[dict[str, Any]] = []
    calls: list[tuple[str, str, str | None]] = []

    async def fake_emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)
        if stop_at == "switch" and ev["kind"] == "session_updated":
            handle.cancel.set()

    async def fake_run(
        handle: Any, prompt: str, target_runner: str, conversation: str | None
    ) -> turn_mod._Outcome:
        calls.append((target_runner, prompt, conversation))
        return turn_mod._Outcome(
            status="done",
            usage={},
            cost_usd=None,
            vendor_session="claude-sess-99",
            error=None,
        )

    session = _FakeSession(session_id="turn-sess", provider="codex", model="gpt-6.2-sol")
    handle = SimpleNamespace(
        session=session,
        turn_id="t-1",
        cancel=asyncio.Event(),
        emit=fake_emit,
        control_service=None,
        history=[{"kind": "user_message", "payload": {"text": "Fix bug #42"}}],
    )
    failed = turn_mod._Outcome(
        status="error",
        usage={},
        cost_usd=None,
        vendor_session="vs-1",
        error="Usage limit reached",
        limit=mf.LimitSignal(usage_limit=True, resets_at=20_000.0),
    )

    def checkpoint(*args: Any) -> str:
        assert stop_at != "selection"
        if stop_at == "checkpoint":
            handle.cancel.set()
        return ""

    async def handover(*args: Any, **kwargs: Any) -> str:
        assert stop_at != "switch"
        if stop_at == "handover":
            handle.cancel.set()
        return "Continue"

    async def reset(*args: Any) -> bool:
        handle.cancel.set()
        return True

    monkeypatch.setattr(pf, "capture_git_checkpoint", checkpoint)
    if stop_at == "selection":
        choose = pf.choose_reactive_target

        def select(*args: Any, **kwargs: Any) -> Any:
            decision = choose(*args, **kwargs)
            handle.cancel.set()
            return decision

        monkeypatch.setattr(pf, "choose_reactive_target", select)
    if stop_at in {"switch", "handover"}:
        monkeypatch.setattr(turn_mod, "_prepare_handover_prompt", handover)
    if stop_at == "reset":
        wait = pf.FailoverDecision("wait", "wait", "codex-cli", "codex", wait_seconds=1)
        monkeypatch.setattr(pf, "choose_reactive_target", lambda *a, **kw: wait)
        monkeypatch.setattr(turn_mod, "_wait_for_reset", reset)

    out, moved_handle, final_runner = await turn_mod._continue_on_fallback_provider(
        handle,  # type: ignore[arg-type]
        failed,
        "codex-cli",
        started_work=lambda: True,
        run_on_runner=fake_run,
        raw_prompt="Fix bug #42",
        resume="vs-1",
    )

    if stop_at:
        assert not calls
        assert out.status == "cancelled"
        assert out.error is None
        if stop_at in {"selection", "checkpoint", "reset"}:
            assert not pf.recent_events()
            assert final_runner == "codex-cli"
            assert out.vendor_session == "vs-1"
        else:
            assert final_runner == "claude-cli"
            assert out.vendor_session is None
        return

    assert out.status == "done"
    assert final_runner == "claude-cli"
    assert "claude" in moved_handle.session.provider
    assert len(calls) == 1
    assert calls[0][0] == "claude-cli"
    assert calls[0][2] is None  # fresh native conversation on target provider
    assert any(
        ev.get("kind") == "notice" and ev.get("payload", {}).get("kind") == pf.NOTICE_KIND
        for ev in emitted
    )
    assert pf.home_runner_for("turn-sess") == "codex-cli"
    assert len(pf.recent_events()) == 1


@pytest.mark.asyncio
async def test_provider_failover_http_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.core import provider_failover_config as config_writer
    from dodaios.ui.web.agentic_ide_routes import (
        ProviderFailoverRequest,
        get_provider_failover,
        set_provider_failover,
    )

    _patch_env(monkeypatch, enabled=False)
    captured: dict[str, Any] = {}

    def fake_writer(**kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(config_writer, "set_agentic_ide_provider_failover", fake_writer)

    res_get = await get_provider_failover()
    assert res_get["ok"] is True
    assert res_get["enabled"] is False
    assert len(res_get["platforms"]) == 2

    res_put = await set_provider_failover(
        ProviderFailoverRequest(
            enabled=True,
            thresholds={"codex": 90.0, "claude": 95.0},
            return_policy="return_on_reset",
        )
    )
    assert res_put["ok"] is True
    assert captured["enabled"] is True
    assert captured["thresholds"] == {"codex": 90.0, "claude": 95.0}
    assert captured["return_policy"] == "return_on_reset"


def test_config_writer_persists_provider_failover_toml(tmp_path: Any) -> None:
    import tomllib

    from dodaios.core import provider_failover_config as config_writer

    cfg_path = tmp_path / "jarvis.toml"
    cfg_path.write_text("[agentic_ide]\nmodel_fallback = true\n", encoding="utf-8")

    config_writer.set_agentic_ide_provider_failover(
        enabled=True,
        order=["codex", "claude"],
        thresholds={"codex": 90.0, "claude": 95.0},
        weekly_thresholds={"codex": 80.0},
        return_policy="return_on_reset",
        wait_if_reset_under_s=120,
        path=cfg_path,
    )

    parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    ide = parsed["agentic_ide"]
    assert ide["provider_failover"] is True
    assert ide["provider_failover_order"] == ["codex", "claude"]
    assert ide["provider_failover_thresholds"] == {"codex": 90.0, "claude": 95.0}
    assert ide["provider_failover_weekly_thresholds"] == {"codex": 80.0}
    assert ide["provider_failover_return_policy"] == "return_on_reset"
    assert ide["provider_failover_wait_if_reset_under_s"] == 120
