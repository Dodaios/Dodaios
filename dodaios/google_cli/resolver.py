"""Resolve which official Google agent CLI to drive, and how to invoke it.

Order: Antigravity ``agy`` (the official successor, 2026-06) > the Gemini CLI on
PATH > the npm-global Gemini bundle via ``node`` (covers a broken PATH shim).
Returns ``None`` when no official binary is present — the caller then reports the
provider as not installed.

Cross-platform (CLOUD.md Rule #1): pure stdlib, capability-probed via
``shutil.which``, never raises on a probe. Only the official binary is ever
invoked — the stored OAuth token is never read to make our own HTTP request
(Google ToS).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Final

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

# Binary name + platform shim variants. ``shutil.which`` honors PATHEXT, so the
# bare name usually resolves; the explicit variants are belt-and-suspenders.
_AGY: tuple[str, ...] = ("agy", "agy.exe")
_GEMINI: tuple[str, ...] = ("gemini", "gemini.cmd", "gemini.exe")

# The bundle path inside any npm-global node_modules root.
_BUNDLE_REL = os.path.join("@google", "gemini-cli", "bundle", "gemini.js")


@dataclass(frozen=True)
class GoogleCli:
    """A resolved official Google CLI and the argv prefix used to invoke it."""

    kind: str  # "agy" | "gemini"
    argv_prefix: list[str] = field(default_factory=list)
    version: str | None = None


def _npm_global_roots() -> list[str]:
    """Well-known npm-global ``node_modules`` roots, platform-aware (no subprocess).

    On Windows the global root is ``%APPDATA%\\npm\\node_modules``; on POSIX it is
    one of the standard prefixes. Probing these directly avoids calling ``npm``,
    which on Windows is a ``.cmd`` shim that ``subprocess`` cannot launch without
    a shell (it would raise ``FileNotFoundError`` and we'd find nothing).
    """
    roots: list[str] = []
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            roots.append(os.path.join(appdata, "npm", "node_modules"))
    else:
        home = os.path.expanduser("~")
        roots += [
            "/usr/local/lib/node_modules",
            "/usr/lib/node_modules",
            "/opt/homebrew/lib/node_modules",  # Homebrew on Apple Silicon
            os.path.join(home, ".npm-global", "lib", "node_modules"),
        ]
        # Version managers (nvm/fnm/volta) install the global bundle under a
        # per-version dir — glob the newest. Only bites when the PATH shim is
        # broken (else `npm root -g` / `which gemini` already resolve), but a
        # fresh Mac/Linux user on nvm/Homebrew is the common case.
        import glob

        for pattern in (
            os.path.join(home, ".nvm", "versions", "node", "*", "lib", "node_modules"),
            os.path.join(
                home, ".local", "share", "fnm", "node-versions", "*",
                "installation", "lib", "node_modules",
            ),
            os.path.join(
                home, ".volta", "tools", "image", "node", "*", "lib", "node_modules"
            ),
        ):
            roots += sorted(glob.glob(pattern), reverse=True)
    return roots


def _default_npm_bundle(
    *,
    roots: list[str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    isfile: Callable[[str], bool] = os.path.isfile,
) -> str | None:
    """Path to the npm-global Gemini bundle, or ``None``. Best-effort, never raises.

    Covers this machine's broken-shim case: ``@google/gemini-cli`` is installed
    but its ``gemini``/``gemini.cmd`` PATH shims are stale npm temp files, so
    ``shutil.which`` misses it. We can still drive ``node <bundle>/gemini.js``.

    Probes the well-known roots directly; additionally consults ``npm root -g``
    only where ``npm`` resolves to a *real* executable (POSIX), never a Windows
    ``.cmd``/``.ps1`` shim that ``subprocess`` cannot run without a shell.
    """
    candidates = list(roots) if roots is not None else _npm_global_roots()
    npm = which("npm")
    if npm and not npm.lower().endswith((".cmd", ".ps1", ".bat")):
        try:
            out = subprocess.run(
                [npm, "root", "-g"],
                capture_output=True,
                text=True,
                timeout=5.0,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            ).stdout.strip()
            if out:
                candidates.append(out)
        except (OSError, subprocess.SubprocessError):
            pass
    for root in candidates:
        bundle = os.path.join(root, _BUNDLE_REL)
        if isfile(bundle):
            return bundle
    return None


def _agy_install_roots() -> list[str]:
    """Well-known native Antigravity install locations outside the live PATH.

    The official installer uses ``~/.local/bin`` on POSIX and
    ``%LOCALAPPDATA%\\agy\\bin`` on Windows. Legacy WinGet locations remain as
    compatibility probes. Direct probing also protects worker paths that call
    this resolver without first augmenting the process PATH.
    """
    roots: list[str] = [os.path.join(os.path.expanduser("~"), ".local", "bin")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.insert(0, os.path.join(local, "agy", "bin"))
        roots.append(os.path.join(local, "Microsoft", "WinGet", "Links"))
        pkgs = os.path.join(local, "Microsoft", "WinGet", "Packages")
        with suppress(OSError):
            for entry in os.listdir(pkgs):
                if entry.startswith("Google.AntigravityCLI"):
                    roots.append(os.path.join(pkgs, entry))
    return roots


def _default_agy_path(
    *,
    roots: list[str] | None = None,
    isfile: Callable[[str], bool] = os.path.isfile,
) -> str | None:
    """Path to a native ``agy`` binary, or ``None``. Best-effort, never raises."""
    names = ("agy.exe", "agy") if sys.platform == "win32" else ("agy", "agy.exe")
    for root in roots if roots is not None else _agy_install_roots():
        for name in names:
            cand = os.path.join(root, name)
            if isfile(cand):
                return cand
    return None


def voice_cli_path() -> str | None:
    """Prefer the native installer binary over shell wrappers with extra flags."""
    installed = _default_agy_path()
    if installed and (sys.platform != "win32" or installed.lower().endswith(".exe")):
        return installed
    return shutil.which("agy.exe" if sys.platform == "win32" else "agy")


def resolve_google_cli(
    *,
    which: Callable[[str], str | None] = shutil.which,
    npm_bundle: Callable[[], str | None] = _default_npm_bundle,
    agy_path: Callable[[], str | None] = _default_agy_path,
) -> GoogleCli | None:
    """Resolve the preferred official Google CLI. ``which``/``npm_bundle``/
    ``agy_path`` are injectable seams for tests. Order: Antigravity ``agy`` (on
    PATH, then its native install dirs) > Gemini CLI (on PATH, then npm bundle)."""
    for name in _AGY:
        path = which(name)
        if path:
            return GoogleCli(kind="agy", argv_prefix=[path])
    agy = agy_path()
    if agy:
        return GoogleCli(kind="agy", argv_prefix=[agy])
    for name in _GEMINI:
        path = which(name)
        if path:
            return GoogleCli(kind="gemini", argv_prefix=[path])
    bundle = npm_bundle()
    if bundle:
        node = which("node") or "node"
        return GoogleCli(kind="gemini", argv_prefix=[node, bundle])
    return None


# ---------------------------------------------------------------------------
# Live probes: version + flag capability
# ---------------------------------------------------------------------------
#
# The adapters are written against a moving target: ``agy`` is a closed binary
# that self-updates, and a release can add OR remove flags. agy 1.0.8 predated
# ``--output-format``/``--mode``/``--effort``, so every headless turn died at
# Go flag parsing with exit 2 before the prompt was ever read (live
# 2026-11-30). The probes below let callers fail with an actionable "run
# ``agy update``" instead of a bare exit code. Both are best-effort: a probe
# that cannot run returns ``None`` and callers must not block on it.

_PROBE_TIMEOUT_S: Final[float] = 5.0
_FLAG_RE: Final[re.Pattern[str]] = re.compile(r"--([A-Za-z][\w-]*)")

_probe_lock = threading.Lock()
#: (argv, probe-arg) -> (binary stamp, captured text). Only definitive answers
#: are cached — a failed spawn is retried on the next call.
_probe_cache: dict[tuple[tuple[str, ...], str], tuple[tuple, str]] = {}


def _binary_stamp(argv: list[str]) -> tuple:
    """(mtime, size) of the binary and the trailing file arg, for cache keys."""
    stamps: list[tuple[int, int] | None] = []
    for path in (argv[0], argv[-1]):
        try:
            st = os.stat(path)
            stamps.append((st.st_mtime_ns, st.st_size))
        except OSError:  # noqa: BLE001 - a vanished binary just means "no stamp"; the probe re-runs and fails on its own
            stamps.append(None)
    return tuple(stamps)


def _probe_text(argv: list[str], arg: str) -> str | None:
    """stdout of ``<argv> <arg>`` — cached per binary stamp; ``None`` on failure."""
    key = (tuple(argv), arg)
    stamp = _binary_stamp(argv)
    with _probe_lock:
        hit = _probe_cache.get(key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    try:
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [*argv, arg],
            capture_output=True,
            timeout=_PROBE_TIMEOUT_S,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError):  # noqa: BLE001 - a probe that cannot spawn must not break resolution; callers treat None as "unknown"
        return None
    text = (proc.stdout or b"").decode("utf-8", errors="replace")
    if not text.strip():
        text = (proc.stderr or b"").decode("utf-8", errors="replace")
    if proc.returncode != 0 and not text.strip():
        return None
    with _probe_lock:
        _probe_cache[key] = (stamp, text)
    return text


def cli_version(cli: GoogleCli) -> str | None:
    """Best-effort ``<cli> --version`` first line, cached per binary stamp."""
    text = _probe_text(list(cli.argv_prefix), "--version")
    if text is None:
        return None
    for line in text.splitlines():
        line = line.strip()
        # A failed ``--version`` prints the usage dump instead of a version.
        if line and not line.lower().startswith(("usage", "flags provided", "error")):
            return line[:120]
    return None


#: Long flags the agent-chat and subscription-brain adapters may send to
#: ``agy``. Conditional ones (``--model``/``--effort``/``--mode``) are included
#: anyway: an agy old enough to lack them cannot serve those turns, and failing
#: fast with an update hint beats an exit-2 flag-parse crash mid-turn.
AGY_TURN_FLAGS: Final[tuple[str, ...]] = (
    "--output-format",
    "--add-dir",
    "--print-timeout",
    "--dangerously-skip-permissions",
    "--mode",
    "--model",
    "--effort",
    "--conversation",
)

#: The smaller set the Phase-6 mission worker sends (``--print`` prompt, no
#: stream-json). agy 1.0.x already satisfies it, so the worker keeps working on
#: older installs the chat/brain paths cannot.
AGY_WORKER_FLAGS: Final[tuple[str, ...]] = (
    "--print",
    "--add-dir",
    "--print-timeout",
    "--dangerously-skip-permissions",
)


def cli_missing_flags(cli: GoogleCli, flags: tuple[str, ...]) -> list[str] | None:
    """Required ``flags`` absent from ``<cli> --help``.

    agy only: the Gemini CLI's flag names differ, so a gemini-kind result is
    ``None`` (unknown — never block on it). ``None`` also means the help probe
    could not run; an empty list means every flag is present.
    """
    if cli.kind != "agy":
        return None
    text = _probe_text(list(cli.argv_prefix), "--help")
    if text is None:
        return None
    present = {f"--{m}" for m in _FLAG_RE.findall(text)}
    return [f for f in flags if f not in present]


def google_cli_compatibility_issue(
    cli: GoogleCli, flags: tuple[str, ...] = AGY_TURN_FLAGS
) -> str | None:
    """Actionable reason the resolved CLI cannot serve the adapters, or None.

    ``None`` covers "compatible", "not an agy" and "probe could not answer" —
    a probe that cannot run never blocks a turn.
    """
    missing = cli_missing_flags(cli, flags)
    if not missing:
        return None
    version = cli_version(cli)
    name = f"Antigravity CLI {version}" if version else "The installed Antigravity CLI"
    return (
        f"{name} is too old for Dodaios (missing {' '.join(missing)}). "
        "Update it with `agy update` or reinstall from "
        "https://antigravity.google, then try again."
    )
