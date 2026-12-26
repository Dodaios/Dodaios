"""``/api/agent-runtimes`` — Hermes / OpenClaw status, install and update.

The create dialog reads these to show whether Hermes or OpenClaw is ready
or being set up. Setup and updates run the runtimes' own official tools and
start on their own (``agent_runtimes.manager``): picking a runtime sends
``ensure``.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request

from dodaios.agent_runtimes import RUNTIME_NAMES, manager
from dodaios.agent_runtimes.model_map import (
    access_choices,
    subscription_providers,
    supported_providers,
    usable_providers,
)
from dodaios.core.swr_cache import SwrCache

router = APIRouter(prefix="/api/agent-runtimes", tags=["agent-runtimes"])

#: Keyring + provider usability cached via SWR (stale after 30 s, hard expire 600 s);
#: invalidated immediately on ``secret_generation()`` change or ``refresh=True``.
_USABLE_SWR: SwrCache[tuple[Any, ...], tuple[list[str], dict[str, Any]]] = SwrCache(
    maxsize=8, name="agent-runtimes-usable"
)
_USABLE_STALE_S = 30.0
_USABLE_EXPIRE_S = 600.0


class _CompatUsableCache(list[Any]):
    """Legacy cache-reset shim so ``routes._USABLE_CACHE[:] = ...`` invalidates SWR."""

    def __setitem__(self, index: Any, value: Any) -> None:
        super().__setitem__(index, value)
        _USABLE_SWR.invalidate()


_USABLE_CACHE: list[Any] = _CompatUsableCache([float("-inf"), -1, [], {}])


def _compute_usable_bundle(config: Any | None) -> tuple[list[str], dict[str, Any]]:
    if config is None:
        from dodaios.core.config import load_config

        config = load_config()
    return usable_providers(config), access_choices()


@router.get("")
async def list_agent_runtimes(request: Request, refresh: bool = False) -> dict[str, Any]:
    """Every external runtime: installed, version, ready, problem, setup job,
    plus the Dodaios providers an agent on such a runtime can use right now
    (``supported_providers``: saved key or local server; ``all_providers``:
    every provider the runtimes can drive once connected; ``access``: for a
    provider that can pay two ways, which ways work now — ``"api"`` and/or
    ``"subscription"``). ``login_providers`` (seats billed as Extra Usage) and
    ``access_blocked`` (a way refused for Extra Usage) stay empty for older
    clients: the Claude subscription runs only through the official Claude
    CLI, on the plan, never as Extra Usage."""
    from dodaios.core.config import secret_generation

    config = getattr(request.app.state, "config", None)
    cache_key = (
        secret_generation(),
        id(config),
        id(usable_providers),
        id(access_choices),
    )
    runtimes, (usable, choices) = await asyncio.gather(
        manager.statuses(refresh=refresh),
        _USABLE_SWR.get_or_compute_async(
            cache_key,
            lambda: _compute_usable_bundle(config),
            stale_after_s=_USABLE_STALE_S,
            hard_expire_s=_USABLE_EXPIRE_S,
            force_refresh=refresh,
        ),
    )
    return {
        "runtimes": runtimes,
        "supported_providers": list(usable),
        "all_providers": sorted(supported_providers()),
        "subscription_providers": sorted(subscription_providers()),
        "login_providers": [],
        "access": dict(choices),
        "access_blocked": {},
    }


@router.post(
    "/{runtime}/{action}",
    # Downloads and runs the project's installer / updater and stops the
    # runtime's running processes: the CLI asks before sending it.
    openapi_extra={"x-jarvis-dangerous": True},
)
async def run_agent_runtime_setup(
    runtime: str, action: Literal["install", "update", "ensure"]
) -> dict[str, Any]:
    """Start the runtime's official installer or updater. ``ensure`` starts
    whichever one it needs (``job`` is ``null`` when it is ready already);
    the create dialog sends it as soon as Hermes or OpenClaw is picked."""
    if runtime not in RUNTIME_NAMES:
        raise HTTPException(404, f"unknown runtime {runtime!r}")
    if action == "ensure":
        found = await manager.ensure(runtime)
        return {"job": found.to_dict() if found is not None else None}
    return {"job": (await manager.start(runtime, action)).to_dict()}


@router.get("/{runtime}/job")
def agent_runtime_job(runtime: str) -> dict[str, Any]:
    """The running or last setup job of one runtime (``null`` when none)."""
    if runtime not in RUNTIME_NAMES:
        raise HTTPException(404, f"unknown runtime {runtime!r}")
    current = manager.job(runtime)
    return {"job": current.to_dict() if current is not None else None}
