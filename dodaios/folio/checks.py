"""The judge of a Folio change, and the checks it learns to reuse.

A change is judged in Python, by commands the coding agent cannot talk its
way around:

1. :func:`dodaios.self_build.code.judge.guard`: nothing protected was touched
   (CI config, deployment, secrets, instruction files).
2. The **stored checks** of the project that apply to the changed paths.
3. The commands the agent says it checked its change with (``CHECK:`` lines
   of its summary). Each is run here once; one that fails is an objection.
4. The project's own test command, read from its files before the run. Where
   CI runs that suite on the pull request and a scoped check above covered the
   change, the full run is left to CI (a large suite would otherwise run for
   every change on the person's computer). A suite that does not finish within
   the time limit is remembered as too slow for a local run (``slow_suite``)
   and left to CI from then on.

**Reusable checks.** A ``CHECK:`` command that passed is stored as a
*candidate* with the area it covered (:func:`area`, the folder of the change).
When a change it passed is merged, the candidate becomes *active* for the area
of that merged change: every later change in that area is judged with it before
anything else, so a mistake a check caught once is caught again without anyone
remembering it. The run that first named it need not be that run
(:func:`proved`), and its change may have lain elsewhere. Only the version of
the change that was merged counts: a command the run named for an earlier
version, which a later version failed or left out, is not kept. A check is
archived by the failure that puts its failures :data:`ARCHIVE_AFTER_FAILS`
above its passes.

A stored command is run without a shell, and only when it starts with a known
test or lint runner and holds no shell syntax (:func:`safe`). It was written
by a coding agent, so it gets no more room than that.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Final

from dodaios.self_build.code import commands, gitcmd, judge

from .store import Check, FolioStore

CHECK_TIMEOUT_S: Final[float] = 15 * 60.0
SUITE_TIMEOUT_S: Final[float] = 20 * 60.0
MAX_HARVEST: Final[int] = 4
#: A check that failed this often more than it passed is archived.
ARCHIVE_AFTER_FAILS: Final[int] = 3

_CHECK_LINE: Final[re.Pattern[str]] = re.compile(r"(?m)^\s*(?:[-*]\s*)?CHECK:\s*`?([^`\n]+?)`?\s*$")
_SHELL: Final[re.Pattern[str]] = re.compile(r"[;&|<>`$\n\r%!^()]|\.\.[\\/]")
#: The line :func:`run_command` writes for a command that passed.
_PASSED: Final[re.Pattern[str]] = re.compile(r"^`(?P<command>.+)` passed in \d+ s$")
_HEADS: Final[frozenset[str]] = frozenset(
    {
        "python",
        "python3",
        "pytest",
        "ruff",
        "mypy",
        "tox",
        "nox",
        "uv",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "bun",
        "go",
        "cargo",
        "make",
        "dotnet",
        "gradle",
        "mvn",
        "composer",
        "bundle",
        "rake",
    }
)
_SAFE_PYTHON_MODULES: Final[frozenset[str]] = frozenset(
    {"pytest", "unittest", "ruff", "mypy", "py_compile", "compileall"}
)
_FORBIDDEN_ARGS: Final[frozenset[str]] = frozenset(
    {"-c", "-e", "--eval", "exec", "publish", "deploy", "install", "add", "push", "login"}
)
_PYTHONS: Final[frozenset[str]] = frozenset({"python", "python3", "py"})
_VENVS: Final[tuple[str, ...]] = (".venv", "venv", "env")


def split(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:  # unbalanced quotes: not a command Folio runs
        return []


def safe(command: str) -> bool:
    """May Folio run ``command`` by itself? A known runner, no shell syntax."""
    command = command.strip()
    if not command or len(command) > 240 or _SHELL.search(command):
        return False
    argv = split(command)
    if not argv:
        return False
    # A bare program name only: a path (also a Windows one on another system) is
    # somebody's own binary, not the runner the name stands for.
    if any(mark in argv[0] for mark in ("/", "\\", ":")):
        return False
    head = argv[0].lower().removesuffix(".exe").removesuffix(".cmd")
    if head not in _HEADS:
        return False
    if any(arg.lower() in _FORBIDDEN_ARGS for arg in argv[1:]):
        return False
    if head in _PYTHONS:
        # Only allow `-m <approved_test_or_lint_module> ...` so an untrusted
        # CHECK line cannot run arbitrary scripts or modules via `python`.
        if len(argv) < 3 or argv[1] != "-m" or argv[2].lower() not in _SAFE_PYTHON_MODULES:
            return False
    return True


def harvest(summary: str) -> list[str]:
    """The ``CHECK:`` commands of an agent's summary that Folio may run, in order."""
    found: list[str] = []
    for match in _CHECK_LINE.finditer(summary or ""):
        command = " ".join(match.group(1).split())
        if safe(command) and command not in found:
            found.append(command)
        if len(found) >= MAX_HARVEST:
            break
    return found


def proved(summary: str, detail: str) -> list[str]:
    """The ``CHECK:`` commands of ``summary`` that passed on the change, read from the
    judge's ``detail``: the candidates a merge of this change keeps."""
    passed = {found.group("command") for found in map(_PASSED.match, detail.splitlines()) if found}
    return [command for command in harvest(summary) if commands.shown(split(command)) in passed]


def area(changed: list[str]) -> str:
    """The folder a change lives in: the deepest folder that holds all its files, ending
    in ``/``; ``""`` when only the project's root does (a file at the root, or files in
    two top-level folders). A folder whose name starts with a dot (``.storybook/``) is a
    folder like any other."""
    folders = [Path(path.replace("\\", "/")).parent.as_posix() for path in changed]
    if not folders:
        return ""
    # The parent of a file at the root is "."; ``commonpath`` leaves it out, so the root is "".
    # Only the slashes are stripped: a leading dot belongs to the folder's name.
    common = os.path.commonpath(folders).replace("\\", "/").strip("/")
    return f"{common}/" if common else ""


def applies(check: Check, changed: list[str]) -> bool:
    if not check.trigger:
        return True
    return any(path.replace("\\", "/").startswith(check.trigger) for path in changed)


def _python(worktree: Path) -> str:
    """Return the trusted host interpreter; never execute an agent-writable worktree venv."""
    _ = worktree
    return sys.executable


def resolve(argv: list[str], worktree: Path) -> list[str]:
    """``argv`` with its program made findable (venv Python, ``npm.cmd`` on Windows)."""
    if not argv:
        return argv
    head = argv[0]
    if Path(head).name.lower().removesuffix(".exe") in _PYTHONS:
        return [_python(worktree), *argv[1:]]
    found = shutil.which(head)
    return [found, *argv[1:]] if found else argv


def run_command(argv: list[str], worktree: Path, *, timeout: float) -> tuple[str, str]:
    """``("passed" | "failed" | "timeout", detail)`` for one command in ``worktree``."""
    started = time.monotonic()
    result = gitcmd.run(
        resolve(argv, worktree), worktree, timeout=timeout, env=judge._env(worktree)
    )
    took = int(time.monotonic() - started)
    shown = commands.shown(argv)
    if result.ok:
        return "passed", f"`{shown}` passed in {took} s"
    if result.code == 124:
        return "timeout", f"`{shown}` did not finish within {int(timeout / 60)} min"
    return "failed", f"`{shown}` failed after {took} s:\n{result.tail()}"


def _stored(
    store: FolioStore,
    project: str,
    root: Path,
    changed: list[str],
    lines: list[str],
    timeout: float,
) -> tuple[str, int]:
    """Run the project's active checks for this area: ``(failure, how many ran)``."""
    ran = 0
    for check in store.checks(project, states=("active",)):
        if not applies(check, changed) or not safe(check.command):
            continue
        verdict, detail = run_command(split(check.command), root, timeout=timeout)
        if verdict == "timeout":
            lines.append(detail)
            continue
        store.count_check(check.id, passed=verdict == "passed")
        if verdict == "failed":
            if check.fails + 1 - check.passes >= ARCHIVE_AFTER_FAILS:
                store.set_check_state(check.id, "archived")
            return "A check that proved earlier changes in this area fails now.\n" + detail, ran
        lines.append(detail)
        ran += 1
    return "", ran


def _named(
    store: FolioStore,
    project: str,
    run_id: str,
    root: Path,
    changed: list[str],
    summary: str,
    lines: list[str],
    timeout: float,
) -> tuple[str, int]:
    """Run the commands the agent named, and remember those that pass: ``(failure, ran)``."""
    ran = 0
    trigger = area(changed)
    for command in harvest(summary):
        verdict, detail = run_command(split(command), root, timeout=timeout)
        if verdict == "failed":
            return "A check you named in your summary fails when run again.\n" + detail, ran
        lines.append(detail)
        if verdict == "passed":
            ran += 1
            store.note_check(project, command, trigger=trigger, origin=run_id, title=command[:80])
    return "", ran


def _suite(
    store: FolioStore,
    project: str,
    root: Path,
    tests: list[list[str]],
    setup: list[list[str]],
    lines: list[str],
    timeout: float,
) -> str:
    """Run the repository's own test command; the failure, or ``""``."""
    env = judge._env(root)
    for argv in setup:
        if judge._needs_setup(root, argv):
            done = gitcmd.run(resolve(argv, root), root, timeout=judge.SETUP_TIMEOUT_S, env=env)
            if not done.ok:
                return f"`{commands.shown(argv)}` failed:\n{done.tail()}"
    for argv in tests:
        verdict, detail = run_command(argv, root, timeout=timeout)
        if verdict == "failed":
            return "The repository's tests fail with your change.\n" + detail
        if verdict == "timeout":
            store.set_meta(f"slow_suite:{project}", "1")
        lines.append(detail)
    return ""


def judge_change(
    store: FolioStore,
    *,
    project: str,
    run_id: str,
    worktree: str | Path,
    changed: list[str],
    summary: str,
    tests: list[list[str]],
    setup: list[list[str]],
    ci_runs_suite: bool = False,
    suite_timeout_s: float = SUITE_TIMEOUT_S,
    check_timeout_s: float = CHECK_TIMEOUT_S,
) -> tuple[bool, str]:
    """``(passed, detail)``. Blocking: runs commands in ``worktree``.

    On a failure ``detail`` is what goes back to the coding agent; on a pass
    it is the list of what was run, for the pull request and the page.
    """
    root = Path(worktree)
    blocked = judge.guard(changed)
    if blocked:
        return False, (
            "The change touches files Dodaios never ships (CI, deployment, secrets, "
            "instruction files). Revert your changes to: " + ", ".join(blocked[:8])
        )
    lines: list[str] = []
    failure, stored = _stored(store, project, root, changed, lines, check_timeout_s)
    if failure:
        return False, failure
    failure, named = _named(store, project, run_id, root, changed, summary, lines, check_timeout_s)
    if failure:
        return False, failure
    if not tests:
        lines.append("This repository has no test command; no test suite was run.")
    elif ci_runs_suite and stored + named:
        lines.append("The full test command was left to CI; the checks above cover the change.")
    elif store.meta(f"slow_suite:{project}") == "1":
        lines.append("The full test command takes too long for a local run here; CI runs it.")
    else:
        failure = _suite(store, project, root, tests, setup, lines, suite_timeout_s)
        if failure:
            return False, failure
    return True, "\n".join(lines)


def to_json(check: Check) -> dict[str, Any]:
    """The page's row: ``state`` is ``active`` (it judges every change of its folder),
    ``candidate`` (it judges nothing until a merged change passed it) or ``archived``."""
    return {
        "id": check.id,
        "project": check.project,
        "title": check.title or check.command,
        "command": check.command,
        "trigger": check.trigger,
        "passes": check.passes,
        "fails": check.fails,
        "state": check.state if check.state in ("active", "archived") else "candidate",
        "origin": check.origin,
    }
