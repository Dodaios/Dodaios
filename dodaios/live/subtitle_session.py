"""Optional live subtitle translation lifecycle for a voice session."""

from __future__ import annotations

from typing import Any, Literal

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.voice.subtitle_bridge import LiveSubtitleTranslationBridge


class LiveSubtitleSessionMixin:
    _bus: Any
    _transcript: Any

    def _init_subtitle_bridge(self, config: Any) -> None:
        self._subtitle_translations = None
        if self._bus is not None:
            self._subtitle_translations = LiveSubtitleTranslationBridge(
                config,
                attach=self._attach_display_subtitle,
                publish=self._publish_display_subtitle,
            )

    def _attach_display_subtitle(
        self,
        role: Literal["user", "assistant"],
        segment_id: str,
        display_text: str,
        display_language: str,
    ) -> VoiceTranscriptUpdated | None:
        return self._transcript.attach_display_translation(
            role=role,
            segment_id=segment_id,
            display_text=display_text,
            display_language=display_language,
        )

    async def _publish_display_subtitle(self, event: VoiceTranscriptUpdated) -> None:
        if self._bus is None:
            return
        from dodaios.speech.live_words import display_caption

        await self._bus.publish(display_caption(event))

    def _observe_subtitle_caption(self, caption: VoiceTranscriptUpdated) -> None:
        if self._subtitle_translations is not None:
            self._subtitle_translations.observe(caption)

    async def _close_subtitle_bridge(self) -> None:
        if self._subtitle_translations is not None:
            await self._subtitle_translations.aclose()
