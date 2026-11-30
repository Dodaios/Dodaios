"""The sentinel the brain appends to ask the host to end a call.

Pure data, so the brain's output filter and the chat channels can strip it without
importing the voice stack (:mod:`dodaios.speech.hangup` decides what to do with it).
"""

from __future__ import annotations

from typing import Final

END_CALL_SIGNAL: Final[str] = "[[END_CALL]]"
