"""Copy a creating agent's seat and permission setup onto a new roster row.

When a society agent creates a teammate — typed chat or a subscription CLI
creating a roster row — the new row starts on the creator's model
seat (provider, model, effort, subscription account) and may not exceed the
creator's explicit approval mode and rules, permission ceiling, grant mode, grants, denies,
site list or sandbox; an edit from an agent's chat may not widen any of them either. The
Agents UI sends those fields itself, so an explicit choice still wins, and a blank
create from the UI (no society session) keeps the usual defaults.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .events import BrowserMode, ExecutionEnvironment, GrantMode, PermissionCeiling, Tier
from .roster import LEAD_AGENT_ID, AgentRecord

if TYPE_CHECKING:
    from .runtime import SocietyRuntime

__all__ = [
    "CallerInactive",
    "caller_chat",
    "caller_session_id",
    "calling_chat",
    "chat_agent_id",
    "child_tier",
    "cap_agent_edit",
    "inherit_creator_fields",
    "join_rules",
    "left_to_the_person",
    "live_caller",
    "no_wider_rules",
    "rules_from_an_agent",
    "session_agent_id",
]

log = logging.getLogger(__name__)

_CEILING_RANK: dict[str, int] = {
    str(PermissionCeiling.SAFE): 0,
    str(PermissionCeiling.MONITOR): 1,
    str(PermissionCeiling.ASK): 2,
}

_SEAT_FIELDS: tuple[str, ...] = ("provider", "model", "effort", "account_id")


def session_agent_id(session_id: str | None) -> str | None:
    """The roster id behind a society chat session, else ``None``."""
    from .surface import agent_id_of

    if not session_id:
        return None
    return agent_id_of(str(session_id).strip())


def caller_chat(request: Any = None) -> str:
    """The chat whose tool call runs right now, or makes this HTTP request; ``""`` for the UI
    and the CLI."""
    headers = request.headers if request is not None else {}
    return (headers.get("x-jarvis-chat-session") or "").strip() or caller_session_id() or ""


def caller_session_id() -> str | None:
    """The chat session of the in-flight tool call, if one is running.

    MCP seats stamp ``CHAT_SESSION_REF`` from ``X-Jarvis-Chat-Session``.
    Brain-runner seats stamp ``current_chat_turn``. Either is enough to
    know which agent is creating a teammate.
    """
    try:
        from dodaios.mcp.dodaios_tools_server import CHAT_SESSION_REF

        stamped = CHAT_SESSION_REF.get()
        if stamped:
            return str(stamped)
    except Exception:  # noqa: BLE001 — optional; a missing MCP server is not a create failure
        log.debug("Society caller has no MCP session context", exc_info=True)
    try:
        from dodaios.core.chat_turn import current_chat_turn

        turn = current_chat_turn.get()
        if turn is not None and turn.session_id:
            return str(turn.session_id)
    except Exception:  # noqa: BLE001 — optional; a missing turn is not a create failure
        log.debug("Society caller has no chat turn context", exc_info=True)
    return None


def calling_chat() -> str:
    """The chat or the coding thread whose tool call runs, ``""`` for none."""
    from dodaios.mcp.dodaios_tools_server import THREAD_REF

    return THREAD_REF.get()[0] or caller_session_id() or ""


async def chat_agent_id(session_id: str | None, chat: Any) -> str | None:
    """The agent a chat works for: its own, or the one that opened this coding thread."""
    own = session_agent_id(session_id)
    store = getattr(chat, "store", None)
    if own or not session_id or store is None:
        return own
    row = await asyncio.to_thread(store.thread_owner, session_id)
    return str(row["owner_agent"]) or None if row else None


class CallerInactive(PermissionError):
    """An agent's chat asks, and the agent is paused or gone."""


async def live_caller(rt: SocietyRuntime, session_id: str | None) -> AgentRecord | None:
    """The active agent whose chat asks; ``None`` for the person's own window."""
    agent_id = await chat_agent_id(session_id, rt.chat_service())
    if not agent_id:
        return None
    agent = await rt.roster.get(agent_id)
    if agent is None or str(agent.state) != "active":
        # Not the person: without the agent's limits to pass on there is nothing to grant.
        raise CallerInactive("The chat's agent is not active, so it cannot change agents.")
    return agent


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _capped_ceiling(requested: str, creator: str) -> str:
    """Never raise a child above the creator's unattended ceiling."""
    want = _CEILING_RANK.get(requested, _CEILING_RANK[str(PermissionCeiling.MONITOR)])
    cap = _CEILING_RANK.get(creator, _CEILING_RANK[str(PermissionCeiling.MONITOR)])
    rank = min(want, cap)
    for name, value in _CEILING_RANK.items():
        if value == rank:
            return name
    return creator


def inherit_creator_fields(
    fields: dict[str, Any], creator: AgentRecord, *, default_approval_mode: str = "bypass"
) -> dict[str, Any]:
    """Fill unset create fields from ``creator`` and cap any explicit raise.

    Mutates and returns ``fields``. Role-specific fields (name, title,
    description, focus, skills, budget, avatar) stay with the request.
    """
    if _blank(fields.get("parent_agent_id")):
        fields["parent_agent_id"] = creator.agent_id
    for key in _SEAT_FIELDS:
        if _blank(fields.get(key)):
            value = str(getattr(creator, key) or "")
            if value:
                fields[key] = value

    requested_ceiling = str(fields.get("permission_ceiling") or "").strip()
    creator_ceiling = str(creator.permission_ceiling)
    fields["permission_ceiling"] = (
        _capped_ceiling(requested_ceiling, creator_ceiling)
        if requested_ceiling
        else creator_ceiling
    )

    # A child may ask more often, but cannot silently bypass a parent's
    # explicit Ask setting. Legacy parents (and the lead, which follows the app
    # policy) made no approval-mode choice, so their children start from the
    # configured default for new agents under the inherited ceiling.
    creator_approval = str(creator.approval_mode or default_approval_mode or "bypass")
    requested_approval = str(fields.get("approval_mode") or creator_approval)
    approval_rank = {"always_ask": 0, "ask": 1, "bypass": 2}
    if requested_approval not in approval_rank:
        requested_approval = creator_approval
    fields["approval_mode"] = min(
        (creator_approval, requested_approval), key=lambda mode: approval_rank[mode]
    )

    creator_mode = str(creator.grant_mode)
    requested_mode = str(fields.get("grant_mode") or "").strip()
    if creator_mode == str(GrantMode.ALLOWLIST):
        allowed = set(creator.grants)
        fields["grant_mode"] = str(GrantMode.ALLOWLIST)
        if "grants" in fields and isinstance(fields["grants"], list):
            fields["grants"] = [str(item) for item in fields["grants"] if str(item) in allowed]
        else:
            fields["grants"] = list(creator.grants)
    elif not requested_mode:
        fields["grant_mode"] = creator_mode
        if "grants" not in fields and creator.grants:
            fields["grants"] = list(creator.grants)

    creator_denies = [str(item) for item in creator.denies]
    if "denies" not in fields:
        if creator_denies:
            fields["denies"] = creator_denies
    else:
        existing = [str(item) for item in (fields.get("denies") or [])]
        merged: list[str] = []
        for item in (*creator_denies, *existing):
            if item and item not in merged:
                merged.append(item)
        fields["denies"] = merged

    _cap_rules_and_reach(fields, creator)
    return fields


def _cap_rules_and_reach(fields: dict[str, Any], creator: AgentRecord) -> None:
    """The child asks before everything its creator asks before, brings no standing yes
    the creator does not have, and stays on its sites and in its sandbox."""
    fields["approval_rules"] = no_wider_rules(
        fields.get("approval_rules") or {}, creator.approval_rules
    )

    if sites := list(creator.browser_allowed_domains):  # empty: every site
        asked = [str(site) for site in fields.get("browser_allowed_domains") or []]
        within = [s for s in asked if any(s == site or s.endswith(f".{site}") for site in sites)]
        fields["browser_allowed_domains"] = within or sites
    if creator.execution_environment == ExecutionEnvironment.SANDBOX:
        fields["execution_environment"] = ExecutionEnvironment.SANDBOX
    if creator.agent_id != LEAD_AGENT_ID:
        _cap_size_and_place(fields, creator)


def no_wider_rules(
    rules: Mapping[str, list[str]], given: Mapping[str, list[str]]
) -> dict[str, list[str]]:
    """``rules`` with every ask-first rule of ``given`` and no standing yes it does not have."""
    ask, allow = (given.get(k, []) for k in ("require_approval", "always_allow"))
    return {
        "require_approval": list(dict.fromkeys([*ask, *(rules.get("require_approval") or [])])),
        "always_allow": [rule for rule in rules.get("always_allow") or [] if rule in allow],
    }


def rules_from_an_agent(
    fields: dict[str, Any], given: AgentRecord | None, caller: AgentRecord | None
) -> dict[str, str]:
    """Take from ``fields`` the standing yes an agent writes, and keep the ask-first rules it
    leaves out; what the answer says then. Approval rules are the person's in every mode: they
    go on holding when the mode has changed. A change an agent makes, the lead's own included,
    may only ask for more: what ``given`` asks before stays, and what it does not always allow
    is not added."""
    from dodaios.core.app_call import BY_AGENT

    rules = fields.get("approval_rules")
    if rules is None or caller is None and not BY_AGENT.get():
        return {}
    had = given.approval_rules if given else {}
    fields["approval_rules"] = no_wider_rules(rules, had)
    added, still = left_to_the_person(rules, had)
    said = []
    if added:
        said.append(
            f"Not saved, only the person says always allow: {', '.join(added)}. They do on an "
            "approval card or in the agent's settings. The agent itself can propose it with "
            "society_propose_change (kind=approval_rule), which shows them a card."
        )
    if still:
        said.append(
            f"Still asks before: {', '.join(still)}. Only the person takes such a rule away, in "
            "the agent's settings."
        )
    return {"refused": " ".join(said)} if said else {}


def left_to_the_person(
    rules: Mapping[str, list[str]], given: Mapping[str, list[str]]
) -> tuple[list[str], list[str]]:
    """Where :func:`no_wider_rules` differs from ``rules``: the standing yes it does not add,
    and what it goes on asking before."""
    ask, allow = (rules.get(k) or [] for k in ("require_approval", "always_allow"))
    return (
        [rule for rule in allow if rule not in given.get("always_allow", [])],
        [rule for rule in given.get("require_approval", []) if rule not in ask],
    )


def _cap_size_and_place(fields: dict[str, Any], creator: AgentRecord) -> None:
    """What only the person, or the lead for the person, gives an agent."""
    fields["parent_agent_id"] = creator.agent_id
    for key in ("daily_budget_usd", "max_concurrent_runs"):
        if fields.get(key) is not None:
            fields[key] = min(fields[key], getattr(creator, key))
    if fields.get("browser_mode") == BrowserMode.ATTACH:
        fields["browser_mode"] = creator.browser_mode  # attach: the person's running Chrome
    if fields.get("computer_id"):
        fields["computer_id"] = creator.computer_id


def join_rules(inherited: Any, derived: dict[str, list[str]]) -> dict[str, list[str]]:
    """What the new agent's job asks for on top of the rules its creator passed on."""
    rules = inherited or derived
    ask = dict.fromkeys([*rules["require_approval"], *derived["require_approval"]])
    return {**rules, "require_approval": list(ask)}


def child_tier(requested: str, creator: AgentRecord | None) -> str:
    """A specialist hands out no work, so neither does an agent it creates."""
    return str(Tier.SPECIALIST) if creator and creator.tier is Tier.SPECIALIST else requested


#: Not a limit that can be compared: what an agent is, spends and runs on is the person's.
_PERSONS_FIELDS: frozenset[str] = frozenset(
    {
        "tier", "state", "parent_agent_id", "daily_budget_usd", "max_concurrent_runs",
        "computer_id", "browser_mode",
    }
)


def cap_agent_edit(
    fields: dict[str, Any], target: AgentRecord, caller: AgentRecord | None, default_mode: str
) -> dict[str, Any]:
    """An edit of ``target`` from an agent's chat: what it may do now is the most it gets. The
    lead edits for the person, but for the approval rules (:func:`rules_from_an_agent`)."""
    if caller is None or caller.agent_id == LEAD_AGENT_ID:
        return fields
    capped = inherit_creator_fields(dict(fields), target, default_approval_mode=default_mode)
    return {key: capped[key] for key in fields if key not in _PERSONS_FIELDS}
