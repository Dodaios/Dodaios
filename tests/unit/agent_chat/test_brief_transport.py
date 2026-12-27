"""Preserve a complete work order across the runner boundary, including retries."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from dodaios.agent_chat import dodaios_harness, runner_acp, runner_api, runner_cli
from dodaios.agent_chat import provider_failover as pf
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import agy, turn
from dodaios.agent_chat.runner_cli.drive import _Outcome, _runner_plan_kwargs
from dodaios.agent_chat.runner_cli.plans import _PLANNERS
from dodaios.agent_chat.runner_cli.turn_models import turn_model_ladder
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.tools import READ_ONLY_TOOLS
from dodaios.agent_chat.turn_prompts import ASK_PROTOCOL
from dodaios.agent_runtimes import RUNNER_RUNTIMES
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.agent_runtimes.base import RuntimeLaunch, RuntimeTurn
from dodaios.agent_runtimes.model_map import ModelRoute
from dodaios.workspace import custom_clis
from tests.fakes.fake_runtime_brain import ReplayRuntimeBrain

_REQUEST = 'Support offline edits to "Café". Keep the format.'
_ORDER = _REQUEST + '\n\nContext:\n' + 'field Δ, ' * 750 + '\n\nDone when:\nVerify byte equality.'


@pytest.fixture
def handle(tmp_path, monkeypatch):
    store = AgentChatStore(":memory:")
    session = store.create_session(
        provider="openai-codex", model="selected", effort="high", permission_mode="plan",
        cwd=str(tmp_path), surface="agent", account_id="account-a",
    )
    monkeypatch.setattr(pf, "_state_path", lambda: tmp_path / "failover.json")
    monkeypatch.setattr(pf, "check_preemptive_switch", lambda *a, **kw: None)
    monkeypatch.setattr(pf, "choose_reactive_target", lambda *a, **kw: None)
    monkeypatch.setattr(turn, "_ensure_seat_watch", lambda: None)
    try:
        yield runner_api.TurnHandle(
            session=session, turn_id="active", emit=AsyncMock(), request_approval=AsyncMock(),
            cancel=asyncio.Event(), control_service=SimpleNamespace(store=store),
        )
    finally:
        store.close()


@pytest.fixture
def planners(tmp_path, monkeypatch):
    for name in ("claude", "codex", "agy", "cursor", "grok", "opencode", "kimi", "dsh", "devin"):
        monkeypatch.setattr(runner_cli, f"{name}_argv_prefix", lambda n=name: [n])
    monkeypatch.setattr(runner_cli, "_which", lambda binary: binary)
    monkeypatch.setattr(runner_cli, "_registry_env", lambda name, _base: {"TEST_SEAT": name})
    monkeypatch.setattr(runner_cli, "_account_env", lambda name: {"TEST_SEAT": name})
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: [])
    monkeypatch.setattr(agy, "_agy_catalog_is_live", lambda: False)
    monkeypatch.setattr("dodaios.devin_auth.login_present", lambda: True)
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: None)
    monkeypatch.setattr(custom_clis, "workspace_clis_dir", lambda: tmp_path)
    monkeypatch.setattr(custom_clis, "workspace_clis_path", lambda: tmp_path / "custom.json")
    entry = custom_clis.create_custom_cli(
        "Local", "local", headless_command="local --stdin",
        headless_resume="local --session {session} --input {prompt}",
    )
    return "custom-" + entry.id


def _wire(plan) -> list[str]:
    parts = list(plan.argv)
    if plan.acp:
        frame = plan.acp._prompt_request()
        assert frame["method"] == "session/prompt"
        parts.extend(block["text"] for block in frame["params"]["prompt"])
    elif plan.stdin_text and plan.shape == "claude":
        parts.append(json.loads(plan.stdin_text)["message"]["content"])
    elif plan.stdin_text:
        parts.append(plan.stdin_text)
    return parts


@pytest.mark.parametrize("runner", sorted(_PLANNERS))
@pytest.mark.parametrize("resume", [None, "prior"])
def test_active_work_order_is_one_intact_payload(handle, planners, tmp_path, runner, resume):
    framed = turn._frame_coding_prompt(_ORDER, runner, handle, new_conversation=not resume)
    extra = _runner_plan_kwargs(handle, runner)
    if runner == "custom-cli":
        extra["provider"] = planners
    plan = _PLANNERS[runner](
        prompt=framed, cwd=tmp_path, model="selected", effort="high", permission_mode="plan",
        resume=resume, **extra,
    )
    parts = _wire(plan)
    assert sum(part.count(_ORDER) for part in parts) == 1
    assert sum(part.count(_REQUEST) for part in parts) == 1
    if runner not in runner_cli._CLAUDE_CODE_RUNNERS:
        assert sum(part.count(ASK_PROTOCOL) for part in parts) == int(not resume)
    if plan.acp:
        assert plan.acp.resume == resume
        if runner.startswith("devin"):
            # Devin reads the mode and model from the live thread, not from the plan.
            assert plan.acp.thread.mode() == "plan"
            assert plan.acp.thread.model() == "selected"
        else:
            assert plan.acp.auto_deny and not plan.acp.auto_allow
            assert plan.acp.model == "selected"
    elif runner not in {"dsh-cli", "custom-cli"}:
        assert "selected" in plan.argv
    if runner == "codex-cli":
        assert 'sandbox_mode="read-only"' in plan.argv
        assert "model_reasoning_effort=high" in plan.argv
    if runner == "claude-cli":
        assert plan.argv[plan.argv.index("--permission-mode") + 1] == "plan"
        assert plan.argv[plan.argv.index("--effort") + 1] == "high"


@pytest.mark.parametrize("remote", ["cloud", "ssh", "local"])
async def test_local_catalog_cannot_silently_change_the_chosen_model(
    handle, tmp_path, planners, monkeypatch, remote,
):
    monkeypatch.setattr(agy, "_agy_catalog_is_live", lambda: True)
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: [{"id": "local"}])
    kwargs = {
        "prompt": _ORDER, "cwd": tmp_path, "model": "selected", "effort": "high",
        "permission_mode": "plan", "resume": None,
    }
    if remote == "local":
        # A thread's model is checked before the plan is made.
        monkeypatch.setattr(runner_cli, "_agy_catalog_is_live", lambda: True)
        monkeypatch.setattr(runner_cli, "read_agy_models_for_turn", lambda _m: [{"id": "local"}])
        with pytest.raises(runner_cli.CliUnavailable, match="selected"):
            await turn_model_ladder("agy-cli", handle.session, None, handle)
        return
    token = runner_cli._REMOTE_PLANNING.set(remote == "ssh")
    try:
        plan = agy.plan_agy(**kwargs, cloud=remote == "cloud")
    finally:
        runner_cli._REMOTE_PLANNING.reset(token)
    assert plan.argv[plan.argv.index("--model") + 1] == "selected"
    assert plan.stdin_text == _ORDER


@pytest.mark.parametrize("template", ["local {prompt} {prompt}", "A=1 {prompt} -p"])
def test_ambiguous_template_is_refused_before_the_cli_runs(tmp_path, planners, template):
    entry = custom_clis.create_custom_cli("Example", "custom", headless_command=template)
    with pytest.raises(runner_cli.CliUnavailable, match="only once"):
        runner_cli.plan_custom_cli(provider="custom-" + entry.id, prompt=_ORDER, cwd=tmp_path)


@pytest.mark.parametrize("runner", sorted(RUNNER_RUNTIMES))
def test_external_runtime_gets_the_complete_acp_message(handle, tmp_path, runner):
    runtime = RUNNER_RUNTIMES[runner]
    route = ModelRoute("test", "selected", "", "chat_completions", None)
    launch = RuntimeLaunch([runtime], {}, tmp_path, acp_resume="previous")
    session = replace(handle.session, runtime=runtime)
    spec = RuntimeTurn("test", "Test", session.session_id, tmp_path, route, "previous", False)
    plan = runner_acp._plan(
        replace(handle, session=session), launch, spec, None, None,
        prompt=_ORDER, plan_mode=True, identity=None, resume="previous", client_version="test",
    )
    assert sum(part.count(_ORDER) for part in _wire(plan)) == 1
    assert plan.acp.auto_deny and plan.acp.resume == "previous"
    assert plan.acp.context_model == "selected"


@pytest.mark.parametrize("resume", [None, "prior"])
async def test_repeated_handshake_replies_cannot_duplicate_the_order(tmp_path, resume):
    runtime = AcpTurn("turn", str(tmp_path), _ORDER, resume=resume, mode="plan")
    io = SimpleNamespace(write=AsyncMock(), emit=AsyncMock())
    opening = json.loads(runtime.opening_frame())
    init = {"id": opening["id"], "result": {"agentCapabilities": {"loadSession": True}}}
    await runtime.on_message(init, io)
    await runtime.on_message(init, io)
    [create] = [call.args[0] for call in io.write.await_args_list]
    assert create["method"] == ("session/load" if resume else "session/new")
    session = {"id": create["id"], "result": {
        "sessionId": "prior", "modes": {"availableModes": [{"id": "plan"}]},
    }}
    await runtime.on_message(session, io)
    await runtime.on_message(session, io)
    setup = io.write.await_args.args[0]
    assert setup["method"] == "session/set_mode"
    await runtime.on_message({"id": setup["id"], "result": {}}, io)
    await runtime.on_message({"id": setup["id"], "result": {}}, io)
    await runtime.on_message(session, io)
    frames = [call.args[0] for call in io.write.await_args_list]
    assert len(frames) == 3
    assert frames[-1]["method"] == "session/prompt"
    assert frames[-1]["params"]["prompt"] == [{"type": "text", "text": _ORDER}]


@pytest.mark.parametrize("provider", sorted(runner_api.BRAIN_BY_PROVIDER))
async def test_api_provider_receives_order_as_current_user_content(handle, monkeypatch, provider):
    calls, requests = [], []

    class Capture(ReplayRuntimeBrain):
        def complete(self, request):
            requests.append(request)
            return super().complete(request)

    def build(chosen_provider, model):
        calls.append((chosen_provider, model))
        return Capture()

    monkeypatch.setattr(runner_api, "build_brain", build)
    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda *_: "")
    monkeypatch.setattr("dodaios.agent_chat.ollama_coding.checked_root", AsyncMock())
    handle = replace(handle, session=replace(handle.session, provider=provider))
    await runner_api.run_api_turn(handle, _ORDER)
    assert calls == [(provider, "selected")]
    [req] = requests
    assert [(m.role, m.content) for m in req.messages] == [("user", _ORDER)]
    assert _REQUEST not in req.system
    assert req.tools and all(t["name"] in READ_ONLY_TOOLS for t in req.tools)


@pytest.mark.parametrize("error,progress", [
    ("model does not exist", False),
    ("command not found: formatter", False),
    ("file does not exist", False),
    ("session not found", True),
])
async def test_failure_after_output_or_unrelated_missing_item_never_replays(
    handle, monkeypatch, error, progress,
):
    handle = replace(handle, session=replace(handle.session, vendor_session="existing"))
    attempts = []

    async def once(active, prompt, runner, resume, **kwargs):
        attempts.append((prompt, runner, resume, runner_cli.ACCOUNT_OVERRIDE.get()))
        assert active.session == handle.session
        if progress:
            await active.emit(make_event("assistant_text", {"text": "Inspected two files."}))
        return _Outcome("error", error, {}, None, resume)

    monkeypatch.setattr(runner_cli, "_run_cli_once", once)
    await runner_cli.run_cli_turn(handle, _ORDER, "codex-cli")
    assert attempts == [(_ORDER, "codex-cli", "existing", "account-a")]


async def test_resumed_tool_recovery_continues_without_resending_order(handle, monkeypatch):
    attempts = []

    async def once(active, prompt, runner, resume, **kwargs):
        attempts.append((prompt, resume))
        if not resume:
            await active.emit(make_event("tool_call", {"call_id": "c1", "name": "Read"}))
            return _Outcome("error", "tool not found", {}, None, "conversation")
        return _Outcome("done", None, {}, None, resume)

    monkeypatch.setattr(runner_cli, "_run_cli_once", once)
    await runner_cli.run_cli_turn(handle, _ORDER, "codex-cli")
    assert len(attempts) == 2
    assert attempts[0][0].count(_ORDER) == 1
    assert attempts[1][1] == "conversation" and _REQUEST not in attempts[1][0]


@pytest.mark.parametrize("progress", [True, False])
async def test_live_provider_switch_hands_over_current_brief_separately(handle, progress):
    store = handle.control_service.store
    sid = handle.session.session_id
    events = [
        make_event("user_message", {"text": "Previous request"}),
        make_event("turn_started", {"turn_id": "prior"}),
        make_event("turn_finished", {"turn_id": "prior", "status": "done"}),
        make_event("user_message", {"text": _ORDER, "typed": _REQUEST}),
        make_event("notice", {"kind": "message_dequeued"}),
        make_event("turn_started", {"turn_id": "active"}),
    ]
    if progress:
        events.extend([
            make_event("assistant_text", {"text": "Step already completed", "turn_id": "active"}),
            make_event("user_message", {"text": "Steer update", "steered": True}),
        ])
    for event in events:
        store.append_event(sid, event)
    decision = pf.FailoverDecision(
        "switch", "limit", "codex-cli", "codex", "claude-cli", "claude", "next-model"
    )
    moved, runner, pending = await turn._apply_provider_failover(handle, decision)
    prompt = await turn._provider_handover_prompt(
        moved, decision, runner, pending, _ORDER, progress,
    )
    assert prompt.count(_ORDER) == prompt.count(_REQUEST) == 1
    assert "Previous request" in prompt
    assert store.get_session(sid).pending_handover == ""
    if progress:
        assert "Step already completed" in prompt and "Steer update" in prompt
