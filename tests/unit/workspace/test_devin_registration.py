"""The Devin CLI is present as an installable, inactive coding-agent choice."""

from __future__ import annotations

import sys

import pytest

from dodaios import agent_accounts
from dodaios.agent_accounts import AccountError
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


def test_devin_uses_one_shared_native_login_and_the_vendor_setup_command(
    monkeypatch,
) -> None:
    """Both picker rows share the CLI's native credential store, never Dodaios settings."""
    agent = get_agent("devin")

    assert agent is not None
    assert agent.account is not None
    assert agent.account.env == ()
    assert agent.account.login_argv == ("auth", "login", "--process-model", "in-process")

    monkeypatch.setattr(
        "dodaios.workspace.devin_cli.resolve_devin_binary", lambda: "/fake/devin"
    )
    monkeypatch.setattr("dodaios.workspace.devin_cli.has_no_screen", lambda: False)
    account = agent_accounts.active_account("devin")
    argv, _title = agent_accounts.login_command(account)

    assert account.builtin is True
    assert argv == ["/fake/devin", "auth", "login", "--process-model", "in-process"]

    with pytest.raises(AccountError, match="one shared login"):
        agent_accounts.create_account("devin", "Another account")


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


@pytest.mark.parametrize(
    ("platform", "relative"),
    [
        ("win32", "Programs/Devin/resources/app/extensions/windsurf/devin/bin/devin.exe"),
        ("darwin", "Devin.app/Contents/Resources/app/extensions/windsurf/devin/bin/devin"),
    ],
)
def test_devin_resolves_the_cli_bundled_inside_the_desktop_app(
    monkeypatch, tmp_path, platform: str, relative: str
) -> None:
    """The editor ships the CLI inside its own bundle and does not add it to PATH."""
    from dodaios.workspace import devin_cli

    binary = tmp_path / relative
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setattr(devin_cli.sys, "platform", platform)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(devin_cli, "_MAC_APPLICATIONS", (tmp_path,))
    monkeypatch.setattr(devin_cli.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(devin_cli.shutil, "which", lambda _: None)

    assert devin_cli.resolve_devin_binary() == str(binary)


def test_devin_resolves_linux_bundle_without_a_gui_path(monkeypatch, tmp_path) -> None:
    from dodaios.workspace import devin_cli

    binary = tmp_path.joinpath(
        "resources", "app", "extensions", "windsurf", "devin", "bin", "devin"
    )
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setattr(devin_cli.sys, "platform", "linux")
    monkeypatch.setattr(devin_cli, "_LINUX_DESKTOP", tmp_path)
    monkeypatch.setattr(devin_cli.shutil, "which", lambda _: None)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    assert devin_cli.resolve_devin_binary() == str(binary)
    assert devin_cli.has_no_screen() is True
