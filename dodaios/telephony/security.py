"""Security helpers for the telephony bridge (AD-T9).

Two independent checks:

1. **Webhook signature.** Twilio signs every webhook request with the account
   Auth Token. We validate ``X-Twilio-Signature`` against the *public* URL
   Twilio actually reached (not the internal request URL — behind a tunnel /
   reverse proxy the two differ) via ``twilio.request_validator.RequestValidator``.

2. **Per-call WS secret.** The signed ``/voice`` webhook mints a random secret,
   embeds it as a ``<Parameter name="secret">`` in the TwiML ``<Stream>`` (and
   also in the ``wss`` query for redundancy). When the Media Streams socket
   connects, the handler validates the secret against the registry and binds it
   to the ``CallSid``. This stops an attacker who learns the public ``wss`` URL
   from injecting audio without having gone through the signed webhook.

Both checks degrade safely: if the ``twilio`` SDK is not installed,
``validate_twilio_signature`` returns ``False`` (the caller decides whether to
hard-fail or allow in a test/dev context).
"""

from __future__ import annotations

import hmac
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit

#: Characters a person may type around the digits of a phone number.
_NUMBER_PUNCTUATION = frozenset("+ -()./")
_INVALID_PCT_ESCAPE_RE = re.compile(r"%(?![0-9a-fA-F]{2})")
_PCT_ESCAPE_RE = re.compile(r"%[0-9a-fA-F]{2}")

# Deterministic query-encoding profiles Twilio or reverse proxies/tunnels may
# produce for the same parsed query pairs. Delimiters (&, =, +, #, %) are never
# included in `safe` so pair boundaries and `+` vs `%2B` remain unambiguous.
_QUERY_SAFE_PROFILES: tuple[str, ...] = (
    "",
    "/",
    "!'()*",
    "!'()*/",
    "!'()*,",
    "!'()*,/:;?@$",
    " !'()*,/:;?@$",
)


def normalize_caller(number: str | None) -> str:
    """A phone number as bare E.164 (``+4930123456``), or ``""``.

    ``""`` for anything that is not a plain number: a withheld caller id
    (``anonymous``), a ``client:`` or ``sip:`` address.
    """
    raw = (number or "").strip()
    if not raw or any(not (ch.isdigit() or ch in _NUMBER_PUNCTUATION) for ch in raw):
        return ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if raw.startswith("00"):
        digits = digits[2:]
    return f"+{digits}" if digits else ""


def caller_allowed(from_number: str | None, allowed: Iterable[str] | None) -> bool:
    """Whether an inbound call's caller id is on the owner's list.

    An empty list allows nobody. A caller id is asserted by the calling
    network and can be forged by a determined caller, so this keeps strangers
    and robocalls away from the assistant; it is not proof of identity.
    """
    caller = normalize_caller(from_number)
    if not caller:
        return False
    return any(caller == normalize_caller(str(item)) for item in allowed or ())


def generate_call_secret() -> str:
    """Return a URL-safe random secret for one call's Media Streams socket."""
    return secrets.token_urlsafe(24)


def constant_time_equals(a: str, b: str) -> bool:
    """Timing-safe string compare for the per-call WS secret."""
    return hmac.compare_digest(a or "", b or "")


def _normalize_pct_hex(query: str, *, upper: bool) -> str:
    """Normalize valid ``%XX`` escape sequences in ``query`` to upper or lower hex."""
    return _PCT_ESCAPE_RE.sub(
        lambda m: m.group(0).upper() if upper else m.group(0).lower(),
        query,
    )


def _query_encoding_candidates(raw_query: str) -> list[str]:
    """Return bounded, semantically identical encodings of ``raw_query``.

    Every generated candidate (other than ``raw_query`` itself) is verified to
    decode under ``parse_qsl(..., keep_blank_values=True, errors="strict")``
    to the exact same ordered ``(key, value)`` list as ``raw_query`` so no
    parameter smuggling, reordering, or ``+``/``%2B`` confusion is possible.
    """
    if not raw_query:
        return []

    candidates: list[str] = [raw_query]
    if _INVALID_PCT_ESCAPE_RE.search(raw_query):
        return candidates

    try:
        pairs = parse_qsl(raw_query, keep_blank_values=True, errors="strict")
    except UnicodeDecodeError:
        # Invalid UTF-8 in raw query: only validate the exact incoming URL.
        return candidates

    if not pairs:
        return candidates

    raw_variants = [
        raw_query,
        _normalize_pct_hex(raw_query, upper=True),
        _normalize_pct_hex(raw_query, upper=False),
        raw_query.replace("+", "%20"),
        re.sub(r"%20", "+", raw_query, flags=re.IGNORECASE),
    ]
    for variant in raw_variants:
        candidates.append(variant)
        candidates.append(_normalize_pct_hex(variant, upper=True))
        candidates.append(_normalize_pct_hex(variant, upper=False))

    for quote_via in (quote_plus, quote):
        for safe in _QUERY_SAFE_PROFILES:
            encoded = urlencode(pairs, doseq=False, safe=safe, quote_via=quote_via)
            candidates.append(encoded)
            candidates.append(_normalize_pct_hex(encoded, upper=False))
            if "~" in encoded:
                tilde_encoded = encoded.replace("~", "%7E")
                candidates.append(tilde_encoded)
                candidates.append(_normalize_pct_hex(tilde_encoded, upper=False))

    verified: list[str] = [raw_query]
    seen = {raw_query}
    for candidate in candidates[1:]:
        if candidate in seen or _INVALID_PCT_ESCAPE_RE.search(candidate):
            continue
        try:
            if parse_qsl(candidate, keep_blank_values=True, errors="strict") == pairs:
                seen.add(candidate)
                verified.append(candidate)
        except UnicodeDecodeError:
            # Skip any candidate that does not round-trip strictly as UTF-8.
            continue
    return verified


def _webhook_url_candidates(url: str) -> list[str]:
    """Return ``url`` plus equivalent host-case and query-encoding variants."""
    parts = urlsplit(url)
    netlocs = [parts.netloc]
    lower_netloc = parts.netloc.lower()
    if lower_netloc and lower_netloc != parts.netloc:
        netlocs.append(lower_netloc)

    queries = _query_encoding_candidates(parts.query) if parts.query else [""]
    candidates: list[str] = []
    seen: set[str] = set()
    for netloc in netlocs:
        for query_variant in queries:
            candidate = urlunsplit(
                (parts.scheme, netloc, parts.path, query_variant, parts.fragment)
            )
            if candidate not in seen:
                seen.add(candidate)
                candidates.append(candidate)
    return candidates or [url]


class _MultiParamDict(dict[str, str]):
    """Dict subclass implementing ``getlist`` for Twilio ``RequestValidator``."""

    def __init__(self, pairs: Iterable[tuple[str, str]]) -> None:
        super().__init__()
        self._lists: dict[str, list[str]] = {}
        for key, value in pairs:
            text = str(value)
            self._lists.setdefault(key, []).append(text)
            self[key] = text

    def getlist(self, key: str) -> list[str]:
        return self._lists[key]


def _normalize_twilio_params(
    params: Mapping[str, Any] | Sequence[tuple[str, Any]] | str,
) -> dict[str, str] | str:
    """Preserve raw JSON bodies or multi-valued form fields for ``RequestValidator``."""
    if isinstance(params, str):
        return params
    if isinstance(params, Mapping):
        if hasattr(params, "multi_items"):
            return _MultiParamDict((str(k), str(v)) for k, v in params.multi_items())
        if hasattr(params, "getlist"):
            pairs: list[tuple[str, str]] = []
            for key in params:
                for value in params.getlist(key):
                    pairs.append((str(key), str(value)))
            return _MultiParamDict(pairs)
        return {str(k): str(v) for k, v in params.items()}
    return _MultiParamDict((str(k), str(v)) for k, v in params)


def signature_algorithm_from_header(header_value: str | None) -> str | None:
    """Extract the Twilio webhook algorithm from ``X-Twilio-Webhooks-Signature-Settings``."""
    for part in (header_value or "").split(","):
        name, separator, value = part.partition("=")
        if separator and name.strip() == "algorithm" and value.strip():
            return value.strip()
    return None


def validate_twilio_signature(
    *,
    auth_token: str | None,
    signature: str | None,
    url: str,
    params: Mapping[str, Any] | Sequence[tuple[str, Any]] | str,
    algorithm: str | None = None,
) -> bool:
    """Validate an ``X-Twilio-Signature`` header.

    Args:
        auth_token: Twilio Auth Token (the signing secret). ``None``/empty ->
            cannot validate -> returns ``False``.
        signature: The ``X-Twilio-Signature`` header value.
        url: The PUBLIC URL Twilio reached (e.g.
            ``https://jarvis.example.com/api/telephony/voice``).
        params: The POST form parameters (``application/x-www-form-urlencoded``),
            pair sequence, or raw JSON body string when ``bodySHA256`` is used.
        algorithm: Optional algorithm name from
            ``X-Twilio-Webhooks-Signature-Settings`` (e.g. ``HMAC_SHA256``).

    Returns:
        ``True`` only when the signature is valid for ``url`` + ``params`` under
        ``auth_token``. ``False`` on any missing input or if the ``twilio`` SDK
        is not importable.
    """
    sig = (signature or "").strip()
    target_url = (url or "").strip()
    if not auth_token or not sig or not target_url:
        return False
    try:
        from twilio.request_validator import (
            RequestValidator,
        )
    except ImportError:
        return False
    validator = RequestValidator(auth_token)
    normalized_params = _normalize_twilio_params(params)
    try:
        if algorithm is None:
            return any(
                validator.validate(candidate_url, normalized_params, sig)
                for candidate_url in _webhook_url_candidates(target_url)
            )
        return any(
            validator.validate(candidate_url, normalized_params, sig, algorithm=algorithm)
            for candidate_url in _webhook_url_candidates(target_url)
        )
    except Exception:  # noqa: BLE001 - never let a malformed input raise
        return False


def public_url_for(public_base_url: str, path: str) -> str:
    """Join the configured public base URL with a route path.

    Normalises surrounding whitespace and trailing/leading slashes so the result
    matches the URL Twilio computes its signature over.
    """
    base = (public_base_url or "").strip().rstrip("/")
    suffix = path if path.startswith("/") else f"/{path}"
    return f"{base}{suffix}"


def public_wss_url(public_base_url: str, path: str) -> str:
    """Return the ``wss://`` URL for the Media Streams socket.

    Converts the ``https`` (or ``http``) scheme of the public base URL to
    ``wss`` (resp. ``ws``) and appends ``path``.
    """
    base = (public_base_url or "").strip().rstrip("/")
    if base.startswith("https://"):
        base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://") :]
    suffix = path if path.startswith("/") else f"/{path}"
    return f"{base}{suffix}"


__all__ = [
    "caller_allowed",
    "constant_time_equals",
    "generate_call_secret",
    "normalize_caller",
    "public_url_for",
    "public_wss_url",
    "signature_algorithm_from_header",
    "validate_twilio_signature",
]
