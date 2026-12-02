"""Cached ``--version``/``--help`` probes and the agy compatibility gate.

agy is a closed binary that self-updates: agy 1.0.8 predated
``--output-format``/``--mode``/``--effort``, so every headless turn died at Go
flag parsing with exit 2 before the prompt was read (live 2026-11-30). The
probes let callers fail with an actionable ``agy update`` hint instead.
"""
from __future__ import annotations

import subprocess

import pytest

import dodaios.google_cli.resolver as resolver
from dodaios.google_cli.resolver import (
    AGY_TURN_FLAGS,
    AGY_WORKER_FLAGS,
    GoogleCli,
    cli_missing_flags,
    cli_version,
    google_cli_compatibility_issue,
)

_AGY = GoogleCli(kind="agy", argv_prefix=["agy"])
_GEMINI = GoogleCli(kind="gemini", argv_prefix=["gemini"])

# agy 1.0.8's flag set: no --output-format, --mode, --model or --effort.
_AGY_108_HELP = b"""Usage of agy.exe:
  --add-dir                       Add a directory to the workspace (repeatable) (default [])
  -c                              Short alias for --continue
  --continue                      Continue the most recent conversation
  --conversation                  Resume a previous conversation by ID
  --dangerously-skip-permissions  Auto-approve all tool permission requests without prompting
  --print                         Run a single prompt non-interactively and print the response
  --print-timeout                 Timeout for print mode wait (default 5m0s)
  --prompt                        Alias for --print
"""

_AGY_1520_HELP = _AGY_108_HELP + b"""
  --effort                        Reasoning effort (low|medium|high|xhigh|max)
  --mode                          Set the agent execution mode (accept-edits, auto, plan)
  --model                         Model for the current CLI session
  --output-format                 Output format for print mode (text, json, stream-json)
"""


def _completed(stdout: bytes = b"", stderr: bytes = b"", rc: int = 0):
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


@pytest.fixture(autouse=True)
def _clear_probe_cache():
    resolver._probe_cache.clear()
    yield
    resolver._probe_cache.clear()


def test_cli_version_first_line(monkeypatch):
    monkeypatch.setattr(
        resolver.subprocess, "run", lambda *a, **k: _completed(b"1.5.20\n")
    )
    assert cli_version(_AGY) == "1.5.20"


def test_cli_version_cached_per_binary(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return _completed(b"1.5.20\n")

    monkeypatch.setattr(resolver.subprocess, "run", fake_run)
    assert cli_version(_AGY) == cli_version(_AGY) == "1.5.20"
    assert len(calls) == 1


def test_cli_version_none_when_spawn_fails(monkeypatch):
    def boom(*a, **k):
        raise OSError("no such file")

    monkeypatch.setattr(resolver.subprocess, "run", boom)
    assert cli_version(_AGY) is None


def test_missing_flags_detects_agy_108(monkeypatch):
    monkeypatch.setattr(
        resolver.subprocess, "run", lambda *a, **k: _completed(_AGY_108_HELP)
    )
    missing = cli_missing_flags(_AGY, AGY_TURN_FLAGS)
    assert missing == ["--output-format", "--mode", "--model", "--effort"]


def test_missing_flags_empty_on_current_agy(monkeypatch):
    monkeypatch.setattr(
        resolver.subprocess, "run", lambda *a, **k: _completed(_AGY_1520_HELP)
    )
    assert cli_missing_flags(_AGY, AGY_TURN_FLAGS) == []


def test_missing_flags_none_for_gemini_without_spawning(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not spawn for kind=gemini")

    monkeypatch.setattr(resolver.subprocess, "run", boom)
    assert cli_missing_flags(_GEMINI, AGY_TURN_FLAGS) is None


def test_missing_flags_none_when_probe_fails(monkeypatch):
    def boom(*a, **k):
        raise OSError("no such file")

    monkeypatch.setattr(resolver.subprocess, "run", boom)
    assert cli_missing_flags(_AGY, AGY_TURN_FLAGS) is None
    # A probe that cannot answer never blocks a turn.
    assert google_cli_compatibility_issue(_AGY) is None


def test_compat_issue_names_version_missing_flags_and_update(monkeypatch):
    def fake_run(argv, **kwargs):
        if argv[-1] == "--version":
            return _completed(b"1.0.8\n")
        return _completed(_AGY_108_HELP)

    monkeypatch.setattr(resolver.subprocess, "run", fake_run)
    issue = google_cli_compatibility_issue(_AGY)
    assert issue is not None
    assert "1.0.8" in issue
    assert "--output-format" in issue
    assert "agy update" in issue


def test_compat_issue_none_when_compatible(monkeypatch):
    def fake_run(argv, **kwargs):
        if argv[-1] == "--version":
            return _completed(b"1.5.20\n")
        return _completed(_AGY_1520_HELP)

    monkeypatch.setattr(resolver.subprocess, "run", fake_run)
    assert google_cli_compatibility_issue(_AGY) is None
    assert google_cli_compatibility_issue(_GEMINI) is None


def test_worker_flag_set_is_satisfied_by_agy_108(monkeypatch):
    """The Phase-6 worker only needs the 1.0.x flag set — it keeps working on
    installs too old for the chat/brain stream-json paths."""
    monkeypatch.setattr(
        resolver.subprocess, "run", lambda *a, **k: _completed(_AGY_108_HELP)
    )
    assert cli_missing_flags(_AGY, AGY_WORKER_FLAGS) == []
    assert google_cli_compatibility_issue(_AGY, AGY_WORKER_FLAGS) is None
