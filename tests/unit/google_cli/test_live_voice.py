"""The voice handoff is an interactive OAuth CLI with a keyless MCP config."""

import json
from types import SimpleNamespace

import pytest

from dodaios.google_cli.resolver import GoogleCli
from dodaios.ui.web import google_account_voice as live_voice


@pytest.mark.parametrize("kind,mode", [("gemini", "oauth-personal"), ("agy", "api_key")])
def test_wrong_cli_or_billing_never_opens_terminal(monkeypatch, kind, mode):
    monkeypatch.setattr(live_voice, "resolve_google_cli", lambda: GoogleCli(kind, ["binary"]))
    monkeypatch.setattr(
        live_voice.GoogleCliAuthService,
        "status",
        lambda self: SimpleNamespace(
            cli_kind=kind,
            connected=True,
            mode=mode,
        ),
    )
    with pytest.raises((FileNotFoundError, PermissionError)):
        live_voice.open_voice_terminal()


def test_voice_launch_uses_official_cli_and_stdio_bridge(monkeypatch, tmp_path):
    monkeypatch.setattr(live_voice, "real_gemini_dir", lambda: str(tmp_path))
    monkeypatch.setattr(live_voice, "DATA_DIR", tmp_path)
    monkeypatch.setattr(live_voice, "resolve_google_cli", lambda: GoogleCli("agy", ["agy"]))
    monkeypatch.setattr(
        live_voice.GoogleCliAuthService,
        "status",
        lambda self: SimpleNamespace(
            cli_kind="agy",
            connected=True,
            mode="oauth-personal",
        ),
    )
    opened = []
    monkeypatch.setattr(
        live_voice, "launch_interactive_terminal", lambda argv, **kw: opened.append((argv, kw))
    )
    live_voice.open_voice_terminal()
    argv, launch = opened.pop()
    assert argv == ["agy", "--prompt-interactive", "/voice live"]
    assert launch["env"]["GEMINI_API_KEY"] == launch["env"]["GOOGLE_API_KEY"] == ""
    plugin = launch["cwd"] / ".agents" / "plugins" / "dodaios"
    entry = json.loads((plugin / "mcp_config.json").read_text())["mcpServers"]["dodaios"]
    assert entry["args"] == ["-m", "dodaios.mcp.agents.bridge"]
    assert set(entry["env"]) == {"JARVIS_API_URL"}
