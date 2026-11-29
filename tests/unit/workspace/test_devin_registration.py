"""The Devin CLI is present as an installable, inactive coding-agent choice."""

from __future__ import annotations

import sys

from dodaios.agent_chat import catalog
from dodaios.clis.installer import CliInstaller
from dodaios.workspace.agents import get_agent


def test_devin_registers_one_cli_and_two_picker_rows_without_starting_acp() -> None:
    """Both local and Cloud choices share the installed CLI and its background installer."""
    agent = get_agent("devin")

    assert agent is not None
    assert agent.executable == "devin"
    assert agent.spec is not None
    assert agent.spec.install.recommended == "script"
    assert agent.spec.install.script_url == (
        "https://cli.devin.ai/install.ps1"
        if sys.platform == "win32"
        else "https://cli.devin.ai/install.sh"
    )

    command = CliInstaller().build_command(agent.spec, "script")
    assert command is not None
    assert "acp" not in command
    assert "--cloud" not in command

    rows = {row.id: row for row in catalog.cli_rows()}
    assert rows["devin"].agent == "devin"
    assert rows["devin"].runner == "devin-cli"
    assert rows["devin-cloud"].agent == "devin"
    assert rows["devin-cloud"].runner == "devin-cloud-cli"


def test_devin_resolves_the_windows_official_install_location(monkeypatch, tmp_path) -> None:
    """A desktop app may not inherit the user PATH updated by the installer."""
    from dodaios.workspace import devin_cli

    binary = tmp_path / "devin" / "cli" / "bin" / "devin.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setattr(devin_cli.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(devin_cli.shutil, "which", lambda _: None)

    assert devin_cli.resolve_devin_binary() == str(binary)
