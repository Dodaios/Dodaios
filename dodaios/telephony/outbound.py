"""Outbound calling via the Twilio REST API (``twilio.rest.Client``).

This is the **Chunk C** half of the contacts feature: a contact-agnostic engine
that dials a *raw* E.164 number and lets Jarvis speak an opening line, then
converse — reusing the entire inbound conversation path (``call.py`` +
the ``/api/telephony/media`` Media Streams socket). No knowledge of contacts
lives here; the caller passes a bare number.

The mechanism mirrors the inbound path exactly:

  1. ``place_call`` issues ``client.calls.create(to, from_, url=…)`` where ``url``
     points back at the existing ``/api/telephony/voice`` webhook. The ``opening``
     rides along as a URL query parameter (``place_call`` is a stateless function
     with no access to the call registry, and the per-call secret is minted
     server-side by the webhook once Twilio supplies the ``CallSid``).
  2. When the callee answers, Twilio fetches that webhook, which returns
     ``<Connect><Stream>`` TwiML carrying ``direction=outbound`` + the ``opening``
     (plus the per-call secret) and pointing at the media socket.
  3. The realtime session is told the opening as the call's purpose and says it
     first, then the conversation runs like an inbound call.

Cloud-first doctrine: the ``twilio`` SDK is an OPTIONAL extra
(``pip install -e .[telephony]``). When it is absent or the account is not
configured, ``place_call`` raises :class:`TelephonyProvisionError` with a clear
English message — the same graceful guard as ``provisioning.py`` (AD-T8) — so the
caller can degrade to a logged no-op rather than crash (AP-12: the auth token is
always supplied by the caller via ``get_secret``, never hard-coded).
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Iterable
from urllib.parse import urlencode

from .provisioning import TelephonyProvisionError, sdk_failure
from .security import normalize_caller, public_url_for

# Raw E.164: a leading '+' then 7..15 digits (first digit non-zero).
_E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")

# The outbound TwiML webhook reuses the existing inbound voice route — its
# ``<Connect><Stream>`` machinery is identical; only the custom parameters
# (direction/opening) differ. Keep this in sync with telephony_routes.py.
_VOICE_WEBHOOK_PATH = "/api/telephony/voice"

# Safety hygiene: cap outbound call bursts (sliding 60 s window) so a runaway
# loop or prompt-injection cannot spam recipients (UWG § 7 / TCPA hygiene).
_RATE_WINDOW_S = 60.0
_DEFAULT_MAX_CALLS_PER_MINUTE = 10
_MAX_OPENING_CHARS = 500
_OUTBOUND_CALL_TIMESTAMPS: deque[float] = deque()


def reset_outbound_rate_limit() -> None:
    """Clear the process-local outbound call rate-limit window (for tests)."""
    _OUTBOUND_CALL_TIMESTAMPS.clear()


def _client(account_sid: str, auth_token: str):  # noqa: ANN202 - twilio Client type optional
    """Build a twilio ``Client`` or raise ``TelephonyProvisionError``.

    Identical guard to ``provisioning._client``: missing credentials or a missing
    SDK both surface as a clear English ``TelephonyProvisionError`` rather than a
    bare ``ImportError``/``ValueError``.
    """
    if not account_sid or not auth_token:
        raise TelephonyProvisionError("Twilio account SID and auth token are required.")
    try:
        from twilio.rest import Client
    except ImportError as exc:
        raise TelephonyProvisionError(
            "The 'twilio' package is not installed. Install the telephony "
            "extra: pip install -e .[telephony]"
        ) from exc
    return Client(account_sid, auth_token)


def phone_voice_ready(cfg: object) -> bool:
    """Whether a realtime session could talk on a phone line under ``cfg``.

    The telephony-side door to ``dodaios.realtime.factory.realtime_phone_ready``
    for callers that may reach telephony but not the realtime stack (the
    ``call-contact`` plugin). Reads credentials; call it off the event loop.
    """
    from dodaios.realtime.factory import realtime_phone_ready

    return realtime_phone_ready(cfg)


def _check_do_not_call_list(
    to: str, do_not_call_numbers: Iterable[str] | None
) -> None:
    """Refuse dialing when ``to`` matches any number in ``do_not_call_numbers``."""
    if not do_not_call_numbers:
        return
    blocked = {
        norm for item in do_not_call_numbers if (norm := normalize_caller(str(item)))
    }
    if to in blocked:
        raise TelephonyProvisionError(
            "Outbound call refused: destination number is on the do-not-call list."
        )


def _enforce_outbound_rate_limit(max_calls_per_minute: int) -> None:
    """Enforce the process-local sliding-window outbound call burst limit."""
    if max_calls_per_minute <= 0:
        return
    now = time.monotonic()
    while _OUTBOUND_CALL_TIMESTAMPS and now - _OUTBOUND_CALL_TIMESTAMPS[0] >= _RATE_WINDOW_S:
        _OUTBOUND_CALL_TIMESTAMPS.popleft()
    if len(_OUTBOUND_CALL_TIMESTAMPS) >= max_calls_per_minute:
        raise TelephonyProvisionError(
            "Outbound call rate limit reached; wait a minute before placing another call."
        )
    _OUTBOUND_CALL_TIMESTAMPS.append(now)


def place_call(
    *,
    to: str,
    opening: str = "",
    account_sid: str,
    auth_token: str,
    from_number: str,
    public_base_url: str,
    do_not_call: bool = False,
    do_not_call_numbers: Iterable[str] | None = None,
    max_calls_per_minute: int = _DEFAULT_MAX_CALLS_PER_MINUTE,
) -> str:
    """Dial a raw E.164 number; Jarvis speaks ``opening`` first, then converses.

    This is **Contract 2** (frozen — Chunk B codes against this exact signature;
    optional safety/compliance parameters default to backwards-compatible values).

    Args:
        to: The raw destination number in E.164 (e.g. ``+4915112345678``). The
            engine is contact-agnostic — it never resolves a name.
        opening: Optional first line Jarvis speaks once the callee answers. It is
            delivered to the session through the voice webhook (URL query ->
            TwiML ``<Parameter>``) and becomes the purpose of the realtime call.
        account_sid: Twilio Account SID (``AC…``; an identifier, not a secret).
        auth_token: Twilio Auth Token — always supplied by the caller via
            ``get_secret`` (AP-12), never read here from config/env.
        from_number: The owned Twilio number to place the call from (E.164).
        public_base_url: The HTTPS base URL Twilio can reach Jarvis on. The
            outbound TwiML webhook URL is derived from it.
        do_not_call: When ``True``, immediately refuses to dial the recipient.
        do_not_call_numbers: Optional iterable of phone numbers that must never
            be dialed (matched after E.164 normalization).
        max_calls_per_minute: Process-local sliding-window burst cap (0 disables).

    Returns:
        The Twilio ``CallSid`` of the placed call.

    Raises:
        TelephonyProvisionError: with a clear English message when the ``twilio``
            SDK is missing, credentials are absent, the configuration is
            incomplete, ``to``/``from`` are not E.164, ``do_not_call`` blocks
            the call, the rate limit is exceeded, or the REST call fails.
    """
    if do_not_call:
        raise TelephonyProvisionError(
            "Outbound call refused: recipient is marked do-not-call."
        )

    to = (to or "").strip()
    from_number = (from_number or "").strip()
    public_base_url = (public_base_url or "").strip()

    if not _E164_RE.match(to):
        raise TelephonyProvisionError(
            f"Outbound 'to' must be an E.164 number, e.g. +4915112345678; got {to!r}."
        )
    if not _E164_RE.match(from_number):
        raise TelephonyProvisionError(
            "Outbound calling requires a configured E.164 Twilio 'from' number."
        )
    if to == from_number:
        raise TelephonyProvisionError(
            "Outbound 'to' number must differ from the configured 'from' number."
        )
    _check_do_not_call_list(to, do_not_call_numbers)
    if not public_base_url or not public_base_url.startswith(("https://", "http://")):
        raise TelephonyProvisionError(
            "Outbound calling requires 'public_base_url' (the HTTPS URL Twilio can reach)."
        )

    client = _client(account_sid, auth_token)
    _enforce_outbound_rate_limit(max_calls_per_minute)

    clean_opening = " ".join((opening or "").replace("\r", " ").replace("\n", " ").split())
    if len(clean_opening) > _MAX_OPENING_CHARS:
        clean_opening = clean_opening[:_MAX_OPENING_CHARS]

    url = public_url_for(public_base_url, _VOICE_WEBHOOK_PATH)
    if clean_opening:
        url = f"{url}?{urlencode({'opening': clean_opening})}"

    try:
        call = client.calls.create(to=to, from_=from_number, url=url)
    except TelephonyProvisionError:
        raise
    except Exception as exc:  # noqa: BLE001 - twilio raises a wide error tree
        raise sdk_failure("Outbound call failed", exc) from exc

    return getattr(call, "sid", "") or ""


__all__ = ["TelephonyProvisionError", "place_call", "reset_outbound_rate_limit"]
