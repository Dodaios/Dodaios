"""Remote IDE panes over real SSH against a server that behaves like tmux.

The properties that make "run it on the VPS" worth having: output and input
flow both ways, the agent's session is created once and re-joined afterwards,
a dropped connection re-attaches instead of ending the pane, and only a
session that really ended reports the pane closed.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import pytest

from dodaios.computers import github_access, identity, remote_os, remote_terminal
from dodaios.computers.remote_terminal import SshPtyPool, tmux_session_name
from dodaios.computers.service import ComputerService
from tests.fakes.fake_tmux_server import FakeTmuxServer


@pytest.fixture
async def tmux_server(tmp_path):  # noqa: ANN001, ANN201
    home = tmp_path / "remote-home"
    home.mkdir()
    server = FakeTmuxServer(sftp_root=home)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest.fixture
async def pool(computer_service: ComputerService, tmux_server: FakeTmuxServer):  # noqa: ANN201
    tmux_server.state.authorized.add(identity.public_key_line())
    computer = await computer_service.add_server(
        name="vps", host="127.0.0.1", port=tmux_server.port
    )
    assert computer.health.status == "online"
    remote = SshPtyPool(computer.id, connect=lambda: computer_service.connect(computer.id))
    try:
        yield remote
    finally:
        remote.close_all()


class Screen:
    def __init__(self) -> None:
        self.text = ""
        self.closed: list[int] = []

    async def output(self, _tid: str, chunk: str) -> None:
        self.text += chunk

    async def exit(self, _tid: str, code: int) -> None:
        self.closed.append(code)

    async def wait_for(self, needle: str) -> None:
        for _ in range(250):
            if needle in self.text:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"{needle!r} never arrived; screen: {self.text!r}")


async def _spawn(pool: SshPtyPool, screen: Screen, identity_id: str = "abc123") -> str:
    spawned = await pool.spawn(
        shell_argv=("claude", "--resume", "id-1"),
        shell_id="agentic-ide:t1",
        cwd="/home/test/jarvis-workspaces/app",
        cols=100,
        rows=30,
        on_output=screen.output,
        on_closed=screen.exit,
        meta={"history_id": identity_id},
    )
    return spawned.terminal_id


async def test_spawn_streams_both_ways_inside_a_named_tmux_session(
    pool: SshPtyPool, tmux_server: FakeTmuxServer
) -> None:
    screen = Screen()
    terminal = await _spawn(pool, screen)
    name = tmux_session_name("abc123")

    await screen.wait_for(f"ready {name}")
    assert pool.write(terminal, "hello")
    await screen.wait_for("echo:hello")
    assert tmux_server.tmux.created == [name]
    assert tmux_server.tmux.sizes[name] == (100, 30)
    command = next(c for c in tmux_server.state.commands if "new-session" in c)
    assert "claude --resume id-1" in command
    assert "jarvis-workspaces/app" in command


async def test_resize_reaches_the_server(pool: SshPtyPool, tmux_server: FakeTmuxServer) -> None:
    screen = Screen()
    terminal = await _spawn(pool, screen)
    await screen.wait_for("ready")

    assert pool.resize(terminal, 140, 40)
    name = tmux_session_name("abc123")
    for _ in range(100):
        if tmux_server.tmux.sizes.get(name) == (140, 40):
            break
        await asyncio.sleep(0.02)
    assert tmux_server.tmux.sizes[name] == (140, 40)


async def test_a_dropped_connection_re_attaches_instead_of_closing(
    pool: SshPtyPool, tmux_server: FakeTmuxServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(remote_terminal, "RECONNECT_DELAYS_S", (0.05, 0.05, 0.05))
    screen = Screen()
    terminal = await _spawn(pool, screen)
    await screen.wait_for("ready")

    tmux_server.drop_connections()
    name = tmux_session_name("abc123")
    for _ in range(200):
        if tmux_server.tmux.attaches:
            break
        await asyncio.sleep(0.02)

    assert tmux_server.tmux.attaches == [name], "the same session was re-joined"
    assert screen.closed == [], "a network drop is not the agent exiting"
    await asyncio.sleep(0.1)
    assert pool.write(terminal, "again")
    await screen.wait_for("echo:again")


async def test_close_kills_the_session_and_a_server_side_end_reports_closed(
    pool: SshPtyPool, tmux_server: FakeTmuxServer
) -> None:
    screen = Screen()
    terminal = await _spawn(pool, screen)
    await screen.wait_for("ready")
    name = tmux_session_name("abc123")

    pool.close(terminal)
    for _ in range(200):
        if name not in tmux_server.tmux.alive:
            break
        await asyncio.sleep(0.02)
    assert name not in tmux_server.tmux.alive
    assert not pool.has(terminal)

    # A second pane whose agent ends on the server by itself.
    other = Screen()
    await _spawn(pool, other, identity_id="zzz")
    await other.wait_for("ready")
    tmux_server.tmux.alive.discard(tmux_session_name("zzz"))
    for screen_proc in tmux_server.tmux.screens.pop(tmux_session_name("zzz"), []):
        screen_proc.exit(0)
    for _ in range(200):
        if other.closed:
            break
        await asyncio.sleep(0.02)
    assert other.closed == [0]


def test_pane_launcher_is_create_or_attach_quiet_and_runs_the_agent_itself() -> None:
    host = remote_os.RemoteHost(home="/home/u", path="/opt/homebrew/bin:/usr/bin")
    script = remote_os.pane_launcher_script(
        host,
        name="jv-x",
        self_path="jarvis-agents/.launch/jv-x.sh",
        cwd="/srv/my app",
        argv=("claude", "--resume", "a b"),
        cols=80,
        rows=24,
    )
    assert 'PATH=/opt/homebrew/bin:/usr/bin:"$PATH"' in script
    assert "new-session -A -s jv-x -x 80 -y 24 -c '/srv/my app'" in script
    assert "status off" in script
    # tmux hands its command to the login shell: only `sh <this file> run` goes there.
    assert '"sh \\"$self\\" run"' in script
    assert "exec claude --resume 'a b'" in script
    assert "|| { printf 'The folder %s is missing" in script
    assert remote_terminal.tmux_session_name("a/b c") == "jv-a-b-c"


def _launcher(cwd: str, path: str = "/usr/bin:/bin") -> str:
    return remote_os.pane_launcher_script(
        remote_os.RemoteHost(path=path),
        name="jv-x",
        self_path="pane.sh",
        cwd=cwd,
        argv=("sleep", "2"),
        cols=80,
        rows=24,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX computers")
def test_the_tmux_server_never_receives_the_shared_login(tmp_path) -> None:  # noqa: ANN001
    """It would hand it to every later pane, also after the login was withdrawn."""
    env_file = tmp_path / remote_os.GITHUB_ENV_FILE
    env_file.parent.mkdir(parents=True)
    env_file.write_text(github_access.env_file_body("gho_CANARY"), encoding="utf-8")
    tmux = tmp_path / "bin" / "tmux"
    tmux.parent.mkdir()
    tmux.write_text('#!/bin/sh\nenv > "$HOME/tmux-env"\n', encoding="utf-8")
    tmux.chmod(0o755)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    script = _launcher(str(tmp_path), f"{tmux.parent}:/usr/bin:/bin")
    script = script.replace("exec sleep 2", 'env > "$HOME/agent-env"')

    subprocess.run(["/bin/sh", "-s"], input=script, text=True, check=True, timeout=30, env=env)
    assert "gho_CANARY" not in (tmp_path / "tmux-env").read_text(encoding="utf-8")
    subprocess.run(
        ["/bin/sh", "-s", "run"], input=script, text=True, check=True, timeout=30, env=env
    )
    assert "GH_TOKEN=gho_CANARY" in (tmp_path / "agent-env").read_text(encoding="utf-8")


def test_a_folder_name_is_no_tmux_format() -> None:
    """tmux runs ``#(...)`` in ``new-session -c``; ``##`` is a plain ``#``."""
    line = next(row for row in _launcher("/srv/#(touch MARKER)").splitlines() if "tmux" in row)
    assert not re.search(r"(?<!#)(?:##)*#\(", line)


@pytest.mark.skipif(not shutil.which("tmux"), reason="needs a real tmux")
def test_opening_a_pane_does_not_run_its_folder_name(tmp_path) -> None:  # noqa: ANN001
    import pty

    folder = tmp_path / "#(touch MARKER)"
    folder.mkdir()
    (tmp_path / "pane.sh").write_text(_launcher(str(folder)), encoding="utf-8")
    env = {
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "TERM": "xterm",
        "TMUX_TMPDIR": tempfile.mkdtemp(dir="/tmp"),  # noqa: S108 - a socket path must be short
    }
    leader, follower = pty.openpty()
    pane = subprocess.Popen(
        ["/bin/sh", "pane.sh"], cwd=tmp_path, env=env, start_new_session=True,
        stdin=follower, stdout=follower, stderr=follower,
    )  # fmt: skip
    try:
        time.sleep(1.5)
        where = subprocess.run(
            ["tmux", "display-message", "-p", "-t", "jv-x", "#{pane_current_path}"],
            env=env, capture_output=True, text=True, check=False,
        )  # fmt: skip
        assert where.stdout.strip() == str(folder), "the pane is open, in that folder"
        assert not list(tmp_path.rglob("MARKER"))
    finally:
        subprocess.run(["tmux", "kill-server"], env=env, capture_output=True, check=False)
        shutil.rmtree(env["TMUX_TMPDIR"], ignore_errors=True)
        pane.wait(timeout=10)
        os.close(leader)
        os.close(follower)


def test_a_plain_terminal_is_the_computers_own_shell() -> None:
    mac = remote_os.RemoteHost(login_shell="/bin/zsh", system="Darwin")
    assert remote_terminal.pane_argv(mac, ("bash", "-l")) == ("/bin/zsh", "-l")
    windows = remote_os.RemoteHost(os="windows", bash="C:/Git/bin/bash.exe")
    assert remote_terminal.pane_argv(windows, ("bash", "-l")) == ("powershell.exe", "-NoLogo")
    assert remote_terminal.pane_argv(mac, ("claude",)) == ("claude",)


async def test_two_workspaces_same_call_sign_stay_apart(
    pool: SshPtyPool, tmux_server: FakeTmuxServer
) -> None:
    """Call-signs restart at T1 per workspace; the pool must not key on them."""
    first, second = Screen(), Screen()
    one = await _spawn(pool, first, identity_id="ws1-t1")
    two = await _spawn(pool, second, identity_id="ws2-t1")
    await first.wait_for("ready")
    await second.wait_for("ready")

    assert one != two
    assert pool.has(one) and pool.has(two)
    assert pool.write(one, "to-first")
    await first.wait_for("echo:to-first")
    assert "to-first" not in second.text


async def test_several_panes_re_attach_once_each_after_a_drop(
    pool: SshPtyPool, tmux_server: FakeTmuxServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A drop must not turn into panes cutting each other's fresh channels."""
    monkeypatch.setattr(remote_terminal, "RECONNECT_DELAYS_S", (0.05, 0.1, 0.1, 0.1))
    screens = [Screen() for _ in range(4)]
    terminals = [
        await _spawn(pool, screen, identity_id=f"pane{index}")
        for index, screen in enumerate(screens)
    ]
    for screen in screens:
        await screen.wait_for("ready")

    tmux_server.drop_connections()
    for _ in range(300):
        if len(tmux_server.tmux.attaches) >= len(screens):
            break
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.4)

    assert sorted(tmux_server.tmux.attaches) == sorted(
        tmux_session_name(f"pane{index}") for index in range(4)
    ), "every pane re-joined exactly once"
    for terminal, screen in zip(terminals, screens, strict=True):
        assert screen.closed == []
        assert pool.write(terminal, "still-here")
        await screen.wait_for("echo:still-here")


async def test_read_only_file_browser_over_real_sftp(pool, tmux_server):
    from dodaios.agentic_ide import remote, remote_inspect

    home = await pool.home()
    folder = home + "/" + remote.REMOTE_ROOT + "/sample"
    root = tmux_server.sftp_root / folder.lstrip("/")
    root.mkdir(parents=True)
    (root / "sub").mkdir()
    (root / ".env").write_text("hidden", encoding="utf-8")
    (root / "sub" / "file.txt").write_text("read this", encoding="utf-8")
    (root / "sub" / "docker.env").write_text("and this", encoding="utf-8")
    found = await remote_inspect.inspect_copy(pool, folder, "list")
    assert found["entries"] == [{"name":"sub", "directory":True}]
    data = await remote_inspect.inspect_copy(pool, folder, "file", "sub/file.txt")
    assert data == {"text":"read this", "truncated":False}
    # A folder is no credential file for its name; what lies in it is judged on its own.
    (root / "sub" / "credentials").mkdir()
    (root / "sub" / "credentials" / "list.ts").write_text("code", encoding="utf-8")
    (root / "sub" / "credentials" / ".envrc").write_text("hidden", encoding="utf-8")
    (root / "sub" / ".ssh").mkdir()
    found = await remote_inspect.inspect_copy(pool, folder, "list", "sub")
    assert [row["name"] for row in found["entries"]] == ["credentials", "file.txt"]
    found = await remote_inspect.inspect_copy(pool, folder, "list", "sub/credentials")
    assert found["entries"] == [{"name": "list.ts", "directory": False}]
    data = await remote_inspect.inspect_copy(pool, folder, "file", "sub/credentials/list.ts")
    assert data["text"] == "code"
    with pytest.raises(ValueError):
        await remote_inspect.inspect_copy(pool, folder, "list", "sub/.ssh")
    for path in [
        "../other", "/absolute", ".git/config", ".env", "sub/../file", "C:/file", "sub/docker.env",
    ]:
        with pytest.raises(ValueError):
            await remote_inspect.inspect_copy(pool, folder, "file", path)


async def test_retire_leaves_tmux_alive_and_rejects_stale_connections(pool, tmux_server):
    from dodaios.computers.service import ComputerError

    screen = Screen()
    tid = await _spawn(pool, screen)
    await pool.confirm_running(tid)
    pool.retire()
    assert tmux_session_name("abc123") in tmux_server.tmux.alive
    assert not pool.has(tid)
    with pytest.raises(ComputerError, match="retired"):
        await pool.connection()


async def test_remote_copy_route_rejects_stale_placement_and_uses_owned_folder(
    pool, tmux_server, computer_service, monkeypatch,
):
    from types import SimpleNamespace

    import httpx
    from fastapi import FastAPI

    from dodaios.agentic_ide import remote, session
    from dodaios.ui.web import agentic_ide_routes

    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    folder = (await pool.home()) + "/" + remote.REMOTE_ROOT + "/sample"
    root = tmux_server.sftp_root / folder.lstrip("/")
    root.mkdir(parents=True)
    (root / "test.txt").write_text("only this copy", encoding="utf-8")
    pane = SimpleNamespace(
        placing="", computer_id=pool.computer_id, remote_folder=folder, offload_snapshot="",
    )
    workspace = SimpleNamespace(find=lambda _name: pane)
    monkeypatch.setattr(session, "get_registry", lambda: SimpleNamespace(get=lambda _: workspace))
    monkeypatch.setattr(remote_terminal, "pool_for", lambda _: pool)
    monkeypatch.setattr("dodaios.computers.service.get_service", lambda: computer_service)
    body = {"computer_id": pool.computer_id, "workspace_id":"ws", "pane":"pane:test",
            "mode":"file", "path":"test.txt"}
    url = "/api/agentic-ide/remote-copy"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),base_url="http://test"
    ) as client:
        assert (await client.post(url, json=body)).json()["text"] == "only this copy"
        assert (await client.post(url, json={**body, "path":"../other"})).status_code == 409
        pane.computer_id = "another"
        assert (await client.post(url, json=body)).status_code == 409
