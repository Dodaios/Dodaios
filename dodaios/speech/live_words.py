"""Local vocabulary for transcript text that bypasses the STT provider wrapper."""

from __future__ import annotations

import logging
import re
from dataclasses import replace

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.redact import redact_secrets

log = logging.getLogger(__name__)
_TOKEN = re.compile(r"\w+")


def user_words(text: str, language: str | None = None) -> str:
    """Correct a complete user snapshot, never a tool argument or assistant line."""
    if not text:
        return text
    try:
        from dodaios.speech.stt_dictionary import get_corrector

        return get_corrector().correct(text, language)
    except Exception:  # broad-except: a broken optional dictionary must not end the call
        log.debug("Transcript dictionary unavailable", exc_info=True)
        return text


def display_caption(caption: VoiceTranscriptUpdated) -> VoiceTranscriptUpdated:
    """Keep the original transcript for subsequent deltas and control decisions."""
    if caption.role != "user" or caption.segment_id.startswith("typed-"):
        return caption
    text = user_words(caption.text)
    if text == caption.text:
        return caption
    return replace(caption, text=redact_secrets(text))


def stable_spelling(earlier: str, previous: str, current: str) -> str:
    """Keep a confirmed dictionary spelling through a one-letter onset revision.

    Two different growing hypotheses must agree on the same listed alias,
    with the same neighboring words. A new number, ordinary word, registered
    spelling or a more substantial revision always wins. No history is used
    across speakers or turns. Only the displayed and archived text uses this.
    """
    if not earlier or not previous or earlier == previous:
        return current
    if current.startswith(previous):
        return current
    before = _TOKEN.findall(previous)
    older = _TOKEN.findall(earlier)
    now = list(_TOKEN.finditer(current))
    for i in range(1, min(len(older), len(before), len(now)) - 1):
        alias = before[i]
        if len(alias) < 6 or older[i - 1:i + 2] != before[i - 1:i + 2]:
            continue
        if now[i - 1][0] != before[i - 1] or now[i + 1][0] != before[i + 1]:
            continue
        word = now[i][0]
        if not word.isalpha() or word[1:] != alias[1:] or word[0] == alias[0]:
            continue
        try:
            from dodaios.speech.stt_dictionary import get_corrector

            target = get_corrector().revision_target(alias, word)
        except Exception:  # broad-except: a missing dictionary must leave the new revision intact
            log.debug("Live transcript revision unavailable", exc_info=True)
            return current
        if target:
            return current[:now[i].start()] + target + current[now[i].end():]
    return current
