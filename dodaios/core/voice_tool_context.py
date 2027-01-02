"""Which voice call owns the current tool execution, plus core voice-card dispatch."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

log = logging.getLogger(__name__)

# Inherited by the tasks handling this call, never by a concurrent typed turn.
voice_tool_session: ContextVar[str] = ContextVar("voice_tool_session", default="")
# The person's spoken words behind the current voice tool execution, when known.
voice_tool_request: ContextVar[str] = ContextVar("voice_tool_request", default="")

VOICE_REF_PREFIX: Final[str] = "voice:"

SPOKEN_MESSAGE_HINT: Final[str] = (
    "Sent to the user's chat. Tell the user aloud in one short, natural sentence "
    "that you sent this to the chat and what they can see or do there."
)
SPOKEN_VISUAL_HINT: Final[str] = (
    "Graphic sent to the user's chat. Tell the user aloud in one short, natural "
    "sentence that you sent the visual to the chat and summarize the takeaway."
)
SPOKEN_DELIVERY_FAILED_HINT: Final[str] = (
    "Not delivered to the user's chat. Do NOT claim you sent this to the chat; "
    "give the answer aloud or tell the user plainly that chat delivery is unavailable."
)
#: Shared directive for voice engines on sending visuals, Connect cards, and Draft cards to chat.
ON_SCREEN_RULE: Final[str] = (
    "Writing a link (such as a coding agent thread link) or markdown in your spoken reply "
    "never sends it to the chat. Use show_on_screen to send clickable coding agent links, "
    "useful answers, links, code, checklists, graphics (fenced mermaid diagrams, inline svg "
    "or html using theme CSS variables, or chart JSON), plugin or CLI Connect cards, or "
    "inline editable outbound Draft cards (such as email or message drafts) to the chat "
    "during the call, even unprompted when seeing or clicking helps. Only tell the user "
    "aloud that you sent something to the chat after show_on_screen or a card tool confirms "
    "delivery to the chat succeeded; if chat delivery fails, say so plainly and never claim "
    "it was sent. Say the takeaway. navigate opens a section, chat or workspace. "
)

_DRAFT_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"```[ \t]*jarvis-draft[ \t]*\r?\n(?P<body>.*?)\r?\n?```",
    re.DOTALL,
)
_VISUAL_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"```[ \t]*(?:mermaid|svg|html|chart)\b",
    re.IGNORECASE,
)

VoiceConnectHandler = Callable[..., Awaitable[dict[str, Any]]]
VoiceDraftHandler = Callable[..., Awaitable[dict[str, Any]]]
VoiceMarkdownHandler = Callable[..., Awaitable[dict[str, Any]]]

_connect_card_handler: VoiceConnectHandler | None = None
_draft_card_handler: VoiceDraftHandler | None = None
_markdown_handler: VoiceMarkdownHandler | None = None


@contextmanager
def voice_tool_scope(call_id: str, *, request: str = "") -> Iterator[None]:
    session_token = voice_tool_session.set(call_id)
    request_token = voice_tool_request.set(request) if request else None
    try:
        yield
    finally:
        if request_token is not None:
            voice_tool_request.reset(request_token)
        voice_tool_session.reset(session_token)


def has_visual_markup(markdown: str) -> bool:
    """True when ``markdown`` carries a visual block (mermaid, svg, html, chart) or image."""
    text = str(markdown or "")
    return bool(_VISUAL_FENCE_RE.search(text) or "![" in text)


def resolve_voice_call_id(config: Mapping[str, Any] | None = None) -> str:
    """Active voice call ID for the current tool execution, or ``""`` outside a call."""
    cfg = config or {}
    if cfg.get("unattended") or cfg.get("approval_surface") == "unattended":
        return ""
    live_id = str(cfg.get("live_session_id") or "").strip()
    if live_id:
        return live_id
    ref = str(cfg.get("approval_ref") or "").strip()
    if ref.startswith(VOICE_REF_PREFIX):
        return ref.removeprefix(VOICE_REF_PREFIX).strip()
    if ref.startswith("agent-chat:"):
        return ""
    return str(voice_tool_session.get() or "").strip()


def split_draft_fence(markdown: str) -> tuple[str, dict[str, Any] | None]:
    """Extract a trailing ``jarvis-draft`` JSON fence from ``markdown`` if present."""
    text = str(markdown or "")
    matches = list(_DRAFT_FENCE_RE.finditer(text))
    if not matches:
        return text, None
    last = matches[-1]
    try:
        parsed = json.loads(last.group("body"))
    except ValueError as exc:
        log.debug("voice tool context: ignoring malformed draft fence: %s", exc)
        return text, None
    if not isinstance(parsed, dict):
        return text, None
    cleaned = _DRAFT_FENCE_RE.sub("", text).strip()
    return cleaned, parsed


def register_voice_card_handlers(
    *,
    connect: VoiceConnectHandler | None = None,
    draft: VoiceDraftHandler | None = None,
    markdown: VoiceMarkdownHandler | None = None,
) -> None:
    """Register higher-layer chat handlers used by ``show_on_screen`` without layer cycles."""
    global _connect_card_handler, _draft_card_handler, _markdown_handler
    if connect is not None:
        _connect_card_handler = connect
    if draft is not None:
        _draft_card_handler = draft
    if markdown is not None:
        _markdown_handler = markdown


async def dispatch_voice_connect_card(
    call_id: str,
    *,
    target_id: str,
    kind: str = "plugin",
    reason: str = "",
) -> dict[str, Any]:
    if _connect_card_handler is None:
        return {"ok": False, "status": "no_chat", "error": "No chat is connected to this call."}
    return await _connect_card_handler(call_id, target_id=target_id, kind=kind, reason=reason)


async def dispatch_voice_draft_card(
    call_id: str,
    payload: Mapping[str, Any],
    *,
    title: str = "",
    intro: str = "",
) -> dict[str, Any]:
    if _draft_card_handler is None:
        return {"ok": False, "status": "no_chat", "error": "No chat is connected to this call."}
    return await _draft_card_handler(call_id, payload, title=title, intro=intro)


async def dispatch_voice_markdown(
    call_id: str,
    *,
    title: str = "",
    markdown: str = "",
    delivery_id: str = "",
) -> dict[str, Any]:
    if _markdown_handler is None:
        return {
            "ok": False,
            "shown": False,
            "in_chat": False,
            "status": "no_chat",
            "error": "No chat is connected to this call.",
        }
    return await _markdown_handler(
        call_id, title=title, markdown=markdown, delivery_id=delivery_id
    )
