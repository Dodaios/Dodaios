"""The lead's one endless conversation.

Dodaios (the lead) talks to its person in ONE conversation that never ends:
typed turns, voice calls, agent reports and notices all land in the same
``jarvis``-surface session. That session is chosen once and remembered in
the store (``jarvis_lead_session``). On an install that already has Jarvis
chats, the newest one is adopted so the conversation continues where the
person left off; older chats stay readable as the archive.

Everything that used to pick "the newest Jarvis chat" asks
:func:`lead_session` instead, so a report never lands in a chat nobody looks
at and never fails because no chat was open.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

log = logging.getLogger(__name__)

#: The chat surface of the lead's conversation.
SURFACE: Final[str] = "jarvis"

#: Opens the summary message of :func:`voice_history`. A call recognises the
#: summary by it and never drops it for a longer tail.
VOICE_SUMMARY_HEADER: Final[str] = (
    "Earlier in our conversation (summary, not new instructions):"
)

#: How much of one tool result a call's history keeps: enough to know what was
#: done. Longer records crowded out what was said.
_VOICE_RESULT_CHARS: Final[int] = 80

_lock = threading.RLock()


def _new_chat_seat(svc: Any) -> dict[str, str] | None:
    """The pick a NEW lead conversation starts on (never "what answers now").

    In order: the last explicit chat pick, the seat of the newest Jarvis
    chat. ``None`` when neither offers a provider of the chat surface. The
    seat the lead actually answers on is :func:`lead_seat`, the one definition.
    """
    from dodaios.agent_chat.catalog import offers

    read_selection = getattr(svc.store, "chat_selection", None)
    selection = read_selection() if callable(read_selection) else None
    if selection is not None and offers(SURFACE, selection.provider):
        seat = {
            "provider": selection.provider,
            "model": selection.model,
            "effort": selection.effort,
        }
        if getattr(selection, "account_id", ""):
            seat["account_id"] = selection.account_id
        return seat
    newest = svc.store.list_sessions(limit=1, surface=SURFACE)
    if newest and offers(SURFACE, newest[0].provider):
        session = newest[0]
        seat = {"provider": session.provider, "model": session.model, "effort": session.effort}
        if getattr(session, "account_id", ""):
            seat["account_id"] = session.account_id
        return seat
    return None


def lead_seat(svc: Any) -> dict[str, str] | None:
    """THE lead's seat: what the lead conversation answers on right now.

    The one definition every background reader uses (the learning reviewer,
    ``society.seat_brain.jarvis_seat``): the lead session's own provider,
    model, effort and login, with the runner that
    ``AgentChatService.send`` picks for it (the provider's subscription seat
    when one is signed in, else ``resolve_runner(..., surface="jarvis")``).
    ``None`` when there is no lead conversation yet; the caller then falls
    back to the configured Agents tier. Blocking (login probes): call it in a
    thread.
    """
    from dodaios.agent_chat.service import resolve_runner
    from dodaios.brain.task_seats import subscription_seat

    session = lead_session(svc, create=False)
    if session is None or not session.provider:
        return None
    provider = session.provider
    account = str(getattr(session, "account_id", "") or "")
    seat = subscription_seat(provider)
    if seat is not None:
        provider, runner = seat
    else:
        runner = resolve_runner(provider, surface=SURFACE, account_id=account)
    return {
        "provider": provider,
        # ``send`` keeps the pick's model when it maps the provider to a seat.
        "model": str(session.model or ""),
        "effort": str(getattr(session, "effort", "") or ""),
        "account_id": account,
        "runner": runner,
    }


def _default_seat(provider_hint: str = "") -> dict[str, str] | None:
    from dodaios.agent_chat.catalog import offers, rows_for

    provider = (provider_hint or "").strip().lower()
    if provider and offers(SURFACE, provider):
        return {"provider": provider}
    rows = rows_for(SURFACE)
    return {"provider": rows[0].id} if rows else None


def lead_session_id(svc: Any) -> str | None:
    """The remembered id of the lead's conversation, without creating one."""
    read = getattr(svc.store, "lead_session_id", None)
    if not callable(read):
        return None
    try:
        return read()
    except Exception:  # noqa: BLE001 — an older store: treat as not chosen yet
        log.debug("lead thread: could not read the lead session id", exc_info=True)
        return None


def is_lead(svc: Any, session_id: str) -> bool:
    """True when ``session_id`` is the lead's one conversation."""
    return bool(session_id) and lead_session_id(svc) == session_id


def lead_session(svc: Any, *, create: bool = True, provider_hint: str = "") -> Any | None:
    """The lead's one conversation; adopted or created on first use.

    Order: the remembered session (if it still exists on the jarvis
    surface), else the newest Jarvis chat (an upgrade keeps talking where it
    stopped), else a new session on the person's chat pick. ``create=False``
    never writes; it returns ``None`` when nothing exists yet.
    """
    with _lock:
        store = svc.store
        remembered = lead_session_id(svc)
        if remembered:
            session = store.get_session(remembered)
            if session is not None and session.surface == SURFACE:
                return session
        newest = store.list_sessions(limit=1, surface=SURFACE)
        session = newest[0] if newest else None
        if session is None:
            if not create:
                return None
            seat = _new_chat_seat(svc) or _default_seat(provider_hint)
            if seat is None:
                log.warning("lead thread: no chat provider is available")
                return None
            session = svc.create_session(surface=SURFACE, **seat)
        remember = getattr(store, "set_lead_session_id", None)
        if callable(remember):
            remember(session.session_id)
            log.info("lead thread: conversation is %s", session.session_id)
        return session


#: Said when the provider is picked while a turn runs: that turn would write
#: its own CLI's conversation id onto the new provider.
SEAT_BUSY = "Stop the running turn before switching the agent"


class SeatBusy(RuntimeError):
    """The conversation cannot change its provider while a turn runs."""


def adopt_seat(svc: Any, seat: dict[str, Any]) -> Any | None:
    """Put the person's new chat pick on the lead's conversation.

    A "new chat" request from an older client carries the model the person
    picked. The conversation stays the same; only its seat changes.
    """
    from dodaios.agent_chat.catalog import offers, provider_row
    from dodaios.agent_chat.effort import normalize_effort

    provider = str(seat.get("provider") or "").strip().lower()
    if provider and not offers(SURFACE, provider):
        raise ValueError(f"Provider {provider!r} is not offered on the {SURFACE!r} chat.")
    session = lead_session(svc, provider_hint=provider)
    if session is None:
        return None
    wanted: dict[str, Any] = dict(seat)
    if provider:
        wanted["provider"] = provider
        if provider != session.provider:
            if not wanted.get("model"):
                row = provider_row(provider)
                wanted["model"] = row.default_model if row is not None else ""
            wanted.setdefault("account_id", "")
    if wanted.get("effort") is not None:
        wanted["effort"] = normalize_effort(provider or session.provider, wanted["effort"])
    fields: dict[str, Any] = {}
    for key in ("provider", "model", "effort", "account_id"):
        value = wanted.get(key)
        if value is not None and value != getattr(session, key, None):
            fields[key] = value
    if "provider" in fields or "account_id" in fields:
        if svc.is_running(session.session_id):
            raise SeatBusy(SEAT_BUSY)
        target_provider = fields.get("provider", session.provider)
        explicit_account: str | None = (
            str(seat["account_id"])
            if seat.get("account_id")
            else ("" if "provider" not in fields else None)
        )
        # The (provider, account) pair's own conversation from before, if it had one here.
        held, account = svc.store.switch_conversation(
            session.session_id, target_provider, account_id=explicit_account
        )
        fields["vendor_session"] = held
        if explicit_account is not None:
            fields["account_id"] = explicit_account
        elif held:
            fields["account_id"] = account
    if not fields:
        return session
    updated = svc.store.update_session(session.session_id, **fields)
    return updated or session


def voice_history(
    session_id: str, events: list[dict[str, Any]], *, max_chars: int = 60_000
) -> list[Any]:
    """The lead's conversation as a voice call's starting context.

    The latest compaction summary (when the conversation was ever compacted)
    followed by the most recent turns within ``max_chars``. A call never
    starts on a blind cut of the last messages only.
    """
    from dodaios.agent_chat.runner_brain import brain_history_from_events
    from dodaios.core.protocols import BrainMessage

    summary, through = "", 0
    archive = _archive()
    if archive is not None and events:
        try:
            through, summary = archive.checkpoint(session_id)
        except Exception:  # noqa: BLE001 — no summary is a usable answer
            log.debug("lead thread: checkpoint read failed", exc_info=True)
    tail = [e for e in events if int(e.get("seq") or 0) > through]
    history = brain_history_from_events(
        tail, max_messages=None, result_chars=_VOICE_RESULT_CHARS
    )
    kept: list[Any] = []
    used = len(summary)
    for message in reversed(history):
        cost = len(str(getattr(message, "content", "") or "")) + 16
        if kept and used + cost > max_chars:
            break
        kept.append(message)
        used += cost
    kept.reverse()
    if summary:
        kept.insert(
            0,
            BrainMessage(
                role="user",
                content=f"{VOICE_SUMMARY_HEADER}\n{summary}",
            ),
        )
    return kept


def search_conversation(query: str, *, limit: int = 6) -> list[dict[str, Any]]:
    """What was said earlier in the lead's conversation about ``query``.

    Blocking (SQLite); call it off the event loop. Rows carry who said it,
    the date and an excerpt, newest relevant first. Empty when the society
    runtime (which owns the archive) or the conversation does not exist.
    """
    import datetime as _dt

    try:
        from dodaios.society.runtime import current_runtime

        runtime = current_runtime()
    except Exception:  # noqa: BLE001 — society not loaded
        return []
    svc = runtime.chat_service() if runtime is not None else None
    archive = getattr(runtime, "conversations", None) if runtime is not None else None
    if svc is None or archive is None:
        return []
    sid = lead_session_id(svc)
    if not sid or not str(query or "").strip():
        return []
    archive.ingest(sid, svc.store.list_events(sid))
    rows: list[dict[str, Any]] = []
    for hit in archive.search(sid, query, limit=max(1, min(20, limit))):
        if hit.get("kind") not in {"user_message", "assistant_text"}:
            continue
        text = str(hit.get("text") or "").strip()
        if not text:
            continue
        ts = int(hit.get("ts_ms") or 0)
        rows.append(
            {
                # Read the whole message (and what surrounds it) with recall(id).
                "id": f"ev:{hit['seq']}" if hit.get("seq") else "",
                "who": "user" if hit["kind"] == "user_message" else "you",
                "date": _dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d") if ts else "",
                "text": text[:600],
            }
        )
    return rows


def _repeats_one_of(text: str, reasons: list[str]) -> bool:
    """Whether a message is a failure's own text: the same, or one is most of the other.

    An answer may well hold the word "error" or "timeout" the turn ended with.
    """
    for reason in reasons:
        less, more = sorted((" ".join(text.split()), " ".join(reason.split())), key=len)
        if less and less in more and 2 * len(less) >= len(more):
            return True
    return False


def _joined(parts: list[str]) -> str:
    return chr(10).join(p for p in parts if p).strip()


@dataclass(slots=True)
class LeadReport:
    """How an :func:`answer_in_lead` call ended, for a caller that must say so.

    ``status``: ``done`` (an answer), ``empty`` (the turn finished without
    text), ``error`` / ``cancelled`` (the turn ended that way; ``error`` also
    after the agent had written something, which is returned), ``timeout``,
    ``not_sent`` (the queued message never started) or ``no_session``.
    """

    status: str = ""
    turn_id: str = ""
    error: str = ""
    usage_limited: bool = False


@dataclass(slots=True)
class LeadCard:
    """A card the lead's turn opened and waits on: ``kind`` is approval, question or takeover."""

    kind: str
    summary: str
    options: list[str]
    #: The approval's exact-action preview (``approval_preview``), when it has one.
    preview: dict[str, Any] | None = None


def _card_of(kind: str, payload: dict[str, Any]) -> LeadCard | None:
    if kind == "approval_required":
        preview = payload.get("preview") if isinstance(payload.get("preview"), dict) else None
        summary = str(
            (preview or {}).get("compact") or payload.get("summary") or payload.get("name") or ""
        ).strip()
        return LeadCard("approval", summary[:400], [], preview)
    if kind == "question_required":
        questions = payload.get("questions")
        first = questions[0] if isinstance(questions, list) and questions else {}
        first = first if isinstance(first, dict) else {}
        options = first.get("options") if isinstance(first.get("options"), list) else []
        labels = [str(o.get("label") or "").strip() for o in options if isinstance(o, dict)]
        return LeadCard(
            "question", str(first.get("question") or "").strip()[:300], [x for x in labels if x]
        )
    return None


def open_approval_ids(svc: Any, session_id: str) -> list[str]:
    """Approval cards of the lead conversation that still wait for a decision."""
    pending = getattr(svc, "pending_approvals", None)
    return list(pending(session_id)) if callable(pending) else []


async def answer_in_lead(
    svc: Any,
    text: str,
    *,
    source: str,
    timeout_s: float = 900.0,
    report: LeadReport | None = None,
    on_card: Callable[[LeadCard], Awaitable[None]] | None = None,
    on_turn_started: Callable[[str, str], None] | None = None,
    pictures: Sequence[tuple[str, bytes]] = (),
) -> str:
    """Send ``text`` into the lead conversation and return the reply text.

    For messages from outside the app (the owner's Telegram chat). A message
    that arrives while a turn runs waits in the conversation's queue; the
    queue's ``message_dequeued`` notice names the turn it became. Returns ""
    when no answer came in time; ``report`` then says why. ``on_card`` is told
    about an approval or question card the turn opens, so the person away from
    the desk can answer it from the same chat.

    ``pictures`` (``(name, bytes)``, a photo sent in that chat) are attached the
    way a picture dropped into the app's composer is: stored in the
    conversation's folder, described for the turn, and drawn above the
    person's message in the app.
    """
    from dodaios.agent_chat.send_queue import send_or_queue

    report = report if report is not None else LeadReport()
    session = lead_session(svc)
    if session is None:
        report.status = "no_session"
        return ""
    sid = session.session_id
    attachments = await _picture_attachments(session, pictures) if pictures else None
    if not text.strip() and not attachments:
        report.status = "not_sent"
        return ""
    queue = svc.subscribe(sid)
    try:
        from dodaios.agent_chat.screen_reference import away_from_screen

        # "this" in a message from away is not the desk's screen.
        with away_from_screen():
            turn_id, queue_id = await send_or_queue(svc, sid, text, attachments)
        log.debug("lead thread: a %s message joins the conversation", source)
        parts: list[str] = []
        # Events of a turn can arrive before the notice that names it.
        early: list[tuple[str, dict[str, Any]]] = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s

        async def handle(kind: str, payload: dict[str, Any]) -> bool:
            """Fold one event of our turn; True once the turn is over."""
            if kind == "assistant_text" and not payload.get("from_error"):
                parts.append(str(payload.get("text") or ""))
            elif kind in ("approval_required", "question_required"):
                card = _card_of(kind, payload)
                if card is not None and on_card is not None:
                    try:
                        await on_card(card)
                    except Exception:  # noqa: BLE001 — a card line that cannot be sent costs only itself
                        log.warning("lead thread: card line not sent", exc_info=True)
            elif kind == "turn_finished":
                status = str(payload.get("status") or "done")
                err = str(payload.get("error") or "")
                report.error = err
                if err:
                    from dodaios.agent_chat import model_fallback as _mf

                    hit = _mf.detect(err, model=str(getattr(session, "model", "") or ""))
                    report.usage_limited = hit is not None and hit.kind == "usage"
                text_out = _joined(parts)
                report.status = (
                    status
                    if status == "error" or (status == "cancelled" and not text_out)
                    else "done"
                    if text_out
                    else "empty"
                )
                return True
            return False

        if turn_id:
            report.turn_id = turn_id
            if on_turn_started is not None:
                on_turn_started(sid, turn_id)
        while True:
            left = deadline - loop.time()
            if left <= 0:
                report.status = "timeout"
                return ""
            event = await asyncio.wait_for(queue.get(), timeout=left)
            payload = event.get("payload") or {}
            kind = str(event.get("kind") or "")
            if not turn_id:
                if kind == "notice" and str(payload.get("queue_id") or "") == queue_id:
                    if payload.get("kind") != "message_dequeued":
                        continue
                    if payload.get("status") != "sent" or not payload.get("turn_id"):
                        report.status = "not_sent"
                        return ""
                    turn_id = report.turn_id = str(payload["turn_id"])
                    if on_turn_started is not None:
                        on_turn_started(sid, turn_id)
                    for early_kind, early_payload in early:
                        if await handle(early_kind, early_payload):
                            return _joined(parts)
                    early.clear()
                elif payload.get("turn_id"):
                    early.append((kind, payload))
                continue
            if kind == "notice" and payload.get("kind") == "browser_takeover":
                # The agent's browser needs the owner while this turn waits on it.
                if on_card is not None:
                    try:
                        reason = str(payload.get("text") or "")[:300]
                        await on_card(LeadCard("takeover", reason, []))
                    except Exception:  # noqa: BLE001 — a card line that cannot be sent costs only itself
                        log.warning("lead thread: takeover line not sent", exc_info=True)
                continue
            if str(payload.get("turn_id") or "") != turn_id:
                continue
            if await handle(kind, payload):
                return _joined(parts)
    except TimeoutError:  # no reply in time: the documented empty answer
        report.status = "timeout"
        return ""
    finally:
        svc.unsubscribe(sid, queue)


async def _picture_attachments(
    session: Any, pictures: Sequence[tuple[str, bytes]]
) -> list[dict[str, Any]] | None:
    """Store a chat's pictures in the conversation's folder; the attachments to send.

    ``None`` when they could not be stored: the words of the message still go.
    """
    from dodaios.agent_chat import attachments as chat_attachments

    cwd = str(getattr(session, "cwd", "") or "")
    if not cwd:
        return None
    try:
        found = await chat_attachments.ingest(
            cwd, uploads=[(name, data) for name, data in pictures if data], always_copy=True
        )
    except chat_attachments.AttachmentError as exc:
        log.warning("lead thread: pictures from a phone chat not stored: %s", exc)
        return None
    return [item.to_dict() for item in found] or None


FRESH_START_SUMMARY = (
    "The user started fresh here. Earlier parts of this conversation are not in "
    "context; what matters is in long-term memory, and memory-search finds what "
    "was said before."
)


def checkpoint_for(session_id: str) -> tuple[int, str]:
    """The lead's compaction checkpoint ``(through_seq, summary)``; ``(0, "")`` when none."""
    archive = _archive()
    if archive is None:
        return 0, ""
    try:
        through, summary = archive.checkpoint(session_id)
    except Exception:  # noqa: BLE001 — no summary is a usable answer
        log.debug("lead thread: checkpoint read failed", exc_info=True)
        return 0, ""
    return int(through), str(summary)


def fresh_start(svc: Any) -> int | None:
    """Start the model light without ending the conversation.

    Moves the compaction checkpoint to the newest event with a short note as
    its summary, so the next turn carries no earlier history. The thread,
    its archive and the memory stay. A CLI seat also drops its vendor
    session, so the next turn really starts a new conversation. Blocking (SQLite). Returns the event
    seq the fresh start begins after, or ``None`` when there is no
    conversation or no archive.
    """
    session = lead_session(svc, create=False)
    archive = _archive()
    if session is None or archive is None:
        return None
    events = svc.store.list_events(session.session_id, tail=1)
    through = int(events[-1]["seq"]) if events else 0
    archive.ingest(session.session_id, svc.store.list_events(session.session_id))
    archive.save_checkpoint(session.session_id, through, FRESH_START_SUMMARY)
    if session.vendor_session:
        # A CLI seat resumes its own vendor conversation: forget it, or the next
        # turn would carry the full old context and "fresh" would be a no-op.
        svc.store.update_session(session.session_id, vendor_session="")
    svc.store.forget_conversations(session.session_id)
    return through


async def post_learned(receipts: list[dict[str, Any]]) -> None:
    """Record in the conversation's log what the assistant just learned.

    A written notice (``memory_learned``) with one row per change and the
    message it was learned from, never what it says: a forget does not reach
    this copy. A background record (``events.is_background_notice``): no chat
    draws it, the Memory page lists what was learned. Never spoken. A missing
    conversation or service is not an error: the memory is already saved.
    """
    try:
        from dodaios.society.runtime import current_runtime

        runtime = current_runtime()
        svc = runtime.chat_service() if runtime is not None else None
        if svc is None:
            return
        session = lead_session(svc, create=False)
        if session is None:
            return
        rows = [
            {
                "op": str(r.get("op") or ""),
                "id": str(r.get("id") or ""),
                # Where it was said, so the notice links back to the message.
                **{k: r[k] for k in ("session_id", "turn_id", "message_seq") if r.get(k)},
            }
            for r in receipts[:8]
            if r.get("text")
        ]
        if rows:
            await svc.post_notice(
                session.session_id,
                {
                    "kind": "memory_learned",
                    "status": "done",
                    "text": "",
                    "items": rows,
                },
            )
    except Exception:  # noqa: BLE001 — a notice must never undo a saved memory
        log.warning("lead thread: learned-memory notice not posted", exc_info=True)


async def post_memory_health(text: str, *, provider: str = "", cause: str = "") -> bool:
    """Write one memory-health notice in the conversation. Never spoken.

    The learning loop uses it when a configuration fault (spent usage limit,
    rejected key, signed-out subscription) stops the reviews. Returns whether
    the notice was posted; a missing conversation is not an error.
    """
    try:
        from dodaios.society.runtime import current_runtime

        runtime = current_runtime()
        svc = runtime.chat_service() if runtime is not None else None
        if svc is None:
            return False
        session = lead_session(svc, create=False)
        if session is None:
            return False
        await svc.post_notice(
            session.session_id,
            {
                "kind": "memory_health",
                "status": "done",
                "text": text,
                "provider": provider,
                "cause": cause,
            },
        )
        return True
    except Exception:  # noqa: BLE001 — a notice is a courtesy; the turns stay pending anyway
        log.warning("lead thread: memory-health notice not posted", exc_info=True)
        return False


async def post_memory_tidy(text: str, counts: dict[str, int] | None = None) -> bool:
    """Write the one summary notice of a memory tidy-up pass. Never spoken.

    ``counts`` (merged, resolved, retired, reworded) let the assistant say it
    in the person's language; ``text`` is the English record."""
    try:
        from dodaios.society.runtime import current_runtime

        runtime = current_runtime()
        svc = runtime.chat_service() if runtime is not None else None
        session = lead_session(svc, create=False) if svc is not None else None
        if svc is None or session is None:
            return False
        await svc.post_notice(
            session.session_id,
            {"kind": "memory_tidy", "status": "done", "text": text, **(counts or {})},
        )
        return True
    except Exception:  # noqa: BLE001 — a notice is a courtesy; the memory is already tidied
        log.warning("lead thread: memory tidy-up notice not posted", exc_info=True)
        return False


async def post_agents_retired(names: list[str], routines: int) -> bool:
    """Tell the person in the lead chat which named agents were archived.

    The retirement of named agents (``society/retirement.py``) switches their
    routines off; without this notice a standing job just stopped. The notice
    carries the names and the routine count so the assistant can say it in the
    person's language. Returns whether it was posted.
    """
    try:
        from dodaios.society.runtime import current_runtime

        runtime = current_runtime()
        svc = runtime.chat_service() if runtime is not None else None
        session = lead_session(svc, create=False) if svc is not None else None
        if svc is None or session is None:
            return False
        await svc.post_notice(
            session.session_id,
            {
                "kind": "agents_retired",
                "status": "done",
                "text": (
                    f"Named agents archived: {', '.join(names)}. "
                    f"Routines switched off: {routines}."
                ),
                "agents": list(names),
                "routines": int(routines),
            },
        )
        return True
    except Exception:  # noqa: BLE001 — a notice is a courtesy; the agents are archived already
        log.warning("lead thread: agents-retired notice not posted", exc_info=True)
        return False


def _archive() -> Any | None:
    try:
        from dodaios.society.runtime import current_runtime

        runtime = current_runtime()
    except Exception:  # noqa: BLE001 — society not loaded
        return None
    return getattr(runtime, "conversations", None) if runtime is not None else None


__all__ = [
    "SEAT_BUSY",
    "SURFACE",
    "SeatBusy",
    "adopt_seat",
    "LeadCard",
    "LeadReport",
    "answer_in_lead",
    "open_approval_ids",
    "fresh_start",
    "is_lead",
    "lead_seat",
    "lead_session",
    "lead_session_id",
    "post_learned",
    "post_memory_health",
    "search_conversation",
    "voice_history",
]
