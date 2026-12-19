"""Inline reply-to-message context for chat messages.

When the person clicks the reply arrow on a previous message in Dodaios Chat,
the composer attaches a compact ``reply_to`` payload. This module normalizes
that payload, produces a lean receipt for the persisted event log / UI, and
composes the quoted context block that the model receives ahead of the prompt.
"""

from __future__ import annotations

from typing import Any

#: Maximum quoted body passed into the model prompt so a huge prior answer
#: never floods the turn context.
MAX_REPLY_TEXT_CHARS = 4000
#: Maximum single-line preview stored on the event receipt for chat UI bubbles.
MAX_REPLY_EXCERPT_CHARS = 220
#: Maximum length of a message identifier carried on the receipt.
MAX_REPLY_ID_CHARS = 200


def _collapse_excerpt(text: str, limit: int = MAX_REPLY_EXCERPT_CHARS) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def normalize_reply_to(raw: dict[str, Any] | None) -> dict[str, str] | None:
    """Validate and normalize a wire ``reply_to`` mapping, or return ``None``."""
    if not isinstance(raw, dict):
        return None
    raw_text = str(raw.get("text") or "").strip()
    raw_excerpt = str(raw.get("excerpt") or "").strip()
    if not raw_text and not raw_excerpt:
        return None
    author_raw = str(raw.get("author") or "assistant").strip().lower()
    author = "user" if author_raw == "user" else "assistant"
    message_id = str(raw.get("message_id") or "").strip()[:MAX_REPLY_ID_CHARS]
    text = (raw_text or raw_excerpt)[:MAX_REPLY_TEXT_CHARS]
    if len(raw_text) > MAX_REPLY_TEXT_CHARS:
        text = text.rstrip() + "…"
    excerpt = _collapse_excerpt(raw_excerpt or raw_text)
    return {
        "message_id": message_id,
        "author": author,
        "text": text,
        "excerpt": excerpt,
    }


def reply_receipt(reply_to: dict[str, str] | None) -> dict[str, str] | None:
    """Compact metadata stored on ``user_message`` and side-thread notices for the UI."""
    norm = normalize_reply_to(reply_to)
    if norm is None:
        return None
    return {
        "message_id": norm["message_id"],
        "author": norm["author"],
        "excerpt": norm["excerpt"],
    }


def compose_reply_prompt(prompt_text: str, reply_to: dict[str, str] | None) -> str:
    """Prepend the quoted message context so the model knows which message is answered."""
    norm = normalize_reply_to(reply_to)
    if norm is None:
        return prompt_text
    header = (
        "Replying to your earlier message:"
        if norm["author"] == "user"
        else "Replying to Dodaios's message:"
    )
    quoted_lines = "\n".join(f"> {line}" if line else ">" for line in norm["text"].splitlines())
    block = f"[{header}\n{quoted_lines}]"
    body = prompt_text.strip()
    return f"{block}\n\n{body}" if body else block
