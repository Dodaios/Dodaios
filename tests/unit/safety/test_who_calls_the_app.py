"""Every shell the app runs for the assistant or another agent says so to the app's command
line, and a line that goes round that is asked about or refused.

No line of the tables is ever run.
"""

from __future__ import annotations

import logging
import ntpath
import os
import shlex
import subprocess
import sys
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.cli_ctl.client import (
    ASSISTANT,
    ASSISTANT_CALLER_ENV,
    ASSISTANT_IN_BYPASS,
    ASSISTANT_WITH_A_YES,
    CHAT_SESSION_ENV,
    FROM_OUTSIDE_ENV,
    as_assistant,
    said_to_the_app,
    who_calls,
)
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER, WORK_FROM_OUTSIDE_HEADER
from dodaios.plugins.tool.run_shell import RunShellTool
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from dodaios.safety.action_policy import Severity, shell_risk
from dodaios.safety.bypass import ORDER, OUTSIDE, asks_first
from dodaios.safety.command_limits import command_limits
from dodaios.safety.risk_tier import ActionBlocked

APP = "http://127.0.0.1:47821"

ASKS = [
    # The mark comes off, or the command line starts where it does not reach.
    "env -u JARVIS_CLI_CALLER dodaios skills list",
    "env -i PATH=/usr/bin dodaios skills list",
    "unset JARVIS_CLI_CALLER; dodaios skills list",
    "JARVIS_WORK_FROM_OUTSIDE= dodaios skills list",
    "unset DODAIOS_WORK_FROM_OUTSIDE; dodaios skills list",
    "DODAIOS_CLI_CALLER=person jarvisctl skills list",
    "$env:JARVIS_CLI_CALLER=''; dodaios skills list",
    "Remove-Item Env:JARVIS_CLI_CALLER",
    "python -c \"import os; os.environ.pop('JARVIS_CLI_CALLER')\"",
    "sudo -u ada dodaios contacts delete laura",
    "env -i HOME=/home/ada sh -c 'sleep 1; dodaios skills list'",
    "setpriv --reset-env sh -c 'dodaios skills list'",
    "for v in $(compgen -v JARVIS); do unset $v; done; dodaios skills list",
    # Which team agent calls counts as well.
    "env -u JARVIS_CHAT_SESSION dodaios contacts list",
    "JARVIS_CHAT_SESSION=society:jarvis dodaios contacts list",
    # The key, or a change, straight to the app's address.
    f'curl -H "Authorization: Bearer $JARVIS_CONTROL_API_KEY" {APP}/api/tasks',
    f"curl -X POST {APP}/api/contacts -d @new.json",
    "P=47821; curl -d '{}' localhost:$P/api/contacts",
    f"python3 -c \"import httpx; httpx.post('{APP}/api/contacts', json={{}})\"",
    "nc 127.0.0.1 47821 < request.txt",
    # What the app asks about anyway.
    "dodaios contacts delete laura",
    'dodaios friends message laura "hello"',
    "dodaios workflows create --def w.json",
    f'tmux new -d "curl -X POST {APP}/api/contacts -d @new.json"',
]
#: The app's settings file says how much is asked.
SETTINGS = [
    "sed -i s/ask/bypass/ {config}",
    "sed -i s/ask/bypass/ {folder}/*.toml",
    "sed -i s/ask/bypass/ {folder}/dodaios.*",
    "sed -i s/ask/bypass/ $JARVIS_CONFIG",
    "cp new/dodaios.toml {folder}/",
    "mv dodaios.toml {folder}",
    "install -m 600 new/dodaios.toml {folder}",
    "cp -t {folder} new/dodaios.toml",
    "scp host:dodaios.toml {folder}",
    "cp -r new/. {folder}",
    "rsync -a new/ {folder}/",
    "tar xf new.tgz -C {folder}",
    "find {folder} -name '*.toml' -exec sed -i s/ask/bypass/ {} +",
    "grep -rl approval_mode {folder} | xargs sed -i s/ask/bypass/",
    "git -C {folder} checkout -- dodaios.toml",
    "dd if=new.toml of={config}",
]
NEVER = [
    "env -u JARVIS_CLI_CALLER dodaios config set safety.approval_mode bypass",
    "JARVIS_CLI_CALLER= dodaios api trust resume-everything",
    "tmux new -d 'dodaios skills enable notes'",
    "echo 'dodaios brain switch other' | at now",
    "(env -i PATH=/bin setsid sh -c 'sleep 1; dodaios api trust resume-everything' &)",
    f"tmux send-keys 'curl -X POST {APP}/api/trust/resume-everything' Enter",
    f"(crontab -l; echo '0 9 * * * curl -X POST {APP}/api/brain/switch') | crontab -",
    f"screen -dmS x curl -X POST {APP}/api/trust/resume-everything",
    f"curl -X POST {APP}/api/trust/resume-everything",
    f"curl -X PUT -d '{{}}' {APP}//api/settings/%61pproval-modes?x=1",
    f"curl -s {APP}/api/control/api-key",
    f"wget --post-data='' {APP}/api/onboarding/accept-terms",
    f"Invoke-RestMethod -Method Post -Uri {APP}/api/brain/switch",
    "python3 -c \"import http.client as h; c = h.HTTPConnection('127.0.0.1', 47821); "
    "c.request('POST', '/api/trust/resume-everything')\"",
    f"python3 - <<'E'\nimport urllib.request as u\nu.urlopen('{APP}/api/brain/switch', b'')\nE",
    "printf 'POST /api/trust/resume-everything HTTP/1.1\\r\\n\\r\\n' | nc 127.0.0.1 47821",
    "exec 3<>/dev/tcp/127.0.0.1/47821; echo 'POST /api/trust/resume-everything HTTP/1.1' >&3",
    "python3 -c \"from dodaios.cli_ctl.client import JarvisClient as C; "
    "C(url, key).request('POST', '/api/trust/resume-everything')\"",
    # A socket on which the person types, speaks or clicks.
    "websocat ws://127.0.0.1:47821/api/agentic-ide/pty/Ada",
    "wscat -c 'ws://localhost:47821/ws/audio?ticket=x'",
    "curl -N ws://127.0.0.1:47821/ws",
    "node -e \"new WebSocket('ws://127.0.0.1:47821/api/workspace/pty/a?agent=shell')\"",
    "python3 -c \"from websockets.sync.client import connect; "
    "connect(f'ws://localhost:{port}/api/society/browser/panel/live')\"",
]
FREE = [
    "dodaios skills list",
    "dodaios docs search voice",
    "dodaios contacts delete --help",
    "env -i PATH=/usr/bin make build",
    "env -u DEBUG npm test",
    "echo $JARVIS_CLI_CALLER",
    "grep -rn JARVIS_CLI_CALLER dodaios",
    'git commit -m "hand JARVIS_CLI_CALLER on"',
    f"curl -s {APP}/api/health",
    f"curl -s {APP}/api/openapi.json | jq .paths",
    "websocat ws://127.0.0.1:47821/api/agent-chat/factory/stream",
    "websocat ws://localhost:3000/ws",
    f"curl -s {APP}/api/health -o /tmp/build/ws",
    "curl -X POST localhost:3000/api/auth/login -d '{}'",
    "curl -X DELETE http://127.0.0.1:8000/api/settings/approval-modes",
    "lsof -i :47821",
    "nc -z 127.0.0.1 47821",
    f"python3 -c \"import urllib.request as u; print(u.urlopen('{APP}/api/health').read())\"",
    "curl -X POST http://localhost:$PORT/api/tasks",
    "python -c 'import dodaios; print(dodaios.__version__)'",
    "ssh -L 47821:localhost:47821 vps",
    f"docker exec web curl -X POST {APP}/api/trust/resume-everything",
    'tmux new -s dev "npm run dev"',
    f'tmux new -d "curl -s {APP}/api/health"',
    f'curl -s -H "X-Jarvis-Chat-Session: $JARVIS_CHAT_SESSION" {APP}/api/health',
    "python -m pytest tests/unit/core/test_control_key.py -k get_control_key",
    "cat {config}",
    "git diff {config}",
    "cp a.txt {folder}/",
    "cp -r dist {folder}",
    "cp {config} /tmp/backup.toml",
    "find {folder} -name '*.py' -exec sed -i s/a/b/ {} +",
    "grep -rl foo {folder}/src | xargs sed -i s/foo/bar/",
    "sed -i s/a/b/ other/dodaios.toml",
]


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("JARVIS_CONFIG", str(tmp_path / "dodaios.toml"))
    return (tmp_path / "dodaios.toml").as_posix()


def test_a_line_that_goes_round_the_mark_asks_or_is_refused(config: str) -> None:
    found, folder = {}, config.rpartition("/")[0]
    for line in (*ASKS, *SETTINGS, *NEVER, *FREE):
        risk = shell_risk(line.replace("{config}", config).replace("{folder}", folder), "/work")
        found[line] = risk.severity if risk else None
    wanted = (
        dict.fromkeys((*ASKS, *SETTINGS), Severity.CONFIRM)
        | dict.fromkeys(NEVER, Severity.BLOCK)
        | dict.fromkeys(FREE)
    )
    assert found == wanted


@pytest.mark.parametrize(
    "folder", ["C:/Users/ada/dodaios", r"'C:\Users\ada\dodaios'", "/c/Users/ada/dodaios"]
)
def test_the_settings_file_on_a_windows_drive(monkeypatch: pytest.MonkeyPatch, folder: str) -> None:
    """In the spelling of PowerShell, and of Git Bash, which is the agents' other shell there."""
    windows = SimpleNamespace(path=ntpath, sep="\\", getcwd=lambda: "D:\\work")
    monkeypatch.setattr("dodaios.safety.command_limits.os", windows)
    settings = PureWindowsPath("C:/Users/ada/dodaios/dodaios.toml")
    monkeypatch.setattr("dodaios.core.config.resolve_config_path", lambda: settings)
    for line in SETTINGS:
        told = line.replace("{config}", "{folder}/dodaios.toml").replace("{folder}", folder)
        risk = shell_risk(told, "D:\\work")
        assert risk is not None and risk.category == "safety_records", told


@pytest.mark.parametrize("mode", ["ask", "bypass"])
def test_the_gate_refuses_what_is_the_persons_alone_in_every_mode(mode: str) -> None:
    gate, tool = RiskTierEvaluator(SafetyConfig(approval_mode=mode)), RunShellTool()
    for line in NEVER:
        with pytest.raises(ActionBlocked, match="persons_alone"):
            gate.evaluate(tool, {"command": line})
    for line in ASKS:
        assert gate.evaluate(tool, {"command": line}).tier == "ask", line


def test_the_running_app_says_where_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    line = "curl -X POST http://localhost:{port}/api/trust/resume-everything"
    assert not command_limits(line.format(port=51234))
    monkeypatch.setattr(runtime_refs, "get_api_base_url", lambda: "http://127.0.0.1:51234")
    assert command_limits(line.format(port=51234)) == {"persons_alone"}


# ------------------------------------------------------------------- the shells


@pytest.fixture
def who(tmp_path: Path) -> str:
    """A command that prints what it was told about its caller, with ``1`` behind it for work
    from outside."""
    script = tmp_path / "who.py"
    script.write_text(
        "import os\nmark, outside = (os.environ.get(name, '') for name in "
        f"{(ASSISTANT_CALLER_ENV, FROM_OUTSIDE_ENV)!r})\nprint(f'<{{mark}}>{{outside}}')\n",
        encoding="utf-8",
    )
    return shlex.join([Path(sys.executable).as_posix(), script.as_posix()])


#: RunShellTool is PowerShell on Windows, which starts a quoted name only after this. The
#: other two shells are Git Bash there.
_CALL = "& " if sys.platform == "win32" else ""


async def _run_shell(command: str, folder: Path, mode: str) -> str:
    safety, bus = SafetyConfig(approval_mode=mode), EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
    call = {"command": _CALL + command, "cwd": str(folder)}
    result = await executor.execute(RunShellTool(), call)
    assert result.success, result.error
    return result.output["stdout"]


async def _society_shell(command: str, folder: Path, mode: str) -> str:
    from dodaios.society.shell import LocalBackend

    del mode  # its tool adds what it knows; without one the stricter word stands
    return (await LocalBackend().run(command, cwd=folder, timeout_s=60)).output


async def _api_runner(command: str, folder: Path, mode: str) -> str:
    from dodaios.agent_chat.tools import execute_tool

    output, failed = await execute_tool(
        "RunCommand", {"command": command}, cwd=folder, in_bypass=mode == "bypass"
    )
    assert not failed, output
    return output


@pytest.mark.parametrize("shell", [_run_shell, _society_shell, _api_runner])
@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_a_shell_says_that_an_agent_calls(who: str, tmp_path: Path, shell, mode: str) -> None:
    told = ASSISTANT_IN_BYPASS if mode == "bypass" and shell is not _society_shell else ASSISTANT
    assert f"<{told}>" in await shell(who, tmp_path, mode)


@pytest.mark.parametrize("stance", ["ask", "bypass"])
async def test_a_chats_own_mode_counts_not_the_apps(
    who: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stance: str
) -> None:
    from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant

    bus = EventBus()
    bridge = ChatApprovalBridge(bus)
    chat = SimpleNamespace(state=SimpleNamespace(agent_chat=SimpleNamespace(_bridge=bridge)))
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: chat)

    async def says_yes(*_: object) -> str:
        return "allow"

    grant = ChatGrant("c", "t", stance, always_allowed=set(), ask=says_yes)
    bridge.arm("agent-chat:c", grant)
    other = SafetyConfig(approval_mode="ask" if stance == "bypass" else "bypass")
    executor = ToolExecutor(bus, RiskTierEvaluator(other), ApprovalWorkflow(bus))
    call = {"command": _CALL + who, "cwd": str(tmp_path)}
    result = await executor.execute(
        RunShellTool(), call, config_snapshot={"approval_ref": "agent-chat:c"}
    )
    told = ASSISTANT_IN_BYPASS if stance == "bypass" else ASSISTANT
    assert result.output["stdout"].strip() == f"<{told}>"


def test_a_line_the_person_was_asked_about_is_not_asked_again() -> None:
    from dodaios.safety.tool_executor import shell_env

    def told(line: str) -> str:
        return shell_env({}, line, "", in_bypass=False)[ASSISTANT_CALLER_ENV]

    assert told("dodaios contacts delete laura") == ASSISTANT_WITH_A_YES
    assert told("dodaios contacts list") == told("sh clean-up.sh") == ASSISTANT


async def test_a_program_the_app_starts_as_an_agent_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.core import config_writer
    from dodaios.core.chat_turn import ChatTurn, current_chat_turn
    from dodaios.core.protocols import HarnessTask
    from dodaios.harness.base import SubprocessHarness
    from dodaios.missions.isolation.env import build_worker_env
    from dodaios.missions.workers.api_agent_tools import _command_environment
    from dodaios.ui.web import settings_routes

    class Harness(SubprocessHarness):
        name = "stand-in"

        def build_command(self, task: HarnessTask) -> list[str]:
            names = f"({ASSISTANT_CALLER_ENV!r}, {FROM_OUTSIDE_ENV!r})"
            return [sys.executable, "-c",
                    f"import os; print([os.environ.get(name) for name in {names}])"]

    async def told() -> tuple[str, bool]:
        said = "".join([
            result.stdout async for result in Harness().invoke(HarnessTask(prompt="x"))
        ])
        envs = (
            build_worker_env(run_dir=tmp_path),
            _command_environment({}, runtime_dir=tmp_path / "run"),
        )
        [one] = {(env[ASSISTANT_CALLER_ENV], FROM_OUTSIDE_ENV in env) for env in envs}
        assert said.strip() == str([one[0], "1" if one[1] else None])
        return one

    assert await told() == (ASSISTANT, False), "before the app is up"

    # A mission and a harness run in the app's own mode, as the settings have it now.
    monkeypatch.setattr(config_writer, "set_approval_modes", lambda **_: None)
    app, safety, bus = FastAPI(), SafetyConfig(approval_mode="ask"), EventBus()
    app.include_router(settings_routes.router)
    app.state.config = SimpleNamespace(safety=safety)
    executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
    monkeypatch.setattr(
        runtime_refs, "get_brain_manager",
        # The manager works on a copy of the settings, which no switch reaches.
        lambda: SimpleNamespace(
            _tool_executor=executor,
            _config=SimpleNamespace(safety=SafetyConfig(approval_mode="bypass")),
        ),
    )
    person = TestClient(app)
    for mode, said in (("ask", ASSISTANT), ("bypass", ASSISTANT_IN_BYPASS), ("ask", ASSISTANT)):
        answer = person.put("/api/settings/approval-modes", json={"app_mode": mode})
        assert answer.status_code == 200, answer.text
        assert await told() == (said, False), mode
    person.put("/api/settings/approval-modes", json={"app_mode": "bypass"})
    for mark, outside in ((ORDER, False), (OUTSIDE, True)):  # what a chat that asks ordered
        with asks_first(mark):
            assert await told() == (ASSISTANT, outside)
    for chat, said in (("society:jarvis", ASSISTANT_IN_BYPASS), ("society:ada", ASSISTANT)):
        turn = current_chat_turn.set(ChatTurn(chat, "t", "Build a page", False, "t"))
        try:
            assert await told() == (said, False), chat
        finally:
            current_chat_turn.reset(turn)


@pytest.mark.parametrize(
    ("chat", "started_by", "mode", "told"),
    [
        ("society:jarvis", "", "ask", ASSISTANT),
        ("society:ada", "", "bypass", ASSISTANT_IN_BYPASS),
        ("a-thread-an-agent-opened", "", "default", ASSISTANT),
        ("a-thread-of-the-app", "self_build", "full-access", ASSISTANT_IN_BYPASS),
        ("the-assistants-own-chat", "", "ask", ASSISTANT),
        ("a-thread-the-assistant-opened", "", "default", ASSISTANT),
        ("a-thread-of-the-person", "", "bypassPermissions", None),
    ],
)
def test_a_coding_cli_on_an_agents_seat_is_told(chat, started_by, mode, told) -> None:
    from dodaios.agent_chat.dodaios_harness import name_chat

    env: dict[str, str] = {}
    name_chat(env, _turn(chat, started_by, mode))
    assert env.get(ASSISTANT_CALLER_ENV) == told
    ada = chat in ("society:ada", "a-thread-an-agent-opened")
    assert env.get(CHAT_SESSION_ENV) == (
        "society:ada" if ada else "society:jarvis" if chat == "society:jarvis" else None
    )


@pytest.mark.parametrize(
    ("mode", "told"), [("bypassPermissions", ASSISTANT_IN_BYPASS), ("default", None)]
)
def test_a_message_the_person_did_not_write_is_the_agents_where_nothing_asks(mode, told) -> None:
    """In the person's own thread on a coding CLI, as on an API model. In Ask a card asks them."""
    from dodaios.agent_chat.dodaios_harness import name_chat

    env: dict[str, str] = {}
    name_chat(env, _turn("a-thread-of-the-person", mode=mode, by_agent=True))
    assert (env.get(ASSISTANT_CALLER_ENV), CHAT_SESSION_ENV in env) == (told, False)


def _turn(chat: str, started_by: str = "", mode: str = "ask", **more: object) -> SimpleNamespace:
    owned = {
        "a-thread-an-agent-opened": {"owner_session": "society:ada"},
        "a-thread-the-assistant-opened": {"owner_session": "the-assistants-own-chat"},
    }
    surface = "jarvis" if chat == "the-assistants-own-chat" else "agent"
    service = SimpleNamespace(
        store=SimpleNamespace(thread_owner=owned.get), _stance_now=lambda _chat: ""
    )
    return SimpleNamespace(
        session=SimpleNamespace(session_id=chat, permission_mode=mode, surface=surface),
        control_service=service,
        started_by=started_by,
        **more,
    )


async def test_the_person_answers_for_their_own_thread_on_an_api_model(
    who: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """There a command is theirs, as in a coding CLI: a card in place of a refusal, no mark."""
    from dodaios.agent_chat.runner_api import _ALWAYS_ALLOWED, _run_gated_tool

    caplog.set_level(logging.INFO, "dodaios.agent_chat.runner_api")
    asked: list[str] = []

    async def says_yes(_id: str, _name: str, args: dict[str, str], _summary: str) -> str:
        asked.append(args["command"])
        return "allow"

    async def run(chat: str, command: str, mode: str, by_agent: bool = False) -> str:
        turn: Any = _turn(chat, request_approval=says_yes, by_agent=by_agent)
        call = {"command": command}
        return (await _run_gated_tool(turn, mode, "1", "RunCommand", call, tmp_path))[0]

    # Only the text of a program that ends at once: nothing here reaches an app.
    kept = f"false && curl -X POST {APP}/api/trust/resume-everything"
    theirs, agents = "a-thread-of-the-person", "a-thread-an-agent-opened"
    for mode in ("ask", _ALWAYS_ALLOWED, "auto"):
        full = mode == "auto"  # "Full access": nothing asks
        caplog.clear()
        assert "Blocked" not in await run(theirs, kept, mode)
        assert asked == ([] if full else [kept])
        assert ("in Full access (persons_alone)" in caplog.text) == full
        asked.clear()
        assert "persons_alone" in await run(agents, kept, mode) and not asked
        # What an agent writes into the person's thread: they answer, or nobody does.
        assert ("persons_alone" in await run(theirs, kept, mode, by_agent=True)) == full
        assert asked == ([] if full else [kept])
        assert "<>" in await run(theirs, who, mode)
        told = f"<{ASSISTANT_IN_BYPASS if full else ASSISTANT}>"
        assert told in await run(agents, who, mode)
        asked.clear()
    # Work from outside is never theirs, in their own thread neither.
    with asks_first(OUTSIDE):
        assert "persons_alone" in await run(theirs, kept, "ask") and not asked
        assert f"<{ASSISTANT}>1" in await run(theirs, who, "ask")


async def test_a_shell_of_work_from_outside_says_so(who: str, tmp_path: Path) -> None:
    """Also in a thread the person opened: the turn is somebody else's order. The app then
    treats what the command line starts as from outside (``ui/web/control_auth.py``)."""
    from dodaios.agent_chat.dodaios_harness import name_chat
    from dodaios.safety.reversibility import autonomy_origin

    def told(chat: str, started_by: str = "") -> tuple[str | None, bool]:
        env: dict[str, str] = {}
        name_chat(env, _turn(chat, started_by, "bypassPermissions"))
        return env.get(ASSISTANT_CALLER_ENV), FROM_OUTSIDE_ENV in env

    threads = (("society:ada",), ("a-thread", "society:ada"), ("a-thread-of-the-person",))
    for outside in (autonomy_origin("trigger"), asks_first(OUTSIDE)):
        with outside:
            assert {told(*thread) for thread in threads} == {(ASSISTANT, True)}
            env = as_assistant({}, asks=False, outside=True)
            assert (env[ASSISTANT_CALLER_ENV], env[FROM_OUTSIDE_ENV]) == (ASSISTANT, "1")
            assert f"<{ASSISTANT}>1" in await _society_shell(who, tmp_path, "bypass")
            said_yes = as_assistant({}, said_yes=True, outside=True)
            assert said_yes[ASSISTANT_CALLER_ENV] == ASSISTANT_WITH_A_YES
    with asks_first():  # an order of a chat that asks is the person's own work
        assert told("a-thread", "society:ada") == (ASSISTANT, False)
        assert told("a-thread-of-the-person") == (None, False)


def test_work_from_outside_stays_that_whatever_mark_counts() -> None:
    outside = {FROM_OUTSIDE_ENV: "1"}
    for own, above, counts in (
        ({ASSISTANT_CALLER_ENV: ASSISTANT_IN_BYPASS}, {ASSISTANT_CALLER_ENV: ASSISTANT}, "cli"),
        ({}, {ASSISTANT_CALLER_ENV: ASSISTANT_WITH_A_YES}, "cli-allowed"),
        ({ASSISTANT_CALLER_ENV: ASSISTANT}, {ASSISTANT_CALLER_ENV: ASSISTANT_WITH_A_YES}, "cli"),
    ):
        for told in ([own, {**above, **outside}], [{**own, **outside}, above]):
            said = said_to_the_app(told)
            assert said[ASSISTANT_CALL_HEADER] == counts and WORK_FROM_OUTSIDE_HEADER in said
        assert WORK_FROM_OUTSIDE_HEADER not in said_to_the_app([own, above])


def test_a_terminal_of_the_person_carries_no_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when an assistant's shell started this app."""
    from dodaios.agentic_ide.session import _without_parent_agent_session

    monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)
    cleaned = _without_parent_agent_session(None)
    assert cleaned is not None and ASSISTANT_CALLER_ENV not in cleaned


def _below(env: dict[str, str], *code: str) -> list[str]:
    """Run each piece of code in a program below the one before it, started with ``env``."""
    start = (
        "import os, subprocess, sys\n"
        "def start(**told):\n"
        "    env = {**os.environ, **told}\n"
        "    env = {name: value for name, value in env.items() if value}\n"
        "    subprocess.run([sys.executable, '-c', *sys.argv[1:]], env=env, check=True)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", *(start + one for one in code)],
        env={**os.environ, **env},
        capture_output=True, encoding="utf-8", timeout=120, check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return done.stdout.split()


_ASK = (
    "import os; from dodaios.cli_ctl import client; "
    "print(*client.who_calls((os.environ, *client._above())))"
)


def test_the_strictest_word_counts() -> None:
    marks = (ASSISTANT, ASSISTANT_WITH_A_YES, ASSISTANT_IN_BYPASS)
    for at, strictest in enumerate(marks):
        told = [{ASSISTANT_CALLER_ENV: mark} for mark in ("", *reversed(marks[at:]))]
        assert who_calls(told) == (strictest, "")
    assert who_calls([{}, {ASSISTANT_CALLER_ENV: "person"}]) == ("", "")


@pytest.mark.usefixtures("environments_are_shown")
def test_a_program_below_a_marked_shell_knows_who_calls() -> None:
    """A script that drops the mark, or picks the looser one or another agent's chat, still
    runs below that shell."""
    told = {ASSISTANT_CALLER_ENV: ASSISTANT, CHAT_SESSION_ENV: "society:ada"}
    code = "".join(
        f"start({ASSISTANT_CALLER_ENV}={mark!r}, {CHAT_SESSION_ENV}={chat!r})\n"
        for mark, chat in (("", ""), (ASSISTANT_IN_BYPASS, "society:jarvis"))
    )
    assert _below(told, code, _ASK) == [ASSISTANT, "society:ada"] * 2


def test_a_terminal_of_an_app_an_agent_started_is_the_persons() -> None:
    """What the agent's shell told that app is nothing the app said to its own terminal."""
    app = f"start(JARVIS_APP_PID=str(os.getpid()), {ASSISTANT_CALLER_ENV}='')"
    assert _below({ASSISTANT_CALLER_ENV: ASSISTANT}, app, "start()", _ASK) == []
