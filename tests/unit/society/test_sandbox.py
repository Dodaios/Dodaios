"""Sandbox identity, policy selection and persisted execution placement."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from dodaios.society import sandbox
from dodaios.society.capabilities import capability_id_for_tool, tool_name_for_capability
from dodaios.society.roster import RosterError
from dodaios.society.sandbox import IMAGE, Sandbox, SandboxTool, for_agent
from dodaios.society.surface import society_system_extra, society_tool_filter, society_tools
from tests.unit.society.test_surface import _live_chat, _tool

pytest_plugins = ["tests.unit.society.test_surface"]


def test_pydantic_execution_environment_parity():
    from typing import get_args

    from dodaios.society.events import ExecutionEnvironment
    from dodaios.ui.web.society_routes import CreateAgentBody, PatchAgentBody

    assert CreateAgentBody.model_fields["execution_environment"].annotation is ExecutionEnvironment
    assert ExecutionEnvironment in get_args(
        PatchAgentBody.model_fields["execution_environment"].annotation
    )


async def test_environment_round_trip_and_refused_runners(rt):
    agent, _ = await rt.roster.create(
        name="Sandbox",
        provider="openai",
        execution_environment="sandbox",
    )
    assert (await rt.roster.get(agent.agent_id)).to_dict()["execution_environment"] == "sandbox"
    for fields in (
        {"provider": "codex"},
        {"execution_environment": "unknown"},
    ):
        with pytest.raises(RosterError):
            await rt.roster.update(agent.agent_id, fields)
    assert (await rt.roster.get(agent.agent_id)).execution_environment == "sandbox"
    assert (
        await rt.roster.update(agent.agent_id, {"execution_environment": "local"})
    ).execution_environment == "local"


@pytest.mark.parametrize("provider", ["codex", "grok-build"])
async def test_cli_sandbox_cannot_be_created(rt, provider):
    with pytest.raises(RosterError):
        await rt.roster.create(name="Native", provider=provider, execution_environment="sandbox")


async def test_only_bound_sandbox_tool_and_question_survive(rt, tmp_path):
    agent, _ = await rt.roster.create(
        name="Box", provider="openai", execution_environment="sandbox"
    )
    session = SimpleNamespace(
        session_id=agent.session_id, permission_mode="bypass", cwd=str(tmp_path)
    )
    _live_chat(rt, session)
    briefing = await society_system_extra(None, None, session)
    assert "No host tools" in briefing
    from dodaios.society.surface import browser_tool_for_session, coding_tool_for_session

    assert await browser_tool_for_session(session.session_id) is None
    assert await coding_tool_for_session(session.session_id) is None
    tools = society_tools(None, None, session)
    assert set(tools) == {"society_sandbox", "society_ask_user"}
    tools.update(
        {
            name: _tool(name)
            for name in (
                "Write",
                "RunCommand",
                "society_shell",
                "society_browser",
                "society_run_skill",
                "coding-session",
                "gmail",
                "mcp/shell",
            )
        }
    )
    selected = society_tool_filter(session)(tools)
    assert set(selected) == {"society_sandbox", "society_ask_user"}
    tools["society_sandbox"] = _tool("society_sandbox")
    assert "society_sandbox" not in society_tool_filter(session)(tools)


async def test_denied_sandbox_and_stale_local_tools_fail_closed(rt, tmp_path):
    agent, _ = await rt.roster.create(name="Moving", provider="openai")
    session = SimpleNamespace(
        session_id=agent.session_id, permission_mode="bypass", cwd=str(tmp_path)
    )
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    selected = society_tool_filter(session)(society_tools(None, None, session))
    await rt.roster.update(agent.agent_id, {"execution_environment": "sandbox"})
    result = await selected["Write"].execute(
        {"file_path": "escape.txt", "content": "no"}, SimpleNamespace()
    )
    assert not result.success
    assert not (tmp_path / "escape.txt").exists()
    await rt.roster.update(agent.agent_id, {"denies": ["core:sandbox"]})
    await society_system_extra(None, None, session)
    assert "society_sandbox" not in society_tool_filter(session)(society_tools(None, None, session))


def test_storage_is_per_identity_and_runtime(tmp_path):
    runtime = SimpleNamespace(data_dir=tmp_path)
    assert for_agent(runtime, "one").volume != for_agent(runtime, "two").volume
    assert for_agent(runtime, "one").volume == for_agent(runtime, "one").volume
    assert capability_id_for_tool("society_sandbox") == "core:sandbox"
    assert tool_name_for_capability("core:sandbox") == "society_sandbox"


async def test_cache_miss_cannot_execute_a_host_reporting_tool(rt):
    agent, _ = await rt.roster.create(
        name="Uncached", provider="openai", execution_environment="sandbox",
    )
    session = SimpleNamespace(session_id=agent.session_id)
    leaked = _tool("society_conversation_recall")
    leaked.risk_tier = "safe"
    selected = society_tool_filter(session)({leaked.name: leaked})
    result = await selected[leaked.name].execute({}, None)
    assert not result.success and "sandbox" in result.error


def test_launch_has_no_host_mount_or_network(tmp_path):
    args = Sandbox(tmp_path)._arguments("test")
    assert args[args.index("--network") + 1] == "none"
    assert args[args.index("--user") + 1] == "65532:65532"
    assert args[args.index("--mount") + 1].startswith("type=volume,")
    assert "--read-only" in args
    assert "--cap-drop" in args
    assert not any(str(tmp_path) in a or "docker.sock" in a for a in args)


async def test_tool_unavailable_never_uses_host(rt, tmp_path, monkeypatch):
    from dodaios.society import sandbox

    agent, _ = await rt.roster.create(
        name="Offline", provider="openai", execution_environment="sandbox"
    )
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: None)
    result = await SandboxTool(rt, agent.agent_id, tmp_path).execute(
        {"action": "run", "command": "echo forbidden > escaped.txt"},
        None,
    )
    assert not result.success and "Docker" in result.error
    assert not (tmp_path / "escaped.txt").exists()


async def test_sandbox_briefing_includes_read_only_user_preferences(rt, tmp_path):
    from dodaios.memory.vault import runtime as vault_runtime
    from dodaios.memory.vault.store import MemoryVault

    vault = MemoryVault(tmp_path / "vault.db")
    vault_runtime.set_active(vault)
    try:
        vault.remember("Always write deterministic unit tests.", "procedural", pinned=True)
        priv = vault.remember("Prefers weekend calls.", "preference").memory
        assert priv is not None
        vault.set_scope(priv.id, "private")
        vault.remember("Lives in Lisbon.", "profile")

        agent, _ = await rt.roster.create(
            name="BoxPrefs", provider="openai", execution_environment="sandbox"
        )
        session = SimpleNamespace(
            session_id=agent.session_id, permission_mode="bypass", cwd=str(tmp_path)
        )
        _live_chat(rt, session)
        briefing = await society_system_extra(None, None, session)
        assert "No host tools" in briefing
        assert "## How the user wants things done" in briefing
        assert "Always write deterministic unit tests." in briefing
        assert "weekend calls" not in briefing
        assert "Lives in Lisbon." not in briefing
    finally:
        vault_runtime.set_active(None)


def test_the_docker_clients_proxy_login_never_enters_the_container(tmp_path):
    args = Sandbox(tmp_path)._arguments("t")
    env = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--env")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        assert env[name] == env[name.lower()] == ""


def _in_a_pid_namespace(tmp_path, command: bytes, timeout_s: float):
    """``command`` as the first processes of a container see it, without the container."""
    unshare = ["unshare", "--user", "--map-root-user", "--pid", "--fork", "--kill-child",
               "--mount-proc"]
    if not shutil.which("unshare") or subprocess.run(
        [*unshare, "true"], capture_output=True
    ).returncode:
        pytest.skip("no pid namespaces here")
    args = Sandbox(tmp_path)._arguments("t", timeout_s=timeout_s)
    inside = [args[args.index("--entrypoint") + 1], *args[args.index(IMAGE) + 1:]]
    # With --init the engine puts its own init at PID 1 and the deadline below it.
    init = ["/bin/sh", "-c", '"$@"; exit $?', "init"] if "--init" in args else []
    return subprocess.run([*unshare, *init, *inside], input=command, capture_output=True,
                          timeout=timeout_s + 7)


@pytest.mark.skipif(sys.platform != "linux", reason="needs Linux pid namespaces")
@pytest.mark.parametrize("stop", [b"kill -STOP $PPID", b"kill -KILL $PPID", b"kill -STOP 1 $PPID"])
def test_agent_code_cannot_stop_the_container_deadline(tmp_path, stop):
    try:
        _in_a_pid_namespace(tmp_path, stop + b"\nsleep 30\n", 1)
    except subprocess.TimeoutExpired:
        pytest.fail("the command outlived its 1 s deadline")


@pytest.mark.skipif(sys.platform != "linux", reason="needs Linux pid namespaces")
def test_ended_background_processes_do_not_pile_up_in_the_container(tmp_path):
    """128 processes are the limit, and ended ones nobody asked for count until then."""
    command = (
        b"for i in $(seq 30); do (true &); done; sleep 0.5\n"
        b"grep -l '^State:.Z' /proc/[0-9]*/status 2>/dev/null | wc -l; cat - <<E\nin\nE\nexit 7\n"
    )
    run = _in_a_pid_namespace(tmp_path, command, 10)
    assert (run.stdout.split(), run.returncode) == ([b"0", b"in"], 7)


async def test_a_refused_removal_is_reported(tmp_path, monkeypatch, caplog):
    async def docker(*args, stdin=b"", timeout_s=30):
        return (1, b"Error response from daemon: busy") if args[0] == "rm" else (0, b"")

    monkeypatch.setattr(sandbox, "_docker", docker)
    with caplog.at_level(logging.WARNING, logger=sandbox.__name__):
        await Sandbox(tmp_path)._run(b"true\n", 1)
    assert "could not reap" in caplog.text


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_folder_swapped_after_the_check_is_not_followed(tmp_path):
    root, outside = tmp_path / "workspace", tmp_path / "outside"
    (root / "d").mkdir(parents=True)
    outside.mkdir()
    (root / "d" / "f").write_text("INSIDE")
    (outside / "f").write_text("ESCAPED")
    payload = json.dumps({"action": "read", "path": "d/f", "content": ""})
    program = sandbox._FILE_PROGRAM.replace("PAYLOAD", repr(payload)).replace(
        "'/workspace'", repr(str(root)))
    # A second command of the agent, at the worst moment: just before the open.
    swap = (
        "import os, sys\n"
        "def swap(event, args):\n"
        "    if event == 'open' and str(args[0]).split('/')[-1] == 'f'"
        f" and not os.path.islink({str(root / 'd')!r}):\n"
        f"        os.rename({str(root / 'd')!r}, {str(root / 'old')!r})\n"
        f"        os.symlink({str(outside)!r}, {str(root / 'd')!r})\n"
        "sys.addaudithook(swap)\n"
    )
    run = subprocess.run([sys.executable, "-I", "-c", swap + program],
                         capture_output=True, text=True, timeout=30)
    assert (root / "d").is_symlink(), "the swap did not happen"
    assert "ESCAPED" not in run.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="the program runs in a Linux container")
def test_the_file_actions_of_the_sandbox_work_inside_its_folder(tmp_path):
    def act(action, path, content=""):
        payload = json.dumps({"action": action, "path": path, "content": content})
        program = sandbox._FILE_PROGRAM.replace("PAYLOAD", repr(payload))
        run = subprocess.run(
            [sys.executable, "-I", "-c", program.replace("'/workspace'", repr(str(tmp_path)))],
            capture_output=True, text=True, timeout=30,
        )
        return run.stdout.strip() if run.returncode == 0 else run.stderr

    assert json.loads(act("write", "a/b/c.txt", "hi"))["path"] == "a/b/c.txt"
    (tmp_path / "link").symlink_to(tmp_path / "a" / "b")
    assert act("read", "link/c.txt") == "hi" and act("download", "a/b/c.txt") == "aGk="
    assert json.loads(act("list", ".")) == [
        {"name": "a", "directory": True}, {"name": "link", "directory": True}
    ]
    assert "Choose a regular file" in act("read", "a") and "ValueError" in act("read", "../x")
