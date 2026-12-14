"""Controlled local ``main`` preview integration and resync tests (real git, no network)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.ci import local_main

HOOK = Path(__file__).resolve().parents[3] / ".githooks" / "reference-transaction"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        capture_output=True,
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
    monkeypatch.delenv(local_main.ALLOW_LOCAL_MAIN_ENV, raising=False)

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


def test_single_chat_multi_prompt_merges_cleanly_into_local_main_with_hook(env_repo):
    _remote, main_wt = env_repo
    wt = _make_worktree(main_wt, "agent/feature-a")

    c1 = _commit_file(wt, "a.txt", "prompt 1\n", "feat: prompt 1")
    res1 = local_main.integrate_branch("agent/feature-a", wt, rebuild_frontend=False)
    assert res1.ok, res1.message
    assert (main_wt / "a.txt").read_text(encoding="utf-8") == "prompt 1\n"
    assert res1.active_branches == ["agent/feature-a"]
    assert _git(main_wt, "merge-base", "--is-ancestor", c1, "main", check=False).returncode == 0

    # Follow-up prompt in the same chat appends C2 on top of C1 (no rebase).
    c2 = _commit_file(wt, "a.txt", "prompt 2\n", "fix: prompt 2")
    res2 = local_main.integrate_branch("agent/feature-a", wt, rebuild_frontend=False)
    assert res2.ok, res2.message
    assert (main_wt / "a.txt").read_text(encoding="utf-8") == "prompt 2\n"
    assert _git(main_wt, "merge-base", "--is-ancestor", c2, "main", check=False).returncode == 0

    # Direct commits on main are STILL blocked by the real reference-transaction hook.
    direct = _git(main_wt, "commit", "--allow-empty", "-m", "oops", check=False)
    assert direct.returncode != 0
    assert "reference-transaction BLOCKED" in direct.stderr


def test_parallel_chats_coexist_and_squash_merge_resyncs_cleanly(env_repo):
    remote, main_wt = env_repo
    wt_a = _make_worktree(main_wt, "agent/feature-a")
    wt_b = _make_worktree(main_wt, "agent/feature-b")

    _commit_file(wt_a, "a.txt", "from a\n", "feat: a")
    _commit_file(wt_b, "b.txt", "from b\n", "feat: b")

    assert local_main.integrate_branch("agent/feature-a", wt_a, rebuild_frontend=False).ok
    assert local_main.integrate_branch("agent/feature-b", wt_b, rebuild_frontend=False).ok
    assert (main_wt / "a.txt").read_text(encoding="utf-8") == "from a\n"
    assert (main_wt / "b.txt").read_text(encoding="utf-8") == "from b\n"
    _commit_file(wt_b, "b.txt", "unvalidated follow-up", "wip: later edit")
    # Branch B never inherited Branch A's file.
    assert not (wt_b / "a.txt").exists()

    # Simulate GitHub squash-merging PR A into origin/main as a brand-new commit SHA.
    pusher = main_wt.parent / "github-squash"
    _git(main_wt.parent, "clone", "-q", str(remote), str(pusher))
    _configure(pusher)
    squash_sha = _commit_file(pusher, "a.txt", "from a\n", "feat: a (#101)")
    _git(pusher, "push", "-q", "origin", "main")
    _git(main_wt, "fetch", "-q", "origin", "main")

    # Resync drops merged branch A and keeps unapproved branch B on top of new origin/main.
    synced = local_main.sync_local_main(main_wt, drop_branches={"agent/feature-a"})
    assert synced.ok, synced.message
    assert synced.active_branches == ["agent/feature-b"]
    assert "agent/feature-a" in synced.pruned_branches
    anc = _git(main_wt, "merge-base", "--is-ancestor", squash_sha, "main", check=False)
    assert anc.returncode == 0
    assert (main_wt / "a.txt").read_text(encoding="utf-8") == "from a\n"
    assert (main_wt / "b.txt").read_text(encoding="utf-8") == "from b\n"

    # Discarding branch B restores local main cleanly back to origin/main.
    discarded = local_main.sync_local_main(main_wt, drop_branches={"agent/feature-b"})
    assert discarded.ok, discarded.message
    assert discarded.active_branches == []
    assert _git(main_wt, "rev-parse", "main").stdout.strip() == squash_sha
    assert not (main_wt / "b.txt").exists()


def test_conflicting_parallel_preview_aborts_cleanly_without_corrupting_main(env_repo):
    _remote, main_wt = env_repo
    wt_a = _make_worktree(main_wt, "agent/feature-a")
    wt_b = _make_worktree(main_wt, "agent/feature-b")

    _commit_file(wt_a, "shared.txt", "version A\n", "feat: A")
    _commit_file(wt_b, "shared.txt", "version B\n", "feat: B")

    assert local_main.integrate_branch("agent/feature-a", wt_a, rebuild_frontend=False).ok
    before = _git(main_wt, "rev-parse", "main").stdout.strip()

    res_b = local_main.integrate_branch("agent/feature-b", wt_b, rebuild_frontend=False)
    assert res_b.ok is False
    assert "shared.txt" in res_b.conflicts
    assert "agent/feature-a" in res_b.active_branches
    assert _git(main_wt, "rev-parse", "main").stdout.strip() == before
    assert (main_wt / "shared.txt").read_text(encoding="utf-8") == "version A\n"
    assert _git(main_wt, "status", "--porcelain").stdout.strip() == ""


def test_dirty_or_locked_local_main_is_left_untouched(env_repo):
    _remote, main_wt = env_repo
    wt = _make_worktree(main_wt, "agent/feature-a")
    _commit_file(wt, "a.txt", "from a\n", "feat: a")

    (main_wt / "shared.txt").write_text("local edit\n", encoding="utf-8")
    dirty_res = local_main.integrate_branch("agent/feature-a", wt, rebuild_frontend=False)
    assert dirty_res.ok is False
    assert "uncommitted tracked changes" in dirty_res.message
    _git(main_wt, "checkout", "--", "shared.txt")

    lock = main_wt / ".git" / "index.lock"
    lock.write_bytes(b"")
    try:
        locked_res = local_main.integrate_branch("agent/feature-a", wt, rebuild_frontend=False)
        assert locked_res.ok is False
        assert "locked" in locked_res.message
    finally:
        lock.unlink(missing_ok=True)


def test_unmanaged_commits_on_local_main_are_never_reset_without_force(env_repo):
    _remote, main_wt = env_repo
    # Simulate a local-only commit made outside local_main.py.
    _git(main_wt, "config", "dodaios.localOnly", "true")
    local_sha = _commit_file(main_wt, "local_only.txt", "keep me\n", "feat: local only")
    _git(main_wt, "config", "--unset", "dodaios.localOnly")

    refused = local_main.sync_local_main(main_wt)
    assert refused.ok is False
    assert "unmanaged commits" in refused.message
    assert _git(main_wt, "rev-parse", "main").stdout.strip() == local_sha

    forced = local_main.sync_local_main(main_wt, force=True)
    assert forced.ok is True
    assert not (main_wt / "local_only.txt").exists()


def test_check_github_prunes_pr_merged_directly_on_github_ui(env_repo):
    remote, main_wt = env_repo
    wt_a = _make_worktree(main_wt, "agent/feature-a")
    _commit_file(wt_a, "a.txt", "from a\n", "feat: a")
    assert local_main.integrate_branch("agent/feature-a", wt_a, rebuild_frontend=False).ok

    pusher = main_wt.parent / "github-ui-merge"
    _git(main_wt.parent, "clone", "-q", str(remote), str(pusher))
    _configure(pusher)
    squash_sha = _commit_file(pusher, "a.txt", "from a\n", "feat: a (#200)")
    _git(pusher, "push", "-q", "origin", "main")
    _git(main_wt, "fetch", "-q", "origin", "main")

    def runner(cmd: list[str], **kwargs):
        if cmd[0] == "gh":
            return subprocess.CompletedProcess(
                cmd,
                0,
                json.dumps([{"number": 200, "state": "MERGED", "isCrossRepository": False}]),
                "",
            )
        return local_main.default_runner(cmd, **kwargs)

    synced = local_main.sync_local_main(main_wt, check_github=True, runner=runner)
    assert synced.ok, synced.message
    assert synced.active_branches == []
    assert "agent/feature-a" in synced.pruned_branches
    assert _git(main_wt, "rev-parse", "main").stdout.strip() == squash_sha


def test_checked_preview_syncs_upstream_without_losing_other_work(env_repo):
    remote, main = env_repo
    other = _make_worktree(main, "agent/other")
    wt = _make_worktree(main, "agent/feature")
    old = _commit_file(other, "keep.txt", "keep this preview", "other preview")
    assert local_main.integrate_branch("agent/other", other, expected_head=old).ok
    _commit_file(other, "keep.txt", "unverified change", "new work")
    head = _commit_file(wt, "feature.txt", "tested change", "feature")
    pusher = main.parent / "pusher"
    _git(main.parent, "clone", "-q", str(remote), str(pusher))
    _configure(pusher)
    base = _commit_file(pusher, "upstream.txt", "new main", "upstream")
    _git(pusher, "push", "-q", "origin", "main")
    _git(main, "fetch", "-q", "origin", "main")

    def verify():
        return local_main.verify_preview("agent/feature", head, base, wt, number=12)

    assert not verify().ok
    assert not local_main.integrate_branch("agent/feature", wt, expected_head=old).ok
    res = local_main.integrate_branch("agent/feature", wt, expected_head=head)
    assert res.ok, res.message
    assert (main / "keep.txt").read_text() == "keep this preview"
    assert (main / "upstream.txt").read_text() == "new main"
    assert not verify().ok  # Ancestry by itself is insufficient.
    local_main.record_evidence(wt, "agent/feature", head, base=base, number=12, tip=res.main_sha)
    assert verify().ok, verify().message
    assert not local_main.verify_preview("agent/feature", head, old, wt, number=12).ok
    assert not local_main.verify_preview("agent/feature", head, base, wt, number=13).ok
    (main / "shared.txt").write_text("person's unstaged edit")
    assert not verify().ok
    assert (main / "shared.txt").read_text() == "person's unstaged edit"
    _git(main, "checkout", "--", "shared.txt")
    later = _make_worktree(main, "agent/reverted")
    _git(later, "merge", "--ff-only", "main")
    _commit_file(later, "feature.txt", "replaced", "overwrite after preview")
    assert local_main.integrate_branch("agent/reverted", later).ok
    assert not verify().ok
    _commit_file(wt, "new.txt", "new head", "later change")
    assert not verify().ok


def test_blocked_preview_cannot_create_an_approval_record(env_repo):
    _, main = env_repo
    wt = _make_worktree(main, "agent/blocked")
    head = _commit_file(wt, "test.txt", "feature", "change")
    base = _git(main, "rev-parse", "HEAD").stdout.strip()
    local_main.record_evidence(wt, "agent/blocked", head)
    (main / "shared.txt").write_text("work in progress")
    result = local_main.integrate_branch("agent/blocked", wt, expected_head=head)
    assert not result.ok
    assert not local_main.verify_preview("agent/blocked", head, base, wt, number=1).ok
    assert _git(main, "rev-parse", "HEAD").stdout.strip() == base
    assert (main / "shared.txt").read_text() == "work in progress"


def test_additive_preview_preserves_live_settings_and_refuses_overlap(env_repo):
    remote, main = env_repo
    pusher = main.parent / "upstream"
    _git(main.parent, "clone", "-q", str(remote), str(pusher))
    _configure(pusher)
    path = local_main.SETTINGS_BASELINE
    base = _commit_file(pusher, path, "baseline", "seed settings")
    _git(pusher, "push", "-q", "origin", "main")
    _git(main, "pull", "--ff-only")
    wt = _make_worktree(main, "agent/preview")
    head = _commit_file(wt, "feature.txt", "tested change", "feature")
    settings = main / path
    original = b"live preferences\r\n"
    settings.write_bytes(original)
    stamp = settings.stat().st_mtime_ns
    result = local_main.integrate_branch("agent/preview", wt, expected_head=head)
    assert result.ok, result.message
    assert settings.read_bytes() == original and settings.stat().st_mtime_ns == stamp
    assert _git(main, "show", f"HEAD:{path}").stdout == "baseline"
    assert local_main.check_tree("agent/preview", head, base, wt).ok
    # A reset-based rebuild still refuses a dirty checkout.
    assert not local_main.sync_local_main(wt).ok
    _git(main, "add", path)
    assert not local_main.check_tree("agent/preview", head, base, wt).ok
    _git(main, "restore", "--staged", path)
    conflict = _commit_file(wt, path, "changed upstream", "edit baseline")
    assert not local_main.integrate_branch("agent/preview", wt, expected_head=conflict).ok
    assert settings.read_bytes() == original
    assert not local_main.sync_local_main(wt, merged_sha=conflict).ok
    squash = _commit_file(pusher, "feature.txt", "tested change", "squash")
    _git(pusher, "push", "-q", "origin", "main")
    _git(main, "fetch", "-q", "origin", "main")
    synced = local_main.sync_local_main(wt, merged_sha=squash, drop_branches={"agent/preview"})
    assert synced.ok and not synced.active_branches
    assert _git(main, "merge-base", "--is-ancestor", squash, "main").returncode == 0
    assert settings.read_bytes() == original and settings.stat().st_mtime_ns == stamp
