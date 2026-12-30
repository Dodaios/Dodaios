"""A call that a run nobody watches may not make: it waits for the person, who sees all of it.

``park`` puts the exact call into the approval queue (``approvals.py``) and shows the whole
request as a card in the agent's chat. A yes starts one background run that may make exactly
this call (``answered``); anything else it tries waits for its own yes. The run gets what the
one that asked had: its seat, its tools and its limits. Its result comes back into the chat.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Final
from uuid import uuid4

from dodaios.safety.reversibility import origin_refs, unattended_origin

from .approval_cards import close_card, open_card
from .roster import LEAD_AGENT_ID
from .surface import call_in_words, request_in_full

log = logging.getLogger(__name__)

#: Refs of ``autonomy_origin`` in the run a yes starts: the committing browser step it is for,
#: the exact browser task that may take it, and a name for this one yes.
_STEP: Final[str] = "approved_step"
_TASK: Final[str] = "approved_task"
_YES: Final[str] = "approved_yes"
#: The yeses whose step was taken. A run and its yes live and end with this process.
_spent: Final[set[str]] = set()

#: What the run that asked is told.
PARKED: Final[str] = (
    "Nobody is watching this run, so the call did NOT run. It waits in the person's approval "
    "queue; if they approve it, the app runs exactly this call. Do not retry it and do not "
    "look for another way: finish what you can, and say in your final reply what is waiting."
)


def _say(key: str, summary: str, **fields: Any) -> str:
    """A sentence for the person's chat, in the language their notifications have."""
    from dodaios.notify.reminders import notification_language, phrase

    return phrase(key, notification_language(summary), summary=summary, **fields)


async def _tags_for(runtime: Any, agent: Any, session_id: str) -> list[str]:
    """What the run that asked was allowed, as the tags of the run that acts on the yes."""
    from .autonomous_routines import origin_tags
    from .routine_runner import run_refs
    from .routines import TRIGGER_TAG, event_tags

    store, _ = runtime.task_services()
    task_id = run_refs(session_id).get("task_id", "")
    spec = await store.get_spec(task_id) if store is not None and task_id else None
    if spec is not None:
        kept = ("agent:", "origin-session:", "origin-permission:")
        tags = [t for t in spec.tags if t in ("society", TRIGGER_TAG) or t.startswith(kept)]
        return list(dict.fromkeys((*tags, *event_tags())))  # what started this one run counts too
    return ["society", f"agent:{agent.agent_id}", *origin_tags(runtime, session_id)]


async def park(
    runtime: Any,
    agent: Any,
    name: str,
    args: dict[str, Any],
    *,
    session_id: str,
    what: str = "",
    step: str = "",
) -> Any:
    """Queue one call of ``agent``, unless the same work already waits with the same one.

    ``step``: the one committing step a browser task stopped at. The page is gone by the time
    the person answers, so the task starts again and may take that step.
    """
    from dodaios.core.mcp_names import own_cli_tool

    from .capabilities import capability_id_for_tool
    from .routine_runner import run_refs

    tool = own_cli_tool(name) or name
    what = what or call_in_words(tool, args)
    call: dict[str, Any] = json.loads(json.dumps(
        {
            "name": tool, "args": args, "step": step,
            "source": run_refs(session_id).get("task_id") or session_id,
        },
        ensure_ascii=False, default=str,
    ))
    for item in await runtime.approvals.pending():
        waiting = item.action.get("call") or {}
        # A model words its browser task anew every time; the step it stops at is the same.
        # Inside one run, other words are another task: a mail to Anna and one to Bob.
        one_run = run_refs(session_id) and item.action.get("chat_session_id") == session_id
        same = [key for key in call if not (step and key == "args" and not one_run)]
        if item.agent_id == agent.agent_id and all(waiting.get(k) == call[k] for k in same):
            return item
    call["tags"] = await _tags_for(runtime, agent, session_id)
    item = await runtime.approvals.enqueue(
        agent_id=agent.agent_id,
        trace_id=f"parked:{uuid4().hex}",  # its own: the scheduler caps one trace's messages
        capability=capability_id_for_tool(tool, lead=agent.agent_id == LEAD_AGENT_ID)
        or f"core:{tool}",
        action={"tool": tool, "what": what, "chat_session_id": session_id},
        summary=what,
        call=call,
    )
    detail = request_in_full(args)
    if step:
        detail = f"{_say('parked_browser', what)}\n{detail}"
    await open_card(
        runtime, agent, item.id, what=what, where=tool, detail=detail, announce=False
    )
    return item


async def settle_unwatched(session: Any, name: str, args: dict[str, Any]) -> str:
    """Answer a card of an agent's own chat in a turn that nobody watches.

    ``"allow"`` for a look, and for a file in the agent's folder in a Bypass chat whose work an
    event from outside started (any other work there gets no card). Otherwise the call is parked
    and this is the reason it did not run. ``""``: a person is there, a runner answers, or the
    chat is one that asks about everything.
    """
    from dodaios.standing_tasks.service import run_may

    from .routine_runner import is_routine_session
    from .runtime import current_runtime
    from .surface import agent_id_of

    session_id = str(session.session_id)
    runtime, agent_id = current_runtime(), agent_id_of(session_id)
    if (
        not (unattended_origin(None) and runtime and agent_id)
        or is_routine_session(session_id)
        or session.permission_mode == "always_ask"
    ):
        return ""
    level = "prepare" if session.permission_mode == "bypass" else "watch"
    if run_may(name, args, autonomy=level, folder=str(session.cwd or "")):
        return "allow"
    agent = await runtime.roster.get(agent_id)
    if agent is None:
        return ""
    await park(runtime, agent, name, args, session_id=session_id)
    return PARKED


def yes_refs(call: dict[str, Any]) -> dict[str, str]:
    """What the run that acts on a yes declares, so its browser may take that one step."""
    from dodaios.agent_chat.approval_defer import call_key

    if not call["step"]:
        return {}
    return {_STEP: call["step"], _TASK: call_key(call["name"], call["args"]), _YES: uuid4().hex}


def step_said_yes_to(args: dict[str, Any]) -> str:
    """The step this browser task may take in the current run; ``""`` for any other task and
    once the step was taken."""
    from dodaios.agent_chat.approval_defer import call_key

    refs = origin_refs()
    if refs.get(_YES) in _spent or refs.get(_TASK) != call_key("society_browser", args):
        return ""
    return refs.get(_STEP, "")


def step_taken() -> None:
    _spent.add(origin_refs().get(_YES, ""))


def work_order(call: dict[str, Any]) -> str:
    """What the run that acts on a yes is told to do."""
    body = json.dumps(call["args"], ensure_ascii=False, indent=2)
    return (
        "The person approved a call that an earlier background run had to leave waiting. Run it "
        f"now, exactly once, with the tool `{call['name']}` and exactly these arguments, then "
        f"say in a sentence or two what came of it. Do nothing else.\n{body}"
    )


async def answered(runtime: Any, item: Any) -> None:
    """The person answered a parked call: close its card, and run the call on a yes."""
    from dodaios.core.trigger_context import started_by_user

    from .display_name import display_name
    from .routine_runner import run_owned_routine

    approved = str(item.state) == "approved"
    agent = await runtime.roster.get(item.agent_id)
    if agent is None:
        return
    await close_card(runtime, agent, item.id, "approved" if approved else "declined")
    if not approved:
        return
    call = item.action["call"]
    result = {
        "kind": "society_result", "status": "done", "source": "routine",
        "agent_id": agent.agent_id, "agent_name": display_name(agent),
    }
    try:
        if call["source"].startswith("workflow:"):
            # Its tools are the app's own, not the agent's, and it needs no model for this.
            from dodaios.workflows.runner import run_approved_step

            said = await run_approved_step(call["name"], call["args"])
            text = _say("parked_done", item.summary) + (f"\n{said}" if said else "")
            await runtime.post_chat_notice(agent, {**result, "text": text})
            return
        store, _ = runtime.task_services()
        spec = await store.get_spec(call["source"]) if store is not None else None
        prompt = str(getattr(spec.action, "prompt", "") or "") if spec is not None else ""
        with started_by_user():
            await run_owned_routine(
                runtime, call["source"] if spec is not None else item.id, tuple(call["tags"]),
                prompt, approved=call,
            )
    except Exception as exc:  # broad-except: the person is told, and nobody else waits for this
        log.warning("approved call %s did not run", item.id, exc_info=True)
        text = _say("parked_not_run", item.summary, error=exc)
        await runtime.post_chat_notice(agent, {**result, "status": "blocked", "text": text})
