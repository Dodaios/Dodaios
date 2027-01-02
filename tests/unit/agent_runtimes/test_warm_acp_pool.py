"""Unit tests for bounded warm ACP process pool reuse (including OpenCode)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from dodaios.agent_chat.runner_cli import opencode as opencode_mod
from dodaios.agent_runtimes.acp import WarmAcpKey, _WarmAcpPool


class _FakeStdin:
    def __init__(self, proc: _FakeProc) -> None:
        self._proc = proc
        self._closing = False
        self.written: list[bytes] = []

    def write(self, data: bytes) -> None:
        if self._closing:
            raise BrokenPipeError("stdin closed")
        self.written.append(data)
        obj = json.loads(data.decode("utf-8"))
        if obj.get("method") == "initialize":
            reply = {
                "jsonrpc": "2.0",
                "id": obj["id"],
                "result": {
                    "protocolVersion": 1,
                    "agentInfo": {"name": "opencode", "version": "1.20.0"},
                    "agentCapabilities": {"loadSession": True},
                },
            }
            self._proc.stdout.feed((json.dumps(reply) + "\n").encode("utf-8"))

    async def drain(self) -> None:
        return None

    def is_closing(self) -> bool:
        return self._closing

    def close(self) -> None:
        self._closing = True
        self._proc.mark_exited(0)


class _FakeStdout:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()

    def feed(self, line: bytes) -> None:
        self._queue.put_nowait(line)

    async def readline(self) -> bytes:
        return await self._queue.get()


class _FakeProc:
    def __init__(self, pid: int, argv: list[str], cwd: str) -> None:
        self.pid = pid
        self.argv = list(argv)
        self.cwd = cwd
        self.returncode: int | None = None
        self.killed = False
        self.stdout = _FakeStdout()
        self.stderr = _FakeStdout()
        self.stdin = _FakeStdin(self)
        self._done = asyncio.Event()

    def mark_exited(self, code: int) -> None:
        if self.returncode is None:
            self.returncode = code
            self._done.set()
            self.stdout.feed(b"")

    def kill(self) -> None:
        self.killed = True
        self.mark_exited(-9)

    async def wait(self) -> int:
        await self._done.wait()
        return int(self.returncode or 0)


class _Clock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@pytest.mark.asyncio
async def test_warm_acp_pool_reuses_healthy_process_and_respawns_on_exit(tmp_path: Path) -> None:
    spawned: list[_FakeProc] = []
    clock = _Clock()

    async def fake_spawn(argv: list[str], cwd: str, _env: dict[str, str]) -> _FakeProc:
        proc = _FakeProc(1000 + len(spawned), argv, cwd)
        spawned.append(proc)
        return proc

    pool = _WarmAcpPool(max_entries=4, idle_ttl_s=60.0, clock=clock, spawn_fn=fake_spawn)
    key = WarmAcpKey.make("opencode", tmp_path, account_id="acct-1")

    # Turn 1: cold spawn + initialize handshake.
    first = await pool.acquire(key, argv=["opencode", "acp"], env={})
    assert len(spawned) == 1
    assert first.reuses == 0
    assert first.initialized["agentInfo"]["name"] == "opencode"
    await pool.release(first, session_id="sess-42", healthy=True)

    # Turn 2: reuses the warm process without spawning again.
    clock.now += 10.0
    second = await pool.acquire(key, argv=["opencode", "acp"], env={})
    assert second is first
    assert len(spawned) == 1
    assert second.reuses == 1
    assert second.acp_session == "sess-42"
    await pool.release(second, session_id="sess-42", healthy=True)

    # If the process crashes while idle, Turn 3 detects it and cleanly respawns.
    spawned[0].mark_exited(1)
    assert not pool.is_healthy(second)
    third = await pool.acquire(key, argv=["opencode", "acp"], env={})
    assert len(spawned) == 2
    assert third.proc is spawned[1]
    assert third.reuses == 0

    await pool.shutdown()
    assert pool.stats()["total"] == 0
    assert spawned[1].returncode == 0


@pytest.mark.asyncio
async def test_warm_acp_pool_evicts_on_idle_ttl_and_lru_capacity(tmp_path: Path) -> None:
    spawned: list[_FakeProc] = []
    clock = _Clock()

    async def fake_spawn(argv: list[str], cwd: str, _env: dict[str, str]) -> _FakeProc:
        proc = _FakeProc(2000 + len(spawned), argv, cwd)
        spawned.append(proc)
        return proc

    pool = _WarmAcpPool(max_entries=2, idle_ttl_s=30.0, clock=clock, spawn_fn=fake_spawn)
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_c = tmp_path / "c"
    for d in (dir_a, dir_b, dir_c):
        d.mkdir()

    e1 = await pool.acquire(WarmAcpKey.make("opencode", dir_a), argv=["opencode", "acp"], env={})
    await pool.release(e1)
    clock.now += 5.0
    e2 = await pool.acquire(WarmAcpKey.make("opencode", dir_b), argv=["opencode", "acp"], env={})
    await pool.release(e2)
    assert pool.stats()["total"] == 2

    # Acquiring a 3rd key evicts the LRU entry (dir_a).
    clock.now += 5.0
    e3 = await pool.acquire(WarmAcpKey.make("opencode", dir_c), argv=["opencode", "acp"], env={})
    await pool.release(e3)
    assert pool.stats()["total"] == 2
    assert spawned[0].returncode == 0  # LRU process retired cleanly

    # Advancing beyond idle_ttl_s evicts all remaining idle entries.
    clock.now += 40.0
    evicted = await pool.evict_idle()
    assert evicted == 2
    assert pool.stats()["total"] == 0


@pytest.mark.asyncio
async def test_opencode_warm_acp_respawns_when_cwd_or_account_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned: list[_FakeProc] = []

    async def fake_spawn(argv: list[str], cwd: str, _env: dict[str, str]) -> _FakeProc:
        proc = _FakeProc(3000 + len(spawned), argv, cwd)
        spawned.append(proc)
        return proc

    from dodaios.agent_chat import runner_cli as rc

    monkeypatch.setattr(rc, "opencode_argv_prefix", lambda: ["opencode"])
    pool = _WarmAcpPool(max_entries=4, idle_ttl_s=120.0, spawn_fn=fake_spawn)

    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    repo_a.mkdir()
    repo_b.mkdir()

    # Consecutive turns in same cwd & account reuse one process.
    first = await opencode_mod.acquire_warm_opencode_acp(
        repo_a, account_id="work", model="anthropic/claude-sonnet-5-5", env={}, pool=pool
    )
    await opencode_mod.release_warm_opencode_acp(first, session_id="oc-1", pool=pool)

    second = await opencode_mod.acquire_warm_opencode_acp(
        repo_a, account_id="work", model="anthropic/claude-sonnet-5-5", env={}, pool=pool
    )
    assert second is first
    assert len(spawned) == 1
    assert second.proc.argv == ["opencode", "acp"]
    await opencode_mod.release_warm_opencode_acp(second, session_id="oc-1", pool=pool)

    # Changing account_id spawns a new warm process.
    other_acct = await opencode_mod.acquire_warm_opencode_acp(
        repo_a, account_id="personal", model="anthropic/claude-sonnet-5-5", env={}, pool=pool
    )
    assert other_acct is not first
    assert len(spawned) == 2
    await opencode_mod.release_warm_opencode_acp(other_acct, pool=pool)

    # Changing cwd spawns another warm process.
    other_cwd = await opencode_mod.acquire_warm_opencode_acp(
        repo_b, account_id="work", model="anthropic/claude-sonnet-5-5", env={}, pool=pool
    )
    assert other_cwd is not first
    assert len(spawned) == 3

    await pool.shutdown()
