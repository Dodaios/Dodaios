"""Local vocabulary for live captions that bypass the STT provider wrapper."""

from __future__ import annotations

import logging
from dataclasses import replace

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.redact import redact_secrets

log = logging.getLogger(__name__)


def user_words(text: str) -> str:
    """Correct a complete user snapshot, never a tool argument or assistant line."""
    if not text:
        return text
    try:
        from dodaios.speech.stt_dictionary import get_corrector

        return get_corrector().correct(text)
    except Exception:  # broad-except: a broken optional dictionary must not end the call
        log.debug("Live transcript dictionary unavailable", exc_info=True)
        return text


def display_caption(caption: VoiceTranscriptUpdated) -> VoiceTranscriptUpdated:
    """Keep the original transcript for subsequent deltas and control decisions."""
    if caption.role != "user" or caption.segment_id.startswith("typed-"):
        return caption
    text = user_words(caption.text)
    if text == caption.text:
        return caption
    return replace(caption, text=redact_secrets(text))
