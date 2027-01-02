"""Runtime bridge for translated live-caption subtitles.

Caption producers publish the spoken words immediately. This bridge stays out
of that critical path: it waits for a segment to stop revising briefly, asks
the bounded fail-open translator once, and hands the result back through the
producer's own revision store. The original ``text`` — the words used for
speech, history and control decisions — is never mutated.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Final, Literal

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.turn_language import detect_text_language
from dodaios.voice.display_translation import (
    SUBTITLE_SAME,
    SubtitleTranslator,
    needs_subtitle_translation,
    normalize_subtitle_language,
)

log = logging.getLogger(__name__)

DEFAULT_SETTLE_DELAY_S: Final[float] = 0.75
MAX_TRACKED_SEGMENTS: Final[int] = 128

AttachTranslation = Callable[
    [Literal["user", "assistant"], str, str, str], VoiceTranscriptUpdated | None
]
PublishCaption = Callable[[VoiceTranscriptUpdated], Awaitable[None]]


def _caption_source_language(text: str) -> str | None:
    detected = detect_text_language(text)
    return None if detected in ("", "unknown") else detected


class LiveSubtitleTranslationBridge:
    """Debounced subtitle translator for one caption producer/session."""

    def __init__(
        self,
        cfg: Any,
        *,
        attach: AttachTranslation,
        publish: PublishCaption,
        translator: SubtitleTranslator | None = None,
        settle_delay_s: float = DEFAULT_SETTLE_DELAY_S,
        max_tracked: int = MAX_TRACKED_SEGMENTS,
    ) -> None:
        self._cfg = cfg
        self._attach = attach
        self._publish = publish
        self._translator = translator or SubtitleTranslator(self._translate_with_provider)
        self._settle_delay_s = max(0.01, float(settle_delay_s))
        self._max_tracked = max(1, int(max_tracked))
        self._latest: dict[str, VoiceTranscriptUpdated] = {}
        self._generations: dict[str, int] = {}
        self._pending: dict[str, asyncio.Task[None]] = {}
        self._closed = False

    def _target_language(self) -> str:
        speech = getattr(self._cfg, "speech", None)
        return normalize_subtitle_language(
            getattr(speech, "subtitle_language", SUBTITLE_SAME)
        )

    def observe(self, event: VoiceTranscriptUpdated) -> None:
        """Schedule one translation for the latest revision of a caption segment."""
        if self._closed or not event.segment_id or not event.text.strip():
            return
        key = event.segment_id
        target = self._target_language()
        source = _caption_source_language(event.text)
        if event.display_text or not needs_subtitle_translation(
            event.text, target, source_language=source
        ):
            self._cancel(key)
            self._latest.pop(key, None)
            return

        self._latest[key] = event
        generation = self._generations.get(key, 0) + 1
        self._generations[key] = generation
        self._cancel(key)
        while len(self._latest) > self._max_tracked:
            oldest = next(iter(self._latest))
            if oldest == key:
                break
            self._drop(oldest)
        task = asyncio.create_task(
            self._translate_when_settled(key, generation),
            name=f"live-subtitle-{event.session_id}-{event.segment_id}",
        )
        self._pending[key] = task

    def _cancel(self, key: str) -> None:
        task = self._pending.pop(key, None)
        if task is not None and not task.done():
            task.cancel()

    def _drop(self, key: str) -> None:
        self._latest.pop(key, None)
        self._generations.pop(key, None)
        self._cancel(key)

    def _is_current(self, key: str, generation: int) -> bool:
        return not self._closed and self._generations.get(key) == generation

    async def _translate_when_settled(self, key: str, generation: int) -> None:
        current_task = asyncio.current_task()
        try:
            await asyncio.sleep(self._settle_delay_s)
            if not self._is_current(key, generation):
                return
            event = self._latest.get(key)
            if event is None:
                return
            target = self._target_language()
            source = _caption_source_language(event.text)
            translated = await self._translator.translate(
                event.text,
                target_language=target,
                source_language=source,
            )
            if not translated or not self._is_current(key, generation):
                return
            updated = self._attach(event.role, key, translated, target)
            if updated is None or not self._is_current(key, generation):
                return
            # Cancellation must not leave the producer's revision store ahead
            # of the event stream; shield the usually sub-millisecond publish.
            await asyncio.shield(self._publish(updated))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: caption observer stays fail-open
            log.debug("Live subtitle translation bridge failed: %s", exc)
        finally:
            if self._pending.get(key) is current_task:
                self._pending.pop(key, None)
            if self._is_current(key, generation):
                self._latest.pop(key, None)
                self._generations.pop(key, None)

    async def _translate_with_provider(
        self, text: str, target: str, source: str | None
    ) -> str | None:
        """Translate through the existing credential-aware dictation polish chain.

        Reusing that chain keeps one privacy floor (local recognizer => local
        translation unless the user explicitly pins a cloud polish provider) and
        one credential/failure policy. ``translate_to`` runs translation even
        when dictation polish itself is off.
        """
        dictation_cfg = getattr(self._cfg, "dictation", None)
        if dictation_cfg is None:
            return None
        from dodaios.dictation.polish import polish_transcript

        outcome = await polish_transcript(
            text,
            language=source or "unknown",
            cfg=dictation_cfg,
            translate_to=target,
            timeout_s=3.5,
        )
        if outcome.status == "translated":
            return outcome.text
        log.debug(
            "Live subtitle translation unavailable (%s%s)",
            outcome.status,
            f": {outcome.reason}" if outcome.reason else "",
        )
        return None

    async def aclose(self) -> None:
        """Cancel every pending debounce/translation."""
        if self._closed:
            return
        self._closed = True
        tasks = list(self._pending.values())
        for key in list(self._pending):
            self._cancel(key)
        self._latest.clear()
        self._generations.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


__all__ = [
    "DEFAULT_SETTLE_DELAY_S",
    "LiveSubtitleTranslationBridge",
]
