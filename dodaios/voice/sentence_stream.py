"""Incremental sentence splitter for streaming LLM text into TTS playback.

Emits complete, speakable sentences as text deltas stream in so TTS can start
synthesizing and playing the first sentence while the rest of the reply is
still arriving. Pure stdlib, zero I/O, identical on Windows, macOS, and Linux.

Handles common non-terminal periods without premature splits:

* Abbreviations (``Dr.``, ``Prof.``, ``Mr.``, ``e.g.``, ``i.e.``, ``z.B.``,
  ``p.ex.``, ``etc.``, ...) and single-letter initials (``J. K. Rowling``).
* Numbers, decimals, and versions (``3.14``, ``v1.2.3``, ``$12.99``).
* URLs, domains, and email addresses (``https://example.com/a.html``).
* Multilingual terminal punctuation: ASCII ``. ! ? …`` (followed by whitespace)
  and CJK ``。 ！ ？`` (emitted immediately without requiring whitespace).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Final

__all__ = [
    "SentenceSpeechBuffer",
    "split_speakable_sentences",
    "stream_sentences",
]

_ASCII_END_MARKS: Final[frozenset[str]] = frozenset(".!?…")
_CJK_END_MARKS: Final[frozenset[str]] = frozenset("。！？")
_CLOSERS: Final[frozenset[str]] = frozenset("\"'”’)]」』】）")
_CLAUSE_BREAK_MARKS: Final[frozenset[str]] = frozenset(",;:—–")
_CJK_CLAUSE_MARKS: Final[frozenset[str]] = frozenset("，；：、")

# Lowercased single-token abbreviations (without trailing dot) that do not end
# a sentence when followed by whitespace. Kept multilingual across EN/PT/ES/DE.
_ABBREVIATIONS: Final[frozenset[str]] = frozenset(
    {
        # Titles & honorifics (EN / PT / ES / DE)
        "dr",
        "dra",
        "mr",
        "mrs",
        "ms",
        "prof",
        "sr",
        "sra",
        "srta",
        "jr",
        "st",
        "rev",
        "hon",
        "pres",
        "gen",
        "col",
        "lt",
        "sgt",
        # Common prose & reference abbreviations
        "vs",
        "etc",
        "approx",
        "inc",
        "ltd",
        "co",
        "corp",
        "no",
        "nr",
        "fig",
        "vol",
        "dept",
        "est",
        "gov",
        "ca",
        "bzw",  # i18n-allow: multilingual abbreviation
        "str",
        "tel",
        "av",
        # Months
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    }
)

# Dotted multi-part abbreviations like "e.g.", "i.e.", "u.s.", "z.b.", "d.h.",
# "a.m.", "p.m.", "p.ej.", "p.ex.", "ph.d."
_DOTTED_ABBREV_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[a-z]{1,2}\.){1,3}[a-z]{1,2}$",
    re.IGNORECASE,
)


def _token_before_dot(text: str, dot_index: int) -> str:
    """Return the whitespace-delimited token immediately preceding ``dot_index``."""
    start = dot_index
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    return text[start:dot_index].lstrip("\"'“‘([「『【（")


def _is_non_terminal_period(text: str, dot_index: int) -> bool:
    """True when the single period at ``dot_index`` is NOT a sentence boundary."""
    token = _token_before_dot(text, dot_index)
    if not token:
        return True
    low = token.lower()
    if low in _ABBREVIATIONS:
        return True
    if _DOTTED_ABBREV_RE.fullmatch(low):
        return True
    # Single-letter initials like "J. K. Rowling" or "A. Einstein"
    if len(token) == 1 and token.isalpha():
        return True
    return False


def _advance_closers(text: str, pos: int) -> int:
    """Advance ``pos`` past any closing quotes or brackets."""
    n = len(text)
    while pos < n and text[pos] in _CLOSERS:
        pos += 1
    return pos


def _find_clause_split(text: str, max_chars: int) -> int | None:
    """Find a soft clause/whitespace split at or before ``max_chars``."""
    limit = min(len(text), max_chars)
    for idx in range(limit - 1, 0, -1):
        ch = text[idx]
        if ch in _CJK_CLAUSE_MARKS:
            return idx + 1
        if ch in _CLAUSE_BREAK_MARKS and idx + 1 < len(text) and text[idx + 1].isspace():
            return idx + 1
    for idx in range(limit - 1, 0, -1):
        if text[idx].isspace():
            return idx + 1
    return limit


class SentenceSpeechBuffer:
    """Stateful incremental sentence extractor for streaming text-to-speech.

    Call :meth:`feed` as each text delta arrives from an LLM or search stream;
    it returns every newly completed speakable sentence. Call :meth:`flush` at
    end-of-stream to emit any trailing fragment.
    """

    def __init__(self, *, min_chars: int = 1, max_chars: int = 0) -> None:
        self._min_chars = max(1, int(min_chars))
        self._max_chars = max(0, int(max_chars))
        self._buf = ""

    @property
    def pending(self) -> str:
        """Unemitted text still waiting for a sentence boundary or flush."""
        return self._buf

    def reset(self) -> None:
        """Discard any buffered text."""
        self._buf = ""

    def feed(self, delta: str) -> list[str]:
        """Append ``delta`` and return all newly completed sentences."""
        if not delta:
            return []
        self._buf += delta
        out: list[str] = []
        while True:
            split_at = self._next_split_index()
            if split_at is None:
                break
            sentence = self._buf[:split_at].strip()
            self._buf = self._buf[split_at:].lstrip()
            if sentence:
                out.append(sentence)
        return out

    def flush(self) -> list[str]:
        """Emit any remaining buffered text at end-of-stream and clear state."""
        remainder = self._buf.strip()
        self._buf = ""
        return [remainder] if remainder else []

    def _next_split_index(self) -> int | None:
        text = self._buf
        n = len(text)
        idx = 0
        while idx < n:
            ch = text[idx]
            if ch in _CJK_END_MARKS:
                end = _advance_closers(text, idx + 1)
                if len(text[:end].strip()) >= self._min_chars:
                    return end
                idx = end
                continue
            if ch in _ASCII_END_MARKS:
                run_start = idx
                while idx < n and text[idx] in _ASCII_END_MARKS:
                    idx += 1
                end = _advance_closers(text, idx)
                if end >= n or not text[end].isspace():
                    continue
                is_single_period = (idx - run_start == 1) and ch == "."
                if is_single_period and _is_non_terminal_period(text, run_start):
                    continue
                if len(text[:end].strip()) >= self._min_chars:
                    return end
                continue
            idx += 1
        if self._max_chars > 0 and n >= self._max_chars:
            return _find_clause_split(text, self._max_chars)
        return None


def split_speakable_sentences(
    text: str,
    *,
    min_chars: int = 1,
    max_chars: int = 0,
) -> list[str]:
    """One-shot convenience wrapper around :class:`SentenceSpeechBuffer`."""
    buf = SentenceSpeechBuffer(min_chars=min_chars, max_chars=max_chars)
    out = buf.feed(text)
    out.extend(buf.flush())
    return out


async def stream_sentences(
    deltas: AsyncIterator[str],
    *,
    min_chars: int = 1,
    max_chars: int = 0,
) -> AsyncIterator[str]:
    """Yield complete speakable sentences as text ``deltas`` stream in."""
    buf = SentenceSpeechBuffer(min_chars=min_chars, max_chars=max_chars)
    async for delta in deltas:
        for sentence in buf.feed(delta):
            yield sentence
    for remainder in buf.flush():
        yield remainder
