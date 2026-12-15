"""One unattended, non-interactive fast-forward while the desktop is closed."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

if __name__ == "__main__":
    sys.path.insert(0, str(Path(sys.argv[1]).resolve()) if len(sys.argv) > 1 else str(Path.cwd()))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def desktop_running(root: Path) -> bool:
    marker = root / "data" / ".jarvis-running"
    try:
        info = json.loads(marker.read_text(encoding="utf-8-sig"))
        return psutil.pid_exists(int(info["pid"]))
    except FileNotFoundError:
        return False
    except (ValueError, TypeError, KeyError, OSError):
        return True  # A partially written marker can mean startup is in progress.


def git(root: Path, *args: str, optional: bool = False) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        timeout=None if args[0] == "merge" else 120,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        check=False,
    )
    if result.returncode and not (optional and result.returncode == 1):
        raise RuntimeError(f"git {args[0]} blocked ({result.returncode})")
    return result.stdout.strip()


def occupied(root: Path) -> bool:
    common = root / ".git"
    return any(
        (common / name).exists()
        for name in (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "index.lock",
            "rebase-apply",
            "rebase-merge",
        )
    ) or bool(git(root, "diff", "--cached", "--name-only"))


def sync(root: Path, origin: str, marker: Path) -> str:
    if desktop_running(root):
        return "desktop-active"
    if not (root / ".git").is_dir() or git(root, "branch", "--show-current") != "main":
        return "not-primary-main"
    if git(root, "config", "--bool", "dodaios.localOnly", optional=True) == "true":
        return "local-only"
    if git(root, "remote", "get-url", "origin") != origin or occupied(root):
        return "blocked"
    old = git(root, "rev-parse", "HEAD")
    git(root, "fetch", "--quiet", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
    target = git(root, "rev-parse", "origin/main")
    previous = marker.read_text(encoding="ascii").strip() if marker.is_file() else old
    if previous == target == old:
        return "current"
    if desktop_running(root) or occupied(root) or git(root, "branch", "--show-current") != "main":
        return "busy"
    git(root, "merge-base", "--is-ancestor", old, target)
    git(root, "merge-base", "--is-ancestor", previous, target)
    changed = git(root, "diff", "--name-only", previous, target).splitlines()
    if old != target:
        # Never overwrite ignored files or create a local merge commit.
        git(root, "merge", "--quiet", "--ff-only", "--no-overwrite-ignore", target)
        marker.write_text(previous, encoding="ascii")
    if git(root, "rev-parse", "HEAD") != target:
        return "busy"
    if desktop_running(root):
        return "busy"
    if changed:
        from dodaios.core.main_follow import MainFollower

        worker = MainFollower(root, enabled=lambda: True, idle=lambda: False, restart=lambda: False)
        if not worker._apply(worker.status, changed):
            return "build-pending"
    marker.unlink(missing_ok=True)
    return "updated"


def watch(state: Path) -> int:
    """One user-session watcher, with a fresh interpreter for each update."""
    import msvcrt

    with (state / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return 0  # Another login already owns the worker.
        while True:
            args = [v for v in sys.argv if v != "--watch"]
            try:
                subprocess.run(
                    [sys.executable, "-I", *args],
                    check=False,
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                    encoding="utf-8",
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as err:
                (state / "worker-error.txt").write_text(str(err), encoding="utf-8")
            time.sleep(300)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    if args.watch and os.name == "nt":
        return watch(args.state)
    try:
        result = sync(args.checkout.resolve(), args.origin, args.state / "build-from")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        result = f"retry: {type(exc).__name__}: {exc}"[:300]
    status = dict(checked_at=time.time(), status=result)
    (args.state / "status.json").write_text(json.dumps(status), encoding="utf-8")
    return int(result.startswith("retry") or result in {"blocked", "build-pending"})


if __name__ == "__main__":
    raise SystemExit(main())
