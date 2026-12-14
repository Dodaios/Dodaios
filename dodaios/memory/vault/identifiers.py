"""Technical identifier detection and exact-match helpers for the memory vault.

FTS5 ``unicode61`` splits on hyphens, dots, colons, and slashes and drops
one-character fragments. Queries that name a ticket (``PR-123``), advisory
(``CVE-2026-1234``), spec id (``SDD-001``), UUID, IP/port, hex hash, or code
identifier (``snake_case``, ``kebab-case``, ``camelCase``) are detected here so
:meth:`MemoryVault.search` can fetch and boost exact case-insensitive substring
matches.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_SPLIT_RE = re.compile(r"[\s()\[\]{}<>,;\"'=]+")
_STRIP_EDGES = ".?!`~"

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_TICKET_RE = re.compile(r"^[A-Za-z]{2,12}(?:-\d+)+$")
_IPV4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5}|/\d{1,2})?$")
_HOST_PORT_RE = re.compile(r"^(?:[A-Za-z0-9._-]+)?:\d{2,5}$")
_HEX_PREFIX_RE = re.compile(r"^0x[0-9a-fA-F]{4,}$")
_HEX_BARE_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_SNAKE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+$")
_KEBAB_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+$")
_CAMEL_RE = re.compile(
    r"^(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[A-Z]{2,}[a-z][A-Za-z0-9]*)$"
)
_DOTTED_RE = re.compile(r"^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+$")
_ALNUM_CODE_RE = re.compile(r"^(?:[A-Za-z]+\d+[A-Za-z0-9]*|\d+[A-Za-z]+[A-Za-z0-9]*)$")
_ORDINAL_OR_TIME_RE = re.compile(
    r"^\d+(?:st|nd|rd|th|am|pm|ms|kb|mb|gb|tb|px|hr|hrs|min|sec|s)$", re.I
)

EXACT_IDENTIFIER_BASE_BOOST: float = 3.0
EXACT_IDENTIFIER_EXTRA_STEP: float = 1.5


def _is_bare_hex_hash(token: str) -> bool:
    if not _HEX_BARE_RE.match(token):
        return False
    has_digit = any(ch.isdigit() for ch in token)
    has_alpha = any(ch.isalpha() for ch in token)
    return has_digit and has_alpha


def is_technical_identifier(token: str) -> bool:
    """Return True when ``token`` looks like a technical identifier."""
    if not token or len(token) < 3:
        return False
    if (
        _UUID_RE.match(token)
        or _TICKET_RE.match(token)
        or _IPV4_RE.match(token)
        or _HOST_PORT_RE.match(token)
        or _HEX_PREFIX_RE.match(token)
        or _is_bare_hex_hash(token)
        or _SNAKE_RE.match(token)
        or _KEBAB_RE.match(token)
        or _CAMEL_RE.match(token)
        or _DOTTED_RE.match(token)
    ):
        return True
    return bool(_ALNUM_CODE_RE.match(token) and not _ORDINAL_OR_TIME_RE.match(token))


def extract_identifiers(query: str) -> tuple[str, ...]:
    """Extract distinct technical identifiers from ``query`` in appearance order."""
    if not query or not query.strip():
        return ()
    seen: set[str] = set()
    found: list[str] = []
    for raw in _SPLIT_RE.split(query):
        token = raw.strip(_STRIP_EDGES)
        if not token or not is_technical_identifier(token):
            continue
        key = token.casefold()
        if key not in seen:
            seen.add(key)
            found.append(token)
    return tuple(found)


def escape_like(value: str) -> str:
    """Escape SQLite ``LIKE`` wildcards (using ``ESCAPE '\\'``)."""
    return value.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def count_identifier_matches(
    identifiers: Sequence[str],
    text: str,
    entities: Sequence[str] = (),
) -> int:
    """Count distinct ``identifiers`` matching ``text`` or ``entities`` case-insensitively."""
    if not identifiers:
        return 0
    haystack = text.casefold()
    folded_entities = tuple(e.casefold() for e in entities)
    matched = 0
    for ident in identifiers:
        needle = ident.casefold()
        if needle in haystack or any(needle in ent for ent in folded_entities):
            matched += 1
    return matched


def exact_identifier_boost(matched_count: int) -> float:
    """Score multiplier applied when a candidate contains exact identifier matches."""
    if matched_count <= 0:
        return 1.0
    return EXACT_IDENTIFIER_BASE_BOOST + EXACT_IDENTIFIER_EXTRA_STEP * (matched_count - 1)
