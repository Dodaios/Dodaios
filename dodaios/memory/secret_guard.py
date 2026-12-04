"""Regex-only secret/PII guard for wiki page bodies (AP-2).

Wiki pages now persist deliberately (the curator's ``create``/``update``
operations land on disk and are full-text indexed). A page body that
contains an API key, bearer token, password, or other long opaque
credential must never be written: it would leak the secret into the
vault, the FTS index, and any ``wiki-recall`` voice readback.

This module is the deterministic, **regex-only** gate (no LLM call —
the write path must stay fast and offline; cf. AP-11 on the voice
path). It is a pure function: ``contains_secret(body) -> bool`` plus a
diagnostic ``find_secrets(body) -> list[str]`` returning the names of
the patterns that fired (for logging, never the matched value).

The patterns mirror the credential shapes enumerated in
``dodaios/core/config.py`` (``PROVIDER_SECRET_CANDIDATES``: OpenAI
``sk-``/``sk-proj-``, Google/xAI keys, bearer tokens) and the
long-base64 guard in ``dodaios/brain/output_filter.py``
(``LONG_BASE64_RE``).

Deliberately conservative: a few prose words ("the password is on the
sticky note") trip the ``password:`` rule only when followed by a
value-shaped token, so ordinary biographical notes pass. False
positives are cheaper than a leaked credential — a blocked page is
reported, never silently dropped.
"""

from __future__ import annotations

import re

# --- credential shapes -------------------------------------------------
# 1) OpenAI-style keys: sk-, sk-proj-, sk-ant-, etc. >=20 trailing chars.
_OPENAI_KEY_RE = re.compile(r"\bsk-(?:proj-|ant-|or-|live-)?[A-Za-z0-9_-]{20,}\b")
# 2) Generic provider keys: AIza… (Google), xai-…, gsk_… (Groq), ghp_/gho_ (GitHub).
_PROVIDER_KEY_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z_-]{30,}"
    r"|xai-[A-Za-z0-9]{20,}"
    r"|gsk_[A-Za-z0-9]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,})\b"
)
# 3) Bearer / Authorization tokens.
_BEARER_RE = re.compile(r"\b[Bb]earer\s+[A-Za-z0-9._\-]{16,}\b")
_AUTH_HEADER_RE = re.compile(r"(?im)^\s*authorization\s*[:=]\s*\S{12,}\s*$")
# 4) Inline "api_key = …" / "password: …" / "secret = …" / "token: …"
#    with a value-shaped token (>=8 non-space chars) right after.
_LABELLED_SECRET_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|password|passwd|pwd|access[_-]?token|auth[_-]?token|client[_-]?secret)\b"
    r"\s*[:=]\s*"
    r"['\"]?[^\s'\"]{8,}"
)
# 5) JWT (three base64url segments separated by dots). The two eyJ-prefixed
#    payload segments are specific enough that even a short/truncated
#    signature segment (>=3 chars) should still be treated as a credential.
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{3,}\.[A-Za-z0-9_-]{3,}\b")
# 6) Long opaque secrets: >=64 contiguous hex, or >=64 contiguous base64.
#    Mirrors output_filter.LONG_BASE64_RE (>=200) but tighter, because a
#    page body should never legitimately contain such a run. The hex
#    threshold is 64 (SHA-256 length), NOT 40: a 40-char run is a git
#    SHA-1 commit hash, which appears legitimately in biographical wiki
#    prose about the user's projects and must never be refused.
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{64,}\b")
_LONG_B64_RE = re.compile(r"\b[A-Za-z0-9+/]{64,}={0,2}\b")
# 7) Private-key PEM headers.
_PEM_RE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")
# 8) International Bank Account Numbers (IBAN): 2 uppercase country letters +
#    2 check digits + 11..30 alphanumeric BBAN characters (compact or grouped
#    in 4-char blocks). Requires at least 4 digits in the BBAN so ordinary
#    uppercase codes cannot false-positive.
_IBAN_COMPACT_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_IBAN_SPACED_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,4})?\b")
# 9) Payment card candidate shapes: contiguous 13-19 digits, 4-4-4-4(-3),
#    Amex 4-6-5, or Diners 4-6-4. Rejects leading '+' (international phone
#    numbers) and dots/slashes (dates/IPs); every candidate is further vetted
#    by card network prefix (IIN) and Luhn checksum below.
_CARD_CANDIDATE_RE = re.compile(
    r"(?<!\d)(?<!\+)(?:"
    r"\d{4}(?:[ -]\d{4}){3}(?:[ -]\d{1,3})?"
    r"|\d{4}[ -]\d{6}[ -]\d{4,5}"
    r"|\d{13,19}"
    r")(?!\d)"
)
_CARD_IIN_RE = re.compile(
    r"^(?:"
    r"4(?:\d{12}|\d{15}|\d{18})"  # Visa (13, 16, 19)
    r"|(?:5[1-5]\d{2}|222[1-9]|22[3-9]\d|2[3-6]\d{2}|27[01]\d|2720)\d{12}"  # Mastercard (16)
    r"|3[47]\d{13}"  # Amex (15)
    r"|(?:6011|65\d{2}|64[4-9]\d)\d{12}"  # Discover (16)
    r"|3(?:0[0-5]|[689]\d)\d{11,13}"  # Diners Club (14-16)
    r"|(?:352[89]|35[3-8]\d)\d{12}"  # JCB (16)
    r"|(?:50|5[6-9]|62|67)\d{14,17}"  # Maestro / UnionPay (16-19)
    r")$"
)

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_key", _OPENAI_KEY_RE),
    ("provider_key", _PROVIDER_KEY_RE),
    ("bearer_token", _BEARER_RE),
    ("authorization_header", _AUTH_HEADER_RE),
    ("labelled_secret", _LABELLED_SECRET_RE),
    ("jwt", _JWT_RE),
    ("pem_private_key", _PEM_RE),
    ("long_hex_secret", _LONG_HEX_RE),
    ("long_base64_secret", _LONG_B64_RE),
)


def _luhn_valid(digits: str) -> bool:
    """Return True when ``digits`` satisfies the ISO/IEC 7812 Luhn checksum."""
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = ord(ch) - 48
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _has_iban(body: str) -> bool:
    for pat in (_IBAN_COMPACT_RE, _IBAN_SPACED_RE):
        for match in pat.finditer(body):
            compact = match.group(0).replace(" ", "")
            bban = compact[4:]
            if 15 <= len(compact) <= 34 and sum(c.isdigit() for c in bban) >= 4:
                return True
    return False


def _has_credit_card(body: str) -> bool:
    for match in _CARD_CANDIDATE_RE.finditer(body):
        digits = re.sub(r"[ -]", "", match.group(0))
        if _CARD_IIN_RE.fullmatch(digits) and _luhn_valid(digits):
            return True
    return False


def find_secrets(body: str) -> list[str]:
    """Return the names of every secret pattern that matches ``body``.

    Pure function. Returns the *pattern names* (e.g. ``"openai_key"``),
    never the matched substring — the caller logs these names without
    ever echoing the credential itself.
    """
    if not body:
        return []
    found = [name for name, pat in _PATTERNS if pat.search(body)]
    if _has_iban(body):
        found.append("iban")
    if _has_credit_card(body):
        found.append("credit_card")
    return found


def contains_secret(body: str) -> bool:
    """``True`` if ``body`` matches any credential/secret shape."""
    if not body:
        return False
    return (
        any(pat.search(body) for _, pat in _PATTERNS)
        or _has_iban(body)
        or _has_credit_card(body)
    )


__all__ = ["contains_secret", "find_secrets"]
