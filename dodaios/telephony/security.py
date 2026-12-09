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

import base64
import hashlib
import hmac
import inspect
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import (
    parse_qs,
    parse_qsl,
    quote,
    quote_plus,
    urlencode,
    urlparse,
    urlsplit,
    urlunsplit,
)

#: Characters a person may type around the digits of a phone number.
_NUMBER_PUNCTUATION = frozenset("+ -()./")
_INVALID_PCT_ESCAPE_RE = re.compile(r"%(?![0-9a-fA-F]{2})")
_PCT_ESCAPE_RE = re.compile(r"%[0-9a-fA-F]{2}")
_PCT_20_RE = re.compile(r"%20", re.IGNORECASE)

#: Maximum query-string length for which encoding variants are expanded.
MAX_QUERY_LEN = 2048

# RFC 3986 sub-delims / path-safe characters reverse proxies or tunnels may leave
# unencoded. Delimiters (&, =, +, #, %) are excluded so pair boundaries and
# '+' vs '%2B' remain unambiguous.
_RFC3986_SAFE = "!'()*,/:;?@$"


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
    if len(raw_query) > MAX_QUERY_LEN:
        return [raw_query]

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

    pct_canonical = urlencode(pairs, doseq=False, safe="", quote_via=quote)
    raw_variants = (
        raw_query,
        _normalize_pct_hex(raw_query, upper=True),
        _normalize_pct_hex(raw_query, upper=False),
        raw_query.replace("+", "%20"),
        _PCT_20_RE.sub("+", raw_query),
        urlencode(pairs, doseq=False, safe="", quote_via=quote_plus),
        pct_canonical,
        _normalize_pct_hex(pct_canonical, upper=False),
        urlencode(pairs, doseq=False, safe=_RFC3986_SAFE, quote_via=quote),
        urlencode(pairs, doseq=False, safe=_RFC3986_SAFE, quote_via=quote_plus),
    )

    verified: list[str] = [raw_query]
    seen = {raw_query}
    for candidate in raw_variants[1:]:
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
    try:
        parts = urlsplit(url)
    except ValueError:  # Unparseable webhook URL returns exact input for strict compare.
        return [url]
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


def _normalize_signature_algorithm(algorithm: str | None) -> str | None:
    """Map supported Twilio signature algorithm names to canonical constants."""
    if algorithm is None or not algorithm.strip():
        return "HMAC_SHA1"
    normalized = algorithm.strip().upper().replace("-", "_")
    if normalized in {"HMAC_SHA1", "SHA1"}:
        return "HMAC_SHA1"
    if normalized in {"HMAC_SHA256", "SHA256"}:
        return "HMAC_SHA256"
    return None


def _accepts_algorithm_kwarg(fn: Any) -> bool:
    """Return True if ``fn`` accepts an ``algorithm`` keyword argument."""
    try:
        parameters = inspect.signature(fn).parameters
    except (TypeError, ValueError):  # Non-inspectable C/bound callables assume legacy API.
        return False
    return "algorithm" in parameters or any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters.values()
    )


def _validator_supports_algorithm(validator: Any) -> bool:
    """Return True when both ``validate`` and ``compute_signature`` accept ``algorithm``."""
    validate_fn = getattr(validator, "validate", None)
    if not callable(validate_fn) or not _accepts_algorithm_kwarg(validate_fn):
        return False
    compute_fn = getattr(validator, "compute_signature", None)
    if callable(compute_fn) and not _accepts_algorithm_kwarg(compute_fn):
        return False
    return True


def _uri_port_variants(uri: str) -> tuple[str, str]:
    """Return ``(uri_without_port, uri_with_port)`` matching Twilio's validator."""
    parsed = urlparse(uri)
    if parsed.port:
        uri_with_port = parsed.geturl()
        host, _, _port = parsed.netloc.rpartition(":")
        uri_without_port = parsed._replace(netloc=host).geturl()
    else:
        uri_without_port = parsed.geturl()
        port = 443 if parsed.scheme == "https" else 80
        uri_with_port = parsed._replace(netloc=f"{parsed.netloc}:{port}").geturl()
    return uri_without_port, uri_with_port


def _compute_twilio_hmac_sha256(
    auth_token: str,
    uri: str,
    params: Mapping[str, Any],
) -> str:
    """Compute Twilio's base64 HMAC-SHA256 signature for ``uri`` and ``params``."""
    payload = uri
    if params:
        for param_name in sorted(set(params)):
            if hasattr(params, "getall"):
                values = params.getall(param_name)
            elif hasattr(params, "getlist"):
                values = params.getlist(param_name)
            else:
                values = [params[param_name]]
            for value in sorted(set(values)):
                payload += param_name + value
    mac = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256)
    return base64.b64encode(mac.digest()).decode("utf-8").strip()


def _validate_hmac_sha256(
    *,
    auth_token: str,
    uri: str,
    params: Mapping[str, Any] | str,
    signature: str,
) -> bool:
    """Fallback HMAC-SHA256 validator when ``RequestValidator`` lacks ``algorithm``."""
    parsed = urlparse(uri)
    query = parse_qs(parsed.query)
    valid_body_hash = True
    effective_params: Mapping[str, Any]
    if isinstance(params, str):
        body_hashes = query.get("bodySHA256")
        if not body_hashes:
            return False
        computed_hash = hashlib.sha256(params.encode("utf-8")).hexdigest().strip()
        valid_body_hash = hmac.compare_digest(computed_hash, body_hashes[0])
        effective_params = {}
    else:
        effective_params = params

    uri_without_port, uri_with_port = _uri_port_variants(uri)
    sig_without_port = _compute_twilio_hmac_sha256(auth_token, uri_without_port, effective_params)
    sig_with_port = _compute_twilio_hmac_sha256(auth_token, uri_with_port, effective_params)
    return valid_body_hash and (
        hmac.compare_digest(sig_without_port, signature)
        or hmac.compare_digest(sig_with_port, signature)
    )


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
    normalized_algorithm = _normalize_signature_algorithm(algorithm)
    if normalized_algorithm is None:
        return False
    try:
        from twilio.request_validator import (
            RequestValidator,
        )
    except ImportError:
        return False
    validator = RequestValidator(auth_token)
    normalized_params = _normalize_twilio_params(params)

    def _validate_candidate(candidate_url: str) -> bool:
        if isinstance(normalized_params, str) and "bodySHA256" not in parse_qs(
            urlparse(candidate_url).query
        ):
            return False
        if normalized_algorithm == "HMAC_SHA1":
            return bool(validator.validate(candidate_url, normalized_params, sig))
        if _validator_supports_algorithm(validator):
            return bool(
                validator.validate(
                    candidate_url,
                    normalized_params,
                    sig,
                    algorithm=normalized_algorithm,
                )
            )
        return _validate_hmac_sha256(
            auth_token=auth_token,
            uri=candidate_url,
            params=normalized_params,
            signature=sig,
        )

    try:
        return any(
            _validate_candidate(candidate_url)
            for candidate_url in _webhook_url_candidates(target_url)
        )
    except ValueError:  # Malformed URL/IPv6 bracket errors reject signature as False.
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
