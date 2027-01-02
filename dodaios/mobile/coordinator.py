"""Shared commit path for phone decisions (T5).

A submission travels: grant recheck → live projection → ledger reservation →
dispatch through the SAME service methods the desktop uses → intent outcome.
The ledger's ``reserve`` is the once-only gate: a retried ``operation_id``
returns the stored receipt instead of a second effect, and a changed payload
under the same id conflicts. Anything the phone cannot honestly deliver comes
back ``desktop_required``/error — never a widened permission.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import uuid
from typing import Any

from dodaios.agent_chat.decision_ledger import (
    DECISION_PENDING,
    DECISION_RESOLVED,
    INTENT_ACKNOWLEDGED,
    INTENT_DISPATCHING,
    INTENT_EXPIRED,
    INTENT_UNCERTAIN,
    DecisionLedger,
    LedgerError,
)
from dodaios.mobile import decisions as decisions_mod

log = logging.getLogger(__name__)


class SubmitError(Exception):
    """A refused submission; ``status`` is the HTTP code the route returns."""

    def __init__(
        self,
        status: int,
        message: str,
        *,
        code: str = "",
        field_errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code or str(status)
        self.field_errors = field_errors or []


def _ledger(service: Any) -> DecisionLedger:
    return DecisionLedger(service.store)


def _fresh_device(device_id: str) -> Any | None:
    """Re-read the grant at commit time: a revoked phone stops here (AC-10)."""
    from dodaios.mobile.devices import PairingError, get_devices

    try:
        for device in get_devices().devices():
            if device.id == device_id:
                return device
    except (PairingError, OSError, ValueError, RuntimeError, KeyError, TypeError):
        log.warning("mobile coordinator: failed to read device %s", device_id, exc_info=True)
        return None
    return None


def _receipt_json(receipt: dict[str, Any]) -> dict[str, Any]:
    from datetime import UTC, datetime

    return {
        "receipt_id": receipt["receipt_id"],
        "operation_id": receipt["operation_id"],
        "decision_id": receipt["decision_id"],
        "revision": receipt["revision"],
        "outcome": receipt["outcome"],
        "dispatch_state": receipt["dispatch_state"],
        "accepted_at": datetime.fromtimestamp(
            receipt["accepted_ms"] / 1000, tz=UTC
        ).isoformat(),
    }


def _source_of(decision_id: str) -> tuple[str, str]:
    """``q_<id>``/``a_<id>``/``p_<id>`` -> (kind, source_id)."""
    prefix, _, source = decision_id.partition("_")
    kind = {"q": "question", "a": "approval", "p": "plan"}.get(prefix, "")
    return kind, source


_ANSWER_KEYS = frozenset({"index", "option_indices", "text"})
_FIELD_CODES = {
    "invalid_answer": "Each answer needs an index and one of option_indices or text.",
    "duplicate_index": "This question appears twice.",
    "unknown_index": "No such question on this card.",
    "accepted_readonly": "This answer is already accepted and cannot change.",
    "conflicting_answer": "Send either option_indices or text, not both.",
    "empty_answer": "Send option_indices or text.",
    "invalid_options": "option_indices must be 1-100 distinct option numbers.",
    "unknown_option": "No such option on this question.",
    "cardinality": "This question takes one option.",
    "invalid_text": "text must be 1-20000 characters.",
    "text_not_allowed": "This question takes one of its options only.",
    "missing_answer": "This question still needs an answer.",
}


def _field_error(index: int, code: str) -> dict[str, Any]:
    return {"index": index, "code": code, "message": _FIELD_CODES[code]}


def _question_card(
    service: Any, item: dict[str, Any]
) -> tuple[Any, list[Any]] | None:
    """Live ``(specs, current answers)`` for the projected question, either
    an in-flight card or a deferred end-of-turn ask."""
    from dodaios.agent_chat import turn_prompts

    sid = item["session_id"]
    _kind, qid = _source_of(item["id"])
    if _is_live_question(service, sid, qid):
        card = service._questions.get(qid)
        if card is not None:
            return tuple(card.specs), list(card.answers)
        return None
    try:
        events = service.store.list_events(
            sid, tail=getattr(service, "_TURN_PROMPT_TAIL", 2000)
        )
    except (sqlite3.Error, OSError, AttributeError, RuntimeError, ValueError, TypeError):
        log.debug("mobile coordinator: failed to list events for %s", sid, exc_info=True)
        return None
    card = turn_prompts.open_ask(events, qid)
    if card is None:
        return None
    return card.specs, list(card.answers)


def _valid_option_picks(picks: Any) -> bool:
    if not isinstance(picks, list) or not 1 <= len(picks) <= 100:
        return False
    seen: set[int] = set()
    for p in picks:
        if not isinstance(p, int) or isinstance(p, bool) or p < 0 or p in seen:
            return False
        seen.add(p)
    return True


def _validate_option_answer(
    index: int, spec: Any, picks: Any
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from dodaios.agent_chat.questions import MULTI, TEXT

    if not _valid_option_picks(picks):
        return None, _field_error(index, "invalid_options")
    if spec.kind == TEXT or not spec.options or any(p >= len(spec.options) for p in picks):
        return None, _field_error(index, "unknown_option")
    if spec.kind != MULTI and len(picks) != 1:
        return None, _field_error(index, "cardinality")
    return {"option_indices": list(picks)}, None


def _validate_text_answer(
    index: int, spec: Any, text: Any
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not isinstance(text, str) or not text.strip() or len(text) > 20000:
        return None, _field_error(index, "invalid_text")
    if not spec.allow_custom:
        return None, _field_error(index, "text_not_allowed")
    return {"text": text.strip()}, None


def _validate_one_answer(
    pos: int,
    raw: Any,
    specs: Any,
    currents: list[Any],
    seen: set[int],
) -> tuple[int | None, dict[str, Any] | None, dict[str, Any] | None]:
    index = raw.get("index") if isinstance(raw, dict) else None
    base = index if isinstance(index, int) and not isinstance(index, bool) else pos
    if (
        not isinstance(raw, dict)
        or not _ANSWER_KEYS.issuperset(raw)
        or not isinstance(index, int)
        or isinstance(index, bool)
        or index < 0
    ):
        return None, None, _field_error(base, "invalid_answer")
    if index in seen:
        return None, None, _field_error(index, "duplicate_index")
    seen.add(index)
    if index >= len(specs):
        return None, None, _field_error(index, "unknown_index")
    if index < len(currents) and currents[index] is not None:
        return None, None, _field_error(index, "accepted_readonly")
    has_options = "option_indices" in raw and raw["option_indices"] is not None
    has_text = "text" in raw and raw["text"] is not None
    if has_options == has_text:
        code = "empty_answer" if not has_options else "conflicting_answer"
        return None, None, _field_error(index, code)
    if has_options:
        answer, err = _validate_option_answer(index, specs[index], raw["option_indices"])
    else:
        answer, err = _validate_text_answer(index, specs[index], raw["text"])
    return index, answer, err


def _validate_question_card(
    service: Any, item: dict[str, Any], answers: Any
) -> list[dict[str, Any] | None]:
    """Strict whole-card validation; returns the positional list the shared
    service APIs consume (``None`` where an answer is already accepted).

    Every bad field is reported; nothing is reserved or mutated on failure.
    """
    if not isinstance(answers, list):
        raise SubmitError(422, "answers must be a list.", code="invalid_answers")
    card = _question_card(service, item)
    if card is None:
        raise SubmitError(410, "This decision is no longer pending.", code="expired")
    specs, currents = card
    errors: list[dict[str, Any]] = []
    seen: set[int] = set()
    translated: list[dict[str, Any] | None] = [None] * len(specs)

    for pos, raw in enumerate(answers):
        index, answer, err = _validate_one_answer(pos, raw, specs, currents, seen)
        if err is not None:
            errors.append(err)
        elif index is not None:
            translated[index] = answer

    for i, current in enumerate(currents[: len(specs)]):
        if current is None and i not in seen:
            errors.append(_field_error(i, "missing_answer"))
    if errors:
        raise SubmitError(
            422,
            "Some answers are not valid for this card.",
            code="invalid_answers",
            field_errors=errors,
        )
    return translated


async def _dispatch(
    service: Any,
    item: dict[str, Any],
    payload: dict[str, Any],
    prepared: list[dict[str, Any] | None] | None = None,
) -> bool:
    """Deliver the accepted decision through the shared service path.

    Returns False when the live waiter is gone — the caller marks the intent
    ``uncertain`` rather than pretending delivery.
    """
    sid = item["session_id"]
    kind, source = _source_of(item["id"])
    try:
        if kind == "question":
            if prepared is None:
                raise SubmitError(422, "answers must be a list.", code="invalid_answers")
            if _is_live_question(service, sid, source):
                return bool(service.submit_questions(sid, source, prepared))
            return bool(
                await service.submit_turn_question(sid, source, prepared)
            )
        if kind == "approval":
            once = payload.get("decision")
            if once not in ("allow_once", "deny_once"):
                raise SubmitError(422, "decision must be allow_once or deny_once.")
            return service.resolve_approval(
                sid, source, "allow" if once == "allow_once" else "deny"
            )
    except SubmitError:
        raise
    except (ValueError, IndexError) as exc:
        raise SubmitError(422, str(exc)) from exc
    except Exception as exc:  # broad-except: adapter delivery errors map to 503
        log.warning("mobile coordinator: delivery failed for %s", item["id"], exc_info=True)
        raise SubmitError(503, "The decision could not be delivered.") from exc
    return False


def _is_live_question(service: Any, session_id: str, question_id: str) -> bool:
    questions = getattr(service, "_questions", {}) or {}
    open_q = questions.get(question_id)
    return (
        open_q is not None
        and not getattr(open_q, "done", True)
        and open_q.session_id == session_id
    )


def _require_fresh_device(device: Any) -> Any:
    if not device.has_decision_grant():
        raise SubmitError(403, "This phone has no decision grant.")
    fresh = _fresh_device(device.id)
    if fresh is None or not fresh.has_decision_grant():
        raise SubmitError(401, "This phone is not paired.")
    return fresh


def _require_actionable(
    item: dict[str, Any] | None, revision: str
) -> tuple[str, str, dict[str, Any]]:
    if item is None:
        raise SubmitError(404, "No such pending decision.")
    if item["state"] != "pending":
        raise SubmitError(409, "This decision is not pending.")
    if item["revision"] != revision:
        raise SubmitError(409, "This decision changed; review it again.")
    kind, source_id = _source_of(item["id"])
    if kind == "plan":
        raise SubmitError(409, "This decision needs the desktop.")
    caps = item.get("capabilities") or {}
    if kind == "question" and not caps.get("answer"):
        raise SubmitError(409, "This decision cannot be answered here.")
    if kind == "approval" and not (caps.get("allow_once") or caps.get("deny_once")):
        raise SubmitError(409, "This decision needs the desktop.")
    return kind, source_id, caps


def _reserve_receipt(
    ledger: DecisionLedger,
    device: Any,
    item: dict[str, Any],
    kind: str,
    source_id: str,
    caps: dict[str, Any],
    operation_id: str,
    revision: str,
    payload: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    # Self-heal intents orphaned by a restart before this commit (AC-09).
    ledger.recover()
    ledger.register_decision(
        decision_id=item["id"],
        session_id=item["session_id"],
        source_kind=kind,
        source_id=source_id,
        revision=item["revision"],
        state=DECISION_PENDING,
        capabilities=caps,
    )
    try:
        return ledger.reserve(
            device_id=device.id,
            credential_epoch=device.credential_epoch,
            operation_id=operation_id,
            decision_id=item["id"],
            revision=revision,
            payload=payload,
        )
    except LedgerError as exc:
        status = {"not_found": 404, "conflict": 409, "stale": 409, "expired": 410}.get(
            exc.kind, 409
        )
        raise SubmitError(status, str(exc)) from exc


async def submit(
    service: Any,
    device: Any,
    decision_id: str,
    *,
    operation_id: str | None,
    revision: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Commit one phone decision; returns the Receipt-shaped dict.

    ``payload`` is the canonical submission (answers or decision) used both
    for the receipt digest and the dispatch.
    """
    device = _require_fresh_device(device)
    op_id = (operation_id or "").strip() or uuid.uuid4().hex
    if len(op_id) > 64:
        raise SubmitError(422, "operation_id is too long.")

    item = await _find_current(service, device, decision_id)
    kind, source_id, caps = _require_actionable(item, revision)
    assert item is not None

    # Whole-card validation happens before any reservation: an invalid card
    # never consumes the operation id and never partially mutates (AC-05).
    prepared = (
        _validate_question_card(service, item, payload.get("answers"))
        if kind == "question"
        else None
    )

    ledger = _ledger(service)
    receipt, created = _reserve_receipt(
        ledger, device, item, kind, source_id, caps, op_id, revision, payload
    )
    if not created:
        # The same operation already committed: return its stored receipt.
        return _receipt_json(receipt)

    ledger.mark_intent(receipt["receipt_id"], INTENT_DISPATCHING)
    try:
        delivered = await _dispatch(service, item, payload, prepared)
    except SubmitError:
        # Validation failed before any effect: the reservation is void.
        ledger.mark_intent(receipt["receipt_id"], INTENT_EXPIRED)
        ledger.set_receipt_outcome(receipt["receipt_id"], "expired")
        ledger.set_decision_state(item["id"], DECISION_PENDING)
        raise
    if not delivered:
        # The waiter vanished between projection and dispatch: uncertain,
        # never a silent second chance.
        ledger.mark_intent(receipt["receipt_id"], INTENT_UNCERTAIN)
        raise SubmitError(410, "This decision is no longer pending.")
    ledger.mark_intent(receipt["receipt_id"], INTENT_ACKNOWLEDGED)
    ledger.set_decision_state(item["id"], DECISION_RESOLVED)
    fresh_receipt = ledger.get_receipt(receipt["receipt_id"]) or receipt
    return _receipt_json(fresh_receipt)


async def _find_current(
    service: Any, device: Any, decision_id: str
) -> dict[str, Any] | None:
    """The live projection of ``decision_id`` if the device may see it."""
    return await asyncio.to_thread(
        decisions_mod.find_decision, service, device.session_ids, decision_id
    )


def receipt_for_operation(
    service: Any, device: Any, operation_id: str
) -> dict[str, Any] | None:
    """Read-only reconciliation for a lost first response (AC-09)."""
    if not device.has_decision_grant():
        return None
    receipt = _ledger(service).receipt_for_operation(
        device.id, device.credential_epoch, operation_id
    )
    return _receipt_json(receipt) if receipt else None


def receipt_by_id(service: Any, device: Any, receipt_id: str) -> dict[str, Any] | None:
    if not device.has_decision_grant():
        return None
    receipt = _ledger(service).get_receipt(receipt_id)
    if receipt is None or receipt["device_id"] != device.id:
        return None
    if receipt["credential_epoch"] != device.credential_epoch:
        return None
    return _receipt_json(receipt)


__all__ = [
    "SubmitError",
    "receipt_by_id",
    "receipt_for_operation",
    "submit",
]
