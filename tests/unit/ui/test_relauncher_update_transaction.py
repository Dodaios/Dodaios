"""Post-exit update transaction coverage for the detached relauncher."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.desktop_shell import relauncher


def _write_pending(root: Path) -> tuple[str, str]:
    previous = "a" * 40
    target = "b" * 40
    (root / relauncher.PENDING_UPDATE_FILENAME).write_text(
        json.dumps(
            {
                "schema": 1,
                "previous_revision": previous,
                "target_revision": target,
                "profile": "full",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return previous, target


def _managed_root(root: Path) -> tuple[str, str]:
    (root / ".git").mkdir()
    (root / relauncher.MANAGED_MARKER).write_text("{}\n", encoding="utf-8")
    return _write_pending(root)


def test_pending_manifest_validation_is_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / relauncher.PENDING_UPDATE_FILENAME
    path.write_text('{"schema": 1, "target_revision": "main"}\n', encoding="utf-8")
    assert relauncher._read_pending_update(tmp_path) is None

    previous, target = _write_pending(tmp_path)
    payload = relauncher._read_pending_update(tmp_path)
    assert payload is not None
    assert payload["previous_revision"] == previous
    assert payload["target_revision"] == target


@pytest.mark.parametrize(
    ("profile", "flag"),
    (("full", "--with-desktop"), ("headless", "--headless")),
)
def test_installer_command_preserves_managed_profile(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    flag: str,
) -> None:
    monkeypatch.setattr(relauncher, "_managed_python", lambda _root: "python")
    command = relauncher._installer_command(tmp_path, profile)
    assert command[-1] == flag
    assert "--no-launch" in command


def test_ui_bundle_requires_a_tracked_javascript_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dist = tmp_path / "dodaios" / "ui" / "web" / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text(
        '<script type="module" src="/assets/app.js"></script>'
        '<link rel="stylesheet" href="/assets/app.css">',
        encoding="utf-8",
    )
    (assets / "app.js").write_text("export {};\n", encoding="utf-8")
    (assets / "app.css").write_text("body {}\n", encoding="utf-8")
    tracked: list[list[str]] = []

    def _tracked(cmd, *, root, timeout):
        tracked.append(cmd)
        return 0

    monkeypatch.setattr(relauncher, "_run_update_command", _tracked)
    assert relauncher._ui_bundle_ready(tmp_path) is True
    assert len(tracked) == 3

    (assets / "app.js").unlink()
    assert relauncher._ui_bundle_ready(tmp_path) is False


def test_successful_update_runs_full_installer_after_target_reset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    previous, target = _managed_root(tmp_path)
    calls: list[list[str]] = []

    def _run(cmd, *, root, timeout):
        calls.append(cmd)
        return 0

    monkeypatch.setattr(relauncher, "_run_update_command", _run)
    monkeypatch.setattr(relauncher, "_ui_bundle_ready", lambda _root: True)
    monkeypatch.setattr(
        relauncher,
        "_installer_command",
        lambda _root, profile: ["installer", profile],
    )

    assert relauncher.finalize_pending_update(tmp_path) is True
    assert calls == [
        ["git", "reset", "--hard", target],
        ["installer", "full"],
    ]
    assert not (tmp_path / relauncher.PENDING_UPDATE_FILENAME).exists()
    result = json.loads(
        (tmp_path / relauncher.UPDATE_RESULT_FILENAME).read_text(encoding="utf-8")
    )
    assert result["ok"] is True
    assert result["rolled_back"] is False
    assert result["previous_revision"] == previous


def test_failed_target_install_rolls_back_and_repairs_previous_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    previous, target = _managed_root(tmp_path)
    calls: list[list[str]] = []

    def _run(cmd, *, root, timeout):
        calls.append(cmd)
        if cmd == ["installer", "full"] and calls.count(cmd) == 1:
            return 1
        return 0

    monkeypatch.setattr(relauncher, "_run_update_command", _run)
    monkeypatch.setattr(relauncher, "_ui_bundle_ready", lambda _root: True)
    monkeypatch.setattr(
        relauncher,
        "_installer_command",
        lambda _root, profile: ["installer", profile],
    )

    assert relauncher.finalize_pending_update(tmp_path) is False
    assert calls == [
        ["git", "reset", "--hard", target],
        ["installer", "full"],
        ["git", "reset", "--hard", previous],
        ["installer", "full"],
    ]
    result = json.loads(
        (tmp_path / relauncher.UPDATE_RESULT_FILENAME).read_text(encoding="utf-8")
    )
    assert result["ok"] is False
    assert result["rolled_back"] is True


def test_relauncher_finalizes_before_spawning_new_app(tmp_path: Path) -> None:
    order: list[str] = []

    def _spawn(_cmd, **_kwargs):
        order.append("spawn")
        return SimpleNamespace(pid=99)

    rc = relauncher.main(
        ["42", str(tmp_path)],
        _wait=lambda _pid, **_kwargs: True,
        _spawn=_spawn,
        _sleep=lambda _seconds: None,
        _alive=lambda pid: pid == 42,
        _settled=lambda *_args, **_kwargs: True,
        _finalize_update=lambda _cwd: order.append("finalize") or True,
    )

    assert rc == 0
    assert order == ["finalize", "spawn"]


# ---------------------------------------------------------------------------
# Pre-update user-state snapshot (belt-and-suspenders against tree wipes).
# ---------------------------------------------------------------------------


def _seed_user_state(root: Path) -> None:
    (root / "jarvis.toml").write_text("[brain]\n", encoding="utf-8")
    (root / ".env").write_text("GROQ_API_KEY=gsk-x\n", encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "credentials.json").write_text("{}", encoding="utf-8")
    vault = root / "wiki" / "obsidian-vault"
    vault.mkdir(parents=True)
    (vault / "Home.md").write_text("# Home\n", encoding="utf-8")


def test_snapshot_user_state_saves_precious_items_outside_the_checkout(
    tmp_path: Path,
) -> None:
    root = tmp_path / "install"
    root.mkdir()
    _seed_user_state(root)

    target = relauncher.snapshot_user_state(root)

    assert target is not None
    assert not target.is_relative_to(root), (
        "the snapshot must live OUTSIDE the checkout so a tree wipe cannot "
        "take it down too"
    )
    assert (target / "jarvis.toml").is_file()
    assert (target / ".env").is_file()
    assert (target / "data" / "credentials.json").is_file()
    assert (target / "wiki" / "obsidian-vault" / "Home.md").is_file()


def test_snapshot_user_state_returns_none_when_nothing_to_save(
    tmp_path: Path,
) -> None:
    root = tmp_path / "install"
    root.mkdir()
    assert relauncher.snapshot_user_state(root) is None


def test_snapshot_user_state_prunes_to_the_newest_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "install"
    root.mkdir()
    _seed_user_state(root)

    stamps = iter(["20260101-000001", "20260101-000002", "20260101-000003",
                   "20260101-000004", "20260101-000005"])
    monkeypatch.setattr(relauncher.time, "strftime", lambda _fmt: next(stamps))
    for _ in range(5):
        assert relauncher.snapshot_user_state(root) is not None

    base = root.parent / (root.name + ".pre-update-state")
    kept = sorted(p.name for p in base.iterdir())
    assert kept == ["20260101-000003", "20260101-000004", "20260101-000005"]


def test_finalize_pending_update_snapshots_before_touching_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _managed_root(tmp_path)
    _seed_user_state(tmp_path)
    order: list[str] = []

    def _fake_snapshot(root: Path) -> None:
        order.append("snapshot")

    def _fake_run(cmd: list[str], **_kw: object) -> int:
        order.append(" ".join(cmd[:3]))
        return 1  # first git command fails -> update aborts after snapshot

    monkeypatch.setattr(relauncher, "snapshot_user_state", _fake_snapshot)
    monkeypatch.setattr(relauncher, "_run_update_command", _fake_run)

    relauncher.finalize_pending_update(tmp_path)

    assert order, "the update must have attempted at least one step"
    assert order[0] == "snapshot", (
        "the user-state snapshot must run before the first git command"
    )


def test_finalize_writes_a_transcript_of_every_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The app is closed during finalize: the transcript is the only record."""
    root = tmp_path / "checkout"
    root.mkdir()
    previous, target = _managed_root(root)
    log_path = tmp_path / "logs" / relauncher.UPDATE_LOG_FILE_NAME
    log_path.parent.mkdir()
    log_path.write_text("older run\n", encoding="utf-8")
    monkeypatch.setattr(relauncher, "update_log_path", lambda: log_path)
    monkeypatch.setattr(relauncher, "_ui_bundle_ready", lambda _root: True)
    monkeypatch.setattr(relauncher, "snapshot_user_state", lambda _root: None)
    script = "import sys; print('installer says hi'); sys.exit(3)"
    monkeypatch.setattr(
        relauncher,
        "_installer_command",
        lambda _root, _profile: [relauncher.sys.executable, "-c", script],
    )
    real_run = relauncher._run_update_command

    def _run(cmd, *, root, timeout):
        if cmd[0] == "git":
            return real_run([relauncher.sys.executable, "-c", "pass"], root=root, timeout=timeout)
        return real_run(cmd, root=root, timeout=timeout)

    monkeypatch.setattr(relauncher, "_run_update_command", _run)

    assert relauncher.finalize_pending_update(root) is False

    text = log_path.read_text(encoding="utf-8")
    assert f"installing {target} over {previous}" in text
    assert "installer says hi" in text
    assert "[exit 3]" in text
    assert "the new release's installer failed" in text
    assert f"rolling back to {previous}" in text
    # The previous transcript is kept, and nothing leaks past the finalize.
    assert (log_path.parent / (log_path.name + ".1")).read_text(encoding="utf-8") == "older run\n"
    assert relauncher._update_log_path is None


def test_run_update_command_without_transcript_discards_output(tmp_path: Path) -> None:
    assert relauncher._update_log_path is None
    code = relauncher._run_update_command(
        [relauncher.sys.executable, "-c", "print('x')"], root=tmp_path, timeout=30.0
    )
    assert code == 0


def test_an_update_child_does_not_see_what_the_first_install_verified(
    tmp_path: Path, monkeypatch
) -> None:
    """The new release has another lockfile and another commit; its installer would refuse."""
    for name in ("JARVIS_PAYLOAD_COMMIT", "JARVIS_AUTHENTICATED_REQUIREMENTS"):
        monkeypatch.setenv(name, "of the first install")
    script = "import os, sys; sys.exit('of the first install' in os.environ.values())"
    command = [relauncher.sys.executable, "-c", script]
    assert relauncher._run_update_command(command, root=tmp_path, timeout=30.0) == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_snapshot_is_never_open_to_another_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also while it is copied, after a copy that failed, and beside older snapshots."""
    root = tmp_path / "install"
    root.mkdir()
    _seed_user_state(root)
    base = tmp_path / "install.pre-update-state"
    base.mkdir(mode=0o755)
    entered: list[bool] = []

    def broken_copy(_src: object, dst: str | Path, **_kw: object) -> None:
        Path(dst).write_text("half a key", encoding="utf-8")
        entered.append(bool(base.stat().st_mode & 0o077))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", broken_copy)
    relauncher.snapshot_user_state(root)

    assert entered and not any(entered)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_a_forgotten_update_never_replaces_a_newer_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],  # noqa: S607
            cwd=tmp_path, check=True, capture_output=True, encoding="utf-8",
            creationflags=NO_WINDOW_CREATIONFLAGS,
        ).stdout.strip()

    git("init", "-q")
    revisions = []
    for version in ("1.0.0", "1.0.1", "1.0.2"):
        (tmp_path / "version").write_text(version, "utf-8")
        git("add", "version")
        git("commit", "-qm", version)
        revisions.append(git("rev-parse", "HEAD"))
    previous, staged, installed = revisions
    (tmp_path / relauncher.MANAGED_MARKER).write_text("{}\n", "utf-8")
    monkeypatch.setattr(relauncher, "update_log_path", lambda: None)
    monkeypatch.setattr(relauncher, "_ui_bundle_ready", lambda _root: True)
    monkeypatch.setattr(relauncher, "_installer_command", lambda *_a: ["git", "version"])

    def finalize() -> str:
        pending = {"schema": 1, "previous_revision": previous, "target_revision": staged,
                   "profile": "headless"}  # fmt: skip
        (tmp_path / relauncher.PENDING_UPDATE_FILENAME).write_text(json.dumps(pending), "utf-8")
        relauncher.finalize_pending_update(tmp_path)
        assert not (tmp_path / relauncher.PENDING_UPDATE_FILENAME).exists()
        return git("rev-parse", "HEAD")

    # The one-line installer brought the newer release after "Update" was clicked.
    assert finalize() == installed
    # Control: with the release it was staged on, the update still installs.
    git("reset", "-q", "--hard", previous)
    assert finalize() == staged
