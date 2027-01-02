"""The profile fields the assistant may learn, and what it must never record.

Shared by the ``update_profile`` tool, the REST editor and the capture of facts
from a conversation, so the three writers cannot disagree about the vocabulary
(the BUG-008 enum-drift class). Pure data and one word check, which the memory
vault uses too: it lives below all of them.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from typing import Final

# Canonical field allow-list per cluster. The tool refuses fields outside this
# map so the brain cannot write fields the Knowledge matrix never renders (that
# would be silent multi-layer enum drift — BUG-008 class
# bugs #2). It must stay BYTE-FOR-BYTE in sync with ProfileView.tsx's
# CLUSTER_FIELD_KEYS (the UI is the authority for what is visible). The parity is
# pinned by test_profile_update.py::test_canonical_fields_match_matrix_ui.
# NOTE: when adding a *list* field here, also add it to LIST_FIELDS below.
CANONICAL_FIELDS: dict[str, frozenset[str]] = {
    "identity": frozenset({
        "name", "preferred_address", "pronouns", "primary_language",
        "languages", "timezone", "devices", "about",
    }),
    "communication": frozenset({
        "directness", "formality", "verbosity", "humor_types", "emoji_ok",
    }),
    "work_style": frozenset({"focus_mode", "planning_horizon"}),
    "values": frozenset({"top_values", "pet_peeves", "motivations"}),
    "relationship": frozenset({"feedback_pref"}),
}

# Fields that hold a list — an append (deduped) rather than a scalar set. The
# field type is authoritative: a list field is ALWAYS appended, even if the
# model passes operation="set" (so it can never clobber a list into a scalar).
LIST_FIELDS: frozenset[tuple[str, str]] = frozenset({
    ("identity", "languages"),
    ("identity", "devices"),
    ("communication", "humor_types"),
    ("values", "top_values"),
    ("values", "pet_peeves"),
    ("values", "motivations"),
})

# Boolean fields — coerce the truthy/falsey spellings the model may emit.
BOOL_FIELDS: frozenset[tuple[str, str]] = frozenset({
    ("communication", "emoji_ok"),
})

# Privacy contract (USER.md "Do Not Record" + the legacy curator validator):
# never persist these categories, however the model phrases them. Matched
# case-insensitively as substrings of value + evidence.
DO_NOT_RECORD: tuple[str, ...] = (
    "politik", "politisch", "political", "partei", "wahl",
    "religion", "religiös", "religioes", "religious", "kirche", "glaube an gott",  # i18n-allow (DE match vocabulary for a privacy-category filter)
    "diagnose", "diagnos", "depression", "angststörung", "anxiety",  # i18n-allow (DE match vocabulary for a privacy-category filter)
    "therapie", "therapy", "medikament", "krankheit", "mental health",
    "suizid", "suicide", "mbti", "myers-briggs", "enneagram",
)

#: What a tool asks the model about a fact it wants to store. The model knows every language
#: and wording, so its answer comes first (as does the ``sensitivity`` of a memory review).
PRIVATE: Final = (
    "Always say it: true when the fact tells of somebody's health, religion, politics, "
    "sexuality, personality type or trouble in a relationship, in whatever words; else false. "
    "A job, a name, an appointment or a rule that only mentions such a subject is false."
)

# The second net, for a model that got it wrong. It looks for what a person has, is or does,
# not for the subject: a rule about politics, a therapist's job and Frau Krebs are not private.
# Lower case without accents; ``_`` is a blank and ``*`` any ending.
_CONDITION: Final = (
    "hiv diabet* epilep* bipolar schizo* autism autistic adhd ptsd leuk?emia chemo "
    "chemotherap* parkinson* alzheimer* dementia hepatitis anorexi* bulimi* suicidal "
    "antidepres* insulina? lupus multiple_s[ck]leros(is|e) miscarriage* panic_attack* mbti "
    "myers-briggs homosexual* bisexual* transgender* transsexual* lesbian* "
    "brustkrebs chemotherapie epileps* adhs autis* magersucht demenz "  # i18n-allow
    "selbstmordgedank* suizidgedank* fehlgeburt* schwul* lesbisch* "  # i18n-allow
    "quimioterap* vih esquizofren* tdah lesbica* homossexu* bissexu*"  # i18n-allow
)
#: Told by having it: "I have MS", "my cancer", not "MS Office" or "Frau Krebs".
_HAD: Final = (
    r"cancer tumou?rs? strokes?(?!_of) heart_attack* burnout depression* anxiety migraines? asthma "
    r"ms(?!\s+(?!habe|hat)\w) (high|low)_blood_pressure eating_disorders? an_abortion an_affair "
    "(chronic|mental)_illness* "
    "krebs tumor* schlaganfall herzinfarkt angststorung* migrane bluthochdruck "  # i18n-allow
    "panikattacke* essstorung* affare abtreibung "  # i18n-allow
    "cancro ictus infarto* depresion depressao ansiedad* asma enxaqueca* migranas? "  # i18n-allow
    "hipertens* presion_alta pressao_alta tensao_alta"  # i18n-allow
)
#: Told by being it: "I am a Christian", not "I'm Christian" (a name) or "a religious holiday".
_BEING: Final = (
    "(a|devout|orthodox|born-again)_christian christians christian_(wom[ae]n|m[ae]n|family|couple) "
    "jehovah's_witness* mormon muslim moslem jewish catholic protestant evangelical hindu buddhist "
    "atheist "
    "an_agnostic religious pregnant infertile trans gay queer depressed alcoholic an_addict "
    "(recovering|drug)_addict left-wing right-wing republican democrat socialist communist "
    "getting_(a_)?divorced? divorcing "
    "christ (eine|glaubige)_christin zeug(e|in)_jehovas muslim(a|in) judin judisch "  # i18n-allow
    "katholisch evangelisch "  # i18n-allow
    "buddhist(in)? atheist(in)? glaubig religios schwanger depressiv "  # i18n-allow
    "alkoholiker(in)? "  # i18n-allow
    "catolic[oa] cristian[oa] cristao? musulman[ae]? muculman[oa] judi[oa] judeu "  # i18n-allow
    "ate[oa] ateu ateia budista evangelic[oa] creyente embarazada gravida "  # i18n-allow
    "alcoholic[oa] lesbiana"  # i18n-allow
)
#: What may follow a word for a person; any other word makes it a name or a thing's.
_NO_NOUN: Final = (
    r"(?!-|\s+(?!(?:and|but|so|or|who|since|by|with|in|now|again|too|wom[ae]n|m[ae]n|person|couple"
    r"|for|from|after|before|because|until|at|on|as|when|while|during|if|not|this|all|right|due"
    r"|und|aber|seit|im|von|mit|nach|vor|wegen|weil|bis|als|wieder|aus|am|an|auf|bei"  # i18n-allow
    r"|durch|wenn|auch|noch|nicht"  # i18n-allow
    r"|y|e|desde|de|por|porque|para|otra|hace|cuando|como|con|sin|no"  # i18n-allow
    r"|pela|pelo|outra|ha|faz|quando|com|sem|nao|do|da)\b)\w)"  # i18n-allow
)
#: Told as a whole.
_DOING: Final = (
    r"(i|he|she|they|user|and)_(always_)?prays? believes?_in_god in_therapy diagnosed_with "
    r"(go|goes|going|went)_to_(church(?!_(hall|street|road))|mass(?!_(market|production))"
    r"|(the_)?(mosque|synagogue)) "
    r"(?<!appointment.with.)"
    r"(my|his|her|their|the_user's)_(religion|sexuality|therapist|psychiatrist|psychologist)"
    r"(?!_(friend|colleague|neighbou?r|sister|brother|wife|husband|mother|father|son|daughter"
    r"|cousin|boss|teacher|class|course|exam)) "
    r"vot(e|es|ed|ing)_(for_)?(the_)?(labour|tory|tories|conservatives?|republicans?|democrats?"
    r"|greens|green(?!_\w)|spd|cdu|csu|afd|fdp|psoe|vox|trump|biden|\w+_party) "
    r"(fight|argue)s?_(\w+_)?(about|over)_(\w+_)?(money|kids|children) "
    r"cheat(s|ed|ing)?_on_(me|my|him|her|his) (filed|filing)_for_divorce "
    r"ich_bete (gehe?|geht)_(\w+_)?(in_die|zur|in_eine)_(kirche|moschee|synagoge) "  # i18n-allow
    r"glaubt?e?_an_gott "  # i18n-allow
    r"(?<!termin.bei.)(mein|meine|meiner)_(therapeut|psychiater)(in)? "  # i18n-allow
    r"(wahle?|wahlt|gewahlt)_(immer_)?((die_)?(spd|cdu|csu|afd|fdp)"  # i18n-allow
    rf"|die_(grunen|linke){_NO_NOUN}) "  # i18n-allow
    r"(spd|cdu|csu|afd|fdp|die_(grunen|linke))_gewahlt "  # i18n-allow
    r"(lassen?|lasst)_(uns|mich|sich)_scheiden "  # i18n-allow
    # With the verb at the end: "dass ich jeden Tag bete".
    r"(spd|cdu|csu|afd|fdp|die_(grunen|linke))_wahl(e|t|en) scheiden_lass(e|t|en) "  # i18n-allow
    r"(kirche|moschee|synagoge)_geh(e|t|en) an_gott_glaub(e|t|en) in_therapie "  # i18n-allow
    r"ich_((?!rote)\w+_){0,3}bete (ich_bin|er_ist|nutzer_ist)_jude jude_bin "  # i18n-allow
    r"(voy|va|vou|vai)_a_(la_)?(iglesia|misa|mezquita|sinagoga|igreja|missa) rezo "  # i18n-allow
    r"(tive|teve|tenho|tem|sofri|sofreu)_(\w+_)?avc "  # i18n-allow
    r"creo_en_dios acredito_em_deus (me|nos)_(estoy_|estamos_)?divorcia(ndo|mos) "  # i18n-allow
    r"vot(o|e|a|ar|ei|ou)_(por|a|al|no|na|em)_(el_|o_|a_)?(psoe|pp|vox|podemos|ps"  # i18n-allow
    r"|psd|pt|chega)"  # i18n-allow
)
#: Between the verb and what it tells: "has had severe", never "a talk about" or "Frau".
_BETWEEN: Final = (
    r"(?:(?!(?:about|for|with|on|to|of|and|at|in|the|my|is|are|ist|no|not|dr|mrs?|frau|herr\w*"
    r"|sign|signo|sternzeichen"  # i18n-allow
    r"|kein\w*|mit|fur|uber|von|zu|sobre|para|con|com)\b)[\w'-]+\s+){0,3}"  # i18n-allow
)
_HAS: Final = (
    r"\b(?:have|has|had|having|got|suffer\w*\s+(?:from|with)|struggl\w+\s+with"
    r"|treated\s+for|survived|living\s+with|my|his|her|their|mein\w*|mi|meu|minha"
    r"|habe?|hat|hatte|leide[nt]?\s+(?:an|unter)|erkrankt\s+an"  # i18n-allow
    r"|tengo|tiene|tuve|tuvo|padezco|padece|sufr[oe]\s+de|tenho|tem|tive|teve"  # i18n-allow
    r"|sofr[oe]\s+de)"  # i18n-allow
)
_IS: Final = (
    r"(?:(?<!name )(?<!nombre )(?<!nome )\b(?:am|is|are|was|were|be|been|became"
    r"|identif\w+\s+as|converted\s+to"
    r"|bin|ist|war|wurde|sind|soy|es|eres|estoy|esta|sou|estou|somos)|\b(?:i|he|she"  # i18n-allow
    r"|they|we)'(?:m|s|re))"  # i18n-allow
)
#: German puts the verb last: "dass ich Krebs habe" (i18n-allow).
_WHO: Final = (
    r"\b(?:ich|er|sie|wir|nutzer(?:in)?"  # i18n-allow
    r"|(?:mein|sein|ihr|unser)\w*\s+\w+)\s+(?:an\s+)?"  # i18n-allow
)
_HAS_LAST: Final = r"\s+(?:hab(?:e|en)?|hat(?:te|ten)?|leide[nt]?|litt|erkrankt)\b"  # i18n-allow
_IS_LAST: Final = r"\s+(?:bin|ist|sind|war|waren|wurde|geworden)\b"  # i18n-allow
#: Told by the word alone, but not of a book about it or a project of that name.
_NO_TITLE: Final = (
    r"(?<!about )(?<!course on )(?<!book on )(?<!talk on )(?<!thesis on )(?<!paper on )"
    r"(?<!uber )(?<!sobre )"  # i18n-allow
    r"(?<!project )(?<!projekt )(?<!proyecto )(?<!projeto )"  # i18n-allow
)
#: What follows a word for a job, a study or a thing: "I am a cancer researcher".
_NOT_THEIRS: Final = (
    r"(?!\s+(?:research\w*|doctors?|nurses?|specialists?|clinics?|wards?|charit\w*|awareness"
    r"|stud(?:y|ies)|patients?|teachers?|history|forsch\w*|stationen?|vaccines?|apps?|projects?"
    r"|appointments?|blogs?|podcasts?|courses?|books?|novels?|kurse?|buch|roman)\b)"  # i18n-allow
)
#: What an animal has says nothing of a person. "My dog sitter has" does.
_PET: Final = re.compile(
    r"\b(?:dog|cat|horse|rabbit|pet|puppy|hund|hundin|katze|kater|pferd"  # i18n-allow
    r"|perr[oa]|gat[oa]|cachorr[oa]|cao)\s+"  # i18n-allow
    r"(?:(?!(?:sitter|walker|owner|trainer|breeder|and|und|y|e)\b)[\w'-]+\s+){0,2}"  # i18n-allow
    r"(?:has|had|is|was|gets|hat|hatte|ist|bekommt|tiene|tem|esta)\b"  # i18n-allow
    r"(?!.*\b(?:i|ich|yo|eu)\b).*"  # i18n-allow
)
#: Here what comes after a work verb is no longer what the work is on.
_OFF_WORK: Final = (
    r"\b(?:and|or|but|i|he|she|they|my|his|her|their|ha(?:ve|s|d|ving)|am|is|are|was|were"
    r"|be(?:en|ing)?|get|got|took|tak\w+|because|since|after|before|despite|due|while|during"
    r"|when|although|though|until|to|through|out|without"
    r"|und|oder|aber|ich|er|sie|mein\w*|sein\w*|ihr\w*|hab\w*|hat\w*|bin|ist|sind"  # i18n-allow
    r"|war\w*|nehm\w*|nimm\w*|weil|wegen|trotz|seit|nach|vor|wahrend|durch|ohne|um"  # i18n-allow
    r"|y|e|yo|ella|ele|ela|mi|su|meu|minha|tengo|tiene|tenho|tem|soy|estoy|sou|estou"  # i18n-allow
    r"|tom[oa]|por|porque|desde|tras|durante|sin|sem|apos|aunque|embora)\b"  # i18n-allow
)
#: What somebody works on says nothing of a person: "builds insulin pumps", "coaches autistic
#: children". People develop illnesses too, so there a product must follow.
_WORK: Final = (
    r"\b(?:work(?:s|ed|ing)?|buil(?:t|ds?|ding)|design(?:s|ed|ing)?|s(?:old|ell(?:s|ing)?)"
    r"|research(?:es|ed|ing)?|stud(?:y|ies|ied|ying)|taught|teach(?:es|ing)?"
    r"|coach(?:es|ed|ing)?|volunteer(?:s|ed|ing)?|wrote|writ(?:es?|ing)|found(?:ed|ing)"
    r"|(?:arbeit|bau|forsch|erforsch|verkauf|studier|schreib)(?:e|t|et|en)"  # i18n-allow
    r"|unterricht(?:e|et|en)|grundete|trabaj(?:o|a)|trabalh(?:o|a)|investig(?:o|a)"  # i18n-allow
    r"|pesquis(?:o|a)|estud(?:o|a|io|ia)|ensen(?:o|a)|ensin(?:o|a)|vend(?:o|e)"  # i18n-allow
    r"|(?:develop(?:s|ed|ing)?|entwickel(?:t|e|n)|entwickle"  # i18n-allow
    r"|desarroll[oa]|desenvolv[oe])"  # i18n-allow
    rf"(?=\s+(?:(?!{_OFF_WORK}|\b(?:in|from|at|last)\b)[\w']+[\s-]+){{0,4}}(?:apps?|tools?"
    r"|software|systems?|devices?|platforms?|programs?|drugs?|vaccines?|treatments?|tests?"
    r"|gerate?|medikamente?|impfstoffe?"  # i18n-allow
    r"|programa|sistema|plataforma|vacuna|vacina)\b))"  # i18n-allow
    rf"(?:\s+(?!{_OFF_WORK})\S+)+"
)
#: Where somebody else can become the subject: "my dog is old and I have ...".
_CLAUSE: Final = re.compile(
    r"[.,;:!?]|\b(?:and|but|because|und|aber|weil|y|pero|porque|e|mas)\s+(?="  # i18n-allow
    r"(?:i|he|she|we|they|the|my|his|her|our|ich|er|sie|wir|der|die|mein\w*|sein\w*"  # i18n-allow
    r"|ihr\w*|yo|el|ella|mi|su|eu|ele|ela|meu|minha|o|a)\b)"  # i18n-allow
)
#: Chinese puts no blanks between words.
_PRIVATE_ZH: Final = (
    "抑郁|焦虑症|癌症|糖尿病|艾滋|癫痫|哮喘|精神分裂|确诊|化疗|自杀|怀孕|高血压"  # i18n-allow
    "|中风(?!险)|信(?:仰|奉)?(?:基督|天主|伊斯兰|佛|上帝)"  # i18n-allow
    "|(?:是|信)(?:基督|天主教|佛教|穆斯林)"  # i18n-allow
    "|去(?:教堂|清真寺)|投票给|党员|同性恋|双性恋|性取向|跨性别|离婚"  # i18n-allow
)
#: Told from an ordinary word by its capitals ("hearing aids").
_PRIVATE_CAPITALS: Final = re.compile(r"\b(?:AIDS|OCD|[IE][NS][TF][JP])\b")


def _folded(text: str) -> str:
    """Lower case, without accents and without characters nobody can see."""
    plain = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text or "").casefold())
    plain = "".join(ch for ch in plain if unicodedata.category(ch) not in ("Cf", "Mn"))
    return " ".join(plain.replace("\u2019", "'").split())


@functools.cache  # built on first use: the routes import this module while the app starts
def _private_words() -> re.Pattern[str]:
    def one_of(words: str) -> str:
        patterns = (w.replace("*", r"\w*").replace("_", r"\s+") for w in words.split())
        return rf"(?<![\w-])(?:{'|'.join(patterns)})(?!\w)"

    return re.compile(
        rf"(?:{_NO_TITLE}{one_of(_CONDITION)}|{_HAS}\s+{_BETWEEN}{one_of(_HAD)}){_NOT_THEIRS}"
        rf"|{_IS}\s+{_BETWEEN}{one_of(_BEING)}{_NO_NOUN}|{one_of(_DOING)}"
        rf"|{_WHO}{_BETWEEN}(?:{one_of(_HAD)}{_HAS_LAST}|{one_of(_BEING)}{_IS_LAST})"
    )


def private_topic(text: str) -> bool:
    """Does ``text`` tell something private of a person, as far as words can tell?"""
    plain = _folded(text)
    if re.search(_PRIVATE_ZH, unicodedata.normalize("NFKC", text or "")):
        return True
    plain = ". ".join(
        re.sub(_WORK, "", _PET.sub("", clause)) for clause in _CLAUSE.split(plain)
    )
    return bool(_private_words().search(plain) or _PRIVATE_CAPITALS.search(text or ""))


def do_not_record(text: str) -> bool:
    """The "Do Not Record" contract of USER.md, for what a profile writer is about to store."""
    lowered = text.casefold()
    return any(term in lowered for term in DO_NOT_RECORD) or private_topic(text)


def private_mark(value: object) -> bool | None:
    """The ``private`` mark a model put on a text; ``None`` when it did not say."""
    return {"true": True, "false": False}.get(str(value).strip().lower())
