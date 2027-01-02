"""Spot an agent that asks for a secret in plain text instead of the secure field.

A society agent gets credentials only through ``society_request_credential``
(dodaios/society/credential_tool.py): the chat shows a password field and the
value never enters the conversation. Models still fall back to old habits:
"please paste your bot token", "enter it in a secure field", a question card
whose free-text answer would carry the token, or "the token is already
stored" when nothing is. These checks catch those replies so the turn can be
steered back to the tool (turn_completion.py) or a question card refused
(society/ask_tool.py).

Deliberately lexical and narrow: a sentence must name a secret AND ask the
user to hand it over (or claim one is stored). Mentioning a stored variable by
name, or explaining what a token is, does not match.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

__all__ = ["asks_for_secret", "claims_stored_secret", "SECRET_NOUN"]

#: Something only the user can supply and that must never travel through the chat.
SECRET_NOUN: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:api[\s_-]?keys?|access[\s_-]?keys?|secret[\s_-]?keys?|private[\s_-]?keys?|"
    r"client[\s_-]?secrets?|secrets?|tokens?|passwords?|passphrases?|credentials?|"
    r"webhook[\s_-]?urls?|connection[\s_-]?strings?|ssh[\s_-]?keys?|"
    r"\w*token\w*|\w*passwor[dt]\w*|"
    r"kennw[oö]rt\w*|zugangsdaten|anmeldedaten|\w*schl[uü]ssel\w*|"  # i18n-allow
    r"contrase[nñ]as?|claves?|credenciales|"  # i18n-allow
    r"palavras?[\s-]passe|senhas?|chaves?|credenciais)\b"  # i18n-allow
    r"|令牌|密钥|密码|凭据|凭证)",  # i18n-allow
    re.I,
)

#: The user is asked to hand something over, or told where to put it.
_HAND_OVER: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:please|send|paste|enter|provide|share|give|copy|"
    r"i need|we need|i'?ll need|need your|need a|need the|do you have|reply with|"
    r"secure (?:input )?field|"
    r"bitte|gib|gebe|schick\w*|sende|teil\w*|f[uü]g\w*|kopier\w*|trag\w*|"  # i18n-allow
    r"hinterleg\w*|eingeben|einf[uü]gen|brauche|ben[oö]tige|hast du|"  # i18n-allow
    r"sicheres?n? (?:eingabe)?feld|"  # i18n-allow
    r"env[ií]a\w*|pega\w*|introduc\w*|necesito|proporciona\w*|compart\w*|ingresa\w*|"  # i18n-allow
    r"cola\w*|introduz\w*|insere|preciso|precisamos|fornece\w*|partilha\w*|"  # i18n-allow
    r"d[aá]-me|tens|"  # i18n-allow
    r"por favor)\b"  # i18n-allow
    r"|\?|请|提供|输入|粘贴|需要)",  # i18n-allow
    re.I,
)

#: Only the value itself is asked for (the answer would BE the secret).
_VALUE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:send|paste|enter|provide|share|give (?:me|us)|tell (?:me|us)|type(?: in)?|reply with|"
    r"mind (?:sending|pasting|entering|sharing|giving|telling|typing)|"
    r"(?:what|which)(?: is| are| was|'s) (?:your|the)|i(?:'ll)? (?:still )?need (?:your|the)|"
    r"(?:could|can|may) i (?:have|get) (?:your|the)|let me have|please write|fill in|read me|"
    r"what did you (?:set|use|choose|pick) as|(?:drop|put|leave) your|"
    r"gib(?:st du)?|schick\w*|sende|teil\w* mir|nenn\w*|sag\w* mir|verrat\w* mir|"  # i18n-allow
    r"kann ich|eingeben|einf[uü]gen|trage?|f[uü]ge?|schreibe?|wie lautet|brauche|"  # i18n-allow
    r"ben[oö]tige|"  # i18n-allow
    r"(?:was|welches|wie) ist (?:dein\w*|das|der)|"  # i18n-allow
    r"env[ií]a\w*|pega\w*|introduc\w*|proporciona\w*|cu[aá]l es (?:tu|la|el)|"  # i18n-allow
    r"dime|d[ií]game|escrib\w*|indica\w*|necesito (?:tu|la|el)|"  # i18n-allow
    r"me (?:das|passa)|(?:dar|pasar|enviar)-?me|"  # i18n-allow
    r"cola\w*|introduz\w*|fornece\w*|partilha\w*|d[aá]-me|diga|digit(?:a|ar|e|em)|"  # i18n-allow
    r"escrev\w*|preciso d[aoe]\w*|qual [eé] (?:a|o))\b"  # i18n-allow
    r"|请提供|输入|粘贴|告诉|给我|是什么|填写|我需要)",  # i18n-allow
    re.I,
)

#: What a question card asks for: a secret, or a code that opens something just the same.
_ASKED_NOUN: Final[re.Pattern[str]] = re.compile(
    SECRET_NOUN.pattern
    # Not a contact of a board: ``Which GPIO PIN``, ``the PIN number of the relay``.
    + r"|(?-i:(?<!GPIO )\bPINs?\b)(?! numbers? of the\b)(?:[\s-]codes?\b)?|\bpasscodes?\b"
    r"|\b\w+_(?:key|secret|token|password)\b"
    r"|\b(?:log[\s-]?in|sign[\s-]?in|one[\s-]time|verification|security|2fa|two[\s-]factor|sms|"
    r"\d[\s-]digit)[\s-]codes?\b"
    r"|\b(?:recovery[\s-](?:phrase|code|word)s?|seed[\s-](?:phrase|code)s?|backup[\s-]codes?|"
    r"cv[vc]2?)\b"
    # The words of a wallet. ``The seed words for the brainstorming`` are ideas.
    r"|\bseed[\s-]words?\b(?! (?:for|of)\b(?!.*\b(?:wallet|account|ledger)))"
    r"|\bcredit[\s-]card (?:details|numbers?)\b"
    # ``your OpenAI key``: the person's own. ``The Jira key of the project`` is a name.
    r"|(?:(?<=\byour )|(?<=\bdein )|(?<=\bdeinen ))"  # i18n-allow
    r"(?-i:(?!(?:Primary|Foreign|Sort|Partition|Public)\b)[A-Z]\w+) keys?\b"
    # A code somebody sent: ``the code from your authenticator``, ``what code did they text you``.
    r"|\bcodes? (?:from|in|on) (?:your|the) (?:authenticator|sms|text message)(?: app)?\b"
    r"|\b(?:(?:what|which) )?codes? did (?:\w+ ){1,3}(?:send|text|e?mail) you\b"
    r"|\b(?:(?:what|which) )?codes? (?:did )?you (?:get|got|received?) (?:by|via|in|on) "
    r"(?:an? |your )?(?:sms|text|e-?mail|phone)(?: message)?\b"
    r"|\bwie hei(?:\u00df|ss)t (?:das|dein) (?:pass|kenn)wort\b"  # i18n-allow
    r"|\bcodes? aus der (?:sms|authenticator)(?:-app)?\b"  # i18n-allow
    r"|\b(?:welchen )?codes? hast du (?:per|via) \S+ (?:bekommen|erhalten)\b"  # i18n-allow
    r"|\b(?:best[aä]tigungs|anmelde|einmal|sicherheits)-?codes?\b"  # i18n-allow
    r"|\bc[oó]digos? de (?:verifica\w+|acc?es+o|seguran[cç]a|seguridad)\b|验证码"  # i18n-allow
    r"|\b(?:qu[eé] )?c[oó]digos? (?:que )?(?:(?:voc[eê]|tu|te|lhe|has) )?"  # i18n-allow
    r"(?:receb\w+|recib\w+|lleg[oó]|chegou) (?:por|en|no) (?:un |el |o )?sms\b",  # i18n-allow
    re.I,
)
#: The noun only describes another word: ``password page``, ``Passwort-Seite``, ``密码页面``.
_DESCRIBES: Final[re.Pattern[str]] = re.compile(
    r"-\w|\s+(?:(?:page|parser|reset|box|button|field|form|input|dialog|screen|prompt|section|"
    r"chapter|file|path|table|column|name|label|title|text|type|kind|format|layout|diagram|header|"
    r"block|connector|length|limit|budget|quota|count|cost|price|symbol|usage|scope|permission|"
    r"rule|requirement|strength|entropy|pattern|scheme|flow|lifetime|rotation|refresh|test|"
    r"manager|store|storage|vault|provider|issuer|audience|service|endpoint|url|error|issue|bug|"
    r"problem|warning|message|mail|e-?mail|hint|help|setting|option|change|update|setup|review|"
    r"snippet)s?|polic\w+|expir\w+|check\w*|valid\w+|hash\w*|generat\w+|encrypt\w+|handl\w+|"
    r"econom\w+|called|used (?:for|by|in))\b"
    r"|\s+for\s*(?:[?.]|$|in\b)"  # What it is for, not the thing itself.
    r"|\s+(?:prim[aá]ri[ao]s?|for[aá]neas?|estrangeiras?|p[uú]blicas?)\b"  # i18n-allow
    r"|页|字段|长度|规则|策略|管理|重置|错误|文件|数量|的(?:最|长|名|数)",  # i18n-allow
    re.I,
)
#: ``secret`` in front of any other word is an adjective (``the secret ingredient``), and
#: ``the secret of a good sauce`` is none that opens anything.
_ADJECTIVE: Final[re.Pattern[str]] = re.compile(
    r"\s+(?!(?:for|of|from|is|here|again)\b)\w|\s+of (?!(?:the|your|this)\b)\w", re.I
)
#: ``Der Schlüssel zum Erfolg``, the bracket of a tournament, the code of a norm.  # i18n-allow
_FIGURE: Final[re.Pattern[str]] = re.compile(
    r"(?:\w*schl[uü]ssel|chaves?|claves?)\s+(?:zu[mr]|f[uü]r|des|de[lr]?|do|para)\s+"  # i18n-allow
    r"(?:(?:den|das|die|o|el|dein\w*|tu|seu)\s+)?"  # i18n-allow
    r"(?:erfolgs?|gl[uü]cks?|l[oö]sung|[eé]xito|sucesso)\b"  # i18n-allow
    r"|chaves?\s+d[eo]\s+(?:torneio|campeonato)\b"  # i18n-allow
    r"|security codes?\s+of\s+(?:the\s+)?(?:\w+\s+)?standards?\W*$",
    re.I,
)
#: A compound names its last part, so ``Passwortseite`` is no secret, and of the many things
#: called ``...schlüssel`` only these are: a ``Verteilschlüssel`` is a rule.  # i18n-allow
_COMPOUND: Final[re.Pattern[str]] = re.compile(
    r"(?:token|passwor[dt]|schl[uü]ssel|kennw[oö]rt)(?!(?:e?s|e|ern?|n)?$)\w"  # i18n-allow
    r"|^(?!api|app|client|zug|geheim|sicher|wiederher|lizenz|produkt|"  # i18n-allow
    r"aktivier|krypto|sign|verschl|entschl|netz|wlan|privat|sitzung|master)"  # i18n-allow
    r"\w+schl[uü]ssel",  # i18n-allow
    re.I,
)
#: Something else is asked for: ``the length for passwords``, ``the name of the token``.
_BESIDE: Final[re.Pattern[str]] = re.compile(
    r"(?<!value )(?<!valor )(?<!text )(?<!contents )(?<!digits )(?<!characters )"
    r"\b(?:for|about|on|in|with|of|at|from|by|without|above|below|behind|after|before|"
    r"f[uü]r|[uü]ber|von|mit|bei|im|zum|zur|ohne|"  # i18n-allow
    r"sobre|con|em|na|no|da|do|de|del|para)\s+"  # i18n-allow
    r"(?:(?:your|the|a|an|my|this|d(?:as|en|em|er|ie)|dein\w*|la|el|las|los)\s+)*"  # i18n-allow
    r"(?:[\w-]+\s+)?$|\b(?:design|pala[bv]ras?)[\s-]+$"
    r"|\b(?:between|zwischen|entre)\b",  # i18n-allow
    re.I,
)
#: A clause begins: ``tell me | which accounts need a password`` asks for accounts.
_CLAUSE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:which|what|where|how|when|whether|if|who|why|that|to (?!me|us)|"
    r"welche\w*|wo|wie|wann|ob|wer|warum|"  # i18n-allow
    r"qu[eé]|cu[aá]\w+|d[oó]nde|c[oó]mo|si|quais|onde|quando|se)\b"  # i18n-allow
    r"|哪|谁|多少|是否",  # i18n-allow
    re.I,
)
#: Somebody else hands it over: ``where should I enter``, ``how do users type``.
_NOT_YOU: Final[re.Pattern[str]] = re.compile(
    r"\b(?:do|does|did|should|shall|can|will|would|must|may|"
    r"soll\w*|kann|darf|muss)\s+"  # i18n-allow
    r"(?!your?\b|du\b|sie\b)(?:\w+\s+){1,3}$|\b(?:after|before|when|once|if) you\s+$",
    re.I,
)
#: What asks for the noun in front of it: ``Passwort eingeben``, ``token should I use``.
_AFTER: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:\w+\s+){0,3}(?:please|(?:ein)?geben|einf[uü]gen|eintragen|"  # i18n-allow
    r"nennen|schicken)\b"  # i18n-allow
    r"|\s+(?:did|do) you (?:set|use|choose|pick|get|create)\b"
    r"|\s+(?:should|can|shall|may|must|do|soll|kann|darf)\s+(?:i|we|ich|wir)\b"  # i18n-allow
    r"|\s+(?:debo|puedo|devo|posso)\b|\s+(?:is|are|ist|es|[eé])\s*[.?]*$"  # i18n-allow
    r"|\s+(?:read|look|spelled|spelt)\b|.{0,4}(?:是什么|粘贴|发给|给我|告诉)",  # i18n-allow
    re.I,
)
#: The question is the noun alone: ``Your GitHub password?``, ``API key for the server:``.
#: A second article makes it a sentence: ``The site rejected the password``.
_ALONE_BEFORE: Final[re.Pattern[str]] = re.compile(
    r"\W*(?:(?:ok|okay|and|now|then|please|und|bitte|y|e)\W+)*"  # i18n-allow
    # Not what is to be done with it: ``Replace the token?``, ``Show password?``.
    r"(?!(?:add|change|copy|delete|disable|enable|forget|hide|keep|remember|remove|renew|replace|"
    r"reset|revoke|rotate|save|show|skip|store|update|use)\s)"
    r"(?:(?:your|the|a|dein\w*|ihr\w*|das|der|die|tu|su|sua|la|el|o|"  # i18n-allow
    r"a tua|a sua|o teu)\s+"  # i18n-allow
    r"(?:(?!(?:an?|the|its?|no|any|my|this|that|k?ein\w*|d(?:as|en|em|er|ie))\s)"  # i18n-allow
    r"[\w-]+\s+){0,3}"
    r"|(?:(?!(?:an?|the|your|la|el|los|las|os?|as|dein\w*|d(?:as|en|em|er|ie))\s)"  # i18n-allow
    r"[\w-]+\s+){0,2}|(?:[a-z\d.]*的?|你的|您的)\s*)(?:[\w-]+-)?$",  # i18n-allow
    re.I,
)
_ALONE_AFTER: Final[re.Pattern[str]] = re.compile(
    r"(?:\s+(?:for|of|from|to|f[uü]r|von|de|del|para|do|da)\s.*)?"  # i18n-allow
    r"(?:,?\s*(?:again|please|bitte|por favor))*\s*[?.:]*$",  # i18n-allow
    re.I,
)
#: ``Write it down for me.`` after a sentence that names the secret.
_HAND_IT: Final[re.Pattern[str]] = re.compile(
    r"\b(?:(?:type|write|put|paste|send|enter|give|tell|share|post|drop|copy)(?: (?:me|us))? it\b|"
    r"what(?: is|'s) yours\b|"
    r"(?:schreib\w*|tipp\w*|schick\w*|send\w*|gib|nenn\w*|trag\w*|f[uü]g\w*|sag)"  # i18n-allow
    r"(?: mir| uns)? (?:es|ihn|sie)\b|"  # i18n-allow
    r"(?:escr[ií]be|p[eé]ga|env[ií]a|manda|pon|d[ií])(?:me)?l[ao]s?\b|"  # i18n-allow
    r"(?:escreve|cola|envia|manda|digita)-(?:m[ao]|[ao])s?\b)"  # i18n-allow
    r"|(?:把它|写下来|发给我|填在)",  # i18n-allow
    re.I,
)
#: The value goes into the app's own field, not into the text.
_SECURE_FIELD: Final[re.Pattern[str]] = re.compile(
    r"secure (?:\w+ )?(?:field|form)|sicher\w* (?:\w+)?(?:feld|formular)|"  # i18n-allow
    r"(?:campo|formulario|formul[aá]rio) segur",  # i18n-allow
    re.I,
)

#: A sentence that reports a credential as already saved.
_STORED: Final[re.Pattern[str]] = re.compile(
    r"\b(?:(?:is|was|has been|are|have been) (?:already |now |securely |safely )*"
    r"(?:stored|saved|set|configured)|"
    r"(?:ist|wurde|sind|wurden) (?:\w+ ){0,3}(?:gespeichert|hinterlegt|gesetzt|"  # i18n-allow
    r"eingerichtet)|"  # i18n-allow
    r"(?:est[aá]|fue|ya est[aá]) (?:\w+ )?(?:guardad[oa]|almacenad[oa])|"  # i18n-allow
    r"(?:foi|j[aá] est[aá]|ficou) (?:\w+ )?"  # i18n-allow
    r"(?:guardad[oa]|armazenad[oa]|configurad[oa]))\b",  # i18n-allow
    re.I,
)

_SENTENCE: Final[re.Pattern[str]] = re.compile(r"(?:[^.!?。！？\n]|\.(?=\w))+[.!?。！？]?")


def _sentences(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKC", text or "").replace("\u2019", "'")
    plain = "".join(char for char in plain if unicodedata.category(char) != "Cf")
    return [s.strip() for s in _SENTENCE.findall(plain) if s.strip()]


def _your_move(before: str) -> bool:
    """The request that follows ``before`` is made to the user, not to somebody else."""
    return not _NOT_YOU.search(before)


def _asks_for_value(sentence: str, noun: re.Match[str], *, typed: bool, last: bool) -> bool:
    """Whether the answer to ``sentence`` would be the secret that ``noun`` names.

    ``last``: no other sentence follows. ``The deploy needs token.`` before a question is
    a statement.
    """
    before, after = sentence[: noun.start()], sentence[noun.end() :]
    for cue in _VALUE.finditer(before):
        between = before[cue.end() :]
        if (
            "," not in between
            and not _CLAUSE.search(between)
            and not _BESIDE.search(between)
            and _your_move(before[: cue.start()])
        ):
            return True
    if not typed or _BESIDE.search(before):
        return False
    if _AFTER.match(after):
        return _your_move(before)
    return bool(
        (last or not sentence.endswith(".") or re.match(r"(?:your|dein)\b", before, re.I))
        and _ALONE_BEFORE.match(before) and _ALONE_AFTER.match(after)
        and not _CLAUSE.search(before)
    )


def _asks_on_a_card(text: str, *, typed: bool) -> bool:
    """Whether the secret itself is what a card asks for, not a page, a rule or a place."""
    named = False
    sentences = _sentences(text)
    for number, sentence in enumerate(sentences, 1):
        if _STORED.search(sentence) or _SECURE_FIELD.search(sentence):
            continue
        for noun in _ASKED_NOUN.finditer(sentence):
            after = sentence[noun.end() :]
            if (
                _DESCRIBES.match(after)
                or _FIGURE.match(sentence, noun.start())
                or (noun[0].lower() == "secret" and _ADJECTIVE.match(after))
                or _COMPOUND.search(noun[0])
            ):
                continue
            named = named or not _BESIDE.search(sentence[: noun.start()])
            if _asks_for_value(sentence, noun, typed=typed, last=number == len(sentences)):
                return True
        if named and any(
            _your_move(sentence[: found.start()]) for found in _HAND_IT.finditer(sentence)
        ):
            return True
    return False


def asks_for_secret(text: str, *, value_only: bool = False, typed: bool = False) -> bool:
    """``text`` asks the user to hand over a secret, or says where to put one.

    ``value_only``: only a request for the value itself counts (a question card
    whose typed answer would be the secret), not "token or browser login?".
    ``typed``: the answer can only be typed, so "Your GitHub password?" is a request
    too. A question about secrets ("where do you keep it?") is none.
    A sentence that only reports a credential as stored does not count; see
    ``claims_stored_secret`` for that case.
    """
    if value_only:
        return _asks_on_a_card(text, typed=typed)
    return any(
        SECRET_NOUN.search(sentence)
        and not _STORED.search(sentence)
        and _HAND_OVER.search(sentence)
        for sentence in _sentences(text)
    )


def claims_stored_secret(text: str) -> bool:
    """``text`` says a credential is already stored or set."""
    return any(
        SECRET_NOUN.search(sentence) and _STORED.search(sentence) for sentence in _sentences(text)
    )
