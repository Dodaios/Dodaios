"""SWR response cache for ``GET /api/outputs`` keyed on root mtimes and mission DB state."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar

from fastapi import Request

from dodaios.core.swr_cache import SwrCache

T = TypeVar("T")

_OUTPUTS_SWR: SwrCache[tuple[Any, ...], Any] = SwrCache(maxsize=16, name="outputs-list")
_OUTPUTS_STALE_S = 3.0
_OUTPUTS_EXPIRE_S = 120.0


def _stat_sig(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:  # missing dir or db file yields zero signature
        return (0, 0)


def _mission_manager_sig(mgr: Any) -> tuple[Any, ...]:
    if mgr is None:
        return ()
    store = getattr(mgr, "store", None)
    conn = getattr(store, "conn", None)
    changes = 0
    if conn is not None:
        try:
            changes = int(getattr(conn, "total_changes", 0))
        except (TypeError, ValueError, RuntimeError):  # closed or fake conn falls back to 0
            changes = 0
    db_path = getattr(store, "db_path", None) or getattr(store, "_db_path", None)
    if db_path is not None:
        p = Path(db_path)
        return (id(mgr), changes, _stat_sig(p), _stat_sig(Path(f"{p}-wal")))
    return (id(mgr), changes)


def outputs_cache_key(
    request: Request,
    roots: tuple[Path, ...],
    *,
    count_fn_id: int = 0,
) -> tuple[Any, ...]:
    """Fast cache key reflecting root directory changes and mission DB mutations."""
    roots_sig = tuple((str(r), _stat_sig(r)[0]) for r in roots)
    mgr = getattr(request.app.state, "mission_manager", None)
    return (roots_sig, _mission_manager_sig(mgr), count_fn_id)


async def get_or_build_outputs(
    request: Request,
    roots: tuple[Path, ...],
    builder: Callable[[], Awaitable[T]],
    *,
    count_fn_id: int = 0,
    archive: tuple[Any, ...] = (),
) -> T:
    """Serve cached ``OutputsResponse`` via SWR, refreshing stale entries off the hot path."""
    key = (*outputs_cache_key(request, roots, count_fn_id=count_fn_id), archive)
    return await _OUTPUTS_SWR.get_or_compute_async(
        key,
        builder,
        stale_after_s=_OUTPUTS_STALE_S,
        hard_expire_s=_OUTPUTS_EXPIRE_S,
    )


def invalidate_outputs_cache() -> None:
    """Drop all cached ``/api/outputs`` snapshots after a delete mutation."""
    _OUTPUTS_SWR.invalidate()
