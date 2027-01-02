"""Follow the previous exchange into the real input of every chat planner."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios import devin_auth
from dodaios.agent_chat import dodaios_harness as harness
from dodaios.agent_chat import runner_acp
from dodaios.agent_chat import runner_cli as cli
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import devin as devin_runner
from dodaios.agent_chat.runner_cli import turn
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.service import EXTERNAL_RUNTIME_RUNNERS
from dodaios.agent_runtimes.base import RuntimeLaunch
from dodaios.workspace import custom_clis

PERSON = "My reference is LANTERN-4837."
ANSWER = "The trail is Juniper Ridge."
QUESTION = "Which reference and trail?"
PRIVATE = "Private profile data outside the chat"


@pytest.fixture
def planners(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    """Replace installation and account discovery. Never execute a vendor binary."""
    class Brain:
        async def render_surface_prompt(self, **kwargs: Any) -> tuple[str, str]:
            return PRIVATE, ""

    monkeypatch.setattr(harness, "_brain", Brain)
    monkeypatch.setattr(harness, "identity_dir", lambda: tmp_path)
    monkeypatch.setattr(harness, "control_key", lambda: None)
    monkeypatch.setattr(cli, "_account_env", lambda name: {})
    monkeypatch.setattr(cli, "_registry_env", lambda name, env: {})
    monkeypatch.setattr(cli, "_which", lambda *names: names[0])
    monkeypatch.setattr(devin_auth, "login_present", lambda: True)
    monkeypatch.setattr(devin_runner, "resolve_devin_binary", lambda: "devin")
    monkeypatch.setattr(cli, "read_codex_models", lambda **kwargs: [])
    monkeypatch.setattr(cli, "_agy_catalog_cached", lambda: [])
    for name in CLI_RUNNERS - {"custom-cli", "devin-cloud-cli", "glm-cli"}:
        monkeypatch.setattr(cli, name.removesuffix("-cli") + "_argv_prefix", lambda: ["test"])
    monkeypatch.setattr(custom_clis, "workspace_clis_dir", lambda: tmp_path / "clis")
    monkeypatch.setattr(custom_clis, "workspace_clis_path", lambda: tmp_path / "clis/custom.json")
    entry = custom_clis.create_custom_cli(
        "Example", "example", headless_command="example -p {prompt}"
    )
    return "custom-" + entry.id


async def _identity(runner: str, *, resume: str | None = None) -> harness.Identity:
    return await harness.build_identity(
        session_id="lead-test",
        turn_id="switch",
        user_text=QUESTION,
        history=[
            make_event("user_message", {"text": "old text " * 4000}),
            make_event("user_message", {"text": PERSON}),
            make_event("assistant_text", {"text": ANSWER, "turn_id": "previous"}),
        ],
        resume=resume,
        with_file=runner in cli._CLAUDE_CODE_RUNNERS,
    )


def _input(plan: Any) -> str:
    if plan.acp is not None:
        return str(plan.acp.prompt_text)
    if plan.shape == "claude" and plan.stdin_text:
        message = json.loads(plan.stdin_text)["message"]["content"]
        if "--append-system-prompt-file" in plan.argv:
            path = Path(plan.argv[plan.argv.index("--append-system-prompt-file") + 1])
            return path.read_text(encoding="utf-8") + message
        return str(message)
    return str(plan.stdin_text or plan.argv[-1])


def _check(text: str) -> None:
    assert text.count(PERSON) == text.count(ANSWER) == text.count(QUESTION) == 1
    assert text.index(PERSON) < text.index(ANSWER) < text.index(QUESTION)


@pytest.mark.parametrize("runner", sorted(CLI_RUNNERS))
@pytest.mark.parametrize("tools", [False, True])
async def test_fresh_chat_input(
    runner: str, tools: bool, planners: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if tools:
        monkeypatch.setattr(harness, "endpoint", lambda: "http://127.0.0.1:1/api/control/mcp/")
        monkeypatch.setattr(harness, "control_key", lambda: "test-only")
    identity = await _identity(runner)
    extra: dict[str, Any] = {"provider": planners} if runner == "custom-cli" else {}
    if runner in {"devin-cli", "devin-cloud-cli"}:
        extra.update({"turn_id": "switch", "thread": SimpleNamespace(folder=lambda: "")})
    plan = cli._PLANNERS[runner](
        prompt=QUESTION, cwd=tmp_path, identity=identity, resume=None, model="", effort="",
        permission_mode="ask", **extra,
    )
    try:
        visible = await asyncio.to_thread(_input, plan)
        _check(visible)
        recorded = cli.lead_model_input(
            runner=runner, prompt=QUESTION, identity=identity, resume=None,
            tools="--mcp-config" in plan.argv, model="", effort="",
        )
        _check(recorded.system + recorded.message)
        if runner == "custom-cli" or (runner in cli._CLAUDE_CODE_RUNNERS and not tools):
            assert PRIVATE not in visible
    finally:
        cli._release_plan(plan)
        harness.remove_identity_file(identity.path)


@pytest.mark.parametrize("runtime", sorted(EXTERNAL_RUNTIME_RUNNERS))
async def test_runtime_prompt_contains_the_exchange(
    runtime: str, planners: str, tmp_path: Path
) -> None:
    runner = EXTERNAL_RUNTIME_RUNNERS[runtime]
    session = SimpleNamespace(session_id="society:example", runtime=runtime, permission_mode="ask")
    plan = runner_acp._plan(
        SimpleNamespace(turn_id="t", session=session),
        RuntimeLaunch(argv=["test"], env={}, cwd=tmp_path),
        SimpleNamespace(auto_approve=False, route=SimpleNamespace(model="m", context_window=0)),
        None, None, prompt=QUESTION, plan_mode=False, resume=None, client_version="test",
        identity=await _identity(runner),
    )
    _check(_input(plan))


async def test_session_placeholder_alone_cannot_resume_a_custom_chat(
    planners: str, tmp_path: Path
) -> None:
    custom_clis.update_custom_cli(
        planners.removeprefix("custom-"), headless_command="example --id {session}"
    )
    session = SimpleNamespace(provider=planners, vendor_session="stale", surface="jarvis")
    resume = await turn._turn_resume(SimpleNamespace(session=session), "custom-cli", True)
    assert resume is None
    plan = cli.plan_custom_cli(
        provider=planners, prompt=QUESTION, cwd=tmp_path, resume=resume,
        identity=await _identity("custom-cli", resume=resume),
    )
    assert plan.stdin_text
    _check(plan.stdin_text)
    assert PRIVATE not in plan.stdin_text
    assert plan.vendor_session is None


async def test_resumed_custom_chat_only_catches_up(planners: str, tmp_path: Path) -> None:
    custom_clis.update_custom_cli(
        planners.removeprefix("custom-"), headless_resume="example --resume {session}"
    )
    session = SimpleNamespace(provider=planners, vendor_session="active", surface="jarvis")
    resume = await turn._turn_resume(SimpleNamespace(session=session), "custom-cli", True)
    assert resume == "active"
    identity = await _identity("custom-cli", resume=resume)
    identity.catchup = "From a side conversation. "
    plan = cli.plan_custom_cli(
        provider=planners, prompt=QUESTION, cwd=tmp_path, resume=resume, identity=identity
    )
    assert plan.stdin_text == identity.catchup + QUESTION
    assert plan.vendor_session == resume


async def test_history_survives_an_unwritable_identity_file(
    planners: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(*args: Any, **kwargs: Any) -> None:
        raise OSError("read-only storage")

    monkeypatch.setattr(harness, "write_identity_file", unavailable)
    monkeypatch.setattr(harness, "mcp_config_json", lambda *_: '{"mcpServers": {}}')
    identity = await _identity("claude-cli")
    plan = cli.plan_claude(
        prompt=QUESTION, cwd=tmp_path, identity=identity, resume=None, model="", effort="",
        permission_mode="ask",
    )
    assert "--append-system-prompt-file" not in plan.argv
    assert "--mcp-config" in plan.argv
    text = _input(plan)
    _check(text)
    assert PRIVATE not in text
