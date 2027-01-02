"""Frontend ``dist`` bundle freshness check.

Compares the newest source file modification time under
``dodaios/ui/web/frontend/src`` against ``dodaios/ui/web/dist/index.html`` to
classify the built SPA bundle as ``fresh``, ``stale``, or ``missing``.

Designed for fast health/diagnostic checks:

* Uses iterative ``os.scandir`` (reusing directory-entry stat metadata on
  Windows NTFS without extra syscalls per file) with optional short-circuiting.
* Fails open as ``fresh`` when ``frontend/src`` is absent (packaged wheel
  install where only the built ``dist/`` ships).
* Never exposes full filesystem paths — ``newest_source`` is strictly relative
  to ``frontend/src``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

log = logging.getLogger(__name__)

FreshnessStatus = Literal["fresh", "stale", "missing"]

_WEB_DIR = Path(__file__).resolve().parent
DEFAULT_SRC_DIR = _WEB_DIR / "frontend" / "src"
DEFAULT_DIST_INDEX = _WEB_DIR / "dist" / "index.html"

_SKIP_DIRS = frozenset({"node_modules", "__pycache__", ".git"})

_CACHE_LOCK = threading.Lock()
_CACHE_ENTRY: tuple[float, DistFreshness] | None = None


@dataclass(frozen=True, slots=True)
class DistFreshness:
    """Result of comparing ``frontend/src`` against ``dist/index.html``."""

    status: FreshnessStatus
    reason: str = ""
    dist_mtime: float | None = None
    newest_source_mtime: float | None = None
    newest_source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _newest_source_file(
    src_dir: Path, *, stop_after_mtime: float | None = None
) -> tuple[float | None, str]:
    """Return ``(newest_mtime, rel_posix_path)`` across ``src_dir`` via ``os.scandir``."""
    newest_mtime: float | None = None
    newest_rel = ""
    root_str = str(src_dir)
    stack: list[str] = [root_str]

    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in _SKIP_DIRS:
                                stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        # File disappeared or was locked mid-scan; skip safely.
                        continue
                    if newest_mtime is None or mtime > newest_mtime:
                        newest_mtime = mtime
                        newest_rel = os.path.relpath(entry.path, root_str).replace("\\", "/")
                        if stop_after_mtime is not None and mtime > stop_after_mtime:
                            return newest_mtime, newest_rel
        except OSError:
            # Directory became unreadable mid-scan; return what was observed.
            continue

    return newest_mtime, newest_rel


def check_dist_freshness(
    *,
    src_dir: Path | None = None,
    dist_index: Path | None = None,
    short_circuit: bool = False,
) -> DistFreshness:
    """Compare newest source mtime in ``frontend/src`` against ``dist/index.html``."""
    target_src = DEFAULT_SRC_DIR if src_dir is None else src_dir
    target_index = DEFAULT_DIST_INDEX if dist_index is None else dist_index

    try:
        dist_mtime = target_index.stat().st_mtime
    except OSError as exc:
        log.debug("dist_freshness: dist index %s unavailable (%s)", target_index, exc)
        return DistFreshness(status="missing", reason="dist/index.html is missing.")

    if not target_src.is_dir():
        # Packaged wheel without frontend sources: fail open as fresh.
        return DistFreshness(
            status="fresh",
            reason="packaged_without_source",
            dist_mtime=dist_mtime,
        )

    stop_at = dist_mtime if short_circuit else None
    newest_mtime, newest_rel = _newest_source_file(target_src, stop_after_mtime=stop_at)
    if newest_mtime is not None and newest_mtime > dist_mtime:
        return DistFreshness(
            status="stale",
            reason="Frontend source files are newer than dist/index.html.",
            dist_mtime=dist_mtime,
            newest_source_mtime=newest_mtime,
            newest_source=newest_rel,
        )
    return DistFreshness(
        status="fresh",
        dist_mtime=dist_mtime,
        newest_source_mtime=newest_mtime,
        newest_source=newest_rel,
    )


def cached_dist_freshness(*, ttl_s: float = 2.0) -> DistFreshness:
    """Return a short-TTL cached freshness snapshot for fast ``/api/health`` probes."""
    global _CACHE_ENTRY
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE_ENTRY is not None and (now - _CACHE_ENTRY[0]) < ttl_s:
            return _CACHE_ENTRY[1]
    result = check_dist_freshness(short_circuit=True)
    with _CACHE_LOCK:
        _CACHE_ENTRY = (time.monotonic(), result)
    return result


def clear_cache() -> None:
    """Drop the cached freshness snapshot (used by tests)."""
    global _CACHE_ENTRY
    with _CACHE_LOCK:
        _CACHE_ENTRY = None


__all__ = [
    "DEFAULT_DIST_INDEX",
    "DEFAULT_SRC_DIR",
    "DistFreshness",
    "FreshnessStatus",
    "cached_dist_freshness",
    "check_dist_freshness",
    "clear_cache",
]
