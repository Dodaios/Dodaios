"""Where "Automatic" sends a new IDE workspace: weighted over this PC and computers.

Portions adapted from pingdotgg/t3code @ 12069ee (apps/web
LoadBalancingSettings.tsx: one share per switched-on machine, offered once at
least two machines can take work), MIT License, Copyright (c) 2026 T3 Tools
Inc. Resource scoring adapted from packages/client-runtime/src/load-balancing.ts
at 55644d739447a21fed03846d40cc4d30ec3efc26. This implementation uses normalized
one-minute load when the host only reports that measurement. Full text: third_party/t3code/LICENSE.

Opt-in: off by default. When on, the new-workspace dialog offers "Automatic"
and :func:`pick` chooses among this PC and every switched-on computer that is
online, in proportion to each one's share (never / less / normal / more). A
computer's share lives on its record (``placement_weight``); this PC's share
and the switch live in ``<user data>/computers/placement.json``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dodaios.computers.service import ComputerService

from dodaios.computers.models import Computer
from dodaios.core.paths import user_data_dir

log = logging.getLogger(__name__)

#: Share level -> relative weight. "More" is twice "normal", "less" half.
WEIGHTS: dict[int, int] = {0: 0, 1: 1, 2: 2, 3: 4}
_LOCK = threading.Lock()


@dataclass(frozen=True)
class PlacementSettings:
    enabled: bool = False
    #: This PC's share, on the same 0-3 scale as a computer's.
    local_weight: int = 2


def _path() -> Path:
    return user_data_dir() / "computers" / "placement.json"


def load() -> PlacementSettings:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:  # never set: the feature is off
        return PlacementSettings()
    except (OSError, ValueError) as exc:
        log.warning("computers: unreadable placement settings: %s", exc)
        return PlacementSettings()
    if not isinstance(data, dict):
        return PlacementSettings()
    weight = data.get("local_weight", 2)
    return PlacementSettings(
        enabled=bool(data.get("enabled", False)),
        local_weight=weight if isinstance(weight, int) and 0 <= weight <= 3 else 2,
    )


def save(settings: PlacementSettings) -> PlacementSettings:
    path = _path()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".placement.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(asdict(settings), handle)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return settings


def candidates(
    settings: PlacementSettings, computers: list[Computer]
) -> list[tuple[str | None, int]]:
    """``(computer id or None for this PC, weight)`` for every machine that may take work."""
    pool: list[tuple[str | None, int]] = []
    if WEIGHTS[settings.local_weight]:
        pool.append((None, WEIGHTS[settings.local_weight]))
    for computer in computers:
        weight = WEIGHTS.get(computer.placement_weight, 0)
        if computer.enabled and weight and computer.health.status == "online":
            pool.append((computer.id, weight))
    return pool


def pick(
    settings: PlacementSettings, computers: list[Computer], *, rng: random.Random | None = None
) -> str | None:
    """The machine a new workspace goes to; ``None`` is this PC.

    With nothing else to choose (every computer off, offline or at "never"),
    the answer is this PC, whatever its own share says.
    """
    pool = candidates(settings, computers)
    if not pool:
        return None
    chooser = rng or random.SystemRandom()
    ids = [machine for machine, _weight in pool]
    weights = [weight for _machine, weight in pool]
    return chooser.choices(ids, weights=weights, k=1)[0]


_FRESH_S = 15.0


def capacity(weight: int, cpus: int, busy: float, memory_used: float) -> float:
    """Weighted spare CPU scaled by free memory. Exclude saturated hosts."""
    if not (cpus > 0 and 0 <= busy < 0.95 and 0 <= memory_used < 95):
        return 0.0
    return WEIGHTS.get(weight, 0) * cpus * (1 - busy) * (1 - memory_used / 100)


def _local_capacity(weight: int) -> float:
    if not weight:
        return 0.0
    try:
        import psutil

        return capacity(
            weight,
            os.cpu_count() or 1,
            psutil.cpu_percent(interval=0.1) / 100,
            psutil.virtual_memory().percent,
        )
    except (ImportError, OSError, RuntimeError) as exc:
        log.info("No local resource measurements: %s", exc)
        return float(WEIGHTS[weight])


def _fresh(machine: Computer) -> bool:
    age = time.time() - (machine.health.checked_at or 0)
    return machine.health.status == "online" and -5 <= age <= _FRESH_S


def score(machine: Computer) -> float:
    if not (machine.enabled and machine.placement_weight and _fresh(machine)):
        return 0.0
    cpus = (machine.facts.cpu_count if machine.facts else None) or 1
    reading = machine.health
    if reading.disk_used_pct is not None and not 0 <= reading.disk_used_pct < 98:
        return 0.0
    # Some systems expose no load average or available memory. Still allow
    # them with a conservative estimate after a successful live runner check.
    load = reading.load_1m / cpus if reading.load_1m is not None else 0.5
    memory = reading.mem_used_pct if reading.mem_used_pct is not None else 50.0
    return capacity(machine.placement_weight, cpus, load, memory)


async def pick_live(
    settings: PlacementSettings,
    service: ComputerService,
    commands: dict[str, str],
) -> str | None:
    """Bound the entire decision. Never transfer files to a candidate while ranking it."""
    import asyncssh

    from dodaios.agentic_ide.remote import MoveError, preflight
    from dodaios.computers.remote_terminal import pool_for
    from dodaios.computers.service import ComputerError
    from dodaios.computers.ssh import SshError

    if not settings.enabled:
        return None
    slots = asyncio.Semaphore(4)

    async def rank(machine: Computer) -> float:
        try:
            async with asyncio.timeout(8.0), slots:
                if not _fresh(machine):
                    machine = await service.check(machine.id)
                if score(machine) <= 0:
                    return 0.0
                await preflight(pool_for(machine.id), {"git": "git", **commands}, machine.name)
                return score(service.get(machine.id))
        except (ComputerError, MoveError, SshError, OSError, asyncssh.Error) as exc:
            log.info("Automatic placement skipped %s: %s", machine.id, exc)
            return 0.0

    machines = [
        c
        for c in service.all()
        if c.enabled and c.placement_weight and c.health.status != "provisioning"
    ]
    if not machines:
        # Nothing to rank this PC against, so it is the answer. Measuring its
        # load first held "Create" for a tenth of a second (`_local_capacity`
        # samples the CPU over that long) to reach the same answer.
        return None
    scores = await asyncio.gather(
        asyncio.to_thread(_local_capacity, settings.local_weight),
        *(rank(machine) for machine in machines),
    )
    best = max(range(len(scores)), key=scores.__getitem__)
    if not best or not math.isfinite(scores[best]) or not scores[best]:
        return None
    chosen = service.get(machines[best - 1].id)
    return chosen.id if score(chosen) > 0 else None
