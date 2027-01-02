"""Git-call gate: git starts through ``passive_git``, or for a written reason.

A folder's own git config can name programs that git starts, even for ``git status``.
``passive_git`` in ``dodaios/core/git_safe.py`` starts none of them, so product code uses
it freely. Every other start of git in ``dodaios/`` needs an entry in :data:`ALLOWED` that
says why the folder's programs may run there, or why they cannot.

A start is: an argument list that begins with ``git``, a process call with ``git`` or a
``git ...`` line, ``safe_git_prefix``, ``person_git_prefix``, a kept path from
``which("git")``, and an import of a git library. Not seen:

* git behind something else: ``cd x && git status``, ``[*prefix, "git", ...]``,
  ``["nice", "git", ...]``;
* a line split into words, and a program name kept in a constant;
* a script for the shell of another computer;
* which mode a caller picks in a function that is allowed here.

Static analysis only. Covered by ``tests/unit/ci/test_check_git_calls.py``.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _ratchet as r  # noqa: E402

_HELPER = "dodaios/core/git_safe.py"

#: ``file::function``, or ``file::Class`` for all of its methods, and the reason.
ALLOWED: dict[str, str] = {
    "dodaios/brain/workspace_status.py::WorkspaceStatusTool": (
        "Schema enum string [\"git\", \"workspaces\"] only; _git_status runs passive_git."
    ),
    "dodaios/agent_chat/handoff_workspace.py::git": (
        "isolated=True is for the temporary repositories the handoff makes itself."
    ),
    "dodaios/agent_chat/runner_cli/codex_cloud_wham.py::apply_diff_with_git": (
        "The person applies a cloud task's patch to their files, filters included."
    ),
    "dodaios/agentic_ide/fork.py::_git": (
        "person=True is for the worktree the person asked for; agents commit in it."
    ),
    "dodaios/agentic_ide/git_ops.py::_run": (
        "Commit, pull, push and merge are the person's clicks; reads pass passive=True."
    ),
    "dodaios/agentic_ide/remote.py::_git_bytes": (
        "person=True writes the person's files, or packs what a partial clone lacks."
    ),
    "dodaios/agentic_ide/scm.py::_run": (
        "The buttons of Source Control are the person's clicks; reads pass read=True."
    ),
    "dodaios/core/main_follow.py::_git_filtered": (
        "The app's own checkout: a fetch, or a read that needs its filters. No hooks."
    ),
    "dodaios/core/main_follow.py::_git_write": (
        "Updates the files of the app's own checkout, which needs its filters. No hooks."
    ),
    "dodaios/desktop_shell/relauncher.py::_finalize_pending_update": (
        "The person asked for this update of the app's own checkout."
    ),
    "dodaios/desktop_shell/relauncher.py::_run_rollback_hook": (
        "ls-files --error-unmatch reads the index alone; passive_git does not take it."
    ),
    "dodaios/desktop_shell/relauncher.py::_ui_bundle_ready": (
        "ls-files --error-unmatch reads the index alone; passive_git does not take it."
    ),
    "dodaios/missions/controller/orchestrator_parts/archive.py::_ArchiveMixin"
    "._restore_task_workspace": (
        "The agent goes on in this worktree, so its files need the repository's filters."
    ),
    "dodaios/missions/isolation/worktree.py::WorktreeManager": (
        "_run_git_in drops the word git and is passive, but for a workspace agents commit in "
        "and a removal without --force, which the app never asks for."
    ),
    "dodaios/self_build/code/gitcmd.py::git": (
        "A server needs the project's ssh command, a worktree to commit in its filters."
    ),
    "dodaios/skills/lifecycle.py::<module>": (
        "Versions the app's own skill folder without hooks; nothing calls it today."
    ),
    "dodaios/ui/web/update_routes.py::_git": (
        "The person's click on update: fetches into the app's own checkout."
    ),
}

_PREFIXES = {"safe_git_prefix", "person_git_prefix"}
_LIBRARIES = {"git", "pygit2", "dulwich"}
_STARTERS = {
    "run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput",
    "system", "popen", "create_subprocess_exec", "create_subprocess_shell",
}  # fmt: skip
_PROGRAM = re.compile(r"(.*[\\/])?git(\.exe)?")
_VARIABLE = re.compile(r"_*git(_?(bin|cmd|exe|executable|path))?", re.IGNORECASE)
_LINE = re.compile(r"\s*git(\.exe)?\s")


def _name(node: ast.AST) -> str:
    """The last part of a name: ``run`` for ``subprocess.run``."""
    return getattr(node, "attr", "") or getattr(node, "id", "")


def _is_git(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(_PROGRAM.fullmatch(node.value))
    return bool(_VARIABLE.fullmatch(_name(node)))


def _is_line(node: ast.AST) -> bool:
    """A command line for a shell, also as an f-string."""
    if isinstance(node, ast.JoinedStr) and node.values:
        node = node.values[0]
    return isinstance(node, ast.Constant) and bool(_LINE.match(str(node.value)))


def _starts_git(node: ast.AST, parent: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(alias.name.split(".")[0] in _LIBRARIES for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        return not node.level and str(node.module).split(".")[0] in _LIBRARIES
    if isinstance(node, ast.List):
        return bool(node.elts) and _is_git(node.elts[0])
    if not isinstance(node, ast.Call):
        return False
    called = _name(node.func)
    if called == "which" and node.args:
        only_a_look = isinstance(parent, ast.Compare | ast.UnaryOp | ast.If)
        return _is_git(node.args[0]) and not only_a_look
    if called in _STARTERS and node.args:
        first = node.args[0]
        if _starts_git(first, node):  # found by itself
            return False
        words = first.elts if isinstance(first, ast.List | ast.Tuple) else node.args
        return bool(words) and (_is_git(words[0]) or any(map(_is_line, words)))
    return called in _PREFIXES


def _walk(node: ast.AST, place: str) -> Iterator[tuple[str, int]]:
    for child in ast.iter_child_nodes(node):
        if _starts_git(child, node):
            yield place or "<module>", child.lineno
        inner = place
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            inner = f"{place}.{child.name}" if place else child.name
        yield from _walk(child, inner)


def scan() -> list[tuple[str, str, int]]:
    """``(file, function, line)`` of every start of git in the product."""
    return [
        (r.rel(path), place, line)
        for path in r.python_files("dodaios")
        if b"git" in path.read_bytes() and r.rel(path) != _HELPER
        for place, line in sorted(set(_walk(r.parse(path), "")))
    ]


def problems(allowed: dict[str, str]) -> list[str]:
    found, used = [], set()
    for file, place, line in scan():
        keys = {f"{file}::{place}", f"{file}::{place.rpartition('.')[0]}"} & allowed.keys()
        used |= keys
        if not keys:
            found.append(f"{file}:{line}: {place} starts git without passive_git")
    found += [f"{key}: starts no git any more, remove its entry" for key in allowed.keys() - used]
    found += [f"{key}: has no reason" for key, reason in allowed.items() if not reason.strip()]
    return sorted(found)


def main() -> int:
    try:
        found = problems(ALLOWED)
    except RuntimeError as exc:
        print(f"git-calls gate cannot run: {exc}", file=sys.stderr)
        return 2
    if not found:
        print(f"OK: git starts through passive_git, or in one of {len(ALLOWED)} listed places.")
        return 0
    print("git-calls gate FAILED:\n")
    for problem in found:
        print(f"  {problem}")
    print(
        "\nThe folder's own config can name programs that git starts. What the app does by "
        "itself (status, diff, log, a snapshot) runs `argv, env = passive_git(folder, args)`. "
        "What the person just asked for (commit, checkout, push) runs "
        "`[*person_git_prefix(hooks=...), ...]` and gets a line with the reason in ALLOWED in "
        "scripts/ci/check_git_calls.py."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
