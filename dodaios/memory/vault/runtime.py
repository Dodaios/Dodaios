"""The process-wide memory vault and the helpers prompt builders and tools call.

``prompt_block()`` is what every engine (chat, realtime voice, GPT-Live)
puts into its instructions; ``remember_explicitly()`` is what a "remember
that ..." request writes. Both are cheap: the block is cached and only
rebuilt after a write.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from dodaios.memory.vault.identifiers import extract_identifiers
from dodaios.memory.vault.models import Memory, WriteResult
from dodaios.memory.vault.store import MemoryVault
from dodaios.rsi import overlay, params

log = logging.getLogger(__name__)

VAULT_FILENAME = "vault.db"

_HEADER = (
    "## What you know about the user (long-term memory)\n"
    "Follow stored preferences and standing instructions consistently across "
    "conversations unless the user explicitly overrides or revokes them; use "
    "other facts when helpful and never recite them unprompted. Search with "
    "memory-search for anything not listed here."
)

_active: MemoryVault | None = None
_lock = threading.Lock()
_cache: dict[bool, tuple[int, str]] = {}
_generation = 0
_budgets = {"full": 2400, "compact": 1200}


def vault_path(config: Any) -> Path:
    """``memory.vault.path`` if set, else ``<memory.data_dir>/memory/vault.db``."""
    memory = getattr(config, "memory", None)
    vault_cfg = getattr(memory, "vault", None)
    explicit = str(getattr(vault_cfg, "path", "") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    from dodaios.core.config import DATA_DIR

    data_dir = str(getattr(memory, "data_dir", "") or "").strip()
    base = Path(data_dir) if data_dir and data_dir not in ("./data", "data") else DATA_DIR
    return base / "memory" / VAULT_FILENAME


def open_from_config(config: Any) -> MemoryVault | None:
    """Open the vault and make it the active one; ``None`` when switched off."""
    vault_cfg = getattr(getattr(config, "memory", None), "vault", None)
    if vault_cfg is not None and not getattr(vault_cfg, "enabled", True):
        set_active(None)
        return None
    if _active is not None:
        return _active
    if vault_cfg is not None:
        _budgets["full"] = int(getattr(vault_cfg, "profile_max_chars", 2400))
        _budgets["compact"] = max(400, _budgets["full"] // 2)
    vault = MemoryVault(vault_path(config))
    set_active(vault)
    return vault


def _bump_locked() -> None:
    global _generation
    _generation += 1
    _cache.clear()


def set_active(vault: MemoryVault | None) -> None:
    global _active
    with _lock:
        old, _active = _active, vault
        _bump_locked()
    if old is not None and old is not vault:
        try:
            old.close()
        except Exception:  # broad-except: closing an old handle never fails a swap
            log.debug("memory vault: could not close the old handle", exc_info=True)


def active() -> MemoryVault | None:
    return _active


def changed() -> None:
    """Drop the cached prompt block; called after every write."""
    with _lock:
        _bump_locked()


def budget_chars(*, compact: bool = False) -> int:
    """Characters the always-on block may use (voice gets the compact budget)."""
    return _budgets["compact" if compact else "full"]


def prompt_block(*, compact: bool = False, vault: MemoryVault | None = None) -> str:
    """The always-on memory block, ``""`` while no vault runs or it is empty.

    ``vault`` reads another vault than the live one (a benchmark run's copy).
    Such a read, and any read inside a benchmark run, neither uses nor fills
    the cache: the cache belongs to live turns.
    """
    replay = vault is not None or overlay.replaying()
    with _lock:
        target = vault or _active
        if target is None:
            return ""
        gen = _generation
        if not replay:
            cached = _cache.get(compact)
            if cached is not None and cached[0] == gen:
                return cached[1]
    try:
        body = target.profile_block(max_chars=_budgets["compact" if compact else "full"])
    except Exception:  # broad-except: a vault fault never breaks a prompt build
        log.warning("memory vault: could not build the prompt block", exc_info=True)
        return ""
    block = f"{_HEADER}\n{body}" if body else ""
    if not replay:
        with _lock:
            if _generation == gen and _active is target:
                _cache[compact] = (gen, block)
    return block


# Words that hint at a kind, in the shipped input languages.
_WORDS = {
    "procedural": (
        "always never don't stop avoid reply answer format "
        "immer nie niemals künftig zukünftig antworte vermeide duze sieze "  # i18n-allow
        "siempre nunca"  # i18n-allow
    ),
    "preference": (
        "like love hate prefer prefers preferred favorite favourite concise brief detailed "
        "emojis smalltalk "
        "mag liebe hasse lieber bevorzuge bevorzugt kurz ausführlich direkt "  # i18n-allow
        "prefiero gusta"  # i18n-allow
    ),
    "relationship": (
        "wife husband partner girlfriend boyfriend mother father mom dad sister brother "
        "son daughter friend colleague boss "
        "frau mann freundin freund mutter vater schwester bruder sohn tochter "  # i18n-allow
        "kollege kollegin chef chefin"  # i18n-allow
    ),
    "project": (
        "project deadline goal plan launch projekt ziel abgabe frist"  # i18n-allow
    ),
}

#: Words that say nothing about what a message is about (shipped input languages).
_STOPWORDS = frozenset(
    (
        "the and you your what when where who how why can could would should will "
        "are was were have has had this that these those with from for about into "
        "please tell know remember just also some any more much very "
        "der die das und ich du wir ihr sie ist sind war was wer wie wo wann warum "  # i18n-allow
        "ein eine einen dem den des mit von für über auf noch auch bitte mal mir "  # i18n-allow
        "mich dir dich mein meine kannst kann weißt hast habe nicht oder aber "  # i18n-allow
        "que los las una por para como con del pero"  # i18n-allow
    ).split()
)


#: Words for the person a memory is about, and how it goes on: "The user has ...", "likes ...".
_PERSON_WORDS = frozenset(
    "user users person their they them she her his him "
    "does not like likes want wants prefer prefers use uses "
    "nutzer nutzerin benutzer ihre ihren seine seinen "  # i18n-allow
    "hat hatte haben wird keine keinen mag möchte bevorzugt nutzt "  # i18n-allow
    "usuario usuaria usuário usuária persona pessoa ela ele seu sua "  # i18n-allow
    "tiene está gusta quiere prefiere tem não gosta quer prefere uma "  # i18n-allow
    "last since seit letzten letztem letzter desde "  # i18n-allow
    "ユーザー 사용자".split()  # i18n-allow
)
#: Words of everyday life: in many sentences, so one of them alone links none to a memory.
_EVERYDAY = frozenset(
    "over than then there here out off not but all because during after before without work works "
    "working worked live lives living lived learn learns learning study plan plans planned "
    "planning called take takes make makes made need needs started finished currently usually "
    "always often never sometimes every daily weekly today tomorrow yesterday morning evening "
    "night day days week weeks weekend month months year years next new old good short "
    "long home house office company team project projects meeting language euros family daughter "
    "son wife husband mother father sister brother children partner friends friend favorite "
    "favourite important together something question questions answer answers application monday "
    "tuesday wednesday thursday friday saturday sunday mondays tuesdays wednesdays thursdays "
    "fridays saturdays sundays january february march april may june july august september "
    "october november december spring summer autumn winter "
    "bei nach aus zum zur vom als wenn dass sich gegen ohne durch mehr sehr wurde "  # i18n-allow
    "arbeitet arbeiten arbeite arbeit wohnt wohnen lebt leben lernt lernen lerne "  # i18n-allow
    "plant planen heißt nimmt macht geht braucht aktuell derzeit gerade zurzeit "  # i18n-allow
    "momentan normalerweise meistens immer oft nie täglich jeden jede jedes heute "  # i18n-allow
    "morgen gestern abend abends morgens woche wochen wochenende monat monate jahr "  # i18n-allow
    "jahre tag tage nächsten neue neuen kurz lang zuhause büro firma "  # i18n-allow
    "projekt besprechung sprache familie tochter sohn frau mann mutter vater "  # i18n-allow
    "schwester bruder kinder freund freundin lieblings wichtig zusammen frage "  # i18n-allow
    "fragen antwort montag dienstag mittwoch donnerstag freitag samstag sonntag "  # i18n-allow
    "montags dienstags mittwochs donnerstags freitags samstags sonntags januar "  # i18n-allow
    "februar märz mai juni juli oktober dezember frühling sommer herbst "  # i18n-allow
    "sobre sin entre hasta muy más cuando donde porque sem até muito mais quando "  # i18n-allow
    "onde "  # i18n-allow
    "trabaja trabajar trabajo vive vivir aprende aprender estudia toma hace llama "  # i18n-allow
    "necesita actualmente normalmente siempre nunca cada día días hoy mañana ayer "  # i18n-allow
    "noche semana semanas mes año años último próximo nuevo nueva casa "  # i18n-allow
    "oficina empresa equipo proyecto reunión idioma familia hija hijo esposa "  # i18n-allow
    "marido madre padre hermana hermano amigo amiga favorito favorita importante "  # i18n-allow
    "juntos pregunta respuesta lunes martes miércoles jueves viernes sábado "  # i18n-allow
    "domingo enero febrero marzo abril mayo junio julio agosto septiembre octubre "  # i18n-allow
    "noviembre diciembre primavera verano otoño invierno "  # i18n-allow
    "trabalha trabalhar trabalho mora estuda chama precisa faz atualmente "  # i18n-allow
    "geralmente sempre dia dias hoje amanhã ontem manhã noite mês ano anos novo "  # i18n-allow
    "nova escritório equipa equipe projeto reunião língua família filha filho "  # i18n-allow
    "mulher mãe pai irmã irmão resposta segunda terça quarta quinta sexta janeiro "  # i18n-allow
    "fevereiro março maio junho julho setembro outubro novembro dezembro verão "  # i18n-allow
    "outono inverno".split()  # i18n-allow
)
#: A run of a script that puts no spaces between words; the kana of Japanese grammar end one.
_UNSPACED = r"[\u30a0-\u30ff\u3400-\u9fff\uac00-\ud7af]"


def content_words(text: str) -> frozenset[str]:
    """The words of ``text`` that say what it is about."""
    plain = re.sub(r"用户|[\u3040-\u309f]", " ", (text or "").casefold())  # i18n-allow
    skip = _STOPWORDS | _PERSON_WORDS
    return frozenset(
        word
        for word in re.findall(rf"{_UNSPACED}+|\w+", plain)
        if word not in skip and len(word) > (1 if re.match(_UNSPACED, word) else 2)
    )


def _one_word(a: str, b: str) -> bool:
    """One word, also in another form or inside a compound ("allergy", "allergic")."""
    least, piece = 5, len(os.path.commonprefix((a, b)))
    if re.match(_UNSPACED, a):
        match = SequenceMatcher(None, a, b, autojunk=False).find_longest_match()
        least, piece = 2, match.size
    elif a in b or b in a:
        piece = min(len(a), len(b))
    return a == b or piece >= max(least, 0.6 * min(len(a), len(b)))


def _pieces(words: frozenset[str]) -> set[str]:
    """What two words must share to be one word (:func:`_one_word`): the word or a part of it."""
    found = set(words)
    for word in words:
        size = 2 if re.match(_UNSPACED, word) else 5
        found |= {word[i : i + size] for i in range(len(word) - size + 1)}
    return found


def says(text: str, memory: str, *, surely: bool = False) -> bool:
    """Does ``text`` say (part of) what ``memory`` says? By words, so it can only estimate:
    two of the memory's words or half of them, and one that tells something where it has any.

    The only word that tells something is enough, except when ``surely``: where a wrong yes
    would bring something back.
    """
    return Said([memory], surely=surely).anywhere_in(text)


class Said:
    """Many memories to look for in many texts (:func:`says`), each compared only with those it
    shares a piece of a word with."""

    def __init__(self, memories: list[str], *, surely: bool = False) -> None:
        self._surely = surely
        self._own = [content_words(memory) for memory in memories]
        self._by_piece: dict[str, set[int]] = {}
        for index, own in enumerate(self._own):
            for piece in _pieces(own):
                self._by_piece.setdefault(piece, set()).add(index)

    def anywhere_in(self, text: str) -> bool:
        words = content_words(text)
        near = set().union(*(self._by_piece.get(piece, ()) for piece in _pieces(words)))
        return any(self._told(self._own[index], words) for index in near)

    def _told(self, own: frozenset[str], words: frozenset[str]) -> bool:
        shared = {word for word in own if any(_one_word(word, other) for other in words)}
        telling = own - _EVERYDAY
        if telling and not telling & shared:
            return False
        only_one = len(telling) == 1 and not self._surely
        return only_one or len(shared) >= min(2, (len(own) + 1) // 2)


#: Budget and size of the per-message recall are the parameters ``recall.turn_max_chars``,
#: ``recall.turn_limit`` and ``recall.relative_floor`` (dodaios/rsi/params/catalog.py).

_TURN_HEADER = (
    "## Possibly relevant memories (looked up for this message)\n"
    "From the user's long-term memory; use them only if they fit the question."
)


@dataclass(frozen=True, slots=True)
class Recall:
    """What one message brings to the model's mind."""

    #: Ids of the memories the always-on block holds anyway.
    in_mind: frozenset[str]
    #: The memories looked up for this message, best first.
    chosen: tuple[Memory, ...]
    #: Their lines as the prompt shows them.
    lines: tuple[str, ...]

    @property
    def chars(self) -> int:
        """Characters this recall adds to the prompt (the header included)."""
        if not self.lines:
            return 0
        return len(_TURN_HEADER) + sum(len(line) + 1 for line in self.lines)

    def shows(self, memory_id: str) -> bool:
        """True when the model has this memory in front of it for the message."""
        return memory_id in self.in_mind or any(m.id == memory_id for m in self.chosen)


_NOTHING = Recall(frozenset(), (), ())


def in_mind_ids(vault: MemoryVault, *, compact: bool = False) -> frozenset[str]:
    """Ids of the memories the always-on block holds: what the model has without a lookup."""
    budget = _budgets["compact" if compact else "full"]
    hidden = overlay.hidden_memories()
    return frozenset(
        m.id
        for _, memories in vault.profile_selection(max_chars=budget)
        for m in memories
        if m.id not in hidden
    )


def recall_for(
    vault: MemoryVault,
    user_text: str,
    *,
    compact: bool = False,
    in_mind: frozenset[str] | None = None,
) -> Recall:
    """Which memories this message brings up. Reads only: nothing is counted or cached.

    Cheap and local: one FTS query on the vault, no model call. ``in_mind``
    hands in the always-on ids when the caller already has them (a benchmark
    run asks hundreds of messages against one unchanged vault).
    """
    identifiers = extract_identifiers(user_text)
    words = [
        w for w in re.findall(r"\w+", user_text.casefold()) if len(w) > 2 and w not in _STOPWORDS
    ]
    if not words and not identifiers:
        return _NOTHING
    search_query = " ".join(dict.fromkeys([*identifiers, *words]))
    limit = int(params.get("recall.turn_limit"))
    max_chars = int(params.get("recall.turn_max_chars"))
    if in_mind is None:
        in_mind = in_mind_ids(vault, compact=compact)
    # A message that matches nothing well enough brings up nothing. The relative
    # floor below cannot say that: the best hit always passes its own share.
    min_score = float(params.get("recall.min_score"))
    hidden = overlay.hidden_memories()
    hits = [
        h
        for h in vault.search(search_query, limit=limit * 2)
        if h.memory.id not in in_mind and h.memory.id not in hidden and h.score >= min_score
    ]
    hits = _with_lessons(vault, user_text, hits, in_mind)
    if not hits:
        return Recall(in_mind, (), ())
    floor = hits[0].score * float(params.get("recall.relative_floor"))
    lines: list[str] = []
    used = 0
    chosen: list[Memory] = []
    for hit in hits:
        if hit.score < floor or len(lines) >= limit:
            break
        memory = hit.memory
        line = f"- {memory.text}"
        if memory.valid_from and memory.origin != "imported":
            line += f" (since {memory.valid_from[:10]})"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
        chosen.append(memory)
    return Recall(in_mind, tuple(chosen), tuple(lines))


def turn_block(user_text: str, *, compact: bool = False, vault: MemoryVault | None = None) -> str:
    """Memories that match this message and are not already always in mind.

    ``""`` when nothing fits, no vault runs or the message has no content
    words. A live turn counts the shown memories as used; a benchmark run
    (another ``vault``, or an active overlay) counts nothing.
    """
    replay = vault is not None or overlay.replaying()
    vault = vault or _active
    if vault is None or not user_text.strip():
        return ""
    try:
        found = recall_for(vault, user_text, compact=compact)
    except Exception:  # broad-except: recall must never break a turn
        log.warning("memory vault: per-message recall failed", exc_info=True)
        return ""
    if not found.lines:
        return ""
    if not replay:
        try:
            vault.mark_used([m.id for m in found.chosen])
        except Exception:  # broad-except: a usage counter is not worth failing a turn over
            log.debug("memory vault: could not count recall use", exc_info=True)
    return _TURN_HEADER + "\n" + "\n".join(found.lines)


def _with_lessons(
    vault: Any, user_text: str, hits: list[Any], in_mind: frozenset[str]
) -> list[Any]:
    """Rank lessons and how-to notes that fit this message in with the search hits.

    A lesson is recalled by what it was about (its words and the situation
    that triggered it), not only by the words of its sentence, and it ranks
    next to the best hit: the rule matters more than a related fact.
    """
    from dodaios.memory.vault import lessons
    from dodaios.memory.vault.models import SearchHit

    hidden = overlay.hidden_memories()
    fitting = [
        (m, s)
        for m, s in lessons.recall(vault, user_text)
        if m.id not in in_mind and m.id not in hidden
    ]
    if not fitting:
        return hits
    top = hits[0].score if hits else 1.0
    base = float(params.get("recall.lesson_base"))
    cap = float(params.get("recall.lesson_cap"))
    best: dict[str, SearchHit] = {h.memory.id: h for h in hits}
    for memory, similarity in fitting:
        score = top * min(cap, base + similarity)
        known = best.get(memory.id)
        if known is None or known.score < score:
            best[memory.id] = SearchHit(memory, score)
    return sorted(best.values(), key=lambda h: h.score, reverse=True)


_KIND_HINTS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(r"\b(" + "|".join(map(re.escape, words.split())) + r")\b", re.I))
    for kind, words in _WORDS.items()
)


def guess_kind(text: str) -> str:
    """A kind for an explicit request, without a model call."""
    for kind, pattern in _KIND_HINTS:
        if pattern.search(text):
            return kind
    return "profile"


#: Before a request these words make it something else: "I remember that my ...".
_TELLING = (
    "i we you they he she it who to not never always still can cannot cant dont didnt will would "
    "ich er sie wir man nicht yo él ella usted nadie no se que quien eu ele ela não"  # i18n-allow
)
#: A request opens its clause, or follows the assistant's name (a person may give it any). So
#: "do you remember", "I want to save money" and "don't remember that" are none.
_OPENING = (
    r"(?:(?:^|[.!?\n])\s{0,3}(?:(?:hey|hi|hello|hallo|hola|oye|olá)\s+)?"  # i18n-allow
    rf"(?!(?:{'|'.join(_TELLING.split())})\b)[\w-]+\s"
    r"|^|[.!?;:,\n(¿¡]|[。！？，]|[-–—]\s"
    r"|\b(?:please|kindly|and|then|also|just|so|ok|okay|hey(?: \w+)?)\b"
    r"|\b(?:bitte|und|dann|por favor|y|e)\b)\s{0,3}[\"'“”„«]?"  # i18n-allow
    r"(?:(?:please|also|just|always|bitte|por favor)\s{1,3}){0,3}"  # i18n-allow
    r"(?:(?:(?:can|could|will|would) you|i(?:'d| would)? (?:want|need|like) you to"
    r"|you (?:should|can|must|(?:need|have) to)|make sure (?:you|to)|be sure to)\s+"
    r"(?:(?:please|also|always)\s+)?)?"
)
#: "Remember what I like?" asks for a memory, "merk dir das nicht" refuses one (i18n-allow).
_ASKED_BACK = r"(?:what|who|when|where|why|how|which|whether|if)\b"
_THAT = r"(?:dir|das|es|dies|davon|bitte|bloß|lieber|that|this|it|isso|isto)"  # i18n-allow
_NOT = r"(?:nicht|not|não)\b"  # i18n-allow
_NO_REQUEST = rf"\b(?!\s+{_ASKED_BACK})(?!(?:\s+{_THAT}){{0,4}},?\s+{_NOT})"
_SAME_SENTENCE = r"\b[^.!?\n]{0,80}?\b"
_REQUESTS = (
    r"remember|memori[sz]e|don'?t forget|do not forget|(?:keep|bear) in mind",
    r"take note(?=[:,]| that| of)|make (?:a |yourself a )?(?:mental )?note|(?:note|jot) down",
    r"never forget",
    r"note(?= (?:i|my|we|our)\b)|(?:let'?s )?(?:note|save|store|write) (?:down )?that"
    r"(?= (?:i|my|we|our|you|the|he|she|they|his|her|\w+ (?:is|are|has|have|likes))\b)",
    r"(?:save|store|note) (?:this|that|it)(?= ?(?:$|[.,;:!?]|please|for later|down))",
    r"(?:write|keep|put|take) (?:this|that|it) (?:down|in mind)",
    rf"(?:add|save|store|put|write|commit|log|keep|update){_SAME_SENTENCE}"
    r"(?:your (?:memory|memories|notes|notebook)|my memory|to memory|in mind)",
    r"(?:save|store|keep|put) in memory(?=[:,]| that)",
    r"merke? (?:es |das )?dir|merken sie sich|notiere?",  # i18n-allow
    r"(?<=bitte )merken(?=\s*(?:$|[.,:;!]| dass))",  # i18n-allow
    r"denke? (?:(?:bitte|immer) ){0,2}(?:dran|daran)",  # i18n-allow
    rf"behalte?{_SAME_SENTENCE}(?:(?:hinter)?kopf|gedächtnis|erinnerung)",  # i18n-allow
    r"schreibe? (?:(?:es|das|dies|dir|bitte|mal) ){1,3}auf(?! \w+isch| deutsch)"  # i18n-allow
    r"|schreibe? auf(?=[:,]| dass)",  # i18n-allow
    r"speichere?(?: (?:dir|bitte|mal|ab))*(?=,|:| (?:das|es|dies|dass)\b)",  # i18n-allow
    rf"(?:nimm|füge?|speichere?|schreibe?){_SAME_SENTENCE}dein\w* "  # i18n-allow
    r"(?:gedächtnis|erinnerung\w*|notiz\w*)",  # i18n-allow
    rf"(?:kannst|könntest|würdest|magst|sollst) du{_SAME_SENTENCE}"  # i18n-allow
    r"(?:merken|notieren|aufschreiben|einprägen|speichern)",  # i18n-allow
    r"recuerda|recuérdalo|acuérdate|memoriza",  # i18n-allow
    r"anota|anótalo|apunta|apúnta(?:lo|te)|toma nota",  # i18n-allow
    r"ten (?:en cuenta|presente)|guárda(?:lo|te)|guarda (?:que|esto|eso)",  # i18n-allow
    rf"(?:guarda|añade|agrega|pon|actualiza){_SAME_SENTENCE}tus? "  # i18n-allow
    r"(?:memoria|recuerdos|notas)",  # i18n-allow
    r"(?:puedes|podrías|quiero que) "  # i18n-allow
    r"(?:recordar|recuerdes|anotar|anotes|apuntar|guardar|memorizar)",  # i18n-allow
    r"lembra(?:-te)?(?!-)|lembre(?:-se)?(?!-)|memorize|anote",  # i18n-allow
    r"tome nota|regista|registre|tem em conta|tenha em mente|guarda (?:isso|isto)",  # i18n-allow
    rf"(?:guarda|guarde|adiciona|adicione|atualiza|atualize){_SAME_SENTENCE}"  # i18n-allow
    r"(?:tua|sua) memória",  # i18n-allow
    r"(?:podes|pode|poderias|quero que) "  # i18n-allow
    r"(?:lembrar|lembres|lembre|anotar|guardar|memorizar)",  # i18n-allow
)
#: "Vergiss das nicht": here the "not" makes it a request (i18n-allow).
_DO_NOT_FORGET = (
    r"vergiss (?:bitte )?(?:(?:das|es) )?(?:bitte )?(?:nicht|nie)\b"  # i18n-allow
    r"|no (?:lo |te )?(?:olvides|olvide)\b|não (?:te |se )?(?:esqueças|esqueça)\b"  # i18n-allow
)
_NOT_TOLD = "".join(rf"(?<!\b{word} )" for word in _TELLING.split()) + "(?<!n't )"
#: What only a request says, also in the middle of a transcript without commas.
_ANYWHERE = (
    rf"{_NOT_TOLD}\b"
    r"(?:remember that (?:I|I'm|my|we|our)|merke? dir(?: bitte| mal)*,? dass)\b"  # i18n-allow
    r"|(?<!nicht )(?<!nicht, )\bdass du (?:es |das )?dir (?:\w+ ){0,3}"  # i18n-allow
    r"(?:merkst|notierst|aufschreibst|einprägst)"  # i18n-allow
)
#: A transcript may have no commas: "I have asthma remember that".
_AT_THE_END = (
    r"(?<!do you )(?<!did you )(?<!\bI )(?<!\bwe )(?<!n't )(?<!not )"
    r"\b(?:remember|save|note) (?:that|this|it)(?: down)?(?: please)?[.!\s]*$"
    r"|\bmerke? dir (?:das|es)(?: bitte)?[.!\s]*$"  # i18n-allow
)
#: A string: it takes 15 ms to compile, which the start of the app does not wait for.
_KEEP = (
    rf"{_OPENING}(?:(?:{'|'.join(_REQUESTS)}){_NO_REQUEST}|{_DO_NOT_FORGET})|{_AT_THE_END}"
    rf"|(?:{_ANYWHERE}){_NO_REQUEST}"
    r"|(?<!不要)(?<!别)(?:记住|记下|记一下|请记得|帮我记|存入记忆|加入记忆)"  # i18n-allow
    r"|别忘|不要忘"  # i18n-allow
)


def asks_to_keep(said: str) -> bool:
    """Is there a request to remember something in ``said`` ("note that down", "merk dir ...")?"""
    from dodaios.society.memory_intent import requested_memory

    plain = (said or "").replace("\u2019", "'")
    content = requested_memory(plain)
    declined = rf"{_ASKED_BACK}|(?:{_THAT}\s+)+{_NOT}"
    if content is not None and not re.match(declined, content, re.IGNORECASE):
        return True
    return bool(re.search(_KEEP, plain, re.IGNORECASE))


#: Beside "remember that" they name nothing: "Yes, remember that one for later".
_FILLERS = frozenset(
    "yes okay good great exactly one thing later next time "
    "ja genau gut später nächstes sí vale luego sim depois".split()  # i18n-allow
)


def points_back(said: str) -> bool:
    """Does ``said`` name nothing itself, so that "save that" means what came before it?"""
    from dodaios.society.memory_intent import requested_memory

    named = content_words(requested_memory(said) or "") - _FILLERS
    return not named and len(content_words(said) - _FILLERS) <= 2


def words_behind(ctx: Any) -> str:
    """What the user said in the turn of a tool call. A call whose approvals are answered in the
    app names it apart from the utterance (``realtime.tools``)."""
    config = getattr(ctx, "config", None) or {}
    return str(getattr(ctx, "user_utterance", "") or config.get("user_words") or "")


def request_behind(said: str, config: Any) -> tuple[bool, str]:
    """``(the user asked to keep something, the origin to store)`` for a call of the remember tool.

    ``said`` is the user's message in this turn, unless somebody else wrote it (a group, a
    friend). ``config`` is the call's own, where a routine is named.
    """
    from dodaios.safety.bypass import started_outside
    from dodaios.safety.reversibility import unattended_origin

    if started_outside() or unattended_origin(config):
        return False, "inferred"
    if not said.strip():
        # A voice call names what the user said. Elsewhere nobody can say that they did not ask.
        return (config or {}).get("tool_origin") != "realtime", "user"
    return asks_to_keep(said), "user"


def corrects(memory_id: str | None) -> bool:
    """Is there a current memory ``memory_id`` to correct? The new version may use quite other
    words ("vegan", "eats fish again"), so only the caller knows whether it is one."""
    vault = _active
    memory = vault.get(memory_id) if vault is not None and memory_id else None
    return vault is not None and memory is not None and memory.is_current(vault.now())


def in_mind_about(content: str, said: str) -> list[Memory]:
    """Up to three unmarked memories with a word that ``content`` has from the user's ``said``."""
    words = content_words(content) & content_words(said)
    hits = [] if _active is None else _active.search(" ".join(words))
    return [h.memory for h in hits if h.memory.sensitivity == "normal"][:3]


def remember_explicitly(
    content: str,
    *,
    evidence: str = "",
    source: str = "remember tool",
    kind: str | None = None,
    anchor: dict[str, Any] | None = None,
    replaces_id: str | None = None,
    asked: bool = True,
    origin: str = "user",
    private: bool = False,
) -> WriteResult:
    """Save an explicit "remember that ..." in the user's own words.

    ``anchor`` says where it was said (``session_id``, ``turn_id``,
    ``message_seq``); without one, the chat turn running right now is used,
    so the memory links back to the message. When ``replaces_id`` names a
    current memory, it is superseded in place so history stays intact and
    conflicting preferences do not accumulate. ``asked`` is False when the
    assistant saves something the user only mentioned: a forgotten sentence
    then stays forgotten, as it does when they asked for something else.
    ``private`` marks it as sensitive. Raises ``LookupError`` while no vault runs.
    """
    vault = _active
    if vault is None:
        raise LookupError("the memory vault is not running")
    where = dict(anchor) if anchor else _running_turn_anchor()
    where.pop("user", None)
    src = {**where, "via": source, "evidence": evidence[:500]}
    resolved_kind = kind or guess_kind(content)
    sensitivity = "sensitive" if private else "normal"
    # A request about something else brings no forgotten sentence back.
    asked = asked and (points_back(evidence) or says(evidence, content, surely=True))
    target_id = (replaces_id or "").strip()
    result: WriteResult | None = None
    if target_id:
        existing = vault.get(target_id)
        if existing is not None and existing.is_current(vault.now()):
            result = vault.supersede(
                target_id,
                content,
                kind=kind or None,
                origin=origin,
                source=src,
                sensitivity=sensitivity,
                asked=asked,
            )
    if result is None:
        result = vault.remember(
            content,
            resolved_kind,
            origin=origin,
            source=src,
            sensitivity=sensitivity,
            asked=asked,
        )
    if result.action in ("added", "superseded") or result.pinned_changed or result.now_sensitive:
        changed()
    return result


def _running_turn_anchor() -> dict[str, Any]:
    """The chat turn this call runs in, as an anchor; ``{}`` outside a chat turn."""
    from dodaios.core.chat_turn import current_chat_turn

    turn = current_chat_turn.get()
    if turn is None or not turn.direct_user:
        return {}
    found: dict[str, Any] = {"channel": "chat"}
    if turn.session_id:
        found["session_id"] = turn.session_id
    if turn.turn_id:
        found["turn_id"] = turn.turn_id
    return found


_NAME_PATTERNS = (
    re.compile(r"\buser'?s name is ([A-Z][\w'-]{1,40})"),
    re.compile(r"^(?:my )?name(?: is|:)\s*([A-Z][\w'-]{1,40})", re.I),
)


def learned_user_name() -> str | None:
    """The user's first name as a current profile memory states it, else ``None``."""
    vault = _active
    if vault is None:
        return None
    try:
        memories = vault.list(kind="profile")
    except Exception:  # broad-except: no learned name is the honest answer
        log.debug("memory vault: profile unreadable for the name", exc_info=True)
        return None
    for memory in memories:
        for pattern in _NAME_PATTERNS:
            match = pattern.search(memory.text)
            if match:
                return match.group(1)
    return None


# -- dates, pause ------------------------------------------------------------


def dated_notes(*, days: int = 30) -> list[tuple[Any, str]]:
    """``(date, text)`` for current memories falling due soon, for "coming up" grounding."""
    from datetime import date as _date

    vault = _active
    if vault is None:
        return []
    try:
        memories = vault.upcoming(days=days)
    except Exception:  # broad-except: dates are grounding, never a turn breaker
        log.debug("memory vault: upcoming read failed", exc_info=True)
        return []
    notes = []
    for memory in memories:
        try:
            notes.append((_date.fromisoformat((memory.due_at or "")[:10]), memory.text))
        except ValueError:  # an unreadable date is left out of the list
            continue
    return notes


def upcoming(*, days: int = 14) -> list[Any]:
    """Current memories due within ``days`` (overdue first); ``[]`` without a vault."""
    vault = _active
    return [] if vault is None else vault.upcoming(days=days)


def expiring(*, within_hours: float = 48.0) -> list[Memory]:
    """Current temporary/ephemeral memories expiring within ``within_hours``."""
    vault = _active
    return [] if vault is None else vault.list_expiring(within_hours=within_hours)


def learning_paused() -> bool:
    """True while the user has paused background learning."""
    vault = _active
    if vault is None:
        return False
    try:
        return vault.learning_paused_until() is not None
    except Exception:  # broad-except: an unreadable flag must not stop learning silently
        log.warning("memory vault: pause flag unreadable", exc_info=True)
        return False


#: Kinds the user's agents may read: how the user wants things done, nothing private.
AGENT_KINDS = ("preference", "procedural")
AGENT_BLOCK_MAX_CHARS = 1200


def agent_block(*, max_chars: int = AGENT_BLOCK_MAX_CHARS) -> str:
    """The user's preferences and standing instructions for their agents (read-only).

    Agents never see profile facts, people, places or anything sensitive, and
    they cannot write or forget memories (ADR-0044).
    """
    vault = _active
    if vault is None:
        return ""
    try:
        memories = [
            m
            for kind in AGENT_KINDS
            for m in vault.list(kind=kind)
            # A memory the user marked private never reaches their agents.
            if m.sensitivity == "normal" and m.scope in ("global", "work")
        ]
    except Exception:  # broad-except: the agents work on without the user's preferences
        log.debug("memory vault: agent block unavailable", exc_info=True)
        return ""
    memories.sort(
        key=lambda m: (m.pinned, m.kind == "procedural", m.recorded_at),
        reverse=True,
    )
    header = (
        "## How the user wants things done\n"
        "From the user's own memory, read-only; follow it unless the task says otherwise."
    )
    lines: list[str] = []
    used = len(header)
    for memory in memories:
        line = f"- {memory.text}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return header + "\n" + "\n".join(lines) if lines else ""


def record_checkpoint(session: str, through_seq: int, summary: str) -> bool:
    """Queue a compacted part of the lead conversation for episode memories.

    Cheap and synchronous (one meta write); the background upkeep distills the
    queue. False when no vault runs, learning is paused, or it was queued already.
    """
    vault = _active
    if vault is None or learning_paused():
        return False
    from dodaios.memory.vault.episodes import enqueue

    try:
        return enqueue(vault, session, through_seq, summary)
    except Exception:  # broad-except: compaction must never fail over memory
        log.warning("memory vault: could not queue a conversation checkpoint", exc_info=True)
        return False
