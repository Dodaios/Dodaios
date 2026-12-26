"""Voice-to-chat coding-agent link delivery and honest spoken-acknowledgment guard.

During a live voice call, writing a markdown link such as
``[Build check](thread:0930e642c3744c55bd02a1c3d41c6460)`` in the
reasoning backend's text response only reaches the speaking model — it does
not create a chat item. This module:

1. Extracts clickable ``[label](thread:<id>)`` links embedded in a voice
   delegation reply and delivers any undelivered ones to the active chat via
   the verified ``dispatch_voice_markdown`` path (plus ``session.show_content``
   so the live call record and stage stay in sync without duplicating).
2. Strips raw ``(thread:<id>)`` URL syntax from spoken text so the speaker
   reads the human label instead of internal IDs.
3. Ensures spoken acknowledgments reflect real delivery: if delivery failed or
   nothing was delivered to chat in this turn, false "I sent it to the chat"
   claims are stripped and the speaking model receives an explicit host note
   forbidding false delivery acknowledgments.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Final

from dodaios.core.voice_tool_context import dispatch_voice_markdown

log = logging.getLogger(__name__)

#: Markdown link pointing at a coding-agent thread (full session id or short code).
THREAD_LINK_RE: Final[re.Pattern[str]] = re.compile(
    r"\[([^\[\]\n]{1,200})\]\(thread:#?([0-9A-Za-z-]{4,64})\)"
)

#: Negation cues that indicate the speaker is honestly saying delivery did NOT happen.
_NEGATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:nicht|kein(?:e[nmrs]?)?|konnte\s+nicht|fehlgeschlagen|not|couldn'?t|"  # i18n-allow
    r"could\s+not|failed|unable|didn'?t|did\s+not|cannot|can'?t|never|no\s+se\s+pudo)\b",
    re.IGNORECASE,
)

#: Affirmative claims that a link/message/card was sent to the chat (DE / EN).
_CHAT_DELIVERY_CLAIM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"\b(?:ich\s+habe|hab(?:e)?|wir\s+haben)\b[^.!?\n;]{0,90}"  # i18n-allow
    r"\b(?:im\s+chat|in\s+den\s+chat)\b"  # i18n-allow
    r"[^.!?\n;]{0,90}\b(?:geschickt|gesendet|gepostet|gestellt|gelegt|abgelegt)\b"  # i18n-allow
    r"|\b(?:im\s+chat|in\s+den\s+chat)\b[^.!?\n;]{0,70}"  # i18n-allow
    r"\b(?:geschickt|gesendet|gepostet)\b"  # i18n-allow
    r"|\b(?:der\s+)?(?:direkte[nr]?\s+)?link\b[^.!?\n;]{0,40}"  # i18n-allow
    r"\b(?:ist|liegt|steht)\b[^.!?\n;]{0,30}\bim\s+chat\b"  # i18n-allow
    r"|\b(?:i(?:'ve|\s+have)?|we(?:'ve|\s+have)?)\s+(?:(?:just|already|also)\s+)?"
    r"(?:sent|posted|put|dropped|shared)\b[^.!?\n;]{0,90}\b(?:in|to)\s+(?:the\s+|your\s+)?chat\b"
    r"|\b(?:sent|posted)\b[^.!?\n;]{0,60}\b(?:link|thread|message|card)\b"
    r"[^.!?\n;]{0,40}\b(?:in|to)\s+(?:the\s+|your\s+)?chat\b"
    r"|\b(?:the\s+)?(?:direct\s+)?link\s+is\s+(?:now\s+)?(?:in|posted\s+in)\s+(?:the\s+|your\s+)?chat\b"
    r")",
    re.IGNORECASE,
)

_CLAUSE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?;])\s+")


@dataclass(frozen=True, slots=True)
class LinkDeliveryOutcome:
    """Result of reconciling embedded coding-agent thread links before speech."""

    spoken_text: str
    delivered_to_chat: bool
    attempted_delivery: bool
    delivery_failed: bool
    error: str = ""
    delivered_links: tuple[str, ...] = ()


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError) as exc:
        log.debug("live voice link: ignoring malformed tool arguments: %s", exc)
        return {}
    return parsed if isinstance(parsed, dict) else {}


def record_chat_delivery(
    call: dict[str, Any],
    result: dict[str, Any],
    delivered_texts: list[str],
    failed_deliveries: list[str],
) -> None:
    """Track verified chat deliveries and failures produced by tools in this delegation."""
    raw_name = str(call.get("name") or "")
    tool_args = _parse_json_dict(call.get("arguments"))
    tool_name = raw_name
    if raw_name == "call_tool":
        tool_name = str(tool_args.get("name") or "")
        tool_args = _parse_json_dict(tool_args.get("arguments_json"))
    raw_out = result.get("output")
    out: dict[str, Any] = raw_out if isinstance(raw_out, dict) else {}
    is_show_tool = tool_name in {"show_on_screen", "jarvis_show_on_screen"}
    if not is_show_tool and "in_chat" not in out:
        return
    if result.get("success") and out.get("in_chat") is True:
        markdown = str(tool_args.get("markdown") or "").strip()
        delivered_texts.append(markdown or str(out.get("card_kind") or "chat_item"))
    elif is_show_tool or out.get("in_chat") is False:
        reason = str(result.get("error") or out.get("status") or "chat delivery failed").strip()
        failed_deliveries.append(reason)


def extract_thread_links(text: str) -> list[tuple[str, str, str]]:
    """Return ``[(full_match, label, thread_id), ...]`` for every thread link in ``text``."""
    return [
        (match.group(0), match.group(1).strip(), match.group(2).strip())
        for match in THREAD_LINK_RE.finditer(str(text or ""))
    ]


def strip_thread_link_urls(text: str) -> str:
    """Replace ``[Label](thread:<id>)`` with ``Label`` so speech never reads internal IDs."""
    return THREAD_LINK_RE.sub(lambda m: m.group(1), str(text or ""))


def has_unbacked_chat_delivery_claim(text: str) -> bool:
    """True when ``text`` affirmatively claims an item/link was sent to the chat."""
    for clause in _CLAUSE_SPLIT_RE.split(str(text or "").strip()):
        if not clause:
            continue
        if _CHAT_DELIVERY_CLAIM_RE.search(clause) and not _NEGATION_RE.search(clause):
            return True
    return False


def strip_false_delivery_claims(text: str) -> tuple[str, bool]:
    """Remove affirmative 'sent to chat' clauses when nothing reached the chat."""
    raw = str(text or "").strip()
    if not raw:
        return "", False
    clauses = _CLAUSE_SPLIT_RE.split(raw)
    kept: list[str] = []
    removed = False
    for clause in clauses:
        if _CHAT_DELIVERY_CLAIM_RE.search(clause) and not _NEGATION_RE.search(clause):
            removed = True
            continue
        kept.append(clause)
    if not removed:
        return raw, False
    cleaned = " ".join(part.strip() for part in kept if part.strip()).strip()
    return cleaned, True


async def deliver_embedded_thread_links(
    session: Any,
    text: str,
    *,
    delegation_id: str,
    already_delivered_markdown: tuple[str, ...] = (),
) -> LinkDeliveryOutcome:
    """Deliver any undelivered ``[Label](thread:<id>)`` links in ``text`` to the active chat.

    Returns cleaned spoken text (with raw ``(thread:...)`` syntax stripped) and
    verified delivery booleans so the caller never produces a false spoken
    delivery acknowledgment.
    """
    links = extract_thread_links(text)
    spoken = strip_thread_link_urls(text)
    if not links:
        return LinkDeliveryOutcome(
            spoken_text=spoken,
            delivered_to_chat=bool(already_delivered_markdown),
            attempted_delivery=False,
            delivery_failed=False,
        )

    delivered_blob = "\n".join(already_delivered_markdown).casefold()
    undelivered = [
        (full, label, tid)
        for full, label, tid in links
        if f"thread:{tid.casefold()}" not in delivered_blob
    ]
    if not undelivered:
        return LinkDeliveryOutcome(
            spoken_text=spoken,
            delivered_to_chat=True,
            attempted_delivery=False,
            delivery_failed=False,
            delivered_links=tuple(full for full, _, _ in links),
        )

    call_id = str(getattr(session, "session_id", "") or "").strip()
    delivery_id = f"voice-link:{call_id}:{delegation_id}" if call_id and delegation_id else ""
    markdown = str(text or "").strip()
    outcome = await dispatch_voice_markdown(
        call_id, title="", markdown=markdown, delivery_id=delivery_id
    )
    in_chat = bool(outcome.get("ok") and outcome.get("in_chat"))
    if in_chat:
        show_fn = getattr(session, "show_content", None)
        if callable(show_fn):
            try:
                await show_fn(title="", markdown=markdown, delivery_id=delivery_id)
            except (RuntimeError, OSError, ValueError) as exc:
                log.debug("live voice link: show_content mirror skipped: %s", exc)
        return LinkDeliveryOutcome(
            spoken_text=spoken,
            delivered_to_chat=True,
            attempted_delivery=True,
            delivery_failed=False,
            delivered_links=tuple(full for full, _, _ in undelivered),
        )

    error = str(outcome.get("error") or outcome.get("status") or "chat delivery failed")
    log.warning(
        "live voice link: could not deliver thread link(s) to active chat for call %s: %s",
        call_id,
        error,
    )
    return LinkDeliveryOutcome(
        spoken_text=spoken,
        delivered_to_chat=False,
        attempted_delivery=True,
        delivery_failed=True,
        error=error,
    )


def apply_spoken_delivery_guard(
    text: str,
    *,
    delivered_to_chat: bool,
    failed_deliveries: tuple[str, ...] = (),
    just_delivered_links: bool = False,
) -> str:
    """Ensure commentary handed to the speaking model matches actual chat delivery."""
    spoken = strip_thread_link_urls(text).strip()
    if delivered_to_chat:
        if just_delivered_links and not has_unbacked_chat_delivery_claim(spoken):
            note = (
                "[Application state: The clickable coding-agent link was delivered to the "
                "user's active chat. You may mention briefly that the direct link is in the chat.]"
            )
            return f"{spoken}\n\n{note}" if spoken else note
        return spoken

    cleaned, stripped_claim = strip_false_delivery_claims(spoken)
    if not stripped_claim and not failed_deliveries:
        return spoken

    reason = f" ({failed_deliveries[-1]})" if failed_deliveries else ""
    guard = (
        f"[Application state: Nothing was delivered to the user's chat in this turn{reason}. "
        "Do NOT tell the user that you sent a link, message, or item to the chat. "
        "Report only the verified facts, and if they expected a link in chat, say plainly "
        "that sending it to the chat failed.]"
    )
    return f"{cleaned}\n\n{guard}" if cleaned else guard


__all__ = [
    "LinkDeliveryOutcome",
    "THREAD_LINK_RE",
    "apply_spoken_delivery_guard",
    "deliver_embedded_thread_links",
    "extract_thread_links",
    "has_unbacked_chat_delivery_claim",
    "record_chat_delivery",
    "strip_false_delivery_claims",
    "strip_thread_link_urls",
]
