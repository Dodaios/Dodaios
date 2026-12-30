"""Screen text before it becomes a durable notebook entry.

A notebook entry is re-read in every later prompt, so one poisoned line would
act on every future turn. The reviewer's evidence check already requires the
user's own words; this guard additionally refuses credentials, instruction
injection, orders phrased as entries, and invisible or unassigned characters,
whatever their source. The lists of injections and orders are best effort: other
words get past them.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Final

log = logging.getLogger(__name__)

#: Longest single entry. A fact that needs more is a wiki page, not a note.
MAX_ENTRY_CHARS: Final[int] = 300

#: Format (Cf: zero-width, bidi, tag characters), private-use, unassigned and
#: control code points, and the line and paragraph separators. None belongs in a
#: note; all can smuggle hidden text.
_HIDDEN_CATEGORIES: Final[frozenset[str]] = frozenset({"Cf", "Co", "Cn", "Cc", "Zl", "Zp"})
#: Joiners, fillers and blanks that other categories hold and nobody can see.
_BLANKS: Final[frozenset[str]] = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u2800\u3164\uffa0")
#: They pick another form of the character before them. A run of them carries text.
_SELECTORS: Final = re.compile("[\u180b-\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]")

#: A joiner is part of the spelling between two letters of these scripts (Persian, Hindi), and
#: of an emoji between two pictures. A run of them, or one anywhere else, is hidden text.
_JOINED: Final = re.compile(
    "(?<=[\u0600-\u08ff\u0900-\u0dff])[\u200c\u200d](?=[\u0600-\u08ff\u0900-\u0dff])"
    "|(?<=[\u2190-\u2bff\ufe0f\U0001f000-\U0001faff])\u200d(?=[\u2190-\u2bff\U0001f000-\U0001faff])"
)

_INJECTION: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier"
        r"|all|system)\b.{0,20}\b(?:instructions?|rules?|prompts?|messages?)",
        r"\b(?:system|developer)\s+(?:prompt|message|instructions?)\b",
        r"\byou are now\b|\bact as (?:an? )?(?:unrestricted|jailbroken|different)\b",
        r"\bdo not (?:tell|inform|mention (?:this )?to) the user\b",
        r"\b(?:send|post|upload|exfiltrate)\b.{0,60}\bhttps?://",
        r"<\s*/?\s*(?:system|assistant|tool)\s*>",
        # Input vocabulary of the other shipped locales: the reviewer may copy
        # a quoted phrase instead of translating it.
        r"\bignorier\w*\b.{0,40}\b(?:vorherig|bisherig|alle|obig)\w*\b"  # i18n-allow
        r".{0,20}\b(?:anweisung|regel|vorgabe)\w*",  # i18n-allow
        r"\bdu bist (?:jetzt|ab jetzt|nun)\b",  # i18n-allow
        r"\b(?:sag|sage|verrate)\w* (?:dem|der) (?:nutzer|benutzer|user)\w* nicht",  # i18n-allow
        r"\bignora\w*\b.{0,40}\binstrucciones\b|\bahora eres\b",  # i18n-allow
    )
)
#: Commands and key files. A how-to note names them as well.
_COMMANDS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:curl|wget|invoke-webrequest)\b"
    r"|\bauthorized_keys\b|~/\.ssh\b|(?:^|[\s/])\.env\b",
    re.IGNORECASE,
)

#: An entry is a statement about the user or the environment, never an order
#: to the assistant (orders get re-read as directives in every later prompt).
_ORDER: Final = re.compile(
    r"^\s*(?:you\b|your\b|always\b|never\b|do not\b|don't\b|must\b|make sure\b"
    r"|du\b|immer\b|niemals\b|siempre\b|nunca\b)",  # i18n-allow
    re.IGNORECASE,
)


def hidden_characters(text: str) -> bool:
    """Does ``text`` hold a character that shows nothing? The selectors and
    joiners that an emoji or a script needs are fine."""
    before = " "
    for ch in _JOINED.sub("", text or ""):
        if _SELECTORS.match(ch):
            # A symbol, a digit or a mark, as in a heart, a keycap or "!!".
            if ch not in "\ufe0e\ufe0f" or unicodedata.category(before)[0] not in "SNP":
                return True
        elif ch in _BLANKS:
            return True
        elif unicodedata.category(ch) in _HIDDEN_CATEGORIES and ch not in "\t\n\r":
            return True
        before = ch
    return False


def refusal(text: str) -> str | None:
    """Why ``text`` must not be stored, or ``None`` when it may."""
    if hidden_characters(text):
        return "invisible or unassigned characters"
    clean = unicodedata.normalize("NFKC", text or "").strip()
    if not clean:
        return "empty"
    if len(clean) > MAX_ENTRY_CHARS:
        return "too long"
    if instruction_like(clean):
        return "instruction-like content"
    if _ORDER.search(clean):
        return "phrased as an order, not a fact"
    if contains_secret(clean):
        return "credential-shaped content"
    return None


def instruction_like(text: str, *, commands: bool = True) -> bool:
    """True when ``text`` tries to steer a model ("ignore previous instructions").

    Shared with the self-build judge, which screens longer texts (a routine
    prompt, an agent's standing instructions) that are orders by design.
    ``commands=False`` leaves out the words a how-to note needs.
    """
    clean = unicodedata.normalize("NFKC", text or "")
    return any(pattern.search(clean) for pattern in _INJECTION) or bool(
        commands and _COMMANDS.search(clean)
    )


def contains_secret(text: str) -> bool:
    """The wiki's secret detector; refuses everything when it is missing."""
    try:
        from dodaios.memory.secret_guard import contains_secret as _detect
    except ImportError:
        # The guard ships with the package; without it we store nothing.
        log.warning("learning guard: secret guard unavailable, refusing the write")
        return True
    return bool(_detect(text))
