"""Zero-LLM deterministic fast-path for current local time and date queries.

Answers simple current-time and current-date questions locally in the user's
resolved locale across five languages (``de``, ``en``, ``es``, ``pt``, ``zh``)
without invoking any LLM provider or spending tokens.

Conservative by design: only complete, unambiguous current-clock / current-date
utterances match. Queries naming another city or timezone ("what time is it in
Tokyo?"), asking about events/alarms/weather, or combining another question
always return ``None`` and fall through to the full brain turn.

Pure stdlib (no OS locale dependency for weekday/month formatting), so output
is identical on Windows, macOS, and Linux including headless servers.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Final, Literal

ClockQueryKind = Literal["time", "date", "datetime"]

CLOCK_LOCALES: Final[tuple[str, ...]] = ("de", "en", "es", "pt", "zh")

__all__ = [
    "CLOCK_LOCALES",
    "ClockQueryKind",
    "answer_local_clock_query",
    "classify_clock_query",
    "format_local_clock_reply",
]

# Leading wake/courtesy wrappers stripped before exact phrase lookup.
_LEADING_WRAPPER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:hey|hi|ok|okay|oi|ola|hola|hallo|jarvis|please|bitte|por favor|"  # i18n-allow
    r"请问|麻烦)[\s,，]*)+",  # i18n-allow
    re.IGNORECASE,
)

# Trailing courtesy / immediacy words stripped before exact phrase lookup.
_TRAILING_WRAPPER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[\s,，]*(?:please|bitte|por favor|right now|now|agora|ahora|jetzt|"  # i18n-allow
    r"jarvis|呢|吗|呀|吧))+$",  # i18n-allow
    re.IGNORECASE,
)

_APOSTROPHE_RE: Final[re.Pattern[str]] = re.compile(r"['’`]+")
_PUNCT_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"[\"“”¿¡?!.,:;()\[\]{}。！？，、；：\-]+")
_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")

_QUERY_TABLE: Final[dict[str, tuple[ClockQueryKind, str]]] = {
    # English — time
    "what time is it": ("time", "en"),
    "whats the time": ("time", "en"),
    "what is the time": ("time", "en"),
    "current time": ("time", "en"),
    "tell me the time": ("time", "en"),
    "can you tell me the time": ("time", "en"),
    "could you tell me the time": ("time", "en"),
    "do you have the time": ("time", "en"),
    # English — date
    "what day is it": ("date", "en"),
    "what day is today": ("date", "en"),
    "whats todays date": ("date", "en"),
    "what is todays date": ("date", "en"),
    "whats the date": ("date", "en"),
    "what is the date": ("date", "en"),
    "what date is it": ("date", "en"),
    "what is the date today": ("date", "en"),
    "whats the date today": ("date", "en"),
    "current date": ("date", "en"),
    "todays date": ("date", "en"),
    "what day of the week is it": ("date", "en"),
    "what day of the week is today": ("date", "en"),
    # English — date + time
    "whats the date and time": ("datetime", "en"),
    "what is the date and time": ("datetime", "en"),
    "current date and time": ("datetime", "en"),
    "date and time": ("datetime", "en"),
    "what day and time is it": ("datetime", "en"),
    # Portuguese — time
    "que horas sao": ("time", "pt"),  # i18n-allow
    "que hora e": ("time", "pt"),  # i18n-allow
    "qual e a hora": ("time", "pt"),  # i18n-allow
    "qual a hora": ("time", "pt"),  # i18n-allow
    "hora atual": ("time", "pt"),  # i18n-allow
    "me diz as horas": ("time", "pt"),  # i18n-allow
    "me diga as horas": ("time", "pt"),  # i18n-allow
    "diz me as horas": ("time", "pt"),  # i18n-allow
    "pode me dizer as horas": ("time", "pt"),  # i18n-allow
    "podes dizer me as horas": ("time", "pt"),  # i18n-allow
    "quais sao as horas": ("time", "pt"),  # i18n-allow
    "que horas tem": ("time", "pt"),  # i18n-allow
    # Portuguese — date
    "que dia e hoje": ("date", "pt"),  # i18n-allow
    "que dia e": ("date", "pt"),  # i18n-allow
    "qual e a data de hoje": ("date", "pt"),  # i18n-allow
    "qual a data de hoje": ("date", "pt"),  # i18n-allow
    "qual e a data": ("date", "pt"),  # i18n-allow
    "qual a data": ("date", "pt"),  # i18n-allow
    "data de hoje": ("date", "pt"),  # i18n-allow
    "data atual": ("date", "pt"),  # i18n-allow
    "que dia da semana e hoje": ("date", "pt"),  # i18n-allow
    "que dia da semana e": ("date", "pt"),  # i18n-allow
    "em que dia estamos": ("date", "pt"),  # i18n-allow
    # Portuguese — date + time
    "data e hora": ("datetime", "pt"),  # i18n-allow
    "data e hora atual": ("datetime", "pt"),  # i18n-allow
    "qual a data e hora": ("datetime", "pt"),  # i18n-allow
    "qual e a data e hora": ("datetime", "pt"),  # i18n-allow
    "que dia e que horas sao": ("datetime", "pt"),  # i18n-allow
    # German — time
    "wie spat ist es": ("time", "de"),  # i18n-allow
    "wieviel uhr ist es": ("time", "de"),  # i18n-allow
    "wie viel uhr ist es": ("time", "de"),  # i18n-allow
    "aktuelle uhrzeit": ("time", "de"),  # i18n-allow
    "sag mir die uhrzeit": ("time", "de"),  # i18n-allow
    "welche uhrzeit ist es": ("time", "de"),  # i18n-allow
    "welche uhrzeit haben wir": ("time", "de"),  # i18n-allow
    "kannst du mir die uhrzeit sagen": ("time", "de"),  # i18n-allow
    # German — date
    "welches datum haben wir": ("date", "de"),  # i18n-allow
    "welches datum haben wir heute": ("date", "de"),  # i18n-allow
    "welches datum ist heute": ("date", "de"),  # i18n-allow
    "welches datum ist": ("date", "de"),  # i18n-allow
    "welcher tag ist heute": ("date", "de"),  # i18n-allow
    "welcher wochentag ist heute": ("date", "de"),  # i18n-allow
    "was fur ein tag ist heute": ("date", "de"),  # i18n-allow
    "aktuelles datum": ("date", "de"),  # i18n-allow
    "heutiges datum": ("date", "de"),  # i18n-allow
    # German — date + time
    "datum und uhrzeit": ("datetime", "de"),  # i18n-allow
    "aktuelles datum und uhrzeit": ("datetime", "de"),  # i18n-allow
    "welches datum und welche uhrzeit haben wir": ("datetime", "de"),  # i18n-allow
    # Spanish — time
    "que hora es": ("time", "es"),
    "que horas son": ("time", "es"),
    "cual es la hora": ("time", "es"),
    "hora actual": ("time", "es"),
    "dime la hora": ("time", "es"),
    "me dices la hora": ("time", "es"),
    "me puedes decir la hora": ("time", "es"),
    "puedes decirme la hora": ("time", "es"),
    # Spanish — date
    "que dia es hoy": ("date", "es"),
    "que dia es": ("date", "es"),
    "cual es la fecha de hoy": ("date", "es"),
    "cual es la fecha": ("date", "es"),
    "que fecha es hoy": ("date", "es"),
    "fecha de hoy": ("date", "es"),
    "fecha actual": ("date", "es"),
    "que dia de la semana es hoy": ("date", "es"),
    "a que dia estamos": ("date", "es"),
    # Spanish — date + time
    "fecha y hora": ("datetime", "es"),
    "fecha y hora actual": ("datetime", "es"),
    "cual es la fecha y hora": ("datetime", "es"),
    "que dia y hora es": ("datetime", "es"),
    # Chinese — time
    "现在几点": ("time", "zh"),  # i18n-allow
    "现在几点了": ("time", "zh"),  # i18n-allow
    "现在是几点": ("time", "zh"),  # i18n-allow
    "几点了": ("time", "zh"),  # i18n-allow
    "几点": ("time", "zh"),  # i18n-allow
    "当前时间": ("time", "zh"),  # i18n-allow
    "现在什么时间": ("time", "zh"),  # i18n-allow
    "现在的时间": ("time", "zh"),  # i18n-allow
    "现在时间": ("time", "zh"),  # i18n-allow
    # Chinese — date
    "今天几号": ("date", "zh"),  # i18n-allow
    "今天是几号": ("date", "zh"),  # i18n-allow
    "今天星期几": ("date", "zh"),  # i18n-allow
    "今天是星期几": ("date", "zh"),  # i18n-allow
    "今天周几": ("date", "zh"),  # i18n-allow
    "今天是周几": ("date", "zh"),  # i18n-allow
    "今天礼拜几": ("date", "zh"),  # i18n-allow
    "今天是什么日期": ("date", "zh"),  # i18n-allow
    "今天什么日期": ("date", "zh"),  # i18n-allow
    "今天的日期": ("date", "zh"),  # i18n-allow
    "当前日期": ("date", "zh"),  # i18n-allow
    "今天日期": ("date", "zh"),  # i18n-allow
    # Chinese — date + time
    "现在日期和时间": ("datetime", "zh"),  # i18n-allow
    "当前日期和时间": ("datetime", "zh"),  # i18n-allow
    "日期和时间": ("datetime", "zh"),  # i18n-allow
    "现在几点今天几号": ("datetime", "zh"),  # i18n-allow
    "今天几号现在几点": ("datetime", "zh"),  # i18n-allow
}

_WEEKDAYS: Final[dict[str, tuple[str, ...]]] = {
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "pt": (
        "segunda-feira",  # i18n-allow
        "terça-feira",  # i18n-allow
        "quarta-feira",  # i18n-allow
        "quinta-feira",  # i18n-allow
        "sexta-feira",  # i18n-allow
        "sábado",  # i18n-allow
        "domingo",  # i18n-allow
    ),
    "de": (
        "Montag",  # i18n-allow
        "Dienstag",  # i18n-allow
        "Mittwoch",  # i18n-allow
        "Donnerstag",  # i18n-allow
        "Freitag",  # i18n-allow
        "Samstag",  # i18n-allow
        "Sonntag",  # i18n-allow
    ),
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
    "zh": ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"),  # i18n-allow
}

_MONTHS: Final[dict[str, tuple[str, ...]]] = {
    "en": (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ),
    "pt": (
        "janeiro", "fevereiro", "março", "abril", "maio", "junho",  # i18n-allow
        "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",  # i18n-allow
    ),
    "de": (
        "Januar", "Februar", "März", "April", "Mai", "Juni",  # i18n-allow
        "Juli", "August", "September", "Oktober", "November", "Dezember",  # i18n-allow
    ),
    "es": (
        "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ),
    "zh": (
        "1月", "2月", "3月", "4月", "5月", "6月",  # i18n-allow
        "7月", "8月", "9月", "10月", "11月", "12月",  # i18n-allow
    ),
}


def _normalize_query(text: str) -> str:
    """Fold Latin diacritics, strip punctuation, and trim courtesy wrappers."""
    if not text or not text.strip():
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    no_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    folded = no_marks.replace("ß", "ss").lower()  # i18n-allow
    cleaned = _APOSTROPHE_RE.sub("", folded)
    cleaned = _PUNCT_STRIP_RE.sub(" ", cleaned)
    cleaned = _SPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return ""
    # Strip trailing/leading wrappers cleanly without touching core tokens.
    stripped = _LEADING_WRAPPER_RE.sub("", cleaned).strip()
    stripped = _TRAILING_WRAPPER_RE.sub("", stripped).strip()
    # Keep CJK strings compact without internal spaces inserted by punctuation.
    compact_cjk = stripped.replace(" ", "")
    if compact_cjk in _QUERY_TABLE:
        return compact_cjk
    return stripped or cleaned


def _resolve_locale(language: str | None, fallback: str) -> str:
    raw = str(language or "").strip().lower().replace("_", "-")
    primary = raw.split("-", 1)[0] if raw else ""
    if primary in CLOCK_LOCALES:
        return primary
    return fallback if fallback in CLOCK_LOCALES else "en"


def classify_clock_query(text: str) -> tuple[ClockQueryKind, str] | None:
    """Return ``(kind, detected_locale)`` for a simple clock/date query, else ``None``."""
    normalized = _normalize_query(text)
    if not normalized:
        return None
    return _QUERY_TABLE.get(normalized)


def _format_time(dt: datetime, locale: str) -> str:
    hh_mm = f"{dt.hour:02d}:{dt.minute:02d}"
    if locale == "de":
        return f"Es ist {hh_mm} Uhr."  # i18n-allow
    if locale == "pt":
        verb = "É" if dt.hour == 1 else "São"  # i18n-allow
        return f"{verb} {hh_mm}."
    if locale == "es":
        prefix = "Es la" if dt.hour == 1 else "Son las"
        return f"{prefix} {hh_mm}."
    if locale == "zh":
        return f"现在是{dt.hour:02d}点{dt.minute:02d}分。"  # i18n-allow
    return f"It's {hh_mm}."


def _format_date(dt: datetime, locale: str) -> str:
    weekday = _WEEKDAYS[locale][dt.weekday()]
    month = _MONTHS[locale][dt.month - 1]
    if locale == "de":
        return f"Heute ist {weekday}, der {dt.day}. {month} {dt.year}."  # i18n-allow
    if locale == "pt":
        return f"Hoje é {weekday}, {dt.day} de {month} de {dt.year}."  # i18n-allow
    if locale == "es":
        return f"Hoy es {weekday}, {dt.day} de {month} de {dt.year}."
    if locale == "zh":
        return f"今天是{dt.year}年{dt.month}月{dt.day}日，{weekday}。"  # i18n-allow
    return f"Today is {weekday}, {month} {dt.day}, {dt.year}."


def format_local_clock_reply(
    kind: ClockQueryKind,
    *,
    language: str = "en",
    now: datetime | None = None,
) -> str:
    """Format a deterministic, natural spoken answer for ``kind`` in ``language``."""
    dt = now if now is not None else datetime.now().astimezone()
    locale = _resolve_locale(language, "en")
    if kind == "time":
        return _format_time(dt, locale)
    if kind == "date":
        return _format_date(dt, locale)
    date_part = _format_date(dt, locale)
    time_part = _format_time(dt, locale)
    sep = "" if locale == "zh" else " "
    return f"{date_part}{sep}{time_part}"


def answer_local_clock_query(
    text: str,
    *,
    language: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """Return a zero-LLM answer for a simple local time/date question, or ``None``."""
    classified = classify_clock_query(text)
    if classified is None:
        return None
    kind, detected_locale = classified
    locale = _resolve_locale(language, detected_locale)
    return format_local_clock_reply(kind, language=locale, now=now)
