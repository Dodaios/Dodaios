"""Deliver rich interactive cards (Connect cards, outbound Draft cards) from a voice call to chat.

During a live voice call there is no running typed chat turn, yet the person
still benefits from seeing rich answers, visuals, Connect cards, and editable
outbound Draft cards (such as email drafts) right inside the conversation the
call belongs to — while Dodaios tells them aloud that it sent them to the chat.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any, Final
from uuid import UUID, uuid4

from dodaios.core.voice_tool_context import (
    SPOKEN_DELIVERY_FAILED_HINT,
    SPOKEN_MESSAGE_HINT,
    SPOKEN_VISUAL_HINT,
    VOICE_REF_PREFIX,
    has_visual_markup,
    register_voice_card_handlers,
    resolve_voice_call_id,
    split_draft_fence,
    voice_tool_request,
)

log = logging.getLogger(__name__)

VOICE_CARD_TURN_PREFIX: Final[str] = "voice-card:"
VOICE_DRAFT_TURN_PREFIX: Final[str] = "voice-draft:"

#: Outbound preview classes that belong in an inline Draft Card during a call.
VOICE_DRAFT_CLASSES: Final[frozenset[str]] = frozenset(
    {"mail", "message", "social", "calendar", "share", "call"}
)

#: Max remembered voice-card cross-references (FIFO eviction).
_MAX_LINKS: Final[int] = 128

#: trace_id -> (chat_id, turn_id, draft_id) for voice confirmations mirrored to a chat draft card.
_DRAFT_BY_TRACE: OrderedDict[UUID, tuple[str, str, str]] = OrderedDict()
#: draft_id -> trace_id so resolving a chat draft card cancels any pending voice confirmation.
_TRACE_BY_DRAFT: OrderedDict[str, UUID] = OrderedDict()
#: (chat_id, request_id) -> (call_id, spoken_request) for voice-opened Connect cards.
_CONNECT_CONTEXT: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()


def _remember_bounded(store: OrderedDict[Any, Any], key: Any, value: Any) -> None:
    store[key] = value
    store.move_to_end(key)
    while len(store) > _MAX_LINKS:
        store.popitem(last=False)


def chat_service() -> Any | None:
    """Locate the live ``AgentChatService`` without importing UI globals at module load."""
    from dodaios.core.runtime_refs import get_web_app

    app = get_web_app()
    svc = getattr(getattr(app, "state", None), "agent_chat", None)
    if svc is not None:
        return svc
    try:
        from dodaios.society.runtime import current_runtime

        rt = current_runtime()
        if rt is not None and callable(getattr(rt, "chat_service", None)):
            return rt.chat_service()
    except (ImportError, RuntimeError) as exc:
        log.debug("voice chat cards: runtime lookup unavailable: %s", exc)
    return None


def resolve_voice_chat(
    call_id: str, *, service: Any | None = None
) -> tuple[Any, str] | tuple[None, str]:
    """Return ``(service, chat_id)`` for ``call_id`` and pin it when newly resolved."""
    svc = service if service is not None else chat_service()
    if svc is None or not call_id:
        return None, ""
    if getattr(svc, "voice_session_continued", None):
        return None, ""
    pinned = getattr(svc, "voice_call_chat", lambda _c: None)(call_id)
    if pinned:
        pinned_session = svc.store.get_session(pinned)
        if pinned_session is not None and getattr(pinned_session, "surface", "") == "jarvis":
            return svc, str(pinned)
    bound = getattr(svc, "voice_chat_id", None)
    if bound:
        session = svc.store.get_session(bound)
        if session is not None and getattr(session, "surface", "") == "jarvis":
            _pin_call(svc, call_id, session.session_id)
            return svc, str(session.session_id)
    try:
        from dodaios.agent_chat.lead import lead_session

        lead = lead_session(svc)
    except (ImportError, RuntimeError, ValueError) as exc:
        log.debug("voice chat cards: lead session unavailable: %s", exc)
        lead = None
    if lead is None:
        return None, ""
    _pin_call(svc, call_id, lead.session_id)
    return svc, str(lead.session_id)


def _pin_call(svc: Any, call_id: str, session_id: str) -> None:
    pin = getattr(svc, "pin_voice_call", None)
    if callable(pin):
        pin(call_id, session_id)


def _assistant_asker(svc: Any, session_id: str) -> str:
    try:
        session = svc.store.get_session(session_id)
        if getattr(session, "surface", "") == "jarvis":
            name_fn = getattr(svc, "_assistant_name", None)
            return str(name_fn() or "") if callable(name_fn) else ""
    except (AttributeError, RuntimeError, ValueError) as exc:
        log.debug("voice chat cards: assistant name unavailable for %s: %s", session_id, exc)
    return ""


async def post_voice_connect_card(
    call_id: str,
    *,
    target_id: str,
    kind: str = "plugin",
    reason: str = "",
    service: Any | None = None,
) -> dict[str, Any]:
    """Open an interactive Connect card for a plugin or CLI in the call's chat."""
    from dodaios.agent_chat.credential_requests import (
        CLI,
        PLUGIN,
        CredentialSpec,
        TooManyCredentialRequests,
    )
    from dodaios.society.connect_tool import connect_save, resolve_target

    raw = str(target_id or "").strip()
    if not raw:
        return {"ok": False, "status": "invalid", "error": "target_id is required."}
    req_kind = CLI if str(kind or "").strip().lower() == CLI else PLUGIN
    target = await asyncio.to_thread(resolve_target, req_kind, raw)
    if target is None and req_kind == PLUGIN:
        target = await asyncio.to_thread(resolve_target, CLI, raw)
    if target is None:
        return {"ok": False, "status": "unknown", "error": f"No plugin or CLI named '{raw}' found."}
    if target.connected is True:
        return {
            "ok": True,
            "shown": False,
            "in_chat": False,
            "status": "connected",
            "kind": target.kind,
            "id": target.id,
            "label": target.label,
            "already_connected": True,
            "spoken_hint": f"{target.label} is already connected.",
        }
    svc, chat_id = resolve_voice_chat(call_id, service=service)
    if svc is None or not chat_id or not callable(getattr(svc, "open_credential_request", None)):
        return {"ok": False, "status": "no_chat", "error": "No chat is connected to this call."}
    spec = CredentialSpec.build(target.id, target.label, reason, kind=target.kind)
    turn_id = f"{VOICE_CARD_TURN_PREFIX}{uuid4().hex[:12]}"
    try:
        request_id = await svc.open_credential_request(
            chat_id,
            spec,
            connect_save(target.kind, target.id),
            asker=_assistant_asker(svc, chat_id),
            renew=True,
            turn_id=turn_id,
        )
    except (TooManyCredentialRequests, RuntimeError) as exc:
        log.debug("voice chat cards: connect request rejected for %s: %s", target.id, exc)
        return {"ok": False, "status": "busy", "error": str(exc)}
    spoken_req = str(voice_tool_request.get() or "").strip()
    _remember_bounded(_CONNECT_CONTEXT, (chat_id, request_id), (call_id, spoken_req))
    return {
        "ok": True,
        "shown": True,
        "in_chat": True,
        "card_kind": "connect",
        "status": "connect_card",
        "kind": target.kind,
        "id": target.id,
        "label": target.label,
        "request_id": request_id,
        "spoken_hint": (
            f"A Connect card for {target.label} has been sent to the user's chat. "
            f"Tell the user aloud in one short sentence that you sent a Connect card "
            f"for {target.label} to the chat so they can press Connect there."
        ),
    }


def voice_connect_request_text(chat_id: str, request_id: str) -> str:
    """Return the spoken user words associated with a voice-opened Connect card, if any."""
    entry = _CONNECT_CONTEXT.get((chat_id, request_id))
    return entry[1] if entry is not None else ""


def voice_connect_call_id(chat_id: str, request_id: str) -> str:
    """Return the voice call ID that opened ``request_id``, or ``""``."""
    entry = _CONNECT_CONTEXT.get((chat_id, request_id))
    return entry[0] if entry is not None else ""


async def notify_voice_connected(chat_id: str, request_id: str, label: str) -> bool:
    """If the call that opened a Connect card is still active, tell it the service connected."""
    entry = _CONNECT_CONTEXT.pop((chat_id, request_id), None)
    if entry is None:
        return False
    call_id, _req = entry
    if not call_id:
        return False
    try:
        from dodaios.live import runtime as live_runtime

        for session in live_runtime.active():
            if getattr(session, "session_id", "") != call_id:
                continue
            deliver = getattr(session, "deliver_announcement", None)
            if callable(deliver):
                await live_runtime.on_session_loop(
                    session,
                    deliver,
                    text=f"{label} is now connected and ready to use.",
                )
                return True
    except (ImportError, RuntimeError) as exc:
        log.debug("voice chat cards: live connect announcement skipped: %s", exc)
    return False


def _load_draft_cards_module() -> Any | None:
    try:
        from dodaios.agent_chat import draft_cards

        return draft_cards
    except ImportError as exc:
        log.debug("voice chat cards: draft_cards unavailable: %s", exc)
        return None


def parse_draft_payload(payload: Mapping[str, Any]) -> Any | None:
    """Parse a structured draft mapping into a ``DraftSpec`` when ``draft_cards`` is present."""
    mod = _load_draft_cards_module()
    if mod is None or not isinstance(payload, Mapping):
        return None
    fenced = f"```jarvis-draft\n{json.dumps(dict(payload), ensure_ascii=False)}\n```"
    return mod.parse_draft_block(fenced)


def _format_fallback_draft_markdown(
    payload: Mapping[str, Any], *, title: str = "", intro: str = ""
) -> str:
    """Clean Markdown draft card fallback when ``draft_cards`` is unavailable."""
    lines: list[str] = []
    heading = title.strip() or str(payload.get("subject") or payload.get("title") or "Draft")
    lines.append(f"**{heading}**")
    if intro.strip():
        lines.append(intro.strip())
    meta_keys = (
        ("To", payload.get("to") or payload.get("attendees") or payload.get("channel_target")),
        ("CC", payload.get("cc")),
        ("Channel", payload.get("channel")),
        ("Subject", payload.get("subject")),
    )
    meta = [f"- **{k}:** {v}" for k, v in meta_keys if v]
    if meta:
        lines.append("\n".join(meta))
    body = str(
        payload.get("body")
        or payload.get("text")
        or payload.get("message")
        or payload.get("description")
        or ""
    ).strip()
    if body:
        lines.append(body)
    return "\n\n".join(lines)


def _draft_spoken_hint(kind: str, channel: str, *, also_confirmable: bool = False) -> str:
    label = "email draft" if kind == "mail" else f"{kind} draft"
    chan_note = f" ({channel})" if channel else ""
    base = (
        f"An editable {label}{chan_note} card has been sent to the user's chat. "
        "Tell the user aloud in one short, natural sentence that you sent the draft to "
        "the chat so they can review, edit, save as draft, or send it there."
    )
    if also_confirmable:
        return (
            base
            + " They can also confirm aloud if they want it sent as-is."
            + " Do not claim it was already sent."
        )
    return base + " Do not claim it was already sent."


async def post_voice_draft_card(
    call_id: str,
    payload: Mapping[str, Any],
    *,
    title: str = "",
    intro: str = "",
    service: Any | None = None,
    linked_trace_id: UUID | None = None,
    also_confirmable: bool = False,
) -> dict[str, Any]:
    """Post an inline editable Outbound Draft Card into the call's chat."""
    svc, chat_id = resolve_voice_chat(call_id, service=service)
    if svc is None or not chat_id:
        return {"ok": False, "status": "no_chat", "error": "No chat is connected to this call."}
    mod = _load_draft_cards_module()
    spec = parse_draft_payload(payload) if mod is not None else None
    if mod is None or spec is None:
        if mod is not None:
            return {
                "ok": False,
                "status": "invalid_draft",
                "error": "Draft needs a valid kind/channel and content (e.g. to, subject, body).",
            }
        md = _format_fallback_draft_markdown(payload, title=title, intro=intro)
        await svc.post_notice(chat_id, {"kind": "call_message", "text": md})
        kind = str(payload.get("kind") or "mail")
        channel = str(payload.get("channel") or "")
        return {
            "ok": True,
            "shown": True,
            "in_chat": True,
            "card_kind": "draft",
            "status": "draft_in_chat",
            "kind": kind,
            "channel": channel,
            "spoken_hint": _draft_spoken_hint(kind, channel, also_confirmable=also_confirmable),
        }
    return await _emit_standalone_draft_card(
        svc,
        chat_id,
        mod,
        spec,
        title=title,
        intro=intro,
        linked_trace_id=linked_trace_id,
        also_confirmable=also_confirmable,
    )


async def _emit_standalone_draft_card(
    svc: Any,
    chat_id: str,
    draft_mod: Any,
    spec: Any,
    *,
    title: str,
    intro: str,
    linked_trace_id: UUID | None,
    also_confirmable: bool,
) -> dict[str, Any]:
    from dodaios.agent_chat.events import make_event

    session = svc.store.get_session(chat_id)
    turn_id = f"{VOICE_DRAFT_TURN_PREFIX}{uuid4().hex[:12]}"
    draft_id = uuid4().hex
    existing_events = await asyncio.to_thread(svc.store.list_events, chat_id, tail=200)
    for prior_id in draft_mod.open_draft_ids(existing_events):
        await svc._emit(  # noqa: SLF001 — internal service emitter for call cards
            chat_id,
            make_event(
                "draft_resolved",
                {"turn_id": turn_id, "draft_id": prior_id, "decision": "superseded"},
            ),
        )
    await svc._emit(  # noqa: SLF001
        chat_id,
        make_event(
            "turn_started",
            {
                "turn_id": turn_id,
                "provider": getattr(session, "provider", "") or "",
                "model": getattr(session, "model", "") or "",
                "effort": "",
                "runner": "voice",
                "surface": getattr(session, "surface", "jarvis") or "jarvis",
            },
        ),
    )
    lead_note = _compose_draft_note(title, intro)
    if lead_note:
        await svc._emit(  # noqa: SLF001
            chat_id,
            make_event(
                "assistant_text",
                {"turn_id": turn_id, "message_id": uuid4().hex, "text": lead_note},
            ),
        )
    await svc._emit(chat_id, make_event("draft_required", spec.to_event_payload(turn_id, draft_id)))  # noqa: SLF001
    await svc._emit(  # noqa: SLF001
        chat_id,
        make_event(
            "turn_finished",
            {"turn_id": turn_id, "status": "done", "duration_ms": 0, "usage": {}, "error": None},
        ),
    )
    if linked_trace_id is not None:
        _remember_bounded(_DRAFT_BY_TRACE, linked_trace_id, (chat_id, turn_id, draft_id))
        _remember_bounded(_TRACE_BY_DRAFT, draft_id, linked_trace_id)
    return {
        "ok": True,
        "shown": True,
        "in_chat": True,
        "card_kind": "draft",
        "status": "draft_in_chat",
        "draft_id": draft_id,
        "kind": spec.kind,
        "channel": spec.channel,
        "summary": spec.summary,
        "spoken_hint": _draft_spoken_hint(
            spec.kind, spec.channel, also_confirmable=also_confirmable
        ),
    }


def _compose_draft_note(title: str, intro: str) -> str:
    heading = title.strip()
    body = intro.strip()
    if heading and body:
        return f"**{heading}**\n\n{body}"
    return body or (f"**{heading}**" if heading else "")


def draft_payload_from_tool_call(tool_name: str, args: Mapping[str, Any]) -> dict[str, Any] | None:
    """Turn an outbound send tool call into a Draft Card payload, or ``None`` if not outbound."""
    try:
        from dodaios.agent_chat.approval_preview import build_preview
        from dodaios.trust.hard_limits import bare_tool
    except ImportError as exc:
        log.debug("voice chat cards: preview builder unavailable: %s", exc)
        return None
    raw_args = dict(args or {})
    preview = build_preview(tool_name, raw_args)
    if not isinstance(preview, dict):
        return None
    cls = str(preview.get("class") or "")
    if cls not in VOICE_DRAFT_CLASSES:
        return None
    bare = bare_tool(tool_name)
    raw_draft = preview.get("draft")
    draft_meta: dict[str, Any] = raw_draft if isinstance(raw_draft, dict) else {}
    channel = str(draft_meta.get("channel") or bare or cls)
    payload: dict[str, Any] = {"kind": cls, "channel": channel}
    for key in (
        "from", "to", "cc", "bcc", "subject", "body", "text", "message", "title",
        "summary", "start", "end", "attendees", "guests", "location", "description",
        "file", "file_name", "path", "email", "role", "contact", "phone",
        "reply_quote", "thread_id", "thread_ts", "in_reply_to", "references", "attachments",
    ):
        if key in raw_args and raw_args[key] not in (None, ""):
            payload[key] = raw_args[key]
    if "channel" in raw_args and cls == "message":
        payload["channel_target"] = raw_args["channel"]
    return payload


async def mirror_outbound_confirm_to_chat(
    tool_name: str,
    args: Mapping[str, Any],
    config: Mapping[str, Any] | None,
    *,
    trace_id: UUID | None = None,
    also_confirmable: bool = True,
    service: Any | None = None,
) -> dict[str, Any] | None:
    """When a voice call proposes a gated outbound send, show its editable Draft Card in chat."""
    call_id = resolve_voice_call_id(config)
    if not call_id:
        return None
    payload = draft_payload_from_tool_call(tool_name, args)
    if payload is None:
        return None
    try:
        outcome = await post_voice_draft_card(
            call_id,
            payload,
            service=service,
            linked_trace_id=trace_id,
            also_confirmable=also_confirmable,
        )
    except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
        log.warning("voice chat cards: outbound draft mirror failed for %s: %s", tool_name, exc)
        return None
    return outcome if outcome.get("ok") else None


def has_linked_voice_confirm(draft_id: str) -> bool:
    """True when ``draft_id`` is linked to an unsettled two-turn voice confirmation."""
    return bool(draft_id) and draft_id in _TRACE_BY_DRAFT


async def cancel_linked_voice_confirm(draft_id: str) -> bool:
    """Cancel a pending two-turn voice confirmation when its chat Draft Card was resolved."""
    trace_id = _TRACE_BY_DRAFT.pop(draft_id, None)
    if trace_id is None:
        return False
    _DRAFT_BY_TRACE.pop(trace_id, None)
    try:
        from dodaios.core.runtime_refs import get_supervisor_tool_gateway

        gateway = get_supervisor_tool_gateway()
        if gateway is not None and callable(getattr(gateway, "cancel_pending", None)):
            return bool(await gateway.cancel_pending(trace_id, reason="resolved_in_chat"))
    except (ImportError, RuntimeError) as exc:
        log.debug("voice chat cards: could not cancel linked voice confirm %s: %s", trace_id, exc)
    return False


async def resolve_linked_voice_draft(
    trace_id: UUID,
    decision: str,
    *,
    url: str = "",
    service: Any | None = None,
) -> bool:
    """Update a voice-mirrored Draft Card in chat once confirmed or cancelled aloud."""
    entry = _DRAFT_BY_TRACE.pop(trace_id, None)
    if entry is None:
        return False
    chat_id, turn_id, draft_id = entry
    _TRACE_BY_DRAFT.pop(draft_id, None)
    svc = service if service is not None else chat_service()
    if svc is None:
        return False
    from dodaios.agent_chat.events import make_event

    payload: dict[str, Any] = {
        "turn_id": turn_id,
        "draft_id": draft_id,
        "decision": decision,
    }
    if url:
        payload["url"] = url
    try:
        await svc._emit(chat_id, make_event("draft_resolved", payload))  # noqa: SLF001
        return True
    except (RuntimeError, ValueError) as exc:
        log.debug("voice chat cards: could not resolve linked draft %s: %s", draft_id, exc)
        return False


async def post_voice_markdown(
    call_id: str,
    *,
    title: str = "",
    markdown: str = "",
    delivery_id: str = "",
    service: Any | None = None,
) -> dict[str, Any]:
    """Deliver a Markdown message or clickable link directly into the call's active chat."""
    body_md = str(markdown or "").strip()
    heading = " ".join(str(title or "").split())
    if not body_md:
        return {
            "ok": False,
            "shown": False,
            "in_chat": False,
            "status": "invalid",
            "error": "markdown is missing",
            "spoken_hint": SPOKEN_DELIVERY_FAILED_HINT,
        }
    svc, chat_id = resolve_voice_chat(call_id, service=service)
    if svc is None or not chat_id:
        return {
            "ok": False,
            "shown": False,
            "in_chat": False,
            "status": "no_chat",
            "error": "No active chat is connected to this call.",
            "spoken_hint": SPOKEN_DELIVERY_FAILED_HINT,
        }
    visual = has_visual_markup(body_md)
    card_kind = "visual" if visual else "message"
    spoken_hint = SPOKEN_VISUAL_HINT if visual else SPOKEN_MESSAGE_HINT
    body = f"**{heading}**\n\n{body_md}" if heading else body_md
    claimed = False
    if delivery_id:
        claimed = bool(svc.store.claim_voice_turn(delivery_id, chat_id))
        if not claimed:
            return {
                "ok": True,
                "shown": True,
                "in_chat": True,
                "chat_id": chat_id,
                "card_kind": card_kind,
                "duplicate": True,
                "spoken_hint": spoken_hint,
            }
    try:
        await svc.post_notice(chat_id, {"kind": "call_message", "text": body})
    except BaseException as exc:  # broad-except: release claim on failure or cancellation
        if claimed:
            svc.store.release_voice_turn(delivery_id)
        if isinstance(exc, Exception):
            log.warning("voice chat cards: markdown delivery to %s failed: %s", chat_id, exc)
            return {
                "ok": False,
                "shown": False,
                "in_chat": False,
                "chat_id": chat_id,
                "status": "delivery_failed",
                "error": str(exc) or type(exc).__name__,
                "spoken_hint": SPOKEN_DELIVERY_FAILED_HINT,
            }
        raise
    return {
        "ok": True,
        "shown": True,
        "in_chat": True,
        "chat_id": chat_id,
        "card_kind": card_kind,
        "spoken_hint": spoken_hint,
    }


def register_handlers() -> None:
    """Wire voice Connect/Draft/Markdown chat handlers into ``dodaios.core.voice_tool_context``."""
    register_voice_card_handlers(
        connect=post_voice_connect_card,
        draft=post_voice_draft_card,
        markdown=post_voice_markdown,
    )


register_handlers()


__all__ = [
    "SPOKEN_DELIVERY_FAILED_HINT",
    "SPOKEN_MESSAGE_HINT",
    "SPOKEN_VISUAL_HINT",
    "VOICE_CARD_TURN_PREFIX",
    "VOICE_DRAFT_CLASSES",
    "VOICE_DRAFT_TURN_PREFIX",
    "VOICE_REF_PREFIX",
    "cancel_linked_voice_confirm",
    "chat_service",
    "draft_payload_from_tool_call",
    "has_linked_voice_confirm",
    "has_visual_markup",
    "mirror_outbound_confirm_to_chat",
    "notify_voice_connected",
    "parse_draft_payload",
    "post_voice_connect_card",
    "post_voice_draft_card",
    "post_voice_markdown",
    "register_handlers",
    "resolve_linked_voice_draft",
    "resolve_voice_call_id",
    "resolve_voice_chat",
    "split_draft_fence",
    "voice_connect_call_id",
    "voice_connect_request_text",
]
