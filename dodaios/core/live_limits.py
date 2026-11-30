"""What a live voice call may start with, in tokens.

The provider takes at most 128 start messages and 8,192 rendered tokens for all
of them together (developers.openai.com/api/docs/guides/live-conversations) and
refuses the whole call above that. The sizes here are cautious estimates, and
the budgets stay below the limit.
"""

from __future__ import annotations

import math
from typing import Final

#: The most start messages a call sends (the provider's limit is 128).
START_MESSAGES: Final = 120
#: Everything a call starts with: its brief and the earlier conversation.
START_TOKENS: Final = 7_800
#: The most the earlier conversation takes of that.
HISTORY_TOKENS: Final = 6_500
#: The most the brief takes, on a route that sends it as a start message.
BRIEF_TOKENS: Final = 4_000

_LETTERS: Final = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ ")
_CUT: Final = "\n[...]\n"


def estimated_tokens(text: str) -> int:
    """A cautious token count of ``text`` without a tokenizer.

    Prose needs less than 0.4 tokens per letter or space. Everything else
    (digits, punctuation, escapes, other scripts) counts one token per UTF-8
    byte, the most a byte-level tokenizer can produce.
    """
    letters = sum(1 for char in text if char in _LETTERS)
    return math.ceil(letters * 0.4) + len(text.encode("utf-8")) - letters


def clip_middle(text: str, max_tokens: int) -> str:
    """``text`` within ``max_tokens``; the cut falls in the middle.

    A brief opens with who the assistant is and closes with how it works, so
    both ends matter more than the long notes between them.
    """
    if estimated_tokens(text) <= max_tokens:
        return text
    best = ""
    low, high = 1, len(text)
    while low <= high:
        size = (low + high) // 2
        tail = size // 3
        part = text[: size - tail] + _CUT + (text[-tail:] if tail else "")
        if estimated_tokens(part) <= max_tokens:
            best = part
            low = size + 1
        else:
            high = size - 1
    return best
