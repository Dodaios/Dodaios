"""Run each scheduled execution in its own persisted, unattended owner chat."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import Any, Final
from uuid import uuid4

from dodaios.core.protocols import CapacityDeferred, RoutineDeferred
from dodaios.safety.bypass import ORDER, OUTSIDE
from dodaios.safety.reversibility import LOOK_ONLY, OWN_TOOLS, OWNER_MANDATE, autonomy_origin

from .chat_binding import SURFACE, _workspace, pair_for
from .display_name import display_name
from .roster import LEAD_AGENT_ID
from .routines import TRIGGER_TAG, agent_id_from_tags, routine_seat

log = logging.getLogger(__name__)

#: Beside :data:`TRIGGER_TAG`: a preparation (its JSON answer is read back by the code that
#: started it, never shown), and the one that tries a failing check in a throwaway worktree.
_PREPARE_TAG: Final[str] = "lead-prepare"
_REPRO_TAG: Final[str] = "lead-repro"
_SHELL_TOOLS: Final[frozenset[str]] = frozenset({"Bash", "RunCommand", "society_shell"})

#: Marks a per-execution routine chat: ``society:<agent>:routine:<task>:<run>``.
ROUTINE_SESSION_MARKER = ":routine:"


def is_routine_session(session_id: str) -> bool:
    """Whether ``session_id`` is an unattended routine execution's own chat."""
    return ROUTINE_SESSION_MARKER in (session_id or "")


def run_refs(session_id: str) -> dict[str, str]:
    """``agent_id`` and ``task_id`` of a routine run's own chat; empty for any other chat."""
    owner, marker, run = (session_id or "").partition(ROUTINE_SESSION_MARKER)
    if not marker:
        return {}
    return {"agent_id": owner.removeprefix("society:"), "task_id": run.rpartition(":")[0]}


async def guard_owned_routine(runtime: Any, tags: tuple[str, ...]) -> Any:
    """Check live owner availability for both chat and native workflow actions."""
    agent_id = agent_id_from_tags(tags)
    if agent_id is None:
        return None
    if await runtime.store.kill_switch():
        raise RuntimeError("The society is halted")
    agent = await runtime.roster.get(agent_id)
    if agent is None or str(agent.state) != "active":
        raise RuntimeError("The routine owner is unavailable or paused")
    return agent


async def owned_action_mode(runtime: Any, tags: tuple[str, ...]) -> str:
    """:func:`guard_owned_routine` for an action without a chat of its own, and the most it may
    do unasked (:func:`_origin_mode`)."""
    await guard_owned_routine(runtime, tags)
    return _origin_mode(runtime.chat_service(), tags)


def _billed_via_api(provider: str, account_id: str = "") -> bool:
    """Whether ``provider`` answers through an API key on the society surface.

    CLI seats (subscriptions) and keyless local providers never touch an API
    key; ``brain``/``api`` runners do. Decided by asking the runner and the
    row, never by matching a provider name (AP-21).
    """
    try:
        from dodaios.agent_chat.catalog import provider_row
        from dodaios.agent_chat.service import resolve_runner
    except Exception:  # noqa: BLE001 — without the catalog every seat counts as billed
        return True
    row = provider_row(provider)
    if row is not None and bool(getattr(row, "keyless", False)):
        return False
    return resolve_runner(provider, surface=SURFACE, account_id=account_id) in (
        "brain", "api", "unknown",
    )


async def _subscription_seat(cfg: Any) -> tuple[str, str, str] | None:
    """The Jarvis chat's current subscription seat, if it has one.

    Mirrors what a typed turn on the front page resolves to
    (``AgentChatService.send``): the global worker pick mapped through the
    subscription aliases. ``None`` when the front page itself runs on an API
    key or is unconfigured.
    """
    try:
        from dodaios.brain.task_seats import subscription_seat_off_loop
        from dodaios.core.model_selection import worker_selection
    except Exception:  # broad-except: no selection layer means no subscription seat
        log.debug("routine seat: subscription selection layer unavailable", exc_info=True)
        return None
    try:
        selection = worker_selection(cfg)
    except Exception:  # broad-except: unreadable config reads as no seat
        log.warning("routine seat: failed to read worker selection from config", exc_info=True)
        return None
    if selection is None or not selection.provider:
        return None
    mapped = await subscription_seat_off_loop(selection.provider)
    if mapped is not None:
        return mapped[0], selection.model or "", selection.reasoning_effort or ""
    if not _billed_via_api(selection.provider):
        return selection.provider, selection.model or "", selection.reasoning_effort or ""
    return None


async def conversation_seat(runtime: Any) -> dict[str, str]:
    """The seat of the lead's own conversation, when it bills no API key; else ``{}``.

    An install without a global model pick (``brain.worker``) has no
    subscription seat to read from the config, yet the person talks to the
    assistant every day on a signed-in subscription. That conversation's seat
    is the one an owner without its own provider answers on.
    """
    try:
        from dodaios.agent_chat.lead import lead_session
        from dodaios.brain.task_seats import subscription_seat_off_loop

        service = runtime.chat_service()
        session = lead_session(service, create=False) if service is not None else None
        provider = str(getattr(session, "provider", "") or "")
        if not provider:
            return {}
        account_id = str(getattr(session, "account_id", "") or "")
        mapped = await subscription_seat_off_loop(provider)
        if mapped is None and _billed_via_api(provider, account_id):
            return {}
        seat = {
            "provider": mapped[0] if mapped is not None else provider,
            "model": str(getattr(session, "model", "") or ""),
            "effort": str(getattr(session, "effort", "") or ""),
        }
        if account_id:
            seat["account_id"] = account_id
        return seat
    except Exception:  # noqa: BLE001 — no readable conversation: no seat from it
        log.debug("routine seat: lead conversation seat unreadable", exc_info=True)
        return {}


async def _seat_for_run(runtime: Any, agent: Any, task_id: str) -> tuple[str, str, str, str]:
    """The ``(provider, model, effort, account_id)`` this run answers on.

    A pinned routine seat wins (the model the owner ran on when the routine
    was created, or what the person later picked for it — an explicit choice,
    billed as chosen). Unpinned legacy rows follow the owner's live seat, but
    never slide silently onto an API-key chain: an owner without an explicit
    provider takes the Jarvis chat's subscription seat, and when there is no
    usable subscription seat the run fails honestly instead of billing a key.
    Without a global model pick that subscription seat is the one the lead's
    own conversation answers on (:func:`conversation_seat`).
    """
    cfg = runtime.config()
    pinned = {"provider": "", "model": "", "effort": "", "account_id": ""}
    try:
        task_store, _ = runtime.task_services()
        if task_store is not None:
            spec = await task_store.get_spec(task_id)
            if spec is not None:
                pinned = routine_seat(spec)
    except Exception:  # broad-except: an unreadable spec falls back to the live seat
        log.warning(
            "routine seat: could not read pinned seat for %s; falling back to live seat",
            task_id,
            exc_info=True,
        )
        pinned = {"provider": "", "model": "", "effort": "", "account_id": ""}
    if pinned["provider"]:
        return pinned["provider"], pinned["model"], pinned["effort"], pinned["account_id"]
    account_id = str(getattr(agent, "account_id", "") or "")
    if getattr(agent, "provider", ""):
        _provider, _model, _effort = pair_for(cfg, agent)
        return _provider, _model, _effort, account_id
    subscription = await _subscription_seat(cfg)
    if subscription is not None:
        provider, model, effort = subscription
        return provider, model, effort, account_id
    conversation = await conversation_seat(runtime)
    if conversation.get("provider"):
        return (
            conversation["provider"],
            conversation.get("model", ""),
            conversation.get("effort", ""),
            conversation.get("account_id") or account_id,
        )
    try:
        provider, model, effort = pair_for(cfg, agent)
    except PermissionError as exc:
        raise RuntimeError(
            "The routine has no model seat: the owner names no provider and no "
            f"subscription seat is available ({exc}). Pick a model for the agent "
            "or for this routine."
        ) from exc
    if _billed_via_api(provider):
        raise RuntimeError(
            "The routine stays on its owner's model and was not rerouted: the owner "
            "names no provider and the only fallback would bill an API key. Pick a "
            "subscription model for the agent or for this routine."
        )
    return provider, model, effort, account_id


async def _hold_unattended_run_off_keys(
    provider: str, account_id: str, tags: tuple[str, ...] = ()
) -> None:
    """Apply the background billing rule to a run nobody started by hand.

    Once a subscription is connected (``brain.background_policy``), unattended
    work never bills a per-token API key: a scheduled, triggered or webhook run
    whose seat answers through a key is skipped with a readable reason
    (:class:`~dodaios.brain.background_policy.BackgroundDeferred`; the task
    runner records it and a recurring routine fires again at its next
    occurrence). The seat is not swapped for another one: the routine stays
    on its model. A "Run now" click is the person's own start and runs on the
    seat as chosen; so is a check-in the person asked for in so many words
    (``lead-checkin`` tag), which they requested for exactly this moment, and
    the comments they sent on a node (``node-comments:<id>``, sent with a
    click); an install that never connected a subscription keeps billing the
    seat it picked, so a single-key download still works.
    """
    from dodaios.agent_chat.checkins import CHECKIN_TAG
    from dodaios.core.protocols import current_started_by_user
    from dodaios.nodes.comments import is_comments_tag

    if (
        current_started_by_user.get()
        or CHECKIN_TAG in tags
        or any(is_comments_tag(tag) for tag in tags)
        or not _billed_via_api(provider, account_id)
    ):
        return
    from dodaios.brain.background_policy import BackgroundDeferred, subscription_mode
    from dodaios.providers.catalog import PROVIDERS

    # Every subscription is asked, not only this seat's provider: the record of an
    # earlier login can be missing or damaged.
    brains = tuple(spec.id for spec in PROVIDERS if spec.tier == "brain")
    if not await asyncio.to_thread(lambda: subscription_mode() or subscription_mode(brains)):
        return
    log.info("routine: skipping an unattended run on the per-token seat %s", provider)
    raise BackgroundDeferred(
        f"A subscription is connected, so this scheduled run did not bill the routine's "
        f"API-key seat ({provider}). Pick a subscription or local model for the routine, "
        "or start it with Run now.",
        code="api_key_seat",
        provider=provider,
    )


class SeatCooling(CapacityDeferred):
    """The run's seat is in a usage-limit cooldown or needs a login; it waits."""


async def _gate_on_seat_health(
    provider: str, model: str, account_id: str, *, autonomous: bool
) -> None:
    """Fail fast on a seat that cannot run; make unattended work WAIT, not burn attempts.

    A seat real calls found limited or signed out (see ``brain.seat_health``)
    defers an unattended run with the reset time in its reason: a recurring
    routine fires again at its next occurrence, an autonomous one pauses and
    resumes. A person's own start ("Run now") fails at once with the readable
    cause instead of a doomed turn. The seat is never swapped.
    """
    from dodaios.core.protocols import current_started_by_user

    from .seat_preflight import preflight_seat

    problem = await preflight_seat(provider, model, account_id)
    if problem is None:
        return
    unattended = not current_started_by_user.get()
    waits = problem.cls in ("quota", "rate_limit", "auth")
    if unattended and waits:
        log.info("routine: waiting on seat %s (%s)", provider, problem.cls)
        if autonomous:
            raise RoutineDeferred(f"Background work is waiting: {problem.text}")
        raise SeatCooling(
            f"This scheduled run waited: {problem.text}",
            code="seat_cooldown",
            provider=provider,
        )
    raise RuntimeError(problem.text)


_SKILL_PROMPT_PREFIX = "It is time for the '"
_SKILL_INSTRUCTIONS_MARKER = "' instructions:\n"


def _routine_language_sample(bare_prompt: str) -> str:
    """Strip the scheduled-skill English wrapper so language detection reads the skill body."""
    if bare_prompt.startswith(_SKILL_PROMPT_PREFIX) and _SKILL_INSTRUCTIONS_MARKER in bare_prompt:
        body = bare_prompt.split(_SKILL_INSTRUCTIONS_MARKER, 1)[1].strip()
        if body:
            return body
    return bare_prompt


def _resolve_routine_output_language(cfg: Any, bare_prompt: str, title: str = "") -> str:
    """Resolve the routine's reply language before English boilerplate is prepended.

    Under ``reply_language="auto"``, returns a non-English language detected
    from the bare routine prompt (or scheduled skill body) so the English
    routine framing does not flip German/Portuguese/French/etc. routines to
    English. Explicit ``brain.reply_language`` pins are returned directly.
    """
    from dodaios.core.turn_language import (
        normalize_any_language_tag,
        resolve_conversation_language,
    )
    from dodaios.i18n.locales import LANGUAGE_NAMES

    raw_pin = str(
        getattr(getattr(cfg, "brain", None), "reply_language", "auto") or "auto"
    ).strip().lower()
    explicit_pin = (
        raw_pin not in ("", "auto", "unknown")
        and normalize_any_language_tag(raw_pin) in LANGUAGE_NAMES
    )
    sample = _routine_language_sample(bare_prompt)
    resolved = resolve_conversation_language(raw_pin, "", sample)
    if resolved == "unknown" and title:
        resolved = resolve_conversation_language(raw_pin, "", title)
    if resolved == "unknown":
        return ""
    if explicit_pin or resolved != "en":
        return resolved
    return ""


def _routine_send_kwargs(output_language: str) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"direct_user": False, "routine_run": True}
    if output_language:
        kwargs["output_language"] = output_language
    return kwargs


def _built_itself(tags: tuple[str, ...]) -> bool:
    from dodaios.self_build.builders import PROVENANCE

    return PROVENANCE in tags


async def _looking_mode(tags: tuple[str, ...], provider: str, account_id: str) -> str:
    """``ask`` for a run that may only look, ``""`` for any other routine.

    A ritual gathers ahead like this, and so does a routine the self-building loop made:
    nobody ordered it, so nothing leaves the machine (docs/self-build.md, rule 7), whatever
    its prompt says. A model that cannot ask would act unasked, so there no run starts.
    """
    from dodaios.rituals import prepare as rituals
    from dodaios.standing_tasks.service import can_ask

    if not _built_itself(tags):
        return await rituals.permission_mode(tags, provider=provider, account_id=account_id)
    if not can_ask(provider, account_id):
        raise RuntimeError(
            "Dodaios built this routine by itself, so it may only look, and its model cannot "
            "ask for an approval in a background run, so the run did not start. Pick a model "
            "for it that can ask (Dodaios' own, Claude Code or Codex)."
        )
    return "ask"


def _from_outside(tags: tuple[str, ...]) -> bool:
    """Whether an outside event started this run, or somebody else's words set the routine up."""
    return TRIGGER_TAG in tags or set_up_by_asking(tags) == OUTSIDE


def _event_mode(tags: tuple[str, ...], provider: str, account_id: str) -> str:
    """``ask`` for a run from outside (:func:`_from_outside`), ``""`` for any other routine.

    What the event says can steer the run, so nothing that changes something runs unasked,
    a coding CLI's own shell and file tools included. Its cards are answered by
    :func:`_park_open_cards`, a preparation's by ``rituals.answer_open_cards``.
    """
    if not _from_outside(tags):
        return ""
    from dodaios.standing_tasks.service import can_ask

    if not can_ask(provider, account_id):
        raise RuntimeError(
            "An event from outside started this work, and its model cannot ask for an "
            "approval in a background run, so the run did not start. Pick a model for the "
            "assistant that can ask (Dodaios' own, Claude Code or Codex)."
        )
    return "ask"


def _origin_mode(service: Any, tags: tuple[str, ...]) -> str:
    """The most a routine an agent set up in a chat may do: ``""`` when no chat is recorded.

    The mode that chat had when the routine was created, and less when it has been narrowed
    since; the same for every chat an agent changed it from. A mode nobody knows counts as
    ``ask``. Work an agent derived itself (``autonomous``) also waits while the chat it comes
    from is gone or only plans.
    """
    from dodaios.agent_chat.service import in_bypass

    from .autonomous_routines import ORIGIN_PERMISSION_TAG, ORIGIN_SESSION_TAG

    def tagged(prefix: str) -> list[str]:
        return [tag[len(prefix):] for tag in tags if tag.startswith(prefix)]

    saved, chats = tagged(ORIGIN_PERMISSION_TAG), tagged(ORIGIN_SESSION_TAG)
    autonomous = "autonomous" in tags
    if not (saved or chats or autonomous):
        return ""
    origins = [service.store.get_session(chat) for chat in chats]
    first = origins[0] if origins else None
    if autonomous and (first is None or first.permission_mode in {"plan", "read-only"}):
        raise RoutineDeferred("Background work is waiting for its originating chat permissions")
    now = ("bypass" if in_bypass(o) else o.permission_mode for o in origins if o)
    modes = [*(saved or [""]), *now]
    order = ("always_ask", "ask", "accept-edits", "bypass")
    return min((_society_word(mode) for mode in modes), key=order.index)


def set_up_by_asking(tags: Iterable[str]) -> str:
    """Whether a chat that asks, or somebody else's words, set up or changed this task or
    workflow: its runs never do more than that. ``""`` or the mark of ``safety.bypass``."""
    from .autonomous_routines import ORIGIN_PERMISSION_TAG

    saved = [t[len(ORIGIN_PERMISSION_TAG):] for t in tags if t.startswith(ORIGIN_PERMISSION_TAG)]
    if OUTSIDE in saved:
        return OUTSIDE
    return ORDER if any(_society_word(mode) != "bypass" for mode in saved) else ""


def _society_word(mode: str) -> str:
    """A chat's mode in the words a society chat has; a coding chat has its own ladder."""
    from dodaios.agent_chat.permissions import stance_of

    if mode == "always_ask":
        return mode
    # "auto" is less than everything on some ladders: it counts as the lower meaning.
    return {2: "accept-edits", 3: "bypass"}.get(2 if mode == "auto" else stance_of(mode), "ask")


def _run_mode(
    service: Any, agent: Any, tags: tuple[str, ...], seat: tuple[str, str], *given: str,
    own: str = "bypass", event: str = "",
) -> str:
    """The permission mode of this run's chat: the first of ``given`` that says something,
    else what the chat it was asked for in had, else the agent's ``own`` (:func:`own_mode`).

    A model that cannot ask would do everything unasked whatever the mode says, so on such a
    ``seat`` (provider, account) only a routine that may do everything starts. In the agent's
    own mode it runs as the agent's chat does on that seat. ``event`` (:func:`_event_mode`) is
    the most a run that an event from outside started gets.
    """
    from dodaios.standing_tasks.service import can_ask

    mode = next(filter(None, given), "") or _origin_mode(service, tags)
    if event and not any(given):
        return "always_ask" if "always_ask" in (mode, own) else event
    if not mode:
        return own
    if mode == "accept-edits" and agent.approval_mode is not None:
        # The agent's own gate knows ask and bypass only, and would read this as bypass.
        mode = "ask"
    if mode != "bypass" and not can_ask(*seat):
        raise RuntimeError(
            "This routine may not act unasked, because the chat it was set up in asks first, and "
            "its model cannot ask for an approval in a background run, so the run did not start. "
            "Pick a model for the agent or for this routine that can ask (Dodaios' own, Claude "
            "Code or Codex)."
        )
    return mode


def own_mode(cfg: Any, agent: Any) -> str:
    """The mode of a routine the person set up themselves: the agent's own, for the assistant
    the app's. An agent from before the modes keeps its ceiling, which its tools read."""
    if own := getattr(agent, "approval_mode", None):
        return str(own)
    if agent.agent_id != LEAD_AGENT_ID:
        return "bypass"
    return str(getattr(getattr(cfg, "safety", None), "approval_mode", "") or "bypass")


def _approved_order(approved: dict[str, Any] | None) -> tuple[str, str, list[str]]:
    """The title, the work order and the key of the one call an approved run makes."""
    if not approved:
        return "", "", []
    from dodaios.agent_chat.approval_defer import call_key

    from .parked_calls import work_order
    from .surface import call_in_words

    name, args = approved["name"], approved["args"]
    return call_in_words(name, args), work_order(approved), [call_key(name, args)]


def _may_too(tags: tuple[str, ...]) -> frozenset[str]:
    """What a run that only looks gets besides: trying a failing check needs a shell."""
    return _SHELL_TOOLS if _REPRO_TAG in tags else frozenset()


def _run_origin(
    tags: tuple[str, ...], standing_mode: str, looks: bool, approved: dict[str, Any] | None
) -> tuple[str, dict[str, str]]:
    """What the calls of this run declare: nobody watches it, and what covers or limits it."""
    from .parked_calls import yes_refs

    refs: dict[str, str] = {}
    if standing_mode == "bypass":
        # Only the level ``act`` gets there, with limits the owner wrote or confirmed.
        refs[OWNER_MANDATE] = "standing"
    if looks:
        refs[LOOK_ONLY] = OWN_TOOLS if _built_itself(tags) else "yes"
    if approved:
        refs.update(yes_refs(approved))
    return ("trigger" if _from_outside(tags) else "routine"), refs


async def _park_open_cards(
    runtime: Any, service: Any, agent: Any, session_id: str, approved: list[str]
) -> None:
    """Answer every approval card open in a run nobody watches, so none holds the run.

    A look, or a file in the run's own folder, is let through. Anything else goes to the
    person's approval queue (``parked_calls``). ``approved`` holds the key of the one call
    this run is there to make: it passes, once. A coding CLI first asks about each of Dodaios'
    tools under its long name: that passes too, because the gate of the tool itself judges the
    call when it runs, by the same rules as on every other seat, and uses the yes up.
    """
    from dodaios.agent_chat.approval_defer import call_key
    from dodaios.core.mcp_names import own_cli_tool
    from dodaios.standing_tasks.service import run_may

    from .parked_calls import PARKED, park

    try:
        pending = service.pending_approvals(session_id)
        if not pending:
            return
        session = service.store.get_session(session_id)
        folder = str(getattr(session, "cwd", "") or "")
        gated = getattr(session, "permission_mode", "") != "always_ask"
        for approval_id in pending:
            name, args = service._approval_call.get(approval_id) or ("", {})
            if name and call_key(name, args) in approved:
                if own_cli_tool(name) is None:
                    approved.clear()
                service.resolve_approval(session_id, approval_id, "allow")
                continue
            if name and (
                run_may(name, args, autonomy="prepare", folder=folder)
                or (gated and own_cli_tool(name) is not None)
            ):
                service.resolve_approval(session_id, approval_id, "allow")
                continue
            if name:
                await park(runtime, agent, name, args, session_id=session_id)
            service.resolve_approval(session_id, approval_id, "deny", feedback=PARKED)
    except Exception:  # broad-except: a card that stays open is answered on the next pass
        log.warning("routine: open card in %s not answered", session_id, exc_info=True)


async def _routine_title(task_store: Any, task_id: str) -> str:
    """The routine's name without its ``[agent:<name>]`` prefix, or ""."""
    if task_store is None:
        return ""
    try:
        row = await task_store.get(task_id)
    except Exception:  # broad-except: the run goes on without a name
        log.warning("routine: could not read title for %s", task_id, exc_info=True)
        return ""
    raw = str((row or {}).get("title") or "").strip()
    if raw.startswith("[agent:") and "]" in raw:
        raw = raw.split("]", 1)[1].strip()
    return raw


async def run_owned_routine(
    runtime: Any,
    task_id: str,
    tags: tuple[str, ...],
    prompt: str,
    cancel_token: Any = None,
    *,
    approved: dict[str, Any] | None = None,
) -> str | None:
    """Run one routine of an agent in a chat of its own; the answer, or ``None`` without one.

    ``approved``: the run makes one call the person said yes to (``parked_calls``), with the
    seat of the routine that asked for it.
    """
    agent = await guard_owned_routine(runtime, tags)
    if agent is None:
        return None
    service = runtime.chat_service()
    if service is None:
        raise RuntimeError("The canonical chat service is unavailable")
    from dodaios.agent_chat.effort import default_effort
    from dodaios.agent_chat.proactive_checks import precheck_skip
    from dodaios.core.proactive_markers import NOTHING

    skipped = "" if approved else await precheck_skip(runtime, service, tags)
    if skipped:
        # Nothing a model could find: no seat, no chat, no tokens.
        log.info("society: routine %s needs no model call (%s)", task_id, skipped)
        return NOTHING
    cfg = runtime.config()
    from dodaios.rituals import prepare as rituals
    from dodaios.standing_tasks import service as standing

    try:
        provider, model, effort, account_id = await _seat_for_run(runtime, agent, task_id)
        autonomous = "autonomous" in tags
        if autonomous and _billed_via_api(provider, account_id):
            raise RoutineDeferred(
                "Background work is waiting for a subscription or local model on its owner's seat"
            )
        await _hold_unattended_run_off_keys(provider, account_id, tags)
        await _gate_on_seat_health(provider, model, account_id, autonomous=autonomous)
        # A standing task's level decides its chat's mode ("" for any other routine).
        standing_mode = await standing.permission_mode(
            tags, provider=provider, account_id=account_id
        )
        # A run that may only look ("" for any other routine).
        looking_mode = await _looking_mode(tags, provider, account_id)
        permission_mode = _run_mode(
            service, agent, tags, (provider, account_id),
            standing_mode, looking_mode,
            own=own_mode(cfg, agent), event=_event_mode(tags, provider, account_id),
        )
    except Exception as exc:
        # A standing task's run log says why a run never started (held back or broken).
        await standing.run_not_started(tags, exc)
        await rituals.run_not_started(tags, exc)
        raise
    # Results nobody opens for days: pause instead of producing another one.
    from .routine_parking import maybe_park

    await maybe_park(runtime, agent, task_id)
    session = service.store.create_session(
        session_id=f"{agent.session_id}{ROUTINE_SESSION_MARKER}{task_id}:{uuid4().hex}",
        surface=SURFACE,
        provider=provider,
        model=model,
        effort=effort or default_effort(provider),
        account_id=account_id,
        cwd=_workspace(cfg, agent),
        permission_mode=permission_mode,
        title=f"{agent.name} · Routine {task_id}",
    )
    # Persist the link before starting work, including runs that fail or are cancelled.
    task_store, _ = runtime.task_services()
    if approved and task_store is not None and await task_store.get(task_id) is None:
        task_store = None  # a call from a chat turn: there is no routine to log it under
    if task_store is not None:
        await task_store.append_step(
            task_id, "log", {"event": "routine_chat", "session_id": session.session_id}
        )
    # Legacy tasks contain an identity snapshot. The live briefing owns identity now.
    _, separator, original = prompt.partition("\nRoutine:\n")
    task = original if separator else prompt
    # The run keeps its own seat and chat; the agent's one chat shows a card
    # that opens it (MASTERPLAN §2.10), and the run's answer comes back there
    # as a message of its own when it finishes (``_report_result``).
    title, order, yes = _approved_order(approved)
    if not approved:
        title = next((line.strip() for line in task.splitlines() if line.strip()), task_id)
    routine_title = await _routine_title(task_store, task_id)
    output_language = _resolve_routine_output_language(cfg, task, routine_title)
    from dodaios.agent_chat.proactive_checks import quiet_routine, run_context

    # A quiet lead routine (the "needs you" check, a check-in, a living page's
    # refresh) shows no start card: the person hears from it only when it has
    # something to say, or sees the update where it lands.
    if not quiet_routine(tags):
        try:
            await runtime.post_chat_notice(
                agent,
                {
                    "kind": "routine_run",
                    "task_id": task_id,
                    "session_id": session.session_id,
                    "agent_id": agent.agent_id,
                    "agent_name": display_name(agent),
                    "text": title[:200],
                    # The routine's own name: the run's opening line in its chat.
                    "title": routine_title[:200],
                },
            )
        except Exception:  # noqa: BLE001 — the card is a projection; the run itself goes on
            log.warning("society: routine card not posted for %s", agent.agent_id, exc_info=True)
    task = order or (
        f"Scheduled routine {task_id}. Follow your CURRENT standing instructions.\n"
        "This execution has its own background chat and must honor its permission limits.\n"
        "Use your memory and conversation archive for prior results. For information watches, "
        "check sources and dates, remember last-seen items, "
        "and report only meaningful new findings.\n\n" + task
    )
    # Adaptive lead routines see their previous result; the check sees the open loops.
    extra = "" if order else await run_context(task_store, task_id, tags)
    if extra:
        task = f"{task}\n\n{extra}"
    queue = service.subscribe(session.session_id)
    answer = ""
    read_failures = 0
    failure = ""
    try:
        # Everything this turn does runs without the owner: its tool calls are
        # judged by reversibility and honour the owner's stop holds.
        looks = bool(looking_mode) or _PREPARE_TAG in tags
        origin, refs = _run_origin(tags, standing_mode, looks, approved)
        with autonomy_origin(origin, task_id=task_id, agent_id=agent.agent_id, **refs):
            turn_id = await service.send(
                session.session_id, task, **_routine_send_kwargs(output_language)
            )
        while True:
            if cancel_token is not None and cancel_token.is_cancelled():
                raise asyncio.CancelledError
            if standing_mode:
                # Nobody watches this chat: a card is refused with the reason, never left open.
                standing.refuse_open_cards(service, session.session_id, tags)
            elif looks:
                # Gathering ahead only looks: reads pass, anything else is refused.
                rituals.answer_open_cards(service, session.session_id, may=_may_too(tags))
            else:
                with autonomy_origin(origin, task_id=task_id, agent_id=agent.agent_id):
                    await _park_open_cards(runtime, service, agent, session.session_id, yes)
            try:
                event = await asyncio.wait_for(queue.get(), timeout=0.25)
            except TimeoutError:
                # A subscriber queue is a projection; the durable terminal
                # remains authoritative after a dropped notification.
                reader = getattr(service.store, "turn_terminal", None)
                if reader is None:
                    continue
                try:
                    event = reader(session.session_id, turn_id)
                    if event is None:
                        read_failures = 0
                        continue
                    texts = [
                        str(e["payload"].get("text") or "")
                        for e in service.store.list_events(session.session_id)
                        if e["kind"] == "assistant_text"
                        and e["payload"].get("turn_id") == turn_id
                    ]
                    answer = "\n\n".join(texts) or answer
                    read_failures = 0
                except Exception:
                    log.warning("routine: durable completion read failed", exc_info=True)
                    read_failures += 1
                    if read_failures < 3:
                        continue
                    await service.cancel(session.session_id)
                    raise RuntimeError("The routine completion store is unavailable") from None
            payload = event.get("payload") or {}
            if payload.get("turn_id") not in (None, turn_id):
                continue
            if event.get("kind") == "assistant_text":
                answer = str(payload.get("text") or answer)
            if event.get("kind") == "turn_finished":
                await _record_run_summary(
                    task_store, task_id, session.session_id, turn_id, payload,
                    provider=provider, model=model, account_id=account_id,
                )
                if payload.get("status") == "cancelled":
                    raise asyncio.CancelledError
                if payload.get("status") not in {"done", "ok", "completed"}:
                    raise RuntimeError(str(payload.get("error") or "The routine failed"))
                if autonomous:
                    await _report_autonomous_result(
                        runtime, agent, tags, task_id, answer,
                        session_id=session.session_id, title=routine_title,
                    )
                else:
                    await _report_result(
                        runtime, agent, tags, task_id, answer,
                        session_id=session.session_id, title=routine_title,
                    )
                return answer
    except asyncio.CancelledError:
        failure = standing.CANCELLED
        await service.cancel(session.session_id)
        raise
    except Exception as exc:
        failure = str(exc) or type(exc).__name__
        # A started execution must not silently move to another agent/context.
        raise RuntimeError(f"The routine chat failed: {exc}") from exc
    finally:
        service.unsubscribe(session.session_id, queue)
        # A standing task keeps its own run log, pace and notes; a no-op for other routines.
        await standing.after_run(
            tags, answer=answer, session_id=session.session_id, error=failure
        )
        # A ritual keeps what was gathered back until it is started; a no-op otherwise.
        await rituals.after_run(
            tags, answer=answer, session_id=session.session_id, error=failure
        )


async def _record_run_summary(
    task_store: Any,
    task_id: str,
    session_id: str,
    turn_id: str,
    finished: dict[str, Any],
    *,
    provider: str,
    model: str,
    account_id: str,
) -> None:
    """One ``routine_summary`` step per run: seat, duration and cost of its turn.

    The run history reads it instead of opening every run's chat. Written
    once, best effort: a failed write leaves the history to the chat fallback.
    """
    if task_store is None:
        return
    cost = finished.get("cost_usd")
    try:
        await task_store.append_step(
            task_id,
            "log",
            {
                "event": "routine_summary",
                "session_id": session_id,
                "turn_id": turn_id,
                "status": str(finished.get("status") or ""),
                "duration_ms": int(finished.get("duration_ms") or 0),
                "cost_usd": float(cost) if isinstance(cost, int | float) else None,
                "provider": provider,
                "model": model,
                "billed_via_key": _billed_via_api(provider, account_id),
            },
        )
    except Exception:  # noqa: BLE001 — the summary is a projection of the run's own chat
        log.warning("routine: run summary not recorded for %s", task_id, exc_info=True)


def _posts_result(tags: tuple[str, ...]) -> bool:
    """Whether the runner posts a finished run's answer into its owner's chat.

    Not for a standing task: its own ``after_run`` posts the answer, labelled
    with the task. Not for a ritual's preparation: what it gathered is kept
    back until the person starts the ritual (``rituals.prepare.after_run``).
    Not for a routine whose update lands elsewhere: a living
    page's refresh and a kept-current node's show it on the page, and a trigger's preparation hands
    its answer back to the code that asked for it. Every other routine posts,
    a scheduled skill (``skill-cron:``) and a quiet lead routine included:
    quiet only means no start card. Comments worked into a node post too:
    their run answers the "nothing to report" sentinel when every comment is
    in, and one sentence only when a comment could not be carried out.
    """
    from dodaios.artifacts.living_refresh import TAG_PREFIX as PAGE_PREFIX
    from dodaios.nodes.refresh import TAG_PREFIX as NODE_PREFIX
    from dodaios.rituals.prepare import ritual_id_of
    from dodaios.standing_tasks.service import standing_id_of

    if standing_id_of(tags) or ritual_id_of(tags):
        return False
    elsewhere = (PAGE_PREFIX, NODE_PREFIX)
    return not any(
        str(tag) == _PREPARE_TAG or str(tag).startswith(elsewhere) for tag in tags
    )


async def _report_result(
    runtime: Any,
    agent: Any,
    tags: tuple[str, ...],
    task_id: str,
    answer: str,
    *,
    session_id: str,
    title: str,
) -> None:
    """Post a finished run's answer into its owner's chat as a message of its own.

    For the lead that is the person's one conversation (``runtime._notify_chat``).
    An empty answer or the "nothing to report" sentinel posts nothing, for any
    owner. A failed delivery is logged and never changes how the run ends.
    """
    try:
        if not _posts_result(tags):
            return
        from dodaios.agent_chat.proactive_checks import quiet_result

        payload = {
            "kind": "society_result",
            "status": "done",
            "source": "routine",
            "text": str(answer or "")[:4000],
            "agent_id": agent.agent_id,
            "agent_name": display_name(agent),
            "task_id": task_id,
            # The run's own chat, which the message opens.
            "session_id": session_id,
            # The routine's own name, as on the run's start card.
            "title": title[:200],
        }
        if quiet_result(payload):
            log.info("society: routine %s had nothing to report", task_id)
            return
        await runtime.post_chat_notice(agent, payload)
    except Exception:  # noqa: BLE001 — the task runner keeps the answer; delivery is a projection
        log.warning("routine: result not posted for %s", task_id, exc_info=True)


async def _report_autonomous_result(
    runtime: Any,
    agent: Any,
    tags: tuple[str, ...],
    task_id: str,
    answer: str,
    *,
    session_id: str = "",
    title: str = "",
) -> None:
    """Deliver the result to the originating chat without another model turn."""
    from .autonomous_routines import ORIGIN_SESSION_TAG
    from .surface import agent_id_of

    origin = next((tag[len(ORIGIN_SESSION_TAG):] for tag in tags
                   if tag.startswith(ORIGIN_SESSION_TAG)), agent.session_id)
    payload = {
        "kind": "society_result", "status": "done", "text": answer,
        "agent_id": agent.agent_id, "agent_name": display_name(agent),
        "source": "routine", "task_id": task_id,
        "session_id": session_id, "title": title[:200],
    }
    try:
        service = runtime.chat_service()
        if agent_id_of(origin) == agent.agent_id and service.store.get_session(origin):
            await service.post_notice(origin, payload)
        else:
            await runtime.post_chat_notice(agent, payload)
    except Exception:
        # The task runner persists the answer independently of this projection.
        log.warning("routine: result delivery failed for %s", task_id, exc_info=True)
