"""The replay of a lead turn on Codex: what it may do, what it reads, when it waits.

The CLI is a stand-in (``fake_codex.py``). What the real CLI does with these
flags was measured against a stand-in for the model API; see the docstring of
:mod:`dodaios.rsi.bench.lead_codex`.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import dodaios_harness, runner_cli
from dodaios.agent_chat.runner_cli import identity_block, split_identity
from dodaios.codex_auth import OPENAI_BILLING_ENV_NAMES, only_bills_plan
from dodaios.core import paths
from dodaios.rsi.bench import lead_codex, lead_replay, lead_world, replay_tools
from dodaios.rsi.bench.brief_replay import Template, template_of
from dodaios.rsi.bench.lead_codex import REPLAY_OFF, CodexReplay, still_on
from dodaios.rsi.bench.lead_replay import FirstMoveWorld, LeadInput, Platform
from dodaios.rsi.bench.model import Domain, Source, Task
from dodaios.rsi.budget import Budget

FAKE_CLI = Path(__file__).with_name("fake_codex.py")
PLATFORM = Platform("codex-cli", "gpt-x", "medium")


@pytest.fixture(autouse=True)
def _no_model_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda **kwargs: [])


def _driver(tmp_path: Path, mode: str, **env: str) -> tuple[CodexReplay, Path]:
    out = tmp_path / "out"
    out.mkdir()
    tools = tmp_path / "tools.json"
    tools.write_text(json.dumps([{"name": "delegate"}]))
    driver = CodexReplay(
        tools_file=tools,
        scratch=tmp_path / "scratch",
        env={**os.environ, **env},
        argv_prefix=[sys.executable, str(FAKE_CLI), mode, str(out)],
        timeout_s=30.0,
        cwd=tmp_path / "workspace",
    )
    return driver, out


def _run(out: Path) -> dict[str, Any]:
    return json.loads((out / "run.json").read_text(encoding="utf-8"))


def _settings(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == "-c"]


# ----------------------------------------------------------------- the replay


def test_the_first_call_is_the_move_and_the_cli_is_stopped(tmp_path: Path) -> None:
    driver, out = _driver(tmp_path, "tool")
    move = driver(LeadInput("INSTRUCTIONS", "Let Scout compare note apps"), PLATFORM)
    assert move.tool == "delegate" and not move.error  # named as the app lists it
    assert move.args == {"target": "agent:Scout", "task": "compare note apps"}
    assert move.opening == "On it."
    time.sleep(1.0)
    assert not (out / "ran-on.txt").exists()
    run = _run(out)
    # The instructions stand in front of the message, as in the lead's own turn.
    assert run["stdin"] == identity_block("INSTRUCTIONS") + "Let Scout compare note apps"
    assert Path(run["cwd"]).resolve() == (tmp_path / "workspace").resolve()
    assert not list((tmp_path / "workspace").iterdir())
    assert not list((tmp_path / "scratch").iterdir())  # the run's own files are gone


def test_a_replay_can_run_and_change_nothing(tmp_path: Path) -> None:
    keys = dict.fromkeys(OPENAI_BILLING_ENV_NAMES, "sk-made-up")
    driver, out = _driver(tmp_path, "text", **keys)
    driver(LeadInput("S", "hi"), PLATFORM)
    run = _run(out)
    argv, settings = run["argv"], _settings(run["argv"])
    off = {argv[i + 1] for i, arg in enumerate(argv) if arg == "--disable"}
    assert set(REPLAY_OFF) <= off and "shell_tool" in REPLAY_OFF
    assert {'sandbox_mode="read-only"', 'approval_policy="never"'} <= set(settings)
    assert {"agents.max_depth=0", "project_root_markers=[]"} <= set(settings)
    assert {"--ephemeral", "--strict-config", "--ignore-user-config", "--ignore-rules"} <= set(argv)
    assert not any("bypass" in arg or "workspace-write" in arg for arg in argv)
    assert "--enable" not in argv and "resume" not in argv
    # Nothing in the CLI's environment can be billed per token.
    assert not OPENAI_BILLING_ENV_NAMES & {name.upper() for name in run["env"]}
    # The only tool server is the one that runs nothing, and it holds what is not answered.
    servers = {s.split(".")[1] for s in settings if s.startswith("mcp_servers.")}
    assert servers == {"dodaios"}
    args = next(s for s in settings if s.startswith("mcp_servers.dodaios.args="))
    started = json.loads(args.partition("=")[2])
    assert started[:2] == ["-m", "dodaios.rsi.bench.replay_tools"] and started[-1] == "--hold"
    assert not any(".url=" in s or "bearer" in s for s in settings)  # never the app's own


def test_a_replay_is_isolated_like_the_leads_own_turn(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {})
    identity = dodaios_harness.Identity("s1", "TEXT", "TEXT")
    own = runner_cli.plan_codex(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="",
        resume=None,
        identity=identity,
    ).argv
    driver, out = _driver(tmp_path, "text")
    driver(LeadInput("S", "hi"), PLATFORM)
    replay = " ".join(_run(out)["argv"])
    shared = " ".join(runner_cli.codex_identity_args())
    assert shared in " ".join(own) and shared in replay


def test_an_answered_call_is_not_the_move(tmp_path: Path) -> None:
    driver, out = _driver(tmp_path, "kit")
    asked: list[str] = []

    def serve(tool: str, args: Any) -> str | None:
        asked.append(tool)
        return "THE KIT" if replay_tools.served(tool, args) else None

    move = driver(LeadInput("S", "Fix the flicker"), PLATFORM, serve)
    assert asked == ["delegate"]
    assert (out / "kit.txt").read_text(encoding="utf-8") == "THE KIT"
    assert move.tool == "delegate" and "dodaios/x.py" in move.args["task"]


def test_only_a_call_of_the_apps_server_is_ever_answered(tmp_path: Path) -> None:
    driver, _ = _driver(tmp_path, "own")
    move = driver(LeadInput("S", "Fix it"), PLATFORM, lambda tool, args: "ANSWER")
    assert move.tool == "RunCommand"  # Codex's own tool: never answered, so it is the move
    event = {"kind": "tool_call", "payload": {"name": "Grep"}}
    other = {"item": {"type": "mcp_tool_call", "server": "someone-else", "tool": "Grep"}}
    named = lead_codex._named(event, other)["payload"]["name"]  # noqa: SLF001
    from dodaios.rsi.bench.lead_cli import _Served  # noqa: PLC2701

    assert named == "mcp__someone-else__Grep"
    assert not _Served(lambda tool, args: "ANSWER", tmp_path).answer(named, {"pattern": "x"})


def test_a_text_answer_a_failed_turn_and_an_early_end(tmp_path: Path) -> None:
    found = {}
    for mode in ("text", "failed", "gone", "refused", "noisy"):
        (tmp_path / mode).mkdir()
        driver, _ = _driver(tmp_path / mode, mode)
        found[mode] = driver(LeadInput("", "hi"), PLATFORM)
    assert found["text"].tool is None and found["text"].text == "On it."
    assert not found["text"].error
    assert found["failed"].error == "the plan's limit is reached"
    # Why it ended: its exit code, and what it said last.
    assert found["gone"].error == (
        "the CLI ended before a first move (exit 3): Error: the tool server did not start"
    )
    assert found["refused"].error == (
        "the CLI ended before a first move (exit 1): unexpected status 400"
    )
    # Error output nobody reads would fill its pipe and stop the CLI.
    assert found["noisy"].text == "On it." and not found["noisy"].error


@pytest.mark.parametrize(("hold_s", "waits"), [(0.0, False), (30.0, True)])
def test_a_call_the_replay_does_not_answer_is_held(hold_s: float, waits: bool) -> None:
    import mcp.types as types

    server = replay_tools.build_server([{"name": "delegate"}], hold_s=hold_s)
    handler = server.request_handlers[types.CallToolRequest]
    request = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name="delegate", arguments={}),
    )

    async def ask() -> Any:
        return await asyncio.wait_for(handler(request), timeout=2.0)

    if waits:
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(ask())
    else:
        assert replay_tools.NOT_RUN in str(asyncio.run(ask()))


# --------------------------------------------------- the switches really work


def _features(monkeypatch: pytest.MonkeyPatch, rows: dict[str, str], code: int = 0) -> list[Any]:
    asked: list[Any] = []

    def run(argv: Any, **kwargs: Any) -> Any:
        asked.append(list(argv))
        out = "\n".join(f"{name}   {state}" for name, state in rows.items())
        return SimpleNamespace(returncode=code, stdout=out, stderr="")

    monkeypatch.setattr(lead_codex.subprocess, "run", run)
    return asked


def test_a_version_whose_switches_work_may_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = dict.fromkeys(REPLAY_OFF, "stable   false")
    asked = _features(monkeypatch, {**rows, "unified_exec": "stable   true"})
    assert still_on(["codex"], {}) == ""
    assert asked[0][-2:] == ["features", "list"] and "shell_tool" in asked[0]


@pytest.mark.parametrize("state", ["stable   true", "removed   false", None])
def test_a_switch_that_does_not_work_stops_the_replay(
    monkeypatch: pytest.MonkeyPatch, state: str | None
) -> None:
    rows = dict.fromkeys(REPLAY_OFF, "stable   false")
    if state is None:
        del rows["shell_tool"]
    else:
        rows["shell_tool"] = state
    _features(monkeypatch, rows)
    assert "shell_tool" in still_on(["codex"], {})


def test_a_version_that_cannot_be_asked_does_not_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    _features(monkeypatch, {}, code=1)
    assert "does not know" in still_on(["codex"], {})

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired("codex", 60)

    monkeypatch.setattr(lead_codex.subprocess, "run", broken)
    assert "could not be read" in still_on(["codex"], {})


# ------------------------------------------------------------ only the plan pays


TOKENS = {"tokens": {"access_token": "made-up"}}


@pytest.mark.parametrize(
    ("auth", "plan"),
    [
        ({**TOKENS, "auth_mode": "chatgpt", "OPENAI_API_KEY": None}, True),
        ({**TOKENS, "auth_mode": "chatgpt", "OPENAI_API_KEY": "sk-made-up"}, True),
        (TOKENS, True),
        ({**TOKENS, "OPENAI_API_KEY": "sk-made-up"}, False),
        ({**TOKENS, "auth_mode": "apikey", "OPENAI_API_KEY": "sk-made-up"}, False),
        ({"OPENAI_API_KEY": "sk-made-up"}, False),
        ({}, False),
        ([], False),
    ],
)
def test_only_a_login_that_can_bill_nothing_but_the_plan_counts(
    tmp_path: Path, auth: Any, plan: bool
) -> None:
    file = tmp_path / "auth.json"
    file.write_text(json.dumps(auth), encoding="utf-8")
    before = file.read_bytes()
    assert only_bills_plan(tmp_path) is plan
    assert file.read_bytes() == before  # it only looks


def test_no_login_or_a_broken_one_does_not_count(tmp_path: Path) -> None:
    assert not only_bills_plan(tmp_path)
    (tmp_path / "auth.json").write_text("{", encoding="utf-8")
    assert not only_bills_plan(tmp_path)


@pytest.fixture
def seat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Codex that is signed in to its plan and whose switches work; nothing is started."""
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "auth.json").write_text(json.dumps({**TOKENS, "auth_mode": "chatgpt"}))
    accounts: list[str] = []

    def env(platform: str) -> dict[str, str]:
        accounts.append(platform)
        return {"CODEX_HOME": str(home), "OPENAI_API_KEY": "sk-made-up"}

    monkeypatch.setattr(runner_cli, "_account_env", env)
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(lead_world, "_codex_cooling", lambda: False)
    monkeypatch.setattr(lead_world, "still_on", lambda prefix, env: "")
    monkeypatch.setattr(lead_world, "_version", lambda prefix, env: "1.0")
    monkeypatch.setattr(lead_world, "_tool_rows", lambda session, loop: [{"name": "delegate"}])
    return home


def _build(tmp_path: Path) -> lead_world.Built:
    newest = SimpleNamespace(
        cli="codex-cli", model="gpt-x", effort="medium", session_id="s1", system="", message="hi"
    )
    turns = SimpleNamespace(turns=lambda limit=1: [newest], turn=lambda seq: None)
    return lead_world.build(home=tmp_path / "data", turns=turns, loop=None, idle=lambda: True)


@pytest.mark.usefixtures("seat")
def test_a_round_replays_on_codex_and_watches_the_codex_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[str] = []
    monkeypatch.setattr(lead_world, "plan_usage", lambda platform: read.append(platform))
    built = _build(tmp_path)
    assert built.world is not None, built.reason
    assert isinstance(built.world.driver, CodexReplay)
    assert built.world.driver.cwd == paths.replay_workspace_dir()
    assert "OPENAI_API_KEY" not in built.world.driver.env
    built.world.budget.take()
    assert read and set(read) == {"codex"}


def test_a_round_does_not_replay_when_a_key_could_be_billed(tmp_path: Path, seat: Path) -> None:
    (seat / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "sk-made-up"}))
    built = _build(tmp_path)
    assert built.world is None and "only its plan can be billed" in built.reason


@pytest.mark.usefixtures("seat")
def test_a_round_does_not_replay_after_a_limit_or_without_its_switches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lead_world, "still_on", lambda prefix, env: "its switch for x is gone")
    built = _build(tmp_path)
    assert built.world is None and "cannot be held back" in built.reason
    monkeypatch.setattr(lead_world, "_codex_cooling", lambda: True)
    built = _build(tmp_path)
    assert built.world is None and "cooling down" in built.reason


# ------------------------------------------------ what a recorded turn holds


def test_the_instructions_come_apart_from_a_message_as_they_went_in() -> None:
    message = identity_block("LINE ONE\n\nLINE TWO") + "Hello"
    assert split_identity(message) == ("LINE ONE\n\nLINE TWO", "Hello")
    for plain in ("Hello", "", "Hello " + message, "<jarvis_identity>\nnever closed"):
        assert split_identity(plain) == ("", plain)


def _task() -> Task:
    check = {"expect": {"tools": ["delegate"]}, "opening": False, "role": "guard"}
    return Task("t", Domain.FIRST_MOVE, Source.MINED, "g", {"turn": {"seq": 1}}, check)


def _world(message: str, driver: Any) -> FirstMoveWorld:
    row = SimpleNamespace(cli="codex-cli", system="", message=message)
    return FirstMoveWorld(
        platform=PLATFORM, driver=driver, budget=Budget(5), recorded={1: row}.get
    )


def test_a_recorded_new_conversation_replays_with_its_instructions() -> None:
    from dodaios.rsi.bench.first_move import Move

    seen: list[LeadInput] = []

    def driver(lead: LeadInput, platform: Platform) -> Move:
        seen.append(lead)
        return Move(tool="delegate")

    said = dodaios_harness.lead_message(
        "Ask Scout", continuation=False, brief=lambda: dodaios_harness.BRIEF_LINE
    )
    found = lead_replay.run(_task(), _world(identity_block("THE INSTRUCTIONS") + said, driver))
    assert not found.void
    assert seen == [LeadInput("THE INSTRUCTIONS", said)]


def test_a_recorded_continued_conversation_is_not_replayed_without_its_instructions() -> None:
    def driver(*args: Any) -> Any:
        pytest.fail("no replay starts")

    world = _world("And now the second one", driver)
    found = lead_replay.run(_task(), world)
    assert found.void == (
        "recorded in a continued conversation, without the lead's instructions"
    )
    assert world.budget.calls == 0


def test_a_brief_template_comes_from_a_new_codex_conversation_only() -> None:
    said = "An earlier request." + dodaios_harness.message_lines(
        "An earlier request.", continuation=False, brief=dodaios_harness.BRIEF_LINE
    )
    found = template_of("", identity_block("THE INSTRUCTIONS") + said)
    assert isinstance(found, Template) and found.system == "THE INSTRUCTIONS"
    assert found == template_of("THE INSTRUCTIONS", said)
    assert template_of("", said) == "the recorded turn has no system prompt"
