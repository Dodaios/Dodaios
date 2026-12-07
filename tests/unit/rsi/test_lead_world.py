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


# ------------------------------------------------- a data folder named relative to the app


def test_a_replay_names_its_files_in_full_when_the_data_folder_is_relative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app's data folder is ``data`` by default: relative to the app's own folder."""
    from dodaios.rsi.bench.lead_codex import CodexReplay

    monkeypatch.chdir(tmp_path)
    for kind in (ClaudeReplay, CodexReplay):
        driver = kind(
            tools_file=Path("data/rsi/replay/tools.json"),
            scratch=Path("data/rsi/replay"),
            env={},
            argv_prefix=["cli"],
            cwd=Path("work"),
        )
        assert driver.tools_file == tmp_path / "data" / "rsi" / "replay" / "tools.json"
        assert driver.scratch == tmp_path / "data" / "rsi" / "replay"
        assert driver.cwd == tmp_path / "work"
        assert str(driver.tools_file) in driver._server_args(None)


def test_the_tool_server_starts_in_another_folder_than_the_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What ended every live replay until 2026-12-01.

    The CLI starts the tool server in the replay's folder, and the tool list was
    named relative to the app's folder. The server found no list and ended.
    """
    import json
    import os
    import subprocess
    import threading

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
    from dodaios.rsi.bench.lead_codex import CodexReplay

    app = tmp_path / "app"
    (app / "data" / "rsi" / "replay").mkdir(parents=True)
    monkeypatch.chdir(app)
    tools = Path("data/rsi/replay/tools.json")
    tools.write_text(json.dumps([{"name": "delegate", "description": "x"}]), encoding="utf-8")
    driver = CodexReplay(
        tools_file=tools, scratch=Path("data/rsi/replay"), env={}, argv_prefix=["cli"]
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    hello = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    proc = subprocess.Popen(  # noqa: S603 - the replay's own server command
        [driver.server[0], *driver._server_args(None)],
        cwd=elsewhere,
        env={**os.environ, "PYTHONPATH": driver._server_path()},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    out = proc.stdout
    answer: list[bytes] = []
    reader = threading.Thread(target=lambda: answer.append(out.readline()), daemon=True)
    reader.start()
    try:
        proc.stdin.write((json.dumps(hello) + "\n").encode())
        proc.stdin.flush()
        reader.join(timeout=120)
    finally:
        proc.kill()
    said = proc.stderr.read().decode("utf-8", errors="replace")
    assert answer and b'"result"' in answer[0], said[-600:]


def test_a_cut_error_keeps_its_end_where_the_cli_names_the_cause() -> None:
    from dodaios.rsi.bench import lead_cli

    found = lead_cli._FirstMove(lead_cli._Served(None, None))
    found.note_error("Error: thread/start failed: " + "x" * 400 + ": dodaios: connection closed")
    move = found.ended(1)
    assert len(move.error) <= 300
    assert move.error.startswith("the CLI ended before a first move (exit 1): Error: thread/")
    assert move.error.endswith(": dodaios: connection closed")
    short = lead_cli._FirstMove(lead_cli._Served(None, None))
    short.note_error("no room left")
    assert short.ended(2).error == "the CLI ended before a first move (exit 2): no room left"


# ---------------------------------------------- a lead on a CLI that has no replay


def _history(*rows: dict[str, Any]) -> Any:
    """Recorded turns, newest first, as ``LeadTurns.turns`` gives them."""
    found = [
        SimpleNamespace(**{"effort": "high", "session_id": "s1", **row}, system="S", message="hi")
        for row in rows
    ]
    return SimpleNamespace(turns=lambda limit=100: found[:limit], turn=lambda seq: None)


@pytest.mark.usefixtures("signed_in")
def test_a_lead_on_a_cli_without_a_replay_is_replayed_on_the_newest_one_with_one(
    tmp_path: Path,
) -> None:
    turns = _history(
        {"cli": "agy-cli", "model": "gemini-x"},
        {"cli": "claude-cli", "model": "opus"},
        {"cli": "claude-cli", "model": "older"},
    )
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is not None, built.reason
    assert (built.world.platform.cli, built.world.platform.model) == ("claude-cli", "opus")
    assert built.stand_in == (
        "the lead runs on agy-cli, which has no replay yet; replayed on claude-cli (opus) instead"
    )


@pytest.mark.usefixtures("signed_in")
def test_a_lead_on_a_cli_with_a_replay_is_replayed_on_its_own(tmp_path: Path) -> None:
    turns = _history({"cli": "claude-cli", "model": "opus"}, {"cli": "agy-cli", "model": "g"})
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is not None and built.world.platform.model == "opus"
    assert built.stand_in == ""


@pytest.mark.usefixtures("signed_in")
def test_no_turn_on_a_cli_with_a_replay_means_no_world(tmp_path: Path) -> None:
    turns = _history({"cli": "agy-cli", "model": "g"}, {"cli": "agy-cli", "model": "g"})
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is None
    assert built.reason == "no replay for the lead's CLI (agy-cli) yet"


@pytest.mark.usefixtures("signed_in")
def test_a_stand_in_still_has_to_pass_every_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A CLI the person no longer uses is not trusted with less than the lead's own."""
    monkeypatch.setattr(lead_world, "_cooling", lambda: True)
    turns = _history({"cli": "agy-cli", "model": "g"}, {"cli": "claude-cli", "model": "opus"})
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is None and "cooling" in built.reason


# ------------------------------------------- a plan that is full hands over to one with room


@pytest.fixture
def two_clis(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """Two CLIs that both start and pass their checks; the test sets how full each plan is."""
    full: dict[str, float] = {"claude": 10.0, "codex": 10.0}
    fake = {
        name: lead_world.LeadCli(account, lambda: ["claude"], lambda prefix, env: "", ClaudeReplay)
        for name, account in (("claude-cli", "claude"), ("codex-cli", "codex"))
    }
    monkeypatch.setattr(lead_world, "CLIS", fake)
    monkeypatch.setattr(lead_world, "plan_usage", lambda account: {"weekly:": full[account]})
    return full


@pytest.mark.usefixtures("signed_in")
def test_a_lead_whose_plan_is_full_is_replayed_on_a_cli_with_room(
    tmp_path: Path, two_clis: dict[str, float]
) -> None:
    two_clis["codex"] = 98.0
    turns = _history({"cli": "codex-cli", "model": "gpt"}, {"cli": "claude-cli", "model": "opus"})
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is not None, built.reason
    assert built.world.platform.cli == "claude-cli"
    assert built.stand_in == (
        "the lead runs on codex-cli, a usage window of its plan is 80 % full; "
        "replayed on claude-cli (opus) instead"
    )


@pytest.mark.usefixtures("signed_in")
def test_a_stand_in_whose_plan_is_full_is_passed_over(
    tmp_path: Path, two_clis: dict[str, float]
) -> None:
    two_clis["codex"] = 98.0
    turns = _history(
        {"cli": "agy-cli", "model": "g"},
        {"cli": "codex-cli", "model": "gpt"},
        {"cli": "claude-cli", "model": "opus"},
    )
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is not None and built.world.platform.cli == "claude-cli"
    assert built.stand_in.startswith("the lead runs on agy-cli, which has no replay yet;")


@pytest.mark.usefixtures("signed_in")
def test_the_leads_own_cli_with_room_is_kept(tmp_path: Path, two_clis: dict[str, float]) -> None:
    two_clis["claude"] = 98.0  # the other one is full; it does not matter
    turns = _history({"cli": "codex-cli", "model": "gpt"}, {"cli": "claude-cli", "model": "opus"})
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is not None and built.world.platform.cli == "codex-cli"
    assert built.stand_in == ""


@pytest.mark.usefixtures("signed_in")
def test_when_every_plan_is_full_no_replay_starts_and_the_report_says_why(
    tmp_path: Path, two_clis: dict[str, float]
) -> None:
    two_clis.update(claude=99.0, codex=98.0)
    turns = _history({"cli": "codex-cli", "model": "gpt"}, {"cli": "claude-cli", "model": "opus"})
    built = lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)
    assert built.world is None
    assert built.reason == (
        "codex-cli: a usage window of its plan is 80 % full; "
        "claude-cli: a usage window of its plan is 80 % full"
    )
