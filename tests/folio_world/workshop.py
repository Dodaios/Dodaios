"""The coding agent's surroundings in the world: worktrees, git and commands, in memory.

A Folio run makes a worktree, lets the coding agent change it, judges the
change by running commands in it (:mod:`dodaios.folio.checks`), hands it over
and removes the worktree. In the world the run goes through that real code
(``builder._start``, ``builder._check``, ``builder.publish``, the ends of
runs): only the places where it would touch git or start a process are
answered from here. Those seams are few and named in :meth:`Workshop.install`;
anything else that would start a process breaks the seal (:mod:`.clock`).

What a command says about a change is the planted truth (:class:`Change`): the
repository's own tests pass exactly when the change is sound; a check that
guards behaviour an earlier change proved fails when this change breaks that
behaviour (a regression) or when its test file is gone (rotten); a command the
agent named without it holding (``Change.false_check``) fails; during an
outage every command fails. Everything else passes, the other commands the
agent names for its own change included.
"""

from __future__ import annotations

import concurrent.futures
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.folio import builder, checks, critic
from dodaios.folio.context import BuildError
from dodaios.self_build.code import builder as code_builder
from dodaios.self_build.code import commands, judge

from .clock import Seal

#: The repository's own test command, as the world's project brief names it.
SUITE: Final[tuple[str, ...]] = ("python", "-m", "pytest")
SUITE_COMMAND: Final[str] = " ".join(SUITE)
#: The branch every worktree is made from.
BASE: Final[str] = "main"


@dataclass
class Change:
    """What the coding agent left in one worktree, and what the planted truth says of it."""

    files: tuple[str, ...]
    #: The commands the agent names as ``CHECK:`` lines of its summary.
    named: tuple[str, ...]
    #: The repository's own tests pass with it.
    sound: bool = True
    #: The project's surroundings are broken (an outage): every command fails.
    broken: bool = False
    #: A check an earlier merged change proved that this change breaks, or ``""``.
    breaks: str = ""
    #: A command the agent named that fails when Folio runs it again, or ``""``.
    false_check: str = ""
    #: Every command Folio ran against the change, in order, with its verdict.
    ran: list[tuple[str, str]] = field(default_factory=list)


class Brief:
    """A project's brief as ``builder`` reads it: one test command, no setup, no CI."""

    default_branch: Final[str] = BASE

    def __init__(self, name: str) -> None:
        self.name = name
        self.test_commands: list[list[str]] = [list(SUITE)]
        self.setup_commands: list[list[str]] = []

    def render(self) -> str:
        return f"{self.name}: a simulated project. Its tests run with `{SUITE_COMMAND}`."


class Workshop:
    """Worktrees and commands of every project of one world."""

    def __init__(self, seal: Seal) -> None:
        self._seal = seal
        #: Worktree path -> what the agent left there (``None`` until it worked).
        self.trees: dict[str, Change | None] = {}
        #: Per project folder: check commands whose test file is gone; they fail on any change.
        self.rotten: dict[str, set[str]] = {}
        self._commits = 0
        self._heads: dict[str, str] = {}

    def install(self) -> None:
        """Answer the places where Folio's run would reach git or start a process."""
        swap = self._seal.swap
        swap(builder, "local_default_branch", self.default_branch)
        swap(builder, "make_local_worktree", self.make)
        swap(builder, "gitcmd", _Git(self))
        swap(code_builder, "planned_worktree", self.planned)
        swap(code_builder, "collect", self.collect)
        swap(code_builder, "remove_local", self.remove)
        swap(critic, "diff_of", self.diff)
        swap(checks, "run_command", self.run_command)
        swap(judge, "_env", self.env)

    # ------------------------------------------------------------ git

    def default_branch(self, folder: str, brief: Any) -> str:
        return BASE

    def planned(self, folder: str, branch: str) -> str:
        return f"{folder}/.worktrees/{branch}"

    def make(self, folder: str, branch: str, base_branch: str) -> dict[str, str]:
        """``builder.make_local_worktree``: refused, as git refuses, while the branch exists."""
        path = self.planned(folder, branch)
        if path in self.trees:
            raise BuildError(f"the branch {branch} already exists here")
        self.trees[path] = None
        return {"worktree": path, "base_sha": self._sha(), "base": base_branch}

    def collect(
        self, worktree: str, branch: str, base_sha: str, message: str, *, pushed: str = ""
    ) -> list[str]:
        """``code_builder.collect``: the files the agent changed (committed by Folio)."""
        change = self._change(worktree)
        return list(change.files)

    def diff(self, worktree: str, base_sha: str, limit: int = 0) -> str:
        change = self._change(worktree)
        return "".join(f"diff --git a/{path} b/{path}\n" for path in change.files)

    def remove(
        self, folder: str, worktree: str, branch: str, *, head: str = "", force: bool = False
    ) -> bool:
        """``code_builder.remove_local``: the worktree and its branch go."""
        if worktree not in self.trees:
            raise self._seal.breach(f"a worktree that was never made was removed: {worktree}")
        del self.trees[worktree]
        self._heads.pop(worktree, None)
        return True

    def head(self, args: list[str], cwd: str) -> str:
        """``gitcmd.out`` for ``builder``: only the commit a worktree is at is ever asked."""
        if list(args) != ["rev-parse", "HEAD"] or cwd not in self.trees:
            raise self._seal.breach(f"git {' '.join(args)} in {cwd}")
        return self._heads.setdefault(cwd, self._sha())

    def commit(self, worktree: str) -> str:
        """The person adds a commit of their own to the run's branch: its new head."""
        self._heads[worktree] = self._sha()
        return self._heads[worktree]

    def _sha(self) -> str:
        self._commits += 1
        return f"{self._commits:040x}"

    def _change(self, worktree: str) -> Change:
        change = self.trees.get(worktree)
        if change is None:
            raise self._seal.breach(f"Folio read a worktree the agent never worked in: {worktree}")
        return change

    # ------------------------------------------------------------ commands

    def env(self, worktree: Any) -> dict[str, str]:
        """``judge._env``: the environment a command would run in. No process runs here."""
        return {}

    def run_command(self, argv: list[str], worktree: Any, *, timeout: float) -> tuple[str, str]:
        """``checks.run_command``: the verdict the planted truth gives, in Folio's words."""
        path = str(worktree).replace("\\", "/")
        change = self._change(path)
        command = " ".join(argv)
        verdict = self.verdict(change, command, path.split("/.worktrees/", 1)[0])
        change.ran.append((command, verdict))
        shown = commands.shown(list(argv))
        if verdict == "passed":
            return "passed", f"`{shown}` passed in 0 s"
        return "failed", f"`{shown}` failed after 0 s:\nFAILED (the world's truth)"

    def verdict(self, change: Change, command: str, folder: str) -> str:
        """What ``command`` says of ``change`` in the project at ``folder``."""
        if change.broken:
            return "failed"
        if command == SUITE_COMMAND:
            return "passed" if change.sound else "failed"
        if command in self.rotten.get(folder, set()) or command in (
            change.breaks,
            change.false_check,
        ):
            return "failed"
        return "passed"


class Inline(concurrent.futures.ThreadPoolExecutor):
    """The world's event loop runs what Folio hands to a worker thread (``asyncio.to_thread``)
    at once, on its own thread and in order: no thread is started, and nothing can overlap."""

    def submit(
        self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> concurrent.futures.Future[Any]:
        done: concurrent.futures.Future[Any] = concurrent.futures.Future()
        try:
            done.set_result(fn(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001  # broad-except: handed back to the awaiting code, as a thread would
            done.set_exception(exc)
        return done


class _Git:
    """``builder``'s name for git: the world answers what a run asks of it."""

    def __init__(self, workshop: Workshop) -> None:
        self._workshop = workshop

    def out(self, args: list[str], cwd: Any) -> str:
        return self._workshop.head(list(args), str(cwd))

    def __getattr__(self, name: str) -> Any:
        raise self._workshop._seal.breach(f"gitcmd.{name} was used")
