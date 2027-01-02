"""The seat the first chat starts on once setup is done: one that can answer here.

The lead conversation is created with the app's first paint, before the person
connected anything, on the first row of the provider catalog. Setup ends by
moving that still unused conversation to a provider that works on this computer.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from dodaios.agent_chat import lead
from dodaios.agent_chat.catalog import API_KEY_ACCOUNT, provider_row, rows_for
from dodaios.agent_chat.effort import default_effort
from dodaios.agentic_ide import default_selection as ds
from dodaios.ui.web import agent_chat_routes as _r

SeatState = Literal["ready", "unverified", "movable", "missing"]


def _used(svc: Any, session: Any) -> bool:
    """Whether the person already wrote in this conversation (a cleared one counts).

    Messages that only ever failed do not count: a first message sent before
    anything was connected must reach the provider connected after it.
    """
    if not session.message_count:
        return False
    wrote = failed = False
    for event in svc.store.list_events(session.session_id, include_cleared=True):
        if event["kind"] == "user_message" and not event["payload"].get("origin"):
            wrote, failed = True, False
        elif event["kind"] == "turn_finished" and wrote:
            if event["payload"].get("status") != "error":
                return True
            failed = True
    return wrote and not failed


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


async def _open_clis(svc: Any) -> list[ds.CodingAgentCandidate]:
    """The installed coding CLIs the front page offers, best first, signed-out ones left out."""
    ids = {row.id for row in rows_for(lead.SURFACE)}
    ranked = await asyncio.to_thread(ds.rank_coding_agents, service=svc)
    return [c for c in ranked if c.provider_id in ids and c.auth_state != ds.AUTH_SIGNED_OUT]


async def usable_seat(svc: Any, cfg: Any, pick: str = "", model: str = "") -> dict[str, str] | None:
    """What the person connected in setup, else the first provider that can answer here.

    ``pick`` is a catalog id or a coding CLI's registry name. Without a usable
    pick: a confirmed subscription login, a saved key, a local model, and last
    an installed CLI whose login only the CLI itself can tell.
    """
    offered = [row for row in rows_for(lead.SURFACE) if not row.keyless]
    clis = await _open_clis(svc)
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


async def seat_state(svc: Any, cfg: Any) -> tuple[SeatState, str]:
    """Whether the first message would get an answer, and the seat's name. Changes nothing.

    ``unverified``: from a CLI whose login only the CLI itself can tell.
    ``movable``: not from the provider the conversation is on, but another one
    here can answer (:func:`seat_unused_lead` moves it). ``missing``: nothing
    can. A conversation already in use is ``ready``: its turns say themselves
    when they fail.
    """
    current = await asyncio.to_thread(lead.lead_session, svc, create=False)
    if current is not None:
        row = provider_row(current.provider)
        label = row.label if row else current.provider
        if await asyncio.to_thread(_used, svc, current):
            return "ready", label
        clis = await _open_clis(svc)
        seat = await _picked_seat(cfg, clis, current.provider, current.model)
        # A key beside a signed-out CLI answers only on a seat that names it.
        if seat and seat.get("account_id", "") in ("", current.account_id):
            unknown = {c.provider_id for c in clis if c.auth_state == ds.AUTH_SELF_MANAGED}
            return ("unverified" if current.provider in unknown else "ready"), label
    return ("movable" if await usable_seat(svc, cfg) else "missing"), ""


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
