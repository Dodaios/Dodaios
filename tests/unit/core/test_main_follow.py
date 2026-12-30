"""Following main: fetch, fast-forward, rebuild, restart when idle — against a real git."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from dodaios.core import main_follow
from dodaios.core.git_safe import person_git_prefix
from dodaios.core.main_follow import DIST, GitProcess, MainFollower, git_works_in

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture(autouse=True)
def _identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # Long temp folders on Windows overflow MAX_PATH inside a bare repo's objects.
    # The real repository ignores compiled modules (.gitignore); these bare-bones
    # checkouts get the same rule, so the modules an update compiles ahead are
    # not read as leftovers of it.
    (tmp_path / "gitignore").write_text("__pycache__/\n", encoding="utf-8")
    (tmp_path / "gitconfig").write_text(
        f"[core]\n\tlongpaths = true\n\texcludesFile = {(tmp_path / 'gitignore').as_posix()}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, encoding="utf-8"
    ).stdout.strip()


def _write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, Path]:
    """(the app's checkout on main, a second clone that lands new work on origin)."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    app = tmp_path / "app"
    _git(tmp_path, "clone", "-q", str(remote), str(app))
    _write(app, "dodaios/core/a.py", "A = 1\n")
    _write(app, f"{DIST}/index.html", "<html>v1</html>\n")
    _write(app, "README.md", "readme\n")
    _git(app, "add", ".")
    _git(app, "commit", "-q", "-m", "first")
    _git(app, "push", "-q", "-u", "origin", "main")
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(remote), str(other))
    return app, other


def _land(other: Path, files: dict[str, str], subject: str) -> None:
    for rel, text in files.items():
        _write(other, rel, text)
    _git(other, "add", ".")
    _git(other, "commit", "-q", "-m", subject)
    _git(other, "push", "-q")


class Recorder:
    def __init__(self, idle: bool = True) -> None:
        self.idle = idle
        self.restarts = 0
        self.builds: list[bool] = []

    def follower(
        self,
        root: Path,
        *,
        enabled: bool = True,
        processes: Callable[[], Iterable[GitProcess] | None] = lambda: None,
    ) -> MainFollower:
        # By default the running processes cannot be told, so no lock is ever
        # removed on its own; the tests about that pass a lister of their own.
        follower = MainFollower(
            root,
            enabled=lambda: enabled,
            idle=lambda: self.idle,
            restart=self._restart,
            processes=processes,
        )

        def build(*, npm_install: bool) -> bool:
            self.builds.append(npm_install)
            return True

        follower._build = build  # type: ignore[method-assign]
        return follower

    def _restart(self) -> bool:
        self.restarts += 1
        return True


def test_does_nothing_unless_enabled(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    status = Recorder().follower(app, enabled=False).tick()
    assert not status.enabled and not status.eligible
    assert (app / "dodaios/core/a.py").read_text(encoding="utf-8") == "A = 1\n"


def test_a_branch_other_than_main_is_never_moved(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _git(app, "switch", "-q", "-c", "feature")
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    status = Recorder().follower(app).tick()
    assert not status.eligible and "feature" in status.reason
    assert _git(app, "rev-parse", "--abbrev-ref", "HEAD") == "feature"


def test_fast_forwards_and_restarts_for_python_once_idle(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    recorder = Recorder(idle=False)
    follower = recorder.follower(app)
    status = follower.tick()
    assert (app / "dodaios/core/a.py").read_text(encoding="utf-8") == "A = 2\n"
    assert status.last_subject == "feat: two" and status.restart_pending
    assert recorder.restarts == 0 and recorder.builds == []
    # Busy: the restart waits. Idle: the next round restarts.
    follower.tick()
    assert recorder.restarts == 0
    recorder.idle = True
    follower.tick()
    assert recorder.restarts == 1 and not follower.status.restart_pending


def test_a_frontend_change_rebuilds_and_a_local_bundle_never_blocks(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    _write(app, f"{DIST}/index.html", "<html>local build</html>\n")
    _write(app, f"{DIST}/assets/leftover.js", "old\n")
    _land(
        other,
        {
            "dodaios/ui/web/frontend/src/App.tsx": "export {};\n",
            "dodaios/ui/web/frontend/package-lock.json": "{}\n",
            f"{DIST}/index.html": "<html>v2</html>\n",
        },
        "feat(ui): new view",
    )
    recorder = Recorder()
    status = recorder.follower(app).tick()
    assert status.reason == "" and status.blocked_by == []
    assert (app / f"{DIST}/index.html").read_text(encoding="utf-8") == "<html>v2</html>\n"
    assert not (app / f"{DIST}/assets/leftover.js").exists()
    assert recorder.builds == [True]
    assert not status.restart_pending and recorder.restarts == 0


def test_a_local_edit_the_update_would_overwrite_blocks_it(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _write(app, "README.md", "my local notes\n")
    _land(other, {"README.md": "new readme\n"}, "docs: readme")
    head = _git(app, "rev-parse", "HEAD")
    status = Recorder().follower(app).tick()
    assert _git(app, "rev-parse", "HEAD") == head
    assert status.blocked_by == ["README.md"] and "README.md" in status.reason
    assert (app / "README.md").read_text(encoding="utf-8") == "my local notes\n"


def test_an_unrelated_local_edit_rides_along(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _write(app, "README.md", "my local notes\n")
    _land(other, {"dodaios/core/b.py": "B = 1\n"}, "feat: b")
    status = Recorder().follower(app).tick()
    assert (app / "dodaios/core/b.py").exists() and status.blocked_by == []
    assert (app / "README.md").read_text(encoding="utf-8") == "my local notes\n"


def test_local_commits_on_main_are_left_alone(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _write(app, "local.txt", "x\n")
    _git(app, "add", ".")
    _git(app, "commit", "-q", "-m", "local only")
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    head = _git(app, "rev-parse", "HEAD")
    status = Recorder().follower(app).tick()
    assert _git(app, "rev-parse", "HEAD") == head
    assert "Local main has commits" in status.reason


def test_a_checkout_inside_another_is_not_followed(setup: tuple[Path, Path]) -> None:
    app, _ = setup
    status = Recorder().follower(app / "dodaios").tick()
    assert not status.eligible


def test_only_the_instance_with_ambient_duties_starts_one(monkeypatch: pytest.MonkeyPatch) -> None:
    class Dev:
        owns_ambient_duties = False

    monkeypatch.setattr(main_follow, "_follower", None)
    monkeypatch.setattr("dodaios.core.instance.current_instance", lambda: Dev())
    started = main_follow.start_follower(
        enabled=lambda: True, idle=lambda: True, restart=lambda: True
    )
    assert started is None and main_follow.get_follower() is None


def test_python_outside_the_app_needs_no_restart(setup: tuple[Path, Path]) -> None:
    app, other = setup
    _land(other, {"tests/test_x.py": "def test_x():\n    pass\n"}, "test: x")
    recorder = Recorder()
    status = recorder.follower(app).tick()
    assert (app / "tests/test_x.py").exists()
    assert not status.restart_pending and recorder.restarts == 0


def test_a_git_lock_waits_and_only_an_old_one_is_offered_for_removal(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    _land(other, {"jarvis_extra.txt": "x\n"}, "chore: extra")
    lock = app / ".git" / "index.lock"
    lock.write_bytes(b"")
    follower = Recorder().follower(app)

    status = follower.tick()
    assert status.lock_since and not status.lock_stale
    assert "Another git command" in status.reason
    assert not follower.clear_stale_lock() and lock.exists()

    old = time.time() - main_follow.STALE_LOCK_S - 60
    os.utime(lock, (old, old))
    status = follower.tick()
    assert status.lock_stale and "stopped command" in status.reason
    assert not (app / "jarvis_extra.txt").exists()

    assert follower.clear_stale_lock() and not lock.exists()
    status = follower.tick()
    assert (app / "jarvis_extra.txt").exists()
    assert status.lock_since == 0 and status.reason == ""


# ------------------------------------------------------------------ killed git commands


def _age(path: Path) -> None:
    old = time.time() - main_follow.STALE_LOCK_S - 60
    os.utime(path, (old, old))


def test_writing_git_commands_get_the_long_timeout_and_reads_take_no_lock(
    setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, other = setup
    _write(app, f"{DIST}/index.html", "<html>local build</html>\n")
    _land(other, {f"{DIST}/index.html": "<html>v2</html>\n"}, "build(ui): bundle")
    calls: list[tuple[list[str], float, bool]] = []
    real_run = main_follow._run

    def recording(args: list[str], cwd: Path, **kwargs: object) -> subprocess.CompletedProcess:
        timeout = kwargs.get("timeout", main_follow._GIT_TIMEOUT_S)
        calls.append((args, float(timeout), bool(kwargs.get("read_only", False))))  # type: ignore[arg-type]
        return real_run(args, cwd, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(main_follow, "_run", recording)
    status = Recorder().follower(app).tick()
    assert status.reason == "" and status.head == status.remote

    prefix = person_git_prefix(hooks=False)

    def verb(args: list[str]) -> str:
        return args[len(prefix)] if args[: len(prefix)] == prefix else args[0]

    writes = {verb(args) for args, _, read_only in calls if not read_only}
    assert writes == {"checkout", "clean", "merge"}
    for args, timeout, read_only in calls:
        if verb(args) in writes:
            assert timeout == main_follow.GIT_WRITE_TIMEOUT_S >= 30 * 60, args
            assert not read_only
        else:
            assert read_only and timeout <= 120, args


def test_a_timeout_or_a_missing_program_is_a_failed_result_not_an_exception(
    tmp_path: Path,
) -> None:
    slow = main_follow._run(
        [sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, timeout=0.5
    )
    assert slow.returncode != 0 and "timed out" in slow.stderr
    missing = main_follow._run(["dodaios-no-such-program-xyz"], tmp_path)
    assert missing.returncode != 0


def test_which_git_processes_count_as_working_in_the_checkout(tmp_path: Path) -> None:
    root = tmp_path / "app"
    elsewhere = str(tmp_path / "other")
    assert git_works_in(root, []) is False
    assert git_works_in(root, [GitProcess("git.exe", elsewhere, ["git", "status"])]) is False
    assert git_works_in(root, [GitProcess("git.exe", str(root / "sub"), ["git"])]) is True
    assert git_works_in(root, [GitProcess("git", elsewhere, ["git", "-C", str(root)])]) is True
    # Nothing can be read about it: it might be working here.
    assert git_works_in(root, [GitProcess("git.exe", None, None)]) is None
    assert git_works_in(root, [GitProcess("git.exe", None, ["git", "status"])]) is None
    assert git_works_in(root, None) is None
    # One that is known to work here answers, whatever else is unreadable.
    both = [GitProcess("git.exe", None, None), GitProcess("git.exe", str(root), ["git"])]
    assert git_works_in(root, both) is True


def test_a_stale_lock_no_git_process_holds_is_removed_by_itself(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    _land(other, {"jarvis_extra.txt": "x\n"}, "chore: extra")
    lock = app / ".git" / "index.lock"
    lock.write_bytes(b"")
    _age(lock)
    status = Recorder().follower(app, processes=lambda: []).tick()
    assert not lock.exists() and (app / "jarvis_extra.txt").exists()
    assert status.lock_since == 0 and not status.lock_stale and status.reason == ""


def test_a_young_lock_is_never_removed_even_with_no_git_running(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    _land(other, {"jarvis_extra.txt": "x\n"}, "chore: extra")
    lock = app / ".git" / "index.lock"
    lock.write_bytes(b"")
    status = Recorder().follower(app, processes=lambda: []).tick()
    assert lock.exists() and not (app / "jarvis_extra.txt").exists()
    assert "Another git command" in status.reason


@pytest.mark.parametrize(
    "seen",
    [
        pytest.param(lambda root: [GitProcess("git.exe", str(root), ["git", "merge"])], id="cwd"),
        pytest.param(
            lambda root: [GitProcess("git.exe", str(root.parent), ["git", "-C", str(root)])],
            id="dash-C",
        ),
        pytest.param(lambda root: [GitProcess("git.exe", None, None)], id="unreadable"),
        pytest.param(lambda root: None, id="cannot-list"),
    ],
)
def test_a_stale_lock_stays_while_a_git_process_may_work_in_the_checkout(
    setup: tuple[Path, Path], seen: Callable[[Path], list[GitProcess] | None]
) -> None:
    app, other = setup
    _land(other, {"jarvis_extra.txt": "x\n"}, "chore: extra")
    lock = app / ".git" / "index.lock"
    lock.write_bytes(b"")
    _age(lock)
    status = Recorder().follower(app, processes=lambda: seen(app)).tick()
    assert lock.exists() and not (app / "jarvis_extra.txt").exists()
    assert status.lock_stale and "stopped command" in status.reason


def _interrupted(app: Path, other: Path, readme: str) -> None:
    """origin/main moves on; a killed fast-forward already wrote some of its files."""
    _land(
        other,
        {
            "README.md": "new readme\n",
            "dodaios/core/new.py": "N = 1\n",
            "dodaios/core/a.py": "A = 2\n",
        },
        "feat: three files",
    )
    _write(app, "README.md", readme)
    _write(app, "dodaios/core/new.py", "N = 1\n")
    lock = app / ".git" / "index.lock"
    lock.write_bytes(b"")
    _age(lock)


def test_an_interrupted_fast_forward_is_finished_when_its_leftovers_match_origin(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    _interrupted(app, other, readme="new readme\n")
    status = Recorder().follower(app, processes=lambda: []).tick()
    assert _git(app, "rev-parse", "HEAD") == _git(app, "rev-parse", "origin/main")
    assert status.reason == "" and status.blocked_by == []
    assert (app / "dodaios/core/a.py").read_text(encoding="utf-8") == "A = 2\n"
    assert _git(app, "status", "--porcelain") == ""


def test_an_interrupted_fast_forward_with_one_real_edit_is_left_alone(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    _interrupted(app, other, readme="my own notes\n")
    head = _git(app, "rev-parse", "HEAD")
    status = Recorder().follower(app, processes=lambda: []).tick()
    assert _git(app, "rev-parse", "HEAD") == head
    assert sorted(status.blocked_by) == ["README.md", "dodaios/core/new.py"]
    assert (app / "README.md").read_text(encoding="utf-8") == "my own notes\n"
    assert (app / "dodaios/core/new.py").read_text(encoding="utf-8") == "N = 1\n"
    assert (app / "dodaios/core/a.py").read_text(encoding="utf-8") == "A = 1\n"


# ------------------------------------------------------------------ the bundle build


def _npm_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, str]]]:
    """Record what the follower asks npm to do; git still runs for real."""
    calls: list[tuple[list[str], dict[str, str]]] = []
    real = main_follow._run

    def fake(args: list[str], cwd: Path, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if args and args[0] == "npm-under-test":
            calls.append((args[1:], dict(kwargs.get("extra_env") or {})))  # type: ignore[call-overload]
            return subprocess.CompletedProcess(args, 0, "", "")
        return real(args, cwd, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(main_follow, "_run", fake)
    return calls


def _frontend(app: Path, scripts: str) -> MainFollower:
    frontend = f"{main_follow.FRONTEND}"
    _write(app, f"{frontend}/package.json", '{"scripts": {' + scripts + "}}\n")
    _write(app, f"{frontend}/src/App.tsx", "export {};\n")
    _write(app, ".gitignore", "node_modules/\n")
    (app / frontend / "node_modules").mkdir(parents=True)
    _git(app, "add", ".")
    _git(app, "commit", "-q", "-m", "frontend")
    return MainFollower(
        app, enabled=lambda: True, idle=lambda: True, restart=lambda: True, npm="npm-under-test"
    )


_BOTH = '"build": "tsc -b && vite build", "bundle": "vite build"'


def test_checked_source_is_bundled_without_a_second_type_check(
    setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsc held 2.3 GB beside the running app on every update, for a known answer."""
    app, _other = setup
    follower = _frontend(app, _BOTH)
    calls = _npm_calls(monkeypatch)
    assert follower._build(npm_install=False)
    assert calls == [(["run", "bundle"], {main_follow.SOURCE_CHECKED_ENV: "1"})]


def test_a_local_frontend_edit_gets_the_full_checked_build(
    setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _other = setup
    follower = _frontend(app, _BOTH)
    _write(app, f"{main_follow.FRONTEND}/src/App.tsx", "export const edited = 1;\n")
    calls = _npm_calls(monkeypatch)
    assert follower._build(npm_install=False)
    assert calls == [(["run", "build"], {})]


def test_an_untracked_frontend_file_gets_the_full_checked_build(
    setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _other = setup
    follower = _frontend(app, _BOTH)
    _write(app, f"{main_follow.FRONTEND}/src/Half.tsx", "export const x = Missing;\n")
    calls = _npm_calls(monkeypatch)
    assert follower._build(npm_install=False)
    assert calls == [(["run", "build"], {})]


def test_a_package_without_the_bundle_script_builds_as_before(
    setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _other = setup
    follower = _frontend(app, '"build": "tsc -b && vite build"')
    calls = _npm_calls(monkeypatch)
    assert follower._build(npm_install=False)
    assert calls == [(["run", "build"], {})]


# ------------------------------------------------------------------ moved by somebody else


def test_a_checkout_moved_by_somebody_else_is_rebuilt_and_restarted(
    setup: tuple[Path, Path],
) -> None:
    """An agent's done gate fast-forwards the checkout; the app kept the old code and bundle."""
    app, other = setup
    recorder = Recorder()
    follower = recorder.follower(app)
    follower.tick()  # the commit this process started from
    _land(
        other,
        {
            "dodaios/core/a.py": "A = 2\n",
            "dodaios/ui/web/frontend/src/App.tsx": "export {};\n",
        },
        "feat: both halves",
    )
    _git(app, "pull", "-q", "--ff-only")  # not the follower

    status = follower.tick()

    assert recorder.builds == [False]
    assert recorder.restarts == 1 and not status.restart_pending
    assert status.reason == ""


def test_bar_shell_change_waits_for_idle_without_rebuilding_the_frontend(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    recorder = Recorder(idle=False)
    follower = recorder.follower(app)
    follower.tick()
    _land(other, {"dodaios/ui/electron_shell/bar_chat.js": "void 0;\n"}, "change bar window")
    _git(app, "pull", "-q", "--ff-only")
    status = follower.tick()
    assert status.restart_pending and recorder.restarts == 0 and recorder.builds == []
    recorder.idle = True
    follower.tick()
    assert recorder.restarts == 1 and not status.restart_pending


def test_an_outside_move_waits_for_idle_and_is_handled_once(setup: tuple[Path, Path]) -> None:
    app, other = setup
    recorder = Recorder(idle=False)
    follower = recorder.follower(app)
    follower.tick()
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    _git(app, "pull", "-q", "--ff-only")

    status = follower.tick()
    assert status.restart_pending and recorder.restarts == 0 and recorder.builds == []
    follower.tick()
    assert recorder.restarts == 0  # still busy: nothing is repeated, nothing is lost

    recorder.idle = True
    follower.tick()
    assert recorder.restarts == 1


def test_an_outside_move_of_files_the_app_never_loads_changes_nothing(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    recorder = Recorder()
    follower = recorder.follower(app)
    follower.tick()
    _land(other, {"docs/x.md": "x\n", "tests/test_x.py": "X = 1\n"}, "docs: x")
    _git(app, "pull", "-q", "--ff-only")
    status = follower.tick()
    assert recorder.builds == [] and recorder.restarts == 0 and not status.restart_pending


def test_a_changed_package_file_registers_the_plugins_again(
    setup: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """New entry points (tools) are only seen after the checkout is installed again."""
    from dodaios.core import main_follow

    app, other = setup
    pip_calls: list[list[str]] = []
    real_run = main_follow._run

    def fake_run(args, cwd, **kwargs):
        if args[1:3] == ["-m", "pip"]:
            pip_calls.append(list(args[3:]))
            return subprocess.CompletedProcess(args, 0, "", "")
        return real_run(args, cwd, **kwargs)

    monkeypatch.setattr(main_follow, "_run", fake_run)
    _land(other, {"requirements.txt": "x==1\n"}, "build: requirements only")
    Recorder().follower(app).tick()
    assert pip_calls == [["install", "--quiet", "-r", "requirements.txt"]]
    pip_calls.clear()
    _land(other, {"pyproject.toml": "[project]\nname='x'\n"}, "feat: a new tool")
    status = Recorder(idle=False).follower(app).tick()
    assert pip_calls == [
        ["install", "--quiet", "-r", "requirements.txt"],
        ["install", "--quiet", "-r", "install/requirements-bootstrap.txt"],
        ["install", "--quiet", "--no-deps", "--no-build-isolation", "-e", "."],
    ]
    assert status.restart_pending


def _spaced(app: Path, recorder: Recorder, clock: list[float], gap_s: float) -> MainFollower:
    """A follower of ``app`` that spaces its restarts by ``gap_s`` on a clock the test moves."""
    return MainFollower(
        app,
        enabled=lambda: True,
        idle=lambda: recorder.idle,
        restart=recorder._restart,
        processes=lambda: None,
        restart_gap_s=lambda: gap_s,
        clock=lambda: clock[0],
    )


def test_merges_inside_the_gap_are_fetched_and_loaded_by_one_restart(
    setup: tuple[Path, Path],
) -> None:
    """Nine to sixteen restarts a day came from one restart per merge (2026-12-15)."""
    app, other = setup
    recorder = Recorder()
    clock = [1_000.0]
    follower = _spaced(app, recorder, clock, gap_s=1800.0)

    for n, minute in enumerate((2, 9, 21), start=2):
        clock[0] = 1_000.0 + minute * 60
        _land(other, {"dodaios/core/a.py": f"A = {n}\n"}, f"feat: {n}")
        status = follower.tick()
        # The code is on disk at once; the restart is held.
        assert status.last_subject == f"feat: {n}" and status.head == status.remote
        assert status.restart_pending and recorder.restarts == 0
        assert status.restart_not_before > 0

    clock[0] = 1_000.0 + 29 * 60
    follower.tick()
    assert recorder.restarts == 0

    clock[0] = 1_000.0 + 30 * 60
    status = follower.tick()
    assert recorder.restarts == 1 and not status.restart_pending
    assert status.restart_not_before == 0.0


def test_a_restart_past_the_gap_still_waits_until_nothing_would_be_lost(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    recorder = Recorder(idle=False)
    clock = [0.0]
    follower = _spaced(app, recorder, clock, gap_s=600.0)
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    clock[0] = 900.0
    status = follower.tick()
    assert status.restart_pending and recorder.restarts == 0
    assert status.restart_not_before == 0.0  # held by the running work, not by the gap
    recorder.idle = True
    follower.tick()
    assert recorder.restarts == 1


def test_a_gap_of_zero_or_one_that_cannot_be_read_restarts_at_once(
    setup: tuple[Path, Path],
) -> None:
    app, other = setup
    recorder = Recorder()
    clock = [0.0]
    _land(other, {"dodaios/core/a.py": "A = 2\n"}, "feat: two")
    _spaced(app, recorder, clock, gap_s=0.0).tick()
    assert recorder.restarts == 1

    def unreadable() -> float:
        raise OSError("the configuration is being written")

    _land(other, {"dodaios/core/a.py": "A = 3\n"}, "feat: three")
    follower = MainFollower(
        app,
        enabled=lambda: True,
        idle=lambda: True,
        restart=recorder._restart,
        processes=lambda: None,
        restart_gap_s=unreadable,
    )
    follower.tick()
    assert recorder.restarts == 2


def test_the_restart_gap_setting_defaults_to_half_an_hour_and_is_read_in_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from dodaios.core.config import AgenticIdeConfig
    from dodaios.ui.web.server_parts import background

    assert AgenticIdeConfig().follow_main_restart_gap_minutes == 30.0
    monkeypatch.setattr(
        "dodaios.core.config.load_config",
        lambda: SimpleNamespace(agentic_ide=SimpleNamespace(follow_main_restart_gap_minutes=45.0)),
    )
    assert background._follow_main_restart_gap_s() == 2700.0


def test_changed_modules_are_compiled_before_the_restart_that_loads_them(
    setup: tuple[Path, Path],
) -> None:
    import importlib.util

    app, other = setup
    _land(
        other,
        {
            "dodaios/core/a.py": "A = 2\n",
            "dodaios/core/new_module.py": "NEW = True\n",
            "tests/test_a.py": "def test_a():\n    assert True\n",
        },
        "feat: new code",
    )
    recorder = Recorder(idle=False)

    status = recorder.follower(app).tick()

    # Not restarted yet (the app is in use), and the new modules are already compiled.
    assert status.restart_pending and recorder.restarts == 0
    for rel in ("dodaios/core/a.py", "dodaios/core/new_module.py"):
        assert Path(importlib.util.cache_from_source(str(app / rel))).is_file(), rel
    # Test code is not what a start imports.
    assert not Path(importlib.util.cache_from_source(str(app / "tests/test_a.py"))).exists()


def test_a_module_the_update_removed_does_not_stop_the_update(setup: tuple[Path, Path]) -> None:
    app, other = setup
    (other / "dodaios/core/a.py").unlink()
    _write(other, "dodaios/core/b.py", "B = 1\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "refactor: a becomes b")
    _git(other, "push", "-q")

    status = Recorder(idle=False).follower(app).tick()

    assert status.reason == "" and status.restart_pending
    assert not (app / "dodaios/core/a.py").exists()
    assert (app / "dodaios/core/b.py").is_file()
