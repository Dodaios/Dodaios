"""Fast-forward only synchronization (real git, no network)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts import agent_land

HOOK = Path(__file__).resolve().parents[3] / ".githooks" / "reference-transaction"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        capture_output=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        text=True,
        encoding="utf-8",
    )


def _configure(repo: Path) -> None:
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "config", "core.autocrlf", "false")


@pytest.fixture
def env_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Return ``(remote, main_checkout)`` with the real reference-transaction hook wired."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("DODAIOS_ALLOW_LOCAL_MAIN_UPDATE", raising=False)

    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-q", "-b", "main", str(remote))

    seed = tmp_path / "seed"
    _git(tmp_path, "clone", "-q", str(remote), str(seed))
    _configure(seed)
    (seed / "shared.txt").write_text("base\n", encoding="utf-8")
    _git(seed, "add", "shared.txt")
    _git(seed, "commit", "-q", "-m", "chore: seed")
    _git(seed, "push", "-q", "origin", "main")

    main_wt = tmp_path / "main-checkout"
    _git(tmp_path, "clone", "-q", str(remote), str(main_wt))
    _configure(main_wt)

    hooks = tmp_path / "hooks"
    hooks.mkdir()
    target = hooks / "reference-transaction"
    target.write_bytes(HOOK.read_bytes())
    target.chmod(0o755)
    _git(main_wt, "config", "core.hooksPath", str(hooks))
    return remote, main_wt


def _make_worktree(main_wt: Path, name: str) -> Path:
    wt = main_wt.parent / name.replace("/", "-")
    _git(main_wt, "worktree", "add", "-q", "-b", name, str(wt), "origin/main")
    _configure(wt)
    return wt


def _commit_file(wt: Path, rel: str, text: str, msg: str) -> str:
    path = wt / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(wt, "add", rel)
    _git(wt, "commit", "-q", "-m", msg)
    return _git(wt, "rev-parse", "HEAD").stdout.strip()


def test_multiple_agents_and_followups_stay_isolated_until_remote_merge(env_repo, monkeypatch):
    _, main = env_repo
    first = _make_worktree(main, "agent/first")
    other = _make_worktree(main, "agent/other")
    monkeypatch.setattr(agent_land, "REPO_ROOT", first)
    before = _git(main, "rev-parse", "HEAD").stdout
    _commit_file(first, "one", "first", "first")
    _commit_file(first, "one", "second", "follow-up")
    _commit_file(other, "two", "other", "other")
    assert agent_land._handle_sync_main("origin", local_only=False) == 0
    assert _git(main, "rev-parse", "HEAD").stdout == before
    seed = main.parent / "seed"
    merged = _commit_file(seed, "one", "second", "squash on remote")
    _git(seed, "push", "origin", "main")
    assert agent_land._handle_sync_main("origin", local_only=False) == 0
    assert _git(main, "rev-parse", "HEAD").stdout.strip() == merged
    assert (main / "one").read_text() == "second"
    assert not (main / "two").exists()


@pytest.mark.parametrize("obstacle", ["dirty", "locked", "ahead", "diverged"])
def test_sync_preserves_local_work_and_never_resets(env_repo, monkeypatch, obstacle):
    _, main = env_repo
    branch = _make_worktree(main, "agent/feature")
    monkeypatch.setattr(agent_land, "REPO_ROOT", branch)
    if obstacle == "dirty":
        (main / "shared.txt").write_text("private", encoding="utf-8")
    elif obstacle == "locked":
        (main / ".git/index.lock").touch()
    else:
        _git(main, "config", "dodaios.localOnly", "true")
        _commit_file(main, "shared.txt", "private", "outage")
        _git(main, "config", "--unset", "dodaios.localOnly")
    before = _git(main, "rev-parse", "HEAD").stdout
    if obstacle != "ahead":
        seed = main.parent / "seed"
        _commit_file(seed, "shared.txt", "remote", "remote change")
        _git(seed, "push", "origin", "main")
    assert agent_land._handle_sync_main("origin", local_only=False) != 0
    assert _git(main, "rev-parse", "HEAD").stdout == before
    assert (main / "shared.txt").read_text().strip() == (
        "base" if obstacle == "locked" else "private"
    )


def test_follow_after_offline_and_protect_local_edits(env_repo, tmp_path):
    from scripts import follow_main_once as follow

    _, main = env_repo
    origin = _git(main, "remote", "get-url", "origin").stdout.strip()
    seed = main.parent / "seed"
    marker = tmp_path / "pending"
    old = _git(main, "rev-parse", "HEAD").stdout.strip()
    latest = _commit_file(seed, "cloud.txt", "cloud", "cloud contribution")
    _git(seed, "push", "origin", "main")
    _git(main, "config", "dodaios.localOnly", "true")
    assert follow.sync(main, origin, marker) == "local-only"
    assert _git(main, "rev-parse", "HEAD").stdout.strip() == old
    _git(main, "config", "--unset", "dodaios.localOnly")
    (main / "shared.txt").write_text("mine", encoding="utf-8")
    assert follow.sync(main, origin, marker) == "updated"
    assert _git(main, "rev-parse", "HEAD").stdout.strip() == latest
    assert (main / "shared.txt").read_text() == "mine"
    assert follow.sync(main, origin, marker) == "current"
    _commit_file(seed, "shared.txt", "change", "another contribution")
    _git(seed, "push", "origin", "main")
    with pytest.raises(RuntimeError, match="merge blocked"):
        follow.sync(main, origin, marker)
    assert (main / "shared.txt").read_text() == "mine"
    assert _git(main, "rev-parse", "HEAD").stdout.strip() == latest
