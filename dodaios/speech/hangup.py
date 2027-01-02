"""Shared voice hang-up requests and host-owned two-turn confirmation.

Every voice surface (desktop speech, OpenAI Live, ChatGPT Live subscription,
Gemini Live / Native Live, Realtime, Google subscription call, and telephony)
shares this module so hang-up recognition, caller-language confirmation prompts,
and two-turn confirmation semantics stay identical everywhere.

Design rules:
* Recognize complete natural hang-up requests across languages, including
  code-switching (for example "Okay, ciao, hang off" or "Ok, bye, hang up").
* Never trigger on greetings, refusals, quoted examples, technical discussions,
  task completions, or unrelated approvals.
* Require a separate explicit affirmative turn answering our own recent
  confirmation question before disconnecting any call.
* Standard library only so every voice surface can import it cheaply.
"""
from __future__ import annotations

import re
import time
from typing import Final

from dodaios.core.hangup_signal import END_CALL_SIGNAL

#: Maximum length of a spoken hang-up request or confirmation answer.
#: Longer utterances are explanations, tasks, or technical discussions.
_MAX_HANGUP_CHARS: Final[int] = 240
_MAX_CONFIRM_CHARS: Final[int] = 120
_MAX_HANGUP_WORDS: Final[int] = 16
_CONFIRM_TTL_S: Final[float] = 30.0

# Explicit closing-command branches kept for ``HANGUP_RE`` / ``matched_hangup_pattern``
# diagnostics and ``dodaios.speech.interrupt_intent`` precedence.
_HANGUP_PATTERNS: Final[tuple[str, ...]] = (
    # German — auflegen morphology + Whisper split/mis-hearing variants
    r"\bauflegen\b",  # i18n-allow
    r"\bauf\s*legen\b",  # i18n-allow
    r"\baufleg\w*\b",  # i18n-allow
    r"\bauf\s+leg\w*\b",  # i18n-allow: Whisper splits "auflegen"
    r"\bauf\s+legt\b",  # i18n-allow
    # Lossy STT alias safe only as the complete utterance (with optional fillers).
    r"^\s*(?:(?:okay|ok|bitte)[\s,]+)*auf\s+jetzt[\s.!?]*$",  # i18n-allow: STT input
    r"\bleg(?:e|t|en|s)?(?:\s+(?:bitte|mal|jetzt|einfach))*\s+auf\b",  # i18n-allow
    r"\blegen\s+sie(?:\s+bitte)?\s+auf\b",  # i18n-allow
    r"\bh(?:ä|ae)ng(?:e|t|en)?(?:\s+(?:bitte|mal|jetzt))*\s+auf\b",  # i18n-allow
    r"\baufgelegt\b",  # i18n-allow
    r"\bdrauf\s*leg\w*\b",  # i18n-allow
    r"\bableg\w*\b",  # i18n-allow
    # Whisper mis-transcribes one-word "auflegen" as "auffliegen" / "aufflegen".
    r"\bauff?lieg\w*\b",  # i18n-allow
    r"\bauffleg\w*\b",  # i18n-allow
    # German — other explicit closings
    r"\btsch(?:ü|ue)ss?\b",  # i18n-allow
    r"\btschau\b",  # i18n-allow
    r"\bbeenden\b",  # i18n-allow
    r"\b(?:das\s+)?gespr(?:ä|ae)ch(?:\s+(?:bitte|jetzt))*\s+beenden\b",  # i18n-allow
    r"\b(?:den\s+)?(?:call|anruf)(?:\s+(?:bitte|jetzt))*\s+beenden\b",  # i18n-allow
    r"\bbeende(?:\s+(?:bitte|mal|jetzt))*\s+"  # i18n-allow
    r"(?:das\s+gespr(?:ä|ae)ch|den\s+call|den\s+anruf)\b",  # i18n-allow
    r"\bauf\s+wiederh(?:ö|oe)ren\b",  # i18n-allow
    r"\bauf\s+wiedersehen\b",  # i18n-allow
    r"\bbis\s+(?:sp(?:ä|ae)ter|dann|bald)\b",  # i18n-allow
    r"\bgute\s+nacht\b",  # i18n-allow
    r"\bjarvis\s+aus\b",  # i18n-allow
    r"\bjarvis\s+ende\b",  # i18n-allow
    r"\bende\s+jarvis\b",  # i18n-allow
    r"\bschluss\s+(?:jetzt|f(?:ü|ue)r\s+heute)\b",  # i18n-allow
    r"\bfertig\s+jarvis\b",  # i18n-allow
    r"\bjarvis\s+fertig\b",  # i18n-allow
    r"\bstopp\s+jarvis\b",  # i18n-allow
    r"\bjarvis\s+stopp\b",  # i18n-allow
    # English — explicit closings (including "hang off" code-switching)
    r"\bhang\s*up(?:\s+(?:the\s+)?(?:phone|call))?\b",
    r"\bhang\s*off(?:\s+(?:the\s+)?(?:phone|call))?\b",
    r"\bend(?:\s+(?:the|this))?\s+call\b",
    r"\bclose(?:\s+(?:the|this))?\s+call\b",
    r"\bdisconnect(?:\s+(?:the|this)?\s*call)?\b",
    r"\bdrop(?:\s+(?:the|this))?\s+call\b",
    r"\bgood\s*bye\b",
    r"\bgood\s*night\b",
    r"\bbye(?:\s+bye|\s+now|\s+jarvis)?\b",
    r"\bsee\s+you(?:\s+later)?\b",
    r"\btalk\s+to\s+you\s+later\b",
    r"\bjarvis\s+off\b",
    r"\boff\s+jarvis\b",
    r"\bjavis\s+off\b",
    r"\bshut\s+up\s+jarvis\b",
    r"\bstop\s+jarvis\b",
    r"\bjarvis\s+stop\b",
    r"\bexit\b",
    r"\bquit\b",
    r"\bciao\b",
    # Spanish
    r"\bcuelga(?:\s+(?:la\s+llamada|el\s+tel(?:é|e)fono))?\b",
    r"\bcolgar(?:\s+(?:la\s+llamada|el\s+tel(?:é|e)fono))?\b",
    r"\b(?:termina|finaliza|cierra|desconecta)\s+(?:la|esta)\s+llamada\b",
    r"\badi(?:ó|o)s\b",
    r"\bcha[ou]\b",
    r"\bhasta\s+(?:luego|pronto)\b",
    r"\bbuenas\s+noches\b",
    # Portuguese
    r"\bdesliga(?:\s+(?:a|esta)\s+chamada)?\b",  # i18n-allow
    r"\bdesligar(?:\s+(?:a|esta)\s+chamada)?\b",  # i18n-allow
    r"\b(?:encerra|termina)\s+(?:a|esta)\s+chamada\b",  # i18n-allow
    r"\bencerrar(?:\s+(?:a|esta))?\s+chamada\b",  # i18n-allow
    r"\badeus\b",
    r"\bat(?:é|e)\s+(?:logo|j(?:á|a))\b",  # i18n-allow
    r"\btchau\b",
    r"\bboa\s+noite\b",
    # French
    r"\braccroch(?:e|ez|er)(?:\s+l'appel)?\b",
    r"\b(?:termine|coupe)\s+l'appel\b",
    r"\bmets\s+fin\s+[àa]\s+l'appel\b",
    r"\bau\s+revoir\b",
    r"\b[àa]\s+(?:plus(?:\s+tard)?|bient[ôo]t)\b",
    r"\bbonne\s+nuit\b",
    # Italian
    r"\briattacc(?:a|are)\b",
    r"\briagganci(?:a|are)\b",
    r"\b(?:chiudi|termina|stacca)\s+la\s+chiamata\b",
    r"\barrivederci\b",
    r"\bbuonanotte\b",
    r"\ba\s+(?:dopo|presto)\b",
    # Dutch
    r"\bhang\s+op\b",
    r"\bophangen\b",
    r"\b(?:be[ëe]indig|stop)\s+het\s+gesprek\b",
    r"\bdoei\b",
    r"\btot\s+(?:ziens|later)\b",
    r"\bwelterusten\b",
    # Turkish
    r"\b(?:aramay[ıi]|telefonu)\s+kapat\b",
    r"\bg[öo]r[üu][şs]meyi\s+bitir\b",  # i18n-allow: Turkish speech vocabulary
    r"\bkapat\b",
    r"\bho[şs][çc]a\s+kal\b",
    r"\bg[öo]r[üu][şs][üu]r[üu]z\b",  # i18n-allow: Turkish speech vocabulary
    r"\biyi\s+geceler\b",
    # Polish
    r"\broz[łl][ąa]cz(?:\s+si[ęe])?\b",
    r"\bzako[ńn]cz\s+(?:rozmow[ęe]|po[łl][ąa]czenie)\b",
    r"\bdo\s+widzenia\b",
    r"\bpa\s+pa\b",
    r"\bdobranoc\b",
    # Russian
    r"положи\s+трубку",
    r"заверши(?:ть)?\s+звонок",
    r"закончи(?:ть)?\s+звонок",
    r"отключись",
    r"до\s+свидания",
    r"спокойной\s+ночи",
    # Japanese / Korean / Chinese
    r"電話を切って",
    r"通話を終了(?:して)?",
    r"さようなら",
    r"バイバイ",
    r"전화\s*끊어(?:줘)?",
    r"통화\s*종료",
    r"挂断(?:电话)?",
    r"挂电话",
    r"结束通话",
    r"再见",
    r"拜拜",
)

# Polite modal lead-ins that allow a trailing question mark (e.g. "Can you hang up?").
_MODAL_LEAD_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"(?:can|could|would|will)\s+you|"
    r"(?:kannst|k(?:ö|oe)nntest|w(?:ü|ue)rdest)\s+du|"  # i18n-allow
    r"du\s+kannst|"  # i18n-allow
    r"ich\s+(?:will|m(?:ö|oe)chte)|"  # i18n-allow
    r"wir\s+k(?:ö|oe)nnen|"  # i18n-allow
    r"puedes|podr(?:í|i)as|"
    r"pode|podes|podias|"
    r"peux-tu|pouvez-vous|tu\s+peux|"
    r"puoi|potresti|"
    r"kun\s+je|kunt\s+u"
    r")(?:\s+(?:please|bitte|mal|jetzt|einfach|por\s+favor|s'il\s+te\s+pla[îi]t|"  # i18n-allow
    r"s'il\s+vous\s+pla[îi]t|per\s+favore|graag))*",
    re.IGNORECASE,
)

# Discourse fillers, acknowledgments and polite wrappers (NEVER greetings like Hallo/Hi/Hello).
_DISCOURSE_WORDS: Final[str] = (
    r"okay|okey|ok|oke|alright|all\s+right|"
    r"alles\s+klar|gut|na\s+gut|also|so|super|perfekt|"  # i18n-allow
    r"danke(?:\s+dir)?|vielen\s+dank|dankesch(?:ö|oe)n|"  # i18n-allow
    r"thanks|thank\s+you|thx|"
    r"gracias|muchas\s+gracias|vale|bueno|"
    r"obrigad[oa]|muito\s+obrigad[oa]|pronto|"  # i18n-allow
    r"merci(?:\s+beaucoup)?|d'accord|bon|"
    r"grazie|va\s+bene|bene|"
    r"bedankt|dank\s+je|ok[ée]|"
    r"tamam|te[şs]ekk[üu]r(?:ler)?|sa[ğg]\s+ol|"  # i18n-allow: Turkish vocabulary
    r"dzi[ęe]ki|dzi[ęe]kuj[ęe]|dobrze|"
    r"спасибо|ладно|хорошо|"
    r"ありがとう|ありがとうございます|じゃあ|はい|"
    r"고마워|감사합니다|알겠어|"
    r"谢谢|好的|好了|"
    r"please|bitte|mal|por\s+favor|s'il\s+te\s+pla[îi]t|s'il\s+vous\s+pla[îi]t|"  # i18n-allow
    r"per\s+favore|alsjeblieft|graag|l[üu]tfen|prosz[ęe]|пожалуйста|"  # i18n-allow
    r"now|jetzt|ahora|agora|maintenant|adesso|nu|şimdi|teraz|сейчас|"  # i18n-allow
    r"jarvis|dodaios"
)

_DISCOURSE_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A(?:{_DISCOURSE_WORDS})(?:[\s,]+(?:{_DISCOURSE_WORDS}))*\Z",
    re.IGNORECASE,
)

# Single closing-command clause (optional discourse/modal prefix & polite suffix).
_EXPLICIT_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A(?:(?:{_DISCOURSE_WORDS}|{_MODAL_LEAD_RE.pattern})[\s,]+)*"
    r"(?:" + "|".join(_HANGUP_PATTERNS) + r")"
    rf"(?:[\s,]+(?:{_DISCOURSE_WORDS}))*\Z",
    re.IGNORECASE,
)

# Complete conversational closings (semantic closings).
_SEMANTIC_CLOSING_BODY: Final[str] = (
    r"(?:we are|we're|i am|i'm)\s+(?:done|finished)(?:\s+(?:here|for now|for today))?"
    r"|(?:that is|that's|that was)\s+all(?:\s+(?:for now|for today|i needed))?"
    r"|that\s+will\s+be\s+all|that'?ll\s+be\s+all|nothing\s+else(?:\s+for\s+now)?|no\s+more\s+questions"
    r"|i\s+(?:have|need|gotta)\s+to\s+go|i\s+gotta\s+go|let's\s+stop\s+here|you\s+can\s+go\s+now"
    r"|wir\s+sind\s+(?:durch|fertig)(?:\s+f(?:ü|ue)r\s+heute)?"  # i18n-allow
    r"|ich\s+bin\s+(?:durch|fertig)(?:\s+f(?:ü|ue)r\s+heute)?"  # i18n-allow
    r"|das\s+war'?s(?:\s+f(?:ü|ue)r\s+heute)?"  # i18n-allow
    r"|das\s+war\s+alles(?:\s+f(?:ü|ue)r\s+heute)?"  # i18n-allow
    r"|das\s+ist\s+alles|mehr\s+brauche\s+ich\s+nicht"  # i18n-allow
    r"|that'?s\s+it(?:\s+for\s+(?:now|today))?"
    r"|keine\s+weiteren\s+fragen|ich\s+muss\s+(?:los|gehen)|du\s+kannst\s+gehen"  # i18n-allow
    r"|eso\s+es\s+todo(?:\s+por\s+(?:ahora|hoy))?|hemos\s+terminado|ya\s+terminamos"
    r"|no\s+necesito\s+nada\s+m(?:á|a)s|no\s+tengo\s+m(?:á|a)s\s+preguntas|me\s+tengo\s+que\s+ir"
    r"|cuelga|adi(?:ó|o)s|hasta\s+luego"
    r"|(?:é|e)\s+tudo(?:\s+por\s+(?:agora|hoje))?"  # i18n-allow
    r"|j(?:á|a)\s+termin(?:á|a)mos|termin(?:á|a)mos"  # i18n-allow
    r"|n(?:ã|a)o\s+preciso\s+de\s+mais\s+nada"  # i18n-allow
    r"|n(?:ã|a)o\s+tenho\s+mais\s+perguntas|tenho\s+(?:de|que)\s+ir"  # i18n-allow
    r"|por\s+hoje\s+(?:é|e)\s+s[óo]|por\s+agora\s+(?:é|e)\s+s[óo]"  # i18n-allow
    r"|desliga|adeus|at(?:é|e)\s+(?:logo|j(?:á|a))|tchau"  # i18n-allow
    r"|c'est\s+tout(?:\s+pour\s+(?:aujourd'hui|maintenant))?"
    r"|on\s+a\s+fini|j'ai\s+fini|je\s+dois\s+y\s+aller"
    r"|(?:è|e)\s+tutto(?:\s+per\s+oggi)?|abbiamo\s+finito|devo\s+andare"
    r"|dat\s+was\s+het(?:\s+voor\s+vandaag)?"
    r"|hepsi\s+bu\s+kadar"
    r"|to\s+wszystko"
    r"|就这样吧?|今天就到这里|先这样吧?|好了谢谢"  # i18n-allow: zh natural closings
)

_SEMANTIC_CLOSING_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A(?:(?:{_DISCOURSE_WORDS})[\s,.!]+)*"
    r"(?:(?:i\s+think|i\s+guess|ich\s+glaube|ich\s+denke|creo\s+que|acho\s+que|"  # i18n-allow
    r"je\s+pense\s+que|penso\s+che)[\s,]+)?"
    rf"(?:{_SEMANTIC_CLOSING_BODY})"
    rf"(?:[\s,.!]+(?:{_DISCOURSE_WORDS}))*[\s.!]*\Z",
    re.IGNORECASE,
)

# Anchored explicit-command regex kept for ``HANGUP_RE`` callers & diagnostics.
# Matches one or more comma/space-separated explicit hang-up or filler clauses,
# never ambiguous semantic closings like "das war's".
HANGUP_RE: Final[re.Pattern[str]] = re.compile(
    r"\A\s*(?:(?:please|bitte|por favor|okay|ok|jarvis|can you|could you|"  # i18n-allow
    r"kannst du|könntest du|du kannst|puedes|podrías|podes|podias)[\s,]+)*"  # i18n-allow
    r"(?:" + "|".join(_HANGUP_PATTERNS) + r")"
    r"(?:[\s,]+(?:please|bitte|por favor|now|jetzt|ahora|agora|jarvis))*[\s.!?]*\Z",  # i18n-allow
    re.IGNORECASE,
)

# Quotation marks that indicate an example or quoted phrase rather than a command.
_QUOTE_CHAR_RE: Final[re.Pattern[str]] = re.compile(r'["„“”«»`]')
_SINGLE_QUOTED_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s,(])'[^']{2,}'(?:$|[\s,.!?])")
# Clause separators for multi-clause / code-switched spoken commands.
_CLAUSE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[,;.!…—–。！、]+")
_CONJ_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\s+\b(?:and|und|et|y|e)\b\s+",  # i18n-allow
    re.IGNORECASE,
)
_WH_LEAD_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:what|how|why|when|where|who|which|was|wie|warum|wieso|wann|wo|welche|"  # i18n-allow
    r"qu[ée]|c[óo]mo|por\s+qu[ée]|o\s+que|como|comment|pourquoi|cosa|come)\b",
    re.IGNORECASE,
)


def _normalize_utterance(text: str | None) -> str:
    return " ".join((text or "").replace("’", "'").split())


def _has_quotation(text: str) -> bool:
    return bool(_QUOTE_CHAR_RE.search(text) or _SINGLE_QUOTED_RE.search(text))


def _is_closing_clause(clause: str) -> bool:
    return bool(
        _EXPLICIT_CLAUSE_RE.fullmatch(clause) or _SEMANTIC_CLOSING_RE.fullmatch(clause)
    )


def _clause_fits(clause: str) -> tuple[bool, bool]:
    """Return ``(recognized, is_closing)`` for one stripped clause."""
    if not clause:
        return True, False
    if _is_closing_clause(clause):
        return True, True
    if _DISCOURSE_CLAUSE_RE.fullmatch(clause):
        return True, False
    # Allow a coordinating conjunction joining two recognized clauses, e.g.
    # "okay and hang up" or "ciao and hang off".
    subclauses = [part.strip() for part in _CONJ_SPLIT_RE.split(clause) if part.strip()]
    if len(subclauses) > 1:
        has_closing = False
        for part in subclauses:
            if _is_closing_clause(part):
                has_closing = True
            elif not _DISCOURSE_CLAUSE_RE.fullmatch(part):
                return False, False
        return True, has_closing
    return False, False


def matched_hangup_pattern(text: str) -> str | None:
    """Identify the static matching branch for diagnostics without user text."""
    normalized = _normalize_utterance(text)
    if HANGUP_RE.fullmatch(normalized) is None and not user_asked_to_hang_up(normalized):
        return None
    return next(
        (pattern for pattern in _HANGUP_PATTERNS if re.search(pattern, normalized, re.IGNORECASE)),
        None,
    )


# --- Brain control sentinel (post-brain, semantic) ------------------------


def contains_end_signal(text: str | None) -> bool:
    """True if the brain response carries the hang-up sentinel."""
    return text is not None and END_CALL_SIGNAL in text


def supports_semantic_hangup(user_text: str | None) -> bool:
    """Recognize a complete conversational closing that warrants a question."""
    text = _normalize_utterance(user_text)
    if not text or len(text) > _MAX_HANGUP_CHARS or _has_quotation(text):
        return False
    if "?" in text or "¿" in text or "？" in text:
        return False
    return _SEMANTIC_CLOSING_RE.fullmatch(text) is not None


def user_asked_to_hang_up(user_text: str | None) -> bool:
    """Recognize a natural hang-up request across languages and code-switching.

    This is NEVER sufficient to disconnect by itself; Dodaios always asks for
    confirmation first and requires a separate explicit affirmative turn.
    """
    text = _normalize_utterance(user_text)
    if not text or len(text) > _MAX_HANGUP_CHARS or _has_quotation(text):
        return False
    if len(text.split()) > _MAX_HANGUP_WORDS:
        return False
    has_question = any(mark in text for mark in ("?", "¿", "？"))
    if has_question:
        if _WH_LEAD_RE.match(text):
            return False
        if not _MODAL_LEAD_RE.search(text):
            return False
    # Fast path for single complete expressions.
    body = text.rstrip("?.!…¿？。！ ")
    if not body:
        return False
    if _is_closing_clause(body):
        return True
    # Compositional multi-clause path: every clause must be a discourse filler
    # or a recognized closing, with at least one genuine closing clause.
    raw_clauses = [
        part.strip(" ?¿？")
        for part in _CLAUSE_SPLIT_RE.split(body)
        if part.strip(" ?¿？")
    ]
    if not raw_clauses:
        return False
    has_closing = False
    for clause in raw_clauses:
        recognized, is_closing = _clause_fits(clause)
        if not recognized:
            return False
        has_closing = has_closing or is_closing
    return has_closing


# --- Explicit confirmation & refusal to our own hang-up question ----------

_YES_WORD: Final[str] = (
    r"yes|yeah|yep|yup|sure|definitely|of\s+course|"
    r"ja|jawohl|jo|jep|jup|klar|genau|sicher|"  # i18n-allow
    r"s[íi]|claro|"
    r"sim|"
    r"oui|ouais|bien\s+s[ûu]r|"
    r"s[ìi]|certo|"
    r"evet|"
    r"tak|"
    r"да|"
    r"はい|うん|"
    r"네|예|응|"
    r"是的?|对|好的?|嗯"
)

_CONFIRM_TAIL: Final[str] = (
    r"please|please\s+do|do\s+it|go\s+ahead|"
    r"bitte|gerne|klar|genau|mach(?:'?s|\s+das|\s+es)?|"  # i18n-allow
    r"por\s+favor|hazlo|faz\s+isso|"  # i18n-allow
    r"s'il\s+te\s+pla[îi]t|s'il\s+vous\s+pla[îi]t|"
    r"per\s+favore|graag|alsjeblieft|l[üu]tfen|prosz[ęe]|пожалуйста|"  # i18n-allow
    r"now|jetzt|ahora|agora|maintenant|adesso|nu|"  # i18n-allow
    r"切って|끊어줘|挂断|挂吧"
)

_CONFIRM_HEAD_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A(?:{_YES_WORD})(?:[\s,]+(?:{_CONFIRM_TAIL}|" + "|".join(_HANGUP_PATTERNS) + r"))*\Z",
    re.IGNORECASE,
)

_CONFIRM_EXTRA_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A(?:{_CONFIRM_TAIL}|{_YES_WORD}|" + "|".join(_HANGUP_PATTERNS) + r")"
    rf"(?:[\s,]+(?:{_CONFIRM_TAIL}|" + "|".join(_HANGUP_PATTERNS) + r"))*\Z",
    re.IGNORECASE,
)

_DECLINE_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:"
    r"no|nope|nah|no\s+thanks|cancel|abort|never\s*mind|wait|"
    r"don'?t(?:\s+hang\s*(?:up|off))?|do\s+not(?:\s+hang\s*(?:up|off))?|"
    r"stay(?:\s+on(?:\s+the\s+(?:call|line))?)?|keep\s+talking|"
    r"nein|nee|n(?:ö|oe)|nicht(?:\s+auflegen)?|blo(?:ß|ss)\s+nicht|"  # i18n-allow
    r"abbrechen|abbruch|vergiss\s+es|warte(?:\s+noch)?|doch\s+nicht|"  # i18n-allow
    r"bleib(?:\s+dran|\s+bitte\s+dran)?|weiter(?:\s+reden)?|"  # i18n-allow
    r"n(?:ã|a)o(?:\s+desligues)?|cancela|fica\s+na\s+linha|espera|"  # i18n-allow
    r"no\s+cuelgues|qu(?:é|e)date|"
    r"non|ne\s+raccroche\s+pas|reste\s+en\s+ligne|annuler|"
    r"resta(?:\s+in\s+linea)?|non\s+riattaccare|"
    r"nee|niet\s+ophangen|blijf\s+aan\s+de\s+lijn|"
    r"hay[ıi]r|kapatma|"
    r"nie|nie\s+roz[łl][ąa]czaj|"
    r"нет|не\s+отключайся|оставайся|"
    r"いいえ|切らないで|"
    r"아니요|끊지\s*마|"
    r"不|不用|不要|别挂|取消"  # i18n-allow
    r")\Z",
    re.IGNORECASE,
)


def confirms_hangup(text: str) -> bool:
    """Recognize a separate explicit affirmative answer, never a hedge or new task."""
    normalized = _normalize_utterance(text)
    if not normalized or len(normalized) > _MAX_CONFIRM_CHARS or _has_quotation(normalized):
        return False
    if any(mark in normalized for mark in ("?", "¿", "？")):
        return False
    body = normalized.rstrip(".!…。！ ")
    if not body:
        return False
    clauses = [part.strip() for part in _CLAUSE_SPLIT_RE.split(body) if part.strip()]
    if not clauses or len(clauses) > 3:
        return False
    if _CONFIRM_HEAD_RE.fullmatch(clauses[0]) is None:
        return False
    return all(_CONFIRM_EXTRA_CLAUSE_RE.fullmatch(clause) is not None for clause in clauses[1:])


def declines_hangup(text: str) -> bool:
    """Recognize an explicit refusal to a pending hang-up confirmation."""
    normalized = _normalize_utterance(text)
    if not normalized or len(normalized) > _MAX_CONFIRM_CHARS or _has_quotation(normalized):
        return False
    if any(mark in normalized for mark in ("?", "¿", "？")):
        return False
    body = normalized.rstrip(".!…。！ ")
    if not body:
        return False
    clauses = [part.strip() for part in _CLAUSE_SPLIT_RE.split(body) if part.strip()]
    if not clauses or len(clauses) > 3:
        return False
    return all(
        _DECLINE_CLAUSE_RE.fullmatch(clause) is not None
        or _DISCOURSE_CLAUSE_RE.fullmatch(clause) is not None
        for clause in clauses
    ) and any(_DECLINE_CLAUSE_RE.fullmatch(clause) is not None for clause in clauses)


# --- Caller-language confirmation and cancellation prompts ----------------

_CONFIRMATION_QUESTIONS: Final[dict[str, str]] = {
    "de": "Möchtest du wirklich auflegen?",  # i18n-allow
    "en": "Do you really want to hang up?",
    "es": "¿De verdad quieres colgar?",
    "pt": "Queres mesmo desligar?",  # i18n-allow
    "fr": "Veux-tu vraiment raccrocher ?",
    "it": "Vuoi davvero riattaccare?",
    "nl": "Wil je echt ophangen?",
    "tr": "Gerçekten kapatmak istiyor musun?",
    "pl": "Czy na pewno chcesz się rozłączyć?",
    "ru": "Вы действительно хотите завершить звонок?",
    "ja": "本当に通話を終了しますか？",
    "ko": "정말 전화를 끊을까요?",
    "zh": "确定要挂断吗？",
}

_CANCELLED_REPLIES: Final[dict[str, str]] = {
    "de": "Okay, ich bleibe dran.",  # i18n-allow
    "en": "Okay, I'll stay on the call.",
    "es": "Vale, seguimos hablando.",
    "pt": "Ok, continuamos a falar.",  # i18n-allow
    "fr": "D'accord, je reste en ligne.",
    "it": "Va bene, resto in linea.",
    "nl": "Oké, ik blijf aan de lijn.",
    "tr": "Tamam, hatta kalıyorum.",
    "pl": "Dobrze, zostaję na linii.",
    "ru": "Хорошо, я остаюсь на линии.",
    "ja": "わかりました、通話を続けます。",
    "ko": "알겠습니다, 통화를 계속할게요.",
    "zh": "好的，我继续在线。",  # i18n-allow
}


def _hangup_lang(language: str | None) -> str:
    return str(language or "").strip().lower().replace("_", "-").split("-")[0]


def hangup_confirmation_question(language: str | None) -> str:
    """Ask for hang-up confirmation in the caller's resolved language."""
    return _CONFIRMATION_QUESTIONS.get(_hangup_lang(language), _CONFIRMATION_QUESTIONS["en"])


def hangup_cancelled_reply(language: str | None) -> str:
    """Confirm staying on the call in the caller's resolved language."""
    return _CANCELLED_REPLIES.get(_hangup_lang(language), _CANCELLED_REPLIES["en"])


class HangupConfirmation:
    """Host-owned two-turn voice hang-up state machine.

    The host arms this ONLY after delivering the confirmation question for a
    recognized hang-up request. Model output, repeated tool calls, and
    same-turn transcript fragments cannot arm or confirm it. Any non-affirmative
    separate utterance (greeting, refusal, hedge, or new topic) resets it, as
    does expiry or call teardown.
    """

    def __init__(self) -> None:
        self.pending_turn: object | None = None
        self.expires_at = 0.0

    @property
    def is_pending(self) -> bool:
        return self.pending_turn is not None and time.monotonic() < self.expires_at

    def reset(self) -> None:
        self.pending_turn = None
        self.expires_at = 0.0

    def arm(self, turn: object) -> None:
        self.pending_turn = turn
        self.expires_at = time.monotonic() + _CONFIRM_TTL_S

    def observe(self, text: str, turn: object) -> str:
        pending = self.pending_turn
        if pending is not None and time.monotonic() >= self.expires_at:
            self.reset()
            pending = None
        requested = user_asked_to_hang_up(text)
        if pending == turn:
            if requested:
                return "waiting"
            self.reset()
            return ""
        if pending is not None:
            self.reset()
            if confirms_hangup(text):
                return "confirmed"
            if declines_hangup(text):
                return "cancelled"
        return "request" if requested else ""


def strip_end_signal(text: str | None) -> str:
    """Remove the sentinel and trim surrounding whitespace.

    Safe on partial chunks and on the full response. ``scrub_for_voice`` also
    strips the sentinel for the production TTS path; this helper is the direct,
    dependency-free equivalent for call sites that do not scrub.
    """
    if not text:
        return text or ""
    return text.replace(END_CALL_SIGNAL, "").strip()


# --- Legacy exact-farewell fallback (backward compatibility) --------------
LEGACY_FAREWELL_PHRASES: Final[frozenset[str]] = frozenset(
    {
        "goodbye, ruben",
        "goodbye ruben",
        "auf wiedersehen, ruben",
        "auf wiedersehen ruben",
        "goodbye, sir",
        "goodbye sir",
    }
)


def should_preserve_language_for_hangup(
    text: str,
    *,
    has_established_language: bool,
    hangup_pending: bool,
) -> bool:
    """True when a hang-up phrase must not overwrite an established call language.

    Code-switched requests like ``"Okay, ciao, hang off"`` carry loanwords
    (``"ciao"``) that must never flip an already-established language.
    """
    clean = (text or "").strip()
    if not clean or not has_established_language:
        return False
    if user_asked_to_hang_up(clean):
        return True
    return hangup_pending and (confirms_hangup(clean) or declines_hangup(clean))


def is_legacy_farewell(normalized: str | None) -> bool:
    """True if ``normalized`` equals an old exact farewell phrase.

    ``normalized`` is expected pre-lowered and stripped of trailing ``!``/``.``
    by the caller (``text.strip().rstrip("!.").strip().lower()``).
    """
    return bool(normalized) and normalized in LEGACY_FAREWELL_PHRASES


__all__ = [
    "END_CALL_SIGNAL",
    "HANGUP_RE",
    "HangupConfirmation",
    "confirms_hangup",
    "contains_end_signal",
    "declines_hangup",
    "hangup_cancelled_reply",
    "hangup_confirmation_question",
    "is_legacy_farewell",
    "matched_hangup_pattern",
    "should_preserve_language_for_hangup",
    "strip_end_signal",
    "supports_semantic_hangup",
    "user_asked_to_hang_up",
]
