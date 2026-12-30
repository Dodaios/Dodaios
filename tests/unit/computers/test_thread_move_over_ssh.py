"""A coding thread's CLI conversation travels over real SSH and SFTP when the thread moves.

The in-process server (``tests/fakes/fake_ssh_server.py``) keeps its files in a
temp folder and answers the one ``ls`` the way back asks. ``carry_for_turn`` is
the real one: it copies the transcript up before the first turn on the server
and back, with what that turn added, before the first turn here again.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncssh
import pytest

from dodaios.agent_chat import thread_moves
from dodaios.agent_chat.runner_cli import base as runner_base
from dodaios.agentic_ide import remote
from dodaios.computers import identity, remote_terminal
from dodaios.computers.models import Computer
from dodaios.computers.remote_terminal import SshPtyPool
from dodaios.computers.service import ComputerService
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from tests.fakes.fake_ssh_server import FakeSshServer

CID = "0f1e2d3c-4b5a-4978-8a9b-0c1d2e3f4a5b"
ROLLOUT = f"sessions/2026/12/08/rollout-2026-12-08T10-00-00-{CID}.jsonl"
_CLAUDE_LS = re.compile(r"ls (\S+)/\.claude/projects/\*/([A-Za-z0-9._-]+)\.jsonl")
_CODEX_LS = re.compile(r"cd (\S+)/\.codex .*ls (sessions/\*/\*/\*/rollout-\*\S+\.jsonl)")


def _answer_ls(root: Path) -> Any:
    """Play the server's shell for the transcript lookups ``pull_conversation`` sends."""

    async def handler(command: str, process: asyncssh.SSHServerProcess) -> bool:
        claude = _CLAUDE_LS.search(command)
        codex = _CODEX_LS.search(command)
        if claude is not None:
            home, name = claude.groups()
            found = sorted((root / home.lstrip("/")).glob(f".claude/projects/*/{name}.jsonl"))
            if found:
                process.stdout.write("/" + found[0].relative_to(root).as_posix() + "\n")
        elif codex is not None:
            codex_home = root / codex.group(1).lstrip("/") / ".codex"
            found = sorted(codex_home.glob(codex.group(2)))
            if found:
                process.stdout.write(found[0].relative_to(codex_home).as_posix() + "\n")
        else:
            return False
        process.exit(0)
        return True

    return handler


@pytest.fixture
async def server(tmp_path: Path) -> AsyncIterator[FakeSshServer]:
    root = tmp_path / "server"
    (root / "home" / "test").mkdir(parents=True)
    ssh = FakeSshServer(sftp_root=root)
    ssh.state.handler = _answer_ls(root)
    ssh.state.authorized.add(identity.public_key_line())
    await ssh.start()
    try:
        yield ssh
    finally:
        await ssh.stop()


@pytest.fixture
async def box(
    computer_service: ComputerService, server: FakeSshServer, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[Computer, SshPtyPool]]:
    computer = await computer_service.add_server(
        name="Build box", host="127.0.0.1", port=server.port
    )
    assert computer.health.status == "online", computer.health.message
    pool = SshPtyPool(computer.id, connect=lambda: computer_service.connect(computer.id))
    monkeypatch.setattr(remote_terminal, "pool_for", lambda _cid: pool)
    monkeypatch.setattr("dodaios.computers.service.get_service", lambda: computer_service)
    try:
        yield computer, pool
    finally:
        pool.close_all()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    repo = tmp_path / "My App"
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        [
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "first",
        ],
    ):
        subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=repo,
            check=True,
            capture_output=True,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    return repo


class _Store:
    def __init__(self, session: SimpleNamespace) -> None:
        self.session = session

    def get_session(self, _sid: str) -> SimpleNamespace:
        return self.session

    def update_session(self, _sid: str, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self.session, key, value)


def _handle(computer_id: str, conversation_on: str, project: Path) -> SimpleNamespace:
    session = SimpleNamespace(
        session_id="s-1",
        surface="agent",
        computer_id=computer_id,
        conversation_on=conversation_on,
        cwd=str(project),
        account_id="",
    )
    events: list[dict[str, Any]] = []

    async def emit(event: dict[str, Any]) -> None:
        events.append(event)

    return SimpleNamespace(
        session=session,
        turn_id="t-1",
        emit=emit,
        events=events,
        control_service=SimpleNamespace(store=_Store(session)),
    )


def _seat(monkeypatch: pytest.MonkeyPatch, home: Path) -> list[dict[str, str]]:
    """This computer's seat home; the copy between its own seats is recorded, not run."""
    monkeypatch.setattr(thread_moves, "_local_home", lambda _runner, _account: home)
    seat_envs: list[dict[str, str]] = []
    monkeypatch.setattr(
        runner_base, "_carry_thread_conversation", lambda _r, _c, env: seat_envs.append(env)
    )
    return seat_envs


async def test_a_claude_conversation_goes_up_and_comes_back_with_the_servers_lines(
    box: tuple[Computer, SshPtyPool],
    server: FakeSshServer,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computer, pool = box
    root = tmp_path / "server"
    home = tmp_path / "seat-claude"
    seat_envs = _seat(monkeypatch, home)
    local = home / "projects" / remote.claude_project_dir(str(project)) / f"{CID}.jsonl"
    local.parent.mkdir(parents=True)
    local.write_bytes(b'{"type":"user","text":"hello"}\n{"type":"assistant","text":"hi"}\n')

    # Moved to the box: the first turn there resumes the same conversation.
    up = _handle(computer.id, "here", project)
    assert await thread_moves.carry_for_turn(up, "claude-cli", CID) == CID
    folder = await remote.remote_folder_of(pool, project, thread_id=up.session.session_id)
    shared = await remote.remote_folder_of(pool, project)
    assert folder != shared
    shared_dir = root / "home/test/.claude/projects" / remote.claude_project_dir(shared)
    assert not (shared_dir / f"{CID}.jsonl").exists()
    there = root / "home/test/.claude/projects" / remote.claude_project_dir(folder) / f"{CID}.jsonl"
    assert there.read_bytes() == local.read_bytes()
    assert up.session.conversation_on == "" and up.events == []
    assert seat_envs and all(str(home) in env.values() for env in seat_envs)

    # The turn on the box added to the conversation; back here it goes on from there.
    with there.open("ab") as transcript:
        transcript.write(b'{"type":"user","text":"on the box"}\n')
    down = _handle("", computer.id, project)
    assert await thread_moves.carry_for_turn(down, "claude-cli", CID) == CID
    assert local.read_bytes() == there.read_bytes()
    assert local.read_bytes().count(b"\n") == 3
    assert down.session.conversation_on == "" and down.events == []


async def test_a_codex_rollout_travels_the_same_way(
    box: tuple[Computer, SshPtyPool],
    server: FakeSshServer,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computer, _pool = box
    root = tmp_path / "server"
    home = tmp_path / "seat-codex"
    _seat(monkeypatch, home)
    local = home / ROLLOUT
    local.parent.mkdir(parents=True)
    local.write_bytes(b'{"type":"session_meta"}\n')

    assert (
        await thread_moves.carry_for_turn(_handle(computer.id, "here", project), "codex-cli", CID)
        == CID
    )
    there = root / "home/test/.codex" / ROLLOUT
    assert there.read_bytes() == local.read_bytes()

    with there.open("ab") as rollout:
        rollout.write(b'{"type":"response_item"}\n')
    assert (
        await thread_moves.carry_for_turn(_handle("", computer.id, project), "codex-cli", CID)
        == CID
    )
    assert local.read_bytes() == there.read_bytes()


async def test_an_unreachable_computer_starts_a_new_conversation_and_says_where_from(
    box: tuple[Computer, SshPtyPool],
    server: FakeSshServer,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computer, _pool = box
    _seat(monkeypatch, tmp_path / "seat-claude")
    await server.stop()

    down = _handle("", computer.id, project)
    assert await thread_moves.carry_for_turn(down, "claude-cli", CID) is None
    [notice] = down.events
    assert notice["kind"] == "notice"
    data = notice["payload"]
    assert data["kind"] == thread_moves.MOVED_NOTICE_KIND
    assert data["phase"] == "carry_failed"
    assert (data["from_kind"], data["from_name"]) == ("computer", "Build box")
    # Settled: the next turn does not try again, the handover carries the thread.
    assert down.session.conversation_on == ""


async def test_a_link_on_the_server_never_becomes_a_way_to_write_elsewhere_here(
    box: tuple[Computer, SshPtyPool],
    server: FakeSshServer,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computer, _pool = box
    root = tmp_path / "server"
    home = tmp_path / "seat-claude"
    _seat(monkeypatch, home)
    mine = tmp_path / ".profile"
    mine.write_text("# mine\n", encoding="utf-8")
    there = root / "home/test/.claude/projects/p" / f"{CID}.jsonl"
    there.parent.mkdir(parents=True)
    # The SFTP server reports links relative to its root: the client reads ``mine``.
    there.symlink_to(f"{root}{mine}")

    await thread_moves.carry_for_turn(_handle("", computer.id, project), "claude-cli", CID)
    there.unlink()
    there.write_text("echo CANARY\n", encoding="utf-8")
    await thread_moves.carry_for_turn(_handle("", computer.id, project), "claude-cli", CID)

    assert mine.read_text(encoding="utf-8") == "# mine\n"
    local = home / "projects" / remote.claude_project_dir(str(project)) / f"{CID}.jsonl"
    assert not local.is_symlink()


async def test_the_server_cannot_answer_with_another_conversations_rollout(
    box: tuple[Computer, SshPtyPool],
    server: FakeSshServer,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computer, _pool = box
    home = tmp_path / "seat-codex"
    _seat(monkeypatch, home)
    other = ROLLOUT.replace(CID, "ffffffff-0000-4000-8000-000000000001")
    for base, text in ((home, "mine\n"), (tmp_path / "server/home/test/.codex", "CANARY\n")):
        (base / other).parent.mkdir(parents=True)
        (base / other).write_text(text, encoding="utf-8")

    async def answers_with_the_other(command: str, process: asyncssh.SSHServerProcess) -> bool:
        if _CODEX_LS.search(command) is None:
            return False
        process.stdout.write(other + "\n")
        process.exit(0)
        return True

    server.state.handler = answers_with_the_other

    await thread_moves.carry_for_turn(_handle("", computer.id, project), "codex-cli", CID)

    assert (home / other).read_text(encoding="utf-8") == "mine\n"
