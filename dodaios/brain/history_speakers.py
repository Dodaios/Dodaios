"""Whose turns the prompt history may show (BL-010 T06, AC-07).

A turn is tagged with the speaker it ran as. When the speaker changes, the
other speakers' turns leave the history, so one person's conversation is never
replayed to another. With no speaker in play every turn is the owner's and the
history is returned untouched.
"""

from __future__ import annotations

from dataclasses import dataclass

from dodaios.core.protocols import BrainMessage
from dodaios.memory.vault.models import turn_subject


@dataclass(frozen=True, slots=True)
class SpokenMessage(BrainMessage):
    """A history turn that remembers who spoke it (``Subject.history_tag``).

    Kept out of ``BrainMessage`` itself, which the public SDK mirrors field for
    field. A plain ``BrainMessage`` (a seeded turn) belongs to the owner.
    """

    speaker: str | None = None


def speaker_of_turn() -> str | None:
    """The tag for a turn that starts now."""
    return turn_subject().history_tag


def keep_current_speaker(history: list[BrainMessage]) -> list[BrainMessage]:
    """``history`` without the turns of anyone but the running turn's speaker."""
    tag = speaker_of_turn()
    if all(_speaker(message) == tag for message in history):
        return history
    return [message for message in history if _speaker(message) == tag]


def _speaker(message: BrainMessage) -> str | None:
    return message.speaker if isinstance(message, SpokenMessage) else None
