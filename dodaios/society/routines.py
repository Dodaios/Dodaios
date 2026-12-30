"""Per-agent routines = tagged tasks in the existing Automations scheduler.

No second scheduler (agent-definition §2, build plan wave 9): a routine is a
``TaskSpec`` with ``created_by="society"``, the tags ``society`` and
``agent:<agent_id>``, and a title prefixed ``[agent:<name>]``. It therefore
appears in the Automations section automatically (finish-it-everywhere)
and on the agent's model card through :func:`list_routines`. The task's
prompt carries the agent's identity the same way a dispatched mission
does, and its plugin grants are the unattended pre-authorization the task
runner already understands.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Final
from uuid import UUID

from dodaios.brain.artifact_gate import wants_artifact
from dodaios.safety.bypass import ORDER, OUTSIDE, asks_kind, started_outside
from dodaios.safety.reversibility import unattended_origin
from dodaios.tasks.schema import (
    AgentAction,
    PluginGrant,
    TaskSpec,
    TriggerAfterDelay,
    TriggerAtTime,
    TriggerCalendar,
    TriggerCron,
    TriggerEventHook,
    TriggerEvery,
    TriggerOnEvent,
    TriggerSource,
    TriggerWebhook,
    WorkflowAction,
)

from .display_name import display_name
from .roster import AgentRecord

#: On a routine an outside event started, or whose work set it up (``lead_triggers/wiring.py``).
TRIGGER_TAG: Final[str] = "lead-trigger"

#: Appended to a routine whose prompt asks for an artifact. The build runs in
#: the background; the routine's own reply only says it was started.
ARTIFACT_DELIVERY: Final[str] = (
    "Deliver the result as an artifact: gather what the routine needs first, then "
    "call create_artifact exactly once with a short title and a self-contained "
    "request carrying every fact, number and item the page must show. Your reply "
    "then says in one sentence that the page is being built."
)

__all__ = [
    "ARTIFACT_DELIVERY",
    "ROUTINE_TAG",
    "agent_tag",
    "build_task_spec",
    "create_routine",
    "is_agent_routine",
    "list_routines",
    "missing_timezone",
    "next_run_readback",
    "retire_agent_routines",
    "routine_seat",
]

ROUTINE_TAG: Final[str] = "society"
_MAX_ROUTINES: Final[int] = 50


def agent_tag(agent_id: str) -> str:
    return f"agent:{agent_id}"


_WEEKDAYS: Final[dict[str, int]] = {
    name: index
    for index, names in enumerate(
        (
            ("mon", "monday"),
            ("tue", "tuesday"),
            ("wed", "wednesday"),
            ("thu", "thursday"),
            ("fri", "friday"),
            ("sat", "saturday"),
            ("sun", "sunday"),
        )
    )
    for name in names
}


def _without_blanks(schedule: dict[str, Any]) -> dict[str, Any]:
    """Drop the empty optionals a tool-calling model fills in (None, "", [])."""
    return {k: v for k, v in schedule.items() if v not in (None, "", [], ())}


def _fields_of(model: Any, schedule: dict[str, Any]) -> dict[str, Any]:
    """Keep the keys this trigger kind knows. The voice command offers one
    flat schedule object, and models fill sibling fields of other kinds
    (``interval_seconds`` next to a calendar ``local_time``, seen live)."""
    known = set(model.model_fields)
    return {k: v for k, v in schedule.items() if k in known or k in ("kind", "type")}


def _spoken_calendar(schedule: dict[str, Any]) -> dict[str, Any]:
    """Accept the voice command's shape: ``days`` as weekday names and
    ``local_time`` without a leading zero ("8:00")."""
    values = dict(schedule)
    days = values.pop("days", None)
    if days:
        weekdays = []
        for day in days:
            key = str(day).strip().lower()
            if key.isdigit() and int(key) in range(7):
                weekdays.append(int(key))
            elif key in _WEEKDAYS:
                weekdays.append(_WEEKDAYS[key])
            else:
                raise ValueError(f"unknown weekday {day!r}; use mon..sun")
        values["weekdays"] = sorted(set(weekdays))
    local_time = str(values.get("local_time") or "")
    hour, sep, minute = local_time.partition(":")
    if sep and hour.isdigit() and len(hour) == 1:
        values["local_time"] = f"0{hour}:{minute}"
    return values


def _trigger(schedule: dict[str, Any]) -> Any:
    from dodaios.tasks.calendar import absolute_timestamp
    from dodaios.tasks.context import turn_timezone

    kind = str(schedule.get("kind") or schedule.get("type") or "every")
    if kind == "source":
        return TriggerSource.model_validate(
            {"type": kind, **{k: v for k, v in schedule.items() if k not in ("kind", "type")}}
        )
    schedule = _without_blanks(schedule)
    if kind == "cron":
        values = _fields_of(TriggerCron, schedule)
        values.setdefault("timezone", turn_timezone())
        return TriggerCron.model_validate(
            {"type": kind, **{k: v for k, v in values.items() if k not in ("kind", "type")}}
        )
    if kind in ("webhook", "event_hook"):
        model = TriggerWebhook if kind == "webhook" else TriggerEventHook
        return model.model_validate(
            {"type": kind, **{k: v for k, v in schedule.items() if k not in ("kind", "type")}}
        )
    if kind == "calendar":
        schedule = _fields_of(TriggerCalendar, _spoken_calendar(schedule))
        schedule.setdefault("timezone", turn_timezone())
        return TriggerCalendar.model_validate(
            {"type": kind, **{k: v for k, v in schedule.items() if k not in ("kind", "type")}}
        )
    if kind == "every":
        return TriggerEvery(
            interval_seconds=float(schedule.get("interval_seconds", 86_400)),
            start_at=(
                absolute_timestamp(
                    str(schedule["start_at"]), schedule.get("timezone") or turn_timezone()
                )
                if schedule.get("start_at")
                else None
            ),
        )
    if kind == "at_time":
        return TriggerAtTime(
            iso_timestamp=absolute_timestamp(
                str(schedule["iso_timestamp"]), schedule.get("timezone") or turn_timezone()
            )
        )
    if kind == "after_delay":
        return TriggerAfterDelay(delay_seconds=float(schedule["delay_seconds"]))
    if kind == "on_event":
        from dodaios.tasks.event_catalog import validate_event_schedule

        validate_event_schedule(schedule)
        return TriggerOnEvent(
            event_name=str(schedule["event_name"]),
            filter_expr=schedule.get("filter_expr"),
            max_firings=schedule.get("max_firings"),
        )
    raise ValueError(f"unknown schedule kind {kind!r}")


#: Schedule kinds pinned to a wall clock; they need the person's IANA zone.
_WALL_CLOCK_KINDS: Final[frozenset[str]] = frozenset({"calendar", "cron"})


def missing_timezone(schedule: dict[str, Any]) -> bool:
    """True when a wall-clock schedule has no zone and the turn knows none."""
    from dodaios.tasks.context import turn_timezone

    kind = str(schedule.get("kind") or schedule.get("type") or "every")
    local_at_time = kind == "at_time" and not _has_offset(str(schedule.get("iso_timestamp", "")))
    if kind not in _WALL_CLOCK_KINDS and not local_at_time:
        return False
    return not (schedule.get("timezone") or turn_timezone())


def _has_offset(stamp: str) -> bool:
    tail = stamp[10:]
    return stamp.endswith("Z") or "+" in tail or "-" in tail


def next_run_readback(due_at_ns: int | None, timezone: str | None) -> str | None:
    """``"Wed 2026-09-30 08:00 (Europe/Berlin)"`` for a spoken confirmation."""
    if not due_at_ns:
        return None
    from datetime import UTC, datetime

    from dodaios.tasks.calendar import calendar_zone

    when = datetime.fromtimestamp(due_at_ns / 1e9, UTC)
    if timezone:
        try:
            when = when.astimezone(calendar_zone(timezone))
        except ValueError:
            # Unknown zone name: show the time in UTC and label it so.
            timezone = "UTC"
    label = timezone or "UTC"
    return f"{when:%a %Y-%m-%d %H:%M} ({label})"


def _routine_prompt(agent: AgentRecord, prompt: str) -> str:
    lines = [
        # Stored with the routine, so it names no lead: that name follows the wake word.
        f"You are {display_name(agent)}" + (f", {agent.title}" if agent.title else "") + ",",
        "an agent in the user's agent society, running a scheduled routine.",
    ]
    if agent.description.strip():
        lines += ["", "Standing instructions:", agent.description.strip()]
    if agent.focus:
        lines += ["", "Reach for these capabilities first: " + ", ".join(agent.focus)]
    lines += ["", "Routine:", prompt.strip()]
    if wants_artifact(prompt.partition("EVENT_DATA:")[0]):  # an event asks for nothing
        # The person asked for the result as an artifact. Naming the tool pins
        # it through the artifact gate (rule 0) even when the standing
        # instructions above read like a question.
        lines += ["", ARTIFACT_DELIVERY]
    return "\n".join(lines)


def build_task_spec(
    agent: AgentRecord,
    *,
    title: str,
    prompt: str,
    schedule: dict[str, Any],
    plugin_grants: list[dict[str, str]] | None = None,
    announce_on_success: str | None = None,
    workflow_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    account_id: str | None = None,
) -> TaskSpec:
    grants = tuple(
        PluginGrant(plugin_id=str(g["plugin_id"]), scope=g.get("scope", "read"))  # type: ignore[arg-type]
        for g in (plugin_grants or [])
        if g.get("plugin_id")
    )
    clean_title = " ".join(title.split())[:200] or "routine"
    # Pin the owner's current seat onto the routine: the default run uses
    # exactly the model the agent runs on now, and stays there until the
    # person picks another seat for this routine. An explicit choice wins.
    seat = {
        "provider": str(provider).strip().lower()
        if provider is not None
        else str(getattr(agent, "provider", "") or ""),
        "model": str(model).strip()
        if model is not None
        else str(getattr(agent, "model", "") or ""),
        "effort": str(effort).strip()
        if effort is not None
        else str(getattr(agent, "effort", "") or ""),
        "account_id": str(account_id).strip()
        if account_id is not None
        else str(getattr(agent, "account_id", "") or ""),
    }
    return TaskSpec(
        title=f"[agent:{agent.name}] {clean_title}",
        trigger=_trigger(schedule),
        action=(
            WorkflowAction(workflow_id=UUID(workflow_id))
            if workflow_id
            else AgentAction(
                prompt=_routine_prompt(agent, prompt),
                plugin_grants=grants,
                provider=seat["provider"],
                model=seat["model"],
                effort=seat["effort"],
                account_id=seat["account_id"],
            )
        ),
        created_by="society",
        tags=(ROUTINE_TAG, agent_tag(agent.agent_id)),
        announce_on_success=announce_on_success,
    )


def routine_seat(spec: TaskSpec | dict[str, Any]) -> dict[str, str]:
    """The pinned model seat of a routine spec (empty strings = legacy row)."""
    action = spec.action if isinstance(spec, TaskSpec) else (spec.get("action") or {})
    if isinstance(action, AgentAction):
        return {
            "provider": action.provider,
            "model": action.model,
            "effort": action.effort,
            "account_id": action.account_id,
        }
    if isinstance(action, dict):
        return {
            "provider": str(action.get("provider") or ""),
            "model": str(action.get("model") or ""),
            "effort": str(action.get("effort") or ""),
            "account_id": str(action.get("account_id") or ""),
        }
    return {"provider": "", "model": "", "effort": "", "account_id": ""}


def agent_id_from_tags(tags: Sequence[str]) -> str | None:
    """The owning agent behind a task's tags (``agent:<id>``), else ``None``."""
    prefix = agent_tag("")
    for tag in tags:
        text = str(tag)
        if text.startswith(prefix) and len(text) > len(prefix):
            return text[len(prefix) :]
    return None


def _tags_of(row: dict[str, Any]) -> tuple[str, ...]:
    raw = row.get("spec_json")
    if not raw:
        return ()
    try:
        spec = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return ()
    tags = spec.get("tags") if isinstance(spec, dict) else None
    return tuple(str(t) for t in tags) if isinstance(tags, list | tuple) else ()


def is_agent_routine(row: dict[str, Any], agent_id: str) -> bool:
    return agent_tag(agent_id) in _tags_of(row)


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("spec_json")
    spec: dict[str, Any] = {}
    if raw:
        try:
            spec = json.loads(raw) if isinstance(raw, str) else dict(raw)
        except ValueError:
            # A corrupt stored spec shows as an empty routine, not a crash.
            spec = {}
    action = spec.get("action") or {}
    return {
        "id": row.get("id"),
        "title": row.get("title") or spec.get("title"),
        "state": row.get("state"),
        "trigger": spec.get("trigger"),
        "webhook_path": f"/api/tasks/hooks/{row.get('id')}"
        if (spec.get("trigger") or {}).get("type") == "webhook"
        else None,
        "prompt": str(action.get("prompt") or "").partition("\nRoutine:\n")[2],
        "announce_on_success": spec.get("announce_on_success"),
        "due_at_ns": row.get("due_at_ns"),
        "last_run_ns": row.get("started_at_ns") or row.get("last_run_ns"),
        "tags": list(_tags_of(row)),
        "provider": str(action.get("provider") or ""),
        "model": str(action.get("model") or ""),
        "effort": str(action.get("effort") or ""),
        "account_id": str(action.get("account_id") or ""),
    }


async def list_routines(task_store: Any, agent_id: str) -> list[dict[str, Any]]:
    """The agent's routines, without the runs that work comments into a node.

    Comments sent on a node run as a one-shot lead task (``node-comments:<id>``).
    That run is not a routine the person set up: how it went shows on the
    comment's pin on the node, so it never lands in a routine list, where a
    failed one stayed as a "Failed" routine with nothing to switch on.

    The run that gathers ahead for a ritual (``lead-ritual:<id>``) is left out
    for the same reason: the person set up the ritual, and the ritual shows
    where its gathering stands.
    """
    from dodaios.nodes.comments import is_comments_tag
    from dodaios.rituals.prepare import is_ritual_tag

    def hidden(tags: tuple[str, ...]) -> bool:
        return any(is_comments_tag(t) or is_ritual_tag(t) for t in tags)

    rows = await task_store.list(limit=1000)
    return [
        _summary(r) for r in rows if is_agent_routine(r, agent_id) and not hidden(_tags_of(r))
    ]


def event_tags() -> tuple[str, ...]:
    """The mark of a routine that work without the owner's Bypass sets up: an outside event's,
    or one ordered by a chat that asks or by somebody else. Empty for anybody else's."""
    from .autonomous_routines import ORIGIN_PERMISSION_TAG

    if unattended_origin(None) == "trigger":
        return (TRIGGER_TAG,)
    word = OUTSIDE if started_outside() else "ask" if asks_kind() == ORDER else ""
    return (ORIGIN_PERMISSION_TAG + word,) if word else ()


async def create_routine(task_store: Any, scheduler: Any | None, spec: TaskSpec) -> str:
    """Schedule through the live scheduler when there is one, else insert.

    Every tool that sets up a routine ends here, so this is where the work of an outside event
    marks it: what the event says would otherwise come back later without its limits.
    """
    spec = spec.model_copy(update={"tags": tuple(dict.fromkeys((*spec.tags, *event_tags())))})
    if scheduler is not None:
        return str(await scheduler.schedule(spec))
    return str(await task_store.insert(spec))


async def count_routines(task_store: Any, agent_id: str) -> int:
    # Completed follow-ups and cancellation receipts do not consume live slots.
    terminal = {"completed", "cancelled", "failed", "interrupted"}
    return sum(
        row.get("state") not in terminal for row in await list_routines(task_store, agent_id)
    )


MAX_ROUTINES_PER_AGENT: Final[int] = _MAX_ROUTINES

#: Why a retired agent's routine stopped (the task's error and run log).
OWNER_ARCHIVED: Final[str] = "owner_archived"


async def retire_agent_routines(task_store: Any, scheduler: Any | None, agent_id: str) -> int:
    """Switch off every live routine and trigger of a retired agent.

    Recurring, webhook, event and source routines are paused, so nothing
    fires for an archived agent and bringing the agent back never resumes
    them silently: the person switches each one on again. One-time
    follow-ups cannot be paused and are cancelled; a running routine is
    cancelled too. Returns how many routines were switched off.
    """
    from dodaios.tasks.scheduler import TaskStateConflict
    from dodaios.tasks.schema import PAUSABLE_TRIGGER_TYPES, TERMINAL_STATES

    stopped = 0
    live = ["pending", "scheduled", "running"]
    # Only live rows: a long Automations history cannot push a routine out of the scan.
    for row in await task_store.list(state_filter=live, limit=100_000):
        if not is_agent_routine(row, agent_id):
            continue
        state = str(row.get("state") or "")
        if state in TERMINAL_STATES or state == "paused":
            continue
        tid = str(row.get("id"))
        trigger = row.get("trigger_type") or (_summary(row).get("trigger") or {}).get("type")
        pausable = trigger in PAUSABLE_TRIGGER_TYPES and state != "running"
        if scheduler is not None:
            if pausable:
                try:
                    await scheduler.pause(tid)
                    stopped += 1
                    continue
                except TaskStateConflict:
                    # Not pausable after all (it started meanwhile): cancel it.
                    pass
            if await scheduler.cancel_task(tid, reason=OWNER_ARCHIVED):
                stopped += 1
            continue
        # No live scheduler (early boot): write the state directly.
        if pausable:
            await task_store.update_state(tid, "paused")
        else:
            await task_store.update_state(tid, "cancelled", error=OWNER_ARCHIVED)
        stopped += 1
    return stopped


async def manage_routine(
    agent: AgentRecord,
    payload: dict[str, Any],
    task_store: Any,
    scheduler: Any,
    *,
    origin: tuple[str, ...] = (),
) -> str:
    """Modify an owned routine through the existing scheduler, preserving its id.

    ``origin`` (``autonomous_routines.origin_tags``) names the chat an agent changes it from.
    An update adds it, so the routine does no more than each of its chats may.
    """
    tid = str(payload["task_id"])
    row = await task_store.get(tid)
    if row is None or not is_agent_routine(row, agent.agent_id):
        raise ValueError("No routine with that id belongs to this agent")
    if scheduler is None:
        raise RuntimeError("The task scheduler is unavailable")
    operation = payload["operation"]
    if operation == "update":
        old = await task_store.get_spec(tid)
        old_seat = routine_seat(old)
        # A title/prompt/schedule edit keeps the routine's pinned seat; only
        # an explicit seat in the payload moves it ("" = follow the owner).
        seat_override: dict[str, str] = {
            key: (
                str(payload[key]).strip().lower()
                if key == "provider"
                else str(payload[key]).strip()
            )
            for key in ("provider", "model", "effort", "account_id")
            if key in payload and payload[key] is not None
        }
        seat = {**old_seat, **seat_override}
        spec = build_task_spec(
            agent,
            title=payload["title"],
            prompt=payload["prompt"],
            schedule=payload["schedule"],
            plugin_grants=[g.model_dump() for g in getattr(old.action, "plugin_grants", ())],
            workflow_id=payload.get("workflow_id")
            or (str(old.action.workflow_id) if old.action.kind == "workflow" else None),
            announce_on_success=payload.get("announce_on_success"),
            **seat,
        )
        if old.action.kind == "agent" and spec.action.kind == "agent":
            action_update: dict[str, Any] = {"prompt": spec.action.prompt}
            for key in ("provider", "model", "effort", "account_id"):
                if key in seat_override:
                    action_update[key] = seat[key]
            changes = {
                "title": spec.title,
                "trigger": spec.trigger,
                "action": old.action.model_copy(update=action_update),
            }
        else:
            changes = {
                "title": spec.title,
                "trigger": spec.trigger,
                "action": spec.action,
            }
        if "announce_on_success" in payload:
            changes["announce_on_success"] = payload["announce_on_success"]
        changes["tags"] = tuple(dict.fromkeys((*old.tags, *origin)))
        await scheduler.update_task(tid, old.model_copy(update=changes))
    elif operation == "pause":
        await scheduler.pause(tid)
    elif operation == "resume":
        await scheduler.resume(tid)
    elif operation == "cancel":
        await scheduler.cancel_task(tid)
    elif operation == "delete":
        if row.get("state") == "running":
            raise ValueError("Pause or cancel the running routine before deleting it")
        await scheduler.cancel_task(tid)
        # Keep autonomous cancellation receipts so duplicate delivery cannot
        # recreate a job the person stopped. Ordinary deletion is unchanged.
        if "autonomous" not in _tags_of(row):
            await task_store.delete(tid)
    else:
        raise ValueError("Unknown routine operation")
    return f"Routine {tid}: {operation} applied"
