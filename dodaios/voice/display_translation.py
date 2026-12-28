"""Optional display-subtitle translation decoupled from spoken reply language.

When ``[speech].subtitle_language`` is ``"same"`` (the default), nothing runs
and live captions show the spoken words untouched. When set to a concrete
language code (for example spoken replies in English with Portuguese subtitles),
:class:`SubtitleTranslator` produces a best-effort, bounded-timeout display
translation without blocking or altering speech playback.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Final

from dodaios.core.config import SUBTITLE_LANGUAGE_CHOICES
from dodaios.i18n.locales import language_name

log = logging.getLogger(__name__)

SUBTITLE_SAME: Final[str] = "same"
DEFAULT_TIMEOUT_S: Final[float] = 4.0
DEFAULT_CACHE_SIZE: Final[int] = 128

TranslateFn = Callable[[str, str, str | None], Awaitable[str | None]]


def normalize_subtitle_language(code: object) -> str:
    """Normalize *code* to a member of ``SUBTITLE_LANGUAGE_CHOICES`` (else ``same``)."""
    raw = str(code or "").strip().lower().replace("_", "-")
    if not raw or raw in (SUBTITLE_SAME, "auto", "off", "none"):
        return SUBTITLE_SAME
    primary = raw.split("-", 1)[0]
    if primary in SUBTITLE_LANGUAGE_CHOICES:
        return primary
    return SUBTITLE_SAME


def _primary(code: object) -> str:
    raw = str(code or "").strip().lower().replace("_", "-")
    return raw.split("-", 1)[0] if raw else ""


def needs_subtitle_translation(
    text: str,
    target_language: str,
    *,
    source_language: str | None = None,
) -> bool:
    """True only when *text* should be translated into a different subtitle language."""
    if not (text or "").strip():
        return False
    target = normalize_subtitle_language(target_language)
    if target == SUBTITLE_SAME:
        return False
    source = _primary(source_language)
    if source and source not in ("auto", "unknown", "und") and source == target:
        return False
    return True


def build_translation_prompt(
    text: str, target_language: str, *, source_language: str | None = None
) -> str:
    """Compact instruction prompt for a fast translation model."""
    target = normalize_subtitle_language(target_language)
    target_label = language_name(target) or target
    source = _primary(source_language)
    source_clause = (
        f" from {language_name(source) or source}"
        if source and source not in ("auto", "unknown", "und")
        else ""
    )
    return (
        f"Translate the following spoken caption{source_clause} into {target_label}. "
        "Keep proper names, code identifiers and technical terms unchanged. "
        "Output only the translated subtitle text, with no commentary or quotes.\n\n"
        f"{text.strip()}"
    )


class SubtitleTranslator:
    """Fail-open, bounded-cache async translator for live voice subtitles."""

    def __init__(
        self,
        translator: TranslateFn | None = None,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_cache: int = DEFAULT_CACHE_SIZE,
    ) -> None:
        self._translator = translator
        self._timeout_s = max(0.1, float(timeout_s))
        self._max_cache = max(1, int(max_cache))
        self._cache: OrderedDict[tuple[str, str], str] = OrderedDict()

    async def translate(
        self,
        text: str,
        *,
        target_language: str,
        source_language: str | None = None,
    ) -> str | None:
        """Return translated display text, or ``None`` when unneeded or unavailable."""
        cleaned = (text or "").strip()
        target = normalize_subtitle_language(target_language)
        if not needs_subtitle_translation(
            cleaned, target, source_language=source_language
        ):
            return None
        if self._translator is None:
            return None

        key = (target, cleaned)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        try:
            translated = await asyncio.wait_for(
                self._translator(cleaned, target, source_language),
                timeout=self._timeout_s,
            )
        except TimeoutError:
            log.debug("Subtitle translation timed out after %.1fs", self._timeout_s)
            return None
        except Exception as exc:  # noqa: BLE001  # broad-except: translation boundary stays fail-open
            log.debug("Subtitle translation failed (%s); keeping original caption", exc)
            return None

        result = (translated or "").strip()
        if not result or result == cleaned:
            return None

        self._cache[key] = result
        self._cache.move_to_end(key)
        while len(self._cache) > self._max_cache:
            self._cache.popitem(last=False)
        return result


__all__ = [
    "DEFAULT_CACHE_SIZE",
    "DEFAULT_TIMEOUT_S",
    "SUBTITLE_SAME",
    "SubtitleTranslator",
    "TranslateFn",
    "build_translation_prompt",
    "needs_subtitle_translation",
    "normalize_subtitle_language",
]
