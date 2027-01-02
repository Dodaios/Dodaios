"""The world's own time and ids, and the seal around a run of the world.

Folio stamps everything it writes with ``store.now_ms`` and names it with
``store.new_id``. In the simulated world both come from here: time is a
counter the driver moves (and that ticks one millisecond on every reading, so
no two stamps are equal and every order by time is total), and ids count up.
Nothing reads the real clock and nothing draws an unseeded random number, so a
seed fixes every byte ``folio.db`` holds.

While the world runs, :func:`sealed` also makes the four things a harness
must never do fail loudly: sleeping, reaching the network, starting a process
(git, a test command, a coding CLI) and asking a model. A breach is remembered
even when the code under test catches the exception (several of Folio's cleanup
steps catch everything on purpose), and :meth:`Seal.check` raises it once the
run is over. The world answers the few places where a run would reach git or
run a command itself (:mod:`.workshop`), through :meth:`Seal.swap`, so they are
put back with everything else when the seal ends.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Final

from loguru import logger

#: 2026-01-01 00:00 UTC: any fixed moment works, a realistic one keeps journal dates readable.
EPOCH_MS: Final[int] = 1_767_225_600_000


class WorldLeak(RuntimeError):
    """The world touched something outside itself: the real clock, the network, a model.

    Deliberately not an ``AssertionError``: a strict ``xfail`` that expects a property to
    fail must never swallow a leak as the expected failure.
    """


class SimClock:
    """Milliseconds of world time. Every reading ticks 1 ms; :meth:`advance` jumps ahead."""

    def __init__(self, start_ms: int = EPOCH_MS) -> None:
        self.ms = start_ms

    def __call__(self) -> int:
        self.ms += 1
        return self.ms

    def advance(self, ms: int) -> None:
        self.ms += ms

    def peek(self) -> int:
        """The time without ticking (for the harness's own bookkeeping)."""
        return self.ms


class SimIds:
    """Ids in the shape ``store.new_id`` gives them (12 hex characters), counted up."""

    def __init__(self) -> None:
        self.count = 0

    def __call__(self) -> str:
        self.count += 1
        return f"{self.count:012x}"


@dataclass
class Seal:
    """What broke the seal while the world ran; empty when nothing did."""

    leaks: list[str] = field(default_factory=list)
    #: ``(owner, name, value before)`` for every name the seal replaced, in order.
    swaps: list[tuple[Any, str, Any]] = field(default_factory=list, repr=False)

    def breach(self, what: str) -> WorldLeak:
        self.leaks.append(what)
        return WorldLeak(what)

    def check(self) -> None:
        if self.leaks:
            raise WorldLeak("the world reached outside itself: " + "; ".join(self.leaks))

    def swap(self, owner: Any, name: str, value: Any) -> None:
        """Replace ``owner.name`` with ``value`` until the seal ends."""
        self.swaps.append((owner, name, getattr(owner, name)))
        setattr(owner, name, value)

    def restore(self) -> None:
        for owner, name, value in reversed(self.swaps):
            setattr(owner, name, value)
        self.swaps.clear()


def _folio_modules() -> list[Any]:
    """Every loaded module of ``dodaios.folio``: each may hold its own name for the clock."""
    import dodaios.folio  # noqa: F401  # loads the package and the modules it imports

    return [
        module
        for name, module in sorted(sys.modules.items())
        if module is not None and (name == "dodaios.folio" or name.startswith("dodaios.folio."))
    ]


@contextmanager
def sealed(clock: SimClock, ids: SimIds) -> Iterator[Seal]:
    """World time and ids for Folio, and no sleep, network, process or model while inside."""
    from dodaios.folio import store
    from dodaios.self_build import brain

    seal = Seal()
    swap = seal.swap

    real_now, real_id = store.now_ms, store.new_id
    for module in _folio_modules():
        if getattr(module, "now_ms", None) is real_now:
            swap(module, "now_ms", clock)
        if getattr(module, "new_id", None) is real_id:
            swap(module, "new_id", ids)

    def no_sleep(seconds: float) -> None:
        raise seal.breach(f"time.sleep({seconds})")

    real_async_sleep = asyncio.sleep

    async def no_async_sleep(delay: float, result: Any = None) -> Any:
        if delay > 0:
            raise seal.breach(f"asyncio.sleep({delay})")
        return await real_async_sleep(0, result)

    def no_network(*args: Any, **kwargs: Any) -> Any:
        raise seal.breach(f"network access {args[1:2] or args[:1]}")

    def no_process(*args: Any, **kwargs: Any) -> Any:
        raise seal.breach(f"a process was started: {str(args[:1])[:120]}")

    async def no_model(system: str, prompt: str, max_tokens: int) -> str:
        raise seal.breach("a model was asked")

    swap(time, "sleep", no_sleep)
    swap(asyncio, "sleep", no_async_sleep)
    swap(socket, "create_connection", no_network)
    swap(socket, "getaddrinfo", no_network)
    swap(socket.socket, "connect", no_network)
    swap(socket.socket, "connect_ex", no_network)
    swap(subprocess, "Popen", no_process)
    swap(os, "system", no_process)
    swap(brain, "_override", no_model)
    # Thousands of runs end in a world: their log lines would bury a failing scenario's.
    logger.disable("dodaios")
    try:
        yield seal
    finally:
        logger.enable("dodaios")
        seal.restore()
