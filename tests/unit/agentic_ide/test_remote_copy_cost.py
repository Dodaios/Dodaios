"""What a copy to a connected computer costs: round trips, git processes, waiting.

``test_remote_sync`` checks what arrives; these check the work it takes. A
first copy of a 320 MB history took 30 s on a LAN, 20 of them on the server,
which fetched the history from a bundle: it hashed every object again and
then walked all of them. Now this computer sends the pack with its index and
the server only moves the two files in. Repeat copies (one per turn of a
thread) asked the server three things in a row and started one local git
process per ref the server listed, a number that grew with every copy.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest

from dodaios.agentic_ide import remote
from dodaios.computers import remote_os
from tests.unit.agentic_ide.test_remote_sync import SHELL, LocalPool, _git

pytestmark = pytest.mark.skipif(
    SHELL is None or shutil.which("git") is None, reason="needs git and a POSIX shell"
)


class TracedPool(LocalPool):
    """The 'server' of ``LocalPool``, noting each command and every git process it ran."""

    def __init__(self, home: Path, trace: Path) -> None:
        super().__init__(home)
        self.trace = trace
        self.commands: list[str] = []

    async def run(self, command: str, *, timeout_s: float = 60.0) -> tuple[int, str, str]:
        self.commands.append(command)
        result = await asyncio.to_thread(
            subprocess.run,
            [str(SHELL), "-c", command],
            capture_output=True,
            timeout=timeout_s,
            check=False,
            cwd=str(self._home),
            env={**os.environ, "GIT_TRACE2_EVENT": str(self.trace)},
        )
        return (
            result.returncode,
            result.stdout.decode("utf-8", "replace"),
            result.stderr.decode("utf-8", "replace"),
        )

    def git_commands(self) -> list[str]:
        """The git subcommands the server ran, in order, child processes included."""
        if not self.trace.is_file():
            return []
        names = []
        for line in self.trace.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("event") == "cmd_name":
                names.append(str(event.get("name")))
        return names


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The server paths uploaded to, in order; the transfer itself is a file copy."""
    paths: list[str] = []

    async def upload(_pool: object, local: Path, remote_path: str) -> None:
        paths.append(remote_path)
        target = Path(remote_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, target)

    monkeypatch.setattr(remote, "_upload", upload)
    return paths


@pytest.fixture
def project(tmp_path: Path) -> Path:
    repo = tmp_path / "Big App"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for number in range(3):
        (repo / f"module{number}.py").write_text(f"VALUE = {number}\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"commit {number}")
    return repo


@pytest.fixture
def pool(tmp_path: Path) -> TracedPool:
    home = tmp_path / "server-home"
    home.mkdir()
    return TracedPool(home, tmp_path / "server-git.trace")


def _local_git_processes(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Every git process this computer starts from now on (argv)."""
    started: list[list[str]] = []
    real = subprocess.run

    def counting(args: Any, *rest: Any, **kwargs: Any) -> Any:
        if isinstance(args, list) and args and args[0] == "git":
            started.append([str(arg) for arg in args])
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(remote.subprocess, "run", counting)
    return started


async def test_a_first_copy_sends_pack_and_index_and_the_server_indexes_nothing(
    project: Path, pool: TracedPool, sent: list[str]
) -> None:
    (project / "module0.py").write_text("VALUE = 'edited'\n", encoding="utf-8")
    (project / "notes.md").write_text("new here\n", encoding="utf-8")

    placement = await remote.push_code(pool, project)

    assert [Path(path).suffix for path in sent] == [".pack", ".idx"]
    assert Path(sent[0]).parent == Path(sent[1]).parent
    ran = pool.git_commands()
    for slow in ("fetch", "index-pack", "unpack-objects", "rev-list", "checkout"):
        assert slow not in ran, f"the server ran git {slow}: {ran}"
    assert len(pool.commands) == 2, "one question, then the setup"
    there = Path(placement.remote_folder)
    assert not Path(sent[0]).parent.exists(), "the pack folder was moved in, not left behind"
    assert (there / "module0.py").read_text(encoding="utf-8") == "VALUE = 'edited'\n"
    assert (there / "notes.md").is_file()
    assert _git(there, "rev-parse", "HEAD") == _git(project, "rev-parse", "HEAD")
    assert _git(there, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert "module0.py" in _git(there, "status", "--porcelain"), "edits arrive uncommitted"
    assert int(_git(there, "rev-list", "--count", "HEAD")) == 3, "the whole history arrived"
    _git(there, "fsck", "--no-progress", "--connectivity-only")


async def test_a_repeat_copy_costs_the_same_however_many_copies_came_before(
    project: Path, pool: TracedPool, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every copy leaves a ref on the server; each one used to cost a git process here."""
    await remote.push_code(pool, project)
    started = _local_git_processes(monkeypatch)
    counts = []
    runs = []
    for turn in range(8):
        (project / "module1.py").write_text(f"VALUE = {turn}\n", encoding="utf-8")
        started.clear()
        before = len(pool.commands)
        await remote.push_code(pool, project)
        counts.append(len(started))
        runs.append(len(pool.commands) - before)

    assert counts[-1] == counts[0], f"local git processes per copy grew: {counts}"
    assert runs == [2] * len(runs), "one question to the server, then the setup"
    assert sent[-1].endswith(".bundle"), "after the first copy only what is new travels"
    kinds = [kind for argv in started for kind in ("cat-file", "rev-parse") if kind in argv]
    assert kinds.count("cat-file") == 1, kinds
    assert kinds.count("rev-parse") <= 3, kinds


async def test_a_turn_with_nothing_changed_sends_nothing(
    project: Path, pool: TracedPool, sent: list[str]
) -> None:
    """Each turn of a thread copies the folder; an unchanged one is the same commit."""
    (project / "notes.md").write_text("not committed\n", encoding="utf-8")
    first = await remote.push_code(pool, project)
    uploads = len(sent)

    again = await remote.push_code(pool, project)

    assert again.offload_snapshot == first.offload_snapshot
    assert len(sent) == uploads, f"an unchanged folder was sent again: {sent[uploads:]}"


async def test_a_turn_sends_only_the_files_that_changed_not_every_untracked_file(
    project: Path, pool: TracedPool, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier snapshot is no ancestor of the next one; its files still count as there."""
    sizes: list[int] = []
    copy = remote._upload

    async def measured(pool_: object, local: Path, remote_path: str) -> None:
        sizes.append((await asyncio.to_thread(local.stat)).st_size)
        await copy(pool_, local, remote_path)

    monkeypatch.setattr(remote, "_upload", measured)
    (project / "research.bin").write_bytes(os.urandom(2_000_000))
    await remote.push_code(pool, project)
    (project / "module1.py").write_text("VALUE = 'next turn'\n", encoding="utf-8")

    placement = await remote.push_code(pool, project)

    assert sent[-1].endswith(".bundle")
    assert sizes[-1] < 50_000, f"the untracked file went again ({sizes[-1]} bytes)"
    there = Path(placement.remote_folder)
    assert (there / "module1.py").read_text(encoding="utf-8") == "VALUE = 'next turn'\n"
    assert (there / "research.bin").stat().st_size == 2_000_000


async def test_the_snapshot_is_taken_while_the_server_answers(
    project: Path, pool: TracedPool, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither needs the other: one waiting for the other only adds up their times."""
    loop = asyncio.get_running_loop()
    probing = asyncio.Event()
    snapshotting = threading.Event()
    probe_seen = threading.Event()
    real_snapshot = remote._snapshot
    real_run = pool.run

    def snapshot(top: Path) -> Any:
        loop.call_soon_threadsafe(probing.set)  # wakes the server's side below
        snapshotting.set()
        assert probe_seen.wait(timeout=10), "the snapshot waited for the server's answer"
        return real_snapshot(top)

    async def run(command: str, *, timeout_s: float = 60.0) -> tuple[int, str, str]:
        if "probed" in command:
            probe_seen.set()
            await asyncio.wait_for(probing.wait(), timeout=10)
        return await real_run(command, timeout_s=timeout_s)

    monkeypatch.setattr(remote, "_snapshot", snapshot)
    monkeypatch.setattr(pool, "run", run)

    placement = await remote.push_code(pool, project)

    assert snapshotting.is_set() and probe_seen.is_set()
    assert (Path(placement.remote_folder) / "module2.py").is_file()


async def test_a_detached_head_arrives_detached_with_the_edits_uncommitted(
    project: Path, pool: TracedPool, sent: list[str]
) -> None:
    _git(project, "checkout", "-q", "--detach", "HEAD~1")
    (project / "module0.py").write_text("VALUE = 'detached edit'\n", encoding="utf-8")

    placement = await remote.push_code(pool, project)

    there = Path(placement.remote_folder)
    assert _git(there, "rev-parse", "HEAD") == _git(project, "rev-parse", "HEAD")
    assert _git(there, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD", "detached"
    assert not (there / "module2.py").exists(), "the files of HEAD~1, not of main"
    assert (there / "module0.py").read_text(encoding="utf-8") == "VALUE = 'detached edit'\n"
    assert "module0.py" in _git(there, "status", "--porcelain")


async def test_switching_branches_here_moves_the_server_to_the_same_branch(
    project: Path, pool: TracedPool, sent: list[str]
) -> None:
    first = await remote.push_code(pool, project)
    there = Path(first.remote_folder)
    _git(project, "checkout", "-q", "-b", "feature", "HEAD~2")
    (project / "feature.py").write_text("x = 1\n", encoding="utf-8")
    _git(project, "add", "feature.py")
    _git(project, "commit", "-q", "-m", "feature work")
    (project / "feature.py").write_text("x = 2\n", encoding="utf-8")

    await remote.push_code(pool, project)

    assert _git(there, "rev-parse", "--abbrev-ref", "HEAD") == "feature"
    assert _git(there, "rev-parse", "HEAD") == _git(project, "rev-parse", "HEAD")
    assert _git(there, "rev-parse", "main") == _git(project, "rev-parse", "main")
    assert not (there / "module1.py").exists(), "files of the other branch are gone"
    assert (there / "feature.py").read_text(encoding="utf-8") == "x = 2\n"
    assert _git(there, "status", "--porcelain") == "M feature.py"


async def test_a_branch_another_worktree_has_out_on_the_server_is_not_moved(
    project: Path, pool: TracedPool, sent: list[str], tmp_path: Path
) -> None:
    """The checkout this replaced refused it; moving it would break that worktree."""
    first = await remote.push_code(pool, project)
    there = Path(first.remote_folder)
    _git(there, "checkout", "-q", "-b", "side")
    other = tmp_path / "server-worktree"
    _git(there, "worktree", "add", "-q", str(other), "main")
    held = _git(other, "rev-parse", "HEAD")
    _git(project, "commit", "-q", "--allow-empty", "-m", "moved on here")
    (project / "module2.py").write_text("VALUE = 'not for the server yet'\n", encoding="utf-8")

    with pytest.raises(remote.MoveError):
        await remote.push_code(pool, project)

    assert _git(other, "rev-parse", "HEAD") == held, "that worktree's branch stayed put"
    assert (there / "module2.py").read_text(encoding="utf-8") == "VALUE = 2\n"


async def test_a_shallow_clone_arrives_as_a_shallow_clone(
    project: Path, pool: TracedPool, sent: list[str], tmp_path: Path
) -> None:
    """A bundle of it did not apply on the server at all: its oldest parents are missing."""
    clone = tmp_path / "shallow clone"
    _git(tmp_path, "clone", "-q", "--depth", "2", project.as_uri(), str(clone))
    (clone / "module2.py").write_text("VALUE = 'edited'\n", encoding="utf-8")

    placement = await remote.push_code(pool, clone)

    there = Path(placement.remote_folder)
    assert _git(there, "rev-parse", "--is-shallow-repository") == "true"
    assert _git(there, "rev-list", "--count", "HEAD") == "2"
    _git(there, "fsck", "--no-progress", "--connectivity-only")
    assert (there / "module2.py").read_text(encoding="utf-8") == "VALUE = 'edited'\n"


async def test_a_size_cap_on_packs_here_still_sends_the_whole_history(
    project: Path, pool: TracedPool, sent: list[str]
) -> None:
    for number in range(3):
        (project / f"blob{number}.bin").write_bytes(os.urandom(700 * 1024))
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "three incompressible files")
    _git(project, "config", "pack.packSizeLimit", "1m")

    placement = await remote.push_code(pool, project)

    assert sum(path.endswith(".pack") for path in sent) > 1, "git wrote several packs"
    there = Path(placement.remote_folder)
    _git(there, "fsck", "--no-progress", "--connectivity-only")
    assert (there / "blob2.bin").read_bytes() == (project / "blob2.bin").read_bytes()


class _Sftp:
    """An SFTP client that notes each request; ``missing`` folders refuse a put."""

    def __init__(self, missing: set[str]) -> None:
        self.missing = missing
        self.requests: list[str] = []

    async def __aenter__(self) -> _Sftp:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def put(self, _local: str, remote_path: str) -> None:
        import asyncssh

        self.requests.append("put")
        if remote_path.rsplit("/", 1)[0] in self.missing:
            raise asyncssh.SFTPNoSuchFile("No such file")

    async def mkdir(self, path: str) -> None:
        self.requests.append("mkdir")
        self.missing.discard(path)

    async def makedirs(self, path: str, exist_ok: bool = False) -> None:
        self.requests.append("makedirs")
        self.missing.discard(path)


class _SftpPool:
    def __init__(self, sftp: _Sftp) -> None:
        conn = type("Conn", (), {"start_sftp_client": lambda _self: sftp})()
        self.session = type("Session", (), {"conn": conn})()

    async def connection(self) -> Any:
        return self.session

    async def sftp_path(self, path: str) -> str:
        return remote_os.RemoteHost().sftp_path(path)


async def test_an_upload_into_a_folder_that_exists_asks_nothing_about_its_path(
    tmp_path: Path,
) -> None:
    """Making sure of the folder first asked about each part of its path: eight requests."""
    local = tmp_path / "offload.bundle"
    local.write_bytes(b"bundle")
    there = _Sftp(missing=set())

    await remote._upload(_SftpPool(there), local, "/home/u/.jarvis-sync/abc.bundle")

    assert there.requests == ["put"]

    fresh = _Sftp(missing={"/home/u/.jarvis-sync/abc"})
    await remote._upload(_SftpPool(fresh), local, "/home/u/.jarvis-sync/abc/pack-1.pack")

    assert fresh.requests == ["put", "mkdir", "put"]
