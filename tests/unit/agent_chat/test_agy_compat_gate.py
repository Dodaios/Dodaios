"""The agy compatibility gate fails fast instead of an exit-2 flag crash."""
from __future__ import annotations

import pytest

import dodaios.google_cli.resolver as resolver
from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.runner_cli.base import CliUnavailable
from dodaios.google_cli.resolver import AGY_TURN_FLAGS, GoogleCli

_AGY = GoogleCli(kind="agy", argv_prefix=["agy"])


def test_agy_argv_prefix_rejects_incompatible_cli(monkeypatch):
    monkeypatch.setattr(resolver, "resolve_google_cli", lambda: _AGY)
    monkeypatch.setattr(
        resolver,
        "google_cli_compatibility_issue",
        lambda cli, flags=AGY_TURN_FLAGS: "agy too old — run `agy update`",
    )
    with pytest.raises(CliUnavailable, match="agy update"):
        runner_cli.agy_argv_prefix()


def test_agy_argv_prefix_returns_prefix_when_compatible(monkeypatch):
    monkeypatch.setattr(resolver, "resolve_google_cli", lambda: _AGY)
    monkeypatch.setattr(resolver, "google_cli_compatibility_issue", lambda *a, **k: None)
    assert runner_cli.agy_argv_prefix() == ["agy"]
