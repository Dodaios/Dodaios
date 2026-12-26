"""Unit tests for ``dodaios.core.swr_cache.SwrCache``."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from dodaios.core.swr_cache import SwrCache


def test_fresh_hit_skips_recompute() -> None:
    cache: SwrCache[str, int] = SwrCache(name="fresh")
    calls = 0

    def compute() -> int:
        nonlocal calls
        calls += 1
        return calls * 10

    assert cache.get_or_compute("k", compute, stale_after_s=30.0) == 10
    assert cache.get_or_compute("k", compute, stale_after_s=30.0) == 10
    assert calls == 1


def test_stale_hit_returns_immediately_and_refreshes_in_background() -> None:
    cache: SwrCache[str, str] = SwrCache(name="stale")
    assert cache.get_or_compute("k", lambda: "v1", stale_after_s=10.0) == "v1"

    # Age entry past stale_after_s without expiring hard_expire_s.
    cache._entries["k"] = (time.monotonic() - 20.0, "v1")  # noqa: SLF001

    started = threading.Event()
    release = threading.Event()
    bg_calls = 0

    def slow_compute() -> str:
        nonlocal bg_calls
        bg_calls += 1
        started.set()
        release.wait(timeout=3.0)
        return "v2"

    t0 = time.monotonic()
    # Multiple concurrent stale callers must return immediately and spawn only ONE refresh.
    assert cache.get_or_compute("k", slow_compute, stale_after_s=10.0, hard_expire_s=60.0) == "v1"
    assert cache.get_or_compute("k", slow_compute, stale_after_s=10.0, hard_expire_s=60.0) == "v1"
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5
    assert started.wait(timeout=2.0)

    release.set()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if cache.peek("k") == "v2":
            break
        time.sleep(0.01)
    assert cache.peek("k") == "v2"
    assert bg_calls == 1


def test_cold_miss_single_flight_deduplicates_thundering_herd() -> None:
    cache: SwrCache[str, int] = SwrCache(name="herd")
    started = threading.Event()
    release = threading.Event()
    calls = 0
    call_lock = threading.Lock()

    def compute() -> int:
        nonlocal calls
        with call_lock:
            calls += 1
        started.set()
        release.wait(timeout=3.0)
        return 42

    results: list[int] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(cache.get_or_compute("k", compute, stale_after_s=30.0))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    assert started.wait(timeout=2.0)
    time.sleep(0.03)
    release.set()
    for t in threads:
        t.join(timeout=3.0)

    assert not errors
    assert results == [42] * 6
    assert calls == 1


def test_background_refresh_exception_preserves_stale_value() -> None:
    cache: SwrCache[str, str] = SwrCache(name="err")
    assert cache.get_or_compute("k", lambda: "good", stale_after_s=10.0) == "good"
    cache._entries["k"] = (time.monotonic() - 20.0, "good")  # noqa: SLF001

    failed = threading.Event()

    def boom() -> str:
        failed.set()
        raise RuntimeError("upstream down")

    assert cache.get_or_compute("k", boom, stale_after_s=10.0, hard_expire_s=60.0) == "good"
    assert failed.wait(timeout=2.0)
    time.sleep(0.05)
    assert cache.peek("k") == "good"


def test_hard_expire_forces_sync_recompute() -> None:
    cache: SwrCache[str, str] = SwrCache(name="hard")
    assert cache.get_or_compute("k", lambda: "old", stale_after_s=1.0, hard_expire_s=5.0) == "old"
    cache._entries["k"] = (time.monotonic() - 10.0, "old")  # noqa: SLF001
    assert cache.get_or_compute("k", lambda: "new", stale_after_s=1.0, hard_expire_s=5.0) == "new"


def test_invalidate_and_force_refresh_and_epoch_fence() -> None:
    cache: SwrCache[str, str] = SwrCache(name="inv")
    assert cache.get_or_compute("a", lambda: "v1", stale_after_s=60.0) == "v1"
    assert cache.get_or_compute("b", lambda: "b1", stale_after_s=60.0) == "b1"

    assert cache.get_or_compute("a", lambda: "v2", stale_after_s=60.0, force_refresh=True) == "v2"
    assert cache.peek("a") == "v2"

    # Stale bg refresh started before invalidate() must NOT resurrect invalidated key.
    cache._entries["a"] = (time.monotonic() - 100.0, "v2")  # noqa: SLF001
    started = threading.Event()
    release = threading.Event()

    def slow_stale() -> str:
        started.set()
        release.wait(timeout=3.0)
        return "ghost"

    assert cache.get_or_compute("a", slow_stale, stale_after_s=10.0) == "v2"
    assert started.wait(timeout=2.0)
    cache.invalidate("a")
    assert cache.peek("a") is None
    release.set()
    time.sleep(0.05)
    assert cache.peek("a") is None
    assert cache.peek("b") == "b1"

    cache.invalidate()
    assert cache.peek("b") is None


def test_lru_eviction_caps_size() -> None:
    cache: SwrCache[int, int] = SwrCache(maxsize=3, name="lru")
    for i in range(3):
        cache.get_or_compute(i, lambda i=i: i * 10, stale_after_s=60.0)
    # Touch key 0 so key 1 becomes least recently used.
    assert cache.get_or_compute(0, lambda: 999, stale_after_s=60.0) == 0
    cache.get_or_compute(3, lambda: 30, stale_after_s=60.0)

    assert cache.peek(0) == 0
    assert cache.peek(1) is None
    assert cache.peek(2) == 20
    assert cache.peek(3) == 30


@pytest.mark.asyncio
async def test_async_swr_stale_and_single_flight() -> None:
    cache: SwrCache[str, str] = SwrCache(name="async")
    calls = 0
    gate = asyncio.Event()

    async def cold_compute() -> str:
        nonlocal calls
        calls += 1
        await gate.wait()
        return f"val-{calls}"

    t1 = asyncio.create_task(cache.get_or_compute_async("k", cold_compute, stale_after_s=10.0))
    t2 = asyncio.create_task(cache.get_or_compute_async("k", cold_compute, stale_after_s=10.0))
    await asyncio.sleep(0.02)
    gate.set()
    r1, r2 = await asyncio.gather(t1, t2)
    assert r1 == "val-1" and r2 == "val-1"
    assert calls == 1

    # Make stale and trigger async background refresh via sync callable (runs off-loop).
    cache._entries["k"] = (time.monotonic() - 20.0, "val-1")  # noqa: SLF001
    loop = asyncio.get_running_loop()
    refreshed = asyncio.Event()

    def sync_bg() -> str:
        loop.call_soon_threadsafe(refreshed.set)
        return "val-sync-bg"

    res = await cache.get_or_compute_async("k", sync_bg, stale_after_s=10.0)
    assert res == "val-1"
    await asyncio.wait_for(refreshed.wait(), timeout=3.0)
    # Give the background task one loop tick after sync_bg returns to store the value.
    await asyncio.sleep(0.02)
    assert cache.peek("k") == "val-sync-bg"
