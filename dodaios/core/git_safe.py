"""Cross-platform safe ``git`` invocation helpers.

Untrusted repositories can embed ``core.fsmonitor``, ``core.hooksPath``,
``diff.external``, ``core.sshCommand``, ``protocol.ext.allow``, or
clean/smudge filters inside ``.git/config``. Any passive ``git`` call executed
inside an unreviewed repository or worktree must disable those hooks and pass
``NO_WINDOW_CREATIONFLAGS`` + UTF-8 decoding with ``errors="replace"``.
"""

from __future__ import annotations

import os
from typing import Final

_BASE_SAFE_CONFIG: Final[tuple[str, ...]] = (
    "core.fsmonitor=false",
    "diff.external=",
    "protocol.ext.allow=never",
    "core.quotePath=false",
    "filter.*.clean=",
    "filter.*.smudge=",
)


def safe_git_prefix(*, allow_network: bool = False) -> list[str]:
    """Return a hardened ``git`` argv prefix that disables repo-config code execution.

    Uses ``os.devnull`` for ``core.hooksPath`` so both POSIX (``/dev/null``) and
    Windows (``NUL``) resolve cleanly.
    """
    argv: list[str] = [
        "git",
        "--no-pager",
        "-c",
        f"core.hooksPath={os.devnull}",
    ]
    for item in _BASE_SAFE_CONFIG:
        argv.extend(("-c", item))
    if not allow_network:
        argv.extend(("-c", "core.sshCommand=false"))
    return argv


def safe_git_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment dictionary suitable for non-interactive safe git calls."""
    env = dict(os.environ if base_env is None else base_env)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GCM_INTERACTIVE", "never")
    return env


def reject_option_arg(value: str, *, label: str = "git argument") -> str:
    """Reject empty or leading-dash values that could be parsed as git flags."""
    cleaned = (value or "").strip()
    if not cleaned or cleaned.startswith("-") or "\x00" in cleaned:
        raise ValueError(f"Invalid {label}: {value!r}")
    return cleaned


__all__ = [
    "reject_option_arg",
    "safe_git_env",
    "safe_git_prefix",
]
