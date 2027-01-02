"""Deterministic, zero-LLM text extractors for untrusted connector content."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_MAX_SCAN_CHARS: Final[int] = 8000

_ANGLE_EMAIL_RE: Final[re.Pattern[str]] = re.compile(r"<([^<>\s@]+@[^<>\s@]+)>")
_PLAIN_EMAIL_RE: Final[re.Pattern[str]] = re.compile(r"[\w.+%-]+@[\w.-]+\.[a-zA-Z]{2,}")
_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://\S+", re.IGNORECASE)
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]{3,}")

_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "the", "and", "for", "with", "from", "this", "that", "your", "you", "are",
        "was", "were", "will", "have", "has", "had", "not", "but", "can", "could",
        "would", "should", "about", "into", "our", "out", "all", "any", "how",
        "who", "what", "when", "where", "why", "fwd", "please", "thanks", "thank",
        "hello", "regards", "best", "just", "also", "been", "being", "their",
        "there", "here", "then", "than", "some", "more", "very", "such", "each",
    }
)

_BOT_TOKENS: Final[tuple[str, ...]] = (
    "noreply",
    "no-reply",
    "no_reply",
    "donotreply",
    "do-not-reply",
    "do_not_reply",
    "mailer-daemon",
    "postmaster@",
    "notifications@",
    "notification@",
    "automated@",
    "alerts@",
    "bounces@",
    "[bot]",
    "dependabot",
    "renovate",
    "github-actions",
)

_BULK_PRECEDENCE: Final[frozenset[str]] = frozenset({"bulk", "list", "junk", "auto_reply"})

_DIRECT_ASK_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"can you|could you|would you|will you|"
    r"please confirm|please review|please share|please send|please advise|please approve|"
    r"let me know|let us know|"
    r"what do you think|do you think|thoughts|"
    r"need your|waiting on your|awaiting your|your input|your feedback|your approval|"
    r"are you available|does that work|works for you"
    r")\b",
    re.IGNORECASE,
)

_PROMO_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"unsubscribe|promo code|flash sale|limited offer|special offer|exclusive deal|"
    r"black friday|deal of the day|save up to|book now and save|newsletter|advertisement|"
    r"discount code|coupon"
    r")\b|\d{1,2}%\s*off\b",
    re.IGNORECASE,
)

_BOOKING_PHRASE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"booking confirmed|booking confirmation|reservation confirmed|reservation confirmation|"
    r"appointment confirmed|appointment confirmation|flight confirmation|hotel confirmation|"
    r"train ticket|rail ticket|boarding pass|e-ticket|itinerary|table reservation|"
    r"confirmation code|confirmation number|booking reference|check-in opens|pnr"
    r")\b",
    re.IGNORECASE,
)

_TRAVEL_NOUN_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:flight|train|hotel|car rental|restaurant|dentist|doctor|"
    r"clinic|appointment|reservation)\b",
    re.IGNORECASE,
)

_CONFIRM_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:confirmed|confirmation|booking|reference|departs|departure|arrival|check-in|locator)\b",
    re.IGNORECASE,
)

_OOO_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"ooo|out of office|out-of-office|vacation|holiday|pto|annual leave|"
    r"sick leave|parental leave|time off|day off|on leave|off work"
    r")\b",
    re.IGNORECASE,
)

_ISO_DT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[T ](?P<H>\d{2}):(?P<M>\d{2})"
    r"(?::(?P<S>\d{2}))?(?P<tz>Z|[+-]\d{2}:?\d{2})?\b"
)

_EU_DT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?P<d>\d{2})\.(?P<m>\d{2})\.(?P<y>\d{4})(?:,\s*|\s+at\s+|\s+)"
    r"(?P<H>\d{1,2}):(?P<M>\d{2})(?:\s*(?P<ampm>am|pm))?\b",
    re.IGNORECASE,
)

_WEEKDAY_MAP: Final[dict[str, int]] = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}

_WEEKDAY_TIME_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?P<wd>mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|"
    r"thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
    r"(?:,\s*|\s+)(?P<at>at\s+)?(?P<H>\d{1,2})(?::(?P<M>\d{2}))?(?:\s*(?P<ampm>am|pm))?\b",
    re.IGNORECASE,
)

_RELATIVE_DAY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?P<day>today|tomorrow)(?:,\s*|\s+)(?P<at>at\s+)?"
    r"(?P<H>\d{1,2})(?::(?P<M>\d{2}))?(?:\s*(?P<ampm>am|pm))?\b",
    re.IGNORECASE,
)


def normalize_email(raw: str) -> str:
    """Extract and lowercase a canonical email address or identifier."""
    text = (raw or "").strip()
    if not text:
        return ""
    if text.lower().startswith("mailto:"):
        text = text[7:].strip()
    angle = _ANGLE_EMAIL_RE.search(text)
    if angle:
        return angle.group(1).strip().lower()
    plain = _PLAIN_EMAIL_RE.search(text)
    if plain:
        return plain.group(0).strip().lower()
    return text.lower()


def tokenize_topic(text: str) -> frozenset[str]:
    """Return normalized meaningful word tokens for topic overlap matching."""
    cleaned = _URL_RE.sub(" ", (text or "")[:_MAX_SCAN_CHARS]).lower()
    return frozenset(tok for tok in _TOKEN_RE.findall(cleaned) if tok not in _STOPWORDS)


def stable_hash(*parts: str) -> str:
    """Deterministic SHA-256 hex digest over ordered text parts."""
    payload = "\x1f".join(str(part) for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def is_bot_sender(sender: str, headers: dict[str, str] | None = None) -> bool:
    """Return ``True`` when the sender or mail headers indicate automated traffic."""
    raw_lower = (sender or "").strip().lower()
    addr = normalize_email(sender)
    if any(token in raw_lower or token in addr for token in _BOT_TOKENS):
        return True
    if not headers:
        return False
    lowered = {k.strip().lower(): str(v or "").strip().lower() for k, v in headers.items()}
    auto_sub = lowered.get("auto-submitted", "")
    if auto_sub and auto_sub != "no":
        return True
    if lowered.get("precedence", "") in _BULK_PRECEDENCE:
        return True
    return bool(lowered.get("x-auto-response-suppress", ""))


def has_direct_question(subject: str, snippet: str) -> bool:
    """Return ``True`` when subject or snippet contains a question or direct ask."""
    combined = f"{subject or ''} {snippet or ''}"[:_MAX_SCAN_CHARS]
    without_urls = _URL_RE.sub(" ", combined)
    if "?" in without_urls:
        return True
    return bool(_DIRECT_ASK_RE.search(without_urls))


def is_booking_or_travel(subject: str, snippet: str) -> bool:
    """Return ``True`` for non-promotional booking, travel, or appointment confirmations."""
    combined = f"{subject or ''} {snippet or ''}"[:_MAX_SCAN_CHARS]
    if _PROMO_RE.search(combined):
        return False
    if _BOOKING_PHRASE_RE.search(combined):
        return True
    return bool(_TRAVEL_NOUN_RE.search(combined) and _CONFIRM_CUE_RE.search(combined))


def is_ooo_title(title: str) -> bool:
    """Return ``True`` when a calendar title represents out-of-office or vacation time."""
    return bool(_OOO_RE.search((title or "")[:512]))


def _resolve_tz(tz_name: str) -> ZoneInfo | timezone:
    name = (tz_name or "").strip()
    if not name or name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):  # unknown tz name safely falls back to UTC
        return UTC


def _to_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _parse_tz_offset(tz_str: str | None, default_tz: ZoneInfo | timezone) -> ZoneInfo | timezone:
    if not tz_str:
        return default_tz
    if tz_str.upper() == "Z":
        return UTC
    compact = tz_str.replace(":", "")
    sign = 1 if compact[0] == "+" else -1
    hours = int(compact[1:3])
    minutes = int(compact[3:5])
    return timezone(timedelta(minutes=sign * (hours * 60 + minutes)))


def _resolve_hour_minute(
    hour_str: str, minute_str: str | None, ampm: str | None
) -> tuple[int, int] | None:
    hour = int(hour_str)
    minute = int(minute_str) if minute_str is not None else 0
    if minute < 0 or minute > 59:
        return None
    if ampm:
        suffix = ampm.lower()
        if hour < 1 or hour > 12:
            return None
        if suffix == "pm" and hour != 12:
            hour += 12
        elif suffix == "am" and hour == 12:
            hour = 0
    elif hour < 0 or hour > 23:
        return None
    return hour, minute


def _extract_iso_and_eu(
    text: str, local_tz: ZoneInfo | timezone
) -> list[datetime]:
    found: list[datetime] = []
    for match in _ISO_DT_RE.finditer(text):
        tzinfo = _parse_tz_offset(match.group("tz"), local_tz)
        try:
            dt = datetime(
                int(match.group("y")),
                int(match.group("m")),
                int(match.group("d")),
                int(match.group("H")),
                int(match.group("M")),
                int(match.group("S") or "0"),
                tzinfo=tzinfo,
            )
        except ValueError:  # invalid calendar date literal in untrusted text is skipped
            continue
        found.append(dt.astimezone(UTC))
    for match in _EU_DT_RE.finditer(text):
        hm = _resolve_hour_minute(match.group("H"), match.group("M"), match.group("ampm"))
        if hm is None:
            continue
        try:
            dt = datetime(
                int(match.group("y")),
                int(match.group("m")),
                int(match.group("d")),
                hm[0],
                hm[1],
                tzinfo=local_tz,
            )
        except ValueError:  # invalid calendar date literal in untrusted text is skipped
            continue
        found.append(dt.astimezone(UTC))
    return found


def _extract_relative_and_weekday(
    text: str, ref_local: datetime, local_tz: ZoneInfo | timezone
) -> list[datetime]:
    found: list[datetime] = []
    for match in _RELATIVE_DAY_RE.finditer(text):
        if not (match.group("at") or match.group("M") is not None or match.group("ampm")):
            continue
        hm = _resolve_hour_minute(match.group("H"), match.group("M"), match.group("ampm"))
        if hm is None:
            continue
        offset_days = 1 if match.group("day").lower() == "tomorrow" else 0
        target_date = ref_local.date() + timedelta(days=offset_days)
        dt = datetime(
            target_date.year, target_date.month, target_date.day, hm[0], hm[1], tzinfo=local_tz
        )
        found.append(dt.astimezone(UTC))
    for match in _WEEKDAY_TIME_RE.finditer(text):
        if not (match.group("at") or match.group("M") is not None or match.group("ampm")):
            continue
        hm = _resolve_hour_minute(match.group("H"), match.group("M"), match.group("ampm"))
        if hm is None:
            continue
        target_wd = _WEEKDAY_MAP[match.group("wd").lower()]
        delta_days = (target_wd - ref_local.weekday()) % 7
        target_date = ref_local.date() + timedelta(days=delta_days)
        dt = datetime(
            target_date.year, target_date.month, target_date.day, hm[0], hm[1], tzinfo=local_tz
        )
        if delta_days == 0 and dt < ref_local:
            dt = dt + timedelta(days=7)
        found.append(dt.astimezone(UTC))
    return found


def extract_explicit_datetimes(
    text: str, *, reference_utc: datetime, tz_name: str = "UTC"
) -> tuple[datetime, ...]:
    """Extract explicit UTC datetimes within [-1d, +14d] of ``reference_utc``."""
    snippet = (text or "")[:_MAX_SCAN_CHARS]
    if not snippet.strip():
        return ()
    ref_utc = _to_utc(reference_utc)
    local_tz = _resolve_tz(tz_name)
    ref_local = ref_utc.astimezone(local_tz)
    candidates = _extract_iso_and_eu(snippet, local_tz)
    candidates.extend(_extract_relative_and_weekday(snippet, ref_local, local_tz))
    low = ref_utc - timedelta(days=1)
    high = ref_utc + timedelta(days=14)
    in_window = {dt for dt in candidates if low <= dt <= high}
    return tuple(sorted(in_window))


__all__ = [
    "extract_explicit_datetimes",
    "has_direct_question",
    "is_booking_or_travel",
    "is_bot_sender",
    "is_ooo_title",
    "normalize_email",
    "stable_hash",
    "tokenize_topic",
]
