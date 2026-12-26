"""Isolate short-lived microphone work from the shared desktop I/O queue."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Sequence
from functools import cache
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from anyio import CapacityLimiter
    from anyio.lowlevel import RunVar

_T = TypeVar("_T")


@cache
def _capacity() -> RunVar[tuple[CapacityLimiter, CapacityLimiter]]:
    from anyio.lowlevel import RunVar

    return RunVar("microphone_io")


def submit(fn: Callable[..., _T], *args: object, closing: bool = False) -> asyncio.Task[_T]:
    """Reuse the desktop's warm workers with independent limits for opens and closes.

    A slow native close must not consume the last slot a subsequent open
    needs. The capture's device guard still decides when an open is safe.
    """
    from anyio import CapacityLimiter, to_thread

    key = _capacity()
    limits = key.get(None)
    if limits is None:
        limits = (CapacityLimiter(2), CapacityLimiter(2))
        key.set(limits)
    opens, closes = limits
    return asyncio.create_task(to_thread.run_sync(fn, *args, limiter=closes if closing else opens))


def candidates(
    preferred: list[int | str | None],
    rate: int,
    priority: Sequence[str],
    *,
    pinned: bool,
) -> Iterator[tuple[int | str | None, int, bool]]:
    """One lazy attempt per worker call. A healthy mic never scans its alternatives."""
    from dodaios.audio import capture

    primary = preferred[0]
    if isinstance(primary, int):
        try:
            for index in capture._fallback_input_devices(primary):
                if index not in preferred:
                    preferred.append(index)
                    yield index, rate, False
        except (OSError, ValueError, TypeError, IndexError, RuntimeError) as exc:
            capture._log.debug("Mic host-API fallback enumeration failed: {}", exc)
    for device in preferred:
        for native in capture._native_input_rates(device, rate):
            yield device, native, False
    if pinned:
        return
    alternates = [
        index for index in capture._ranked_input_device_indices(priority) if index not in preferred
    ]
    for device in alternates:
        yield device, rate, True
    for device in alternates:
        for native in capture._native_input_rates(device, rate):
            yield device, native, True
