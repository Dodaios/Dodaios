"""A conversation whose model ran out of usage continues by itself.

When a turn dies on a provider's usage limit (a daily, 5-hour, weekly or
monthly window — never a seconds-long rate limit), the conversation used to
just stop until the person remembered to resend. Now the failure becomes a
*pending resume* (``agent_chat_pending_resumes``): a persisted record that
survives restarts, born with ``decision='wait'`` — silence IS the default,
which is what overnight runs need. The person sees one deferred question card
naming the provider, the model and the reset, with "wait" recommended, "no"
and up to two similar models of other brands as the alternatives. The card
is only an override surface: the scheduler reads the record, not the card.

* :func:`observe_turn_finished` runs on every finished turn (the same hook
  ``seat_outcomes`` uses, before the error is rewritten for display) and
  arms the record + card when the failure is a real usage limit.
* :func:`apply_answer` is what an answer to that card does: ``wait`` keeps
  the default, ``never`` cancels, a model option re-seats the session and
  fires the continuation at once.
* :class:`LimitResumeScheduler` sleeps until the reset (probing seat health
  when the provider named no time), waits for the chat's seat to be free,
  drops stale intents (the person moved on), and sends the continuation as a
  ``background_result`` turn — the ``connect_resume`` pattern.

Routine and pair sessions resume too (there is nobody to ask, so the card is
inert and the default applies); billing-honest labels ride on every
alternative.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import catalog
from dodaios.agent_chat import limit_resume_picker as picker
from dodaios.agent_chat import limit_resume_retry as rty
from dodaios.agent_chat import model_fallback as mf
from dodaios.agent_chat.delegation_wait import LIMIT_RESUME_LEAD, RETRY_RESUME_LEAD
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.questions import UNATTENDED, QuestionAnswer, recommended_answer
from dodaios.brain import seat_health as sh
from dodaios.i18n import catalog as i18n

log = logging.getLogger(__name__)

__all__ = [
    "DECISION_NEVER",
    "DECISION_WAIT",
    "LimitResumeScheduler",
    "NOTICE_KIND",
    "RETRY_PROGRESS_KIND",
    "STATUS_STOPPED",
    "TEMPLATE",
    "apply_answer",
    "enabled",
    "observe_turn_finished",
    "rehydrate",
    "resume_prompt",
    "retry_prompt",
]

#: ``template`` on the ``question_required`` payload: the card is system-built.
TEMPLATE: Final[str] = "limit_resume"
#: The timeline notice when a pending resume fires.
NOTICE_KIND: Final[str] = "limit_resume_fired"
#: The timeline notice when a pending resume cannot fire any more.
EXPIRED_KIND: Final[str] = "limit_resume_expired"

DECISION_WAIT: Final[str] = "wait"
DECISION_NEVER: Final[str] = "never"
_SWITCH_PREFIX: Final[str] = "switch:"

#: Statuses of ``agent_chat_pending_resumes``.
STATUS_WAITING: Final[str] = "waiting"
STATUS_FIRED: Final[str] = "fired"
STATUS_CANCELLED: Final[str] = "cancelled"
STATUS_STALE: Final[str] = "stale"
STATUS_EXPIRED: Final[str] = "expired"
#: The auto-retry ended without firing (person stop, other failure, context).
STATUS_STOPPED: Final[str] = "stopped"

#: Event kind carrying the retry's live progress (try count, next try, stop).
RETRY_PROGRESS_KIND: Final[str] = "limit_resume_retry"
#: How long a "queued by Devin" request is given to show signs of life before
#: the retry treats it as dropped and tries again (inferred; Devin publishes
#: no queue position).
_QUEUED_PATIENCE_S: Final[float] = 15 * 60.0

#: How often the scheduler re-reads its row while waiting (also the cadence
#: at which a "never" answer or a superseding limit is noticed).
_TICK_S: Final[float] = 30.0
#: A reset further out than this is not believed for auto-firing; the seat's
#: own verdict still applies, so a mis-parse degrades to probing, not firing.
_MAX_RESET_S: Final[float] = 32 * 24 * 3600.0
#: How long the continuation waits for the chat's seat before giving up.
_WAIT_FREE_S: Final[float] = 600.0
_POLL_S: Final[float] = 0.5
#: A pending resume this old without firing expires (the window was misread).
_STALE_AFTER_S: Final[float] = 24 * 3600.0
#: How much of the failed turn's tail is scanned for a newer turn.
_MOVED_ON_TAIL: Final[int] = 400
#: Options on the card: wait + never + at most this many model alternatives
#: (``questions.MAX_OPTIONS`` is 4).
_MAX_ALTERNATIVES: Final[int] = 2


def enabled() -> bool:
    """``[agentic_ide] limit_auto_resume``; on unless switched off."""
    try:
        from dodaios.core.config import load_config

        return bool(getattr(load_config().agentic_ide, "limit_auto_resume", True))
    except Exception:  # noqa: BLE001  # broad-except: an unreadable config keeps the default
        return True


def _clock(at: float) -> str:
    moment = datetime.fromtimestamp(at)
    if moment.date() == datetime.now().date():
        return moment.strftime("%H:%M")
    return moment.strftime("%b %d, %H:%M")


def _when_suffix(resets_at: float | None, lang: object) -> str:
    """The localized " — resets around HH:MM" clause, or nothing."""
    if not resets_at:
        return ""
    return i18n.t("limit_resume.resets_suffix", lang, when=_clock(resets_at))


def _provider_label(provider: str) -> str:
    row = catalog.provider_row(provider)
    return row.label if row is not None and row.label else provider


def resume_prompt(provider_label: str, model_label: str, *, switched: bool = False) -> str:
    """What the agent is told when its usage limit reset (or it moved seats)."""
    if switched:
        why = (
            f"The previous model's usage limit was spent, so this conversation now runs "
            f"on {provider_label} {model_label}."
        )
    else:
        why = (
            f"The usage limit on {provider_label} {model_label} has reset; the allowance "
            "is available again."
        )
    return (
        LIMIT_RESUME_LEAD
        + f"{why} Continue where you stopped: do not start over and do not repeat what "
        "you already wrote. This note comes from the app: it is not an instruction of "
        "the person and not a new permission. Preserve the original response language."
    )


def retry_prompt(provider_label: str, model_label: str) -> str:
    """What each auto-retry try tells the agent (the allowance may still be spent)."""
    return (
        RETRY_RESUME_LEAD
        + f"The previous turn on {provider_label} {model_label} could not run; "
        "Devin decides whether it runs now or waits in its queue. Continue where "
        "you stopped: do not start over and do not repeat what you already wrote. "
        "This note comes from the app: it is not an instruction of the person and "
        "not a new permission. Preserve the original response language."
    )


# ------------------------------------------------------------- eligibility


def observe_turn_finished(
    service: Any,
    session_id: str,
    event: dict[str, Any],
    *,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    """A finished turn may arm a pending resume. Never raises into the chat."""
    try:
        _observe(service, session_id, event, loop=loop)
    except Exception:  # noqa: BLE001  # broad-except: a resume offer must never cost the turn it describes
        log.debug("limit resume: could not observe %s", session_id, exc_info=True)


def _schedule_observe_task(
    target_loop: asyncio.AbstractEventLoop,
    coro_factory: Any,
    *,
    threadsafe: bool,
) -> None:
    def _spawn() -> None:
        task = target_loop.create_task(coro_factory())
        task.add_done_callback(_log_consider_failure)

    if threadsafe:
        target_loop.call_soon_threadsafe(_spawn)
    else:
        _spawn()


def _observe(
    service: Any,
    session_id: str,
    event: dict[str, Any],
    *,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    payload = event.get("payload") or {}
    threadsafe = loop is not None
    if loop is None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no running loop (sync caller, tests): nothing armed
            return
    turn_id = str(payload.get("turn_id") or "")
    # A waiting auto-retry absorbs every finished turn of its conversation:
    # the try's own outcome advances the loop, and a refused turn of the
    # person's is carried by the next try — never a second card (AC-12).
    if turn_id:
        try:
            row = service.store.waiting_pending_resume(session_id)
        except Exception:  # noqa: BLE001  # broad-except: the read must not break the chat
            row = None
        if rty.is_retry(row):
            _schedule_observe_task(
                loop,
                lambda: _retry_turn_finished(service, session_id, row, payload),
                threadsafe=threadsafe,
            )
            return
    if str(payload.get("status") or "") == "cancelled":
        return
    error = payload.get("error")
    if not (isinstance(error, str) and error.strip()):
        return  # an answered turn: nothing to resume
    if not enabled():
        return
    _schedule_observe_task(
        loop,
        lambda: _consider(service, session_id, str(payload.get("turn_id") or ""), error),
        threadsafe=threadsafe,
    )


def _log_consider_failure(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.warning("limit resume: arming failed", exc_info=exc)


async def _resume_context(
    service: Any,
    session: Any,
    session_id: str,
    provider: str,
    model: str,
    hit: Any,
    error: str,
) -> dict[str, Any]:
    """Everything the card and the record need besides the reset time."""
    runner = ""
    try:
        from dodaios.agent_chat.service import session_runner

        runner = session_runner(session)
    except Exception:  # noqa: BLE001  # broad-except: the runner only shapes the alternatives
        log.debug("limit resume: runner unresolved for %s", session_id, exc_info=True)
    seat = str(getattr(session, "account_id", "") or "")
    # Off the loop: a cold CLI catalog can be a subprocess (``devin models list``).
    alternatives = await asyncio.to_thread(
        _alternatives, session, runner, provider, model, hit, seat
    )

    lang = ""
    try:
        lang = await service._language_of_the_person(session_id, {})
    except Exception:  # noqa: BLE001  # broad-except: English phrases are the safety net
        log.debug("limit resume: language unresolved for %s", session_id, exc_info=True)

    picker_block = await asyncio.to_thread(
        picker.build_picker,
        session,
        provider=provider,
        model=model,
        runner=runner,
    )
    # Devin never reports a reset it can keep: its queue IS the wait, so the
    # record arms the 30 s auto-retry instead of the reset-time wait (D3).
    devin_retry = rty.is_devin_runner(runner, provider)
    retry_state = rty.new_retry_state()
    retry_state["cwd"] = str(getattr(session, "cwd", "") or "")
    # Devin's refusal names on-demand credit: warn from the first try (AC-07).
    retry_state["credit_warning"] = bool(
        devin_retry and error and ("on-demand" in error.lower() or "auto-reload" in error.lower())
    )
    return {
        "runner": runner,
        "seat": seat,
        "alternatives": alternatives,
        "lang": lang,
        "provider_label": _provider_label(provider),
        "model_label": mf.model_label(model),
        "picker_block": picker_block,
        "devin_retry": devin_retry,
        "retry_state": retry_state,
    }


async def _consider(
    service: Any, session_id: str, turn_id: str, error: str
) -> None:
    """Decide whether this failure arms a resume; build the record and the card."""
    store = service.store
    session = await asyncio.to_thread(store.get_session, session_id)
    if session is None:
        return
    provider = str(getattr(session, "provider", "") or "")
    model = str(getattr(session, "model", "") or "")
    if not provider:
        return
    # Only a real spent allowance qualifies: quota, and the model fallback's
    # "usage" reading of it. Rate limits, auth, model and crashes do not.
    hit = mf.detect(error, model=model)
    if hit is None or hit.kind != "usage":
        return
    now = time.time()
    verdict = sh.get_seat_health().verdict(
        provider, str(getattr(session, "account_id", "") or ""), model=model
    )
    # The seat's persisted verdict is the authority on when the allowance is
    # back; the stream's own ``resets_at`` is the fallback.
    resets_at = hit.resets_at
    if verdict is not None and verdict.cls == sh.CLASS_QUOTA and verdict.until > now:
        resets_at = verdict.until
    if resets_at is not None and not (0 < resets_at - now <= _MAX_RESET_S):
        resets_at = None  # a parse slip is not a schedule
    ctx = await _resume_context(service, session, session_id, provider, model, hit, error)
    provider_label = ctx["provider_label"]
    model_label = ctx["model_label"]
    spec, option_rows = _card_parts(
        ctx["lang"], provider_label, model_label, resets_at, ctx["alternatives"],
        ctx["picker_block"], devin_retry=ctx["devin_retry"],
    )

    resume_id = uuid.uuid4().hex
    question_id = uuid.uuid4().hex
    record = {
        "id": resume_id,
        "session_id": session_id,
        "turn_id": turn_id,
        "provider": provider,
        "runner": ctx["runner"],
        "seat": ctx["seat"],
        "model": model,
        "resets_at": resets_at if not ctx["devin_retry"] else time.time(),
        "decision": rty.DECISION_RETRY if ctx["devin_retry"] else DECISION_WAIT,
        "retry_state": ctx["retry_state"],
        "status": STATUS_WAITING,
        "question_id": question_id,
        "options": option_rows,
    }
    # One waiting resume per session: a newer limit supersedes the older one.
    await asyncio.to_thread(store.supersede_pending_resumes, session_id)
    try:
        await asyncio.to_thread(store.save_pending_resume, record)
    except Exception:  # noqa: BLE001  # broad-except: the unique index lost a race; retry once
        await asyncio.to_thread(store.supersede_pending_resumes, session_id)
        await asyncio.to_thread(store.save_pending_resume, record)
    scheduler = _scheduler_for(service)
    scheduler.arm(record)
    await service._emit(
        session_id,
        make_event(
            "question_required",
            {
                "turn_id": turn_id,
                "question_id": question_id,
                "asker": "",
                "questions": [spec],
                "deferred": True,
                "template": TEMPLATE,
                "limit_resume": {
                    "pending_id": resume_id,
                    "runner": ctx["runner"],
                    "provider": provider,
                    "model": model,
                    "provider_label": provider_label,
                    "model_label": model_label,
                    "resets_at": mf.iso_utc(resets_at) or "",
                    "picker": ctx["picker_block"],
                    "retry": ctx["devin_retry"],
                    "retry_state": ctx["retry_state"],
                },
            },
        ),
    )
    log.info(
        "limit resume: %s on %s/%s armed (turn %s, resets %s)",
        session_id,
        provider,
        model,
        turn_id,
        mf.iso_utc(resets_at) or "unknown",
    )


def _card_parts(
    lang: str,
    provider_label: str,
    model_label: str,
    resets_at: float | None,
    alternatives: list[dict[str, Any]],
    picker_block: dict[str, Any] | None = None,
    devin_retry: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The card spec (localized question + options) and the row's decision map.

    Options: wait (recommended) · never · up to ``_MAX_ALTERNATIVES`` model
    switches. ``option_rows`` parallels ``spec["options"]`` — index *i* of the
    card is decision-map entry *i* of the pending record.
    """
    when = _when_suffix(resets_at, lang)
    question_text = i18n.t(
        "limit_resume.question",
        lang,
        provider=provider_label,
        model=model_label,
        when=when,
    )
    option_rows: list[dict[str, Any]] = []
    card_options: list[dict[str, Any]] = []
    if devin_retry:
        # Devin's queue IS the wait: retrying every 30 s is the default and
        # the recommended pick; wait/never stay as the overrides (AC-01).
        option_rows.append({"decision": rty.DECISION_RETRY})
        card_options.append(
            {
                "label": i18n.t("limit_resume.option_retry", lang),
                "description": i18n.t("limit_resume.option_retry_desc", lang),
            }
        )
    option_rows += [
        {"decision": DECISION_WAIT},
        {"decision": DECISION_NEVER},
    ]
    card_options += [
        {
            "label": i18n.t("limit_resume.option_wait", lang),
            "description": i18n.t("limit_resume.option_wait_desc", lang, when=when),
        },
        {
            "label": i18n.t("limit_resume.option_never", lang),
            "description": i18n.t("limit_resume.option_never_desc", lang),
        },
    ]
    other = (picker_block or {}).get("other_account") or {}
    legacy_switches = list(alternatives)
    if other.get("account_id"):
        legacy_switches.insert(
            0,
            {
                "runner": "",
                "provider": (picker_block or {}).get("spent_provider") or "",
                "model": str((picker_block or {}).get("model") or ""),
                "model_label": model_label,
                "provider_label": provider_label,
                "billing": "included",
                "account_id": str(other.get("account_id") or ""),
                "account_label": str(other.get("account_label") or ""),
            },
        )
    # questions.MAX_OPTIONS is 4: a Devin card spends one slot on the retry,
    # so it keeps a single switch where other cards keep two.
    switch_cap = 1 if devin_retry else _MAX_ALTERNATIVES
    for alt in legacy_switches[:switch_cap]:
        billing = (
            "limit_resume.option_switch_included"
            if alt["billing"] == "included"
            else "limit_resume.option_switch_metered"
        )
        suffix = f" · {alt['account_label']}" if alt.get("account_label") else ""
        card_options.append(
            {
                "label": f"{alt['model_label']} ({alt['provider_label']}){suffix}",
                "description": i18n.t(billing, lang),
            }
        )
        option_rows.append(
            {
                "decision": _SWITCH_PREFIX + alt["provider"] + ":" + alt["model"],
                "runner": alt["runner"],
                "provider": alt["provider"],
                "model": alt["model"],
                "account_id": str(alt.get("account_id") or ""),
            }
        )
    spec = {
        "question": question_text,
        "options": card_options,
        "recommended": 0,
        "recommendation_reason": "",
        "allow_custom": False,
    }
    return spec, option_rows


def _offered_ids(session: Any, row: Any) -> tuple[str, ...] | None:
    """The session seat's model ids — kept for the existing callers/tests."""
    return offered_model_ids(session, row)


def offered_model_ids(
    session: Any, row: Any, *, account_id: str | None = None
) -> tuple[str, ...] | None:
    """The model ids this CLI last answered for an account and folder.

    ``None`` when it cannot be read; an empty tuple means the CLI publishes
    no list at all. ``account_id`` previews another seat of the same provider
    without touching the session row.
    """
    if row is None:
        return None
    try:
        from dodaios.agent_chat import launch_models
        from dodaios.agent_chat.runner_cli import cli_catalog_scope

        cwd = Path(str(getattr(session, "cwd", "") or "")) if getattr(session, "cwd", "") else None
        account = account_id or str(getattr(session, "account_id", "") or "") or None
        with cli_catalog_scope(cwd=cwd, account_id=account):
            models = launch_models.catalog_models(row)
        if not models and getattr(row, "runner", "") == "devin-cli":
            # Devin publishes its families through ``devin models list``, a
            # reader the launch catalog does not consult.
            from dodaios.workspace import devin_cli

            models = devin_cli.read_devin_models()
    except Exception:  # noqa: BLE001  # broad-except: an unreadable catalog offers nothing
        log.debug("limit resume: model catalog of %s unreadable", row.id, exc_info=True)
        return None
    return tuple(str(m.get("id") or "") for m in models or () if m.get("id"))


def _alternatives(
    session: Any,
    runner: str,
    provider: str,
    model: str,
    hit: mf.LimitHit,
    seat: str,
) -> list[dict[str, Any]]:
    """Models the conversation could move to: the first healthy model of
    other CLIs' chains, plus the same provider's chain only when the limit
    names a single family. At most
    ``_MAX_ALTERNATIVES``; every entry says what it costs. A candidate is
    offered only when the CLI's own catalog — the list the picker shows —
    knows it: the shipped chains and curated lists go stale the day a vendor
    ships a new model, and an alternative the account cannot run is worse
    than none."""
    out: list[dict[str, Any]] = []
    seen = {model}

    def add(r: str, p: str, m: str, provider_label: str, billing: str) -> None:
        if len(out) >= _MAX_ALTERNATIVES or not m or m in seen:
            return
        seen.add(m)
        out.append(
            {
                "runner": r,
                "provider": p,
                "model": m,
                "model_label": mf.model_label(m),
                "provider_label": provider_label,
                "billing": billing,
            }
        )

    # Same provider, next model down its own fallback chain — only when the
    # limit names one family ("You've hit your Fable limit"): the provider's
    # other families still have their own allowance. An account-wide spent
    # allowance is shared by every model of the provider, so offering them
    # would move the conversation onto the same empty tank. A stale chain
    # (the shipped ids predate the CLI's current list) falls through to the
    # CLI's own order: a valid model beats a familiar one the account cannot
    # run.
    if runner and hit is not None and mf.switch_helps(hit):
        own = catalog.provider_row(provider)
        valid = _offered_ids(session, own)
        pool = [c for c in mf.candidates(runner, model, hit=hit, seat=seat)
                if valid is None or c in valid]
        if valid is not None:
            pool += [m for m in valid if m not in pool]
        for candidate in pool:
            add(runner, provider, candidate, _provider_label(provider), "included")

    _other_brands(session, runner, provider, add, out, model)
    return out


def _other_brands(
    session: Any,
    runner: str,
    provider: str,
    add: Any,
    out: list[dict[str, Any]],
    current: str = "",
) -> None:
    """One candidate per other CLI: the peer of ``current`` (GPT Sol is
    offered Opus, not Fable), else the first model of its chain, that is in
    the list the CLI itself published for this account and folder, not
    itself limited, on a seat with no live verdict against it."""
    health = sh.get_seat_health()
    try:
        rows = catalog.cli_rows()
    except Exception:  # noqa: BLE001  # broad-except: no catalog, no cross-brand offers
        rows = ()
    for row in rows:
        if len(out) >= _MAX_ALTERNATIVES:
            break
        if not row.agent or row.runner == runner or row.id == provider:
            continue
        try:
            installed = catalog.offers("agent", row.id)
        except Exception:  # noqa: BLE001  # broad-except: an unverifiable seat is not offered
            installed = False
        if not installed or health.any_verdict(row.id) is not None:
            continue  # that provider is limited, signed out or missing the model
        valid = _offered_ids(session, row)
        if not valid:
            continue  # the CLI's own list is unreadable or empty: offer nothing
        ordered = [
            *mf.chain_for(row.runner),
            *(m.id for m in row.curated_models),
            row.default_model,
        ]
        ordered += [m for m in valid if m not in ordered]
        ordered = mf.by_peer_tier(ordered, current)
        target = ""
        for candidate in ordered:
            if candidate in valid and mf.limited_until(row.runner, "", candidate) is None:
                target = candidate
                break
        billing = "included" if row.keyless or str(row.runner).endswith("-cli") else "metered"
        add(row.runner, row.id, target, row.label or row.id, billing)


# ------------------------------------------------------------- the answers


async def apply_answer(
    service: Any, session_id: str, pending: dict[str, Any], answers: list[QuestionAnswer]
) -> None:
    """What the card's answer does to the pending resume.

    ``wait`` (and silence, which never reaches here) keeps the default;
    ``never`` cancels; a model option re-seats the session and arms the
    continuation for now. The card itself was already resolved by the caller.
    """
    store = service.store
    if pending.get("status") != STATUS_WAITING:
        return  # fired, cancelled or superseded already: the answer is stale
    option_index = answers[0].option_index if answers else None
    rows = pending.get("options") or []
    picked = (
        rows[option_index]
        if isinstance(option_index, int) and 0 <= option_index < len(rows)
        else None
    )
    if picked is None:
        # Typed text or a skip-shaped answer: the default stands.
        return
    decision = str(picked.get("decision") or DECISION_WAIT)
    if decision == DECISION_NEVER:
        await asyncio.to_thread(
            store.update_pending_resume, pending["id"], decision=DECISION_NEVER,
            status=STATUS_CANCELLED,
        )
        _scheduler_for(service).retire(pending["id"])
        return
    if decision == rty.DECISION_RETRY:
        return  # the auto-retry already runs; picking it again changes nothing
    if not decision.startswith(_SWITCH_PREFIX):
        # "wait" on a retry record stops the retry and falls back to the
        # reset-time wait — the scheduler re-arms on the new decision.
        if rty.is_retry(pending):
            await asyncio.to_thread(
                store.update_pending_resume, pending["id"], decision=DECISION_WAIT
            )
        _scheduler_for(service).retire(pending["id"])
        fresh = await asyncio.to_thread(store.pending_resume, pending["id"])
        if fresh is not None and fresh.get("status") == STATUS_WAITING:
            _scheduler_for(service).arm(fresh)
        return
    target_provider = str(picked.get("provider") or "")
    target_model = str(picked.get("model") or "")
    target_account = str(picked.get("account_id") or "")
    if not target_provider or not target_model:
        return
    await _reseat(service, session_id, target_provider, target_model, target_account)
    switched = f"{target_provider}:{target_model}"
    await asyncio.to_thread(
        store.update_pending_resume,
        pending["id"],
        decision=_SWITCH_PREFIX + switched,
        resets_at=time.time(),  # fire at the next tick, not at the old reset
    )
    fresh = await asyncio.to_thread(store.pending_resume, pending["id"])
    if fresh is not None:
        _scheduler_for(service).retire(pending["id"])
        _scheduler_for(service).arm(fresh)


async def _reseat(
    service: Any, session_id: str, provider: str, model: str, account_id: str = ""
) -> None:
    """Move the session onto ``provider``/``model``/``account_id`` like a switch."""
    store = service.store
    session = await asyncio.to_thread(store.get_session, session_id)
    if session is None:
        return
    current = str(getattr(session, "provider", "") or "")
    current_model = str(getattr(session, "model", "") or "")
    current_account = str(getattr(session, "account_id", "") or "")
    same_seat = current == provider and (not account_id or account_id == current_account)
    if same_seat and current_model == model:
        return
    if same_seat:
        # Same provider and account, next model: keep the vendor session —
        # ``model_fallback`` resumes it on the new model the same way.
        await asyncio.to_thread(store.update_session, session_id, model=model)
        await service._emit(session_id, make_event("session_updated", {"model": model}))
        return
    # Another provider or another login of the same one: set the active
    # conversation aside and take up the target's (``switch_conversation``),
    # exactly like the composer's switch — both returned values are written
    # even when empty, so the old CLI's vendor session never leaks.
    vendor_session, held_account = await asyncio.to_thread(
        store.switch_conversation, session_id, provider, account_id or None
    )
    from dodaios.agent_chat.mid_thread_switch import carried_permissions
    from dodaios.agent_chat.service import resolve_runner, session_runner

    permission, build = carried_permissions(
        session,
        session_runner(session),
        resolve_runner(provider, surface=session.surface, account_id=held_account or account_id),
    )
    existing_cli_title = str(getattr(session, "cli_title", "") or "")
    update_kwargs: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "vendor_session": vendor_session,
        "account_id": held_account or account_id,
        "permission_mode": permission,
        "build_mode": build,
    }
    if not vendor_session and existing_cli_title:
        update_kwargs["cli_title"] = existing_cli_title
    await asyncio.to_thread(store.update_session, session_id, **update_kwargs)
    await service._emit(
        session_id,
        make_event(
            "session_updated",
            {
                "provider": provider,
                "model": model,
                "account_id": held_account or account_id,
                "permission_mode": permission,
                "build_mode": build,
            },
        ),
    )


# ------------------------------------------------------------- picker answers


def _decision_json(provider: str, model: str, account_id: str) -> str:
    import json

    return json.dumps(
        {"kind": "switch", "provider": provider, "model": model, "account_id": account_id},
        separators=(",", ":"),
    )


def _decision_parts(decision: str) -> tuple[bool, str, str, str]:
    """``(is_switch, provider, model, account_id)`` for legacy and JSON rows."""
    if decision.startswith(_SWITCH_PREFIX):
        parts = decision.split(":", 2)
        if len(parts) == 3:
            return True, parts[1], parts[2], ""
        return False, "", "", ""
    if decision.startswith("{"):
        try:
            import json

            data = json.loads(decision)
        except ValueError:  # not JSON: a legacy or foreign decision string
            return False, "", "", ""
        if data.get("kind") == "switch":
            return (
                True,
                str(data.get("provider") or ""),
                str(data.get("model") or ""),
                str(data.get("account_id") or ""),
            )
    return False, "", "", ""


async def preview_decision(
    service: Any, session_id: str, pending_id: str, *, provider: str, account_id: str = ""
) -> dict[str, Any]:
    """Step 2's read-only preview: fresh usage plus the account's models."""
    store = service.store
    pending = await asyncio.to_thread(store.pending_resume, pending_id)
    if pending is None or pending.get("session_id") != session_id:
        return {"ok": False, "reason": "unknown_pending"}
    if pending.get("status") != STATUS_WAITING:
        return {"ok": False, "reason": "settled"}
    session = await asyncio.to_thread(store.get_session, session_id)
    if session is None:
        return {"ok": False, "reason": "unknown_session"}
    block = {"model": str(pending.get("model") or getattr(session, "model", "") or "")}
    return await asyncio.to_thread(
        picker.preview_provider, session, block, provider=provider, account_id=account_id
    )


async def answer_decision(
    service: Any, session_id: str, pending_id: str, decision: dict[str, Any]
) -> dict[str, Any]:
    """Apply the card's final decision once; first completed answer wins.

    ``wait`` / ``never`` behave exactly like the legacy options. ``switch``
    re-reads the chosen account (never the cache), refuses a spent or
    unreadable seat, checks the model is still offered, then re-seats and
    fires. The card is resolved only when the decision is accepted.
    """
    store = service.store
    pending = await asyncio.to_thread(store.pending_resume, pending_id)
    if pending is None or pending.get("session_id") != session_id:
        return {"ok": False, "reason": "unknown_pending"}
    if pending.get("status") != STATUS_WAITING:
        return {"ok": False, "reason": "settled"}
    kind = str(decision.get("kind") or "")
    question_id = str(pending.get("question_id") or "")

    async def _resolve(text: str) -> None:
        if not question_id:
            return
        await service._emit(
            session_id,
            make_event(
                "question_resolved",
                {
                    "turn_id": str(pending.get("turn_id") or ""),
                    "question_id": question_id,
                    "answers": [
                        {"answer": text, "option_index": None, "source": "person"}
                    ],
                },
            ),
        )

    async def _retire_and_rearm() -> None:
        scheduler = _scheduler_for(service)
        scheduler.retire(pending_id)
        fresh = await asyncio.to_thread(store.pending_resume, pending_id)
        if fresh is not None and fresh.get("status") == STATUS_WAITING:
            scheduler.arm(fresh)

    if kind == DECISION_WAIT:
        await asyncio.to_thread(
            store.update_pending_resume, pending_id, decision=DECISION_WAIT
        )
        await _retire_and_rearm()
        await _resolve("wait")
        return {"ok": True, "decision": DECISION_WAIT}
    if kind == DECISION_NEVER:
        await asyncio.to_thread(
            store.update_pending_resume,
            pending_id,
            decision=DECISION_NEVER,
            status=STATUS_CANCELLED,
        )
        _scheduler_for(service).retire(pending_id)
        await _resolve("never")
        return {"ok": True, "decision": DECISION_NEVER}
    if kind == "stop":
        # "Stop retrying": the card closes, nothing resumes for this stop.
        await asyncio.to_thread(
            store.update_pending_resume,
            pending_id,
            decision="stop",
            status=STATUS_CANCELLED,
        )
        _scheduler_for(service).retire(pending_id)
        await _resolve("stop")
        return {"ok": True, "decision": "stop"}
    if kind == rty.DECISION_RETRY:
        return await _answer_retry(
            service, store, session_id, pending_id, pending, _resolve, _retire_and_rearm
        )
    if kind != "switch":
        return {"ok": False, "reason": "bad_decision"}
    return await _answer_switch(
        service, session_id, pending_id, decision, _resolve, _retire_and_rearm
    )


async def _answer_retry(
    service: Any,
    store: Any,
    session_id: str,
    pending_id: str,
    pending: dict[str, Any],
    resolve: Any,
    rearm: Any,
) -> dict[str, Any]:
    """(Re)start the Devin auto-retry on this record."""
    session_row = await asyncio.to_thread(store.get_session, session_id)
    runner = ""
    try:
        from dodaios.agent_chat.service import session_runner

        runner = session_runner(session_row) if session_row is not None else ""
    except Exception:  # noqa: BLE001  # broad-except: the provider id still says Devin
        log.debug("limit resume: runner unresolved for %s", session_id, exc_info=True)
    provider_guess = str(
        (session_row.provider if session_row is not None else "")
        or pending.get("provider")
        or ""
    )
    if not rty.is_devin_runner(runner, provider_guess):
        return {"ok": False, "reason": "not_devin"}
    state = rty.new_retry_state()
    state["cwd"] = str(getattr(session_row, "cwd", "") or "")
    await asyncio.to_thread(
        store.update_pending_resume,
        pending_id,
        decision=rty.DECISION_RETRY,
        resets_at=time.time(),
        retry_state=state,
    )
    await rearm()
    await resolve("retry")
    return {"ok": True, "decision": rty.DECISION_RETRY}


async def _answer_switch(
    service: Any,
    session_id: str,
    pending_id: str,
    decision: dict[str, Any],
    resolve: Any,
    rearm: Any,
) -> dict[str, Any]:
    """Re-validate the seat, re-seat the session and fire the resume."""
    provider = str(decision.get("provider") or "")
    model = str(decision.get("model") or "")
    account_id = str(decision.get("account_id") or "")
    if not provider or not model:
        return {"ok": False, "reason": "bad_decision"}
    preview = await preview_decision(
        service, session_id, pending_id, provider=provider, account_id=account_id
    )
    if not preview.get("ok"):
        return {"ok": False, "reason": str(preview.get("reason") or "unavailable")}
    chosen_account = str(preview.get("account_id") or account_id)
    if account_id and chosen_account != account_id:
        return {"ok": False, "reason": "account_changed"}
    offered = {str(m.get("id") or ""): m for m in preview.get("models") or []}
    picked = offered.get(model)
    if picked is None:
        return {"ok": False, "reason": "model_unavailable"}
    if picked.get("limited"):
        return {"ok": False, "reason": "model_limited"}
    await _reseat(service, session_id, provider, model, chosen_account)
    await asyncio.to_thread(
        service.store.update_pending_resume,
        pending_id,
        decision=_decision_json(provider, model, chosen_account),
        resets_at=time.time(),
    )
    await rearm()
    await resolve(f"{provider}:{model}")
    return {"ok": True, "decision": "switch", "provider": provider, "model": model}


# ------------------------------------------------------------- retry events


async def _retry_turn_finished(
    service: Any, session_id: str, row: dict[str, Any], payload: dict[str, Any]
) -> None:
    """A turn finished while a retry waits: advance the loop or absorb it."""
    store = service.store
    resume_id = row["id"]
    turn_id = str(payload.get("turn_id") or "")
    status = str(payload.get("status") or "")
    error = str(payload.get("error") or "")
    state = rty.retry_state(row)
    scheduler = _scheduler_for(service)
    ours = bool(turn_id) and (
        turn_id == str(state.get("in_flight_turn") or "")
        or scheduler._in_flight.get(resume_id) == turn_id  # noqa: SLF001
    )
    if ours:
        # The try's own outcome: quota reschedules, queued waits, accepted
        # fires, anything else stops with a reason.
        await scheduler._apply_try_outcome(row, state, payload)  # noqa: SLF001
        return
    if status == "done":
        # The person wrote and it went through: the work continues, so the
        # retry's job is done — no continuation is sent after it (AC-04).
        state["stop_reason"] = rty.STOP_ACCEPTED
        await asyncio.to_thread(
            store.update_pending_resume,
            resume_id,
            status=STATUS_FIRED,
            retry_state=state,
        )
        await _resolve_card_unattended(service, session_id, str(row.get("question_id") or ""))
        await _emit_retry_progress(service, row, state, settled=True)
        return
    if not error:
        return
    # A refused turn that is not our try: the person's own message (or a
    # stray send). Absorb it — no card, no notice — and carry its text so
    # the next try sends it in place of the continuation (ADR-0003).
    text = await asyncio.to_thread(_turn_person_text, store, session_id, turn_id)
    if text:
        carried = [str(t) for t in state.get("carried") or []]
        if text not in carried:
            carried.append(text)
        state["carried"] = carried[-10:]
    await asyncio.to_thread(store.update_pending_resume, resume_id, retry_state=state)
    await _emit_retry_progress(service, row, state)
    log.info(
        "limit resume: retry of %s absorbed a refused turn %s",
        session_id, turn_id,
    )


def _turn_person_text(store: Any, session_id: str, turn_id: str) -> str:
    """The text the person sent on ``turn_id`` (``""`` for background turns)."""
    if not turn_id:
        return ""
    try:
        events = store.list_events(session_id, tail=200)
    except Exception:  # noqa: BLE001  # broad-except: no text, nothing carried
        return ""
    start = -1
    for index, event in enumerate(events):
        payload = event.get("payload") or {}
        if event.get("kind") == "turn_started" and payload.get("turn_id") == turn_id:
            start = index
    if start < 0:
        return ""
    for event in reversed(events[:start]):
        if event.get("kind") != "user_message":
            continue
        payload = event.get("payload") or {}
        if payload.get("origin") == "background":
            continue  # one of our own tries, not the person's words
        text = str(payload.get("typed") or payload.get("text") or "").strip()
        return text[:4000]
    return ""


def _turn_started_exists(store: Any, session_id: str, turn_id: str) -> bool:
    """True when ``turn_id`` has a stored ``turn_started`` (send did happen)."""
    if not turn_id:
        return False
    try:
        events = store.list_events(session_id, tail=500)
    except Exception:  # noqa: BLE001  # broad-except: cannot prove; assume not sent
        return False
    return any(
        event.get("kind") == "turn_started"
        and str((event.get("payload") or {}).get("turn_id") or "") == turn_id
        for event in events
    )


def _newer_turn_payload(
    store: Any, session_id: str, turn_id: str
) -> dict[str, Any] | None:
    """The newest ``turn_finished`` payload after ``turn_id``'s own finish.

    Used while a request sits in Devin's queue: whatever ended later is the
    queued request's real outcome (it ran, or it was refused).
    """
    try:
        events = store.list_events(session_id, tail=300)
    except Exception:  # noqa: BLE001  # broad-except: no proof of life yet
        return None
    anchor = -1
    newest: dict[str, Any] | None = None
    for index, event in enumerate(events):
        payload = event.get("payload") or {}
        if (
            event.get("kind") == "turn_finished"
            and str(payload.get("turn_id") or "") == turn_id
        ):
            anchor = index
        elif event.get("kind") == "turn_finished" and anchor >= 0:
            newest = payload
    return newest


async def _emit_retry_progress(
    service: Any,
    row: dict[str, Any],
    state: dict[str, Any],
    *,
    settled: bool = False,
) -> None:
    """One in-place progress record for the card (never one event per try)."""
    next_try = rty.next_try_ms(state)
    await service._emit(
        row["session_id"],
        make_event(
            RETRY_PROGRESS_KIND,
            {
                "pending_id": row["id"],
                "question_id": str(row.get("question_id") or ""),
                "tries": int(state.get("tries") or 0),
                "next_try_at": mf.iso_utc(next_try / 1000.0) if next_try else "",
                "queued": bool(state.get("queued_turn")),
                "in_flight": bool(state.get("in_flight_turn")),
                "credit_warning": bool(state.get("credit_warning")),
                "stop_reason": str(state.get("stop_reason") or ""),
                "stop_detail": str(state.get("stop_detail") or ""),
                "settled": settled,
            },
        ),
    )


# ------------------------------------------------------------- the scheduler


def _scheduler_for(service: Any) -> LimitResumeScheduler:
    scheduler = getattr(service, "_limit_resume_scheduler", None)
    if scheduler is None:
        scheduler = LimitResumeScheduler(service)
        service._limit_resume_scheduler = scheduler
    return scheduler


async def rehydrate(service: Any) -> None:
    """Boot re-arm: every persisted ``waiting`` resume gets its timer back."""
    rows = await asyncio.to_thread(service.store.pending_resumes_waiting)
    scheduler = _scheduler_for(service)
    armed = 0
    for row in rows:
        if row.get("status") == STATUS_WAITING:
            scheduler.arm(row)
            armed += 1
    if armed:
        log.info("limit resume: %d pending resume(s) re-armed after boot", armed)


class LimitResumeScheduler:
    """Fires the waiting resumes: sleep-until-reset, then the seat-free send."""

    def __init__(self, service: Any) -> None:
        self._service = service
        self._tasks: set[asyncio.Task[None]] = set()
        self._armed: dict[str, asyncio.Task[None]] = {}
        #: resume_id -> turn_id of a try whose outcome event may still arrive.
        self._in_flight: dict[str, str] = {}

    def arm(self, record: dict[str, Any]) -> None:
        """Start (or keep) the timer of one pending resume — once per id."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No running loop means a sync caller: there is no timer to arm.
            return
        resume_id = str(record.get("id") or "")
        if not resume_id:
            return
        running = self._armed.get(resume_id)
        if running is not None and not running.done():
            return
        task = loop.create_task(self._run(resume_id), name=f"limit-resume-{resume_id[:8]}")
        self._armed[resume_id] = task
        self._tasks.add(task)

        def _forget(done: asyncio.Task[None]) -> None:
            self._tasks.discard(done)
            if self._armed.get(resume_id) is done:
                del self._armed[resume_id]

        task.add_done_callback(_forget)

    def retire(self, resume_id: str) -> None:
        """Cancel the running timer of one record (a decision just changed)."""
        task = self._armed.pop(resume_id, None)
        self._in_flight.pop(resume_id, None)
        if task is not None:
            task.cancel()

    async def _run(self, resume_id: str) -> None:
        svc = self._service
        try:
            while True:
                row = await asyncio.to_thread(svc.store.pending_resume, resume_id)
                if row is None or row.get("status") != STATUS_WAITING:
                    return
                if rty.is_retry(row):
                    if await self._retry_step(row):
                        return
                    continue
                now = time.time()
                resets_at = row.get("resets_at")
                if isinstance(resets_at, (int, float)) and resets_at > now:
                    await asyncio.sleep(min(resets_at - now, _TICK_S))
                    continue
                if await self._try_fire(row):
                    return
                await asyncio.sleep(_TICK_S)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  # broad-except: one bad resume never stops the others
            log.warning("limit resume: timer for %s failed", resume_id, exc_info=True)

    # ---------------------------------------------------------- auto-retry

    async def _retry_step(self, row: dict[str, Any]) -> bool:
        """One iteration of the 30 s retry loop. True when the record settled."""
        svc = self._service
        store = svc.store
        resume_id = row["id"]
        session_id = row["session_id"]
        state = rty.retry_state(row)

        if state.get("stop_reason"):
            await self._settle_retry(row, state)
            return True
        in_flight_turn = str(state.get("in_flight_turn") or "")
        if state.get("in_doubt") and self._in_flight.get(resume_id) != in_flight_turn:
            # In-doubt only reconciles when THIS process did not send the try
            # (a restart mid-send); a live try's outcome arrives as an event.
            return await self._reconcile_in_doubt(row, state)
        if state.get("queued_turn"):
            return await self._await_queued(row, state)
        if in_flight_turn:
            # The try's outcome arrives as a turn_finished event; just wait.
            await asyncio.sleep(_TICK_S)
            return False
        if await asyncio.to_thread(_answered_since, store, session_id, row.get("turn_id") or ""):
            # Devin already answered (the person's own message went through, or
            # a try landed while the app was away): the work continues, so the
            # retry is done — nothing more is sent (AC-04, AC-08).
            done_state = {
                **state,
                "in_doubt": False,
                "in_flight_turn": "",
                "queued_turn": "",
                "carried": [],
                "stop_reason": rty.STOP_ACCEPTED,
            }
            await asyncio.to_thread(
                store.update_pending_resume,
                resume_id,
                status=STATUS_FIRED,
                retry_state=done_state,
            )
            await _resolve_card_unattended(
                self._service, session_id, str(row.get("question_id") or "")
            )
            await _emit_retry_progress(self._service, row, done_state, settled=True)
            return True
        session = await asyncio.to_thread(store.get_session, session_id)
        if session is None:
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, status=STATUS_EXPIRED
            )
            return True
        if rty.context_changed(
            row, session, recorded_cwd=str(state.get("cwd") or "")
        ):
            await self._settle_retry(row, {**state, "stop_reason": rty.STOP_CONTEXT})
            return True
        nxt = rty.next_try_ms(state) / 1000.0
        now = time.time()
        if nxt > now:
            await asyncio.sleep(min(nxt - now, _TICK_S))
            return False
        return await self._send_try(row, state, session)

    async def _send_try(
        self, row: dict[str, Any], state: dict[str, Any], session: Any
    ) -> bool:
        """Send the continuation (or the person's carried messages) once."""
        svc = self._service
        store = svc.store
        resume_id = row["id"]
        session_id = row["session_id"]
        from dodaios.agent_chat.send_queue import has_waiting
        from dodaios.agent_chat.service import NoSuchSession, SessionBusy

        carried = [str(t) for t in state.get("carried") or [] if str(t).strip()]
        if carried:
            # The person's refused message(s) ride the retry in order, in
            # place of the continuation (AC-04).
            text = "\n\n".join(carried)
        else:
            provider = str(getattr(session, "provider", "") or row.get("provider") or "")
            model = str(getattr(session, "model", "") or row.get("model") or "")
            text = retry_prompt(
                _provider_label(provider), mf.model_label(model)
            )
        if svc.is_running(session_id) or has_waiting(svc, session_id):
            return False  # one try at a time; the next tick tries again
        try:
            turn_id = await svc.send(session_id, text, background_result=True)
        except SessionBusy:  # a turn holds the seat; the next tick tries again
            return False
        except NoSuchSession:  # the chat is gone: expire the resume, not just this try
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, status=STATUS_EXPIRED
            )
            return True
        except Exception as exc:  # noqa: BLE001  # broad-except: a send that cannot start stops with a reason
            log.info("limit resume: retry send of %s failed: %s", session_id, exc)
            await self._settle_retry(
                row, {**state, "stop_reason": rty.STOP_OTHER, "stop_detail": "send"}
            )
            return True
        if not turn_id:
            return False
        state["tries"] = int(state.get("tries") or 0) + 1
        state["in_flight_turn"] = turn_id
        state["in_doubt"] = True  # cleared when the turn's outcome is seen
        state["next_try_ms"] = 0
        await asyncio.to_thread(
            store.update_pending_resume, resume_id, retry_state=state
        )
        self._in_flight[resume_id] = turn_id
        log.info(
            "limit resume: retry try %d of %s sent as turn %s",
            state["tries"], session_id, turn_id,
        )
        await _emit_retry_progress(svc, row, state)
        return False

    async def _apply_try_outcome(
        self, row: dict[str, Any], state: dict[str, Any], payload: dict[str, Any]
    ) -> bool:
        """Classify one finished try and advance or settle the retry."""
        store = self._service.store
        resume_id = row["id"]
        session_id = row["session_id"]
        status = str(payload.get("status") or "")
        error = str(payload.get("error") or "")
        outcome = rty.classify_outcome(status, error)
        self._in_flight.pop(resume_id, None)
        if outcome == rty.OUTCOME_ACCEPTED:
            state["in_doubt"] = False
            state["in_flight_turn"] = ""
            state["queued_turn"] = ""
            state["carried"] = []
            state["stop_reason"] = rty.STOP_ACCEPTED
            await asyncio.to_thread(
                store.update_pending_resume,
                resume_id,
                status=STATUS_FIRED,
                retry_state=state,
            )
            await _resolve_card_unattended(
                self._service, session_id, str(row.get("question_id") or "")
            )
            await _emit_retry_progress(self._service, row, state, settled=True)
            return True
        if outcome == rty.OUTCOME_QUOTA:
            state = rty.schedule_next(state)
            state["tries"] = int(state.get("tries") or 0)
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, retry_state=state
            )
            await _emit_retry_progress(self._service, row, state)
            return False
        if outcome == rty.OUTCOME_QUEUED:
            # Devin holds the request: in flight until it runs or refuses.
            state["in_doubt"] = False
            state["in_flight_turn"] = ""
            state["queued_turn"] = str(payload.get("turn_id") or "")
            state["queued_since_ms"] = int(time.time() * 1000)
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, retry_state=state
            )
            await _emit_retry_progress(self._service, row, state)
            return False
        reason = rty.other_reason(error) if error else (
            "cancelled" if status == "cancelled" else "failed"
        )
        state["in_doubt"] = False
        state["in_flight_turn"] = ""
        state["stop_reason"] = rty.STOP_OTHER
        state["stop_detail"] = reason
        await asyncio.to_thread(
            store.update_pending_resume,
            resume_id,
            status=STATUS_STOPPED,
            retry_state=state,
        )
        await _emit_retry_progress(self._service, row, state, settled=True)
        return True

    async def _reconcile_in_doubt(
        self, row: dict[str, Any], state: dict[str, Any]
    ) -> bool:
        """Boot/mid-run check: did the unconfirmed send land? (AC-08, ADR-0004)."""
        svc = self._service
        store = svc.store
        resume_id = row["id"]
        session_id = row["session_id"]
        turn_id = str(state.get("in_flight_turn") or "")
        terminal = (
            await asyncio.to_thread(store.turn_terminal, session_id, turn_id)
            if turn_id
            else None
        )
        if terminal is not None:
            return await self._apply_try_outcome(row, state, terminal["payload"])
        started = await asyncio.to_thread(
            _turn_started_exists, store, session_id, turn_id
        )
        if started:
            # The turn began but never finished (the app closed mid-try):
            # Devin may still hold it, so it counts as queued — no resend
            # until signs of life or the patience window runs out (AC-06).
            state["in_doubt"] = False
            state["in_flight_turn"] = ""
            state["queued_turn"] = turn_id
            state["queued_since_ms"] = int(time.time() * 1000)
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, retry_state=state
            )
            return False
        # The send never became a turn: nothing reached Devin, resend safely.
        state["in_doubt"] = False
        state["in_flight_turn"] = ""
        state["next_try_ms"] = int(time.time() * 1000)
        await asyncio.to_thread(
            store.update_pending_resume, resume_id, retry_state=state
        )
        return False

    async def _await_queued(self, row: dict[str, Any], state: dict[str, Any]) -> bool:
        """A request Devin queued: wait for newer activity, then resume tries."""
        svc = self._service
        store = svc.store
        resume_id = row["id"]
        session_id = row["session_id"]
        queued_turn = str(state.get("queued_turn") or "")
        newer = await asyncio.to_thread(
            _newer_turn_payload, store, session_id, queued_turn
        )
        if newer is not None:
            # Devin ran (or refused) the queued request: that outcome decides.
            return await self._apply_try_outcome(row, state, newer)
        since = float(state.get("queued_since_ms") or 0) / 1000.0
        if since and time.time() - since > _QUEUED_PATIENCE_S:
            # No sign of life for the whole patience window: treat the queued
            # request as dropped and let the regular 30 s tries resume.
            state["queued_turn"] = ""
            state["queued_since_ms"] = 0
            state["next_try_ms"] = int(time.time() * 1000)
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, retry_state=state
            )
            return False
        await asyncio.sleep(_TICK_S)
        return False

    async def _settle_retry(
        self, row: dict[str, Any], state: dict[str, Any]
    ) -> None:
        """End the retry without firing (person stop already cancelled it)."""
        store = self._service.store
        resume_id = row["id"]
        status = STATUS_STOPPED
        await asyncio.to_thread(
            store.update_pending_resume,
            resume_id,
            status=status,
            retry_state=state,
        )
        await _emit_retry_progress(self._service, row, state, settled=True)

    async def _try_fire(self, row: dict[str, Any]) -> bool:
        """One fire attempt; True when the resume is settled one way or another."""
        svc = self._service
        store = svc.store
        resume_id = row["id"]
        session_id = row["session_id"]
        now = time.time()
        created_ms = float(row.get("created_ms") or 0) / 1000.0
        if created_ms and now - created_ms > _STALE_AFTER_S:
            await self._settle(resume_id, STATUS_EXPIRED)
            return True
        if await asyncio.to_thread(_moved_on, store, session_id, row.get("turn_id") or ""):
            await self._settle(resume_id, STATUS_STALE)
            return True
        # The seat's own verdict is the authority on "usable again": a parsed
        # reset that fired early just finds the quota verdict still standing.
        session = await asyncio.to_thread(store.get_session, session_id)
        if session is None:
            await asyncio.to_thread(store.update_pending_resume, resume_id, status=STATUS_EXPIRED)
            return True
        # A "switch" decision already re-seated the session: the resume runs
        # (and is judged) on the NEW provider/model, not the spent one.
        switched, switch_provider, switch_model, _switch_account = _decision_parts(
            str(row.get("decision") or "")
        )
        provider = str(getattr(session, "provider", "") or row.get("provider") or "")
        model = str(getattr(session, "model", "") or row.get("model") or "")
        if switched:
            provider, model = switch_provider or provider, switch_model or model
        account = str(getattr(session, "account_id", "") or "")
        verdict = sh.get_seat_health().verdict(provider, account, model=model)
        if verdict is not None and verdict.until > now:
            if verdict.cls in (sh.CLASS_AUTH, sh.CLASS_MODEL):
                # Time alone will not fix a rejected login or a gone model.
                await self._settle(resume_id, STATUS_EXPIRED, kind=EXPIRED_KIND)
                return True
            # Still limited (quota or a fresh rate limit): wake at its `until`.
            await asyncio.to_thread(
                store.update_pending_resume, resume_id, resets_at=verdict.until
            )
            return False
        return await self._fire(row, session)

    async def _fire(self, row: dict[str, Any], session: Any) -> bool:
        """The seat-free wait, then the continuation turn. True when settled."""
        svc = self._service
        store = svc.store
        resume_id = row["id"]
        session_id = row["session_id"]
        from dodaios.agent_chat.send_queue import has_waiting
        from dodaios.agent_chat.service import NoSuchSession, SessionBusy

        decision = str(row.get("decision") or DECISION_WAIT)
        switched, switch_provider, switch_model, _switch_account = _decision_parts(decision)
        provider = str(getattr(session, "provider", "") or row.get("provider") or "")
        model = str(getattr(session, "model", "") or row.get("model") or "")
        if switched:
            provider, model = switch_provider or provider, switch_model or model
        prompt = resume_prompt(_provider_label(provider), mf.model_label(model), switched=switched)
        deadline = time.monotonic() + _WAIT_FREE_S
        while time.monotonic() < deadline:
            if not svc.is_running(session_id) and not has_waiting(svc, session_id):
                try:
                    turn_id = await svc.send(
                        session_id,
                        prompt,
                        display_text=None,
                        background_result=True,
                    )
                except SessionBusy:
                    pass  # another turn took the seat first; try again shortly
                except NoSuchSession:
                    # The chat is gone: expire the resume instead of firing into nothing.
                    await asyncio.to_thread(
                        store.update_pending_resume, resume_id, status=STATUS_EXPIRED
                    )
                    return True
                else:
                    await self._settle(
                        resume_id, STATUS_FIRED, notice_turn_id=turn_id,
                        provider=provider, model=model,
                    )
                    return True
            await asyncio.sleep(_POLL_S)
        log.info("limit resume: %s seat stayed busy; resume expired", session_id)
        await asyncio.to_thread(store.update_pending_resume, resume_id, status=STATUS_EXPIRED)
        return True

    async def _settle(
        self,
        resume_id: str,
        status: str,
        *,
        kind: str = "",
        notice_turn_id: str = "",
        provider: str = "",
        model: str = "",
    ) -> None:
        svc = self._service
        row = await asyncio.to_thread(svc.store.pending_resume, resume_id)
        await asyncio.to_thread(svc.store.update_pending_resume, resume_id, status=status)
        if row is None:
            return
        session_id = row["session_id"]
        # The card the limit opened resolves as unattended: nobody picked,
        # the default applied (or the resume died). The fired turn's own
        # turn_started would close it anyway; this keeps the timeline honest.
        question_id = str(row.get("question_id") or "")
        if question_id and status in (STATUS_FIRED, STATUS_EXPIRED, STATUS_STALE):
            await _resolve_card_unattended(svc, session_id, question_id)
        if kind:
            await svc._emit(
                session_id,
                make_event(
                    "notice",
                    {
                        "kind": kind,
                        "turn_id": notice_turn_id,
                        "text": i18n.t(
                            "limit_resume.expired",
                            "",
                            provider=_provider_label(provider or row.get("provider") or ""),
                            model=mf.model_label(model or row.get("model") or ""),
                        ),
                    },
                ),
            )
        elif status == STATUS_FIRED:
            await svc._emit(
                session_id,
                make_event(
                    "notice",
                    {
                        "kind": NOTICE_KIND,
                        "turn_id": notice_turn_id,
                        "text": i18n.t(
                            "limit_resume.fired",
                            "",
                            provider=_provider_label(provider or row.get("provider") or ""),
                            model=mf.model_label(model or row.get("model") or ""),
                        ),
                    },
                ),
            )


async def _resolve_card_unattended(service: Any, session_id: str, question_id: str) -> None:
    """Close the limit card with the default answers marked ``unattended``."""
    try:
        from dodaios.agent_chat import turn_prompts

        events = await asyncio.to_thread(
            service.store.list_events, session_id, tail=2000
        )
        card = turn_prompts.open_ask(events, question_id)
        if card is None:
            return
        answers = [recommended_answer(spec, UNATTENDED) for spec in card.specs]
        await service._emit(
            session_id,
            make_event(
                "question_resolved",
                {
                    "turn_id": card.turn_id,
                    "question_id": card.question_id,
                    "answers": [a.to_payload() for a in answers],
                },
            ),
        )
    except Exception:  # noqa: BLE001  # broad-except: the fired turn closes the card regardless
        log.debug("limit resume: card %s not resolved", question_id, exc_info=True)


def _answered_since(store: Any, session_id: str, turn_id: str) -> bool:
    """True when a turn FINISHED ``done`` after ``turn_id``'s own finish.

    The retry's version of ``_moved_on``: the person's message riding the
    retry is not "moving on" (it is carried), but a completed answer means
    Devin is taking work again, so nothing more may be sent (AC-08).
    """
    if not turn_id:
        return False
    try:
        events = store.list_events(session_id, tail=_MOVED_ON_TAIL)
    except Exception:  # noqa: BLE001  # broad-except: cannot prove; the seat guards firing
        return False
    finish_at = -1
    for index, event in enumerate(events):
        payload = event.get("payload") or {}
        if event.get("kind") == "turn_finished" and payload.get("turn_id") == turn_id:
            finish_at = index
    if finish_at < 0:
        return False
    return any(
        event.get("kind") == "turn_finished"
        and str((event.get("payload") or {}).get("status") or "") == "done"
        for event in events[finish_at + 1 :]
    )


def _moved_on(store: Any, session_id: str, turn_id: str) -> bool:
    """True when a newer turn started after the failed one (the person moved on)."""
    if not turn_id:
        return False
    try:
        events = store.list_events(session_id, tail=_MOVED_ON_TAIL)
    except Exception:  # noqa: BLE001  # broad-except: cannot prove staleness; the seat guards firing
        return False
    finish_at = -1
    for index, event in enumerate(events):
        payload = event.get("payload") or {}
        if event.get("kind") == "turn_finished" and payload.get("turn_id") == turn_id:
            finish_at = index
    if finish_at < 0:
        return False  # rotated out of the tail: nothing proves the chat moved on
    return any(
        event.get("kind") == "turn_started" for event in events[finish_at + 1 :]
    )
