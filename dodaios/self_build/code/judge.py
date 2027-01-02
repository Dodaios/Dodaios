"""The judge of a loop-made change, which the coding agent cannot edit.

Two checks, both in Python:

* :func:`guard` refuses a change that touches what the loop must never touch:
  CI config, deployment, secrets and credentials, and the repository's own
  instruction files (the rules the agent was told to follow).
* :func:`run_tests` runs the test commands the brief read from the project
  BEFORE the run, in the worktree, with a time limit.

CI on the pull request is the second judge (``watch``).
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Final

from . import commands, gitcmd

_CI: Final[str] = (
    r"\.gitlab-ci\.ya?ml$|\.circleci/|\.travis\.ya?ml$|"
    r"\.buildkite/|bitbucket-pipelines\.ya?ml$|\.drone\.ya?ml$|\.?appveyor\.ya?ml$|"
    r"\.cirrus\.(?:ya?ml|star)$|\.semaphore/|\.woodpecker(?:/|\.ya?ml$)|cloudbuild\.(?:ya?ml|json)$|"
    r"buildspec\.ya?ml$|\.?codefresh(?:/|\.ya?ml$)|wercker\.ya?ml$|\.teamcity/|bitrise\.ya?ml$"
)
#: The same, for services whose file may be in any folder.
_CI_ANYWHERE: Final[str] = r"\.?azure-pipelines(?:/|.*\.ya?ml$)|jenkinsfile(?:\.\w+)?$"
#: The files that give a repository CI of its own: what GitHub itself runs, and what another
#: service reads, if anybody still uses it.
WORKFLOWS: Final[re.Pattern[str]] = re.compile(r"(?i)^\.github/workflows/[^/]+\.ya?ml$")
CI_FILES: Final[re.Pattern[str]] = re.compile(rf"(?i)^(?:{_CI})|(?:^|/)(?:{_CI_ANYWHERE})")
PROTECTED: Final[re.Pattern[str]] = re.compile(
    rf"(?i)(?:^|/)(?:\.github/|{_CI}|{_CI_ANYWHERE}|"
    r"\.env(?:\..*)?$|.*secrets?.*|.*credentials?.*|.*\.pem$|.*\.key$|id_(?:rsa|ecdsa|ed25519).*|"
    r"\.npmrc$|\.pypirc$|\.netrc$|"
    r"deploy(?:ment)?s?/|.*deploy.*\.(?:ya?ml|sh|ps1)$|dockerfile$|docker-compose.*\.ya?ml$|"
    r"terraform/|.*\.tf$|helm/|k8s/|kubernetes/|"
    r"agents\.md$|claude\.md$|gemini\.md$|copilot-instructions\.md$"
    r")"
)
SETUP_TIMEOUT_S: Final[float] = 15 * 60.0
TEST_TIMEOUT_S: Final[float] = 20 * 60.0


def guard(changed: list[str]) -> list[str]:
    """The changed paths the loop may not ship (empty: the change may go on)."""
    return [path for path in changed if PROTECTED.search(path.replace("\\", "/"))]


#: What a project's toolchain and tests need on top of ``isolated_environment``: where
#: compilers, package caches and libraries are. Names of places and switches, no secrets.
_TOOLCHAIN_ENV: Final[frozenset[str]] = frozenset(
    "PYTHONPATH PYTHONHOME PYTHONUTF8 PYTHONIOENCODING VIRTUAL_ENV CONDA_PREFIX PYENV_ROOT "
    "PIP_CACHE_DIR UV_CACHE_DIR NVM_DIR NVM_BIN FNM_DIR VOLTA_HOME PNPM_HOME NODE_PATH "
    "NODE_OPTIONS NPM_CONFIG_CACHE GOPATH GOROOT GOCACHE GOMODCACHE GOFLAGS GOTOOLCHAIN "
    "CARGO_HOME RUSTUP_HOME RUSTUP_TOOLCHAIN RUSTFLAGS JAVA_HOME JDK_HOME MAVEN_HOME M2_HOME "
    "GRADLE_HOME GRADLE_USER_HOME ANDROID_HOME ANDROID_SDK_ROOT DOTNET_ROOT NUGET_PACKAGES "
    "GEM_HOME GEM_PATH RBENV_ROOT COMPOSER_HOME CC CXX CFLAGS CXXFLAGS LDFLAGS CPATH "
    "PKG_CONFIG_PATH LIBRARY_PATH LD_LIBRARY_PATH DYLD_LIBRARY_PATH DISPLAY WAYLAND_DISPLAY "
    "XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_RUNTIME_DIR LANGUAGE "
    "PLAYWRIGHT_BROWSERS_PATH CHROME_BIN USERNAME COMPUTERNAME PSMODULEPATH CI NO_COLOR".split()
)


def _env(worktree: Path) -> dict[str, str]:
    """The environment of a command that runs the change: an allowlist, because the app's
    own holds keys under names nobody listed. (On Linux a program of the same user can
    still read what the app was started with from ``/proc``.)"""
    from dodaios.mcp.env_isolation import isolated_environment

    kept = {k: v for k, v in os.environ.items() if k.upper() in _TOOLCHAIN_ENV}
    env = {**kept, **isolated_environment()}
    # A folder of the change answers for no program name.
    folders = env.get("PATH", "").split(os.pathsep)
    outside = [f for f in folders if os.path.isabs(f) and not Path(f).is_relative_to(worktree)]
    env["PATH"] = os.pathsep.join(outside)
    paths = [str(worktree)]
    if (worktree / "src").is_dir():
        paths.insert(0, str(worktree / "src"))
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.setdefault("CI", "1")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _needs_setup(worktree: Path, argv: list[str]) -> bool:
    if argv and argv[0] in ("npm", "pnpm", "yarn"):
        return not (worktree / "node_modules").is_dir()
    return True


def run_tests(
    worktree: str | Path,
    *,
    setup: list[list[str]],
    tests: list[list[str]],
    test_timeout_s: float = TEST_TIMEOUT_S,
) -> tuple[bool, str]:
    """``(passed, detail)``. No test command is a failure, never a pass."""
    root = Path(worktree)
    if not tests:
        return False, "no test command"
    env = _env(root)
    for argv in setup:
        if not _needs_setup(root, argv):
            continue
        result = gitcmd.run(argv, root, timeout=SETUP_TIMEOUT_S, env=env)
        if not result.ok:
            return False, f"`{commands.shown(argv)}` failed:\n{result.tail()}"
    lines: list[str] = []
    for argv in tests:
        started = time.monotonic()
        result = gitcmd.run(argv, root, timeout=test_timeout_s, env=env)
        took = int(time.monotonic() - started)
        if not result.ok:
            return False, f"`{commands.shown(argv)}` failed after {took} s:\n{result.tail()}"
        lines.append(f"`{commands.shown(argv)}` passed in {took} s")
    return True, "\n".join(lines)
