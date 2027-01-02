"""Independent fallback when the repository has no usable CI.

Both operations block and belong on workers. Capture declarations before
dispatch, then intersect them with a fresh read of that same checkout. Never
interpret a command from a brief, model, event or package script.

By default only the host's read-only, config-free Ruff check is eligible.
Pytest executes *new project code* with the person's OS permissions, even
during collection. It requires separate consent for this checkout. Neither
Python isolation nor a minimal environment is a sandbox.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

from .senior_contracts import LocalCheckResult

log = logging.getLogger(__name__)
_MAX_SECONDS = 60.0
_LINT = ("ruff check", "ruff check .")
_TESTS = (
    "python -m pytest -q -x -p no:cacheprovider",
    "python -m pytest",
    "python -m pytest -q",
    "python3 -m pytest",
    "python3 -m pytest -q",
    "pytest",
    "pytest -q",
)


def discover(folder: str | Path, *, trusted: bool = False) -> tuple[str, ...]:
    """At most one exact declaration per tool. Bypass the brief's TTL cache."""
    from dodaios.briefs import repo_facts
    from dodaios.briefs.repo_reader import project_root

    root = project_root(folder)
    if root is None or root != Path(folder):
        return ()
    declared = repo_facts.house_checks(root, files=repo_facts.DiskFiles(root))
    allowed = (_LINT, _TESTS) if trusted else (_LINT,)
    checks = []
    for tool in allowed:
        for command in tool:
            if command in declared:
                checks.append(command)
                break
    return tuple(checks)


def _argv(root: Path, command: str) -> list[str]:
    # Only use tools from the host installation, never search cwd or PATH.
    host = Path(sys.executable)
    if not host.is_absolute() or getattr(sys, "frozen", False):
        return []
    if command in _LINT:
        import sysconfig

        tool = Path(sysconfig.get_path("scripts")) / ("ruff.exe" if os.name == "nt" else "ruff")
        args = ["check", "--isolated", "--no-fix", "--no-cache", "."]
    elif command in _TESTS and find_spec("pytest") is not None:
        tool = host
        options = command.split("pytest", 1)[1].split()
        args = ["-I", "-B", "-m", "pytest", *options]
        if "no:cacheprovider" not in options:
            args.extend(["-p", "no:cacheprovider"])
    else:
        return []
    if not tool.is_absolute() or tool.is_relative_to(root) or tool.resolve().is_relative_to(root):
        return []
    if not tool.is_file():
        return []
    return [str(tool), *args]


def _execute(root: Path, argv: list[str], timeout_s: float) -> int:
    from dodaios.core.process_tree import kill_with_descendants, make_process_tree

    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PIP_NO_INDEX="1", CI="1")
    tree = make_process_tree("local verification")
    try:
        # Output can be unbounded and include secrets. Retain only the exit status.
        proc = subprocess.Popen(
            argv, cwd=root, env=env, shell=False, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", creationflags=NO_WINDOW_CREATIONFLAGS,
            start_new_session=os.name != "nt",
        )
        tree.assign(proc.pid)
        try:
            return proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            kill_with_descendants(proc)
            proc.wait(timeout=1)
            raise
    finally:
        tree.close()


def _check(root: Path, command: str, deadline: float) -> LocalCheckResult:
    start = time.perf_counter()

    def elapsed() -> int:
        return int((time.perf_counter() - start) * 1000)

    try:
        argv = _argv(root, command)
        if not argv:
            return LocalCheckResult(command, None, elapsed(), "skipped", "host tool unavailable")
        shown = " ".join([Path(argv[0]).stem, *argv[1:]])
        left = deadline - time.perf_counter()
        if left <= 0:
            return LocalCheckResult(shown, None, elapsed(), "timeout", "check budget exhausted")
        code = _execute(root, argv, left)
    except subprocess.TimeoutExpired:
        log.info("Local verification reached its time limit for %s", command)
        return LocalCheckResult(shown, None, elapsed(), "timeout", "local check timed out")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        log.warning("Local verification could not run %s (%s)", command, type(exc).__name__)
        return LocalCheckResult(command, None, elapsed(), "error", type(exc).__name__)
    return LocalCheckResult(shown, code, elapsed(), "passed" if code == 0 else "failed")


def run(
    folder: str | Path,
    commands: tuple[str, ...],
    *,
    trusted: bool = False,
    timeout_s: float = _MAX_SECONDS,
) -> list[LocalCheckResult]:
    """Run only frozen declarations still allowed. All checks share one budget."""
    deadline = time.perf_counter() + min(_MAX_SECONDS, max(0.0, timeout_s))
    allowed = discover(folder, trusted=trusted)
    checks: list[LocalCheckResult] = []
    for command in dict.fromkeys(commands):
        if command in allowed:
            checks.append(_check(Path(folder), command, deadline))
        elif command in _LINT or (trusted and command in _TESTS):
            checks.append(LocalCheckResult(command, None, 0, "error", "declaration changed"))
    return checks
