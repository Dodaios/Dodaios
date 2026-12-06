"""Recognize one outstanding spoken launch across a status-only aside."""

from __future__ import annotations

import re

from dodaios.live.launch_order import requests_launch

# Only complete status questions. A cancellation or a correction in the same
# utterance must never carry an earlier order forward.
_STATUS = re.compile(
    r"(?:did you (?:start|launch|spawn) (?:it|the agent)(?: yet)?|"
    r"is (?:it|the agent) running(?: yet)?|"
    r"hast du (?:jetzt |schon )?(?:den agent(?:en)?|ihn) (?:gestartet|gespawnt)|"  # i18n-allow
    r"(?:läuft|läuft denn) (?:der agent|er)(?: schon)?|"  # i18n-allow
    r"(?:ya )?(?:iniciaste|lanzaste) (?:el agente|al agente)|"
    r"(?:já )?(?:iniciaste|iniciou) o agente)[?!.]*", re.IGNORECASE,
)


def launch_from_turns(turns: list[tuple[str, str]]) -> tuple[str, str] | None:
    for stamp, words in reversed(turns):
        if _STATUS.fullmatch(words):
            continue
        if stamp and requests_launch(words):
            return stamp, words
        break
    return None
