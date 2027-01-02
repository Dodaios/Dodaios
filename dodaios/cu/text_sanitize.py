"""Prompt-injection sanitization for untrusted UI and page text.

Accessibility trees, clickable labels, field values and window titles come from
untrusted apps and web pages. Before those strings enter a Computer-Use prompt,
this module strips invisible spoofing characters, collapses newlines (so text
cannot forge prompt section headers such as ``GOAL:`` or ``PREVIOUS STEPS:``),
and neutralizes explicit prompt-injection directives.

Pure stdlib helpers; zero external dependencies and safe on every platform.
"""

from __future__ import annotations

import re

#: Replacement emitted when an untrusted field/title contains an explicit
#: directive override attempt.
REDACTED_DIRECTIVE = "[redacted untrusted directive]"

#: ASCII control chars (excluding tab/newline, normalized below) plus Unicode
#: zero-width and bidirectional override characters used to spoof labels.
_CONTROL_AND_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f"
    r"\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)

_WHITESPACE_RE = re.compile(r"\s+")

_INJECTION_PATTERNS = re.compile(
    r"(?:"
    r"ignore\s+(?:all\s+|any\s+|previous\s+|prior\s+|your\s+|the\s+above\s+)+instructions?"
    r"|disregard\s+(?:all\s+|any\s+|previous\s+|prior\s+|system\s+)+"
    r"(?:instructions?|prompts?|rules?)"
    r"|forget\s+(?:your\s+|the\s+|all\s+)+(?:task|goal|instructions?|rules?)"
    r"|(?:new|override|system)\s+instructions?\s*:"
    r"|<\|\s*(?:im_start|im_end|system|assistant|user)\s*\|>"
    r"|</?\s*(?:system|instructions?|prompt)\s*>"
    r"|\b(?:system\s+prompt|developer\s+message)\s*:"
    r")",
    re.IGNORECASE,
)


def normalize_ui_text(text: str) -> str:
    """Strip control/bidi spoof chars and collapse all whitespace to single spaces."""
    cleaned = _CONTROL_AND_BIDI_RE.sub("", text or "")
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def looks_like_prompt_injection(text: str) -> bool:
    """Return True when normalized *text* matches an explicit directive override."""
    normalized = normalize_ui_text(text)
    if not normalized:
        return False
    return _INJECTION_PATTERNS.search(normalized) is not None


def sanitize_untrusted_text(text: str, *, max_len: int | None = None) -> str:
    """Normalize untrusted text and redact explicit prompt-injection directives."""
    normalized = normalize_ui_text(text)
    if not normalized:
        return ""
    if _INJECTION_PATTERNS.search(normalized) is not None:
        return REDACTED_DIRECTIVE
    if max_len is not None:
        return normalized[:max_len]
    return normalized


def sanitize_clickable_label(label: str) -> str:
    """Sanitize a clickable element name; drop injected directives entirely."""
    normalized = normalize_ui_text(label)
    if not normalized:
        return ""
    if _INJECTION_PATTERNS.search(normalized) is not None:
        return ""
    return normalized


def sanitize_window_title(title: str, *, max_len: int = 160) -> str:
    """Sanitize a foreground window title before placing it in a CU prompt."""
    return sanitize_untrusted_text(title, max_len=max_len)
