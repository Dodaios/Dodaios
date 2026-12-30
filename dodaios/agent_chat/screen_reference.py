""""What's this?" in the lead conversation: "this" is what is on screen.

When the person types (or a call hands over) "summarize this", "turn this
mail into a calendar event" or "what is that?", the pronoun points at the
window in front of them, not at the conversation. With Screen Context switched
on, the lead's turn therefore carries one fresh, privacy-filtered capture of
the screen: the picture saved in the chat's own folder, the visible text, and
the model note that says what the picture is and what was withheld
(:func:`dodaios.screen_context.turn.model_note`).

Rules this module keeps:

* **One switch.** Nothing happens unless ``[screen_context].enabled`` is on —
  the same switch every other look obeys. There is no second setting.
* **Ask-shaped, never ambient.** Only a message that points at something with
  "this" ("summarize this", "this mail", "das hier", "esto") gets a capture.
  So does one that names the current window, tab, page, dialog or open document.
  "That" speaks of the conversation, or of anything: it counts in "what is
  that?", after "translate" or "summarize" alone, and before a page or a window
  ("what does that page say?"). Everything else passes through untouched and
  never starts the capture stack.
* **No question back.** "What is that?" is resolved by looking, not by a
  clarifying question (the person turned Screen Context on). The note tells the
  model to ignore the picture when the message plainly meant the conversation.
* **Looking is not operating.** A request to click or type on the screen is
  Computer-Use's, and is left alone here.
* **Fails quiet.** Any failure costs the picture, never the turn.

The vocabulary below is speech/typing *input matching data* (de/en/es/pt), the
closed-list exception of the language policy, like ``screen_context/intent.py``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

log = logging.getLogger(__name__)

#: Set while a message from away from the desk (the owner's Telegram chat, a
#: Discord DM) is sent into the lead conversation: "this" there cannot mean
#: the screen of a computer nobody is sitting at.
_AWAY: ContextVar[bool] = ContextVar("dodaios.screen_reference.away", default=False)


def is_away() -> bool:
    """Whether the message being sent now was written away from the desk."""
    return _AWAY.get()


@contextmanager
def away_from_screen(away: bool = True) -> Iterator[None]:
    """Mark the messages sent inside this block as not written at the screen.

    ``away=False`` marks them as written at the desk (a queued desk message
    drained by a task that a phone message created).
    """
    token = _AWAY.set(away)
    try:
        yield
    finally:
        _AWAY.reset(token)

#: Longer messages are documents pasted in, not a pointer at the screen.
MAX_WORDS: Final[int] = 60

# Input folding: German letters are matched below as ae / oe / ue / ss.
_FOLD: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})  # i18n-allow

# Things a person points at on a screen. A deictic determiner followed by one of
# these ("this mail" and its de/es/pt forms) names the screen.
_THINGS: Final[str] = (
    r"(?:e-?mails?|mails?|messages?|pages?|documents?|docs?|files?|texts?|articles?|"
    r"invoices?|errors?|tables?|lists?|forms?|events?|invitations?|invites?|pictures?|"
    r"images?|photos?|screenshots?|windows?|tabs?|sites?|websites?|posts?|tweets?|threads?|"
    r"offers?|orders?|receipts?|tickets?|charts?|graphs?|slides?|emails?|"
    # German / Spanish / Portuguese  i18n-allow: input vocabulary
    r"nachricht(?:en)?|seite|dokument|datei|artikel|rechnung|fehler(?:meldung)?|"  # i18n-allow
    r"tabelle|liste|formular|termin|einladung|bild|fenster|bestellung|angebot|"  # i18n-allow
    r"correo|mensaje|pagina|documento|archivo|texto|articulo|factura|tabla|"  # i18n-allow
    r"formulario|evento|invitacion|imagen|ventana|pestana|pedido|"  # i18n-allow
    r"mensagem|ficheiro|arquivo|artigo|fatura|erro|tabela|convite|janela|separador|"  # i18n-allow
    r"encomenda)"  # i18n-allow
)

_POINTED_THING_RE: Final = re.compile(
    r"\b(?:this|these)\s+(?:\w+\s+)?" + _THINGS + r"\b"
    r"|\b(?:diese[nrms]?|die\s+hier|das\s+hier|der\s+hier)\s+(?:\w+\s+)?"  # i18n-allow: DE
    + _THINGS
    + r"\b"
    r"|\b(?:die|das|den)\s+" + _THINGS + r"\s+(?:hier|da)\b"  # i18n-allow: DE
    r"|\b(?:este|esta|estos|estas)\s+(?:\w+\s+)?" + _THINGS + r"\b",
    re.IGNORECASE,
)

# A verb that acts on "this" or on "this <anything>" ("summarize this", "check
# this contract", "traduce esto"). Not when the words say which one: work with a
# name of its own ("explain this function"), this chat, or a time ("check this week").
# "Remember this" and "save this" are about what was just said, and "turn this
# off" is about a lamp: turning something INTO something needs to see it.
_NOT_NAMED: Final[str] = (
    r"(?!\s+(?:(?!(?:into|to|for|in|as)\b)\w+\s+)?"
    r"(?:functions?|methods?|class(?:es)?|modules?|variables?|algorithms?|"
    r"concepts?|ideas?|theor(?:y|ies)|approach(?:es)?|topics?|projects?|repo(?:sitor(?:y|ies))?|"
    r"folders?|director(?:y|ies)|branch(?:es)?|commits?|chats?|conversations?|"
    r"mornings?|afternoons?|evenings?|weeks?|weekends?|months?|years?|time|way)\b)"
)
_NOT_NAMED_DE: Final[str] = (  # i18n-allow: input vocabulary
    r"(?!\s+(?:\w+\s+)?(?:funktion(?:en)?|methoden?|klassen?|module?|"  # i18n-allow
    r"variablen?|algorithm\w+|"  # i18n-allow
    r"konzepte?|ideen?|theorien?|ansaetze?|ansatz|themen|thema|projekte?|ordner|"  # i18n-allow
    r"chats?|gespraeche?|unterhaltung|wochen?|monate?|jahre?|mal)\b)"  # i18n-allow
)
# "that" and "das" alone, with nothing after them that says what is meant.
_ALONE: Final[str] = (
    r"(?=\s*(?:[^\w\s]|$)|\s+(?:for|into|to|as|in|and|with|please)\b)"
)
_ALONE_DE: Final[str] = (  # i18n-allow: input vocabulary
    r"(?=\s*(?:[^\w\s]|$)"
    r"|\s+(?:mal|bitte|doch|kurz|jetzt|und|zusammen|fuer|ins?|auf|als)\b)"  # i18n-allow
)
_ACT_ON_IT_RE: Final = re.compile(
    r"\b(?:summari[sz]e|translate|explain|proofread|rewrite|reply\s+to|respond\s+to|"
    r"answer|read|forward|convert|copy|check)\s+(?:this|these|it\s+here)\b" + _NOT_NAMED +
    r"|\bturn\s+(?:this|these)\b[^.?!]{0,60}\binto\b"
    r"|\b(?:summari[sz]e|translate)\s+(?:that|those)\b" + _ALONE +
    # A page or a window is on the screen, also after "that".
    r"|\b(?:summari[sz]e|translate|explain|read|copy\s+(?:\w+\s+){1,4}from|what\s+does|"
    r"what(?:['’]?s|\s+is)\s+on)\s+that\s+(?:web\s?)?(?:page|site|window|tab|screen)\b"
    # Typed contractions the speech classifier does not see ("what's this?").
    r"|\bwhat(?:['’]?s|\s+is)\s+(?:this|that)(?:\s+(?:here|there|now))?\s*[.?!]*\s*$"
    r"|\bwhat\s+does\s+this\s+(?:say|mean)\b"
    # German  i18n-allow: input vocabulary
    r"|\b(?:fass|uebersetze?|erklaere?|beantworte|lies|pruefe?|antworte\s+auf)\s+"  # i18n-allow
    r"(?:mir\s+)?(?:mal\s+)?(?:dies|das\s+hier|diese[ns]?)\b" + _NOT_NAMED_DE +  # i18n-allow
    r"|\b(?:fass|uebersetze?)\s+(?:mir\s+)?(?:mal\s+)?das\b" + _ALONE_DE +  # i18n-allow
    r"|\bwas\s+ist\s+das(?:\s+denn)?(?:\s+(?:hier|da))?\s*[.?!]*\s*$"  # i18n-allow
    r"|\bwas\s+steht\s+(?:da|hier)\b"  # i18n-allow
    # Spanish / Portuguese  i18n-allow: input vocabulary
    r"|\b(?:resume|resumeme|traduce|traduceme|explica|explicame|responde\s+a|"  # i18n-allow
    r"contesta|lee)\s+esto\b"  # i18n-allow
    r"|\b(?:resume|resumeme|traduce|traduceme)\s+eso\b"  # i18n-allow
    r"|\bque\s+es\s+eso\s*[.?!]*\s*$"  # i18n-allow
    r"|\b(?:resume|traduz|explica|responde\s+a|le)\s+isto\b"  # i18n-allow
    r"|\b(?:resume|traduz)\s+isso\b"  # i18n-allow
    r"|\bo\s+que\s+e\s+isso\s*[.?!]*\s*$",  # i18n-allow
    re.IGNORECASE,
)
# What the shared classifier calls ambiguous ("is this right?") counts with one of these:
# "this", or a window by its name, but not one to put something into ("add it to that page").
_NEAR_RE: Final = re.compile(
    r"\b(?:this|these|dies\w*|hier|est[aeo]s?|aqui|ist[oa]|nest[ae])\b"  # i18n-allow
    r"|\bthe\s+(?:active|current|front|open)\b"
    r"|(?<!\bto\s)\bthat\s+(?:window|tab|dialog(?:ue)?|page)\b"
    r"|\bi[nm]\s+(?:dem|\w+en)\s+(?:fenster|tab|reiter|dialog)\b"  # i18n-allow
    r"|(?<!\ba\s)\bess?[ae]\s+"  # i18n-allow
    r"(?:ventana|pestana|pagina|dialogo|janela|separador)\b",  # i18n-allow
    re.IGNORECASE,
)
# The current window or the open document, which the classifier knows in English only.
_CURRENT_RE: Final = re.compile(
    r"\b(?:aktuell|aktiv|offen|geoeffnet)e[nmrs]?\s+"  # i18n-allow
    r"(?:fenster|tab|reiter|dialog|seite|dokument)\b"  # i18n-allow
    r"|\b(?:ventana|pestana|pagina|dialogo|documento|janela|separador)\s+"  # i18n-allow
    r"(?:actual|activ[ao]|abiert[ao]|atual|ativ[ao]|abert[ao])\b",  # i18n-allow
    re.IGNORECASE,
)


# The message brings the thing along ("translate this into French: ...", "summarize
# these files: a.txt", a link, a pasted text below), so "this" is not what is on
# screen. After "reply to this mail:" comes the reply, and a question or another
# order after the colon is no such thing either.
_DEICTIC: Final[str] = (
    r"(?:this|that|these|those|here|das|dies|diese[ns]?|hier|"  # i18n-allow
    r"est[aeo]s?|eso|isto|isso)\b"  # i18n-allow
)
_THEN_CONTENT: Final[str] = (
    r"\s*[:\n]\s*(?!\s|(?:wh\w+|how|is|are|does|and|then|please|thanks?|was|wie|warum|"
    r"ist|und|dann|bitte|danke|que|como|y|e)\b)"  # i18n-allow
)
_BROUGHT_ALONG_RE: Final = re.compile(
    r"https?://"
    r"|\b" + _DEICTIC + _THEN_CONTENT +
    r"|(?<!\bto\s)(?<!\banswer\s)(?<!\bauf\s)(?<!\bbeantworte\s)(?<!\ba\s)\b"  # i18n-allow
    + _DEICTIC + r"(?:\s+\w+){1,2}" + _THEN_CONTENT +
    r"|\b(?:convert|translate|uebersetze?|traduce|traduz)\s+"  # i18n-allow
    + _DEICTIC + r"[^.?!:\n]{0,60}" + _THEN_CONTENT +
    r"|\b" + _DEICTIC + r"\s+(?:\w+\s+){0,2}[\w./\\~-]+\.[a-z]{2,5}\b(?![\w.-]*@)",
    re.IGNORECASE,
)
_ON_SCREEN_RE: Final = re.compile(
    r"screen|appshot|window|bildschirm|monitor|fenster|pantalla|ventana|ecra|janela",  # i18n-allow
    re.IGNORECASE,
)

# "explain this again" points at the last answer, although verb and pronoun look
# like the pattern above.
_IN_THE_CONVERSATION_RE: Final = re.compile(
    r"\b(?:in\s+(?:more|greater)\s+detail|again|once\s+more|one\s+more\s+time|further)\b"
    r"|\b(?:genauer|naeher|ausfuehrlicher|noch\s?(?:ein)?mal|nochmals)\b"  # i18n-allow
    r"|\b(?:mas\s+detalles?|en\s+detalle|otra\s+vez|una\s+vez\s+mas|de\s+nuevo)\b"  # i18n-allow
    r"|\b(?:mais\s+detalhes?|em\s+detalhe|outra\s+vez|mais\s+uma\s+vez|de\s+novo)\b",  # i18n-allow
    re.IGNORECASE,
)


def _fold(text: str) -> str:
    folded = (text or "").casefold().translate(_FOLD)
    decomposed = unicodedata.normalize("NFKD", folded)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def refers_to_screen(text: str) -> bool:
    """Whether ``text`` points at something on the screen with a deictic.

    Deterministic regex, no model call (the turn must not wait for one). A clear
    look request ("what's on my screen", "read this") counts through the shared
    classifier, so the two vocabularies cannot drift apart; one it finds
    ambiguous needs "this" or the name of a window. An operation request
    ("click this button") never counts.
    """
    said = (text or "").strip()
    if not said or len(said.split()) > MAX_WORDS:
        return False
    from dodaios.screen_context import intent as intent_module

    try:
        verdict = intent_module.classify(said).intent.value
        folded = _fold(said)
        if intent_module.requests_screen_operation(folded):
            return False
    except Exception:  # noqa: BLE001 — a classifier defect means "no look", never a broken turn
        log.warning("screen reference: classifier failed", exc_info=True)
        return False
    if _BROUGHT_ALONG_RE.search(folded) and not _ON_SCREEN_RE.search(folded):
        return False
    if verdict in ("screen", "window"):
        return "check that out" not in folded and "check it out" not in folded
    return bool(
        (verdict == "ambiguous" and _NEAR_RE.search(folded))
        or _CURRENT_RE.search(folded)
        or _POINTED_THING_RE.search(folded)
        or (_ACT_ON_IT_RE.search(folded) and not _IN_THE_CONVERSATION_RE.search(folded))
    )


def _switch_on() -> bool:
    try:
        from dodaios.core.config import load_config

        block = getattr(load_config(), "screen_context", None)
        return bool(getattr(block, "enabled", True)) if block is not None else True
    except Exception:  # noqa: BLE001 — an unreadable config never turns the screen on
        log.warning("screen reference: config unreadable", exc_info=True)
        return False


_LEAD_IN: Final[str] = (
    "The user's message points at something with 'this' or 'that'. Screen Context is on, so "
    "a capture of their screen taken just now is attached below: resolve the reference "
    "against it. If the message plainly refers to our conversation instead, ignore the "
    "capture and do not mention it."
)


def _saved_picture(cwd: str, image: bytes, mime: str) -> str:
    """Store the capture in the chat's folder; returns its relative path or ""."""
    from dodaios.agentic_ide import drops

    suffix = ".png" if "png" in (mime or "") else ".jpg"
    try:
        stored = drops.store(cwd, [(f"screen{suffix}", image)])
    except (drops.DropError, OSError) as exc:
        log.info("screen reference: capture not saved in the chat folder (%s)", exc)
        return ""
    try:
        os.chmod(stored[0].absolute_path, 0o600)  # nobody else on this computer reads it
    except OSError as exc:  # a volume without modes: the turn still needs the picture
        log.info("screen reference: capture keeps the folder's mode (%s)", exc)
    return stored[0].relative_path


async def screen_context_block(
    text: str,
    *,
    session_id: str,
    cwd: str,
    locale: str = "",
    bus: Any | None = None,
) -> str:
    """The block a lead turn carries when ``text`` points at the screen, or "".

    Captured: the lead-in, where the picture was saved, its reference id, and
    the model note (with the visible text). Refused by a privacy rule: one line
    saying the screen could not be used, so the model does not guess.
    Anything else (switch off, no deictic, capture failure): "".
    """
    if _AWAY.get() or not refers_to_screen(text) or not _switch_on():
        return ""
    from dodaios.screen_context.turn import screen_context_for_turn

    try:
        outcome = await screen_context_for_turn(
            text, locale=locale or "en", bus=bus, force=True, allow_pending_appshot=False
        )
    except Exception:  # noqa: BLE001 — a failed look costs the picture, never the turn
        log.warning("screen reference: capture failed", exc_info=True)
        return ""
    if outcome.status == "refused" and outcome.message:
        return (
            "The user's message points at something on screen, but the screen could not be "
            f"used: {outcome.message} Say so in one short sentence if it matters."
        )
    if not outcome.has_image or outcome.image is None:
        return ""
    parts = [_LEAD_IN]
    saved = await asyncio.to_thread(_saved_picture, cwd, outcome.image, outcome.mime)
    if saved:
        parts.append(f"The capture is saved in this chat's folder as {saved}; open it to look.")
    try:
        from dodaios.core.image_references import chat_scope, get_store, instruction

        ref = get_store().add(
            chat_scope(session_id),
            outcome.image,
            outcome.mime,
            source="screen",
            fresh_scope="chat:" + session_id,
        )
        parts.append(instruction([ref]))
    except Exception:  # noqa: BLE001 — the reference id is a convenience for hand-offs
        log.info("screen reference: image reference not registered", exc_info=True)
    if outcome.note:
        parts.append(outcome.note)
    log.info("screen reference: attached a screen capture to the lead turn")
    return "\n\n".join(parts)


__all__ = ["MAX_WORDS", "away_from_screen", "refers_to_screen", "screen_context_block"]
