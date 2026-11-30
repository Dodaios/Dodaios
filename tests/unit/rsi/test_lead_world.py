"""The replay world of a round: what it is built from."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core import paths
from dodaios.rsi.bench import lead_world
from dodaios.rsi.bench.lead_cli import ClaudeReplay
from dodaios.rsi.bench.lead_replay import LeadInput, Platform


def _turns(**more: Any) -> Any:
    row = {"cli": "claude-cli", "model": "opus", "effort": "high", "session_id": "s1", **more}
    newest = SimpleNamespace(**row, system="SYSTEM", message="hi")
    return SimpleNamespace(turns=lambda limit=1: [newest], turn=lambda seq: None)


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lead CLI that is there and signed in to its plan; nothing is started."""
    from dodaios.agent_chat import runner_cli
    from dodaios.brain import background_policy

    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {})
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(background_policy, "login_state", lambda provider: True)
    monkeypatch.setattr(lead_world, "_cooling", lambda: False)
    monkeypatch.setattr(lead_world, "_version", lambda prefix, env: "1.0")
    monkeypatch.setattr(lead_world, "_tool_rows", lambda session, loop: [{"name": "delegate"}])


@pytest.mark.usefixtures("signed_in")
def test_a_replay_works_next_to_the_leads_own_folder_not_in_the_data_folder(tmp_path: Path) -> None:
    home = tmp_path / "checkout" / "data"  # where a source install keeps its data
    built = lead_world.build(home=home, turns=_turns(), loop=None, idle=lambda: True)
    assert built.world is not None, built.reason
    driver = built.world.driver
    assert isinstance(driver, ClaudeReplay)
    assert driver.cwd == paths.replay_workspace_dir()
    assert driver.cwd.parent == paths.chat_workspace_dir().parent
    assert home not in driver.cwd.parents and paths.repo_root() not in driver.cwd.parents


def test_the_cli_runs_in_the_folder_it_is_given(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    tools = tmp_path / "tools.json"
    tools.write_text('[{"name": "delegate"}]')
    fake = Path(__file__).with_name("fake_claude.py")
    folder = tmp_path / "elsewhere" / "replay-workspace"
    driver = ClaudeReplay(
        tools_file=tools,
        scratch=tmp_path / "checkout" / "data" / "rsi" / "replay",
        env=dict(__import__("os").environ),
        argv_prefix=[sys.executable, str(fake), "text", str(out)],
        timeout_s=30.0,
        cwd=folder,
    )
    move = driver(LeadInput("S", "hi"), Platform("claude-cli", "opus"))
    assert not move.error
    assert Path((out / "cwd.txt").read_text(encoding="utf-8")).resolve() == folder.resolve()
    assert not list(folder.iterdir())  # nothing of the run is left where the next one works
