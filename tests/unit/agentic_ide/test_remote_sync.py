"""Moving a folder to a "server" and back, with real git and a real shell.

The server here is this machine: a pool double runs the remote commands in a
local POSIX shell inside a temp "home", and file transfer is a copy. That keeps
the part that can actually go wrong — the snapshot commit, the bundle, the
checkout on the other side, the way back — fully real, on every OS that has
git and a POSIX shell (Git Bash on Windows).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from dodaios.agentic_ide import remote, remote_inspect
from dodaios.computers import remote_os
from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    CanaryRepository,
    canary_repository,
    person_home,
)


def _posix_shell() -> str | None:
    if sys.platform == "win32":
        git = shutil.which("git")
        if git is None:
            return None
        roots = Path(git).resolve().parents
        for candidate in (
            *(root / "bin" / "bash.exe" for root in list(roots)[:3]),
            *(root / "usr" / "bin" / "bash.exe" for root in list(roots)[:3]),
        ):
            if candidate.is_file():
                return str(candidate)
        return None
    return shutil.which("bash") or shutil.which("sh")


SHELL = _posix_shell()
pytestmark = pytest.mark.skipif(
    SHELL is None or shutil.which("git") is None, reason="needs git and a POSIX shell"
)


class LocalPool:
    """Stands in for ``SshPtyPool``: the 'server' is a folder on this machine."""

    def __init__(self, home: Path) -> None:
        self._home = home

    async def home(self) -> str:
        return self._home.as_posix()

    async def host(self) -> remote_os.RemoteHost:
        return remote_os.RemoteHost()

    async def run(self, command: str, *, timeout_s: float = 60.0) -> tuple[int, str, str]:
        result = await asyncio.to_thread(
            subprocess.run,
            [str(SHELL), "-c", command],
            capture_output=True,
            timeout=timeout_s,
            check=False,
            cwd=str(self._home),
        )
        return (
            result.returncode,
            result.stdout.decode("utf-8", "replace"),
            result.stderr.decode("utf-8", "replace"),
        )


@pytest.fixture
def copies(monkeypatch: pytest.MonkeyPatch) -> None:
    async def upload(_pool: object, local: Path, remote_path: str) -> None:
        target = Path(remote_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, target)

    async def download(_pool: object, remote_path: str, local: Path) -> None:
        shutil.copyfile(Path(remote_path), local)

    monkeypatch.setattr(remote, "_upload", upload)
    monkeypatch.setattr(remote, "_download", download)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**__import__("os").environ, **remote._IDENTITY_ENV},
    ).stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    repo = tmp_path / "My App"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text("print('v1')\n", encoding="utf-8")
    (repo / ".gitignore").write_text("secret.env\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "first")
    return repo


async def test_offload_carries_uncommitted_and_new_files_but_not_ignored_ones(
    project: Path, tmp_path: Path, copies: None
) -> None:
    (project / "app.py").write_text("print('v2 draft')\n", encoding="utf-8")
    (project / "notes.md").write_text("new file\n", encoding="utf-8")
    (project / "secret.env").write_text("TOKEN=x\n", encoding="utf-8")
    index_before = (project / ".git" / "index").read_bytes()
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), project)

    there = Path(placement.remote_folder)
    assert (there / "app.py").read_text(encoding="utf-8") == "print('v2 draft')\n"
    assert (there / "notes.md").is_file()
    assert not (there / "secret.env").exists(), ".gitignore is honoured"
    assert _git(there, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert "app.py" in _git(there, "status", "--porcelain"), "edits arrive uncommitted"
    assert (project / ".git" / "index").read_bytes() == index_before, "local index untouched"
    assert placement.offload_snapshot


async def test_bring_back_applies_the_servers_work_when_nothing_changed_here(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / "app.py").write_text("print('done on the vps')\n", encoding="utf-8")
    (there / "vps.txt").write_text("made there\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "My VPS"
    )

    assert outcome.applied, outcome.message
    assert (project / "app.py").read_text(encoding="utf-8") == "print('done on the vps')\n"
    assert (project / "vps.txt").is_file()
    assert outcome.branch and outcome.branch.startswith("jarvis/my-vps/")
    assert _git(project, "rev-parse", "--verify", outcome.branch)


async def test_bring_back_never_overwrites_local_changes(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    (Path(placement.remote_folder) / "app.py").write_text("server\n", encoding="utf-8")
    (project / "app.py").write_text("local meanwhile\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps"
    )

    assert not outcome.applied
    assert (project / "app.py").read_text(encoding="utf-8") == "local meanwhile\n"
    assert outcome.branch and outcome.branch in outcome.message


async def test_second_offload_backs_up_the_servers_unsaved_state(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    (Path(placement.remote_folder) / "app.py").write_text("unsaved on server\n", encoding="utf-8")

    await remote.push_code(pool, project)

    backups = _git(Path(placement.remote_folder), "for-each-ref", "refs/jarvis/backup")
    assert backups, "the server's own edits were kept before being replaced"


async def test_folder_without_git_travels_as_a_tarball(tmp_path: Path, copies: None) -> None:
    plain = tmp_path / "plain"
    (plain / "node_modules" / "x").mkdir(parents=True)
    (plain / "node_modules" / "x" / "big.js").write_text("x", encoding="utf-8")
    (plain / "main.txt").write_text("hello\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), plain)

    there = Path(placement.remote_folder)
    assert (there / "main.txt").read_text(encoding="utf-8") == "hello\n"
    assert not (there / "node_modules").exists()
    assert placement.offload_snapshot is None


def test_claude_project_dir_matches_the_cli_convention() -> None:
    assert remote.claude_project_dir("/root/jarvis-workspaces/app-1a2b3c") == (
        "-root-jarvis-workspaces-app-1a2b3c"
    )


#: What an Antigravity chat of an earlier app version left in its folder.
PLUGIN = ".agents/plugins/jarvis-hands/mcp_config.json"


def _control_key_plugin(folder: Path) -> None:
    (folder / PLUGIN).parent.mkdir(parents=True)
    (folder / PLUGIN).write_text("Bearer made-up-control-key", encoding="utf-8")


async def test_secrets_and_huge_new_files_stay_on_this_machine(
    project: Path, tmp_path: Path, copies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(remote, "MAX_FILE_BYTES", 1000)
    (project / "deploy.pem").write_text("committed on purpose\n", encoding="utf-8")
    _git(project, "add", "deploy.pem")
    _git(project, "commit", "-q", "-m", "tracked key")
    (project / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
    (project / ".env.example").write_text("API_KEY=\n", encoding="utf-8")
    (project / "keys").mkdir()
    (project / "keys" / "id_ed25519").write_text("-----BEGIN OPENSSH\n", encoding="utf-8")
    (project / "big.bin").write_bytes(b"0" * 2000)
    (project / "notes.md").write_text("fine\n", encoding="utf-8")
    _control_key_plugin(project)
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), project)

    there = Path(placement.remote_folder)
    assert (there / "notes.md").is_file()
    assert (there / ".env.example").is_file(), "a template holds no secret"
    assert (there / "deploy.pem").is_file(), "what is committed already travels"
    for held in (".env", "keys/id_ed25519", "big.bin", PLUGIN):
        assert not (there / held).exists(), held
    assert set(placement.left_behind) == {".env", "keys/id_ed25519", "big.bin", PLUGIN}
    assert ".env" in remote.left_behind_note(placement.left_behind)


async def test_text_a_filter_keeps_out_of_the_repository_stays_here(
    project: Path, tmp_path: Path, copies: None
) -> None:
    _git(project, "config", "filter.own.clean", "sed 's/^/kept /'")
    _git(project, "config", "filter.own.smudge", "sed 's/^kept //'")
    (project / ".gitattributes").write_text("*.key filter=own\n", encoding="utf-8")
    for name in ("a.key", "gone.key"):
        (project / name).write_text("made-up\n", encoding="utf-8")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "filtered")
    (project / "a.key").write_text("made-up edit\n", encoding="utf-8")
    (project / "new.key").write_text("made-up too\n", encoding="utf-8")
    (project / "gone.key").unlink()
    (project / "app.py").write_text("print('draft')\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)

    placement = await remote.push_code(pool, project)

    there = Path(placement.remote_folder)
    assert (there / "a.key").read_text(encoding="utf-8") == "kept made-up\n"
    assert not (there / "new.key").exists() and not (there / "gone.key").exists()
    assert placement.left_behind == ("a.key", "new.key")
    assert "a.key, new.key" in remote.left_behind_note(placement.left_behind)

    (there / "app.py").write_text("print('server')\n", encoding="utf-8")
    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps"
    )
    assert outcome.applied, outcome.message
    assert (project / "app.py").read_text(encoding="utf-8") == "print('server')\n"
    assert (project / "a.key").read_text(encoding="utf-8") == "made-up edit\n"


async def test_the_way_to_a_server_and_back_starts_only_the_filters_of_a_file_it_writes(
    canary_repository: CanaryRepository, tmp_path: Path, copies: None  # noqa: F811
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool, project = LocalPool(server), canary_repository.root
    canary_repository.arm(
        "core.fsmonitor", "core.hooksPath", "filter.clean", "filter.smudge", "diff.external",
        "diff.command", "gpg.showSignature",
    )  # fmt: skip
    canary_repository.reset()
    placement = await remote.push_code(pool, project)
    assert canary_repository.fired == set()

    there = Path(placement.remote_folder)
    with (there / ".git" / "config").open("a", encoding="utf-8") as config:
        for name in ("core.fsmonitor", "core.hooksPath", "diff.external", "diff.command"):
            config.write(canary_repository.config(name))
    (there / "same.canary").write_text("one\ntwo\nserver\n", encoding="utf-8")
    shown = await remote_inspect._changes(pool, placement.remote_folder, "")
    assert "+server" in shown["text"]
    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps", per_turn=True
    )
    assert outcome.applied, outcome.message
    assert (project / "same.canary").read_text(encoding="utf-8") == "one\ntwo\nserver\n"
    assert canary_repository.fired == {"filter.clean", "filter.smudge"}

    canary_repository.reset()
    await remote.push_code(pool, project)
    (there / "same.canary").write_text("one\ntwo\nagain\n", encoding="utf-8")
    (project / "same.canary").write_text("one\ntwo\nmeanwhile\n", encoding="utf-8")
    canary_repository.reset()
    outcome = await remote.pull_unreturned(pool, project, "vps")
    assert outcome is not None and outcome.branch
    assert canary_repository.fired <= {"filter.clean", "filter.smudge"}


async def test_bring_back_still_applies_when_secrets_stayed_here(
    project: Path, tmp_path: Path, copies: None
) -> None:
    (project / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    (Path(placement.remote_folder) / "app.py").write_text("print('server')\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps"
    )

    assert outcome.applied, outcome.message
    assert (project / ".env").read_text(encoding="utf-8") == "API_KEY=secret\n"


async def test_bring_back_is_byte_exact_for_blank_line_hunks_and_other_encodings(
    project: Path, tmp_path: Path, copies: None
) -> None:
    (project / "text.txt").write_text("one\ntwo\n\n", encoding="utf-8")
    _git(project, "add", "text.txt")
    _git(project, "commit", "-q", "-m", "ends on a blank line")
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / "text.txt").write_text("ONE\ntwo\n\n", encoding="utf-8")
    (there / "latin.txt").write_bytes("caf\xe9\n".encode("latin-1"))

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps"
    )

    assert outcome.applied, outcome.message
    assert (project / "text.txt").read_bytes().replace(b"\r\n", b"\n") == b"ONE\ntwo\n\n"
    assert (project / "latin.txt").read_bytes().replace(b"\r\n", b"\n") == b"caf\xe9\n"


def test_a_branch_name_taken_in_the_same_second_gets_a_counter(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(remote, "time", types.SimpleNamespace(strftime=lambda _f: "20260930-1200"))
    first = remote._free_branch(project, "jarvis/vps")
    _git(project, "branch", first)

    assert first == "jarvis/vps/20260930-1200"
    assert remote._free_branch(project, "jarvis/vps") == "jarvis/vps/20260930-1200-2"


async def test_preflight_names_every_missing_command(tmp_path: Path) -> None:
    pool = LocalPool(tmp_path)

    with pytest.raises(remote.MoveError, match="Nope CLI is not installed on vps"):
        await remote.preflight(pool, {"git": "git", "Nope CLI": "no-such-cli-4711"}, "vps")
    await remote.preflight(pool, {"git": "git"}, "vps")


async def test_folder_without_git_leaves_secrets_here(tmp_path: Path, copies: None) -> None:
    plain = tmp_path / "plain"
    (plain / "sub").mkdir(parents=True)
    (plain / "main.txt").write_text("hello\n", encoding="utf-8")
    (plain / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    (plain / "sub" / "id_rsa").write_text("key\n", encoding="utf-8")
    _control_key_plugin(plain)
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), plain)

    there = Path(placement.remote_folder)
    assert (there / "main.txt").is_file()
    assert not (there / ".env").exists()
    assert not (there / "sub" / "id_rsa").exists()
    assert set(placement.left_behind) == {".env", "sub/id_rsa", PLUGIN}


async def test_a_committed_file_renamed_to_env_stays_here(
    project: Path, tmp_path: Path, copies: None
) -> None:
    (project / "sample.cfg").write_text("KEY=placeholder\n", encoding="utf-8")
    _git(project, "add", "sample.cfg")
    _git(project, "commit", "-q", "-m", "template")
    (project / "sample.cfg").rename(project / ".env")  # git would call this a rename
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), project)

    assert not (Path(placement.remote_folder) / ".env").exists()
    assert ".env" in placement.left_behind


async def test_an_assume_unchanged_edit_still_travels(
    project: Path, tmp_path: Path, copies: None
) -> None:
    _git(project, "update-index", "--assume-unchanged", "app.py")
    (project / "app.py").write_text("print('edited anyway')\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), project)

    there = Path(placement.remote_folder) / "app.py"
    assert there.read_text(encoding="utf-8") == "print('edited anyway')\n"
    assert "h app.py" in _git(project, "ls-files", "-v", "app.py"), "the user's own mark stays"


def test_a_same_size_edit_in_the_index_tick_is_in_the_snapshot(project: Path) -> None:
    # Git for Windows compares whole seconds; an edit in the second the index
    # was written keeps size and time, and only the racy-clean check finds it.
    _git(project, "config", "core.trustctime", "false")
    _git(project, "config", "core.checkStat", "minimal")
    stamp = (1_700_000_000, 1_700_000_000)
    app = project / "app.py"
    app.write_bytes(b"x = 1\n")
    os.utime(app, stamp)
    _git(project, "add", "app.py")
    os.utime(project / ".git" / "index", stamp)
    app.write_bytes(b"x = 2\n")
    os.utime(app, stamp)

    commit, _tree, _held = remote.snapshot_commit(project, "snap")

    assert _git(project, "show", f"{commit}:app.py") == "x = 2"


def test_joined_folder_maps_a_subfolder_into_the_same_copy(tmp_path: Path) -> None:
    top = tmp_path / "repo"
    (top / "pkg" / "sub").mkdir(parents=True)

    from_root = remote.joined_folder("/h/jw/repo-1", top, top / "pkg", top)
    from_sub = remote.joined_folder("/h/jw/repo-1/pkg/sub", top / "pkg" / "sub", top, top)

    assert from_root == "/h/jw/repo-1/pkg"
    assert from_sub == "/h/jw/repo-1"


async def test_a_repo_without_commits_comes_back_too(tmp_path: Path, copies: None) -> None:
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _git(fresh, "init", "-q", "-b", "main")
    (fresh / "draft.py").write_text("print('draft')\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, fresh)
    (Path(placement.remote_folder) / "draft.py").write_text("print('finished')\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, fresh, placement.remote_folder, placement.offload_snapshot, "vps"
    )

    assert outcome.applied, outcome.message
    assert (fresh / "draft.py").read_text(encoding="utf-8") == "print('finished')\n"


# ---------------------------------------------------------------------------
# a thread's turns: the work comes back after every turn
# ---------------------------------------------------------------------------


def _refs(repo: Path, prefix: str) -> list[str]:
    return _git(repo, "for-each-ref", "--format=%(refname)", prefix).split()


async def test_a_turns_work_comes_back_without_a_branch(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / "app.py").write_text("print('turn one')\n", encoding="utf-8")
    (there / "new.txt").write_text("made there\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "My VPS", per_turn=True
    )

    assert outcome.applied and outcome.changed, outcome.message
    assert "My VPS" in outcome.message
    assert outcome.branch is None
    assert not _refs(project, "refs/heads/jarvis"), "a turn that fits leaves no branch behind"
    assert (project / "app.py").read_text(encoding="utf-8") == "print('turn one')\n"
    assert (project / "new.txt").read_text(encoding="utf-8") == "made there\n"


async def test_a_turn_that_changed_nothing_brings_nothing_back(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    (project / "app.py").write_text("print('draft')\n", encoding="utf-8")
    placement = await remote.push_code(pool, project)

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps", per_turn=True
    )

    assert not outcome.changed and not outcome.applied
    assert outcome.message == "", "nothing to tell the reader"
    assert not _refs(project, "refs/jarvis/return"), "nothing was packed or fetched"
    assert (project / "app.py").read_text(encoding="utf-8") == "print('draft')\n"


async def test_the_next_turn_starts_from_the_previous_turns_work(
    project: Path, tmp_path: Path, copies: None
) -> None:
    """The reported loss: the second turn's copy replaced the first turn's work."""
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    first = await remote.push_code(pool, project)
    there = Path(first.remote_folder)
    (there / "app.py").write_text("print('turn one')\n", encoding="utf-8")
    (there / "feature.py").write_text("x = 1\n", encoding="utf-8")
    await remote.pull_code(
        pool, project, first.remote_folder, first.offload_snapshot, "vps", per_turn=True
    )

    second = await remote.push_code(pool, project)

    assert Path(second.remote_folder) == there
    assert (there / "app.py").read_text(encoding="utf-8") == "print('turn one')\n"
    assert (there / "feature.py").read_text(encoding="utf-8") == "x = 1\n"
    assert not _refs(there, "refs/jarvis/backup"), "nothing on the server had to be set aside"


async def test_a_turns_work_fits_beside_an_edit_made_here_meanwhile(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    (Path(placement.remote_folder) / "app.py").write_text("print('server')\n", encoding="utf-8")
    (project / "notes.md").write_text("written here during the turn\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps", per_turn=True
    )

    assert outcome.applied, outcome.message
    assert (project / "app.py").read_text(encoding="utf-8") == "print('server')\n"
    assert (project / "notes.md").read_text(encoding="utf-8") == "written here during the turn\n"


async def test_a_turns_work_that_collides_goes_to_a_branch_and_overwrites_nothing(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / "app.py").write_text("print('server')\n", encoding="utf-8")
    (there / "other.txt").write_text("also from the server\n", encoding="utf-8")
    (project / "app.py").write_text("print('local meanwhile')\n", encoding="utf-8")

    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps", per_turn=True
    )

    assert not outcome.applied and outcome.changed
    assert outcome.branch and outcome.branch in outcome.message
    assert (project / "app.py").read_text(encoding="utf-8") == "print('local meanwhile')\n"
    assert not (project / "other.txt").exists(), "all of the patch or none of it"
    assert _git(project, "show", f"{outcome.branch}:app.py") == "print('server')"


async def test_work_left_by_an_interrupted_turn_comes_back_before_the_next_copy(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    # The turn wrote this and then the app went away: nothing brought it back.
    (there / "app.py").write_text("print('half a turn')\n", encoding="utf-8")

    outcome = await remote.pull_unreturned(pool, project, "vps")

    assert outcome is not None and outcome.applied, outcome
    assert (project / "app.py").read_text(encoding="utf-8") == "print('half a turn')\n"
    await remote.push_code(pool, project)
    assert (there / "app.py").read_text(encoding="utf-8") == "print('half a turn')\n"


async def test_returned_work_is_not_brought_back_twice(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    (Path(placement.remote_folder) / "app.py").write_text("print('done')\n", encoding="utf-8")
    await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps", per_turn=True
    )

    again = await remote.pull_unreturned(pool, project, "vps")

    assert again is not None and not again.changed
    assert not _refs(project, "refs/heads/jarvis")


async def test_a_panes_return_also_counts_as_handed_back(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    placement = await remote.push_code(pool, project)
    (Path(placement.remote_folder) / "app.py").write_text("print('pane')\n", encoding="utf-8")
    await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps"
    )

    again = await remote.pull_unreturned(pool, project, "vps")

    assert again is not None and not again.changed


async def test_no_copy_on_the_server_means_nothing_to_bring_back(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()

    assert await remote.pull_unreturned(LocalPool(server), project, "vps") is None


# --- the thread runner's two steps (``agent_chat.remote_thread_sync``) ------


class _Turn:
    """What the two steps use of a turn handle."""

    turn_id = "turn-1"

    def __init__(self) -> None:
        self.notices: list[str] = []
        self.steps: list[dict[str, Any]] = []

    async def emit(self, event: dict[str, Any]) -> None:
        if event["kind"] == "setup_step":
            self.steps.append(dict(event["payload"]))
            return
        assert event["kind"] == "notice"
        self.notices.append(str(event["payload"]["text"]))


@pytest.fixture
def thread_sync(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, copies: None) -> Any:
    from dodaios.agent_chat import remote_thread_sync
    from dodaios.computers import remote_terminal

    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    monkeypatch.setattr(remote_terminal, "pool_for", lambda _computer_id: pool)
    monkeypatch.setattr(remote_thread_sync, "_computer_name", lambda _computer_id: "My VPS")
    return remote_thread_sync


async def test_a_thread_turn_sends_the_folder_and_says_when_work_came_back(
    project: Path, thread_sync: Any
) -> None:
    turn = _Turn()
    placement = await thread_sync.send_folder(turn, "vps-1", project)
    assert turn.notices == [], "a first copy has nothing to report"
    (Path(placement.remote_folder) / "app.py").write_text("print('turn')\n", encoding="utf-8")

    await thread_sync.return_work(turn, "vps-1", project, placement)

    assert turn.notices == ["The changes made on My VPS are back in this folder."]
    assert (project / "app.py").read_text(encoding="utf-8") == "print('turn')\n"


async def test_a_thread_turn_that_changed_nothing_says_nothing(
    project: Path, thread_sync: Any
) -> None:
    turn = _Turn()
    placement = await thread_sync.send_folder(turn, "vps-1", project)

    await thread_sync.return_work(turn, "vps-1", project, placement)

    assert turn.notices == []


async def test_the_next_thread_turn_first_fetches_what_an_interrupted_one_left(
    project: Path, thread_sync: Any
) -> None:
    first = _Turn()
    placement = await thread_sync.send_folder(first, "vps-1", project)
    there = Path(placement.remote_folder)
    (there / "app.py").write_text("print('interrupted')\n", encoding="utf-8")

    second = _Turn()
    await thread_sync.send_folder(second, "vps-1", project)

    assert second.notices == ["The changes made on My VPS are back in this folder."]
    assert (project / "app.py").read_text(encoding="utf-8") == "print('interrupted')\n"
    assert (there / "app.py").read_text(encoding="utf-8") == "print('interrupted')\n"


async def test_a_failed_way_back_is_told_and_does_not_fail_the_turn(
    project: Path, thread_sync: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn()
    placement = await thread_sync.send_folder(turn, "vps-1", project)

    async def broken(*_args: object, **_kwargs: object) -> object:
        raise OSError("connection lost")

    monkeypatch.setattr(remote, "pull_code", broken)

    await thread_sync.return_work(turn, "vps-1", project, placement)

    assert len(turn.notices) == 1
    assert "could not be brought back from My VPS" in turn.notices[0]
    assert "connection lost" in turn.notices[0]


async def test_a_thread_folder_without_git_says_its_work_stays_behind(
    tmp_path: Path, thread_sync: Any
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "main.txt").write_text("hello\n", encoding="utf-8")
    turn = _Turn()
    placement = await thread_sync.send_folder(turn, "vps-1", plain)

    await thread_sync.return_work(turn, "vps-1", plain, placement)

    assert len(turn.notices) == 1 and "no git history" in turn.notices[0]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/Owner/Repo.git", "https://github.com/Owner/Repo.git"),
        ("git@github.com:Owner/Repo.git", "https://github.com/Owner/Repo.git"),
        ("ssh://git@gitlab.com:2222/group/repo.git", "https://gitlab.com/group/repo.git"),
        ("https://user:ghp_secret@github.com/Owner/Repo.git", "https://github.com/Owner/Repo.git"),
        ("C:/Users/me/repos/origin.git", None),
        ("/srv/git/origin.git", None),
        ("../origin.git", None),
    ],
)
def test_the_server_gets_a_fetchable_address_without_this_computers_secrets(
    url: str, expected: str | None
) -> None:
    assert remote.public_fetch_url(url) == expected


def _published(project: Path, tmp_path: Path) -> Path:
    """Give ``project`` an upstream holding its first commit; one more stays local."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(origin, "config", "uploadpack.allowReachableSHA1InWant", "true")
    _git(project, "remote", "add", "origin", origin.as_uri())
    _git(project, "push", "-q", "-u", "origin", "main")
    (project / "local_only.py").write_text("x = 'not pushed'\n", encoding="utf-8")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "local only")
    return origin


async def test_a_first_copy_fetches_the_pushed_part_on_the_server_and_sends_only_the_rest(
    project: Path, tmp_path: Path, copies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole-history bundle made a first copy of a big repository take minutes."""
    _published(project, tmp_path)
    # A file:// address stands in for the hosting service here.
    monkeypatch.setattr(remote, "public_fetch_url", lambda url: url)
    pushed = _git(project, "rev-parse", "HEAD~1")
    (project / "app.py").write_text("print('draft')\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)

    placement = await remote.push_code(pool, project)

    there = Path(placement.remote_folder)
    assert _git(there, "rev-parse", "--is-shallow-repository") == "true", "no history was sent"
    assert _git(there, "rev-parse", remote.SEED_REF) == pushed
    assert _git(there, "rev-parse", "HEAD") == _git(project, "rev-parse", "HEAD")
    assert (there / "local_only.py").read_text(encoding="utf-8") == "x = 'not pushed'\n"
    assert (there / "app.py").read_text(encoding="utf-8") == "print('draft')\n"

    (there / "made_there.py").write_text("y = 2\n", encoding="utf-8")
    outcome = await remote.pull_code(
        pool, project, placement.remote_folder, placement.offload_snapshot, "vps", per_turn=True
    )
    assert outcome.applied, outcome.message
    assert (project / "made_there.py").read_text(encoding="utf-8") == "y = 2\n"

    second = await remote.push_code(pool, project)
    assert Path(second.remote_folder) == there
    assert (there / "made_there.py").read_text(encoding="utf-8") == "y = 2\n"


async def test_a_first_copy_still_works_when_the_server_cannot_fetch(
    project: Path, tmp_path: Path, copies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _published(project, tmp_path)
    monkeypatch.setattr(remote, "public_fetch_url", lambda _url: (tmp_path / "gone.git").as_uri())
    server = tmp_path / "server-home"
    server.mkdir()

    placement = await remote.push_code(LocalPool(server), project)

    there = Path(placement.remote_folder)
    assert _git(there, "rev-parse", "--is-shallow-repository") == "false", "history was sent"
    assert (there / "local_only.py").is_file()
    assert _git(there, "rev-parse", "HEAD") == _git(project, "rev-parse", "HEAD")


async def test_a_next_turn_with_nothing_new_leaves_the_servers_checkout_alone(
    project: Path, tmp_path: Path, copies: None
) -> None:
    """Checkout, reset and refresh walk every file; for nothing new they are skipped."""
    (project / "app.py").write_text("print('draft')\n", encoding="utf-8")
    server = tmp_path / "server-home"
    server.mkdir()
    pool = LocalPool(server)
    first = await remote.push_code(pool, project)
    there = Path(first.remote_folder)
    index = there / ".git" / "index"
    stamp = index.stat().st_mtime_ns

    second = await remote.push_code(pool, project)

    assert index.stat().st_mtime_ns == stamp, "the server's checkout was not redone"
    assert _git(there, "rev-parse", remote.SYNCED_REF) == second.offload_snapshot
    assert not _refs(there, "refs/jarvis/backup")

    (project / "app.py").write_text("print('edited here')\n", encoding="utf-8")
    await remote.push_code(pool, project)

    assert (there / "app.py").read_text(encoding="utf-8") == "print('edited here')\n"
    assert not _refs(there, "refs/jarvis/backup"), "the server held nothing of its own"


async def test_a_thread_turn_names_each_setup_step_as_it_begins(
    project: Path, thread_sync: Any
) -> None:
    """The thread shows these instead of a bare "Getting ready" for minutes."""
    turn = _Turn()

    await thread_sync.send_folder(turn, "vps-1", project)

    assert [step["step"] for step in turn.steps] == ["connect", "send", "unpack"]
    assert turn.steps[0] == {"turn_id": "turn-1", "step": "connect", "where": "My VPS"}


async def test_a_first_copy_from_an_upstream_names_the_host_it_fetches_from(
    project: Path, tmp_path: Path, copies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _published(project, tmp_path)
    monkeypatch.setattr(remote, "public_fetch_url", lambda url: url)
    server = tmp_path / "server-home"
    server.mkdir()
    told: list[tuple[str, dict[str, str]]] = []

    async def progress(step: str, details: dict[str, str]) -> None:
        told.append((step, details))

    await remote.push_code(LocalPool(server), project, progress=progress)

    assert [step for step, _ in told] == ["fetch", "send", "unpack"]
    assert told[0][1] == {"host": remote._url_host((tmp_path / "origin.git").as_uri())}


def test_the_fetch_step_names_only_the_host() -> None:
    assert remote._url_host("https://github.com/Owner/Repo.git") == "github.com"
    assert remote._url_host("https://gitlab.example.org:8443/a/b") == "gitlab.example.org:8443"


async def test_a_failing_progress_listener_never_fails_the_copy(
    project: Path, tmp_path: Path, copies: None
) -> None:
    server = tmp_path / "server-home"
    server.mkdir()

    async def broken(_step: str, _details: dict[str, str]) -> None:
        raise RuntimeError("the socket closed")

    placement = await remote.push_code(LocalPool(server), project, progress=broken)

    assert (Path(placement.remote_folder) / "app.py").is_file()


async def test_concurrent_threads_never_reset_another_checkout(project, thread_sync):
    one, two = _Turn(), _Turn()
    one.session = types.SimpleNamespace(session_id="one")
    two.session = types.SimpleNamespace(session_id="two")
    first = await thread_sync.send_folder(one, "vps-1", project)
    a = Path(first.remote_folder)
    (a / "app.py").write_text("private change\n", encoding="utf-8")
    second = await thread_sync.send_folder(two, "vps-1", project)
    assert first.remote_folder != second.remote_folder
    assert (a / "app.py").read_text(encoding="utf-8") == "private change\n"
    assert (Path(second.remote_folder) / "app.py").read_bytes() == (project / "app.py").read_bytes()
    assert first.remote_folder == await remote.remote_folder_of(
        LocalPool(a.parent.parent), project, thread_id="one"
    )


async def test_failed_local_delivery_preserves_marker(project, tmp_path, copies, monkeypatch):
    server = tmp_path / "host"
    server.mkdir()
    pool = LocalPool(server)
    sent = await remote.push_code(pool, project)
    there = Path(sent.remote_folder)
    (there / "app.py").write_text("returned later\n", encoding="utf-8")

    async def fail(*_args):
        raise remote.MoveError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(remote, "_apply_turn_work", fail)
        with pytest.raises(remote.MoveError, match="disk full"):
            await remote.pull_unreturned(pool, project, "worker")
    assert _git(there, "rev-parse", remote.SYNCED_REF) == sent.offload_snapshot
    assert (await remote.pull_unreturned(pool, project, "worker")).applied
    assert (project / "app.py").read_text(encoding="utf-8") == "returned later\n"


async def test_failed_recovery_prevents_replacement(project, thread_sync, monkeypatch):
    async def fail(*_args, **_kwargs):
        raise remote.MoveError("cannot recover")

    monkeypatch.setattr(remote, "pull_unreturned", fail)
    with pytest.raises(remote.MoveError, match="cannot recover"):
        await thread_sync.send_folder(_Turn(), "vps-1", project)


async def test_live_remote_diff_includes_commits_and_edits_since_upload(project, tmp_path, copies):
    from dodaios.agentic_ide.remote_inspect import _changes

    server = tmp_path / "host"
    server.mkdir()
    pool = LocalPool(server)
    sent = await remote.push_code(pool, project, thread_id="one")
    there = Path(sent.remote_folder)
    (there / "app.py").write_text("committed\n", encoding="utf-8")
    _git(there, "add", "app.py")
    _git(there, "commit", "-m", "remote work")
    (there / "app.py").write_text("committed\nedited\n", encoding="utf-8")
    (there / ".env").write_text("hidden", encoding="utf-8")
    # The person who reviews the work sees that a file whose text stays hidden was changed.
    others = ["docker.env", "config/credentials.yml", "secrets.toml", "token.json"]
    (there / "config").mkdir()
    for name in others:
        (there / name).write_text("made up\n", encoding="utf-8")
    _git(there, "add", *others)
    _git(there, "commit", "-m", "settings")
    result = await _changes(pool, sent.remote_folder, "")
    assert all(name in result["text"] for name in others)
    assert "+committed" in result["text"] and "+edited" in result["text"]
    assert "/.env" not in result["text"] and "hidden" not in result["text"]
    assert "made up" not in result["text"]
    assert not result["truncated"]
    assert "committed" not in (project / "app.py").read_text(encoding="utf-8")


def _server(tmp_path: Path) -> LocalPool:
    home = tmp_path / "server-home"
    home.mkdir(exist_ok=True)
    return LocalPool(home)


async def test_a_clone_inside_a_plain_folder_travels_without_the_token_of_its_remote(
    tmp_path: Path, copies: None
) -> None:
    clone = tmp_path / "projects" / "app"
    clone.mkdir(parents=True)
    _git(clone, "init", "-q")
    _git(clone, "remote", "add", "origin", "https://me:CANARYTOKEN@example.invalid/o/r.git")
    _git(clone, "remote", "add", "lab", "https://example.invalid/o/r.git?private_token=CANARYTOKEN")
    (clone / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(clone, "add", "-A")
    # The words git itself writes for a pull from a typed address.
    typed = "pull https://me:CANARYTOKEN@example.invalid/o/r.git main: Fast-forward"
    _git(clone, "commit", "-q", "-m", "first")
    pulled = _git(clone, "commit-tree", "HEAD^{tree}", "-m", "second")
    _git(clone, "update-ref", "-m", typed, "HEAD", pulled)

    placement = await remote.push_code(_server(tmp_path), tmp_path / "projects")

    there = Path(placement.remote_folder)
    assert (there / "app" / "app.py").is_file()
    assert "pull https://example.invalid/o/r.git main" in _git(there / "app", "reflog")
    carried = [
        path.relative_to(there).as_posix()
        for path in there.rglob("*")  # noqa: ASYNC240
        if path.is_file() and b"CANARYTOKEN" in path.read_bytes()
    ]
    assert carried == []


@pytest.mark.parametrize("store", ["mirror", "meta", "."], ids=["mirror", "own-store", "itself"])
async def test_a_git_store_with_a_name_of_its_own_travels_without_the_token(
    tmp_path: Path, copies: None, project: Path, store: str
) -> None:
    folder = tmp_path / "projects"
    if store == "meta":
        folder.mkdir()
        _git(folder, "init", "-q", "--separate-git-dir=meta", "work")
        _git(folder / "work", "commit", "-q", "--allow-empty", "-m", "first")
    else:
        _git(tmp_path, "clone", "-q", "--mirror", str(project), str(folder / store))
    address = "https://me:CANARYTOKEN@example.invalid/o/r.git"
    _git(folder / store, "config", "remote.origin.url", address)

    placement = await remote.push_code(_server(tmp_path), folder)

    there = Path(placement.remote_folder) / store
    assert _git(there, "config", "remote.origin.url") == "https://example.invalid/o/r.git"
    assert _git(there, "rev-parse", "HEAD") == _git(folder / store, "rev-parse", "HEAD")


@pytest.mark.parametrize("branch", ["fix/credentials", "deploy.env", "fix/venv"])
async def test_a_clone_inside_a_plain_folder_keeps_a_branch_with_the_name_of_a_secret(
    tmp_path: Path, copies: None, branch: str
) -> None:
    clone = tmp_path / "projects" / "app"
    clone.mkdir(parents=True)
    _git(clone, "init", "-q", "-b", branch)
    _git(clone, "commit", "-q", "--allow-empty", "-m", "first")

    placement = await remote.push_code(_server(tmp_path), tmp_path / "projects")

    there = Path(placement.remote_folder) / "app"
    assert _git(there, "rev-parse", "HEAD") == _git(clone, "rev-parse", "HEAD")
    assert _git(there, "reflog") and placement.left_behind == ()


@pytest.mark.parametrize(
    "url",
    [
        "https://me@corp.example:CANARYTOKEN@example.invalid/o/r.git",
        "https://me:CANARY@TOKEN@example.invalid/o/r.git",
    ],
)
def test_a_user_part_holding_an_at_sign_never_reaches_the_server(url: str) -> None:
    assert remote.public_fetch_url(url) in (None, "https://example.invalid/o/r.git")


CREDENTIALS = (
    ".git-credentials", ".aws/credentials", ".envrc", ".env-prod", "prod.env",
    "credentials", "secrets.json", "deploy.ppk", "server.key.bak",
    ".docker/config.json", ".dockercfg", ".secrets.toml", "sub/.secrets/key",
    ".config/gh/hosts.yml", ".cargo/credentials.toml", ".my.cnf", ".s3cfg", ".vault_pass",
    "vault.yml", "server.key.1", "service_account.json", "serviceAccountKey.json",
    "client_secret_12.apps.json", "app-firebase-adminsdk-x1.json", "secret.json", "secret.yaml",
    "passwords.txt", "credentials.csv", "accessKeys.csv", "api_key.txt", "auth.json",
    "secrets.prod.yaml", "gcp-key.json", "local.settings.json", "tokens.txt",
    "sub/github_token.txt", "token.txt", ".token", ".github_token", "openai_key.txt",
    "kubeconfig.yaml", "prod.kubeconfig", "service_key.json", "secrets.env.yaml", "rclone.conf",
    ".dev.vars", ".envrc.local", "creds.json", ".gemini/oauth_creds.json", ".databrickscfg",
    "kaggle.json", ".ansible_vault_pass", "vault_pass.txt", ".password", ".bash_history",
)
#: Names that only sound like it. A copy without them is a broken project.
ORDINARY = (
    ".env.example", ".cargo/config.toml", ".config/nextest.toml", ".docker/Dockerfile",
    "src/credentials/list.ts", "src/secrets.py", "src/password_reset.py", "design/tokens.json",
    "abi/Token.json", "locales/de/auth.json", "locales/de/secrets.json", "docs/api-keys.md",
    "model/tokens.txt", "public_key.txt", "src/kubeconfig.go", "answer_key.txt", "src/creds.py",
    ".env-example", ".env_example", ".env-sample", ".envrc.example", ".dev.vars.example",
    "defaults.env", "openapi/schemas/Secret.yaml", "config/credentials.yml.enc",
    "chart/templates/serviceaccount.yaml", "chart/templates/secret.yaml",
    "k8s/external-secret.yaml", "test/fixtures/api_keys.yml", "test/fixtures/app.env",
    "android/app/debug.keystore",
)


@pytest.mark.parametrize("with_git", [True, False], ids=["git", "plain"])
async def test_new_files_with_credential_names_stay_here_and_are_named(
    tmp_path: Path, copies: None, with_git: bool
) -> None:
    folder = tmp_path / "app"
    folder.mkdir()
    (folder / "app.py").write_text("x = 1\n", encoding="utf-8")
    if with_git:
        _git(folder, "init", "-q")
        _git(folder, "add", "-A")
        _git(folder, "commit", "-q", "-m", "first")
    for name in CREDENTIALS + ORDINARY:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("CANARY\n", encoding="utf-8")

    placement = await remote.push_code(_server(tmp_path), folder)

    there = Path(placement.remote_folder)
    assert (there / "app.py").is_file()
    assert [name for name in CREDENTIALS if (there / name).exists()] == []
    assert [name for name in ORDINARY if not (there / name).exists()] == []
    assert set(placement.left_behind) == set(CREDENTIALS)


async def _agent_turn(pool: LocalPool, folder: Path, work: dict[str, str]) -> remote.Return:
    await remote.pull_unreturned(pool, folder, "Server", thread_id="t")
    placement = await remote.push_code(pool, folder, thread_id="t")
    there = Path(placement.remote_folder)
    for name, text in work.items():
        (there / name).parent.mkdir(parents=True, exist_ok=True)
        (there / name).write_text(text, encoding="utf-8")
    return await remote.pull_code(
        pool, folder, str(there), placement.offload_snapshot, "Server", per_turn=True
    )


@pytest.mark.parametrize("committed", [False, True], ids=["new", "committed"])
@pytest.mark.parametrize("edited_here", [False, True], ids=["as-it-came-back", "edited-here"])
async def test_a_secret_file_an_agent_wrote_on_the_server_stops_no_later_turn(
    project: Path, tmp_path: Path, copies: None, committed: bool, edited_here: bool
) -> None:
    secret = project / "docker" / "app.env"
    if committed:
        secret.parent.mkdir()
        secret.write_text("A=1\n", encoding="utf-8")
        _git(project, "add", "-A")
        _git(project, "commit", "-q", "-m", "template")
    pool = _server(tmp_path)
    first = await _agent_turn(pool, project, {"docker/app.env": "A=1\nB=2\n", "app.py": "1\n"})
    if edited_here:
        secret.write_text("A=CANARY\n", encoding="utf-8")
    here = secret.read_text(encoding="utf-8")

    later = [await _agent_turn(pool, project, {"app.py": f"{turn}\n"}) for turn in (2, 3)]

    assert [turn.applied for turn in (first, *later)] == [True, True, True]
    assert (project / "app.py").read_text(encoding="utf-8") == "3\n"
    assert secret.read_text(encoding="utf-8") == here
    there = Path(await remote.remote_folder_of(pool, project, thread_id="t"))
    told = (there / "docker" / "app.env").read_text(encoding="utf-8")
    assert told == here if not edited_here else "CANARY" not in told
    assert _refs(project, "refs/heads/jarvis") == []


@pytest.mark.parametrize("committed", [False, True], ids=["new", "committed"])
@pytest.mark.parametrize("here", ["as-it-came-back", "edited", "commit, then edited"])
async def test_a_file_behind_a_filter_that_an_agent_wrote_on_the_server_stops_no_later_turn(
    project: Path, tmp_path: Path, copies: None, committed: bool, here: str
) -> None:
    """Only this repository's config names the filter, so nothing here can check the file."""
    _git(project, "config", "filter.strip.clean", "sed '/^out/d'")
    (project / ".gitattributes").write_text("*.nb filter=strip\n", encoding="utf-8")
    _git(project, "add", "-A")
    if committed:
        (project / "a.nb").write_text("in 0\n", encoding="utf-8")
        _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "filtered")
    pool = _server(tmp_path)
    first = await _agent_turn(pool, project, {"a.nb": "in 1\n"})
    text = "in 1\n"
    if here != "as-it-came-back":
        text = "in 1\nin 2\nout CANARY\n"
        (project / "a.nb").write_text(text, encoding="utf-8")
    if here == "commit, then edited":
        _git(project, "add", "-A")
        _git(project, "commit", "-q", "-m", "run")
        text += "in 3\n"
        (project / "a.nb").write_text(text, encoding="utf-8")

    later = [await _agent_turn(pool, project, {"app.py": f"{turn}\n"}) for turn in (2, 3)]

    assert [turn.applied for turn in (first, *later)] == [True, True, True]
    assert (project / "a.nb").read_text(encoding="utf-8") == text
    there = Path(await remote.remote_folder_of(pool, project, thread_id="t"))
    told = (there / "a.nb").read_text(encoding="utf-8")
    assert told == ("in 1\nin 2\n" if "commit" in here else "in 1\n")
    assert _refs(project, "refs/heads/jarvis") == []


async def test_a_folder_of_files_that_stay_here_stops_no_later_turn(
    project: Path, tmp_path: Path, copies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``python -m venv .env``: over 80,000 characters of names, and Windows takes 32,767."""
    package = project / ".env" / "lib" / "site-packages" / "package"
    package.mkdir(parents=True)
    for number in range(500):
        (package / f"{'a_long_module_name_' * 3}{number}.py").touch()
    run = subprocess.run

    def windows(argv: Any, *args: Any, **kwargs: Any) -> Any:
        assert len(subprocess.list2cmdline(argv)) < 32_767
        return run(argv, *args, **kwargs)

    monkeypatch.setattr(remote.subprocess, "run", windows)
    pool = _server(tmp_path)
    turns = [await _agent_turn(pool, project, {"app.py": f"{turn}\n"}) for turn in (1, 2, 3)]
    assert [turn.applied for turn in turns] == [True, True, True]


async def test_a_file_here_and_a_folder_there_share_a_name_and_no_later_turn_stops(
    project: Path, tmp_path: Path, copies: None
) -> None:
    pool = _server(tmp_path)
    await _agent_turn(pool, project, {"conf.env/a.env": "A=1\n"})
    shutil.rmtree(project / "conf.env")
    (project / "conf.env").write_text("A=CANARY\n", encoding="utf-8")

    later = [await _agent_turn(pool, project, {"app.py": f"{turn}\n"}) for turn in (2, 3)]

    assert [turn.applied for turn in later] == [True, True]
    there = Path(await remote.remote_folder_of(pool, project, thread_id="t"))
    names = {path.name for path in there.iterdir()}  # noqa: ASYNC240
    assert names == {".git", ".gitignore", "app.py", "conf.env"}
    assert (there / "conf.env" / "a.env").read_text(encoding="utf-8") == "A=1\n"


@pytest.mark.parametrize("per_turn", [True, False], ids=["thread", "pane"])
@pytest.mark.parametrize("name", [".env", "z.env"])
async def test_work_that_needs_a_folder_where_a_file_lies_takes_nothing_away(
    project: Path, tmp_path: Path, copies: None, name: str, per_turn: bool
) -> None:
    """Git removed ``app.py`` before it noticed the file, and stopped without it."""
    (project / name).write_text("A=CANARY\n", encoding="utf-8")
    pool = _server(tmp_path)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / name).mkdir()
    (there / name / "pyvenv.cfg").write_text("x\n", encoding="utf-8")
    (there / "app.py").write_text("print('v2')\n", encoding="utf-8")

    back = await remote.pull_code(
        pool, project, str(there), placement.offload_snapshot, "Server", per_turn=per_turn
    )

    assert not back.applied and back.branch in back.message
    assert (project / "app.py").read_text(encoding="utf-8") == "print('v1')\n"
    assert _git(project, "show", f"{back.branch}:app.py") == "print('v2')"


@pytest.mark.parametrize("per_turn", [True, False], ids=["thread", "pane"])
@pytest.mark.parametrize("inside", ["file", "folder", "link to a folder", "link to nowhere"])
async def test_work_that_needs_a_file_where_a_full_folder_lies_takes_nothing_away(
    project: Path, tmp_path: Path, copies: None, inside: str, per_turn: bool
) -> None:
    """Git replaces an empty folder only, and had rewritten ``app.py`` before it said so."""
    (project / ".gitignore").write_text("secret.env\nbuild/\n", encoding="utf-8")
    _git(project, "commit", "-qam", "ignore")
    left = project / "build" / "left"
    left.parent.mkdir()
    if inside == "file":
        left.touch()
    elif inside == "folder":
        left.mkdir()
    else:
        try:
            left.symlink_to(tmp_path if inside == "link to a folder" else tmp_path / "nowhere")
        except OSError:
            pytest.skip("this machine cannot create symlinks")
    pool = _server(tmp_path)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / "build").write_text("x\n", encoding="utf-8")
    (there / "app.py").write_text("print('v2')\n", encoding="utf-8")

    back = await remote.pull_code(
        pool, project, str(there), placement.offload_snapshot, "Server", per_turn=per_turn
    )

    assert not back.applied and back.branch in back.message
    assert (project / "app.py").read_text(encoding="utf-8") == "print('v1')\n"


async def test_work_that_swaps_a_file_and_a_folder_still_comes_back(
    project: Path, tmp_path: Path, copies: None
) -> None:
    (project / "one").write_text("1\n", encoding="utf-8")
    (project / "many").mkdir()
    (project / "many" / "a").write_text("1\n", encoding="utf-8")
    pool = _server(tmp_path)
    placement = await remote.push_code(pool, project)
    there = Path(placement.remote_folder)
    (there / "one").unlink()
    shutil.rmtree(there / "many")
    (there / "one").mkdir()
    (there / "one" / "a").write_text("2\n", encoding="utf-8")
    (there / "many").write_text("2\n", encoding="utf-8")

    back = await remote.pull_code(
        pool, project, str(there), placement.offload_snapshot, "Server", per_turn=True
    )

    assert back.applied
    assert (project / "one" / "a").is_file() and (project / "many").is_file()


async def test_a_pane_brings_its_work_back_beside_a_secret_file_the_server_wrote(
    project: Path, tmp_path: Path, copies: None
) -> None:
    pool = _server(tmp_path)
    for turn, work in enumerate(({".envrc": "A=1\n"}, {"app.py": "2\n"}), 1):
        placement = await remote.push_code(pool, project)
        for name, text in work.items():
            (Path(placement.remote_folder) / name).write_text(text, encoding="utf-8")
        returned = await remote.pull_code(
            pool, project, placement.remote_folder, placement.offload_snapshot, "Server"
        )
        assert returned.applied, (turn, returned.message)
    assert (project / "app.py").read_text(encoding="utf-8") == "2\n"


@pytest.mark.parametrize("untracked", [True, False], ids=["taken-out-of-git", "still-tracked"])
async def test_local_values_in_a_committed_env_template_stay_here(
    project: Path, tmp_path: Path, copies: None, untracked: bool
) -> None:
    (project / ".env").write_text("KEY=\n", encoding="utf-8")
    _git(project, "add", ".env")
    _git(project, "commit", "-q", "-m", "template")
    if untracked:
        _git(project, "rm", "-q", "--cached", ".env")
    (project / ".env").write_text("KEY=CANARY\n", encoding="utf-8")

    placement = await remote.push_code(_server(tmp_path), project)

    there = Path(placement.remote_folder) / ".env"
    assert not there.exists() or there.read_text(encoding="utf-8") == "KEY=\n"
    assert ".env" in placement.left_behind


@pytest.mark.parametrize(("name", "size"), [(".env", 10), ("log.bin", 5000)])
async def test_a_file_that_appears_after_the_folder_was_measured_is_judged_too(
    tmp_path: Path, copies: None, monkeypatch: pytest.MonkeyPatch, name: str, size: int
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "main.txt").write_text("hello\n", encoding="utf-8")
    monkeypatch.setattr(remote, "MAX_FILE_BYTES", 1000)
    measure = remote._tar_plan

    def then_an_agent_writes(folder: Path) -> Any:
        measured = measure(folder)
        (folder / name).write_bytes(b"x" * size)
        return measured

    monkeypatch.setattr(remote, "_tar_plan", then_an_agent_writes)

    placement = await remote.push_code(_server(tmp_path), plain)

    there = Path(placement.remote_folder)
    assert (there / "main.txt").is_file()
    assert not (there / name).exists()
    assert name in placement.left_behind


async def test_a_thread_names_the_files_that_stayed_here(tmp_path: Path, thread_sync: Any) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / ".env").write_text("KEY=CANARY\n", encoding="utf-8")
    turn = _Turn()

    placement = await thread_sync.send_folder(turn, "vps-1", plain)

    assert placement.left_behind == (".env",)
    assert any(".env" in notice for notice in turn.notices)
