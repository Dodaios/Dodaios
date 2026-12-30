"""The few git and shell calls the code builder makes, bounded and windowless."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

GIT_TIMEOUT_S = 60.0
NETWORK_TIMEOUT_S = 180.0


@dataclass(frozen=True, slots=True)
class Result:
    code: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    def tail(self, limit: int = 1500) -> str:
        text = (self.out + ("\n" + self.err if self.err else "")).strip()
        return text[-limit:]


def run(
    argv: Sequence[str],
    cwd: str | Path,
    *,
    timeout: float = GIT_TIMEOUT_S,
    env: Mapping[str, str] | None = None,
    stdin: str | None = None,
) -> Result:
    """Run ``argv`` in ``cwd``, with ``stdin`` as its input when given. Never raises: a
    missing program or a timeout is a non-zero :class:`Result` whose ``err`` says which."""
    child = dict(os.environ if env is None else env)
    # Never wait on a credential or editor prompt nobody can see.
    child["GIT_TERMINAL_PROMPT"] = "0"
    child.setdefault("GIT_EDITOR", "true")
    child["GH_PROMPT_DISABLED"] = "1"
    if argv[0] == "git":
        # What a push sends, not what "git replace" or a grafts file shows in its place.
        child.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE="")
    try:
        done = subprocess.run(
            list(argv),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=child,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            input=stdin,
        )
    except FileNotFoundError:  # reported in the Result, which every caller checks
        return Result(127, "", f"{argv[0]} is not installed")
    except subprocess.TimeoutExpired:  # reported in the Result, which every caller checks
        return Result(124, "", f"{argv[0]} did not finish within {int(timeout)} s")
    except OSError as exc:  # reported in the Result, which every caller checks
        return Result(126, "", f"{argv[0]} could not start: {exc}")
    return Result(done.returncode, done.stdout or "", done.stderr or "")


def git(
    args: Sequence[str],
    cwd: str | Path,
    *,
    timeout: float = GIT_TIMEOUT_S,
    stdin: str | None = None,
) -> Result:
    """Run git so that nothing the repository names starts, but for two things.

    A server needs the repository's own ssh command and credentials, and a new
    folder that someone commits in needs its filters. ``stdin`` is git's input when given.
    """
    from dodaios.core.git_safe import passive_git, person_git_prefix

    # core.longpaths: a worktree under a deep project folder holds paths past
    # Windows' 260 characters (a test run's __pycache__); without it git could
    # not remove the worktree. Other platforms ignore the setting.
    args = ["-c", "core.longpaths=true", *args]
    command = args[2]
    filled = args[2:4] == ["worktree", "add"] and "--no-checkout" not in args
    env: dict[str, str] | None = None
    if filled or command in ("fetch", "ls-remote", "push"):
        argv = [*person_git_prefix(hooks=False), *args]
    else:
        try:
            argv, env = passive_git(cwd, args, exact=command in ("add", "commit"))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:  # reported in the Result
            return Result(126, "", str(exc))
    if stdin is None:
        return run(argv, cwd, timeout=timeout, env=env)
    return run(argv, cwd, timeout=timeout, env=env, stdin=stdin)


def out(args: Sequence[str], cwd: str | Path) -> str:
    """Trimmed stdout of a git call, ``""`` when it failed."""
    result = git(args, cwd)
    return result.out.strip() if result.ok else ""


_NAME = r"(?P<repo>[A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?"
#: A mirror on this computer, in a folder named after the repository.
_LOCAL_MIRROR = re.compile(rf"(?:/|[A-Za-z]:[\\/])(?:.*[\\/])?github\.com/{_NAME}")
_GITHUB_HOSTS = frozenset({"github.com", "www.github.com", "ssh.github.com"})
_REMOTE = re.compile(r"origin\t(?P<url>.*) \((?P<way>fetch|push)\)(?: \[[^\]]*\])?")


def github_repo(url: str) -> str:
    """``owner/name`` of a GitHub remote URL, ``""`` for anything else."""
    from dodaios.rsi.repo_identity import host_and_path

    host, path = host_and_path(url)
    found = (
        re.fullmatch(_NAME, path)
        if host.lower() in _GITHUB_HOSTS
        else _LOCAL_MIRROR.fullmatch(url.strip())
    )
    return found["repo"] if found else ""


def origin_repo(folder: str | Path, *, push: bool = False) -> str:
    """The GitHub repository ``origin`` fetches from (``push``: pushes to), ``""`` unless
    every one of its addresses is that repository."""
    repos = set()
    for line in out(["remote", "-v"], folder).splitlines():
        if not line.startswith("origin\t"):
            continue
        found = _REMOTE.fullmatch(line)
        if found is None:
            return ""
        if found["way"] == ("push" if push else "fetch"):
            repos.add(github_repo(found["url"]))
    return repos.pop() if len({repo.lower() for repo in repos}) == 1 else ""
