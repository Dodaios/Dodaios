"""What the assistant remembers reaches a subscription-CLI brain too.

Regression guard for 2026-12-06: the CLI brains (codex, antigravity, opencode,
claude-cli) flatten a turn into their own prompt and kept only the standing
instructions and the reply language from the system prompt. The memory blocks
were dropped, so after a switch to such a brain the assistant had no record of
its own past work and said it had not created an integration it had created.

Real notebook files under ``tmp_path`` and the real prompt build; no provider.
"""
from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest

import dodaios.core.config as core_config
from dodaios.brain import agent_instructions
from dodaios.brain.manager import BrainManager
from dodaios.core.config import load_config
from dodaios.core.protocols import BrainMessage, BrainRequest
from dodaios.memory.learning import notebook as notebook_module
from dodaios.memory.learning.notebook import JarvisNotebook
from dodaios.plugins.brain.cli_prompt_context import extract_memory_blocks, render_cli_memory

_RECORD = "The assistant created the CRM integration itself and chose its scopes."


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(core_config, "DATA_DIR", tmp_path)
    notebook_module.set_active(None)
    yield
    notebook_module.set_active(None)


def _manager() -> BrainManager:
    m = BrainManager.__new__(BrainManager)
    m._soul = None
    m._user_profile = None
    m._people = None
    m._core_memory = None
    m._system_prompt_extra = ""
    m._memory_context_suffix = ""
    m._reply_language = "auto"
    m._config = load_config()
    return m


def _remember(tmp_path: Path) -> None:
    book = JarvisNotebook(tmp_path / "vault", budgets={"user": 600, "memory": 600})
    notebook_module.set_active(book)
    book.keep_explicit(_RECORD, evidence="integration", via_tool=True)


def _request(system: str) -> BrainRequest:
    return BrainRequest(
        messages=(BrainMessage(role="user", content="Did you set up the integration?"),),
        system=system,
    )


@pytest.mark.parametrize("module", ["codex", "antigravity", "opencode"])
def test_a_remembered_record_reaches_the_flattened_prompt(tmp_path: Path, module: str) -> None:
    _remember(tmp_path)
    cli = importlib.import_module(f"dodaios.plugins.brain.{module}")
    flat = cli._build_cli_prompt(_request(_manager()._build_system_prompt()))
    assert _RECORD in flat
    assert "YOUR RECORDS FROM EARLIER CONVERSATIONS" in flat
    # The reply-language directive still rides last.
    assert flat.rstrip().endswith("Assistant:")
    assert flat.rindex("REPLY LANGUAGE") > flat.index(_RECORD)


def test_a_remembered_record_reaches_the_claude_cli_prompt(tmp_path: Path) -> None:
    from dodaios.plugins.brain.claude_cli import ClaudeCliBrain

    _remember(tmp_path)
    _argv, payload = ClaudeCliBrain().build_invocation(
        _request(_manager()._build_system_prompt())
    )
    assert _RECORD in payload


def test_only_the_memory_paragraph_is_taken(tmp_path: Path) -> None:
    _remember(tmp_path)
    system = _manager()._build_system_prompt()
    blocks = extract_memory_blocks(system)
    assert blocks.startswith("## What you have learned so far")
    assert _RECORD in blocks
    # Nothing after the block's paragraph (the core contract follows later).
    assert "Never claim an action or result" not in blocks


def test_no_memory_means_no_block() -> None:
    assert render_cli_memory(_manager()._build_system_prompt()) == ""
    assert render_cli_memory(None) == ""


def test_a_directive_read_fault_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _boom(*_a: Any, **_k: Any) -> str:
        raise RuntimeError("disk fault")

    monkeypatch.setattr(agent_instructions, "render_for_prompt", _boom)
    with caplog.at_level("WARNING"):
        _manager()._build_system_prompt()
    assert any("standing instructions unavailable" in r.getMessage() for r in caplog.records)


def test_memory_headers_match_the_memory_modules() -> None:
    # The plugin layer may not import dodaios.memory, so it keeps its own copy.
    from dodaios.memory.learning import notebook
    from dodaios.memory.vault import runtime
    from dodaios.plugins.brain.cli_prompt_context import MEMORY_HEADERS

    sources = (runtime._HEADER, runtime._TURN_HEADER, notebook._HEADER)
    assert MEMORY_HEADERS == tuple(h.split("\n", 1)[0] for h in sources)


@pytest.mark.parametrize("module", ["codex", "antigravity", "opencode"])
def test_per_turn_recall_reaches_the_flattened_prompt(module: str) -> None:
    from dodaios.memory.vault import runtime

    recalled = f"{runtime._TURN_HEADER}\n- Prefers morning flights from Munich."
    system = f"{_manager()._build_system_prompt()}\n\n{recalled}"
    cli = importlib.import_module(f"dodaios.plugins.brain.{module}")
    flat = cli._build_cli_prompt(_request(system))
    assert "Prefers morning flights from Munich." in flat
    assert "YOUR RECORDS FROM EARLIER CONVERSATIONS" in flat


def test_per_turn_recall_reaches_the_claude_cli_prompt() -> None:
    from dodaios.memory.vault import runtime
    from dodaios.plugins.brain.claude_cli import ClaudeCliBrain

    recalled = f"{runtime._TURN_HEADER}\n- Prefers morning flights from Munich."
    system = f"{_manager()._build_system_prompt()}\n\n{recalled}"
    _argv, payload = ClaudeCliBrain().build_invocation(_request(system))
    assert "Prefers morning flights from Munich." in payload
    assert "YOUR RECORDS FROM EARLIER CONVERSATIONS" in payload
