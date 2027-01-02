"""The one list of languages the backend speaks, and the names of the rest.

Two different questions, kept apart on purpose:

* **Which languages have translated system phrases?** ``SUPPORTED_LOCALES``.
  Every canned status, error and fallback sentence exists in these, and a
  JSON catalog under ``dodaios/i18n/locales/`` holds them. Adding a language
  to the canned phrases means adding one catalog file and one code here.
* **Which language is the person speaking?** Any language at all. The model
  answers in it; only the canned phrases are limited to the list above, and
  for every other language they fall back to English (``DEFAULT_LOCALE``),
  never to whichever supported language happens to look closest.

Forensic 2026-10-19: a person chatting in Turkish got errors in German, then
Portuguese, then English, because Turkish ö/ü scored as German and ç as
Portuguese, and every failure path picked its own fallback.
"""

from __future__ import annotations

from collections.abc import Collection

#: Languages with a full set of translated system phrases (the catalog files).
SUPPORTED_LOCALES: tuple[str, ...] = ("de", "en", "es", "fr", "it", "ja", "pt", "ru", "tr")

#: The language of every system phrase when the person's language has no
#: translation or cannot be told. One constant for every layer.
DEFAULT_LOCALE = "en"

#: English names of the supported languages, as the model is told them.
SUPPORTED_LANGUAGE_NAMES: dict[str, str] = {
    "de": "German",
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "ja": "Japanese",
    "pt": "European Portuguese",
    "ru": "Russian",
    "tr": "Turkish",
}

#: English names of languages the detector can recognise but that have no
#: translated system phrases. The model is still told to answer in them.
OTHER_LANGUAGE_NAMES: dict[str, str] = {
    "ar": "Arabic",
    "cs": "Czech",
    "el": "Greek",
    "fa": "Persian",
    "he": "Hebrew",
    "hi": "Hindi",
    "hu": "Hungarian",
    "ko": "Korean",
    "nl": "Dutch",
    "pl": "Polish",
    "ro": "Romanian",
    "th": "Thai",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
    "zh": "Chinese",
}

LANGUAGE_NAMES: dict[str, str] = {**SUPPORTED_LANGUAGE_NAMES, **OTHER_LANGUAGE_NAMES}

#: Reply languages without translated system phrases: answers and speech use
#: them, while fixed phrases (errors, confirmations) stay ``DEFAULT_LOCALE``.
REPLY_ONLY_LANGUAGES: tuple[str, ...] = ()

#: Everything a person can choose as reply language; "auto" mirrors theirs.
REPLY_LANGUAGE_CHOICES: tuple[str, ...] = ("auto", *SUPPORTED_LOCALES, *REPLY_ONLY_LANGUAGES)


def _primary_subtag(code: object) -> str:
    """Normalise a locale or BCP-47 tag to its lowercase primary language subtag."""
    raw = str(code or "").strip().lower()
    if not raw:
        return ""
    return raw.replace("_", "-").split("-", 1)[0]


def is_supported_locale(code: object) -> bool:
    """True when *code* has translated system phrases."""
    return isinstance(code, str) and _primary_subtag(code) in SUPPORTED_LOCALES


def is_known_language(code: object) -> bool:
    """True when *code* names a language the model can be told to answer in."""
    return isinstance(code, str) and _primary_subtag(code) in LANGUAGE_NAMES


def phrase_locale(code: object) -> str:
    """The catalog language for a person's language: itself, else English."""
    value = _primary_subtag(code)
    return value if value in SUPPORTED_LOCALES else DEFAULT_LOCALE


def phrase_locale_in(code: object, available: Collection[str]) -> str:
    """:func:`phrase_locale`, clamped to the languages one module has its own table for.

    A few runtime-voice modules keep their own per-language wording tables.
    Until a table gains a language, that language reads English there (the one
    fallback language) instead of an empty pool or a missing key.
    """
    value = phrase_locale(code)
    return value if value in available else DEFAULT_LOCALE


def language_name(code: object) -> str | None:
    """The English name of a known language code, or None."""
    return LANGUAGE_NAMES.get(_primary_subtag(code))
