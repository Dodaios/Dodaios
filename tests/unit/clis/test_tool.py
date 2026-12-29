"""Unit tests for ``CliTool`` — binary guard, output truncation, usage logging.

The tool runs a real subprocess. To stay portable (no dependency on an installed
CLI), the test spec uses the Python interpreter itself as the "binary" and runs
``python -c "..."`` snippets. This exercises the exact subprocess + truncation +
usage-logging path the real ``cli_<name>`` tools use.
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

import pytest

from dodaios.clis.auth import CliAuthManager
from dodaios.clis.spec import AuthConfig, CliSpec, InstallMethods, RiskConfig
from dodaios.clis.tool import (
    MAX_HELP_STDOUT_CHARS,
    MAX_STDERR_CHARS,
    MAX_STDOUT_CHARS,
    CliTool,
    _noninteractive_env_for,
)
from dodaios.clis.usage_log import UsageLog
from dodaios.core.protocols import ExecutionContext


def _python_spec() -> CliSpec:
    binary = Path(sys.executable).name  # "python.exe" / "python"
    return CliSpec(
        name="pytool",
        display_name="Python Tool",
        description="test tool",
        homepage="",
        binary_name=binary,
        check_command=(binary, "--version"),
        version_parse_regex=r"(\d+\.\d+\.\d+)",
        install=InstallMethods(manual_url="https://python.org"),
        auth=AuthConfig(type="none"),
        risk=RiskConfig(default_tier="safe"),
    )


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(),
        user_utterance="",
        config={},
        memory_read=None,
    )


def _make_tool(tmp_path: Path) -> tuple[CliTool, UsageLog]:
    spec = _python_spec()
    usage = UsageLog(db_path=tmp_path / "usage.db")
    auth = CliAuthManager()
    return CliTool(spec, auth=auth, usage_log=usage), usage


def _script_command(tmp_path: Path, body: str, *, name: str = "s.py") -> str:
    """Write a Python script and return a ``python <path>`` command.

    Avoids shell-quoting pitfalls: ``CliTool`` runs ``shlex.split(command,
    posix=False)`` on Windows, which keeps inner double-quotes literal. Running
    a script file sidesteps inline ``-c "..."`` quoting entirely so the test is
    portable across platforms.
    """
    binary = Path(sys.executable).name
    script = tmp_path / name
    script.write_text(body, encoding="utf-8")
    return f"{binary} {script}"


def test_tool_name_is_prefixed() -> None:
    tool, _ = _make_tool(Path("."))
    assert tool.name == "cli_pytool"


def test_tool_exposes_display_name() -> None:
    tool, _ = _make_tool(Path("."))
    assert tool.display_name == "Python Tool"


def test_tool_risk_tier_from_spec() -> None:
    tool, _ = _make_tool(Path("."))
    assert tool.risk_tier == "safe"


@pytest.mark.asyncio
async def test_empty_command_rejected(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    result = await tool.execute({"command": "   "}, _ctx())
    assert result.success is False
    assert "command" in (result.error or "")


@pytest.mark.asyncio
async def test_binary_guard_rejects_other_binary(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    result = await tool.execute({"command": "rm -rf /"}, _ctx())
    assert result.success is False
    assert "must start with" in (result.error or "")


@pytest.mark.asyncio
async def test_successful_command_returns_exit_zero(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "print('hello')")
    result = await tool.execute({"command": cmd}, _ctx())
    assert result.success is True
    assert result.output["exit_code"] == 0
    assert "hello" in result.output["stdout"]
    assert result.output["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_nonzero_exit_is_failure(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "import sys; sys.exit(3)")
    result = await tool.execute({"command": cmd}, _ctx())
    assert result.success is False
    assert result.output["exit_code"] == 3
    assert "exit 3" in (result.error or "")


@pytest.mark.asyncio
async def test_stdout_is_truncated(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "print('x' * 20000)")
    result = await tool.execute({"command": cmd}, _ctx())
    assert result.success is True
    assert len(result.output["stdout"]) <= MAX_STDOUT_CHARS


@pytest.mark.asyncio
async def test_stderr_is_truncated(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "import sys; sys.stderr.write('e' * 20000)")
    result = await tool.execute({"command": cmd}, _ctx())
    assert len(result.output["stderr"]) <= MAX_STDERR_CHARS


@pytest.mark.asyncio
async def test_usage_logging_records_invocation(tmp_path: Path) -> None:
    tool, usage = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "print(1)")
    await tool.execute({"command": cmd}, _ctx())
    rows = usage.list_for("pytool", limit=10)
    assert len(rows) == 1
    assert rows[0].exit_code == 0
    assert rows[0].caller == "brain"
    # privacy: stdout is not persisted, only its length
    assert rows[0].stdout_len >= 1


@pytest.mark.asyncio
async def test_timeout_kills_and_logs_failure(tmp_path: Path) -> None:
    tool, usage = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "import time; time.sleep(10)")
    result = await tool.execute({"command": cmd, "timeout_s": 0.5}, _ctx())
    assert result.success is False
    assert "Timeout" in (result.error or "")
    rows = usage.list_for("pytool", limit=10)
    assert len(rows) == 1


# ---------------------------------------------------------------------------
# Non-interactive execution (live repro 2026-06-17).
#
# `gcloud billing budgets list` emitted an interactive
# "Would you like to enable and retry (y/N)?" prompt. Without prompt
# suppression + a closed stdin a prompting CLI can hang on stdin until the 60s
# timeout under pythonw.exe (no console). Two defenses: a per-CLI
# non-interactive env (gcloud -> CLOUDSDK_CORE_DISABLE_PROMPTS=1) and
# stdin=DEVNULL for every CLI.
# ---------------------------------------------------------------------------


def test_noninteractive_env_for_gcloud_disables_prompts() -> None:
    env = _noninteractive_env_for("gcloud")
    assert env.get("CLOUDSDK_CORE_DISABLE_PROMPTS") == "1"


def test_noninteractive_env_for_unknown_binary_is_empty() -> None:
    assert _noninteractive_env_for("python") == {}


@pytest.mark.asyncio
async def test_execute_injects_noninteractive_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Configure the policy table so the test binary gets a probe var, then
    # prove execute() actually merges _noninteractive_env_for() into the child.
    import dodaios.clis.tool as tool_mod

    binary = Path(sys.executable).name
    monkeypatch.setitem(
        tool_mod._NONINTERACTIVE_ENV, binary, {"JARVIS_NONINTERACTIVE_PROBE": "1"}
    )
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(
        tmp_path,
        "import os; print(os.environ.get('JARVIS_NONINTERACTIVE_PROBE', 'UNSET'))",
    )
    result = await tool.execute({"command": cmd}, _ctx())
    assert result.success is True
    assert "1" in result.output["stdout"]


# ---------------------------------------------------------------------------
# Help-aware stdout cap (self-documentation, 2026-06-17).
#
# `<cli> --help` is the model's self-discovery channel (CLI-first design). The
# normal 4000-char cap truncates a large top-level help (gcloud --help is ~18k
# chars) BEFORE its command-group list, so the model can't discover commands.
# A help invocation gets a larger cap.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_help_command_gets_larger_stdout_cap(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "print('h' * 10000)") + " --help"
    result = await tool.execute({"command": cmd}, _ctx())
    assert result.success is True
    assert len(result.output["stdout"]) > MAX_STDOUT_CHARS
    assert len(result.output["stdout"]) <= MAX_HELP_STDOUT_CHARS


@pytest.mark.asyncio
async def test_non_help_command_keeps_normal_cap(tmp_path: Path) -> None:
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(tmp_path, "print('h' * 10000)")
    result = await tool.execute({"command": cmd}, _ctx())
    assert len(result.output["stdout"]) <= MAX_STDOUT_CHARS


@pytest.mark.asyncio
async def test_stdin_is_devnull_so_reading_stdin_gets_eof(tmp_path: Path) -> None:
    # A command that reads stdin must get EOF immediately (DEVNULL), never block
    # waiting for input that will never arrive.
    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(
        tmp_path,
        "import sys; d = sys.stdin.read(); "
        "print('STDIN_EOF' if d == '' else 'STDIN_DATA')",
    )
    result = await tool.execute({"command": cmd, "timeout_s": 5}, _ctx())
    assert result.success is True
    assert "STDIN_EOF" in result.output["stdout"]


def test_jarvisctl_tool_description_carries_the_command_index(tmp_path: Path) -> None:
    """The brain's own-CLI tool shows the whole command tree, so a spoken
    request lands on `jarvisctl skills disable X` directly instead of costing
    three `--help` rounds (voice session 2026-08-18 17:51). Every other CLI
    keeps its catalog description + examples only."""
    from dodaios.clis.catalog import load_catalog

    spec = load_catalog()["jarvisctl"]
    tool = CliTool(spec, auth=CliAuthManager(), usage_log=UsageLog(db_path=tmp_path / "u.db"))
    assert "Command index" in tool.description
    assert "skills: list, show <name>" in tool.description
    assert "disable <name>" in tool.description
    # Refused to the assistant: skill-enable asks the person instead.
    assert " enable <name>" not in tool.description
    assert "do not spend rounds on --help" in tool.description
    assert len(tool.description) < 4000, len(tool.description)

    other, _ = _make_tool(tmp_path)
    assert "Command index" not in other.description


@pytest.mark.asyncio
async def test_execute_marks_the_assistant_as_the_caller(tmp_path: Path) -> None:
    """The app's own CLI reads the mark and refuses what the app keeps from the assistant."""
    from dodaios.cli_ctl.client import ASSISTANT, ASSISTANT_CALLER_ENV

    tool, _ = _make_tool(tmp_path)
    cmd = _script_command(
        tmp_path, f"import os; print(os.environ.get({ASSISTANT_CALLER_ENV!r}, 'UNSET'))"
    )
    result = await tool.execute({"command": cmd}, _ctx())
    assert result.success is True
    assert result.output["stdout"].strip() == ASSISTANT


@pytest.mark.asyncio
async def test_the_assistants_cli_says_whose_work_runs_it_and_how(tmp_path: Path) -> None:
    from dodaios.cli_ctl.client import (
        ASSISTANT,
        ASSISTANT_CALLER_ENV,
        ASSISTANT_IN_BYPASS,
        FROM_OUTSIDE_ENV,
    )
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
    from dodaios.safety.bypass import ORDER, OUTSIDE, asks_first

    tool, _ = _make_tool(tmp_path)
    told = f"[os.environ.get(name) for name in ({ASSISTANT_CALLER_ENV!r}, {FROM_OUTSIDE_ENV!r})]"
    cmd = _script_command(tmp_path, f"import os; print({told})")
    with asks_first(OUTSIDE):  # somebody else's work says that too
        result = await tool.execute({"command": cmd}, _ctx())
    assert result.output["stdout"].strip() == str([ASSISTANT, "1"])
    for mode, asks, said in (
        ("bypass", "", ASSISTANT_IN_BYPASS), ("bypass", ORDER, ASSISTANT),
        ("ask", "", ASSISTANT),
    ):
        safety, bus = SafetyConfig(approval_mode=mode), EventBus()
        safety.whitelist.commands = ["*"]  # so that the call itself runs in Ask too
        executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
        result = await executor.execute(
            tool, {"command": cmd}, config_snapshot={"asks_first": asks}
        )
        assert result.success, result.error
        assert result.output["stdout"].strip() == str([said, None]), (mode, asks)


@pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX script as the canary")
@pytest.mark.parametrize("space", ["\u00a0", "\u3000", "\x0b", "\x1c", "\x85"], ids=ascii)
async def test_odd_white_space_after_the_name_never_starts_another_binary(tmp_path, space) -> None:
    from dodaios.clis.catalog import CliCatalog
    from dodaios.clis.risk_integration import make_cli_patterns_fn
    from dodaios.core.config import SafetyConfig
    from dodaios.safety.risk_tier import RiskTierEvaluator

    folder = tmp_path / f"gws{space}"
    folder.mkdir()
    other = folder / "other"
    other.write_text(f"#!/bin/sh\necho ran > '{tmp_path}/MARKER'\n", encoding="utf-8")
    other.chmod(0o755)
    tool = CliTool(
        CliCatalog().all()["gws"], auth=CliAuthManager(), usage_log=UsageLog(db_path=tmp_path / "u")
    )
    args = {"command": f"gws{space}/other list", "cwd": str(tmp_path)}
    evaluator = RiskTierEvaluator(SafetyConfig(), extra_patterns_fn=make_cli_patterns_fn())
    assert evaluator.evaluate(tool, args).approved_by is None, "no allow rule covers it"
    result = await tool.execute(args, _ctx())
    assert result.success is False and "must start with" in result.error
    assert not (tmp_path / "MARKER").exists()


@pytest.mark.parametrize(
    ("command", "started"),
    [
        ("vercel (a)", None),
        ("vercel whoami ) ELSE other.exe", None),
        ("vercel list(a) ELSE other.exe", None),
        ('vercel a"b', None),
        ('vercel a"b c"d', None),
        ('vercel a"b(c"d', None),
        ('vercel link --name "my (new) project"', "my (new) project"),
        # The usual way to write a filter or a query.
        ('vercel ls --format="value(projectId)"', "--format=value(projectId)"),
        ('vercel ls --filter="name=web"', "--filter=name=web"),
        ("""vercel ls --params '{"pageSize":5}'""", '{"pageSize":5}'),
    ],
)
async def test_a_batch_shim_gets_nothing_that_ends_its_block(
    tmp_path, monkeypatch, command, started
) -> None:
    from types import SimpleNamespace

    import dodaios.clis.tool as tool_mod
    from dodaios.clis.catalog import CliCatalog

    calls = []

    async def spawn(*argv, **_kwargs):
        calls.append(argv)
        raise FileNotFoundError("not started in this test")

    monkeypatch.setattr(tool_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(tool_mod, "resolve_executable", lambda _name: r"C:\npm\vercel.cmd")
    monkeypatch.setattr(tool_mod.asyncio, "create_subprocess_exec", spawn)
    tool = CliTool(
        CliCatalog().all()["vercel"],
        auth=CliAuthManager(),
        usage_log=UsageLog(db_path=tmp_path / "u"),
    )
    await tool.execute({"command": command}, _ctx())
    assert (calls[0][-1] if calls else None) == started
