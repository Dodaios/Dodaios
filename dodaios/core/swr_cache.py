"""Thread-safe Stale-While-Revalidate (SWR) cache with single-flight deduplication."""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar, cast

log = logging.getLogger(__name__)
K = TypeVar("K")
V = TypeVar("V")


class _SyncFlight(Generic[V]):
    __slots__ = ("error", "event", "value")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.value: V | None = None
        self.error: BaseException | None = None


def _consume_task_exc(task: asyncio.Task[object]) -> None:
    if not task.cancelled():
        task.exception()


async def _invoke_async(fn: Callable[[], V | Awaitable[V]]) -> V:
    if inspect.iscoroutinefunction(fn):
        return await fn()
    res = await asyncio.to_thread(fn)
    return await res if inspect.isawaitable(res) else cast(V, res)


class SwrCache(Generic[K, V]):
    """Bounded LRU Stale-While-Revalidate cache for sync and async callers."""

    def __init__(self, *, maxsize: int = 64, name: str = "swr") -> None:
        self._maxsize = max(1, int(maxsize))
        self._name = name
        self._lock = threading.Lock()
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._inflight_sync: dict[K, _SyncFlight[V]] = {}
        self._inflight_async: dict[tuple[int, K], asyncio.Task[V]] = {}
        self._bg_refreshing: set[K] = set()
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._global_gen = 0
        self._key_gen: dict[K, int] = {}

    def _epoch_locked(self, key: K) -> tuple[int, int]:
        return (self._global_gen, self._key_gen.get(key, 0))

    def _store_locked(self, key: K, value: V, epoch: tuple[int, int]) -> None:
        if self._epoch_locked(key) != epoch:
            return
        self._entries[key] = (time.monotonic(), value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._maxsize:
            self._entries.popitem(last=False)

    def _lookup_locked(
        self, key: K, stale_after_s: float, hard_expire_s: float | None, force_refresh: bool
    ) -> tuple[str, V | None]:
        entry = None if force_refresh else self._entries.get(key)
        if entry is None:
            return ("miss", None)
        age = time.monotonic() - entry[0]
        if hard_expire_s is not None and age >= hard_expire_s:
            return ("miss", None)
        self._entries.move_to_end(key)
        return ("fresh", entry[1]) if age < stale_after_s else ("stale", entry[1])

    def _start_bg_sync(self, key: K, compute_fn: Callable[[], V], epoch: tuple[int, int]) -> None:
        def _worker() -> None:
            try:
                value = compute_fn()
                with self._lock:
                    self._store_locked(key, value, epoch)
            except Exception:  # noqa: BLE001  # broad-except: background SWR refresh must preserve stale entry
                log.debug("SWR '%s' bg refresh failed for %r", self._name, key, exc_info=True)
            finally:
                with self._lock:
                    self._bg_refreshing.discard(key)

        threading.Thread(target=_worker, name=f"swr-{self._name}", daemon=True).start()

    def get_or_compute(
        self, key: K, compute_fn: Callable[[], V], *,
        stale_after_s: float, hard_expire_s: float | None = None, force_refresh: bool = False,
    ) -> V:
        """Return cached value (serving stale while refreshing in background) or compute."""
        with self._lock:
            status, cached = self._lookup_locked(key, stale_after_s, hard_expire_s, force_refresh)
            if status == "fresh":
                return cast(V, cached)
            if status == "stale":
                if key not in self._bg_refreshing and key not in self._inflight_sync:
                    self._bg_refreshing.add(key)
                    self._start_bg_sync(key, compute_fn, self._epoch_locked(key))
                return cast(V, cached)
            existing = None if force_refresh else self._inflight_sync.get(key)
            if existing is not None:
                flight, is_leader, epoch = existing, False, (0, 0)
            else:
                flight, is_leader, epoch = _SyncFlight[V](), True, self._epoch_locked(key)
                self._inflight_sync[key] = flight
        if not is_leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return cast(V, flight.value)
        try:
            value = compute_fn()
        except BaseException as exc:  # broad-except: propagate leader failure to single-flight waiters before re-raising
            flight.error = exc
            flight.event.set()
            with self._lock:
                if self._inflight_sync.get(key) is flight:
                    del self._inflight_sync[key]
            raise
        with self._lock:
            self._store_locked(key, value, epoch)
            if self._inflight_sync.get(key) is flight:
                del self._inflight_sync[key]
        flight.value = value
        flight.event.set()
        return value

    def _schedule_bg_async(
        self, loop: asyncio.AbstractEventLoop, key: K,
        compute_fn: Callable[[], V | Awaitable[V]], epoch: tuple[int, int],
    ) -> None:
        async def _worker() -> None:
            try:
                value = await _invoke_async(compute_fn)
                with self._lock:
                    self._store_locked(key, value, epoch)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001  # broad-except: background SWR refresh must preserve stale entry
                log.debug("SWR '%s' async bg refresh failed for %r", self._name, key, exc_info=True)
            finally:
                with self._lock:
                    self._bg_refreshing.discard(key)

        task = loop.create_task(_worker())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def get_or_compute_async(
        self, key: K, compute_fn: Callable[[], V | Awaitable[V]], *,
        stale_after_s: float, hard_expire_s: float | None = None, force_refresh: bool = False,
    ) -> V:
        """Async SWR lookup; runs sync callables off-loop via ``asyncio.to_thread``."""
        loop = asyncio.get_running_loop()
        flight_key = (id(loop), key)
        with self._lock:
            status, cached = self._lookup_locked(key, stale_after_s, hard_expire_s, force_refresh)
            if status == "fresh":
                return cast(V, cached)
            if status == "stale":
                if key not in self._bg_refreshing and flight_key not in self._inflight_async:
                    self._bg_refreshing.add(key)
                    self._schedule_bg_async(loop, key, compute_fn, self._epoch_locked(key))
                return cast(V, cached)
            task = None if force_refresh else self._inflight_async.get(flight_key)
            if task is None or task.done():
                epoch = self._epoch_locked(key)

                async def _run_cold() -> V:
                    try:
                        value = await _invoke_async(compute_fn)
                        with self._lock:
                            self._store_locked(key, value, epoch)
                        return value
                    finally:
                        with self._lock:
                            if self._inflight_async.get(flight_key) is asyncio.current_task():
                                del self._inflight_async[flight_key]

                task = loop.create_task(_run_cold())
                task.add_done_callback(_consume_task_exc)
                self._inflight_async[flight_key] = task
        return await asyncio.shield(task)

    def invalidate(self, key: K | None = None) -> None:
        """Remove one key or clear the entire cache and fence in-flight writes."""
        with self._lock:
            if key is None:
                self._entries.clear()
                self._key_gen.clear()
                self._global_gen += 1
                return
            self._entries.pop(key, None)
            self._key_gen[key] = self._key_gen.get(key, 0) + 1
            if len(self._key_gen) > self._maxsize * 4:
                self._key_gen.clear()
                self._global_gen += 1

    def invalidate_where(self, predicate: Callable[[K], bool]) -> int:
        """Invalidate every cached key matching *predicate*. Returns count removed."""
        with self._lock:
            victims = [k for k in self._entries if predicate(k)]
            for key in victims:
                self._entries.pop(key, None)
                self._key_gen[key] = self._key_gen.get(key, 0) + 1
            return len(victims)

    def put(self, key: K, value: V) -> None:
        """Seed or overwrite a cached entry directly."""
        with self._lock:
            self._store_locked(key, value, self._epoch_locked(key))

    def peek(self, key: K) -> V | None:
        """Return the cached value without triggering a refresh, or None."""
        with self._lock:
            entry = self._entries.get(key)
            return entry[1] if entry is not None else None
