"""The erase-my-voice command (BL-010 T27, AC-03).

A turn matched to a voice profile that says the command erases that voiceprint,
and only it, with no further confirmation: erasure only removes access, and a
false match at worst erases a profile that has to be enrolled again. The
speaker's personal memory is never touched; it stays for the owner to review.

The command is the whole utterance, in any supported language. A sentence that
merely mentions it ("erase my voice memo", "do not erase my voice") is not the
command. An unknown, ambiguous or unavailable match erases nothing.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from functools import cache

from dodaios.i18n import SUPPORTED_LOCALES, variants
from dodaios.speech.speaker_identity import Decision, SpeakerHint
from dodaios.speech.voice_profiles import VoiceProfileStore

__all__ = ["ERASE_PHRASES", "EraseOutcome", "handle_erase_command", "is_erase_command"]

#: Catalog key holding the command's wording, one list per language.
ERASE_PHRASES = "speech.erase_voice"


@dataclass(frozen=True, slots=True)
class EraseOutcome:
    #: The utterance was the erase command.
    command: bool
    #: This call removed a voiceprint (False for a replay or a turn that matched nobody).
    erased: bool


def _fold(text: str) -> str:
    """Case, width, spacing and punctuation never decide whether it is the command."""
    # Turkish: the dotless i and the dotted capital I fold to a plain i, so "KALDIR" matches.
    lowered = unicodedata.normalize("NFKC", text).casefold().replace("ı", "i").replace("\u0307", "")
    return "".join(
        ch for ch in lowered
        if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    )


@cache
def _commands() -> frozenset[str]:
    return frozenset(
        _fold(phrase) for code in SUPPORTED_LOCALES for phrase in variants(ERASE_PHRASES, code)
    )


def is_erase_command(text: str | None) -> bool:
    """Whether the whole utterance is the erase-my-voice command."""
    return bool(text) and _fold(text or "") in _commands()


def handle_erase_command(
    text: str | None, hint: SpeakerHint | None, store: VoiceProfileStore, scope: str
) -> EraseOutcome:
    """Erase the matched speaker's voiceprint when the turn is the command.

    The store stops matching before this returns; cached embeddings and session
    hints drop through its ``on_revoke`` listeners. Saying it again is harmless.
    """
    if not is_erase_command(text):
        return EraseOutcome(command=False, erased=False)
    if hint is None or hint.decision is not Decision.MATCHED or not hint.profile_id:
        return EraseOutcome(command=True, erased=False)
    return EraseOutcome(command=True, erased=store.revoke(scope, hint.profile_id))
