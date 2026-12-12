"""Unit tests for offline disconnect detection and automatic coding-agent resume."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import network_resume
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.model_fallback import LimitSignal
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.drive import _Outcome
from dodaios.agent_chat.runner_cli.turn import _hosted_failover, run_cli_turn

ALL_CODING_AND_ACP_RUNNERS: tuple[tuple[str, str | None], ...] = (
    ("claude-cli", "claude-sess-1"),
    ("codex-cli", "codex-sess-1"),
    ("cursor-cli", "cursor-sess-1"),
    ("opencode-cli", "opencode-sess-1"),
    ("kimi-cli", "kimi-sess-1"),
    ("glm-cli", "glm-sess-1"),
    ("grok-cli", "grok-sess-1"),
    ("agy-cli", "agy-sess-1"),
    ("dsh-cli", None),
    ("devin-cli", "devin-sess-1"),
    ("hermes-cli", "hermes-sess-1"),
    ("openclaw-cli", "openclaw-sess-1"),
)


def _make_handle(
    tmp_path: Path,
    *,
    provider: str = "claude-api",
    computer_id: str = "",
    vendor_session: str | None = None,
) -> tuple[TurnHandle, list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []

    async def emit(event: dict[str, Any]) -> None:
        events.append(event)

    async def ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        del call_id, name, args, summary
        return "allow"

    session = SimpleNamespace(
        session_id="sess-net-1",
        provider=provider,
        model="test-model",
        effort="medium",
        cwd=str(tmp_path),
        permission_mode="accept-edits",
        surface="agent",
        computer_id=computer_id,
        vendor_session=vendor_session,
        account_id="",
        title="Test thread",
    )
    handle = TurnHandle(
        session=session,
        turn_id="turn-net-1",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        history=[],
    )
    return handle, events


@pytest.mark.parametrize(
    "error",
    [
        "TypeError: fetch failed (ENOTFOUND api.anthropic.com)",
        "APIConnectionError: Connection error.",
        "httpx.ConnectError: [Errno -3] Temporary failure in name resolution",
        "socket hang up",
        "ECONNRESET while reading stream",
        "curl: (6) Could not resolve host: api.openai.com",
        "Stream disconnected before completion",
        "Network is unreachable",
        "The provider could not be reached. Check the connection and send again.",
        "TLS handshake timeout",
    ],
)
def test_looks_like_network_error_positive(error: str) -> None:
    assert network_resume.looks_like_network_error(error) is True
    assert network_resume.is_non_network_error(error) is False


@pytest.mark.parametrize(
    "error",
    [
        "The usage limit for this model is used up.",
        "HTTP 429 Too Many Requests: rate_limit_exceeded",
        "Insufficient credits on your account.",
        "401 Unauthorized: Invalid API key",
        "This conversation exceeds the model's context window.",
        "model_not_found: unknown model",
        "User cancelled the execution of tool bash",
        "Grok Build (grok) is not installed or not on PATH.",
        "This thread's working folder no longer exists.",
    ],
)
def test_non_network_errors_are_never_classified_as_network(error: str) -> None:
    assert network_resume.is_non_network_error(error) is True
    assert network_resume.looks_like_network_error(error) is False


@pytest.mark.parametrize(("runner", "vendor_id"), ALL_CODING_AND_ACP_RUNNERS)
async def test_all_coding_agents_wait_for_internet_and_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runner: str,
    vendor_id: str | None,
) -> None:
    """Every coding CLI (all 10) and ACP runtime waits offline and resumes automatically."""
    monkeypatch.setattr(network_resume, "INITIAL_POLL_DELAY_S", 0.01)
    monkeypatch.setattr(network_resume, "MAX_POLL_DELAY_S", 0.02)

    # First check: offline; next 2 monitor polls: offline; 4th check: online ("green light")!
    probe_results = iter([False, False, False, True])

    async def fake_probe() -> bool:
        return next(probe_results, True)

    monkeypatch.setattr(network_resume, "probe_internet", fake_probe)

    calls: list[tuple[str, str | None]] = []

    async def fake_run_once(
        handle: TurnHandle,
        prompt: str,
        active_runner: str,
        resume: str | None,
        **_kwargs: Any,
    ) -> _Outcome:
        assert active_runner == runner
        calls.append((prompt, resume))
        if len(calls) == 1:
            # Simulate mid-turn progress before internet drops.
            await handle.emit(make_event("tool_call", {"name": "read_file"}))
            return _Outcome(
                "error",
                "fetch failed: EAI_AGAIN",
                {"input_tokens": 100},
                0.01,
                vendor_id,
            )
        return _Outcome(
            "done",
            None,
            {"input_tokens": 50},
            0.02,
            vendor_id,
        )

    monkeypatch.setattr(rc, "_run_cli_once", fake_run_once)
    handle, events = _make_handle(tmp_path, vendor_session=vendor_id)

    result_vendor = await run_cli_turn(handle, "Fix the auth bug", runner)

    assert len(calls) == 2
    assert result_vendor == vendor_id
    # Second prompt instructs the agent to continue without repeating completed work.
    assert network_resume.CONTINUE_PROMPT in calls[1][0]
    if vendor_id is not None:
        assert calls[1][1] == vendor_id
    else:
        # Stateless runner (dsh-cli) receives the original request alongside CONTINUE_PROMPT.
        assert "Fix the auth bug" in calls[1][0]

    notices = [ev["payload"] for ev in events if ev["kind"] == "notice"]
    assert [n["kind"] for n in notices] == [
        network_resume.NETWORK_WAITING_KIND,
        network_resume.NETWORK_RESUMED_KIND,
    ]
    finished = [ev["payload"] for ev in events if ev["kind"] == "turn_finished"]
    assert len(finished) == 1
    assert finished[0]["status"] == "done"
    assert finished[0]["usage"] == {"input_tokens": 150}
    assert finished[0]["cost_usd"] == pytest.approx(0.03)


async def test_disconnect_before_any_work_resends_original_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "INITIAL_POLL_DELAY_S", 0.01)
    monkeypatch.setattr(network_resume, "MAX_POLL_DELAY_S", 0.02)
    probes = iter([False, True])
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(next(probes, True)))

    seen_prompts: list[str] = []

    async def fake_run_once(
        handle: TurnHandle, prompt: str, runner: str, resume: str | None, **_kwargs: Any
    ) -> _Outcome:
        del handle, runner, resume
        seen_prompts.append(prompt)
        if len(seen_prompts) == 1:
            return _Outcome("error", "claude-cli exited with code 1.", {}, None, None)
        return _Outcome("done", None, {}, None, "vs-1")

    monkeypatch.setattr(rc, "_run_cli_once", fake_run_once)
    handle, events = _make_handle(tmp_path)

    await run_cli_turn(handle, "Write tests for parser", "claude-cli")

    assert len(seen_prompts) == 2
    assert seen_prompts[0] == seen_prompts[1]
    finished = [ev["payload"] for ev in events if ev["kind"] == "turn_finished"]
    assert finished[-1]["status"] == "done"


async def test_generic_error_while_online_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(True))
    calls = 0

    async def fake_run_once(*_args: Any, **_kwargs: Any) -> _Outcome:
        nonlocal calls
        calls += 1
        return _Outcome("error", "claude-cli exited with code 1.", {}, None, None)

    monkeypatch.setattr(rc, "_run_cli_once", fake_run_once)
    handle, events = _make_handle(tmp_path)

    await run_cli_turn(handle, "Do something", "claude-cli")

    assert calls == 1
    finished = [ev["payload"] for ev in events if ev["kind"] == "turn_finished"]
    assert finished[-1]["status"] == "error"


async def test_cancel_while_waiting_for_internet_exits_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "INITIAL_POLL_DELAY_S", 5.0)
    monkeypatch.setattr(network_resume, "MAX_POLL_DELAY_S", 5.0)
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(False))

    async def fake_run_once(*_args: Any, **_kwargs: Any) -> _Outcome:
        return _Outcome("error", "ENOTFOUND api.openai.com", {}, None, "codex-1")

    monkeypatch.setattr(rc, "_run_cli_once", fake_run_once)
    handle, events = _make_handle(tmp_path)

    task = asyncio.create_task(run_cli_turn(handle, "Refactor module", "codex-cli"))
    await asyncio.sleep(0.05)
    handle.cancel.set()
    await asyncio.wait_for(task, timeout=1.0)

    finished = [ev["payload"] for ev in events if ev["kind"] == "turn_finished"]
    assert finished[-1]["status"] == "cancelled"


async def test_parallel_agents_share_connectivity_monitor_green_light(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "INITIAL_POLL_DELAY_S", 0.01)
    monkeypatch.setattr(network_resume, "MAX_POLL_DELAY_S", 0.02)

    online = False
    probe_calls = 0

    async def fake_probe() -> bool:
        nonlocal probe_calls
        probe_calls += 1
        return online

    monkeypatch.setattr(network_resume, "probe_internet", fake_probe)

    async def run_one(runner: str) -> list[dict[str, Any]]:
        attempts = 0

        async def run_again(prompt: str, conversation: str | None) -> _Outcome:
            del prompt, conversation
            nonlocal attempts
            attempts += 1
            return _Outcome("done", None, {}, None, f"{runner}-vs")

        handle, events = _make_handle(tmp_path)
        initial = _Outcome("error", "ECONNRESET", {}, None, f"{runner}-vs")
        out = await network_resume.continue_after_network_drop(
            handle,
            initial,
            runner,
            started_work=lambda: True,
            run_again=run_again,
            user_text="Task",
            resume=f"{runner}-vs",
        )
        assert out.status == "done"
        assert attempts == 1
        return events

    t1 = asyncio.create_task(run_one("claude-cli"))
    t2 = asyncio.create_task(run_one("codex-cli"))
    await asyncio.sleep(0.05)
    online = True
    ev1, ev2 = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)

    for evs in (ev1, ev2):
        kinds = [e["payload"]["kind"] for e in evs if e["kind"] == "notice"]
        assert kinds == [network_resume.NETWORK_WAITING_KIND, network_resume.NETWORK_RESUMED_KIND]
    assert probe_calls >= 3


async def test_skips_local_provider_and_cloud_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(False))

    for provider, computer_id in (("ollama", ""), ("openai-codex", "cloud:codex")):
        handle, _ = _make_handle(tmp_path, provider=provider, computer_id=computer_id)
        retried = False

        async def run_again(_prompt: str, _conv: str | None) -> _Outcome:
            nonlocal retried
            retried = True
            return _Outcome("done", None, {}, None, None)

        initial = _Outcome("error", "ECONNREFUSED", {}, None, None)
        out = await network_resume.continue_after_network_drop(
            handle,
            initial,
            "codex-cli",
            started_work=lambda: False,
            run_again=run_again,
            user_text="Hi",
            resume=None,
        )
        assert out.status == "error"
        assert retried is False


async def test_skips_limit_hit_and_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(False))
    handle, _ = _make_handle(tmp_path)

    async def fail_if_called(_p: str, _c: str | None) -> _Outcome:
        raise AssertionError("should not retry")

    limit_out = _Outcome("error", "network error", {}, None, None, limit=LimitSignal(rejected=True))
    res1 = await network_resume.continue_after_network_drop(
        handle,
        limit_out,
        "claude-cli",
        started_work=lambda: False,
        run_again=fail_if_called,
        user_text="Hi",
        resume=None,
    )
    assert res1.status == "error"

    tool_out = _Outcome("error", "ECONNREFUSED", {}, None, None, tool_error=True)
    res2 = await network_resume.continue_after_network_drop(
        handle,
        tool_out,
        "claude-cli",
        started_work=lambda: True,
        run_again=fail_if_called,
        user_text="Hi",
        resume=None,
    )
    assert res2.status == "error"


async def test_transient_online_network_error_retries_and_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "TRANSIENT_BACKOFF_S", 0.005)
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(True))
    handle, _ = _make_handle(tmp_path)
    attempts = 0

    async def run_again(_p: str, _c: str | None) -> _Outcome:
        nonlocal attempts
        attempts += 1
        return _Outcome("error", "socket hang up", {}, None, None)

    initial = _Outcome("error", "socket hang up", {}, None, None)
    out = await network_resume.continue_after_network_drop(
        handle,
        initial,
        "claude-cli",
        started_work=lambda: False,
        run_again=run_again,
        user_text="Hi",
        resume=None,
    )
    assert out.status == "error"
    assert attempts == network_resume.MAX_TRANSIENT_RETRIES


async def test_hosted_failover_resumes_after_network_drop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network_resume, "INITIAL_POLL_DELAY_S", 0.01)
    monkeypatch.setattr(network_resume, "MAX_POLL_DELAY_S", 0.02)
    probes = iter([False, True])
    monkeypatch.setattr(network_resume, "probe_internet", lambda: _async_val(next(probes, True)))

    async def fake_run_once(
        handle: TurnHandle, prompt: str, runner: str, resume: str | None, **_kwargs: Any
    ) -> _Outcome:
        del handle, runner
        assert network_resume.CONTINUE_PROMPT in prompt
        assert resume == "hosted-vs"
        return _Outcome("done", None, {}, None, "hosted-vs")

    monkeypatch.setattr(rc, "_run_cli_once", fake_run_once)
    handle, events = _make_handle(tmp_path, vendor_session="hosted-vs")
    initial = _Outcome("error", "connection reset by peer", {}, None, "hosted-vs")

    outcome, _ = await _hosted_failover(
        handle,
        initial,
        "codex-cli",
        {},
        started_work=lambda: True,
        resume="hosted-vs",
    )
    assert outcome.status == "done"
    kinds = [e["payload"]["kind"] for e in events if e["kind"] == "notice"]
    assert kinds == [network_resume.NETWORK_WAITING_KIND, network_resume.NETWORK_RESUMED_KIND]


async def _async_val(value: bool) -> bool:
    return value
