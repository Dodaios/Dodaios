"""ClaudeCliBrain — the Anthropic subscription (CLI) brain.

The invocation builder is pure on purpose: what this brain gets wrong is not
"the subprocess failed" but "the answer came back in the wrong SHAPE", and shape
is decided entirely by argv plus the stdin payload. Testing that pair directly
catches the failure that matters without spawning a CLI.
"""

from __future__ import annotations

import pytest

from dodaios.core.protocols import BrainMessage, BrainRequest
from dodaios.plugins.brain.claude_cli import ClaudeCliBrain


def _req(system: str = "CONTRACT", user: str = "payload") -> BrainRequest:
    return BrainRequest(
        messages=(BrainMessage(role="user", content=user),),
        system=system,
        max_tokens=8000,
        stream=True,
    )


def test_structured_mode_forwards_the_system_contract_verbatim() -> None:
    """A structured caller's system prompt IS the product and must survive.

    Without this the CLI wrapper replaces the contract with "answer in one to
    three short sentences", which returns a plausible non-brief — the invisible
    degradation this whole provider exists to avoid.
    """
    brain = ClaudeCliBrain(structured_prompts=True)
    argv, prompt = brain.build_invocation(_req(system="WRITE A BRIEF", user="do X"))
    assert "WRITE A BRIEF" in " ".join(argv) or "WRITE A BRIEF" in prompt
    assert "do X" in prompt


def test_conversational_mode_does_not_leak_the_router_prompt() -> None:
    """A voice turn stays short and never carries the heavy tool prompt."""
    brain = ClaudeCliBrain(structured_prompts=False)
    _argv, prompt = brain.build_invocation(_req(system="ROUTER PROMPT WITH TOOLS", user="hello"))
    assert "ROUTER PROMPT WITH TOOLS" not in prompt
    assert "hello" in prompt


def test_invocation_disables_tools_and_pins_print_mode() -> None:
    """The brain answers; it must not be able to edit files or run commands."""
    brain = ClaudeCliBrain(structured_prompts=True)
    argv, _prompt = brain.build_invocation(_req())
    assert "-p" in argv or "--print" in argv
    joined = " ".join(argv)
    assert "--disallowed-tools" in joined or "--allowed-tools" in joined


def test_model_is_only_passed_when_configured() -> None:
    """No model id is hardcoded (AP-21) — the CLI's own default wins."""
    default_argv, _ = ClaudeCliBrain().build_invocation(_req())
    assert "--model" not in default_argv
    pinned_argv, _ = ClaudeCliBrain(model="haiku").build_invocation(_req())
    assert "--model" in pinned_argv
    assert "haiku" in pinned_argv


def test_cli_timeout_override_is_honoured() -> None:
    """A slow background caller may buy more time than the voice-tier cap."""
    assert ClaudeCliBrain(cli_timeout_s=300).cli_timeout_s == pytest.approx(300.0)
    assert ClaudeCliBrain().cli_timeout_s > 0
    # A nonsense value falls back to the default rather than disabling the cap.
    assert ClaudeCliBrain(cli_timeout_s=0).cli_timeout_s > 0
    assert ClaudeCliBrain(cli_timeout_s="nonsense").cli_timeout_s > 0  # type: ignore[arg-type]


def test_tool_turns_are_refused_not_confabulated() -> None:
    """The CLI path cannot emit tool calls; saying so lets the manager delegate."""
    assert ClaudeCliBrain().can_call_tools() is False
    assert ClaudeCliBrain().supports_vision is False


def test_subscription_probe_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """The resolver calls this on every candidate; an exception there would kill
    a turn that should merely have skipped one provider."""

    def _explode() -> object:
        raise OSError("no keychain on this host")

    monkeypatch.setattr("dodaios.claude_auth.ClaudeAuthService", lambda *a, **k: _explode())
    assert ClaudeCliBrain.subscription_connected() is False


def test_api_key_login_does_not_masquerade_as_a_subscription(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(
        "dodaios.claude_auth.ClaudeAuthService",
        lambda: SimpleNamespace(status=lambda: SimpleNamespace(connected=True, mode="api_key")),
    )
    assert ClaudeCliBrain.subscription_connected() is False


async def test_complete_raises_a_clear_error_when_the_cli_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A headless host with no CLI gets an actionable message, never a hang."""
    monkeypatch.setattr("dodaios.plugins.brain.claude_cli._resolve_claude_binary", lambda: None)
    brain = ClaudeCliBrain(structured_prompts=True)
    with pytest.raises(RuntimeError, match="Claude CLI"):
        async for _delta in brain.complete(_req()):
            pass


_FAST_FLAGS = frozenset(
    {
        "--tools",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--effort",
    }
)


def test_structured_turns_shed_startup_weight_the_cli_supports() -> None:
    """A structured turn is pure writing: no tools, no MCP servers, no skills,
    no saved session. Every one of those is cold-start cost on a call the user
    is waiting through (27.5 s -> 16.4 s measured on the composer's payload)."""
    brain = ClaudeCliBrain(structured_prompts=True)
    argv, _prompt = brain.build_invocation(_req(), cli_flags=_FAST_FLAGS)
    assert "--tools" in argv
    assert argv[argv.index("--tools") + 1] == ""
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv


def test_an_older_cli_never_sees_a_flag_it_would_die_on() -> None:
    """An unknown option makes the CLI exit with a usage error instead of an
    answer — a speed-up that bricks the writer on an older install (§3).
    ``--strict-mcp-config`` is no speed-up: without it the turn could act
    through the person's own MCP servers, so it is always sent."""
    brain = ClaudeCliBrain(structured_prompts=True)
    for flags in (frozenset(), None):
        argv, _prompt = brain.build_invocation(_req(), cli_flags=flags)
        for flag in _FAST_FLAGS - {"--strict-mcp-config"}:
            assert flag not in argv
        assert "--strict-mcp-config" in argv


def test_the_callers_reasoning_effort_is_forwarded() -> None:
    """A graded effort is forwarded; an older CLI never sees the flag."""
    from dodaios.core.protocols import BrainMessage, BrainRequest

    req = BrainRequest(
        messages=(BrainMessage(role="user", content="payload"),),
        system="CONTRACT",
        reasoning_effort="medium",
        stream=True,
    )
    brain = ClaudeCliBrain(structured_prompts=True)
    argv, _prompt = brain.build_invocation(req, cli_flags=_FAST_FLAGS)
    assert argv[argv.index("--effort") + 1] == "medium"
    bare, _prompt = brain.build_invocation(req, cli_flags=frozenset())
    assert "--effort" not in bare


def test_none_maps_to_the_lowest_cli_effort() -> None:
    """The composer asks for no thinking. The CLI has no off switch, so
    ``low`` is the cheapest level it will run — same as Antigravity."""
    from dodaios.core.protocols import BrainMessage, BrainRequest

    req = BrainRequest(
        messages=(BrainMessage(role="user", content="payload"),),
        system="CONTRACT",
        reasoning_effort="none",
        stream=True,
    )
    brain = ClaudeCliBrain(structured_prompts=True)
    argv, _prompt = brain.build_invocation(req, cli_flags=_FAST_FLAGS)
    assert argv[argv.index("--effort") + 1] == "low"


def test_conversational_turns_keep_their_shape() -> None:
    """The lean set belongs to structured briefs; the voice path deliberately
    keeps its read-only lookups, but not the person's MCP servers."""
    brain = ClaudeCliBrain(structured_prompts=False)
    argv, _prompt = brain.build_invocation(_req(), cli_flags=_FAST_FLAGS)
    assert "--tools" not in argv
    assert "--strict-mcp-config" in argv


def test_the_flag_probe_reads_the_clis_own_help(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ground truth over version guesswork: the help text is the CLI's own
    statement of what it accepts."""
    from types import SimpleNamespace

    from dodaios.plugins.brain import claude_cli

    claude_cli.reset_flag_probe_cache()
    monkeypatch.setattr(claude_cli, "_resolve_claude_binary", lambda: "claude")
    monkeypatch.setattr(
        claude_cli.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            stdout="Options:\n  --tools <tools...>\n  --effort <level>\n"
        ),
    )
    try:
        flags = claude_cli._probe_supported_flags()  # noqa: SLF001
        assert {"--tools", "--effort"} <= flags
        assert "--strict-mcp-config" not in flags
    finally:
        claude_cli.reset_flag_probe_cache()


def test_a_failed_probe_degrades_to_the_minimal_invocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No probe answer means no gated flag — slower, never broken."""
    from dodaios.plugins.brain import claude_cli

    def _boom(*_args: object, **_kwargs: object) -> object:
        raise OSError("no spawn on this host")

    claude_cli.reset_flag_probe_cache()
    monkeypatch.setattr(claude_cli, "_resolve_claude_binary", lambda: "claude")
    monkeypatch.setattr(claude_cli.subprocess, "run", _boom)
    try:
        assert claude_cli._probe_supported_flags() == frozenset()  # noqa: SLF001
    finally:
        claude_cli.reset_flag_probe_cache()


def test_a_contract_too_long_for_one_command_line_travels_on_stdin() -> None:
    """Windows refuses a command line over 32,767 characters (WinError 206):
    every browser turn of a society agent died at spawn. The contract then
    rides on stdin, verbatim, and argv stays short.

    The budget is per platform (Linux caps one argument at 128 KiB, not the
    whole line at 32 KiB), so the contract is sized against this host's budget
    rather than a Windows-only constant."""
    from dodaios.plugins.brain import claude_cli

    budget = claude_cli._ARGV_BUDGET  # noqa: SLF001
    brain = ClaudeCliBrain(structured_prompts=True)
    contract = "RULE " * (budget // 5 + 1_000)
    argv, prompt = brain.build_invocation(
        _req(system=contract, user="do X"), cli_flags=frozenset({"--system-prompt"})
    )
    assert "--system-prompt" not in argv
    assert sum(len(arg) for arg in argv) < budget
    assert contract.strip() in prompt and "do X" in prompt
    # A short contract keeps its dedicated flag.
    argv, _ = brain.build_invocation(_req(), cli_flags=frozenset({"--system-prompt"}))
    assert "--system-prompt" in argv


def test_structured_system_prompt_preserves_multiturn_assistant_messages() -> None:
    """When the system contract rides in --system-prompt, multi-turn assistant
    history must still reach stdin with role framing rather than being dropped."""
    req = BrainRequest(
        messages=(
            BrainMessage(role="user", content="Step 1"),
            BrainMessage(role="assistant", content="Result 1"),
            BrainMessage(role="user", content="Step 2"),
        ),
        system="RETURN JSON",
        max_tokens=1000,
        stream=True,
    )
    argv, payload = ClaudeCliBrain(structured_prompts=True).build_invocation(req)
    assert "--system-prompt" in argv
    assert "User: Step 1" in payload
    assert "Assistant: Result 1" in payload
    assert "User: Step 2" in payload


class _FakeStdin:
    def write(self, data: bytes) -> None:
        del data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None


class _FakeProc:
    def __init__(self, stdout: bytes, stderr: bytes = b"", returncode: int = 0) -> None:
        self.stdin = _FakeStdin()
        self.pid = 9001
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return self.returncode


@pytest.mark.asyncio
async def test_complete_raises_on_nonzero_returncode_even_with_stdout(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression guard for #6.5: CLI auth/quota/billing errors printed to
    stdout with non-zero exit must raise (triggering fallback), never return
    as an assistant reply. The log says that it failed, not the CLI's text:
    that can quote the conversation."""
    from dodaios.plugins.brain import claude_cli

    monkeypatch.setattr(claude_cli, "_resolve_claude_binary", lambda: "claude")
    monkeypatch.setattr(claude_cli, "_supported_flags", frozenset())

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProc:
        return _FakeProc(stdout=b"Error: Credit balance is too low", stderr=b"", returncode=1)

    monkeypatch.setattr(claude_cli.asyncio, "create_subprocess_exec", _fake_exec)

    brain = ClaudeCliBrain()
    with pytest.raises(RuntimeError, match="exit status 1.*Credit balance is too low"):
        async for _delta in brain.complete(_req()):
            pass
    assert "exited with status 1" in caplog.text
    assert "Credit balance" not in caplog.text


@pytest.mark.asyncio
async def test_complete_yields_answer_on_zero_returncode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.plugins.brain import claude_cli

    monkeypatch.setattr(claude_cli, "_resolve_claude_binary", lambda: "claude")
    monkeypatch.setattr(claude_cli, "_supported_flags", frozenset())

    env: dict[str, str] = {}

    async def _fake_exec(*_args: object, **kwargs: dict[str, str]) -> _FakeProc:
        env.update(kwargs["env"])
        return _FakeProc(stdout=b"All set.", stderr=b"", returncode=0)

    monkeypatch.setattr(claude_cli.asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "made-up-token")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")

    brain = ClaudeCliBrain()
    deltas = [d async for d in brain.complete(_req())]
    # A key in the app's environment would win over the plan login.
    assert "PATH" in env and not {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"} & env.keys()
    # Behind a company gateway its token is the login.
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://gateway.example")
    kept = claude_cli._plan_env()
    assert kept.items() >= {("ANTHROPIC_AUTH_TOKEN", "made-up-token")}
    assert "ANTHROPIC_API_KEY" not in kept
    assert [d.content for d in deltas if d.content] == ["All set."]
    assert any(d.finish_reason == "stop" for d in deltas)


async def test_the_plans_cli_gets_no_key_that_bills_per_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.plugins.brain import claude_cli

    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.setenv(name, "CANARY")
    monkeypatch.setattr(claude_cli, "_resolve_claude_binary", lambda: "claude")
    monkeypatch.setattr(claude_cli, "_supported_flags", frozenset())
    seen: dict[str, str] = {}

    async def _fake_exec(*_args: object, env: dict[str, str], **_kwargs: object) -> _FakeProc:
        seen.update(env)
        return _FakeProc(stdout=b"All set.", stderr=b"", returncode=0)

    monkeypatch.setattr(claude_cli.asyncio, "create_subprocess_exec", _fake_exec)
    async for _delta in ClaudeCliBrain().complete(_req()):
        pass
    assert seen["PATH"] and "CANARY" not in seen.values()
