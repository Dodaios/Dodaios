"""Sparse, local retrieval from the built-in briefing skill.

This is the no-writer path. Rank independent failure modes by inverse
document frequency. Both the operation and its risk need support nearby.
A model writer reasons from the original request independently of this index.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from dodaios.briefs.terms import STOP_WORDS

log = logging.getLogger(__name__)
_REFERENCE = Path(__file__).parents[1] / "skills/builtin/agent-brief/references/failure-modes.md"
_IGNORE = STOP_WORDS | frozenset(
    "allow enable add create build professional happen sometimes "
    "your our them local across user existing system data field type through between while".split()
)


@dataclass(frozen=True, slots=True)
class Practice:
    operation: frozenset[str]
    failure: frozenset[str]
    approach: str
    check: str


def tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in normalized if not unicodedata.combining(c)))


def _stem(token: str) -> str:
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("s") and len(token) > 3 and not token.endswith(("ss", "is", "ics")):
        return token[:-1]
    return token


def _terms(text: str) -> frozenset[str]:
    return frozenset(_stem(t) for t in tokens(text) if len(t) >= 3 and t not in _IGNORE)


@cache
def _index() -> tuple[list[Practice], dict[str, float]]:
    """Only bundled, reviewed reference text can enter an order as advice."""
    try:
        lines = _REFERENCE.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        log.warning("Engineering reference unavailable")
        return [], {}
    records = []
    counts: Counter[str] = Counter()
    for line in [line for line in lines if line.startswith("|")][2:]:
        cells = [part.strip() for part in line.strip("|").split("|")]
        if len(cells) != 4 or not all(cells):
            log.warning("Malformed engineering reference row omitted")
            continue
        operation, risk = map(_terms, cells[:2])
        counts.update(operation | risk)
        records.append(Practice(operation, risk, cells[2], cells[3]))
    weights = {word: math.log((len(records) + 1) / freq) for word, freq in counts.items()}
    return records, weights


def retrieve(request: str, *, limit: int = 3) -> list[Practice]:
    """Blocking cold reference load. No workspace scans, client calls or request cache."""
    if limit <= 0 or not request:
        return []
    records, weights = _index()
    scores: dict[Practice, float] = {}
    for sentence in re.split(r"[?;\n]", request[:6000]):
        words = tokens(sentence)
        for start in range(0, len(words), 12):
            passage = _terms(" ".join(words[start : start + 24]))
            for item in records:
                subject = item.operation & passage
                condition = item.failure & passage
                matched = subject | condition
                if not subject or not condition or len(matched) < 2:
                    continue
                score = sum(weights[t] for t in sorted(matched))
                if score >= 4.5:
                    scores[item] = max(score, scores.get(item, 0.0))
    return sorted(scores, key=scores.__getitem__, reverse=True)[:limit]
