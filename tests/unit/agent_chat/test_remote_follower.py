"""Detached SSH transport and runner contract tests without a live provider."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import asyncssh
import pytest

from dodaios.agent_chat import remote_cli_detached as remote
from dodaios.agent_chat.runner_cli import plans
from dodaios.agent_chat.runner_cli.base import CLI_BINARIES, CliPlan
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.computers.service import ComputerError


def _process(**options):
    return remote.DetachedRemoteCliProcess(
        computer_id="test",
        turn_dir=remote.detached_turn_dir("t1"),
        pid=987,
        meta={},
        keep_stdin=False,
        **options,
    )


def _stream(data):
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return reader


async def test_drop_mid_frame_retries_at_last_complete_byte_and_replays_once(monkeypatch):
    attempts = []
    ack = []

    async def stream(proc):
        attempts.append((proc._stdout_offset, proc._stderr_offset))
        if len(attempts) == 1:
            raise asyncssh.ConnectionLost("Connection lost")
        if len(attempts) == 2:
            return await proc._read_frames(_stream(b"H 0\nO 5\none\nxE 2\ne\nO 3\ny"))
        return await proc._read_frames(_stream(b"O 3\nyz\nX 0\n"))

    monkeypatch.setattr(remote.DetachedRemoteCliProcess, "_stream_once", stream)
    monkeypatch.setattr(remote, "_RECONNECT_INITIAL_S", 0.001)
    proc = _process(replay_upto=1, on_ack=ack.append)
    assert await asyncio.wait_for(proc.wait(), 2) == 0
    assert attempts == [(0, 0), (0, 0), (5, 2)]
    assert await proc.stdout.readline() == b"one\n" and proc.stdout.replaying
    assert await proc.stdout.readline() == b"xyz\n" and not proc.stdout.replaying
    assert await proc.stdout.readline() == b""
    assert ack == [2]
    assert await proc.stderr.readline() == b"e\n"


async def test_silent_channel_expires_and_oversized_frame_is_never_allocated(monkeypatch):
    async def stream(proc):
        with pytest.raises(TimeoutError):
            await proc._read_frames(asyncio.StreamReader())
        with pytest.raises(ValueError):
            await proc._read_frames(_stream(b"O 999999999\n"))
        return 0

    monkeypatch.setattr(remote.DetachedRemoteCliProcess, "_stream_once", stream)
    monkeypatch.setattr(remote, "_SILENT_STREAM_S", 0.01)
    assert await asyncio.wait_for(_process().wait(), 2) == 0


@pytest.mark.parametrize("kind", ["disabled", "auth", "host_key_changed", "removed"])
async def test_permanent_failure_ends_follower_without_deleting_host_work(monkeypatch, kind):
    async def lost(_proc):
        raise ComputerError("No connection", status=404 if kind == "removed" else 409, kind=kind)

    monkeypatch.setattr(remote.DetachedRemoteCliProcess, "_stream_once", lost)
    proc = _process()
    assert await asyncio.wait_for(proc.wait(), 2) == remote.HOST_LOST_CODE
    proc.release()
    assert proc.host_lost and proc._cleanup_task is None


@pytest.mark.parametrize("folder", [".", "..", "jarvis-agents/.turns/..", "other/turn", "/outside"])
def test_invalid_replay_directory_is_rejected(folder):
    with pytest.raises(ValueError):
        remote.attach_detached({"computer_id": "test", "turn_dir": folder})


def test_each_cli_planner_and_acp_bind_to_host_paths():
    plan = CliPlan(
        argv=["C:/Tools/tool.exe"], env={}, stdin_text=None, shape="text", vendor_session=None
    )
    from dodaios.agent_runtimes import RUNNER_RUNTIMES

    for runner in plans.CLI_RUNNERS.union(RUNNER_RUNTIMES):
        binary = plans.remote_binary(runner, plan)
        assert binary == (CLI_BINARIES[runner][0] or "tool")
    acp = AcpTurn(turn_id="turn", cwd="C:/local", prompt_text="question")
    acp.place_remote("/host/project")
    assert acp.cwd == "/host/project" and not acp.mcp_servers
    acp.open_session = "active"
    with pytest.raises(ValueError):
        acp.place_remote("/else")


async def test_start_requires_pid_confirmation(monkeypatch):
    from contextlib import asynccontextmanager

    from dodaios.computers import remote_os, service
    from dodaios.computers.ssh import CommandResult

    @asynccontextmanager
    async def session(_computer):
        yield object()

    async def host(*_args):
        return remote_os.RemoteHost()

    async def probe(*_args, **_kwargs):
        return "/work"

    async def upload(*_args, **_kwargs):
        return None

    async def run(*_args, **_kwargs):
        return CommandResult(0, "0\n", "", 0, False)

    monkeypatch.setattr(
        service,
        "get_service",
        lambda: SimpleNamespace(
            get=lambda _: SimpleNamespace(name="host", host="host", username="user"),
            session=session,
        ),
    )
    monkeypatch.setattr(remote_os, "remote_host", host)
    monkeypatch.setattr(remote_os, "upload_text", upload)
    monkeypatch.setattr(remote_os, "run_script", run)
    monkeypatch.setattr(remote, "probe_remote_cli", probe)
    with pytest.raises(remote.RemoteCliUnavailable, match="did not confirm"):
        await remote.spawn_detached(
            "test",
            turn_id="t",
            agent_id="a",
            runner="test",
            binary="tool",
            argv=["tool"],
            local_cwd="/work",
            env={},
            stdin_text=None,
            keep_stdin=False,
            meta={},
        )


async def test_detaching_never_pulls_a_live_checkout():
    from dodaios.agent_chat.remote_thread_sync import DetachedCopy, return_work

    for detached, lost in [(True, False), (False, True)]:
        worker = SimpleNamespace(detached=detached, host_lost=lost)
        # No usable handle, folder or copy is needed while the worker still owns them.
        await return_work(None, "host", None, DetachedCopy(None, worker))


def test_a_local_api_cannot_run_a_placed_thread(monkeypatch):
    from dodaios.agent_chat import service

    monkeypatch.setattr(service, "resolve_runner", lambda *_args, **_kwargs: "api")
    session = SimpleNamespace(provider="fixture", surface="agent", computer_id="ssh")
    assert service.session_runner(session) == "unknown"
    session.computer_id = ""
    assert service.session_runner(session) == "api"
