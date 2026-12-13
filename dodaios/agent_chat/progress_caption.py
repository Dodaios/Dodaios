"""Public progress copy from the current model round, paired with a real call."""

from __future__ import annotations

import unicodedata
from typing import Any, Final

GUIDE: Final = (
    "For the live activity bar, at the beginning of each message immediately before "
    "a tool or group of tools, put [[progress:…]] on its own first line. Replace … "
    "with a fresh public caption in the reply language, two to four words, at most "
    "32 characters. Name the concrete subject from this request and the action you "
    "are about to perform. Update it when the task changes. Use only letters and "
    "spaces. No generic updates, private thoughts, names of people, secrets, IDs, "
    "tool names, arguments, or output. Then continue the normal message and call "
    "in the same step. Never stop after the caption or substitute it for the tool "
    "call. Omit the line if unsure and in the final answer."
)

_OPEN = "[[progress:"
_CLOSE = "]]"


def _caption(value: str) -> str:
    """Fail closed on markup, paths, identifiers, control characters and long prose."""
    text = unicodedata.normalize("NFC", value.strip(" "))
    if not 2 <= len(text) <= 32 or len(text.split()) > 4:
        return ""
    if not text[0].isalpha() or any(
        c not in " -" and unicodedata.category(c)[0] not in "LM" for c in text
    ):
        return ""
    if "-" in text and (
        text.count("-") > 1 or any(not s.isalpha() for w in text.split() for s in w.split("-"))
    ):
        return ""
    if " " not in text and text.isascii():
        return ""
    if any(len(word) > 20 or (len(word) > 6 and word.isupper()) for word in text.split()):
        return ""
    return " ".join(text.split())


def public_caption(value: str, language: str) -> str:
    """Apply the same output guard to the opening caption and later actions."""
    from dodaios.core.turn_language import validate_output_language

    label = _caption(value)
    if (
        not label
        or validate_output_language(label, resolved_language=language).status == "mismatch"
    ):
        return ""
    return label


def split_ack(line: str, language: str) -> tuple[str, str]:
    """Separate the dedicated first caption from the acknowledgement in one completion."""
    if not line.startswith(_OPEN):
        return "", line
    value, closed, body = line[len(_OPEN) :].partition(_CLOSE)
    if not closed:
        return "", ""
    return public_caption(value, language), body.lstrip("]").strip()


class ProgressCaption:
    """One lead turn. Only a public assistant prefix can label the next real action.

    Runners may stream split tokens, send only a finished block, or do both.
    Hold just the possible prefix, never the body. A caption travels outside
    tool input through the usual credential masking path.
    """

    def __init__(self, language: str = "") -> None:
        self._language = language
        self._prefixes: dict[str, str | None] = {}
        self._pending = ""
        self._streamed: set[str] = set()

    def filter_event(self, event: dict[str, Any]) -> dict[str, Any] | None:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if payload.get("agent_id") or payload.get("fast_ack"):
            return event
        if kind == "tool_call":
            label, self._pending = self._pending, ""
            if label:
                return {**event, "payload": {**payload, "progress_caption": label}}
            return event
        if kind == "turn_finished":
            self._prefixes.clear()
            self._streamed.clear()
            self._pending = ""
            return event
        if kind not in {"assistant_text", "text_delta"}:
            return event
        key = str(payload.get("message_id") or "")
        text = self._public_body(key, str(payload.get("text") or ""), live=kind == "text_delta")
        if not text:
            return None
        if (
            kind == "assistant_text"
            and self._pending
            and str(payload.get("text")).lstrip().startswith(_OPEN)
        ):
            return {
                **event,
                "payload": {**payload, "text": text, "progress_caption": self._pending},
            }
        if text == payload.get("text"):
            return event
        return {**event, "payload": {**payload, "text": text}}

    def _public_body(self, key: str, text: str, *, live: bool) -> str:
        """Hold a possible prefix across arbitrary token boundaries."""
        prefix = self._prefixes.get(key, "") if live else self._prefixes.pop(key, "")
        if live and prefix is None:
            return text
        joined = (prefix or "") + text if live else text
        raw = joined.lstrip()
        if live and len(raw) < len(_OPEN) and _OPEN.startswith(raw):
            self._prefixes[key] = joined[:64]
            return ""
        if live:
            self._prefixes[key] = None
        if not raw.startswith(_OPEN):
            if not live:
                self._streamed.discard(key)
            return joined
        return self._strip_header(key, raw[len(_OPEN) :], live=live)

    def _strip_header(self, key: str, raw: str, *, live: bool) -> str:
        value, closed, body = raw.partition(_CLOSE)
        if not closed or "\n" in value:
            self._pending = ""
            if "\n" in raw:
                return raw.split("\n", 1)[1]
            if live:
                # A malformed header must not buffer an entire streamed reply.
                self._prefixes[key] = _OPEN + (value if len(value) <= 64 else "!" + value[-1:])
            return ""
        # A finished snapshot can arrive after the matching tool started.
        # Do not let that duplicate prime the next unrelated action.
        if live or key not in self._streamed:
            self._pending = public_caption(value, self._language)
        if live:
            self._streamed.add(key)
        else:
            self._streamed.discard(key)
        return body.lstrip("]").lstrip()
