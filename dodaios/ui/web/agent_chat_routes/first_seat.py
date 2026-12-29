"""The seat the first chat starts on once setup is done: one that can answer here.

The lead conversation is created with the app's first paint, before the person
connected anything, on the first row of the provider catalog. Setup ends by
moving that still unused conversation to a provider that works on this computer.
"""

from __future__ import annotations

import asyncio
from typing import Any

from dodaios.agent_chat import lead
from dodaios.agent_chat.catalog import API_KEY_ACCOUNT, provider_row, rows_for
from dodaios.agent_chat.effort import default_effort
from dodaios.agentic_ide import default_selection as ds
from dodaios.ui.web import agent_chat_routes as _r


def _used(svc: Any, session: Any) -> bool:
    """Whether the person already wrote in this conversation (a cleared one counts)."""
    if not session.message_count:
        return False
    return any(
        event["kind"] == "user_message" and not event["payload"].get("origin")
        for event in svc.store.list_events(session.session_id, include_cleared=True)
    )


def _cli_seat(candidate: ds.CodingAgentCandidate) -> dict[str, str]:
    """The seat of a coding CLI: its active login, or the one that is signed in."""
    auth = ds.probe_auth(candidate.cli)
    subscriptions = auth.connected_subscriptions
    active = not subscriptions or auth.active_account_id in subscriptions
    return {
        "provider": candidate.provider_id,
        "model": candidate.preferred_model,
        "account_id": "" if active else subscriptions[0],
    }


async def _key_seat(cfg: Any, provider: str) -> dict[str, str] | None:
    """The seat of a saved API key the provider has not refused."""
    from dodaios.core.config import get_provider_secret
    from dodaios.ui.web.provider_routes import provider_health

    if not await asyncio.to_thread(get_provider_secret, provider):
        return None
    if (await provider_health(cfg, provider)).status == "error":
        return None
    # A row with a CLI and a key runs its CLI unless the seat names the key.
    row = provider_row(provider)
    return {"provider": provider, "account_id": API_KEY_ACCOUNT if row and row.agent else ""}


async def _local_seat(cfg: Any) -> dict[str, str] | None:
    """The seat of the local model setup offers, once it is downloaded and served."""
    from dodaios.brain.ollama_quickstart import quickstart_plan

    plan = await quickstart_plan(cfg)
    if plan["server_reachable"] and plan["installed"]:
        return {"provider": "ollama", "model": plan["model"]}
    return None


async def _picked_seat(
    cfg: Any, clis: list[ds.CodingAgentCandidate], pick: str, model: str
) -> dict[str, str] | None:
    """The seat of what the person connected in setup, when it can answer."""
    row = next((r for r in rows_for(lead.SURFACE) if r.id == pick), None)
    if row is not None and row.keyless and model:
        return {"provider": pick, "model": model}
    for candidate in clis:
        if pick in (candidate.provider_id, candidate.cli):
            return await asyncio.to_thread(_cli_seat, candidate)
    return await _key_seat(cfg, pick) if row is not None else None


def _on_a_plan(candidate: ds.CodingAgentCandidate) -> bool:
    """Whether a confirmed subscription login can take a message right now."""
    return candidate.auth_state == ds.AUTH_SUBSCRIPTION and candidate.health_state in (
        ds.HEALTH_HEALTHY,
        ds.HEALTH_DEGRADED,
    )


async def usable_seat(svc: Any, cfg: Any, pick: str = "", model: str = "") -> dict[str, str] | None:
    """What the person connected in setup, else the first provider that can answer here.

    ``pick`` is a catalog id or a coding CLI's registry name. Without a usable
    pick: a confirmed subscription login, a saved key, a local model, and last
    an installed CLI whose login only the CLI itself can tell.
    """
    offered = [row for row in rows_for(lead.SURFACE) if not row.keyless]
    ids = {row.id for row in offered}
    ranked = await asyncio.to_thread(ds.rank_coding_agents, service=svc)
    clis = [c for c in ranked if c.provider_id in ids and c.auth_state != ds.AUTH_SIGNED_OUT]
    if pick and (seat := await _picked_seat(cfg, clis, pick, model)):
        return seat
    if plan := next((c for c in clis if _on_a_plan(c)), None):
        return await asyncio.to_thread(_cli_seat, plan)
    for row in offered:
        if seat := await _key_seat(cfg, row.id):
            return seat
    if seat := await _local_seat(cfg):
        return seat
    return await asyncio.to_thread(_cli_seat, clis[0]) if clis else None


async def seat_unused_lead(svc: Any, cfg: Any, pick: str = "", model: str = "") -> bool:
    """Move the lead conversation to a usable provider; False when it stays where it is.

    A conversation the person already wrote in keeps the provider it has.
    """
    from dodaios.agent_chat.store import ChatSelection

    current = await asyncio.to_thread(lead.lead_session, svc, create=False)
    if current is not None and await asyncio.to_thread(_used, svc, current):
        return False
    seat = await usable_seat(svc, cfg, pick, model)
    if seat is None:
        _r.log.info("first chat seat: nothing on this computer can answer yet")
        return False
    # ``model`` "" is the provider's own default, never the previous provider's model.
    wanted = {"model": "", "account_id": "", "effort": default_effort(seat["provider"]), **seat}
    session = await asyncio.to_thread(lead.adopt_seat, svc, wanted)
    if session is None:
        return False
    await svc.store.save_chat_selection_async(
        ChatSelection(session.provider, session.model, session.effort, session.account_id)
    )
    _r.log.info("first chat seat: %s", session.provider)
    return True
