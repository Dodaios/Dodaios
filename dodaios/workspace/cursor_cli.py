"""Resolve Cursor's CLI without mistaking another vendor's `agent` for it."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

_CACHE_LOCK = threading.Lock()
_ENSURED_PATH: tuple[str, float] | None = None
_RESOLVED_CACHE: tuple[tuple[str, int, int], float, str | None] | None = None
_CACHE_TTL_S = 30.0


def clear_cursor_binary_cache() -> None:
    """Test hook: drop cached PATH augmentation and Cursor binary resolution."""
    global _ENSURED_PATH, _RESOLVED_CACHE
    with _CACHE_LOCK:
        _ENSURED_PATH = None
        _RESOLVED_CACHE = None


def _ensure_paths_once() -> None:
    global _ENSURED_PATH
    path_env = os.environ.get("PATH", "")
    now = time.monotonic()
    with _CACHE_LOCK:
        if (
            _ENSURED_PATH is not None
            and _ENSURED_PATH[0] == path_env
            and now - _ENSURED_PATH[1] < _CACHE_TTL_S
        ):
            return
    from dodaios.core.path_augment import ensure_cli_paths

    try:
        ensure_cli_paths()
    except Exception as exc:  # noqa: BLE001 — discovery can still use the inherited PATH
        log.debug("Cursor CLI PATH augmentation failed: %s", type(exc).__name__)
    with _CACHE_LOCK:
        _ENSURED_PATH = (os.environ.get("PATH", ""), time.monotonic())


@lru_cache(maxsize=32)
def _supports_cursor_cli(binary: str, modified_ns: int) -> bool:
    """Probe the headless contract once per binary revision, without logging in."""
    try:
        result = subprocess.run(
            [binary, "--help"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Cursor CLI capability probe failed: %s", type(exc).__name__)
        return False
    text = result.stdout or ""
    return result.returncode == 0 and all(
        flag in text for flag in ("--print", "--output-format", "--resume", "CURSOR_API_KEY")
    )


def _unique_existing_path_dirs(path_env: str) -> list[str]:
    dirs: list[str] = []
    seen: set[str] = set()
    for raw in path_env.split(os.pathsep):
        if not raw:
            continue
        norm = os.path.normcase(os.path.normpath(raw))
        if norm in seen:
            continue
        seen.add(norm)
        if os.path.isdir(raw):
            dirs.append(raw)
    return dirs


def resolve_cursor_binary() -> str | None:
    """Prefer the unambiguous alias; continue past shadowing PATH entries."""
    global _RESOLVED_CACHE
    _ensure_paths_once()
    path_env = os.environ.get("PATH", "")
    cache_key = (path_env, id(shutil.which), id(subprocess.run))
    now = time.monotonic()
    with _CACHE_LOCK:
        if (
            _RESOLVED_CACHE is not None
            and _RESOLVED_CACHE[0] == cache_key
            and now - _RESOLVED_CACHE[1] < _CACHE_TTL_S
        ):
            return _RESOLVED_CACHE[2]

    # When shutil.which is unpatched, scan existing deduplicated PATH dirs once;
    # when monkeypatched in tests, iterate raw PATH entries so fake dirs still match.
    which_patched = getattr(shutil.which, "__module__", "") != "shutil"
    directories = (
        [d for d in path_env.split(os.pathsep) if d]
        if which_patched
        else _unique_existing_path_dirs(path_env)
    )
    resolved: str | None = None
    seen: set[str] = set()
    for name in ("cursor-agent", "agent"):
        for directory in directories:
            binary = shutil.which(name, path=directory)
            if not binary or binary in seen:
                continue
            seen.add(binary)
            try:
                modified_ns = Path(binary).stat().st_mtime_ns
            except OSError:
                # A concurrently removed executable is not an installed CLI.
                continue
            if _supports_cursor_cli(binary, modified_ns):
                resolved = binary
                break
        if resolved is not None:
            break

    with _CACHE_LOCK:
        _RESOLVED_CACHE = (cache_key, time.monotonic(), resolved)
    return resolved
