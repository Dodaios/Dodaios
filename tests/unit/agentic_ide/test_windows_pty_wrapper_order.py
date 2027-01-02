"""Unit tests for Lote 8.4: Windows PTY wrapper argument order preservation."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.agentic_ide import session as ide
from tests.unit.agentic_ide.test_pty_host_adoption import FakeHostedPool


@pytest.mark.parametrize(
    "base_argv,extra_args,expected",
    [
        # Direct binary: extra args go right after executable, before existing flags.
        (
            ("C:\\tools\\claude.exe", "--resume", "abc"),
            ("--settings", "hook.json"),
            ("C:\\tools\\claude.exe", "--settings", "hook.json", "--resume", "abc"),
        ),
        # Classic cmd.exe /c <shim>.cmd
        (
            ("C:\\Windows\\System32\\cmd.exe", "/c", "C:\\npm\\claude.cmd", "--model", "opus"),
            ("--settings", "hook.json"),
            (
                "C:\\Windows\\System32\\cmd.exe",
                "/c",
                "C:\\npm\\claude.cmd",
                "--settings",
                "hook.json",
                "--model",
                "opus",
            ),
        ),
        # cmd.exe with leading switches before /c <shim>.bat
        (
            ("cmd.exe", "/d", "/s", "/c", "C:\\bin\\agent.bat", "--resume", "s1"),
            ("--settings", "hook.json"),
            (
                "cmd.exe",
                "/d",
                "/s",
                "/c",
                "C:\\bin\\agent.bat",
                "--settings",
                "hook.json",
                "--resume",
                "s1",
            ),
        ),
        # PowerShell wrapper with standard flags before -File <shim>.ps1
        (
            ("pwsh.exe", "-NoLogo", "-NoProfile", "-File", "C:\\npm\\claude.ps1", "--resume", "s1"),
            ("--settings", "hook.json"),
            (
                "pwsh.exe",
                "-NoLogo",
                "-NoProfile",
                "-File",
                "C:\\npm\\claude.ps1",
                "--settings",
                "hook.json",
                "--resume",
                "s1",
            ),
        ),
        # PowerShell wrapper with value-taking -ExecutionPolicy flag before -File
        (
            (
                "powershell.exe",
                "-NoLogo",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                "C:\\npm\\claude.ps1",
                "--model",
                "sonnet",
            ),
            ("--settings", "hook.json"),
            (
                "powershell.exe",
                "-NoLogo",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                "C:\\npm\\claude.ps1",
                "--settings",
                "hook.json",
                "--model",
                "sonnet",
            ),
        ),
        # Node wrapper with leading node flags before script target
        (
            (
                "C:\\nodejs\\node.exe",
                "--no-warnings",
                "-r",
                "preload.js",
                "C:\\npm\\cli.js",
                "--resume",
                "r1",
            ),
            ("--settings", "hook.json"),
            (
                "C:\\nodejs\\node.exe",
                "--no-warnings",
                "-r",
                "preload.js",
                "C:\\npm\\cli.js",
                "--settings",
                "hook.json",
                "--resume",
                "r1",
            ),
        ),
        # Python module wrapper
        (
            ("python.exe", "-u", "-m", "agent_pkg", "--resume", "r1"),
            ("--settings", "hook.json"),
            ("python.exe", "-u", "-m", "agent_pkg", "--settings", "hook.json", "--resume", "r1"),
        ),
    ],
)
def test_inject_agent_argv_preserves_windows_wrapper_and_target_order(
    base_argv: tuple[str, ...],
    extra_args: tuple[str, ...],
    expected: tuple[str, ...],
) -> None:
    assert ide.inject_agent_argv(base_argv, extra_args) == expected


def test_inject_agent_argv_empty_extra_is_noop() -> None:
    original = ("cmd.exe", "/c", "claude.cmd", "--model", "opus")
    assert ide.inject_agent_argv(original, ()) == original


@pytest.mark.asyncio
async def test_attach_preserves_windows_cmd_wrapper_arg_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.setattr(
        ide,
        "agent_argv",
        lambda name: ("cmd.exe", "/d", "/c", f"C:\\npm\\{name}.cmd", "--verbose"),
    )
    pool = FakeHostedPool()
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"}])
    term = session.terminals[0]

    async def noop(_value: object) -> None:
        return None

    await registry.attach("pane:" + term.history_id, 100, 30, noop, noop, workspace_id=session.id)
    argv = tuple(pool.spawns[-1]["argv"])
    # Wrapper prefix stays intact and precedes injected --settings and existing --verbose.
    assert argv[:4] == ("cmd.exe", "/d", "/c", "C:\\npm\\claude.cmd")
    assert argv[4] == "--settings"
    assert argv[6] == "--verbose"
    assert "--session-id" in argv[7:]
