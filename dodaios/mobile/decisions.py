"""Authoritative projection of pending decisions for enrolled phones (T3).

A phone sees only what the chat service says is pending RIGHT NOW: live
question cards, open end-of-turn ask cards, live approval futures, approvals
set aside on a deferred card, and open plan cards (always desktop-required).
Historical ``*_required`` events are never resurrected: a card is pending only
while its live waiter exists or its event pair is still open.

Everything here is read-only. Submission, receipts and the shared decision
lock belong to T5; this module only shapes what T5 will revalidate.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from datetime import UTC, datetime
from typing import Any

from dodaios.agent_chat import turn_prompts
from dodaios.agent_chat.questions import MULTI, QuestionAnswer, QuestionSpec

log = logging.getLogger(__name__)

#: Contract bounds (openapi DecisionPage): page size 50, max 100.
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
#: safe_parameters is a display string, not a transcript.
_MAX_SAFE_PARAMETERS = 8000

_CAPS_NONE = {"answer": False, "allow_once": False, "deny_once": False}
_CAPS_ANSWER = {"answer": True, "allow_once": False, "deny_once": False}
_CAPS_ONCE = {"answer": False, "allow_once": True, "deny_once": True}


def _iso(ts: float | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()


def _revision(*parts: Any) -> str:
    """Opaque semantic revision: any change to the shown decision changes it."""
    body = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return "r" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def _question_row(spec: QuestionSpec, index: int, answer: QuestionAnswer | None) -> dict:
    return {
        "index": index,
        "prompt": spec.question,
        "options": [
            {"index": i, "label": option.label}
            for i, option in enumerate(spec.options)
        ],
        "multi": spec.kind == MULTI,
        "allow_text": spec.allow_custom,
        "required": True,
        "answered": answer is not None,
        "accepted_answer": answer.to_payload() if answer is not None else None,
    }


def _safe_parameters(card: dict[str, Any]) -> str:
    """The exact-action preview as display text; secrets already masked upstream."""
    preview = card.get("preview")
    if isinstance(preview, dict) and preview.get("fields"):
        try:
            return json.dumps(preview["fields"], ensure_ascii=False, default=str)[
                :_MAX_SAFE_PARAMETERS
            ]
        except (TypeError, ValueError):
            log.debug("mobile decisions: preview fields not JSON-serializable, using detail")
    detail = card.get("detail")
    return str(detail or "")[:_MAX_SAFE_PARAMETERS]


def _action(name: str, card: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "target": str(card.get("where") or card.get("where_full") or "")[:2000],
        "consequences": str(card.get("brief") or card.get("why") or "")[:2000],
        "safe_parameters": _safe_parameters(card),
        "preview_complete": bool(card.get("preview")),
    }


def _decision(
    decision_id: str,
    session_id: str,
    session_title: str,
    kind: str,
    state: str,
    revision_parts: list[Any],
    capabilities: dict[str, bool],
    reason_code: str | None,
    *,
    questions: list[dict] | None = None,
    action: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": decision_id,
        "session_id": session_id,
        "session_title": session_title,
        "revision": _revision(kind, session_id, decision_id, *revision_parts),
        "kind": kind,
        "state": state,
        "expires_at": None,
        "capabilities": dict(capabilities),
        "reason_code": reason_code,
    }
    if questions is not None:
        out["questions"] = questions
    if action is not None:
        out["action"] = action
    return out


_STORE_ERRORS = (
    sqlite3.Error,
    OSError,
    AttributeError,
    RuntimeError,
    LookupError,
    ValueError,
    TypeError,
)


def _title_of(service: Any, session_id: str) -> str:
    try:
        session = service.store.get_session(session_id)
    except _STORE_ERRORS:
        log.debug(
            "mobile decisions: failed to read title for session %s",
            session_id,
            exc_info=True,
        )
        return ""
    return str(getattr(session, "title", "") or "") if session is not None else ""


def _session_exists(service: Any, session_id: str) -> bool:
    try:
        return service.store.get_session(session_id) is not None
    except _STORE_ERRORS:
        log.debug("mobile decisions: failed to verify session %s", session_id, exc_info=True)
        return False


def _question_decision(
    service: Any,
    session_id: str,
    question_id: str,
    specs: tuple[QuestionSpec, ...],
    answers: tuple[QuestionAnswer | None, ...] | list[QuestionAnswer | None],
) -> dict[str, Any]:
    rows = [
        _question_row(spec, i, answers[i] if i < len(answers) else None)
        for i, spec in enumerate(specs)
    ]
    return _decision(
        f"q_{question_id}",
        session_id,
        _title_of(service, session_id),
        "question",
        "pending",
        [spec.to_payload() for spec in specs]
        + [[a.to_payload() if a else None for a in answers]],
        _CAPS_ANSWER,
        None,
        questions=rows,
    )


def _approval_reason(
    *,
    allowed: bool,
    limit: str | None,
    plan_tool: bool,
    permanent_only: bool,
    has_card: bool,
) -> str | None:
    if allowed:
        return None
    if limit == "credentials":
        return "credential_request"
    if plan_tool:
        return "plan_review_desktop"
    if permanent_only:
        return "permanent_grant_only"
    return "unsafe_preview" if has_card else "unsupported_adapter"


def _approval_decision(
    service: Any,
    session_id: str,
    approval_id: str,
    name: str,
    args: dict[str, Any],
    summary: str,
    *,
    decision_key: str | None = None,
    option_kinds: Any = None,
) -> dict[str, Any]:
    """Project one approval card; unsafe or undescribable previews go desktop."""
    card: dict[str, Any] = {}
    try:
        if decision_key is None:
            card = service._approval_card(session_id, name, args, summary) or {}
        else:
            from dodaios.agent_chat.approval_card import describe_call

            session = service.store.get_session(session_id)
            cwd = str(getattr(session, "cwd", "") or "") if session is not None else ""
            card = describe_call(name, args, summary, cwd=cwd) or {}
    except Exception:  # broad-except: preview failure fails closed to desktop
        log.debug("mobile decisions: approval card preview failed for %s", name, exc_info=True)
        card = {}
    action = _action(name, card)
    safe = bool(card) and action["preview_complete"]
    # T7: once-only authority never covers credentials, plan tools, permanent-only
    # ACP options, or unsafe previews — those stay visible as desktop_required.
    from dodaios.agent_chat import plan_review as _plan_review
    from dodaios.trust.hard_limits import hard_limit_for

    limit = hard_limit_for(name, args or {})
    plan_tool = _plan_review.is_plan_tool(name)
    permanent_only = option_kinds is not None and not (
        {"allow_once", "reject_once"} <= set(option_kinds)
    )
    allowed = safe and limit != "credentials" and not plan_tool and not permanent_only
    state = "pending" if allowed else "desktop_required"
    reason = _approval_reason(
        allowed=allowed,
        limit=limit,
        plan_tool=plan_tool,
        permanent_only=permanent_only,
        has_card=bool(card),
    )
    return _decision(
        f"a_{approval_id}",
        session_id,
        _title_of(service, session_id),
        "approval",
        state,
        [name, args, summary, card, sorted(option_kinds) if option_kinds is not None else None],
        _CAPS_ONCE if allowed else _CAPS_NONE,
        reason,
        action=action,
    )


def _open_deferred_asks(service: Any, session_id: str) -> list[turn_prompts.OpenAsk]:
    """Every still-open end-of-turn ask card, not only the newest.

    ``turn_started`` closes all of them; ``question_resolved`` closes one.
    """
    try:
        events = service.store.list_events(session_id, tail=service._TURN_PROMPT_TAIL)
    except _STORE_ERRORS:
        log.debug(
            "mobile decisions: failed to list events for deferred asks on %s",
            session_id,
            exc_info=True,
        )
        return []
    open_ids: list[str] = []
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind == "question_required" and payload.get("deferred"):
            qid = str(payload.get("question_id") or "")
            if qid:
                open_ids.append(qid)
        elif kind == "turn_started":
            open_ids.clear()
        elif kind == "question_resolved":
            qid = str(payload.get("question_id") or "")
            open_ids = [i for i in open_ids if i != qid]
    asks = []
    for qid in open_ids:
        card = turn_prompts.open_ask(events, qid)
        if card is not None:
            asks.append(card)
    return asks


def _open_plan(service: Any, session_id: str) -> turn_prompts.OpenPlan | None:
    try:
        events = service.store.list_events(session_id, tail=service._TURN_PROMPT_TAIL)
    except _STORE_ERRORS:
        log.debug(
            "mobile decisions: failed to list events for open plan on %s",
            session_id,
            exc_info=True,
        )
        return None
    latest = ""
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind == "plan_ready":
            latest = str(payload.get("turn_id") or "")
        elif kind == "turn_started":
            latest = ""
        elif kind == "plan_resolved" and payload.get("turn_id") == latest:
            latest = ""
    if not latest:
        return None
    return turn_prompts.open_plan(events, latest)


def _project_live_questions(service: Any, existing: set[str]) -> list[dict[str, Any]]:
    questions: dict[str, Any] = getattr(service, "_questions", {}) or {}
    out: list[dict[str, Any]] = []
    for qid, open_q in questions.items():
        if getattr(open_q, "done", True) or open_q.session_id not in existing:
            continue
        out.append(
            _question_decision(
                service, open_q.session_id, qid, open_q.specs, open_q.answers
            )
        )
    return out


def _project_live_approvals(service: Any, existing: set[str]) -> list[dict[str, Any]]:
    approvals: dict[str, Any] = getattr(service, "_approvals", {}) or {}
    approval_session: dict[str, str] = getattr(service, "_approval_session", {}) or {}
    approval_call: dict[str, Any] = getattr(service, "_approval_call", {}) or {}
    approval_options: dict[str, Any] = getattr(service, "_approval_options", {}) or {}
    out: list[dict[str, Any]] = []
    for aid, fut in approvals.items():
        sid = approval_session.get(aid, "")
        if sid not in existing or fut.done():
            continue
        call = approval_call.get(aid)
        if not isinstance(call, (tuple, list)) or len(call) < 2:
            continue
        out.append(
            _approval_decision(
                service,
                sid,
                aid,
                str(call[0]),
                call[1] or {},
                "",
                option_kinds=approval_options.get(aid),
            )
        )
    return out


def _project_deferred_approvals(service: Any, existing: set[str]) -> list[dict[str, Any]]:
    deferred = getattr(service, "deferred_approvals", None)
    pending_ids = getattr(deferred, "pending", None)
    deferred_get = getattr(deferred, "get", None)
    if not callable(pending_ids) or not callable(deferred_get):
        return []
    out: list[dict[str, Any]] = []
    for sid in existing:
        for aid in pending_ids(sid):
            try:
                item = deferred_get(aid)
            except _STORE_ERRORS:
                log.debug("mobile decisions: deferred approval %s unreadable", aid)
                continue
            out.append(
                _approval_decision(
                    service,
                    sid,
                    aid,
                    item.name,
                    item.args,
                    item.summary,
                    decision_key="deferred",
                    option_kinds=getattr(item, "option_kinds", None),
                )
            )
    return out


def _project_session_turn_prompts(service: Any, existing: set[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sid in existing:
        for card in _open_deferred_asks(service, sid):
            out.append(
                _question_decision(service, sid, card.question_id, card.specs, card.answers)
            )
        plan = _open_plan(service, sid)
        if plan is not None:
            out.append(
                _decision(
                    f"p_{plan.turn_id}",
                    sid,
                    _title_of(service, sid),
                    "approval",
                    "desktop_required",
                    ["plan", plan.turn_id, plan.build_mode],
                    _CAPS_NONE,
                    "plan_review_desktop",
                    action={
                        "name": "plan_review",
                        "target": "",
                        "consequences": "",
                        "safe_parameters": "",
                        "preview_complete": False,
                    },
                )
            )
    return out


def project_decisions(service: Any, session_ids: list[str]) -> list[dict[str, Any]]:
    """Every pending decision on the enrolled sessions, deterministically ordered."""
    enrolled = {sid for sid in session_ids if sid}
    if not enrolled:
        return []
    existing = {sid for sid in enrolled if _session_exists(service, sid)}
    if not existing:
        return []
    items = [
        *_project_live_questions(service, existing),
        *_project_live_approvals(service, existing),
        *_project_deferred_approvals(service, existing),
        *_project_session_turn_prompts(service, existing),
    ]
    items.sort(key=lambda d: d["id"])
    return items


def page_decisions(
    service: Any, session_ids: list[str], *, cursor: str = "", limit: int = DEFAULT_LIMIT
) -> dict[str, Any]:
    """One page of :func:`project_decisions` plus the contract envelope."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    try:
        offset = max(0, int(cursor or "0"))
    except ValueError:
        log.debug("mobile decisions: ignoring invalid pagination cursor %r", cursor)
        offset = 0
    items = project_decisions(service, session_ids)
    window = items[offset : offset + limit]
    next_offset = offset + limit
    return {
        "items": window,
        "next_cursor": str(next_offset) if next_offset < len(items) else None,
        "as_of": _iso(time.time()),
    }


def find_decision(service: Any, session_ids: list[str], decision_id: str) -> dict | None:
    """The current projection of ``decision_id``, or ``None`` (uniform 404)."""
    if not decision_id or len(decision_id) > 128:
        return None
    for item in project_decisions(service, session_ids):
        if item["id"] == decision_id:
            return item
    return None


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "find_decision",
    "page_decisions",
    "project_decisions",
]
