"""Keep Antigravity panes in alternate-screen mode so they fill their grid tile."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from dodaios.agentic_ide import session
from dodaios.agentic_ide.agent_sessions import ResumeHandle, resume_argv
from dodaios.workspace.agents import behind_win_shim, get_agent


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize("continuing", [False, True])
def test_embedded_antigravity_enables_alt_screen_on_every_launch(
    monkeypatch: pytest.MonkeyPatch, remote: bool, continuing: bool
) -> None:
    monkeypatch.setattr(session.shutil, "which", lambda _name: "/tools/agy")
    launcher = session.remote_agent_argv if remote else session.agent_argv
    argv = launcher("antigravity")
    assert argv is not None
    if continuing:
        resume = resume_argv(
            "antigravity",
            ResumeHandle(kind="agy_session", id="conversation-123", captured_at=1.0),
        )
        assert resume is not None
        argv += resume
        assert argv[-2:] == ("--conversation", "conversation-123")

    assert argv[1:3] == ("--settings", '{"altScreenMode":"always"}')
    # Only embedded pane launches receive the alternate-screen flag; detection
    # and the bare launch command stay unchanged.
    agent = get_agent("antigravity")
    assert agent is not None and agent.spec is not None
    assert agent.launch_command == "agy"
    assert agent.spec.check_command == ("agy", "--version")


def test_behind_win_shim_resolves_sibling_bin_executable(tmp_path: Path) -> None:
    """Relative parent segments in a WinShim layout collapse to a clean path."""
    shim_dir = tmp_path / "agy" / "shim"
    bin_dir = tmp_path / "agy" / "bin"
    shim_dir.mkdir(parents=True)
    bin_dir.mkdir(parents=True)
    shim = shim_dir / "agy.CMD"
    exe = bin_dir / "agy.exe"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    exe.write_bytes(b"MZ")

    agent = get_agent("antigravity")
    assert agent is not None
    direct = behind_win_shim(agent, str(shim))
    assert direct is not None
    assert len(direct) == 1
    assert ".." not in Path(direct[0]).parts
    assert os.path.normcase(direct[0]) == os.path.normcase(str(exe.resolve()))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows .cmd shim bypass")
def test_antigravity_windows_cmd_shim_launches_native_binary_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bypass the Windows ``agy.CMD`` wrapper so ConPTY hosts ``agy.exe`` directly."""
    shim_dir = tmp_path / "agy" / "shim"
    bin_dir = tmp_path / "agy" / "bin"
    shim_dir.mkdir(parents=True)
    bin_dir.mkdir(parents=True)
    shim = shim_dir / "agy.CMD"
    exe = bin_dir / "agy.exe"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    exe.write_bytes(b"MZ")

    monkeypatch.setattr(session.shutil, "which", lambda _name: str(shim))
    argv = session.agent_argv("antigravity")
    assert argv is not None
    assert os.path.normcase(argv[0]) == os.path.normcase(str(exe.resolve()))
    assert argv[1:] == ("--settings", '{"altScreenMode":"always"}')
    assert not any(part.lower().endswith((".cmd", ".bat")) for part in argv)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows .cmd shim fallback")
def test_antigravity_windows_cmd_shim_falls_back_when_native_binary_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Custom Windows wrapper layouts still fall back to ``cmd /c`` with launch args."""
    shim = tmp_path / "custom" / "agy.CMD"
    shim.parent.mkdir(parents=True)
    shim.write_text("@echo off\r\n", encoding="utf-8")

    monkeypatch.setattr(session.shutil, "which", lambda _name: str(shim))
    argv = session.agent_argv("antigravity")
    assert argv is not None
    assert argv[1:3] == ("/c", str(shim))
    assert argv[3:] == ("--settings", '{"altScreenMode":"always"}')
