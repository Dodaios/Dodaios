"""A coding agent opens other coding agents as threads of their own.

The person tells one coding agent: "solve this, and let Antigravity write the
tests". The agent calls :data:`TOOL_NAME`, and every agent it names starts as
an ordinary top-level thread, listed in the project like one the person opened.
It is not a sub-agent: those stay inside the thread that called them
(``subagent_events.py``).

What the caller does not say comes from its own thread or from the opened CLI:

* **Folder:** the calling thread's folder, so the new row stands in the same
  project.
* **Agent and model:** the caller's own when neither is named; else the named
  CLI on its default model.
* **Access:** the coding agent's own default mode, as for every coding agent an
  agent opens (``dodaios.agent_own_mode``); the caller cannot pick one. A caller
  in Plan opens agents in Plan. When the new agent could do more unasked than
  the caller, or works in a folder the person did not connect, the person is
  asked once, unless the caller stands in Bypass.
* **Effort:** the named level, folded onto the levels the model really has.
  Without one, the size of the task decides (``dodaios.briefs.effort``). A CLI
  whose model carries its effort gets none.

The mechanics follow pingdotgg/t3code's ``create_threads`` (MIT License,
Copyright (c) 2026 T3 Tools Inc.; see ``third_party/t3code/LICENSE``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Final

from dodaios.agent_chat.effort import ORDER, effort_for_model, effort_levels
from dodaios.agent_chat.permissions import (
    PLAN_MODES,
    allows_more,
    asking_mode,
    is_bypass,
    is_permission_mode,
    mode_label,
)
from dodaios.core.agent_brief import AGENT_BRIEF_RULE
from dodaios.core.mcp_names import OPEN_AGENTS_TOOL

from . import coding_threads as ct

log = logging.getLogger(__name__)

TOOL_NAME: Final[str] = OPEN_AGENTS_TOOL
MAX_AGENTS_PER_CALL: Final[int] = 8
#: How many receipts are kept for a repeated call.
_RECEIPTS_KEPT: Final[int] = 64

SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "agents": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_AGENTS_PER_CALL,
            "description": "One entry per agent to open.",
            "items": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "The agent's whole task. It sees nothing of this "
                        "conversation. " + AGENT_BRIEF_RULE,
                    },
                    "agent": {
                        "type": "string",
                        "description": "The coding agent, as the person named it. "
                        "Omitted: the same agent as you.",
                    },
                    "model": {
                        "type": "string",
                        "description": "Only when the person named one. Omitted: the "
                        "agent's default model.",
                    },
                    "effort": {
                        "type": "string",
                        "description": "Reasoning effort: low, medium, high, xhigh or max. It is "
                        "folded onto the levels the model has. Omitted: chosen from the size "
                        "of the task.",
                    },
                    "title": {"type": "string", "description": "A short name for the thread."},
                    "folder": {
                        "type": "string",
                        "description": "Absolute path or project name, only when the person "
                        "wants another folder. Omitted: your folder.",
                    },
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["agents"],
    "additionalProperties": False,
}


async def description() -> str:
    """The tool's text; it names the agents this computer has."""
    installed = await ct._installed_clis()
    names = ", ".join(
        sorted(ct._label_of(row.id) for row in ct._provider_rows() if installed.get(row.agent))
    )
    return (
        "Open other coding agents as threads of their own in the person's project, each "
        "with its task. Use it when the person asks for another coding agent by name or "
        "for another agent to take over work. They are normal threads in the sidebar, not "
        "sub-agents: they work on their own and do not report back to you. For your own "
        "helpers use your built-in sub-agents."
        + (f" Installed here: {names}." if names else "")
    )


@dataclass(frozen=True, slots=True)
class _Launch:
    """One agent, checked and ready to open."""

    row: Any
    runner: str
    model: str
    effort: str
    effort_source: str
    folder: str
    #: The call names a folder that holds the settings of a coding agent, or lies above one.
    at_settings: bool
    plans: bool
    #: As it was read for the card (``agent_own_mode.Access``).
    access: Any
    title: str
    prompt: str
    brief: Any


_receipts: OrderedDict[str, asyncio.Task[dict[str, Any]]] = OrderedDict()


async def open_threads(service: Any, caller_id: str, agents: Any) -> dict[str, Any]:
    """Open ``agents`` for the thread ``caller_id``; the receipt its agent reads.

    Raises ``ValueError`` with the reason when nothing was opened. The same call
    again in one turn is a retry and gets the first receipt.
    """
    turn_id = service.running_turn_id(caller_id)
    caller = await asyncio.to_thread(_calling_thread, service, caller_id, turn_id)
    if not isinstance(agents, list) or not agents:
        raise ValueError("agents is required: one entry with a prompt per agent.")
    if len(agents) > MAX_AGENTS_PER_CALL:
        raise ValueError(f"At most {MAX_AGENTS_PER_CALL} agents per call.")
    raw = json.dumps([caller_id, turn_id, agents], sort_keys=True, default=str)
    key = hashlib.sha256(raw.encode()).hexdigest()
    task = _receipts.get(key)
    if task is None or (task.done() and (task.cancelled() or task.exception() is not None)):
        task = asyncio.create_task(
            _open(service, caller, turn_id, agents), name=f"open-agents-{caller_id[:8]}"
        )
        _receipts[key] = task
        while len(_receipts) > _RECEIPTS_KEPT:
            _receipts.popitem(last=False)
    # A client that stops waiting must not leave half of the agents unopened.
    return await asyncio.shield(task)


def _calling_thread(service: Any, session_id: str, turn_id: str) -> Any:
    from dodaios.agentic_ide.chat_threads import is_thread

    session = service.store.get_session(session_id) if turn_id else None
    if session is None or session.surface != ct.THREAD_SURFACE:
        raise ValueError("Only a coding thread with a running turn can open coding agents.")
    newest = service.store.recent_user_messages(session_id, limit=1)
    message = newest[0]["payload"] if newest else {}
    writer = str((message.get("author") or {}).get("agent_id") or "")
    if is_thread(writer):
        # Agents that open agents that open agents would never end.
        raise ValueError(
            "Another coding agent gave you this task: do it yourself. Only a task from the "
            "person or from Dodaios can open further agents."
        )
    return session


async def _open(
    service: Any, caller: Any, turn_id: str, agents: list[Any]
) -> dict[str, Any]:
    from dodaios.agentic_ide.chat_threads import thread_ref

    # What the person just approved on a card of the caller's own CLI needs no second one.
    asked = service.asked_by_cli(caller.session_id, TOOL_NAME, {"agents": agents})
    # Everything is checked first: a mistake in one entry opens nothing.
    launches = [await _prepare(service, caller, entry, asked=asked) for entry in agents]
    if not asked:
        await _ask_when_wider(service, caller, launches)
    if service.running_turn_id(caller.session_id) != turn_id:
        raise ValueError("The turn that asked has ended. Nothing was opened.")
    for launch in launches:  # a yes was to what the card said
        now = await asyncio.to_thread(_access, launch.row, launch.runner, launch.plans)
        if now != launch.access:
            raise ValueError(
                f"The default access mode of {ct._label_of(launch.row.id)} has just changed. "
                "Nothing was opened. Call the tool again."
            )
    author = {"agent_id": thread_ref(caller.session_id), "name": ct._label_of(caller.provider)}
    opened = []
    for launch in launches:
        await asyncio.to_thread(ct._ensure_project, launch.folder)
        session = await asyncio.to_thread(
            service.create_session,
            provider=launch.row.id,
            model=launch.model,
            effort=launch.effort or None,
            cwd=launch.folder,
            permission_mode="plan" if launch.plans else "",
            by_agent=True,
            title=launch.title,
            surface=ct.THREAD_SURFACE,
        )
        error = ""
        try:
            await ct._send_brief(
                service, session.session_id, launch.prompt, launch.brief, author=author
            )
        except Exception as exc:  # broad-except: the thread exists, name why
            log.warning("thread %s: first message not sent", session.session_id, exc_info=True)
            error = str(exc) or type(exc).__name__
        opened.append(_receipt(service.store.get_session(session.session_id), launch, error))
    return {
        "threads": opened,
        "next": "Name each agent to the person by its link, address unchanged. They work on "
        "their own; do not wait for them or do their task yourself.",
    }


def _receipt(session: Any, launch: _Launch, error: str) -> dict[str, Any]:
    from dodaios.agentic_ide import thread_finder

    label = ct._label_of(launch.row.id)
    return {
        "status": "failed" if error else "started",
        "agent": label,
        "link": thread_finder.thread_link(session.session_id, session.title or label),
        "folder": launch.folder,
        "model": launch.model or "the agent's default",
        "effort": launch.effort or "the agent's default",
        "effort_chosen_by": launch.effort_source,
        "access": ct.access_label(session),
        "access_note": ct.access_note(session),
        **({"error": error} if error else {}),
    }


# ------------------------------------------------------------ one agent's launch


async def _prepare(service: Any, caller: Any, entry: Any, *, asked: bool) -> _Launch:
    from dodaios.agent_chat.launch_models import check_launch_login, coding_runner
    from dodaios.safety.action_policy import tool_call_risk

    if not isinstance(entry, dict):
        raise ValueError("Each entry of agents is an object with a prompt.")
    prompt = str(entry.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required: write the agent's complete task.")
    named_folder = str(entry.get("folder") or "").strip()
    folder = await asyncio.to_thread(ct.resolve_folder, named_folder or caller.cwd)
    row, model = await _agent_and_model(service, caller, entry, folder)
    runner = coding_runner(row)
    await asyncio.to_thread(check_launch_login, row)
    plans = _plans(caller)
    access = await asyncio.to_thread(_access, row, runner, plans)
    ladder = await asyncio.to_thread(_model_ladder, row, model, folder)
    named = _named_effort(str(entry.get("effort") or ""), row, ladder)
    brief = await ct._checked_brief(
        prompt, caller.session_id, cli=str(row.agent or ""), model=model or row.default_model,
        effort=named, folder=folder, provider=str(row.id),
        # The person just approved this very text on a card; a revision would ask them again.
        send_back=not asked,
    )
    effort, source = _effort(named, brief, row, ladder)
    at = {"agents": [{"folder": named_folder}]}
    return _Launch(
        row=row, runner=runner, model=model, effort=effort, effort_source=source,
        folder=folder,
        at_settings=await asyncio.to_thread(tool_call_risk, TOOL_NAME, at) is not None,
        plans=plans, access=access, title=ct._clip(str(entry.get("title") or ""), 80),
        prompt=prompt, brief=brief,
    )


async def _agent_and_model(
    service: Any, caller: Any, entry: dict[str, Any], folder: str
) -> tuple[Any, str]:
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.agent_chat.launch_models import LaunchModelError, project_catalog_models

    agent = str(entry.get("agent") or "").strip()
    model = str(entry.get("model") or "").strip()
    if not agent and not model:
        # The caller runs on this pair right now; there is nothing to look up.
        row = provider_row(caller.provider)
        if row is None or not row.agent:
            raise ValueError("Name the agent to open.")
        return row, str(caller.model or "")
    try:
        return await ct._launch_selection(
            {"agent": agent, "model": model}, folder, service=service
        )
    except LaunchModelError as exc:
        # The agent cannot see a model picker: the refusal lists what there is.
        choices = list(exc.choices)
        row = ct.match_provider(agent)
        if not choices and row is not None:
            rows = await asyncio.to_thread(project_catalog_models, row, None, folder)
            choices = [str(offered["id"]) for offered in rows]
        raise ValueError(
            f"{exc} Available: {', '.join(choices[:40])}." if choices else str(exc)
        ) from exc


def _model_ladder(row: Any, model: str, folder: str) -> list[str] | None:
    """The effort levels of ``model`` in its CLI's catalog; ``None`` when it names none."""
    from dodaios.agent_chat.launch_models import project_catalog_models

    if row.runner == "agy-cli" and model:
        from dodaios.agent_chat.runner_cli.agy import agy_effort_choices

        return agy_effort_choices(model)
    wanted = model or row.default_model
    for entry in project_catalog_models(row, None, folder):
        if entry.get("id") == wanted and entry.get("efforts") is not None:
            return [str(level) for level in entry["efforts"]]
    return None


def _named_effort(raw: str, row: Any, ladder: list[str] | None) -> str:
    named = re.sub(r"[\s_-]+", "", raw.casefold())
    offered = [level for level in (effort_levels(row.id) if ladder is None else ladder) if level]
    if not named or not offered or named in ORDER or named in offered:
        return named
    raise ValueError(f"Unknown effort {raw!r}. {row.label} offers: {', '.join(offered)}.")


def _effort(named: str, brief: Any, row: Any, ladder: list[str] | None) -> tuple[str, str]:
    """``(level, who chose it)``; an empty level leaves the CLI on its own default."""
    if not any(effort_levels(row.id) if ladder is None else ladder):
        return "", "the model, which has no effort setting"
    wanted = named or str(getattr(brief, "effort", "") or "")
    if not wanted:
        return "", "the agent's own settings"
    level = effort_for_model(row.id, wanted, ladder)
    return level, "you" if named else "the size of the task"


def _plans(caller: Any) -> bool:
    """Whether the caller's turn only plans or reads."""
    from dodaios.core.tool_read_only import chat_is_read_only

    return caller.permission_mode in PLAN_MODES or chat_is_read_only(caller.session_id)


def _access(row: Any, runner: str, plans: bool) -> Any:
    """The access the new thread gets, for the card; ``ValueError`` when it cannot be opened.
    Blocking: reads the coding agent's settings."""
    from dodaios.agent_chat.service import opened_access

    if plans and not is_permission_mode(runner, "plan"):
        raise ValueError(f"You are in Plan and {row.label} has no plan mode. Nothing was opened.")
    try:
        return opened_access(row.id, runner, plan=plans)
    except ValueError as exc:  # a mode a thread of that CLI cannot keep
        raise ValueError(f"{ct._label_of(row.id)} was not opened as a thread. {exc}") from exc


def _unasked(caller: Any) -> tuple[str, str]:
    """The ladder and the mode that say what the caller's turn does without asking: those the
    person picked for its thread, or less where work that asks ordered the turn."""
    from dodaios.agent_chat.service import mode_ladder
    from dodaios.safety.bypass import ORDER, OUTSIDE, asks_kind

    if _plans(caller):
        return "society", "plan"
    ladder, mode = mode_ladder(caller), caller.permission_mode
    if caller.permission_picked:  # a change of coding agent gave the thread more than that
        ladder, mode, plan = caller.permission_picked.split(" ")
        mode = plan or mode
    return ladder, asking_mode(ladder, mode) if asks_kind() in (ORDER, OUTSIDE) else mode


async def _ask_when_wider(service: Any, caller: Any, launches: list[_Launch]) -> None:
    """One card in the calling thread before an agent goes beyond what that thread may do.

    An agent does when its mode allows more unasked, when its folder is not one
    the person connected, or when the call puts it where the settings of a
    coding agent lie (docs/risky-actions.md).
    """
    from dodaios.agentic_ide.thread_folders import allowed_thread_folder

    own, stance = _unasked(caller)
    if is_bypass(own, stance):
        return
    wider = [
        launch for launch in launches
        if launch.at_settings
        or allows_more(launch.runner, launch.access.permission_mode, own, stance)
        or await asyncio.to_thread(allowed_thread_folder, launch.folder) is None
    ]
    if not wider:
        return
    # The card names what makes the difference: the access and the folder.
    rows = [
        {
            "agent": f"{ct._label_of(launch.row.id)} "
            f"[{mode_label(launch.runner, launch.access.permission_mode)}]",
            "title": launch.title or launch.prompt,
            "folder": launch.folder,
        }
        for launch in wider
    ]
    if why := await service.ask_in_turn(caller.session_id, TOOL_NAME, {"agents": rows}):
        raise ValueError(f"{why} Nothing was opened.")


__all__ = ["MAX_AGENTS_PER_CALL", "SCHEMA", "TOOL_NAME", "description", "open_threads"]
