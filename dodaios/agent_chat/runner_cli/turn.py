"""Turn orchestration: run_cli_turn, resume, seat and model fallbacks."""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import app_tools, dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle, reply_language_line
from dodaios.agent_chat.runner_cli.base import (
    _CLAUDE_CODE_RUNNERS,
    _SEAT_CONVERSATIONS,
    _TURN_SEATS,
    ACCOUNT_OVERRIDE,
    CliPlan,
    _is_usage_limit,
    log,
)
from dodaios.agent_chat.runner_cli.claude import bridge_stance
from dodaios.agent_chat.runner_cli.cloud import is_cloud_target
from dodaios.agent_chat.runner_cli.drive import _SHAPES, _TURN_TIMEOUT_S, _Outcome
from dodaios.agent_chat.runner_cli.kimi import _kimi_session_after
from dodaios.agent_chat.tool_context import register_turn, unregister_turn
from dodaios.core.response_style import KEEP_GOING_ON_TOOL_FAILURE
from dodaios.safety.bypass import asks_kind, mark_asks_first

# Error text the CLIs print when the conversation we try to resume is gone
# (a fresh install, a pruned session store, a first turn that died before
# the CLI wrote anything). The turn is then re-run once without resume.
_RESUME_LOST_MARKERS: Final[tuple[str, ...]] = (
    "no conversation found",
    "session not found",
    "no session found",
    "no rollout found",
    "could not find session",
    "unknown session",
    "conversation not found",
    "thread not found",
    "no rollout found for thread",
    "session does not exist",
    "conversation does not exist",
    "thread does not exist",
)


def _resume_was_lost(error: str | None, runner: str = "", *, computer_id: str = "") -> bool:
    if runner == "devin-cloud-cli" or is_cloud_target(computer_id):
        return False  # A local recovery must never submit a second cloud task.
    if runner == "devin-cli":
        # An ACP agent says so explicitly; "model does not exist" from the
        # prompt itself must not buy a second, fresh (and paid) turn.
        from dodaios.agent_runtimes.acp import RESUME_LOST_ERROR

        return (error or "").startswith(RESUME_LOST_ERROR)
    low = (error or "").lower()
    return any(m in low for m in _RESUME_LOST_MARKERS)


# A print-mode CLI that cannot ask back treats an unanswered permission
# prompt as "the user cancelled this tool" and then *exits* — Grok
# StopCancelled / agy 1.1.26. The model never gets a second round. These
# markers are that abort, not a person hitting Stop on the chat.
_TOOL_ABORT_MARKERS: Final[tuple[str, ...]] = (
    "user cancelled the execution",
    "cancelled the execution of tool",
    "tool not found",
    "permission_cancelled",
    "permission_rejected",
    "permission denied",
    "hasn't granted permission",
    "has not granted permission",
    "requires approval",
    "declined this action",
    "the person declined",
)


def _tool_abort_is_recoverable(error: str | None, runner: str = "") -> bool:
    if runner == "devin-cloud-cli":
        return False  # sending again would spend the account's credit
    low = (error or "").lower()
    return any(m in low for m in _TOOL_ABORT_MARKERS)


def _keep_going_prompt(
    user_text: str,
    error: str | None,
    *,
    receipt_hint: str | None = None,
) -> str:
    review = f"{receipt_hint}\n\n" if receipt_hint else ""
    # Only a real error names the last call; a receipt hint alone is about an
    # earlier call that no later call settled.
    head = (
        f"The last tool call was cancelled or failed:\n{error.strip()[:500]}"
        if error and error.strip()
        else "An earlier tool call failed and no later call settled it."
    )
    # The run before this one may already have answered, often with the very
    # blocker this note is about; told nothing about that, the model wrote the
    # same answer a second time (the Gmail turn of 2026-11-13).
    task = (
        f"Original request:\n{user_text}"
        if user_text
        else "Continue the current work order in this conversation. Do not start it over."
    )
    return (
        f"{head}\n\n"
        f"{KEEP_GOING_ON_TOOL_FAILURE}\n\n"
        f"{review}"
        f"{_ALREADY_SENT}\n\n"
        f"{task}"
    )


#: The recovery run continues a turn whose messages the person has already read.
_ALREADY_SENT: Final[str] = (
    "What you wrote earlier in this turn has already reached the person. Do not repeat "
    "it. If it already says what is blocked and what they need, end now without writing "
    "anything more; otherwise write only what is new, briefly."
)


def _merge_cli_outcome(first: _Outcome, second: _Outcome) -> _Outcome:
    usage = dict(first.usage)
    for key, value in second.usage.items():
        usage[key] = usage.get(key, 0) + value
    cost: float | None = None
    if first.cost_usd is not None or second.cost_usd is not None:
        cost = (first.cost_usd or 0.0) + (second.cost_usd or 0.0)
    return _Outcome(
        second.status,
        second.error,
        usage,
        cost,
        second.vendor_session or first.vendor_session,
        second.limit,
        second.tool_error,
    )


#: The thread notice that says a turn moved to the next subscription.
SEAT_SWITCH_NOTICE_KIND: Final[str] = "seat_switched"


def _ensure_seat_watch() -> None:
    """Start the seat watch, so the seats threads run on are watched too."""
    try:
        from dodaios.agentic_ide import seat_switch

        seat_switch.ensure_watch()
    except Exception as exc:  # noqa: BLE001 - watching seats is additive
        log.debug("Seat watch not started (%s)", type(exc).__name__)


async def _continue_on_next_seat(
    handle: TurnHandle,
    outcome: _Outcome,
    runner: str,
    turn_seats: dict[str, str],
    *,
    started_work: bool,
    run_again: Callable[[str, str | None], Awaitable[_Outcome]],
    user_text: str,
    resume: str | None,
) -> _Outcome:
    """Carry a turn its seat's usage limit cut off on to the next subscription.

    Only for CLIs whose conversation can follow a seat
    (``_SEAT_CONVERSATIONS``) and only with auto switch on
    (:func:`dodaios.agentic_ide.seat_switch.fail_over` decides the seat). The
    same conversation resumes on the new seat (``_carry_thread_conversation``
    copies it there): a turn that already worked is told to continue, one
    the provider refused before it started gets the person's message again.
    Once per turn; with no other seat left the refusal stands.
    """
    pair = _SEAT_CONVERSATIONS.get(runner)
    limit_hit = bool(outcome.limit and outcome.limit.usage_limit) or (
        not outcome.tool_error and _is_usage_limit(outcome.error)
    )
    if pair is None or not limit_hit:
        return outcome
    platform = pair[0]
    spent = turn_seats.get(platform)
    if not spent:
        return outcome
    if _model_fallback_takes(handle, outcome, runner, spent):
        # One model family is spent ("your Fable limit"), not the whole
        # subscription: the thread's other models still run on this seat.
        # Taking the seat out of rotation would move every pane off it.
        return outcome
    try:
        from dodaios.agentic_ide import seat_switch
        from dodaios.society.remote import placement_for_session

        if await placement_for_session(handle.session) is not None:
            return outcome  # another computer's CLI runs on that computer's own login
        target = await seat_switch.fail_over(platform, spent, error=outcome.error or "")
        if not target or target == spent:
            return outcome
        from_label, to_label = await asyncio.to_thread(
            lambda: (seat_switch._label(spent), seat_switch._label(target))
        )
    except Exception as exc:  # noqa: BLE001 - the refusal stays the honest answer
        log.warning("agent chat %s: no seat failover (%s)", handle.turn_id, exc)
        return outcome
    log.info(
        "agent chat %s: %s seat %s hit its usage limit; continuing on %s",
        handle.turn_id,
        platform,
        spent,
        target,
    )
    await handle.emit(
        make_event(
            "notice",
            {
                "kind": SEAT_SWITCH_NOTICE_KIND,
                "text": f"{from_label} reached its usage limit; continuing on {to_label}.",
                "platform": platform,
                "from_label": from_label,
                "to_label": to_label,
            },
        )
    )
    conversation = outcome.vendor_session or resume
    prompt = seat_switch.CONTINUE_PROMPT if started_work and conversation else user_text
    again = await run_again(prompt, conversation)
    return _merge_cli_outcome(outcome, again)


#: Surfaces whose threads switch models in place when one hits its limit:
#: the coding threads of the Agentic IDE. The lead's own chat and society
#: agents keep the model the person pinned.
_MODEL_FALLBACK_SURFACES: Final[frozenset[str]] = frozenset({"agent"})


def _model_fallback_takes(handle: TurnHandle, outcome: _Outcome, runner: str, seat: str) -> bool:
    """Whether the model switch, not the subscription switch, answers this limit.

    So when the limit names one model family and the thread has a model of
    another family left to go on with on the same seat.
    """
    from dodaios.agent_chat import model_fallback as mf

    session = handle.session
    if getattr(session, "surface", "") not in _MODEL_FALLBACK_SURFACES:
        return False
    current = str(getattr(session, "model", "") or "")
    hit = mf.detect(None if outcome.tool_error else outcome.error, outcome.limit, model=current)
    if hit is None or not mf.switch_helps(hit):
        return False
    chain = mf.chain_for(runner)
    if not chain or not mf.enabled():
        return False
    return bool(mf.candidates(runner, current, hit=hit, seat=seat, chain=chain))


def _on_model(handle: TurnHandle, model: str) -> TurnHandle:
    """``handle`` for a run on ``model``; the thread itself is not changed yet."""
    session = handle.session
    try:
        moved = _rc.replace(session, model=model)
    except TypeError:  # not a session record (a test double): a copy with the field set
        moved = copy.copy(session)
        moved.model = model
    try:
        return _rc.replace(handle, session=moved)
    except TypeError:  # lightweight test double
        copied = copy.copy(handle)
        copied.session = moved
        return copied


async def _switch_thread_model(handle: TurnHandle, model: str) -> TurnHandle:
    """Put the thread on ``model``: stored, told to the composer, used from here on."""
    session = handle.session
    store = getattr(handle.control_service, "store", None)
    update = getattr(store, "update_session", None)
    if callable(update):
        try:
            await asyncio.to_thread(update, session.session_id, model=model)
        except Exception as exc:  # noqa: BLE001 - this turn still ran on the new model
            log.warning("agent chat %s: model switch not stored (%s)", handle.turn_id, exc)
    await handle.emit(make_event("session_updated", {"model": model}))
    return _on_model(handle, model)


def _fallback_spent(runner: str, seat: str, spent: list[Any], chain: tuple[str, ...]) -> list[Any]:
    """``spent`` plus the chain's models already known to be out, each named once."""
    from dodaios.agent_chat import model_fallback as mf

    out = list(spent)
    named = {s.label for s in out} | {mf.family_of(s.model) or s.model for s in out}
    for model in chain:
        until = mf.limited_until(runner, seat, model)
        label = mf.family_of(model) or mf.model_label(model)
        if until is None or label in named or model in named:
            continue
        named.add(label)
        out.append(mf.Spent(model, mf.model_label(model), until))
    return out


async def _continue_on_fallback_model(
    handle: TurnHandle,
    outcome: _Outcome,
    runner: str,
    turn_seats: dict[str, str],
    *,
    started_work: Callable[[], bool],
    run_again: Callable[[TurnHandle, str, str | None], Awaitable[_Outcome]],
    user_text: str,
    resume: str | None,
) -> tuple[_Outcome, TurnHandle]:
    """Carry a thread whose model hit its limit on to the next model of the chain.

    Detection reads the stream's own limit signal first and the CLI's own
    error text only as a fallback (:func:`model_fallback.detect`), never a
    tool's output or the stderr tail (``_Outcome.tool_error``). Only a limit
    of one model family is switched around (:func:`model_fallback.switch_helps`):
    an account-wide limit or a short rate limit leaves the model alone. The
    SAME conversation resumes on the next model down the chain, with a
    ``model_fallback`` notice: a turn that already worked is told to continue,
    one refused before it started gets the person's message again. The thread
    keeps the new model (stored, ``session_updated`` for the composer) only
    once a run on it went through; a model the CLI cannot use at all is
    skipped. Each model is tried at most once per turn and models known to be
    out are skipped; when none is left the turn stops once, on the model it
    had, with a ``model_fallback_exhausted`` notice and an error that names
    the first reset. Off with ``[agentic_ide] model_fallback = false`` (the
    limit is still noted).
    """
    from dodaios.agent_chat import model_fallback as mf

    session = handle.session
    if getattr(session, "surface", "") not in _MODEL_FALLBACK_SURFACES:
        return outcome, handle
    current = str(getattr(session, "model", "") or "")
    hit = mf.detect(None if outcome.tool_error else outcome.error, outcome.limit, model=current)
    if hit is None:
        return outcome, handle
    pair = _SEAT_CONVERSATIONS.get(runner)
    seat = turn_seats.get(pair[0], "") if pair else ""
    until = mf.note_limited(runner, seat, current, hit)
    chain = mf.chain_for(runner)
    if not chain or not mf.enabled() or not mf.switch_helps(hit):
        return outcome, handle
    #: The thread as it is: it stays on its model unless a switch goes through.
    original = handle
    spent: list[mf.Spent] = [mf.Spent(current, mf.limit_label(hit, current), until)]
    tried: set[str] = {current}
    conversation = outcome.vendor_session or resume
    log.info(
        "agent chat %s: %s model %r hit its %s limit (%s signal, until %s)",
        handle.turn_id,
        runner,
        current,
        hit.kind,
        hit.source,
        mf.iso_utc(until) or "unknown",
    )
    while not handle.cancel.is_set():
        options = mf.candidates(runner, current, hit=hit, tried=tried, seat=seat, chain=chain)
        if not options:
            break
        target = options[0]
        tried.add(target)
        await handle.emit(
            make_event(
                "notice",
                {**mf.switch_notice(hit, current, target, until), "turn_id": handle.turn_id},
            )
        )
        log.info("agent chat %s: continuing on %r", handle.turn_id, target)
        prompt = (
            mf.CONTINUE_PROMPT.format(model=mf.model_label(target))
            if started_work() and conversation
            else user_text
        )
        again = await run_again(_on_model(original, target), prompt, conversation)
        outcome = _merge_cli_outcome(outcome, again)
        conversation = again.vendor_session or conversation
        if again.status != "error":
            return outcome, await _switch_thread_model(original, target)
        said = None if again.tool_error else again.error
        if again.limit is None and mf.model_unusable(said):
            # The CLI cannot run this model at all (not on this plan, a
            # retired id): the next one down may still work.
            log.info("agent chat %s: %r is not usable here; skipping it", handle.turn_id, target)
            current = target
            continue
        following = mf.detect(said, again.limit, model=target)
        if following is None:
            return outcome, original  # another failure: its own error stands
        until = mf.note_limited(runner, seat, target, following)
        spent.append(mf.Spent(target, mf.limit_label(following, target), until))
        if not mf.switch_helps(following):
            break  # the whole account is out: no other model helps
        current, hit = target, following
    if handle.cancel.is_set():
        return outcome, original
    spent = _fallback_spent(runner, seat, spent, chain)
    log.info(
        "agent chat %s: every fallback model of %s is limited (%s); stopping",
        handle.turn_id,
        runner,
        ", ".join(s.label for s in spent),
    )
    await handle.emit(
        make_event("notice", {**mf.exhausted_notice(spent), "turn_id": handle.turn_id})
    )
    return _rc.replace(outcome, error=mf.exhausted_error(spent), tool_error=False), original


async def _wait_for_reset(handle: TurnHandle, seconds: float) -> bool:
    """Sleep up to *seconds* while returning ``False`` immediately on user cancel."""
    if seconds <= 0:
        return not handle.cancel.is_set()
    try:
        await asyncio.wait_for(handle.cancel.wait(), timeout=seconds)
        return False
    except TimeoutError:  # timeout elapsed without user cancel; ready to retry
        return not handle.cancel.is_set()


def _on_provider(
    handle: TurnHandle,
    *,
    provider: str,
    model: str,
    permission_mode: str | None = None,
    build_mode: str | None = None,
    permission_picked: str = "",
    pending_handover: str = "",
) -> TurnHandle:
    """Return a copy of *handle* whose session reflects a cross-provider switch."""
    session = handle.session
    updates: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "vendor_session": "",
        "account_id": "",
        "pending_handover": pending_handover,
    }
    if permission_mode is not None:
        updates["permission_mode"] = permission_mode
    if build_mode is not None:
        updates["build_mode"] = build_mode
    if permission_picked:
        updates["permission_picked"] = permission_picked
    try:
        moved = _rc.replace(session, **updates)
    except TypeError:  # lightweight test double
        moved = copy.copy(session)
        for key, value in updates.items():
            if hasattr(moved, key):
                setattr(moved, key, value)
    try:
        return _rc.replace(handle, session=moved)
    except TypeError:  # lightweight test double
        copied = copy.copy(handle)
        copied.session = moved
        return copied


def _takes_over(handle: TurnHandle, runner: str) -> bool:
    """Whether ``runner`` can hold the thread to the mode it may have there
    (``service.failover_access``), and this turn to what it may do where that is less
    (``service.turn_access``). Blocking."""
    from dodaios.agent_chat.permissions import ladder_key
    from dodaios.agent_chat.service import failover_access, turn_access

    ladder = ladder_key(handle.session.surface, runner)
    try:
        turn_access(handle, ladder, failover_access(handle.session, ladder)["permission_mode"])
    except ValueError as exc:
        log.info("agent chat %s: not moved on to %s (%s)", handle.turn_id, runner, exc)
        return False
    return True


async def _apply_provider_failover(
    handle: TurnHandle,
    decision: Any,
    *,
    checkpoint_ref: str = "",
) -> tuple[TurnHandle, str, str]:
    """Persist a cross-provider switch in place and emit timeline notices."""
    from dodaios.agent_chat import mid_thread_switch
    from dodaios.agent_chat import provider_failover as pf
    from dodaios.agent_chat.catalog import PROVIDER_ROWS
    from dodaios.agent_chat.service import failover_access

    session = handle.session
    session_id = str(getattr(session, "session_id", "") or "")
    store = getattr(handle.control_service, "store", None)
    carried = 0
    pending_handover = ""

    if store is not None and callable(getattr(store, "get_session", None)):
        try:
            switched = await asyncio.to_thread(
                mid_thread_switch.switch_session_runner_internal,
                store,
                session_id,
                runner=decision.to_runner,
                model=decision.to_model,
                reason=decision.reason,
                publish_event=None,
                active_turn_id="" if getattr(handle, "continuation", False) else handle.turn_id,
                access=failover_access,
            )
            carried = switched.carried_messages
            pending_handover = switched.pending_handover
            moved = _on_provider(
                handle,
                provider=switched.to_provider,
                model=switched.to_model,
                permission_mode=str(getattr(switched.session, "permission_mode", "") or ""),
                build_mode=str(getattr(switched.session, "build_mode", "") or ""),
                permission_picked=str(getattr(switched.session, "permission_picked", "") or ""),
                pending_handover=pending_handover,
            )
        except (OSError, ValueError, RuntimeError, LookupError) as exc:
            log.warning("agent chat %s: mid-thread store switch failed (%s)", handle.turn_id, exc)
            row = next((r for r in PROVIDER_ROWS if r.runner == decision.to_runner), None)
            to_provider = row.id if row is not None else decision.to_platform
            moved = _on_provider(
                handle,
                provider=to_provider,
                model=decision.to_model,
            )
    else:
        row = next((r for r in PROVIDER_ROWS if r.runner == decision.to_runner), None)
        to_provider = row.id if row is not None else decision.to_platform
        moved = _on_provider(
            handle,
            provider=to_provider,
            model=decision.to_model,
        )
    from dodaios.agent_chat.permissions import ladder_key
    from dodaios.agent_chat.service import turn_access

    ladder = ladder_key(getattr(session, "surface", "agent"), decision.to_runner)
    mode = turn_access(handle, ladder, moved.session.permission_mode)
    if mode != moved.session.permission_mode:
        moved = _rc.replace(moved, session=_rc.replace(moved.session, permission_mode=mode))

    await handle.emit(
        make_event(
            "session_updated",
            {
                "provider": moved.session.provider,
                "model": moved.session.model,
                "vendor_session": "",
            },
        )
    )
    notice = pf.failover_notice(
        decision,
        carried_messages=carried,
        checkpoint_ref=checkpoint_ref,
    )
    await handle.emit(make_event("notice", {**notice, "turn_id": handle.turn_id}))

    if decision.reason == "return_on_reset":
        pf.clear_home_runner(session_id)
    else:
        pf.record_home_runner(session_id, decision.from_runner)

    pf.record_event(
        pf.FailoverEvent(
            at=time.time(),
            session_id=session_id,
            from_platform=decision.from_platform,
            to_platform=decision.to_platform,
            from_runner=decision.from_runner,
            to_runner=decision.to_runner,
            from_model=str(getattr(session, "model", "") or ""),
            to_model=moved.session.model,
            reason=decision.reason,
            carried_messages=carried,
            checkpoint_ref=checkpoint_ref,
            resets_at=decision.resets_at,
        )
    )
    return moved, decision.to_runner, pending_handover


async def _preemptive_provider_failover(
    handle: TurnHandle,
    runner: str,
    resume: str | None,
) -> tuple[TurnHandle, str, str | None]:
    """Before starting a turn, switch provider if reserve threshold or return-home applies."""
    from dodaios.agent_chat import provider_failover as pf

    decision = await asyncio.to_thread(
        pf.check_preemptive_switch,
        handle.session,
        current_runner=runner,
        takes_over=partial(_takes_over, handle),
    )
    if decision is None or decision.action != "switch":
        return handle, runner, resume
    log.info(
        "agent chat %s: preemptive provider failover (%s) %s -> %s (%s)",
        handle.turn_id,
        decision.reason,
        decision.from_runner,
        decision.to_runner,
        decision.to_model or "default",
    )
    moved, next_runner, _pending = await _apply_provider_failover(handle, decision)
    return moved, next_runner, None


async def _provider_handover_prompt(
    moved: TurnHandle,
    decision: Any,
    next_runner: str,
    pending_handover: str,
    raw_prompt: str,
    started_work: bool,
) -> str:
    from dodaios.agent_chat import model_fallback as mf
    from dodaios.agent_chat import provider_failover as pf

    base_prompt = raw_prompt
    if started_work:
        continuation = pf.FAILOVER_CONTINUE_PROMPT.format(
            from_provider=pf.display_name_for(decision.from_platform),
            to_provider=pf.display_name_for(decision.to_platform),
            to_model=mf.model_label(decision.to_model) if decision.to_model else next_runner,
        )
        base_prompt = f"{continuation}\n\nOriginal work order:\n{raw_prompt}"
    if pending_handover:
        return f"{pending_handover}\n\n{base_prompt}" if base_prompt else pending_handover
    # A reattached turn's history includes its own initiating user event.
    from dodaios.agent_chat.mid_thread_switch import active_request_index

    index = active_request_index(moved.history, moved.turn_id)
    if index is not None:
        moved = _rc.replace(moved, history=moved.history[:index] + moved.history[index + 1:])
    return await _prepare_handover_prompt(
        moved,
        base_prompt,
        next_runner,
        resume=None,
        identity=False,
        reason="provider_failover",
    )


async def _run_failover_target(
    moved: TurnHandle,
    framed: str,
    next_runner: str,
    *,
    started_work: Callable[[], bool],
    run_on_runner: Callable[[TurnHandle, str, str, str | None], Awaitable[_Outcome]],
) -> tuple[_Outcome, TurnHandle]:
    """Run the failover target runner, trying its own model fallback chain if needed."""

    async def _invoke(target_handle: TurnHandle, prompt: str, conversation: str | None) -> _Outcome:
        acct_tok = ACCOUNT_OVERRIDE.set("")
        try:
            return await run_on_runner(target_handle, prompt, next_runner, conversation)
        finally:
            ACCOUNT_OVERRIDE.reset(acct_tok)

    again = await _invoke(moved, framed, None)
    if again.status != "error" or moved.cancel.is_set():
        return again, moved
    return await _continue_on_fallback_model(
        moved,
        again,
        next_runner,
        {},
        started_work=started_work,
        run_again=_invoke,
        user_text=framed,
        resume=again.vendor_session,
    )


async def _handle_failover_wait(
    handle: TurnHandle,
    decision: Any,
    current_runner: str,
    current_resume: str | None,
    *,
    started_work: bool,
    raw_prompt: str,
    run_on_runner: Callable[[TurnHandle, str, str, str | None], Awaitable[_Outcome]],
) -> _Outcome | None:
    """Wait briefly for an imminent quota reset and retry natively; ``None`` if cancelled."""
    from dodaios.agent_chat import provider_failover as pf

    log.info(
        "agent chat %s: %s resets in %.0fs; waiting briefly to resume natively",
        handle.turn_id,
        decision.from_runner,
        decision.wait_seconds,
    )
    await handle.emit(
        make_event("notice", {**pf.waiting_notice(decision), "turn_id": handle.turn_id})
    )
    if not await _wait_for_reset(handle, decision.wait_seconds) or handle.cancel.is_set():
        return None
    if started_work and current_resume:
        prompt = "Continue where you stopped after the usage reset. Do not repeat work."
    else:
        prompt = _frame_coding_prompt(
            raw_prompt, current_runner, handle, new_conversation=not current_resume
        )
    return await run_on_runner(handle, prompt, current_runner, current_resume)


async def _continue_on_fallback_provider(
    handle: TurnHandle,
    outcome: _Outcome,
    runner: str,
    *,
    started_work: Callable[[], bool],
    run_on_runner: Callable[[TurnHandle, str, str, str | None], Awaitable[_Outcome]],
    raw_prompt: str,
    resume: str | None,
    turn_seats: dict[str, str] | None = None,
) -> tuple[_Outcome, TurnHandle, str]:
    """Recover a turn across subscription providers via context handover when limits hit."""
    from dodaios.agent_chat import provider_failover as pf

    visited: set[str] = {runner}
    waited: set[str] = set()
    current_handle = handle
    current_runner = runner
    current_resume = outcome.vendor_session or resume
    seats_map = turn_seats or {}

    while outcome.status == "error" and not current_handle.cancel.is_set():
        pair = _SEAT_CONVERSATIONS.get(current_runner)
        current_seat = seats_map.get(pair[0], "") if pair else ""
        decision = await asyncio.to_thread(
            pf.choose_reactive_target,
            current_handle.session,
            current_runner=current_runner,
            error=None if outcome.tool_error else outcome.error,
            signal=outcome.limit,
            visited_runners=visited,
            allow_wait=current_runner not in waited,
            seat=current_seat,
            takes_over=partial(_takes_over, current_handle),
        )
        if decision is None or current_handle.cancel.is_set():
            break
        if decision.action == "wait":
            waited.add(current_runner)
            again = await _handle_failover_wait(
                current_handle,
                decision,
                current_runner,
                current_resume,
                started_work=started_work(),
                raw_prompt=raw_prompt,
                run_on_runner=run_on_runner,
            )
            if again is None:
                break
            outcome = _merge_cli_outcome(outcome, again)
            current_resume = again.vendor_session or current_resume
            # After waiting once, fall through to switch on next loop iteration if still limited.
            visited.add(current_runner)
            continue

        visited.add(decision.to_runner)
        checkpoint_ref = await asyncio.to_thread(
            pf.capture_git_checkpoint,
            getattr(current_handle.session, "cwd", ""),
            str(getattr(current_handle.session, "session_id", "") or ""),
        )
        if current_handle.cancel.is_set():
            break
        moved, next_runner, pending_handover = await _apply_provider_failover(
            current_handle, decision, checkpoint_ref=checkpoint_ref
        )
        current_handle, current_runner = moved, next_runner
        # A stopped handover must not restore the previous provider’s session.
        outcome = _rc.replace(outcome, vendor_session=None)
        if moved.cancel.is_set():
            break
        prompt_body = await _provider_handover_prompt(
            moved, decision, next_runner, pending_handover, raw_prompt, started_work()
        )
        if moved.cancel.is_set():
            break
        framed = _frame_coding_prompt(prompt_body, next_runner, moved, new_conversation=True)
        # Clear account override so the new provider uses its own active subscription seat.
        again, current_handle = await _run_failover_target(
            moved,
            framed,
            next_runner,
            started_work=started_work,
            run_on_runner=run_on_runner,
        )
        outcome = _merge_cli_outcome(outcome, again)
        current_resume = outcome.vendor_session

    if current_handle.cancel.is_set() and outcome.status == "error":
        outcome = _rc.replace(outcome, status="cancelled", error=None, limit=None, tool_error=False)
    return outcome, current_handle, current_runner


async def _failover_before_turn(
    handle: TurnHandle, runner: str, resume: str | None
) -> tuple[TurnHandle, str, str | None]:
    """Clear a finished stop mark and apply a preemptive cross-provider switch."""
    from dodaios.agent_chat import provider_failover as pf

    if not handle.continuation:
        pf.clear_user_stopped(handle.session.session_id)
    from dodaios.agent_chat.catalog import OLLAMA_IDS
    from dodaios.core.coding_plan import planned_session

    pinned = (
        getattr(handle.session, "provider", "") in OLLAMA_IDS
        or planned_session.get() == handle.session.session_id
    )
    if pinned or handle.cancel.is_set():
        return handle, runner, resume
    return await _preemptive_provider_failover(handle, runner, resume)


async def _failover_after_error(
    handle: TurnHandle,
    outcome: _Outcome,
    runner: str,
    **recover: Any,
) -> tuple[_Outcome, TurnHandle, str]:
    """Continue an errored turn on another provider when failover allows."""
    if outcome.status != "error" or handle.cancel.is_set():
        return outcome, handle, runner
    return await _continue_on_fallback_provider(handle, outcome, runner, **recover)


def _note_user_stop(handle: TurnHandle) -> None:
    """Remember that the person stopped this turn so failover never revives it."""
    from dodaios.agent_chat import provider_failover as pf

    if handle.cancel.is_set():
        pf.mark_user_stopped(handle.session.session_id)


def _is_assistant_output(event: dict[str, Any]) -> bool:
    return event.get("kind") in {"text_delta", "assistant_message", "assistant_text"}


def _started_work(recovery: Any, output_seen: list[bool]) -> bool:
    return bool(recovery.had_tool_calls or output_seen[0])


def _identity_with_file_for_runner(ident: Any, runner: str, turn_id: str) -> Any:
    """Give Claude-family targets the same full identity through a prompt file.

    The path stays on this turn's identity object so the runner's normal end
    cleanup — including the keep-file-on-hosted-restart path — owns its life.
    """
    if ident is None or runner not in _CLAUDE_CODE_RUNNERS or ident.path is not None:
        return ident
    try:
        ident.path = dodaios_harness.write_identity_file(ident.text, turn_id=turn_id)
    except OSError:
        log.warning("agent chat %s: failover identity file unavailable", turn_id, exc_info=True)
    return ident


async def _run_cli_once_with_runner_identity(
    handle: TurnHandle,
    prompt: str,
    runner: str,
    conversation: str | None,
    *,
    ident: Any,
    bridge: Any,
) -> _Outcome:
    """Run a failover target without dropping private identity layers it can carry."""
    return await _rc._run_cli_once(
        handle,
        prompt,
        runner,
        conversation,
        identity=_identity_with_file_for_runner(ident, runner, handle.turn_id),
        bridge=bridge,
    )


async def _surface_identity(session: Any) -> str | None:
    """A surface whose identity is per session (an agent-society member's
    briefing) hands that text over; ``None`` keeps Jarvis' own layers."""
    from dodaios.agent_chat.surface_kits import kit_for

    kit = kit_for(getattr(session, "surface", "") or "")
    if kit.session_system_extra is None:
        return None
    try:
        from dodaios.agent_chat.runner_brain import brain_manager

        brain = brain_manager()
        cfg = getattr(brain, "_config", None)
        text = await kit.session_system_extra(cfg, brain, session)
    except Exception:  # noqa: BLE001 — the CLI then runs with Jarvis' layers, never fails
        log.warning("agent chat: surface identity unavailable this turn", exc_info=True)
        return None
    return text or None


async def _turn_resume(handle: TurnHandle, runner: str, identity: bool) -> str | None:
    """Resolve the conversation this CLI can actually resume before building its prompt."""
    resume = None if runner == "dsh-cli" else handle.session.vendor_session or None
    if resume and getattr(handle.session, "forked_from", ""):
        from dodaios.agent_chat.thread_sessions import split_fork

        # A legacy pending fork references a mutable parent, never resume it.
        resume, _ = split_fork(resume)
    if resume and runner == "custom-cli":
        from dodaios.agent_chat.runner_cli.custom import can_resume_custom

        if not await asyncio.to_thread(can_resume_custom, handle.session.provider):
            return None
    if (
        resume
        and identity
        and handle.session.surface == "society"
        and dodaios_harness.society_rollover_due(handle.history)
    ):
        # One endless chat, bounded CLI conversations: start fresh from the
        # briefing, memory and recent transcript, and mark where it began.
        resume = None
        await handle.emit(
            make_event(
                "notice",
                {
                    "kind": dodaios_harness.ROLLOVER_NOTICE_KIND,
                    "text": "Started a fresh working context from memory and recent messages.",
                },
            )
        )
    return resume


def _apply_standing(
    runner: str, user_text: str, handle: TurnHandle, *, new_conversation: bool
) -> str:
    """Attach work-order rules on non-Claude CLIs, never ahead of a leading slash command."""
    if runner in _CLAUDE_CODE_RUNNERS or user_text.lstrip().startswith("/"):
        return user_text
    from dodaios.briefs import standing

    return standing.for_first_message(user_text, handle, new_conversation=new_conversation)


def _frame_coding_prompt(
    user_text: str, runner: str, handle: TurnHandle, *, new_conversation: bool
) -> str:
    """Apply coding-thread prompt guides and standing rules around ``user_text``."""
    from dodaios.agent_chat.surface_kits import kit_for
    from dodaios.agent_chat.turn_prompts import ASK_PROTOCOL, NEXT_PROTOCOL, PROGRESS_GUIDE

    framed = user_text
    if (
        new_conversation
        and runner not in _CLAUDE_CODE_RUNNERS
        and kit_for(handle.session.surface).turn_prompts
        and not framed.lstrip().startswith("/")
    ):
        # No mid-turn channel to ask on: the agent asks at the end of its turn
        # and the chat shows the block as a question card (turn_prompts). The
        # thread also draws pictures, which a terminal CLI cannot know.
        from dodaios.agent_chat.draft_cards import DRAFT_PROTOCOL, bypass_rule
        from dodaios.agent_chat.thread_visuals import VISUALS_GUIDE

        framed = (
            PROGRESS_GUIDE
            + ASK_PROTOCOL
            + NEXT_PROTOCOL
            + "\n\n"
            + VISUALS_GUIDE
            + "\n\n"
            + DRAFT_PROTOCOL
            + "\n\n"
            + (f"{rule}\n\n" if (rule := bypass_rule(handle.session)) else "")
            + framed
        )
    return _apply_standing(runner, framed, handle, new_conversation=new_conversation)


async def _prepare_handover_prompt(
    handle: TurnHandle,
    raw_prompt: str,
    runner: str,
    *,
    resume: str | None,
    identity: bool,
    reason: str = "",
) -> str:
    """Choose the branch transcript or the ordinary fresh-session handover."""
    from dodaios.agent_chat import context_handover, thread_sessions

    session = handle.session
    if thread_sessions.has_fork_history(session):
        if resume or identity or raw_prompt.lstrip().startswith("/"):
            return raw_prompt
        return await asyncio.to_thread(thread_sessions.fork_prompt, handle.history, raw_prompt)
    if not context_handover.should_hand_over_cli(
        session,
        handle.history,
        resume=resume,
        identity=identity,
        continuation=bool(getattr(handle, "continuation", False)),
        user_text=raw_prompt,
    ):
        return raw_prompt
    packet = await asyncio.to_thread(
        context_handover.build_handover,
        handle.history,
        to_provider=session.provider,
        to_model=session.model,
        runner=runner,
        active_prompt=raw_prompt,
        cwd=session.cwd,
        session_id=session.session_id,
        reason=reason,
        local=not bool(getattr(session, "computer_id", "")),
    )
    if packet is None:
        return raw_prompt
    show_notice = (
        packet.from_provider != packet.to_provider
        or packet.reason == "resume_lost"
        or runner != "dsh-cli"
    )
    if show_notice:
        await handle.emit(packet.notice_event(turn_id=handle.turn_id))
    log.info(
        "agent chat %s: context handover (%s) %s -> %s (%d/%d turns, ~%d tokens)",
        handle.turn_id,
        packet.reason,
        packet.from_label or "previous",
        packet.to_label,
        packet.turns_included,
        packet.turns_total,
        packet.estimated_tokens,
    )
    return packet.apply(raw_prompt)


def _recall_query(user_text: str, recall_text: str | None) -> str:
    """Return the clean user message for vault recall in ``build_identity``."""
    return user_text if recall_text is None else recall_text


async def _recover_aborted_tools(
    handle: TurnHandle,
    outcome: Any,
    runner: str,
    user_text: str,
    resume: str | None,
    *,
    ident: Any,
    bridge: Any,
    recovery: Any,
    identity: bool,
    started_work: bool = False,
) -> Any:
    """Print-mode Grok/agy abort the process after a cancelled tool instead of
    thinking again: resume the same vendor session once with the error in front."""
    from dodaios.agent_chat.task_recovery import blocks_automatic_recovery

    receipt_hint = recovery.hint() if identity else None
    if (
        (
            (outcome.status == "error" and _tool_abort_is_recoverable(outcome.error, runner))
            or (outcome.status in {"done", "error"} and receipt_hint is not None)
        )
        and not recovery.declined
        and not recovery.blocked
        and not blocks_automatic_recovery(outcome.error)
        and not handle.tools_disabled
        and not handle.cancel.is_set()
    ):
        # Print-mode Grok/agy abort the process after a cancelled tool
        # instead of thinking again. Resume the same vendor session once
        # with the error in front so the model can work around it.
        log.info(
            "agent chat %s: recovering from cancelled/failed tool (%s)",
            handle.turn_id,
            (outcome.error or "")[:180],
        )
        conversation = outcome.vendor_session or resume
        if conversation and not identity and started_work:
            # The resumed coding session already has the order and standing rules.
            user_text = ""
        recovered = await _rc._run_cli_once(
            handle,
            _keep_going_prompt(user_text, outcome.error, receipt_hint=receipt_hint),
            runner,
            conversation,
            identity=ident,
            bridge=bridge,
        )
        outcome = _merge_cli_outcome(outcome, recovered)

    return outcome


async def _run_outcome_with_recovery(
    handle: TurnHandle,
    user_text: str,
    runner: str,
    resume: str | None,
    *,
    ident: Any,
    bridge: Any,
    recovery: Any,
    output_seen: list[bool],
    raw_prompt: str,
    identity: bool,
    prompt_override: str | None,
    identity_user_text: str,
    turn_seats: dict[str, str],
    session: Any,
) -> tuple[Any, TurnHandle, str, Any]:
    """One CLI run plus the recovery cascade: lost resume, runtime warm-up,
    network drop, aborted tools, seat and model failover. The identity may be
    rebuilt along the way (a fresh conversation gets a fresh file), so the
    caller cleans up the one that comes back."""
    from dodaios.core.coding_plan import planned_session

    pinned = planned_session.get() == session.session_id
    outcome = await _rc._run_cli_once(
        handle, user_text, runner, resume, identity=ident, bridge=bridge
    )
    # agy answers a lost conversation id with a NEW conversation and exit 0
    # (only a stderr warning) — the id that came back is the truth.
    if (
        outcome.status == "error"
        and resume
        and not _started_work(recovery, output_seen)
        and _resume_was_lost(outcome.error, runner, computer_id=getattr(session, "computer_id", ""))
        and not handle.cancel.is_set()
    ):
        log.info("agent chat %s: resume lost (%s) — starting fresh", handle.turn_id, outcome.error)
        if ident is not None:
            # Fresh conversation: the transcript belongs in front now.
            dodaios_harness.remove_identity_file(ident.path)
            ident = await dodaios_harness.build_identity(
                session_id=session.session_id,
                turn_id=handle.turn_id,
                user_text=identity_user_text,
                history=handle.history,
                resume=None,
                with_file=(runner in _CLAUDE_CODE_RUNNERS),
                prompt_override=prompt_override,
            )
        retry_body = await _prepare_handover_prompt(
            handle, raw_prompt, runner, resume=None, identity=identity, reason="resume_lost"
        )
        user_text = _frame_coding_prompt(retry_body, runner, handle, new_conversation=True)
        outcome = await _rc._run_cli_once(
            handle, user_text, runner, None, identity=ident, bridge=bridge
        )
        resume = None
    from dodaios.agent_chat.network_resume import continue_after_network_drop

    outcome = await continue_after_network_drop(
        handle,
        outcome,
        runner,
        started_work=lambda: _started_work(recovery, output_seen),
        run_again=lambda prompt, conversation: _rc._run_cli_once(
            handle, prompt, runner, conversation, identity=ident, bridge=bridge
        ),
        user_text=user_text,
        resume=resume,
    )
    outcome = await _recover_aborted_tools(
        handle,
        outcome,
        runner,
        user_text,
        resume,
        ident=ident,
        bridge=bridge,
        recovery=recovery,
        identity=identity,
        started_work=_started_work(recovery, output_seen),
    )
    if not pinned and outcome.status == "error" and not handle.cancel.is_set():
        outcome = await _continue_on_next_seat(
            handle,
            outcome,
            runner,
            turn_seats,
            started_work=_started_work(recovery, output_seen),
            run_again=lambda prompt, conversation: _rc._run_cli_once(
                handle, prompt, runner, conversation, identity=ident, bridge=bridge
            ),
            user_text=user_text,
            resume=resume,
        )
    if not pinned and outcome.status == "error" and not handle.cancel.is_set():
        outcome, handle = await _continue_on_fallback_model(
            handle,
            outcome,
            runner,
            turn_seats,
            started_work=lambda: _started_work(recovery, output_seen),
            run_again=lambda moved, prompt, conversation: _rc._run_cli_once(
                moved, prompt, runner, conversation, identity=ident, bridge=bridge
            ),
            user_text=user_text,
            resume=resume,
        )
    if not pinned:
        outcome, handle, runner = await _failover_after_error(
            handle,
            outcome,
            runner,
            started_work=lambda: _started_work(recovery, output_seen),
            run_on_runner=lambda moved, prompt, target_runner, conversation: (
                _run_cli_once_with_runner_identity(
                    moved,
                    prompt,
                    target_runner,
                    conversation,
                    ident=ident,
                    bridge=bridge,
                )
            ),
            raw_prompt=raw_prompt,
            resume=resume,
            turn_seats=turn_seats,
        )
    return outcome, handle, runner, ident


async def run_cli_turn(
    handle: TurnHandle,
    user_text: str,
    runner: str,
    *,
    identity: bool = False,
    bridge: Any | None = None,
    always_allowed: set[str] | None = None,
    recall_text: str | None = None,
) -> str | None:
    """Run one CLI turn. Returns the vendor session id to persist (or None).

    A local resume the CLI no longer knows is retried once as a fresh conversation
    (the person keeps typing; only the CLI-side memory is gone, the timeline
    here is intact).

    ``identity`` (the Jarvis surface): the CLI runs AS Jarvis — Jarvis' real
    prompt layers and the chat's transcript go in front of it. The approval
    ``bridge`` is armed with the chat's stance, so a Jarvis tool the CLI
    reaches over MCP asks the person on the chat's card or, in Bypass, nobody
    (and a tool the CLI already asked about on its own channel is not asked
    about twice).
    """
    t0 = time.perf_counter()
    session = handle.session
    resume = await _turn_resume(handle, runner, identity)
    from dodaios.agent_chat.task_recovery import ToolRecovery

    recovery = ToolRecovery()
    output_seen = [False]
    original_emit = handle.emit
    original_ask = handle.request_approval
    # Capture the clean user query before lead framing, language notes, or
    # coding-thread prompts are wrapped around ``user_text``.
    identity_user_text = _recall_query(user_text, recall_text)
    # A lead turn is kept with what the CLI was handed and its first move,
    # for the replay benchmark (``dodaios.rsi.lead_turns``).
    lead_record = _rc._lead_record(handle, user_text) if identity else None

    async def observe(event: dict[str, Any]) -> None:
        output_seen[0] |= _is_assistant_output(event)
        recovery.observe(event)
        if lead_record is not None:
            lead_record.observe(event)
        await original_emit(event)

    async def ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        answer = await original_ask(call_id, name, args, summary)
        if answer in {"deny", "cancel"}:
            recovery.declined = True
        return answer

    if session.surface == "society" and not handle.continuation:
        from dodaios.society.reply_preference import resolve_agent_reply_language

        handle.output_language = await resolve_agent_reply_language(
            session.session_id, user_text, getattr(handle, "output_language", "")
        )
    handle = _rc.replace(handle, emit=observe, request_approval=ask)
    from dodaios.agent_chat.draft_cards import bypass_rule

    if identity and session.surface == "jarvis":
        # The assistant's own chat: the reply's shape and where a question goes
        # are said beside the message, not only in the system prompt. One
        # function builds it, so a replay can rebuild it (``lead_model_input``).
        user_text = dodaios_harness.lead_message(
            user_text,
            continuation=handle.continuation,
            output_language=getattr(handle, "output_language", ""),
            bypass=bypass_rule(session),
        )
    elif getattr(handle, "output_language", "") and not user_text.startswith("/goal"):
        user_text += reply_language_line(session.surface, handle.output_language)
    ident: dodaios_harness.Identity | None = None
    ref = approval_ref(session.session_id)
    # A society agent's seat: its own briefing is the identity (not Jarvis'
    # layers), and its pinned subscription account is the seat's login.
    prompt_override = await _rc._surface_identity(session) if identity else None
    if prompt_override and getattr(handle, "output_language", ""):
        # Only a seat with a briefing of its own takes the line there. The lead
        # has none: an override made of this line alone would stand in for its
        # whole identity (no prompt layers, no catch-up). Its message carries
        # the line already.
        prompt_override += reply_language_line(session.surface, handle.output_language)
    account_token = ACCOUNT_OVERRIDE.set(getattr(session, "account_id", "") or "")
    turn_seats: dict[str, str] = {}
    seats_token = _TURN_SEATS.set(turn_seats)
    _ensure_seat_watch()
    if identity:
        provider_name = str(getattr(session, "provider", "") or "")
        account_name = str(getattr(session, "account_id", "") or "")
        store = getattr(getattr(handle, "control_service", None), "store", None)
        synced_seq = (
            int(store.get_provider_synced_seq(session.session_id, provider_name, account_name) or 0)
            if store is not None and provider_name and hasattr(store, "get_provider_synced_seq")
            else 0
        )
        ident = await dodaios_harness.build_identity(
            session_id=session.session_id,
            turn_id=handle.turn_id,
            user_text=identity_user_text,
            history=handle.history,
            resume=resume,
            with_file=(runner in _CLAUDE_CODE_RUNNERS),
            prompt_override=prompt_override,
            provider=provider_name,
            account_id=account_name,
            synced_seq=synced_seq,
        )
        if bridge is not None:
            from dodaios.agent_chat.approval_bridge import ChatGrant
            from dodaios.society.surface import requires_explicit_approval

            bridge.arm(
                ref,
                ChatGrant(
                    session_id=session.session_id,
                    turn_id=handle.turn_id,
                    stance=handle.stance or bridge_stance(runner, session),
                    always_allowed=always_allowed if always_allowed is not None else set(),
                    ask=handle.request_approval,
                    force_ask=(
                        lambda name, args: requires_explicit_approval(
                            session.session_id, name, args
                        )
                    )
                    if session.surface == "society"
                    else lambda _name, _args: False,
                ),
            )
    raw_prompt = user_text
    from dodaios.agent_chat import thread_moves

    handle, runner, resume = await _failover_before_turn(handle, runner, resume)
    session = handle.session

    # When the thread moved between machines since its last turn, its CLI's
    # conversation comes along, or the handover below starts a new one.
    resume = await thread_moves.carry_for_turn(handle, runner, resume)
    prompt_body = await _prepare_handover_prompt(
        handle, raw_prompt, runner, resume=resume, identity=identity
    )
    user_text = _frame_coding_prompt(prompt_body, runner, handle, new_conversation=resume is None)
    tool_context = register_turn(session.session_id) if identity else None
    record_token = _rc._LEAD_RECORD.set(lead_record)
    from dodaios.agent_chat.turn_host_client import TurnHandedOver

    keep_identity_file = False
    try:
        outcome, handle, runner, ident = await _run_outcome_with_recovery(
            handle,
            user_text,
            runner,
            resume,
            ident=ident,
            bridge=bridge,
            recovery=recovery,
            output_seen=output_seen,
            raw_prompt=raw_prompt,
            identity=identity,
            prompt_override=prompt_override,
            identity_user_text=identity_user_text,
            turn_seats=turn_seats,
            session=session,
        )
    except asyncio.CancelledError:
        if not handle.cancel.is_set() and _rc._survives_restart(handle, ident):
            # App shutdown while the CLI stays alive in the turn host: keep the
            # system-prompt file until the reattached turn finishes.
            keep_identity_file = True
        raise
    except TurnHandedOver:
        keep_identity_file = True
        raise
    finally:
        _note_user_stop(handle)
        _rc._LEAD_RECORD.reset(record_token)
        _TURN_SEATS.reset(seats_token)
        unregister_turn(session.session_id, tool_context)
        ACCOUNT_OVERRIDE.reset(account_token)
        if bridge is not None:
            bridge.disarm(ref)
        if ident is not None and not keep_identity_file:
            dodaios_harness.remove_identity_file(ident.path)
    await handle.emit(
        make_event(
            "turn_finished",
            {
                "turn_id": handle.turn_id,
                "status": outcome.status,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "usage": outcome.usage,
                "error": outcome.error,
                "cost_usd": outcome.cost_usd,
            },
        )
    )
    if lead_record is not None:
        # A turn that answered in text only is known now; a tool call was written at once.
        lead_record.finish()
    return outcome.vendor_session



def _lead_record(handle: TurnHandle, user_text: str) -> Any:
    """The recorder of a lead turn (the ``jarvis`` surface, no slash command), else ``None``."""
    session = handle.session
    if getattr(session, "surface", "") != "jarvis" or user_text.lstrip().startswith("/"):
        return None
    try:
        from dodaios.rsi.lead_turns import TurnRecorder

        return TurnRecorder(
            session.session_id,
            handle.turn_id,
            continuation=bool(handle.continuation),
            images=len(tuple(getattr(handle, "images", ()) or ())),
        )
    except Exception:  # noqa: BLE001 - without a recorder the turn runs exactly as before
        log.debug("agent chat %s: lead turn not recorded", handle.turn_id, exc_info=True)
        return None


def _hosted_turn_seats(
    meta: dict[str, Any], runner: str, session: Any, codex_home: str
) -> dict[str, str]:
    """Seats a hosted turn ran on: from its metadata, else inferred from its home/session."""
    raw = meta.get("seats")
    if isinstance(raw, dict):
        seats = {str(k): str(v) for k, v in raw.items() if k and v}
        if seats:
            return seats
    pair = _SEAT_CONVERSATIONS.get(runner)
    if pair is None:
        return {}
    platform = pair[0]
    try:
        import os

        from dodaios import agent_accounts

        if platform not in agent_accounts.platforms():
            return {}
        if platform == "codex" and codex_home:
            target = os.path.normcase(str(Path(codex_home).expanduser()))
            for account in agent_accounts.list_accounts("codex"):
                if os.path.normcase(str(account.config_dir)) == target:
                    return {platform: account.id}
        pinned = agent_accounts.resolve(str(getattr(session, "account_id", "") or "") or None)
        if pinned is not None and pinned.platform == platform:
            return {platform: pinned.id}
        return {platform: agent_accounts.active_account(platform).id}
    except (OSError, ValueError, ImportError) as exc:
        log.debug("agent chat: hosted seat recovery unavailable for %s (%s)", platform, exc)
        return {}


def _hosted_user_text(handle: TurnHandle) -> str:
    """The user message that started this hosted turn, if present in history."""
    for event in reversed(getattr(handle, "history", ()) or ()):
        if event.get("kind") != "user_message":
            continue
        payload = event.get("payload") or {}
        if payload.get("steered"):
            continue
        text = str(payload.get("text") or "").strip()
        if text:
            return text
    return ""


async def _hosted_failover(
    handle: TurnHandle,
    outcome: _Outcome,
    runner: str,
    turn_seats: dict[str, str],
    *,
    started_work: Callable[[], bool],
    resume: str | None,
    is_identity: bool = False,
    bridge: Any | None = None,
) -> tuple[_Outcome, TurnHandle]:
    """Run seat failover and model fallback for a failed hosted turn."""
    if outcome.status != "error" or handle.cancel.is_set():
        return outcome, handle
    user_text = _hosted_user_text(handle)
    from dodaios.agent_chat.network_resume import continue_after_network_drop

    outcome = await continue_after_network_drop(
        handle,
        outcome,
        runner,
        started_work=started_work,
        run_again=lambda prompt, conversation: _rc._run_cli_once(
            handle, prompt, runner, conversation, identity=None, bridge=None
        ),
        user_text=user_text,
        resume=resume,
    )
    if outcome.status != "error" or handle.cancel.is_set():
        return outcome, handle
    outcome = await _continue_on_next_seat(
        handle,
        outcome,
        runner,
        turn_seats,
        started_work=started_work(),
        run_again=lambda prompt, conversation: _rc._run_cli_once(
            handle, prompt, runner, conversation, identity=None, bridge=None
        ),
        user_text=user_text,
        resume=resume,
    )
    if outcome.status != "error" or handle.cancel.is_set():
        return outcome, handle
    outcome, handle = await _continue_on_fallback_model(
        handle,
        outcome,
        runner,
        turn_seats,
        started_work=started_work,
        run_again=lambda moved, prompt, conversation: _rc._run_cli_once(
            moved, prompt, runner, conversation, identity=None, bridge=None
        ),
        user_text=user_text,
        resume=resume,
    )
    if outcome.status == "error" and not is_identity and not handle.cancel.is_set():
        outcome, handle, _next_runner = await _continue_on_fallback_provider(
            handle,
            outcome,
            runner,
            started_work=started_work,
            run_on_runner=lambda moved, prompt, target_runner, conversation: _rc._run_cli_once(
                moved, prompt, target_runner, conversation, identity=None, bridge=bridge
            ),
            raw_prompt=user_text,
            resume=resume,
            turn_seats=turn_seats,
        )
    return outcome, handle


def hosted_spawn_args(plan: CliPlan) -> tuple[str | None, str]:
    """Return ``(initial_stdin, close_stdin_on)`` for spawning ``plan`` in the turn host."""
    if plan.acp is not None:
        return plan.acp.opening_frame(), "acp_prompt"
    stdin = (plan.control_init or "") + plan.stdin_text if plan.stdin_text is not None else None
    close_on = "result" if plan.keep_stdin and plan.shape == "claude" else ""
    return stdin, close_on


def _temp_cleanup_path(plan: CliPlan) -> str:
    """Path of a per-turn temp config file owned by ``plan.after_turn``, if any."""
    import functools

    cb = plan.after_turn
    if isinstance(cb, functools.partial) and cb.func in (
        dodaios_harness.remove_identity_file,
        dodaios_harness._restore_cursor_mcp_file,
    ):
        if cb.args and isinstance(cb.args[0], Path):
            return str(cb.args[0])
    return ""


def hosted_turn_meta(
    handle: TurnHandle,
    runner: str,
    plan: CliPlan,
    cwd: Path,
    started_at: float,
    *,
    identity: dodaios_harness.Identity | None = None,
) -> dict[str, Any]:
    """What a hosted turn needs to be carried on after an app restart."""
    from dodaios.core.protocols import current_chat_turn
    from dodaios.tasks.context import client_timezone

    meta: dict[str, Any] = {
        "session_id": handle.session.session_id,
        "turn_id": handle.turn_id,
        "surface": str(getattr(handle.session, "surface", "") or ""),
        "runner": runner,
        "provider": str(getattr(handle.session, "provider", "") or ""),
        "model": str(getattr(handle.session, "model", "") or ""),
        "shape": plan.shape,
        "keep_stdin": plan.keep_stdin,
        "control": plan.control_init is not None,
        "vendor_session": plan.vendor_session,
        "discover": plan.discover is not None,
        "codex_home": plan.env.get("CODEX_HOME", ""),
        "claude_config_dir": plan.env.get("CLAUDE_CONFIG_DIR", ""),
        "seats": dict(_TURN_SEATS.get() or {}),
        "cwd": str(cwd),
        "started_at": started_at,
        "identity": identity is not None,
    }
    if identity is None and app_tools.session_for(None):
        meta["app_actions"] = True
    if identity is not None and identity.path is not None:
        meta["identity_path"] = str(identity.path)
    temp_mcp = _temp_cleanup_path(plan)
    if temp_mcp:
        meta["temp_mcp_path"] = temp_mcp
    output_lang = str(getattr(handle, "output_language", "") or "")
    if output_lang:
        meta["output_language"] = output_lang
    stance = str(getattr(handle, "stance", "") or "")
    if stance:
        meta["stance"] = stance
    tz = client_timezone.get()
    if tz:
        meta["timezone"] = tz
    origin = current_chat_turn.get()
    if origin is not None and origin.session_id == handle.session.session_id:
        meta["turn_origin"] = {
            "user_text": origin.user_text,
            "direct_user": origin.direct_user,
            "trace_id": origin.trace_id,
            "span_id": origin.span_id,
            "parent_span_id": origin.parent_span_id,
            "origin": origin.origin,
            "typed": origin.typed,
        }
    if plan.acp is not None:
        meta["acp"] = plan.acp.to_hosted_meta()
    return meta


def _hosted_plan_from_meta(turn_id: str, meta: dict[str, Any]) -> CliPlan:
    shape = str(meta.get("shape") or "text")
    codex_home = str(meta.get("codex_home") or "")
    claude_config_dir = str(meta.get("claude_config_dir") or "")
    resume = str(meta.get("vendor_session") or "") or None
    acp_meta = meta.get("acp")
    acp = None
    if isinstance(acp_meta, dict):
        from dodaios.agent_runtimes.acp import AcpTurn

        acp = AcpTurn.from_hosted_meta(turn_id, acp_meta)
    env: dict[str, str] = {}
    if codex_home:
        env["CODEX_HOME"] = codex_home
    if claude_config_dir:
        env["CLAUDE_CONFIG_DIR"] = claude_config_dir
    native_title = None
    record_title = None
    from dodaios.agent_chat.catalog import OLLAMA_IDS

    if (
        acp is None
        and shape == "codex"
        and not meta.get("identity")
        and meta.get("provider") not in OLLAMA_IDS
    ):
        from dodaios.agent_chat.runner_cli.codex import _codex_title_hooks

        native_title, record_title = _codex_title_hooks(env, str(meta.get("model") or ""), None)
    return CliPlan(
        argv=[],
        env=env,
        stdin_text=None,
        shape="acp" if acp is not None else (shape if shape in _SHAPES else "text"),
        vendor_session=resume,
        keep_stdin=bool(meta.get("keep_stdin")),
        # Only its presence matters from here on: control requests are answered.
        control_init="" if meta.get("control") else None,
        discover=_kimi_session_after if meta.get("discover") else None,
        acp=acp,
        native_title=native_title,
        record_title=record_title,
    )


def _hosted_is_identity(meta: dict[str, Any], session: Any) -> bool:
    if "identity" in meta:
        return bool(meta.get("identity"))
    if getattr(session, "surface", "") != "jarvis":
        return False
    from dodaios.agent_chat.surface_kits import kit_for

    jarvis_kit = kit_for("jarvis")
    return bool(jarvis_kit.brain_runner and jarvis_kit.cli_seats)


def _hosted_started_work(handle: TurnHandle) -> bool:
    return any(
        ev.get("kind") in {"tool_call", "text_delta", "assistant_message", "assistant_text"}
        and str((ev.get("payload") or {}).get("turn_id") or "") == handle.turn_id
        for ev in (getattr(handle, "history", ()) or ())
    )


def _arm_approval_bridge(
    bridge: Any | None,
    ref: str,
    runner: str,
    handle: TurnHandle,
    always_allowed: set[str] | None,
) -> None:
    if bridge is None:
        return
    from dodaios.agent_chat.approval_bridge import ChatGrant
    from dodaios.society.surface import requires_explicit_approval

    session = handle.session
    bridge.arm(
        ref,
        ChatGrant(
            session_id=session.session_id,
            turn_id=handle.turn_id,
            stance=handle.stance or bridge_stance(runner, session),
            always_allowed=always_allowed if always_allowed is not None else set(),
            ask=handle.request_approval,
            cwd=Path(session.cwd) if getattr(session, "cwd", "") else None,
            force_ask=(
                lambda name, args: requires_explicit_approval(session.session_id, name, args)
            )
            if getattr(session, "surface", "") == "society"
            else lambda _name, _args: False,
        ),
    )


def _enter_hosted_identity_context(
    handle: TurnHandle,
    meta: dict[str, Any],
    runner: str,
    *,
    is_identity: bool,
    bridge: Any | None,
    always_allowed: set[str] | None,
) -> tuple[Any, Any, Any, str]:
    """Restore ChatTurn, timezone, tool_context, and approval bridge before the first await."""
    session = handle.session
    ref = approval_ref(session.session_id)
    if not is_identity:
        _arm_approval_bridge(bridge, ref, runner, handle, always_allowed)
        return None, None, None, ref
    from dodaios.core.protocols import ChatTurn, current_chat_turn
    from dodaios.tasks.context import client_timezone

    raw_origin_val = meta.get("turn_origin")
    raw_origin: dict[str, Any] = raw_origin_val if isinstance(raw_origin_val, dict) else {}
    origin = ChatTurn(
        session.session_id,
        handle.turn_id,
        str(raw_origin.get("user_text") or _hosted_user_text(handle)),
        bool(raw_origin.get("direct_user", True)),
        str(raw_origin.get("trace_id") or handle.trace_id),
        span_id=str(raw_origin.get("span_id") or handle.turn_id),
        parent_span_id=str(raw_origin.get("parent_span_id") or ""),
        origin=str(raw_origin.get("origin") or "chat"),
        # A turn that does not say who wrote its text quotes nobody.
        typed=bool(raw_origin.get("typed", False)),
    )
    asks = asks_kind()
    origin_token = current_chat_turn.set(origin)
    if asks:  # the turn's own mark (``service.turn_asks``), now under the restored turn
        mark_asks_first(asks, by_mode=asks == "mode")
    tz_token = client_timezone.set(str(meta["timezone"])) if meta.get("timezone") else None
    tool_context = register_turn(session.session_id)
    _arm_approval_bridge(bridge, ref, runner, handle, always_allowed)
    return origin_token, tz_token, tool_context, ref


def _exit_hosted_identity_context(
    session_id: str,
    proc: Any,
    meta: dict[str, Any],
    *,
    is_identity: bool,
    bridge: Any | None,
    ref: str,
    origin_token: Any,
    tz_token: Any,
    tool_context: Any,
) -> None:
    from dodaios.core.protocols import current_chat_turn
    from dodaios.tasks.context import client_timezone

    unregister_turn(session_id, tool_context)
    if tz_token is not None:
        client_timezone.reset(tz_token)
    if origin_token is not None:
        current_chat_turn.reset(origin_token)
    if bridge is not None:
        bridge.disarm(ref)
    if not getattr(proc, "detached", False) and not getattr(proc, "handed_over", False):
        for key in ("identity_path", "temp_mcp_path"):
            path_str = str(meta.get(key) or "")
            if path_str:
                dodaios_harness.remove_turn_config(Path(path_str))


def _hydrate_hosted_handle(handle: TurnHandle, meta: dict[str, Any]) -> TurnHandle:
    if meta.get("output_language") and not getattr(handle, "output_language", ""):
        handle = _rc.replace(handle, output_language=str(meta["output_language"]))
    if meta.get("stance") and not getattr(handle, "stance", ""):
        handle = _rc.replace(handle, stance=str(meta["stance"]))
    return handle



async def resume_hosted_cli_turn(
    handle: TurnHandle,
    proc: Any,
    *,
    bridge: Any | None = None,
    always_allowed: set[str] | None = None,
) -> str | None:
    """Carry on a thread or lead turn whose CLI kept running in the turn host.

    The app restarted while the turn ran; the CLI did not. ``proc`` is the
    reattached :class:`~dodaios.agent_chat.turn_host_client.HostedCli` (or a
    spooled one that ended meanwhile). Its ``meta`` holds what the plan said
    at spawn; the lines the old app already handled rebuild the translator,
    every later one is emitted, and the turn ends with its real outcome.
    For lead-assistant turns (``identity``), this also restores ``tool_context``
    and arms ``ChatApprovalBridge`` before reading so MCP callbacks from the
    detached CLI route cleanly in the new app process.
    Returns the vendor session id to persist, like :func:`run_cli_turn`.
    """
    meta = dict(getattr(proc, "meta", {}) or {})
    runner = str(meta.get("runner") or "")
    started_at = float(meta.get("started_at") or time.time())
    codex_home = str(meta.get("codex_home") or "")
    resume = str(meta.get("vendor_session") or "") or None
    plan = _hosted_plan_from_meta(handle.turn_id, meta)
    session = handle.session
    is_identity = _hosted_is_identity(meta, session)
    handle = _hydrate_hosted_handle(handle, meta)
    log.info(
        "agent chat %s: carrying on a %s turn the turn host kept running (%.0f s old)",
        handle.turn_id,
        runner,
        max(0.0, time.time() - started_at),
    )
    started_work = _hosted_started_work(handle)
    original_emit = handle.emit

    async def observe(event: dict[str, Any]) -> None:
        nonlocal started_work
        if event.get("kind") in {"tool_call", "text_delta", "assistant_message", "assistant_text"}:
            started_work = True
        await original_emit(event)

    handle = _rc.replace(handle, emit=observe)
    # Restore trusted turn context and approval bridge BEFORE the first await
    # so an in-flight MCP callback from the detached CLI sees them immediately.
    # A coding thread that had the app actions keeps them, and needs both as well.
    had_them = bridge is not None and meta.get("app_actions")
    thread = app_tools.thread_of(handle) if had_them else ""
    bound = is_identity or bool(thread)
    origin_token, tz_token, tool_context, ref = _enter_hosted_identity_context(
        handle, meta, runner, is_identity=bound, bridge=bridge, always_allowed=always_allowed
    )
    thread_token = app_tools.bind(thread)
    turn_seats = await asyncio.to_thread(
        _hosted_turn_seats, meta, runner, handle.session, codex_home
    )
    account_token = ACCOUNT_OVERRIDE.set(getattr(handle.session, "account_id", "") or "")
    seats_token = _TURN_SEATS.set(turn_seats)
    try:
        outcome = await _rc._drive_cli(
            handle,
            proc,
            plan,
            runner,
            cwd=Path(str(meta.get("cwd") or handle.session.cwd or Path.home())),
            started_at=started_at,
            placement=None,
            tree=None,
            bridge=bridge,
            timeout_s=_TURN_TIMEOUT_S,
            title_prompt=_hosted_user_text(handle),
            is_identity=is_identity,
        )
        outcome, handle = await _hosted_failover(
            handle,
            outcome,
            runner,
            turn_seats,
            started_work=lambda: started_work,
            resume=resume,
            is_identity=is_identity,
            bridge=bridge,
        )
    finally:
        app_tools.unbind(thread_token)
        _TURN_SEATS.reset(seats_token)
        ACCOUNT_OVERRIDE.reset(account_token)
        _exit_hosted_identity_context(
            session.session_id,
            proc,
            meta,
            is_identity=bound,
            bridge=bridge,
            ref=ref,
            origin_token=origin_token,
            tz_token=tz_token,
            tool_context=tool_context,
        )
    await handle.emit(
        make_event(
            "turn_finished",
            {
                "turn_id": handle.turn_id,
                "status": outcome.status,
                "duration_ms": int((time.time() - started_at) * 1000),
                "usage": outcome.usage,
                "error": outcome.error,
                "cost_usd": outcome.cost_usd,
            },
        )
    )
    return outcome.vendor_session


async def run_review_turn(handle: TurnHandle, prompt: str, runner: str) -> None:
    """Run an isolated review on the chosen provider, without fallback or tools."""
    from dataclasses import replace

    from dodaios.agent_chat.plain_chat import READ_ONLY_MODE
    from dodaios.core.coding_plan import planned_session

    session = replace(handle.session, permission_mode=READ_ONLY_MODE.get(runner, "plan"))
    review = replace(handle, session=session, tools_disabled=True)
    pin = planned_session.set(session.session_id)
    try:
        await _rc.run_cli_turn(review, prompt, runner)
    finally:
        planned_session.reset(pin)

from dodaios.agent_chat.runner_cli._app_actions_bind import app_actions_bound  # noqa: E402,F401
