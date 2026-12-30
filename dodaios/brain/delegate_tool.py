"""``delegate``: the lead's one front door for handing work to someone else.

The lead used to choose between a dozen overlapping hand-off tools
(``delegate_to_agent``, ``workspace-orchestrate``, ``team_thread``,
``spawn_worker``, ``society-create-routine``, ``run-skill``, ...). Every overlap
was a routing decision a model could get wrong, and keyword gates then
overrode the model silently. ``delegate`` makes the decision explicit and typed:

``target`` says WHO gets the work:

* ``agent:<id or name>``: a named agent of the user's team (name resolution and
  the clarification question are the ones ``delegate_to_agent`` already has;
  ``agent`` alone lets the lead pick the agent whose hands fit);
* ``coding_agent`` (or ``coding_agent:<cli>``): a NEW coding agent (Claude Code,
  Codex, ...). It opens as a chat thread in the Agentic IDE; a terminal pane only
  when the person asked for one (``options.mode: grid``);
* ``pane:<stable id>``: a coding agent already open in the Agentic IDE, by terminal
  id or call-sign;
* ``team_thread``: several coding agents on different models plan, build and
  review one task together;
* ``mission``: one background frontier worker in its own checkout;
* ``routine``: work on a schedule for an agent;
* ``skill:<slug>``: an installed skill's instructions, loaded for this turn.

The tool validates the target, routes to the existing specialised
implementation (which keeps its gates, approval tier and idempotency), and
ALWAYS answers ``{job_id, target, state}``. A job id comes from the jobs ledger
(:mod:`dodaios.orchestrator.jobs`); a hand-off the implementation did not
ledger gets a row here, so the lead always has a handle for ``job_status`` and
``await_jobs``. A refused or unresolved hand-off has no job: ``job_id`` is
``null`` and ``state`` says why (``needs_clarification``, ``refused``, ``failed``).

``wait: until_done`` then waits on that job with ``await_jobs`` (bounded by
``wait_timeout_s``); a wait that runs out reports the job as still running.

The specialised tools stay registered: voice and the other surfaces keep them.
On the lead they are reached through ``find_tools`` and through this tool.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from dodaios.core.agent_brief import AGENT_BRIEF_RULE
from dodaios.core.coding_plan import TASKS_SCHEMA, CodingPlan
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.core.reply_policy import REPLY_POLICY_SCHEMA
from dodaios.orchestrator import jobs

log = logging.getLogger(__name__)

__all__ = [
    "DELEGATE_NAME",
    "DELEGATE_OVERLAPS",
    "DelegateTool",
    "parse_target",
]

DELEGATE_NAME: Final[str] = "delegate"

#: Tools ``delegate`` routes to. On the lead surfaces they leave the direct set
#: and sit behind ``find_tools``; every other surface keeps them as they were.
DELEGATE_OVERLAPS: Final[tuple[str, ...]] = (
    "spawn_worker",
    "delegate_to_agent",
    "message_agent",
    "ask_agent",
    "create_artifact",
    "living_page",
    "workspace-orchestrate",
    "team_thread",
    "society-create-routine",
    "run_skill",
)

TARGET_KINDS: Final[tuple[str, ...]] = (
    "agent",
    "coding_agent",
    "pane",
    "team_thread",
    "mission",
    "routine",
    "skill",
)
#: Kinds that need nothing after the colon, and the words that mean them.
_BARE_KINDS: Final[Mapping[str, str]] = {
    "team_thread": "team_thread",
    "team-thread": "team_thread",
    "team": "team_thread",
    "mission": "mission",
    "routine": "routine",
    "agent": "agent",
}
#: The kinds whose task is a brief for a coding agent (``dodaios.briefs``).
_BRIEFED_KINDS: Final[frozenset[str]] = frozenset({"coding_agent", "pane", "team_thread"})
_MAX_WAIT_S: Final[float] = 540.0
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_JOB_TEXT_RE = re.compile(r"job_id:\s*(job_[0-9a-f]+)")

#: What ``options`` of a ``coding_agent`` hand-off may carry (``create``'s own arguments).
_CODING_AGENT_OPTIONS: Final[tuple[str, ...]] = (
    "cli", "model", "effort", "speed", "count", "agents", "folder", "project", "project_id",
    "workspace", "workspace_id", "mode", "name", "image_refs",
)


#: What the workspace tool answers when it opened nothing, with or without a question back.
_NOT_STARTED: Final[frozenset[str]] = frozenset(
    {"needs_clarification", "unavailable", "not_accepted", "stale_target"}
)


def _coding_agent_options(options: Mapping[str, Any]) -> dict[str, Any]:
    """Extract forwarded ``coding_agent`` options while preserving explicit ``image_refs=[]``."""
    out = {k: options[k] for k in _CODING_AGENT_OPTIONS if k != "image_refs" and options.get(k)}
    if "image_refs" in options and options["image_refs"] is not None:
        out["image_refs"] = options["image_refs"]
    return out

#: The tool that implements each kind (hyphen/underscore spellings both tried).
_IMPLEMENTATION: Final[Mapping[str, tuple[str, ...]]] = {
    "agent": ("delegate_to_agent", "delegate-to-agent"),
    "coding_agent": ("workspace-orchestrate", "workspace_orchestrate"),
    "pane": ("workspace-orchestrate", "workspace_orchestrate"),
    "team_thread": ("team_thread", "team-thread"),
    "mission": ("spawn_worker", "spawn-worker"),
    "routine": ("society-create-routine", "society_create_routine"),
    "skill": ("run_skill", "run-skill"),
}
#: The jobs-ledger kind a hand-off gets when its implementation wrote no row.
_LEDGER_KIND: Final[Mapping[str, str]] = {
    "agent": "society_assignment",
    "coding_agent": "ide_submission",
    "pane": "ide_submission",
    "team_thread": "team_thread",
    "mission": "mission",
    "routine": "routine",
    "skill": "mission",
}


def parse_target(raw: Any) -> tuple[str, str] | str:
    """``(kind, ref)`` for a typed target, or the reason it is not one.

    ``ref`` is empty for the kinds that take none and for a bare ``agent``.
    """
    text = str(raw or "").strip()
    if not text:
        return (
            "target is required: agent:<name>, coding_agent, pane:<id>, team_thread, "
            "mission, routine or skill:<slug>."
        )
    head, sep, tail = text.partition(":")
    kind = head.strip().lower().replace(" ", "_")
    ref = tail.strip()
    if kind.replace("-", "_") == "coding_agent":
        # What follows the colon, if anything, names the coding CLI.
        return "coding_agent", ref
    if kind in ("agent", "pane", "skill"):
        if kind in ("pane", "skill") and not ref:
            what = "id" if kind == "pane" else "slug"
            return f"target '{kind}' needs what comes after the colon ({kind}:<{what}>)."
        if kind == "skill" and not _SLUG_RE.match(ref):
            return f"'{ref}' is not a skill slug."
        return kind, ref
    bare = _BARE_KINDS.get(kind.replace("-", "_")) or _BARE_KINDS.get(kind)
    if bare and not ref:
        return bare, ""
    if bare and ref:
        return f"target '{bare}' takes nothing after the colon; got '{ref}'."
    return (
        f"unknown target '{text}'. Use agent:<name>, coding_agent, pane:<id>, team_thread, "
        "mission, routine or skill:<slug>."
    )


def _canonical(name: str) -> str:
    return name.strip().lower().replace("-", "_")


def _find_job_id(value: Any, depth: int = 0) -> str | None:
    """The job id an implementation put in its result, wherever it put it."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        direct = value.get("job_id")
        if isinstance(direct, str) and direct.strip():
            return direct.strip()
        for item in value.values():
            found = _find_job_id(item, depth + 1)
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _find_job_id(item, depth + 1)
            if found:
                return found
    elif isinstance(value, str):
        match = _JOB_TEXT_RE.search(value)
        if match:
            return match.group(1)
    return None


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _handoff_state(kind: str, data: dict[str, Any] | None) -> str:
    """Without runtime evidence a coding-agent handoff only acknowledges delivery."""
    initial = "queued" if kind == "coding_agent" else "running"
    state = str((data or {}).get("state") or initial)
    return state if state in jobs.STATES else initial


def _nothing_started(kind: str, success: bool, data: dict[str, Any] | None) -> bool:
    """Whether a hand-off failed. The workspace tool also answers with a question or a reason
    when it opened nothing."""
    return not success or (kind == "coding_agent" and (data or {}).get("status") in _NOT_STARTED)


def _reason_of(data: Any) -> str:
    """Why a hand-off did not go through, read from its result.

    The caller of a tool over MCP sees a failed call's error text and not its
    detail, so a bare state ("failed") left the lead retrying blind (seen in a
    real run, 2026-11-23). The reason is taken from the result's own fields,
    then from the first delivery that names one.
    """
    if not isinstance(data, dict):
        return ""
    for key in ("reason", "error", "creation_error", "message"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            reason = value.strip()
            if data.get("status") == "image_selection_required":
                available = _format_available_images(data.get("available_images"))
                if available and available not in reason:
                    reason = f"{reason} Available image_refs: {available}."
            return reason
    for delivery in data.get("deliveries") or []:
        if isinstance(delivery, dict):
            said = _first_text(delivery.get("reason"), delivery.get("error"))
            if said:
                if delivery.get("turn_status") == "failed":
                    return f"The turn failed after delivery: {said}"
                return f"Delivery {delivery.get('status') or 'failed'}: {said}"
    status = _first_text(data.get("status"), data.get("state"))
    return f"The hand-off ended as {status!r} without a reason." if status else ""


def _format_available_images(raw: Any) -> str:
    if not isinstance(raw, list):
        return ""
    parts: list[str] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        img_id = str(row.get("id") or "").strip()
        if not img_id:
            continue
        source = str(row.get("source") or "").strip()
        parts.append(f"{img_id} ({source})" if source else img_id)
    return ", ".join(parts)


def _image_refs_arg(args: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """Extract an explicit ``image_refs`` list (including ``[]``) from top-level or options."""
    if "image_refs" in args and args["image_refs"] is not None:
        return {"image_refs": args["image_refs"]}
    if "image_refs" in options and options["image_refs"] is not None:
        return {"image_refs": options["image_refs"]}
    return {}


def _coding_agent_create_args(
    ref: str,
    task: str,
    context: str,
    criteria: str,
    args: dict[str, Any],
    options: dict[str, Any],
) -> dict[str, Any]:
    return {
        "action": "create",
        "prompt": _brief(task, context, criteria),
        **_brief_extras(task, context, criteria, options),
        **({"cli": ref} if ref else {}),
        **_coding_agent_options(options),
        **_image_refs_arg(args, options),
    }


class DelegateTool:
    """Hand work to an agent, a pane, a team thread, a mission, a routine or a skill."""

    name: str = DELEGATE_NAME
    risk_tier: str = "monitor"
    is_action_tool: bool = True
    description: str = (
        "THE way to hand work to someone else: pick the target, give the task, get a job_id "
        "(the handle for job_status, await_jobs, verify_delegate). target: 'agent:<name>' "
        "(a named team agent; bare 'agent' lets the lead pick), 'coding_agent' (a NEW "
        "coding agent opened as a chat thread in the Agentic IDE; the only way to start "
        "one — use automatically whenever the person asks for a clear code, UI, bugfix, "
        "or feature change in their project, including annotated bug/UI screenshots, "
        "without waiting for 'spawn an agent'; do NOT auto-spawn for pure questions, "
        "small talk, explicit thinking out loud, or sensitive external actions like "
        "sending messages/emails, spending money, or deleting data), "
        "'pane:<terminal id, call-sign or thread code>' "
        "(a coding agent already open), 'team_thread' (several models plan, build and "
        "review one task; asks first where the chat asks), 'mission' (one background worker in its "
        "own checkout, for a real work product), 'routine' (work on a schedule), "
        "'skill:<slug>' (load an installed skill to follow now). The result only says the "
        "work was handed over, never that it is done. wait='until_done' also waits up to "
        "wait_timeout_s and reports the job's own record. An unclear name returns "
        "needs_clarification: ask first. Not for answers you can give yourself or status "
        "reads (work_board, society_status). For independent parts of a Git change, "
        "use one coding_agent call with top-level tasks and a final review. Choose each "
        "task's model from available runners. Preserve explicit choices. Simple jobs omit tasks. "
        "For parallel orders, name each agent's exclusive files or directories on an "
        "'Owned paths:' line. Wait for conflicting work to finish before assigning it again. "
        + AGENT_BRIEF_RULE
        + " options by target: coding_agent: cli, model (omit both to auto-pick the best "
        "healthy subscription using usage, preferences and live quota state), effort, speed "
        "(e.g. Fast, separate from model), count, folder/project/workspace, image_refs (also "
        "accepted top-level; pass relevant visual reference IDs or [] when no attached image "
        "is needed), mode grid only when a terminal, pane or grid was asked for; pane: "
        "workspace_id, request_id, while_busy, image_refs; "
        "For an explicit project rule the person asks to remember, call coding_agent with "
        "options.folder and options.project_decision={rule, reason, paths?, supersedes?}. "
        "Quote rule and reason from their message. This saves only, starting no work. "
        "team_thread: cwd, seats, mode, title; "
        "mission: action; routine: agent, title, schedule, announce_on_success, services "
        "(every service or site a run needs an account for; 'blocked' means set up but "
        "cannot run until its readiness blockers are fixed); agent: refs."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": (
                    "agent:<id or name> | coding_agent | pane:<stable id or call-sign> | "
                    "team_thread | mission | routine | skill:<slug>"
                ),
            },
            "task": {
                "type": "string",
                "description": (
                    "The brief: outcome and why, facts it cannot see, the person's limits. "
                    "Goal, not steps."
                ),
            },
            "context": {
                "type": "string",
                "description": (
                    "What it cannot see: errors verbatim, repro, starting files, decisions, "
                    "approaches ruled out. No secrets."
                ),
            },
            "completion_criteria": {
                "type": "string",
                "description": (
                    "Checkable proof of done: a passing test, a command and output, a PR state."
                ),
            },
            "tasks": TASKS_SCHEMA,
            "reply": REPLY_POLICY_SCHEMA,
            "wait": {
                "type": "string",
                "enum": ["none", "until_done"],
                "description": (
                    "none (default): return the job_id now. until_done: also wait up to "
                    "wait_timeout_s."
                ),
            },
            "wait_timeout_s": {
                "type": "number",
                "description": f"With wait=until_done: seconds to wait, 1 to {int(_MAX_WAIT_S)}.",
            },
            "image_refs": {
                "type": "array",
                "maxItems": 20,
                "uniqueItems": True,
                "items": {"type": "string"},
                "description": (
                    "For coding_agent and pane targets: IDs of user-attached images or appshots "
                    "relevant to this task. Pass only the IDs the coding agent needs, or [] when "
                    "the task uses no images."
                ),
            },
            "options": {
                "type": "object",
                "description": "Target-specific extras, see the tool description.",
            },
        },
        "required": ["target", "task"],
    }

    def __init__(
        self,
        sources: Callable[[], Mapping[str, Any]],
        *,
        store_resolver: Callable[[], Any | None] | None = None,
    ) -> None:
        self._sources = sources
        self._store_resolver = store_resolver

    # -- approval tier follows the implementation ---------------------------------

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        options = (args or {}).get("options")
        if "tasks" in (args or {}) or (isinstance(options, dict) and "project_decision" in options):
            return "ask"
        parsed = parse_target((args or {}).get("target"))
        if isinstance(parsed, tuple) and parsed[0] == "team_thread":
            return "ask"  # several model seats on one task
        return self.risk_tier

    def reversibility_for_args(self, args: dict[str, Any]) -> str | None:
        """A teammate's calls are judged one by one, and a skill is a text. A coding agent,
        a mission or a new routine stays undeclared, as the tool behind it is."""
        parsed = parse_target((args or {}).get("target"))
        plain = "tasks" not in (args or {}) and isinstance(parsed, tuple)
        return "reversible" if plain and parsed[0] in ("agent", "skill") else None

    def describe_args(self, args: dict[str, Any]) -> dict[str, str]:
        summary = {
            "target": str((args or {}).get("target") or ""),
            "task": str((args or {}).get("task") or "")[:240],
        }
        options = (args or {}).get("options") or {}
        choice = options.get("project_decision") if isinstance(options, dict) else None
        if isinstance(choice, dict):
            summary["project"] = str(options.get("folder") or "")[:400]
            summary["rule"] = str(choice.get("rule") or "")[:240]
            summary["reason"] = str(choice.get("reason") or "")[:240]
        if "tasks" in (args or {}):
            try:
                plan = CodingPlan.parse(args["tasks"])
            except ValueError as exc:
                # Show the validation reason on the approval card itself.
                summary["plan"] = str(exc)
            else:
                summary["plan"] = "\n".join(
                    f"{step.id} ({' / '.join(step.picks.values()) or 'auto'}): "
                    f"{step.task[:160]} [{', '.join(step.owns) or 'no edits'}]"
                    for step in plan.assignments
                )
        return summary

    # -- execution ----------------------------------------------------------------

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        args = args or {}
        invalid = self._validate(args)
        if isinstance(invalid, ToolResult):
            return invalid
        kind, ref, wait, timeout = invalid
        tool = self._implementation(kind)
        target = f"{kind}:{ref}" if ref else kind
        if tool is None:
            return _answer(
                target, "failed", None, False, error=f"The {kind} hand-off is not available here."
            )
        options = args["options"] if isinstance(args.get("options"), dict) else {}
        if kind == "coding_agent" and "project_decision" in options:
            from dodaios.briefs.record_decision import save

            return await save(target, options)
        if options.get("prepare") and kind in _BRIEFED_KINDS:
            # Look first, then brief: the facts for this request, nothing sent.
            return await self._prepare(kind, ref, tool, args, ctx)
        dispatch_args = {
            k: args.get(k)
            for k in (
                "target", "task", "tasks", "context", "completion_criteria", "reply", "image_refs",
                "options",
            )
            if args.get(k) not in (None, "", {})
        }

        async def dispatch() -> ToolResult:
            return await self._route(kind, ref, tool, args, ctx)

        result = await self._once(dispatch_args, ctx, dispatch)
        output = result.output if isinstance(result.output, dict) else {}
        if result.success and wait == "until_done" and isinstance(output.get("job_id"), str):
            output = await self._wait(output, timeout)
            if kind == "coding_agent" and output.get("state") == "failed":
                output.pop("next_step", None)
                return ToolResult(
                    success=False, output=output, artifacts=result.artifacts,
                    error=_first_text(output.get("error"), output.get("summary")) or "Turn failed.",
                )
            return ToolResult(
                success=result.success, output=output, artifacts=result.artifacts
            )
        return result

    def _validate(self, args: dict[str, Any]) -> tuple[str, str, str, float] | ToolResult:
        parsed = parse_target(args.get("target"))
        if isinstance(parsed, str):
            return ToolResult(False, None, parsed)
        if not str(args.get("task") or "").strip():
            return ToolResult(False, None, "task is required: say what the work is.")
        wait = str(args.get("wait") or "none").strip().lower()
        if wait not in ("none", "until_done"):
            return ToolResult(False, None, "wait must be 'none' or 'until_done'.")
        raw_timeout = args.get("wait_timeout_s")
        try:
            timeout = float(raw_timeout) if raw_timeout is not None else 60.0
        except (TypeError, ValueError):  # the model is told, in the result, to send seconds
            return ToolResult(False, None, "wait_timeout_s must be a number of seconds.")
        options = args.get("options")
        if options is not None and not isinstance(options, dict):
            return ToolResult(False, None, "options must be an object.")
        error = self._validate_extras(args, options or {}, parsed[0])
        if error is not None:
            return error
        return parsed[0], parsed[1], wait, min(max(timeout, 1.0), _MAX_WAIT_S)

    @staticmethod
    def _validate_extras(args: dict, options: dict, kind: str) -> ToolResult | None:
        if "tasks" in options:
            return ToolResult(False, None, "Pass tasks at the top level, outside options.")
        if "tasks" in args:
            if kind != "coding_agent" or any(
                options.get(k) for k in ("agents", "count", "prepare")
            ) or options.get("mode", "chat") != "chat":
                return ToolResult(False, None, "Tasks require a coding_agent plan in chat mode.")
            if args.get("image_refs") or options.get("image_refs"):
                return ToolResult(False, None, "Use a single coding agent for image references.")
            try:
                CodingPlan.parse(args["tasks"])
            except ValueError as exc:
                log.info("Declining invalid coding plan: %s", exc)
                return ToolResult(False, None, str(exc))
        option_refs = options.get("image_refs")
        for raw_refs in (args.get("image_refs"), option_refs):
            if raw_refs is None:
                continue
            if (
                not isinstance(raw_refs, list)
                or len(raw_refs) > 20
                or any(not isinstance(item, str) for item in raw_refs)
            ):
                return ToolResult(
                    False, None, "image_refs must be a list of at most 20 image IDs."
                )
        return None

    def _implementation(self, kind: str) -> Any | None:
        tools = self._sources()
        by_name = {_canonical(name): tool for name, tool in tools.items()}
        for name in _IMPLEMENTATION[kind]:
            tool = by_name.get(_canonical(name))
            if tool is not None:
                return tool
        return None

    async def _once(
        self, dispatch_args: dict[str, Any], ctx: ExecutionContext, run: Callable[[], Any]
    ) -> ToolResult:
        """A repeat of the same hand-off in one turn gets the first receipt."""
        store = None
        if self._store_resolver is not None:
            try:
                store = self._store_resolver()
            except Exception:  # noqa: BLE001 - no society store means no deduplication
                log.debug("delegate: no idempotency store", exc_info=True)
        if store is None:
            return await run()
        from dodaios.society.idempotency import idempotency_key, run_once

        return await run_once(store, idempotency_key(ctx, DELEGATE_NAME, dispatch_args), run)

    async def _wait(self, output: dict[str, Any], wait_s: float) -> dict[str, Any]:
        from dodaios.plugins.tool.job_tools import AwaitJobsTool

        job_id = str(output["job_id"])
        waited = await AwaitJobsTool().execute(
            {"ids": [job_id], "timeout_s": wait_s}, None  # type: ignore[arg-type]
        )
        data = waited.output if isinstance(waited.output, dict) else {}
        rows = [*(data.get("finished") or []), *(data.get("still_running") or [])]
        row = next((r for r in rows if isinstance(r, dict) and r.get("job_id") == job_id), None)
        merged = {**output, "wait": data}
        if row:
            merged["state"] = row.get("state", merged.get("state"))
            for key in ("summary", "result_ref", "error"):
                if row.get(key):
                    merged[key] = row[key]
        return merged

    # -- routing ------------------------------------------------------------------

    async def _route(
        self, kind: str, ref: str, tool: Any, args: dict[str, Any], ctx: ExecutionContext
    ) -> ToolResult:
        task = str(args.get("task") or "").strip()
        options = dict(args.get("options") or {})
        context = str(args.get("context") or "").strip()
        criteria = str(args.get("completion_criteria") or "").strip()
        target = f"{kind}:{ref}" if ref else kind
        if kind == "agent":
            under = {
                "agent": ref,
                "task": task,
                **({"context": context} if context else {}),
                **({"completion_criteria": criteria} if criteria else {}),
                **({"reply_policy": args["reply"]} if args.get("reply") else {}),
                **({"refs": options["refs"]} if options.get("refs") else {}),
            }
        elif kind == "coding_agent":
            under = _coding_agent_create_args(ref, task, context, criteria, args, options)
            if "tasks" in args:
                # Only this ask-tier route may attach the trusted plan. The public
                # tasks also participate in the workspace's durable creation key.
                under.update(tasks=args["tasks"], _plan=CodingPlan.parse(args["tasks"]))
        elif kind == "pane":
            return await self._route_pane(ref, tool, task, criteria, context, args, options, ctx)
        elif kind == "team_thread":
            sent_back = await _check_team_brief(task, context, criteria, options)
            if sent_back is not None:
                return _answer(
                    target, "needs_revision", None, False,
                    error=str(sent_back.get("reason") or ""), detail=sent_back,
                )
            under = {
                "action": "start",
                "task": _brief(task, context, criteria),
                **{k: options[k] for k in ("cwd", "seats", "mode", "title") if k in options},
            }
        elif kind == "mission":
            under = {
                "utterance": task,
                "context_hints": [h for h in (context, criteria) if h],
                "action": str(options.get("action") or task[:80]),
                "target": str(options.get("target") or ""),
            }
        elif kind == "routine":
            under = {
                "agent_id": str(options.get("agent") or options.get("agent_id") or ""),
                "title": str(options.get("title") or task[:80]),
                "prompt": _brief(task, context, criteria),
                "schedule": options.get("schedule"),
                **(
                    {"announce_on_success": options["announce_on_success"]}
                    if options.get("announce_on_success")
                    else {}
                ),
                # What each run must reach; the creation checks it (society/readiness.py).
                **(
                    {"services": options["services"]}
                    if isinstance(options.get("services"), list)
                    else {}
                ),
            }
            missing = [k for k in ("agent_id", "schedule") if not under.get(k)]
            if missing:
                return _answer(
                    target,
                    "needs_clarification",
                    None,
                    False,
                    error="A routine needs options.agent and options.schedule.",
                    detail={"missing": ["agent" if m == "agent_id" else m for m in missing]},
                )
        else:  # skill
            under = {"skill_name": ref, "args": {"task": task}}
        return await self._call(kind, target, tool, under, ctx, summary_task=task)

    async def _route_pane(
        self,
        ref: str,
        tool: Any,
        task: str,
        criteria: str,
        context: str,
        args: dict[str, Any],
        options: dict[str, Any],
        ctx: ExecutionContext,
    ) -> ToolResult:
        """Resolve the pane first (that is the validation), then send under its request id."""
        target = f"pane:{ref}"
        scope = {k: options[k] for k in ("workspace_id", "workspace", "project_id", "project")
                 if options.get(k)}
        resolved = await _run(tool, {"action": "resolve", "terminal_id": ref, **scope}, ctx)
        data = resolved.output if isinstance(resolved.output, dict) else {}
        if not resolved.success or data.get("status") != "resolved":
            status = str(data.get("status") or "failed")
            state = "needs_clarification" if status == "needs_clarification" else "failed"
            return _answer(
                target, state, None, False,
                error=_first_text(data.get("reason"), resolved.error)
                or "The pane did not resolve.",
                detail=data or None,
            )
        found = data["target"] if isinstance(data.get("target"), dict) else {}
        send: dict[str, Any] = {
            "action": "send",
            **found,
            "request_id": options.get("request_id") or data.get("request_id"),
            "prompt": _brief(task, context, criteria),
            **_brief_extras(task, context, criteria, options),
            **({"while_busy": options["while_busy"]} if "while_busy" in options else {}),
            **_image_refs_arg(args, options),
        }
        return await self._call("pane", target, tool, send, ctx, summary_task=task)

    async def _prepare(
        self, kind: str, ref: str, tool: Any, args: dict[str, Any], ctx: ExecutionContext
    ) -> ToolResult:
        """The brief kit for a request: what to know before the brief is written.

        Starts nothing and writes no job: the result is facts for the writer
        (files that fit, the project's checks, what the person's words leave
        open, how the recipient wants to be written to).
        """
        task = str(args.get("task") or "").strip()
        options = dict(args.get("options") or {})
        target = f"{kind}:{ref}" if ref else kind
        # The kit is read by the workspace tool, whatever the target kind is.
        workspace = self._implementation("coding_agent")
        if workspace is None:
            return _answer(
                target, "failed", None, False, error="The brief kit is not available here."
            )
        tool = workspace
        under: dict[str, Any] = {"action": "brief_kit", "prompt": task}
        if kind == "coding_agent":
            under.update({k: options[k] for k in _CODING_AGENT_OPTIONS if options.get(k)})
            if ref:
                under["cli"] = ref
        elif kind == "pane":
            scope = {k: options[k] for k in ("workspace_id", "workspace", "project_id", "project")
                     if options.get(k)}
            resolved = await _run(tool, {"action": "resolve", "terminal_id": ref, **scope}, ctx)
            data = resolved.output if isinstance(resolved.output, dict) else {}
            found = data["target"] if isinstance(data.get("target"), dict) else {}
            if not resolved.success or not found:
                return _answer(
                    target, "needs_clarification", None, False,
                    error=_first_text(data.get("reason"), resolved.error)
                    or "The pane did not resolve.",
                    detail=data or None,
                )
            under.update(found)
        else:  # team_thread
            under["folder"] = str(options.get("cwd") or "")
        try:
            result = await _run(tool, under, ctx)
        except Exception as exc:  # noqa: BLE001 - no kit is a result, the brief is written without
            log.warning("delegate: brief kit failed", exc_info=True)
            return _answer(target, "failed", None, False, error=f"{type(exc).__name__}: {exc}")
        data = result.output if isinstance(result.output, dict) else {}
        if not result.success or data.get("status") != "prepared":
            return _answer(
                target, "failed", None, False,
                error=_first_text(data.get("reason"), result.error) or "No brief kit.",
                detail=data or None,
            )
        return _answer(target, "prepared", None, True, detail=data)

    async def _call(
        self,
        kind: str,
        target: str,
        tool: Any,
        under: dict[str, Any],
        ctx: ExecutionContext,
        *,
        summary_task: str,
    ) -> ToolResult:
        try:
            result = await _run(tool, under, ctx)
        except Exception as exc:  # noqa: BLE001 - a failed hand-off is a result, not a crash
            log.warning("delegate: %s hand-off raised", kind, exc_info=True)
            return _answer(target, "failed", None, False, error=f"{type(exc).__name__}: {exc}")
        data = result.output if isinstance(result.output, dict) else None
        artifacts_id = _find_job_id(list(result.artifacts))
        job_id = _find_job_id(result.output) or artifacts_id
        if _nothing_started(kind, result.success, data):
            status = str((data or {}).get("status") or (data or {}).get("state") or "")
            state = (
                status
                if status in (
                    "needs_clarification",
                    "needs_revision",
                    "refused",
                    "image_selection_required",
                )
                else "failed"
            )
            return _answer(
                target, state, job_id, False,
                error=result.error or _first_text(result.output) or _reason_of(data),
                detail=data if data is not None else result.output,
            )
        if not job_id:
            job_id = self._ledger_fallback(kind, target, summary_task, ctx, under)
        state = _handoff_state(kind, data)
        readiness = _readiness_of(data) if kind == "routine" else None
        if kind == "routine" and job_id:
            # Scheduling is finished either way; whether a run can work is said beside it.
            blocked = readiness is not None and readiness.get("status") == "blocked"
            jobs.finish(
                job_id,
                "done",
                summary=(
                    "The routine is scheduled but not ready to run: "
                    + str(readiness.get("instruction") or "")[:400]
                    if blocked and readiness is not None
                    else "The routine is scheduled."
                ),
            )
            state = "blocked" if blocked else "done"
            if readiness is not None and readiness.get("instruction"):
                return _answer(
                    target, state, job_id, True, detail=data, artifacts=result.artifacts,
                    readiness=readiness,
                )
        if kind == "skill" and job_id:
            jobs.finish(job_id, "done", summary=f"Instructions of {target} loaded for this turn.")
            state = "done"
        return _answer(
            target, state, job_id, True, detail=data if data is not None else result.output,
            artifacts=result.artifacts,
        )

    @staticmethod
    def _ledger_fallback(
        kind: str, target: str, task: str, ctx: ExecutionContext, under: dict[str, Any]
    ) -> str | None:
        """A job row for a hand-off whose implementation wrote none."""
        state = (
            "queued" if kind == "coding_agent"
            else "running" if kind in ("mission", "team_thread", "agent")
            else "blocked"
        )
        job_id = jobs.start(
            _LEDGER_KIND[kind], target=target, title=task[:120], ctx=ctx, state=state,
        )
        if job_id and state == "blocked":
            jobs.finish(
                job_id,
                "blocked",
                summary="Handed over; the implementation recorded no completion evidence.",
            )
        return job_id


def _brief(task: str, context: str, criteria: str) -> str:
    brief = task
    if context:
        brief += "\n\nRelevant context:\n" + context
    if criteria:
        brief += "\n\nCompletion criteria:\n" + criteria
    return brief


def _brief_extras(
    task: str, context: str, criteria: str, options: dict[str, Any]
) -> dict[str, Any]:
    """What the brief pipeline reads beside the joined prompt (``dodaios.briefs``).

    The brief's three parts unjoined, so its done-when points are known as
    such, and what the writer says the person's words stand for
    (``options.resolved``), which the project's glossary keeps.
    """
    from dodaios.briefs.handoff import PARTS_KEY

    extras: dict[str, Any] = {
        PARTS_KEY: {"task": task, "context": context, "criteria": criteria}
    }
    if isinstance(options.get("resolved"), list):
        extras["_resolved_words"] = options["resolved"]
    return extras


async def _check_team_brief(
    task: str, context: str, criteria: str, options: dict[str, Any]
) -> dict[str, Any] | None:
    """The reply for a team thread's brief that goes back to its writer, else ``None``.

    A team thread is briefed like any coding agent; its seats are picked by
    the team, so only the folder is known of the recipient. A fault in the
    check lets the hand-off through.
    """
    from dodaios.briefs import handoff
    from dodaios.briefs.model import Recipient

    if not handoff.enabled():
        return None
    try:
        decision = await handoff.check(
            _brief_extras(task, context, criteria, options),
            [Recipient(kind="team_thread", folder=str(options.get("cwd") or ""))],
        )
    except Exception:  # noqa: BLE001 - the check must not cost the person their hand-off
        log.warning("delegate: team brief check failed; the hand-off goes on", exc_info=True)
        return None
    return None if decision.send else decision.reply()


async def _run(tool: Any, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
    from dodaios.safety.tool_executor import execute_inner

    clean = {k: v for k, v in args.items() if v is not None}
    return await execute_inner(tool, clean, ctx)


def _readiness_of(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """The readiness block of a routine creation's answer, if it carries one."""
    body = (data or {}).get("response")
    found = (body if isinstance(body, dict) else data or {}).get("readiness")
    return found if isinstance(found, dict) and found.get("status") else None


def _answer(
    target: str,
    state: str,
    job_id: str | None,
    success: bool,
    *,
    error: str = "",
    detail: Any = None,
    artifacts: tuple[Any, ...] = (),
    readiness: dict[str, Any] | None = None,
) -> ToolResult:
    from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL

    if error == VOICE_CONFIRM_SENTINEL:  # the implementation asks first; the yes runs that one
        return ToolResult(success=False, output=detail, error=error)
    output: dict[str, Any] = {"job_id": job_id, "target": target, "state": state}
    if error:
        output["error"] = error
    if detail is not None:
        output["detail"] = detail
    if readiness is not None:
        # Scheduled, but a run cannot work yet: the cards to open come before any "done".
        output["readiness"] = readiness
        output["next_step"] = str(readiness.get("instruction") or "")
    elif success and job_id and state == "queued" and target.partition(":")[0] == "coding_agent":
        output["next_step"] = (
            "Delivery accepted. Check job_status for runner activity or a startup failure."
        )
    elif success and job_id:
        output["next_step"] = (
            "Handed over, not done. Check job_status or await_jobs before you say it is finished."
        )
    elif state == "image_selection_required":
        output["next_step"] = (
            "Nothing was sent. Retry delegate with the relevant IDs in image_refs, or "
            "image_refs=[] if this task does not use any attached images."
        )
    elif state == "needs_revision":
        output["next_step"] = (
            "Nothing was sent. Revise the brief with detail.fix and detail.brief_kit, then "
            "call delegate again with the same target; the revised brief is sent as it is."
        )
    elif state == "prepared":
        output["next_step"] = (
            "Nothing was sent. Write the brief from detail.brief_kit and call delegate again "
            "without options.prepare."
        )
    return ToolResult(
        success=success, output=output, error=None if success else (error or state),
        artifacts=artifacts,
    )
