"""Agent Society — durable named agents that message each other under Jarvis.

The package is the substrate described in ``docs/agent-society/MASTERPLAN.md``
(§3) and ``docs/agent-society/agent-definition.md``:

* ``events``            the typed envelope and every enum that crosses layers
* ``failure_reasons``   the typed vocabulary every refusal and error speaks
* ``store``             ``society.db`` — roster, append-only event log, rooms,
                        knowledge staging, approvals, meta (persist-before-publish)
* ``bus``               in-process fan-out of stored envelopes
* ``roster``            agent records with validation (adopt-before-mint by name)
* ``capabilities``      ONE catalog over plugins, CLIs, MCP servers, skills, core
* ``focus``             deterministic "what this agent reaches for first"
* ``rooms``             bounded group discussions (2–6 members, ≤3 rounds, ≤10 msgs)
* ``scheduler``         trusted Python: tier wall, depth, budget, caps, kill switch
* ``bridge``            mission envelopes → society events (one world feed)
* ``runtime``           lazy singleton wiring the above; nothing runs at boot

Nothing in this package is imported on the boot critical path (AP-26): the
runtime is built on the first REST call or chat binding. Only
``ToolExecutor.execute()`` ever turns an agent's intent into an action (AP-3),
and no spawn-capable tool exists in any society tool set (AP-5/AP-14) — dispatch
is the scheduler's privilege.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "LEAD_AGENT_ID",
    "MsgType",
    "RosterError",
    "agent_id_of",
    "build_task_spec",
    "create_routine",
    "current_runtime",
    "current_vault",
    "is_agent_routine",
    "is_routine_session",
    "last_turn",
    "manage_routine",
    "open_plan",
    "open_question",
]

if TYPE_CHECKING:
    from dodaios.society.coding_threads import last_turn, open_plan, open_question
    from dodaios.society.credentials import current_vault
    from dodaios.society.events import MsgType
    from dodaios.society.roster import LEAD_AGENT_ID, RosterError
    from dodaios.society.routine_runner import is_routine_session
    from dodaios.society.routines import (
        build_task_spec,
        create_routine,
        is_agent_routine,
        manage_routine,
    )
    from dodaios.society.runtime import current_runtime
    from dodaios.society.surface import agent_id_of

_LAZY: dict[str, str] = {
    "LEAD_AGENT_ID": "roster",
    "MsgType": "events",
    "RosterError": "roster",
    "agent_id_of": "surface",
    "build_task_spec": "routines",
    "create_routine": "routines",
    "current_runtime": "runtime",
    "current_vault": "credentials",
    "is_agent_routine": "routines",
    "is_routine_session": "routine_runner",
    "last_turn": "coding_threads",
    "manage_routine": "routines",
    "open_plan": "coding_threads",
    "open_question": "coding_threads",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
