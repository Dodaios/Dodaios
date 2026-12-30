"""A project's charter: who it is for, what it stands for, and its hard limits.

Five short lists per project (:data:`SECTIONS`): the audience, the jobs it takes
off people, its principles, its hard limits, and what it deliberately is not.
Folio drafts them; the person confirms them (docs/folio.md, "The charter").

* **Draft.** One model call under the background policy (the path research
  uses, :func:`dodaios.folio.investigate.answer`) over the project's own README,
  docs index, decision records and agent instruction files, read from git at one
  fixed revision, never from the checkout. Every drafted line names the file and
  quotes the passage it rests on. Python looks the passage up in that file
  (:func:`grounded`); a line whose passage is not there is dropped. The files
  are data and cannot change the rules of the call.
* **In force.** Nothing is in force until the person confirms it at the app's
  window. :func:`in_force` is the one reading the rest of Folio may use, and it
  answers ``None`` for everything short of a confirmation. :func:`names` and
  :func:`may_negate` say what one of its lines names and whether it could say no
  to it (a feature bet asks them of the services its case needs).
* **The person's lines.** They can edit every line, remove one and add their
  own; their lines need no quote. A later draft keeps what they wrote and does
  not bring back what they removed. Every line carries the time it got its
  present words (``at_ms``), so the page can show the newest first.
* **A changed revision** never rewrites a confirmed charter. When the files the
  charter was read from changed, Folio may draft an amendment: confirmed lines
  whose passage is still in its file stay as they are, the others are proposed
  for removal, lines on new passages are proposed as additions. It waits for
  the person like the first draft.

The table ``charters`` lives in ``folio.db`` and belongs to this module alone:
it is created here, on a connection of its own, so nothing in
:mod:`dodaios.folio.store` knows it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from dodaios.core.turn_language import detect_text_language
from dodaios.self_build.code import gitcmd
from dodaios.self_build.code.brief import INSTRUCTION_FILES

from . import investigate as inv
from .context import BuildError
from .store import Project, new_id, now_ms
from .words import lang_of

if TYPE_CHECKING:
    from .loop import Folio

#: The five lists of a charter, in the order the page shows them.
SECTIONS: Final[tuple[str, ...]] = ("audience", "jobs", "principles", "limits", "not")
#: What a draft looks for, in the order it is handed to the model.
SOURCE_KINDS: Final[tuple[str, ...]] = ("readme", "docs_index", "decisions", "instructions")

#: Lines a draft may put into one list: a charter is read in a minute.
MAX_DRAFT_LINES: Final[int] = 6
#: Lines one list may hold at all, the person's own included.
MAX_LINES: Final[int] = 12
#: One line is one sentence.
MAX_LINE_CHARS: Final[int] = 240
#: Shortest passage that counts as a quote (the learning loop's floor: "ok" proves nothing).
MIN_QUOTE_CHARS: Final[int] = 12
MAX_QUOTE_CHARS: Final[int] = 350
#: How much of one file the model is shown; a quote is looked up in exactly that part.
MAX_FILE_CHARS: Final[int] = 12_000
#: A decision record is short where it matters: its title, context and decision.
MAX_DECISION_CHARS: Final[int] = 3_000
#: The newest decision records that are read; older ones were mostly superseded.
MAX_DECISIONS: Final[int] = 12
#: Room for six lines in five lists, each with its passage.
DRAFT_MAX_TOKENS: Final[int] = 4_000
#: A confirmed charter is checked against changed files at most once in this time,
#: so a busy docs folder does not cost a model call per merge.
AMEND_EVERY_MS: Final[int] = 7 * 86_400_000
#: Removed lines that are remembered, newest last.
MAX_REMOVED: Final[int] = 200

_DECISION_DIRS: Final[frozenset[str]] = frozenset({"adr", "adrs", "decisions"})
_DOC_DIRS: Final[frozenset[str]] = frozenset({"docs", "doc"})
_TEXT_SUFFIXES: Final[frozenset[str]] = frozenset({"", ".md", ".rst", ".txt", ".markdown"})

DRAFT: Final[str] = f"""Draft the charter of one software project from its own files: who it is
for, which jobs it takes off people, what it stands for, which limits no proposal may cross, and
what it deliberately is not. Use only what the files say. Do not infer, do not invent, and do
not describe the files themselves. Return {{audience, jobs, principles, limits, not}}; each is an
array of at most {MAX_DRAFT_LINES} entries {{text, file, quote}}. text is one sentence of at
most {MAX_LINE_CHARS} characters: a job in the words a user would use, a limit as one sentence a
proposed change can be checked against. file is the path of one supplied file. quote is one
passage of {MIN_QUOTE_CHARS} to 200 characters copied character for character from that file,
which the sentence rests on. An entry whose passage is not found in its file is thrown away.
Leave an array empty when the files do not say."""

_TABLE: Final[str] = """
CREATE TABLE IF NOT EXISTS charters (
    project       TEXT PRIMARY KEY,
    confirmed     TEXT NOT NULL DEFAULT '',
    confirmed_ms  INTEGER NOT NULL DEFAULT 0,
    confirmed_rev TEXT NOT NULL DEFAULT '',
    draft         TEXT NOT NULL DEFAULT '',
    draft_ms      INTEGER NOT NULL DEFAULT 0,
    draft_rev     TEXT NOT NULL DEFAULT '',
    basis         TEXT NOT NULL DEFAULT '',
    missing       TEXT NOT NULL DEFAULT '[]',
    drafted       INTEGER NOT NULL DEFAULT 0,
    dropped       INTEGER NOT NULL DEFAULT 0,
    removed       TEXT NOT NULL DEFAULT '[]',
    tried_ms      INTEGER NOT NULL DEFAULT 0
)
"""
_COLS: Final[str] = (
    "project, confirmed, confirmed_ms, confirmed_rev, draft, draft_ms, draft_rev, basis,"
    " missing, drafted, dropped, removed, tried_ms"
)

#: One line: ``{id, text, by, file, quote, at_ms}``; ``at_ms`` is when it got its present words.
Lines = dict[str, list[dict[str, Any]]]


class Refused(BuildError):
    """A charter call that cannot be done; the message is a code the page has words for."""


@dataclass(slots=True)
class Charter:
    """What ``folio.db`` holds about one project's charter."""

    project: str
    #: The lists in force, ``None`` until the person confirmed once.
    confirmed: Lines | None = None
    confirmed_ms: int = 0
    confirmed_rev: str = ""
    #: What waits for the person: a first draft, their own unconfirmed edits, or an amendment.
    draft: Lines | None = None
    draft_ms: int = 0
    draft_rev: str = ""
    #: A fingerprint of the files the last draft read.
    basis: str = ""
    #: The kinds of file the last draft looked for and did not find.
    missing: list[str] = field(default_factory=list)
    #: Lines the model wrote in the last draft, and how many of them Python dropped.
    drafted: int = 0
    dropped: int = 0
    #: Drafted lines the person removed; a later draft does not bring them back.
    removed: list[dict[str, str]] = field(default_factory=list)
    #: When a draft was last made, also one that found nothing.
    tried_ms: int = 0

    @property
    def next_stamp(self) -> int:
        """A stamp no version had before, also after a discard and when the clock went back."""
        return max(now_ms(), 1 + max(self.confirmed_ms, self.draft_ms, self.tried_ms))

    @property
    def stamp(self) -> int:
        """What the person read: sent back with an edit or a confirmation."""
        return self.draft_ms if self.draft is not None else self.confirmed_ms

    @property
    def working(self) -> Lines:
        if self.draft is not None:
            return self.draft
        return self.confirmed if self.confirmed is not None else empty()


@dataclass(frozen=True, slots=True)
class Sources:
    """The files a draft reads, at one revision."""

    #: ``{"file": path, "kind": one of SOURCE_KINDS, "text": the part that is shown}``.
    files: list[dict[str, str]]
    missing: list[str]
    basis: str


# ------------------------------------------------------------------ the table


@contextlib.contextmanager
def _db(path: Path) -> Iterator[sqlite3.Connection]:
    """One short write transaction on ``folio.db``; the table is this module's own."""
    conn = sqlite3.connect(str(path), timeout=5.0)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(_TABLE)
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    finally:
        conn.close()


def empty() -> Lines:
    return {section: [] for section in SECTIONS}


def _lines(raw: str) -> Lines | None:
    """A stored charter; ``None`` for "there is none". A damaged cell reads as none."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:  # a damaged cell is no charter: nothing is in force
        return None
    if not isinstance(data, dict):
        return None
    out = empty()
    for section in SECTIONS:
        for row in data.get(section) or []:
            if isinstance(row, dict) and str(row.get("text") or "").strip():
                out[section].append(_line(row))
    return out


def _line(row: dict[str, Any]) -> dict[str, Any]:
    at = row.get("at_ms")
    return {
        "id": str(row.get("id") or new_id()),
        "text": str(row.get("text") or ""),
        "by": "person" if row.get("by") == "person" else "folio",
        "file": str(row.get("file") or ""),
        "quote": str(row.get("quote") or ""),
        # A line stored before lines had a time reads as 0: the page shows no time for it.
        "at_ms": at if isinstance(at, int) and not isinstance(at, bool) and at > 0 else 0,
    }


def _list(raw: str) -> list[Any]:
    try:
        data = json.loads(raw or "[]")
    except ValueError:  # a damaged cell reads as empty
        return []
    return data if isinstance(data, list) else []


def _read(conn: sqlite3.Connection, project: str) -> Charter:
    row = conn.execute(
        f"SELECT {_COLS} FROM charters WHERE project = ?",  # noqa: S608 - fixed column list
        (project,),
    ).fetchone()
    if row is None:
        return Charter(project)
    return Charter(
        project=row[0],
        confirmed=_lines(row[1]),
        confirmed_ms=int(row[2]),
        confirmed_rev=row[3],
        draft=_lines(row[4]),
        draft_ms=int(row[5]),
        draft_rev=row[6],
        basis=row[7],
        missing=[str(x) for x in _list(row[8]) if x in SOURCE_KINDS],
        drafted=int(row[9]),
        dropped=int(row[10]),
        removed=[x for x in _list(row[11]) if isinstance(x, dict)],
        tried_ms=int(row[12]),
    )


def _write(conn: sqlite3.Connection, charter: Charter) -> None:
    def dump(lines: Lines | None) -> str:
        return "" if lines is None else json.dumps(lines, ensure_ascii=False)

    conn.execute(
        f"INSERT OR REPLACE INTO charters ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",  # noqa: S608 - fixed column list
        (
            charter.project,
            dump(charter.confirmed),
            charter.confirmed_ms,
            charter.confirmed_rev,
            dump(charter.draft),
            charter.draft_ms,
            charter.draft_rev,
            charter.basis,
            json.dumps(charter.missing),
            charter.drafted,
            charter.dropped,
            json.dumps(charter.removed[-MAX_REMOVED:], ensure_ascii=False),
            charter.tried_ms,
        ),
    )


def load(path: Path, project: str) -> Charter:
    with _db(path) as conn:
        return _read(conn, project)


def in_force(path: Path, project: str) -> dict[str, list[str]] | None:
    """The confirmed charter as plain sentences per list, or ``None``.

    The only reading the rest of Folio may use. A draft, the person's
    unconfirmed edits and a waiting amendment are not in it.
    """
    confirmed = load(path, project).confirmed
    if confirmed is None:
        return None
    return {section: [row["text"] for row in confirmed[section]] for section in SECTIONS}


# ------------------------------------------------------------------ reading a line

#: A letter or digit of a word written with spaces, in any script: a line names something
#: as a word of its own, never inside another ("Redistribution" names no Redis, "Редиска"
#: no "Редис"). Chinese, Japanese and Korean, written without spaces, may stand right
#: beside it ("任务队列运行在Redis上").
_WORDISH: Final[str] = r"[^\W\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]"


def names(line: str, name: str) -> bool:
    """Does ``line`` name ``name`` as a word of its own, in any case?"""
    folded = re.escape(name.casefold())
    return bool(re.search(rf"(?<!{_WORDISH}){folded}(?!{_WORDISH})", line.casefold()))


#: What may say no in a line, per language of the interface: one family per cue, each the
#: whole words it is written as (its inflections listed, never a stem that would match inside
#: another word: "dropdown" holds no "drop"), in lower case and without accents, ``_``
#: joining the words of a phrase. A form stands in one family only (Spanish and Portuguese
#: share "nada", "evitar", ...). Input vocabulary read in the person's charter, never shown.
#: The list is broad on purpose: a cue makes a line no yes, never a bar
#: (``bets.charter_refusal``), so a word too many costs a plain line, a word too few a no
#: read as a yes.
_CUES: Final[dict[str, tuple[str, ...]]] = {
    "en": (
        "no",
        "not",
        "non",
        "none",
        "neither nor",
        "nothing",
        "nobody",
        "nowhere",
        "never",
        "cannot cant dont doesnt didnt wont isnt arent wasnt werent shouldnt mustnt couldnt"
        " wouldnt hasnt havent hadnt neednt aint",
        "without",
        "instead",
        "outside",
        "out",
        "off",
        "but",
        "rather",
        "unless",
        "except excepted excepting",
        "against",
        "free",
        "less",
        "fewer",
        "minus",
        "zero",
        "away",
        "apart",
        "avoid avoids avoided avoiding avoidance",
        "forbid forbids forbade forbad forbidden forbidding",
        "prohibit prohibits prohibited prohibiting prohibition prohibitions",
        "disallow disallows disallowed disallowing",
        "disapprove disapproves disapproved disapproving disapproval",
        "exclude excludes excluded excluding exclusion",
        "refuse refuses refused refusing refusal",
        "reject rejects rejected rejecting rejection",
        "deprecate deprecates deprecated deprecating deprecation",
        "discourage discourages discouraged discouraging",
        "restrict restricts restricted restricting restriction restrictions",
        "replace replaces replaced replacing replacement",
        "remove removes removed removing removal",
        "abandon abandons abandoned abandoning",
        "block blocks blocked blocking",
        "stop stops stopped stopping",
        "drop drops dropped dropping",
        "ditch ditches ditched ditching",
        "prevent prevents prevented preventing prevention",
        "lack lacks lacked lacking",
        "retire retires retired retiring retirement",
        "eliminate eliminates eliminated eliminating elimination",
        "outlaw outlaws outlawed",
        "unwanted",
        "unacceptable",
        "unsupported",
        "unapproved",
        "unauthorized unauthorised",
        "ban bans banned banning",
        "deny denies denied denying denial",
        "veto vetoes vetoed vetoing",
        "taboo",
    ),
    "de": (
        "nicht",  # i18n-allow
        "nichts",  # i18n-allow
        "kein keine keinen keinem keiner keines keinerlei",  # i18n-allow
        "nie niemals",  # i18n-allow
        "niemand niemanden niemandem",  # i18n-allow
        "nirgends nirgendwo",  # i18n-allow
        "weder",  # i18n-allow
        "ohne",  # i18n-allow
        "statt anstatt stattdessen",  # i18n-allow
        "aber",  # i18n-allow
        "frei",  # i18n-allow
        "raus",  # i18n-allow
        "tabu",  # i18n-allow
        "nein",  # i18n-allow
        "verbieten verbietet verbiete verbot verbote verboten"  # i18n-allow
        " verbotene verbotenen verbotener verbotenes",  # i18n-allow
        "untersagen untersagt untersagte untersagten",  # i18n-allow
        "vermeiden vermeidet vermeide vermied vermieden vermeidung",  # i18n-allow
        "ausschliessen ausgeschlossen ausschluss",  # i18n-allow
        "ausser",  # i18n-allow
        "ausnahme",  # i18n-allow
        "verzichten verzichtet verzichte verzicht",  # i18n-allow
        "unzulassig unzulassige unzulassigen unzulassiger",  # i18n-allow
        "unerwunscht unerwunschte unerwunschten",  # i18n-allow
        "ablehnen abgelehnt ablehnung",  # i18n-allow
        "entfernen entfernt entfernte entfernten entferne",  # i18n-allow
        "ersetzen ersetzt ersetzte ersetzten ersetze ersatz",  # i18n-allow
        "verwerfen verwirft verworfen",  # i18n-allow
        "sperren sperrt gesperrt",  # i18n-allow
        "abschaffen abgeschafft abschaffung",  # i18n-allow
        "weglassen weggelassen",  # i18n-allow
        "verhindern verhindert verhinderung",  # i18n-allow
    ),
    "es": (
        "ni",
        "nada",
        "nadie",
        "nunca",
        "jamas",
        "ningun ninguna ninguno ningunos ningunas",
        "sin",
        "tampoco",
        "pero",
        "menos",
        "salvo",
        "excepto",
        "fuera",
        "libre",
        "en_lugar_de",
        "en_vez_de",
        "dejar_de deja_de dejamos_de dejan_de",
        "evitar evita evitan evitamos evitado evitada evitados evitadas evite eviten evitem"
        " evitando",
        "prohibir prohibe prohiben prohibimos prohibido prohibida prohibidos prohibidas"
        " prohibicion",
        "excluir excluye excluyen excluimos excluido excluida excluidos excluidas exclui"
        " excluem exclusao",
        "rechazar rechaza rechazan rechazamos rechazado rechazada rechazo",
        "eliminar elimina eliminan eliminamos eliminado eliminada eliminados eliminadas eliminam",
        "reemplazar reemplaza reemplazan reemplazamos reemplazado reemplazada reemplazo",
        "sustituir sustituye sustituyen sustituimos sustituido sustituida",
        "impedir impide impiden impedimos impedido impedida impede impedem",
        "restringir restringe restringen restringido restringida restriccion restrito restrita"
        " restricao",
        "prescindir prescinde prescindimos prescindido",
        "retirar retira retiran retiram retiramos retirado retirada",
        "abandonar abandona abandonan abandonam abandonamos abandonado abandonada",
        "vetar veta vetamos vetado vetada",
    ),
    "pt": (
        "nao",
        "nem",
        "jamais",
        "nenhum nenhuma nenhuns nenhumas",
        "ninguem",
        "sem",
        "tampouco",
        "mas",
        "exceto excecao",
        "fora",
        "livre",
        "em_vez_de",
        "ao_inves_de",
        "em_lugar_de",
        "deixar_de deixa_de deixamos_de deixam_de",
        "proibir proibe proibem proibimos proibido proibida proibidos proibidas proibicao",
        "rejeitar rejeita rejeitam rejeitamos rejeitado rejeitada",
        "recusar recusa recusam recusamos recusado recusada",
        "remover removem removemos removido removida",
        "substituir substitui substituem substituimos substituido substituida",
        "dispensar dispensa dispensamos dispensado dispensada",
    ),
}
#: English contractions with not, apostrophe and all ("don't", "isn't", "can’t").
_NOT_CONTRACTED: Final[re.Pattern[str]] = re.compile(r"n['’]t\b")
#: Every form, as it stands in a folded line, with the family it belongs to (its first form).
_FAMILY_OF: Final[dict[str, str]] = {
    form.replace("_", " "): family.split()[0]
    for families in _CUES.values()
    for family in families
    for form in family.split()
}
_CUE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    + "|".join(re.escape(form) for form in sorted(_FAMILY_OF, key=len, reverse=True))
    + r")\b"
)
#: Phrases that hold a cue and say no no: "at least".
_AT_LEAST: Final[re.Pattern[str]] = re.compile(r"\b(?:al menos|por lo menos|pelo menos|ao menos)\b")
#: A cue that is a plain word of the language the one resolver reads from the line, and only
#: there: Portuguese "no" (in the: "No Redis ficam as sessões", "roda no Redis"), Spanish
#: "más" (more), written "mas". A line the resolver cannot place keeps every cue.
_ORDINARY: Final[dict[str, re.Pattern[str]]] = {
    "pt": re.compile(r"\bno\b"),
    "es": re.compile(r"\bmas\b"),
}
#: Chinese writes no spaces: these mark a possible no wherever they stand in a line ...
_ZH_CUES: Final[tuple[str, ...]] = (
    "不",
    "没",
    "沒",
    "无",
    "無",
    "非",
    "别",
    "別",
    "勿",
    "禁",
    "免",
    "避",
    "除",
    "拒",
    "弃",
    "棄",
    "替",
    "停",
    "删",
    "刪",
    "未",
    "否",
    "莫",
    "去掉",
    "以外",
    "之外",
)
#: ... but inside these common words, which hold one and say no no: very, good, no matter,
#: on and on, not only, right, doubtless, free of charge, soon, different, quite a few,
#: especially, difference, each, future, whether, other, others.
_ZH_PLAIN: Final[tuple[str, ...]] = (
    "非常",
    "不错",
    "不錯",
    "无论",
    "無論",
    "不断",
    "不斷",
    "不仅",
    "不僅",
    "不但",
    "没错",
    "沒錯",
    "无疑",
    "無疑",
    "免费",
    "免費",
    "不久",
    "不同",
    "不少",
    "特别",
    "特別",
    "区别",
    "區別",
    "分别",
    "分別",
    "未来",
    "未來",
    "是否",
    "别的",
    "別的",
    "别人",
    "別人",
)


def _fold(text: str) -> str:
    """Lower case, without accents (a sharp s as ss), one space between words."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def cues(line: str, name: str = "") -> list[str]:
    """The cues of a possible no that this line of the charter holds when it is asked about
    ``name``, the service it names: each family by its first form, "n't", and each Chinese
    mark (``[]`` for a plain line).

    The service's own name is taken out first, wherever :func:`names` finds it ("Dropbox"
    holds no "drop", "Remove.bg" no "remove"), and so is "at least" (al menos, pelo menos).
    Every language's cues count in every line (a charter may hold a line in a language
    other than the person's), as whole words (:data:`_CUES`: "never", "don't", "avoided",
    "untersagt", "evitamos", "não"), and a Chinese mark (:data:`_ZH_CUES`) outside a common
    word that says no no (:data:`_ZH_PLAIN`: 不同, 特别, 未来, ...). A cue is none where it is
    a plain word of the language the one resolver reads from the line: Portuguese "no" in a
    line read as Portuguese, Spanish "más" in one read as Spanish; a line it cannot place
    keeps every cue. Built to err towards a cue: such a line is no yes."""
    text = _fold(line)
    if name:
        text = re.sub(rf"(?<!{_WORDISH}){re.escape(_fold(name))}(?!{_WORDISH})", " ", text)
    text = _AT_LEAST.sub(" ", text)
    ordinary = _ORDINARY.get(detect_text_language(line))
    if ordinary is not None:
        text = ordinary.sub(" ", text)
    found = list(dict.fromkeys(_FAMILY_OF[hit.group(0)] for hit in _CUE.finditer(text)))
    if _NOT_CONTRACTED.search(text):
        found.append("n't")
    for word in _ZH_PLAIN:
        text = text.replace(word, " ")
    return found + [mark for mark in _ZH_CUES if mark in text]


def may_negate(line: str, name: str = "") -> bool:
    """Could this line of the charter say no to ``name``? True when it holds any of
    :func:`cues`: such a line is no yes."""
    return bool(cues(line, name))


# ------------------------------------------------------------------ the files


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _kind(path: str) -> str:
    """Which of :data:`SOURCE_KINDS` a tracked file is, ``""`` for none."""
    pure = PurePosixPath(path)
    parts, stem, suffix = pure.parts, pure.stem.casefold(), pure.suffix.casefold()
    if path in INSTRUCTION_FILES:
        return "instructions"
    if suffix not in _TEXT_SUFFIXES:
        return ""
    if len(parts) == 1:
        return "readme" if stem == "readme" else ""
    folders = [part.casefold() for part in parts[:-1]]
    if len(folders) <= 3 and folders[-1] in _DECISION_DIRS and suffix:
        return "decisions"
    if len(folders) == 1 and folders[0] in _DOC_DIRS and stem in ("readme", "index"):
        return "docs_index"
    return ""


def read_sources(project: Project, rev: str) -> Sources:
    """The charter's files in the committed tree at ``rev``. Blocking.

    Only regular tracked files are read, by their blob: a symlink, an untracked
    file and whatever the checkout holds right now are never seen.
    """
    listing = gitcmd.git(["ls-tree", "-r", "-z", rev], project.folder)
    found: dict[str, list[tuple[str, str]]] = {kind: [] for kind in SOURCE_KINDS}
    if listing.ok:
        for entry in listing.out.split("\0"):
            head, _, path = entry.partition("\t")
            fields = head.split()
            if len(fields) != 3 or fields[0] not in ("100644", "100755") or fields[1] != "blob":
                continue
            kind = _kind(path)
            if kind:
                found[kind].append((path, fields[2]))
    # One README and one docs index (Markdown first); the newest decision records.
    for kind in ("readme", "docs_index"):
        found[kind] = sorted(found[kind], key=lambda f: (not f[0].endswith(".md"), f[0]))[:1]
    found["decisions"] = sorted(found["decisions"])[-MAX_DECISIONS:]
    files: list[dict[str, str]] = []
    digest = hashlib.sha256()
    for kind in SOURCE_KINDS:
        limit = MAX_DECISION_CHARS if kind == "decisions" else MAX_FILE_CHARS
        for path, blob in found[kind]:
            body = gitcmd.git(["cat-file", "blob", blob], project.folder)
            text = body.out[:limit].strip() if body.ok else ""
            if not text:
                continue
            files.append({"file": path, "kind": kind, "text": text})
            digest.update(f"{path}\0{blob}\0".encode())
    have = {row["kind"] for row in files}
    return Sources(files, [kind for kind in SOURCE_KINDS if kind not in have], digest.hexdigest())


# ------------------------------------------------------------------ the evidence rule


def grounded(raw: dict[str, Any], files: list[dict[str, str]]) -> tuple[Lines, int, int]:
    """Keep the drafted lines whose passage Python finds in the file they name.

    Returns the kept lines, how many distinct lines the model wrote and how many
    of them were dropped. A line is dropped when it names no supplied file, when
    its quote is shorter than :data:`MIN_QUOTE_CHARS`, or when the quote is not
    in the part of that file the model was shown (whitespace and letter case
    aside). A sentence the model wrote twice is counted once.
    """
    shown = {row["file"]: _norm(row["text"]) for row in files}
    kept, drafted, dropped = empty(), 0, 0
    for section in SECTIONS:
        seen: set[str] = set()
        entries = raw.get(section)
        for entry in (entries if isinstance(entries, list) else [])[: MAX_DRAFT_LINES * 2]:
            if len(kept[section]) >= MAX_DRAFT_LINES:
                break
            if not isinstance(entry, dict):
                continue
            text = " ".join(inv.text_field(entry, "text", MAX_LINE_CHARS).split())
            if not text or _norm(text) in seen:
                continue
            seen.add(_norm(text))
            drafted += 1
            path = inv.text_field(entry, "file", 400)
            quote = " ".join(inv.text_field(entry, "quote", MAX_QUOTE_CHARS).split())
            if len(quote) < MIN_QUOTE_CHARS or _norm(quote) not in shown.get(path, ""):
                dropped += 1
                continue
            kept[section].append(
                {
                    "id": new_id(),
                    "text": text,
                    "by": "folio",
                    "file": path,
                    "quote": quote,
                    "at_ms": 0,  # set to the draft's time when it is stored
                }
            )
    return kept, drafted, dropped


def _passage(row: dict[str, Any]) -> tuple[str, str] | None:
    return (row["file"], _norm(row["quote"])) if row.get("file") and row.get("quote") else None


def merge(charter: Charter, fresh: Lines, files: list[dict[str, str]]) -> Lines:
    """A new draft laid over what is there, without losing what the person did.

    * The person's lines stay, in their place.
    * A drafted line is left out when the person removed it before, or when it
      says the same as a line that stays, or rests on the same passage.
    * Before the first confirmation the other drafted lines are replaced by the
      new ones. Once a charter is confirmed, a drafted line stays word for word
      while its passage is still in its file; a line whose passage is gone is
      left out, which the page shows as a proposed removal.
    """
    shown = {row["file"]: _norm(row["text"]) for row in files}
    base = charter.working
    out = empty()
    for section in SECTIONS:
        gone = [row for row in charter.removed if row.get("section") == section]
        texts = {_norm(row.get("text", "")) for row in gone}
        passages = {_passage(_line(row)) for row in gone} - {None}
        for row in base[section]:
            still_there = (
                _norm(row["quote"]) in shown.get(row["file"], "") if row["quote"] else False
            )
            if row["by"] == "person" or (charter.confirmed is not None and still_there):
                out[section].append(dict(row))
                texts.add(_norm(row["text"]))
                passages.add(_passage(row))
        for row in fresh[section]:
            if len(out[section]) >= MAX_LINES:
                break
            if _norm(row["text"]) in texts or _passage(row) in passages:
                continue
            out[section].append(dict(row))
            texts.add(_norm(row["text"]))
            passages.add(_passage(row))
    return out


def _same(a: Lines | None, b: Lines | None) -> bool:
    def plain(lines: Lines | None) -> Any:
        if lines is None:
            return None
        return {s: [(row["id"], row["text"]) for row in lines[s]] for s in SECTIONS}

    return plain(a) == plain(b)


# ------------------------------------------------------------------ drafting


async def draft(
    path: Path,
    project: Project,
    config: Any,
    *,
    occupied_seats: Callable[[], set[str]] | None = None,
    sources: Sources | None = None,
    rev: str = "",
) -> Charter:
    """Read the project's files at its current revision and store a draft.

    One model call, on a subscription or a local model only; without one the
    call raises and nothing is stored. A project with none of the files gets a
    draft without lines that says what was not found, and no model is asked.
    """
    rev = rev or await asyncio.to_thread(inv.revision, project)
    if not rev:
        raise Refused("charter_no_revision")
    found: Sources = (
        sources if sources is not None else await asyncio.to_thread(read_sources, project, rev)
    )
    fresh, drafted, dropped = empty(), 0, 0
    if found.files:
        raw = await inv.answer(
            config,
            DRAFT,
            {"project": project.name, "files": found.files},
            lang_of(config),
            occupied_seats=occupied_seats,
            max_tokens=DRAFT_MAX_TOKENS,
        )
        if not any(isinstance(raw.get(section), list) for section in SECTIONS):
            raise Refused("charter_no_answer")
        fresh, drafted, dropped = grounded(raw, found.files)

    def store() -> Charter:
        with _db(path) as conn:
            charter = _read(conn, project.key)
            stamp = charter.next_stamp
            for rows in fresh.values():
                for row in rows:
                    row["at_ms"] = stamp
            merged = merge(charter, fresh, found.files)
            # A confirmed charter the files ask no change of stays as it is: nothing waits.
            if charter.confirmed is not None and _same(merged, charter.confirmed):
                charter.draft, charter.draft_ms, charter.draft_rev = None, 0, ""
            else:
                charter.draft, charter.draft_ms, charter.draft_rev = merged, stamp, rev
            charter.basis, charter.missing = found.basis, list(found.missing)
            charter.drafted, charter.dropped, charter.tried_ms = drafted, dropped, stamp
            _write(conn, charter)
            return charter

    return await asyncio.to_thread(store)


async def step(
    path: Path,
    project: Project,
    config: Any,
    *,
    occupied_seats: Callable[[], set[str]] | None = None,
) -> bool:
    """Folio's own turn: draft a charter the project lacks, or an amendment that is due.

    Runs in the slot of a research pass, after its step. Returns whether a
    model was asked. Folio drafts by itself once per project; after that a new
    draft is the person's to ask for, except for an amendment to a confirmed
    charter whose files changed (at most once in :data:`AMEND_EVERY_MS`). While
    anything waits for the person, nothing is drafted.
    """
    charter = await asyncio.to_thread(load, path, project.key)
    if charter.draft is not None:
        return False
    if charter.confirmed is None and charter.tried_ms:
        return False
    if charter.confirmed is not None and now_ms() - charter.tried_ms < AMEND_EVERY_MS:
        return False
    rev = await asyncio.to_thread(inv.revision, project)
    if not rev:
        return False
    found = await asyncio.to_thread(read_sources, project, rev)
    if charter.confirmed is not None and found.basis == charter.basis:
        return False
    try:
        await draft(path, project, config, occupied_seats=occupied_seats, sources=found, rev=rev)
    except Refused:
        # The model answered with nothing usable. Folio does not ask again by itself (the
        # person can, on the page), so a model that cannot do this never holds research up.
        await asyncio.to_thread(_tried, path, project.key)
    return bool(found.files)


def _tried(path: Path, project: str) -> None:
    with _db(path) as conn:
        charter = _read(conn, project)
        charter.tried_ms = now_ms()
        _write(conn, charter)


# ------------------------------------------------------------------ the person


def _current(conn: sqlite3.Connection, project: str, seen: int) -> Charter:
    charter = _read(conn, project)
    if seen != charter.stamp:
        raise Refused("charter_changed")
    return charter


def edit(path: Path, project: str, lines: dict[str, list[dict[str, Any]]], seen: int) -> Charter:
    """The person's version of the lists. It waits for their confirmation like a draft.

    A line they changed or wrote is theirs from then on and needs no quote; a
    drafted line they left out is remembered, so no later draft brings it back.
    """
    with _db(path) as conn:
        charter = _current(conn, project, seen)
        base = charter.working
        out = empty()
        # When this version was made: the time of every line the person wrote or reworded in it.
        when = charter.next_stamp
        for section in SECTIONS:
            before = {row["id"]: row for row in base[section]}
            kept: set[str] = set()
            for entry in (lines.get(section) or [])[:MAX_LINES]:
                text = " ".join(str(entry.get("text") or "").split())[:MAX_LINE_CHARS]
                if not text:
                    continue
                old = before.get(str(entry.get("id") or ""))
                if old is not None and old["id"] not in kept:
                    kept.add(old["id"])
                    theirs = old["by"] == "person" or text != old["text"]
                    at = when if text != old["text"] else old["at_ms"]
                    out[section].append(
                        {**old, "text": text, "by": "person" if theirs else "folio", "at_ms": at}
                    )
                else:
                    out[section].append(
                        {
                            "id": new_id(),
                            "text": text,
                            "by": "person",
                            "file": "",
                            "quote": "",
                            "at_ms": when,
                        }
                    )
            charter.removed += [
                {
                    "section": section,
                    "text": row["text"],
                    "file": row["file"],
                    "quote": row["quote"],
                }
                for row in base[section]
                if row["id"] not in kept and row["by"] == "folio"
            ]
        if _same(out, charter.confirmed):
            charter.draft, charter.draft_ms, charter.draft_rev = None, 0, ""
        else:
            charter.draft, charter.draft_ms = out, when
        _write(conn, charter)
        return charter


def confirm(path: Path, project: str, seen: int) -> Charter:
    """Put what the person read in force. Only the person at the app's window calls this."""
    with _db(path) as conn:
        charter = _current(conn, project, seen)
        if charter.draft is None:
            raise Refused("charter_nothing_waits")
        if not any(charter.draft[section] for section in SECTIONS):
            raise Refused("charter_empty")
        charter.confirmed = charter.draft
        charter.confirmed_ms = charter.next_stamp
        charter.confirmed_rev = charter.draft_rev or charter.confirmed_rev
        charter.draft, charter.draft_ms, charter.draft_rev = None, 0, ""
        _write(conn, charter)
        return charter


def discard(path: Path, project: str, seen: int) -> Charter:
    """Drop what waits. A confirmed charter stays in force as it was."""
    with _db(path) as conn:
        charter = _current(conn, project, seen)
        charter.tried_ms = max(charter.tried_ms, charter.draft_ms)
        charter.draft, charter.draft_ms, charter.draft_rev = None, 0, ""
        _write(conn, charter)
        return charter


# ------------------------------------------------------------------ the page


def page(charter: Charter) -> dict[str, Any]:
    """The charter as the page shows it: the working copy, and what it would change."""
    confirmed, draft_ = charter.confirmed, charter.draft
    state = (
        ("amendment" if confirmed is not None else "draft")
        if draft_ is not None
        else ("confirmed" if confirmed is not None else "none")
    )
    working = charter.working
    sections: dict[str, list[dict[str, Any]]] = {}
    removed: dict[str, list[dict[str, Any]]] = {}
    for section in SECTIONS:
        before = {row["id"]: row for row in (confirmed or empty())[section]}
        ids = {row["id"] for row in working[section]}

        def change(row: dict[str, Any], before: dict[str, dict[str, Any]] = before) -> str:
            if state != "amendment":
                return ""
            if row["id"] not in before:
                return "new"
            return "changed" if before[row["id"]]["text"] != row["text"] else ""

        sections[section] = [{**row, "change": change(row)} for row in working[section]]
        removed[section] = [
            row for row in before.values() if state == "amendment" and row["id"] not in ids
        ]
    return {
        "project": charter.project,
        "state": state,
        "in_force": confirmed is not None,
        "stamp": charter.stamp,
        "revision": charter.draft_rev if draft_ is not None else charter.confirmed_rev,
        "confirmed_ms": charter.confirmed_ms,
        "drafted_ms": charter.tried_ms,
        # When what waits for the person was made: a draft, their edits or an amendment.
        "changed_ms": charter.draft_ms if draft_ is not None else 0,
        "sections": sections,
        "removed": removed,
        "missing": list(charter.missing),
        "drafted": charter.drafted,
        "kept": charter.drafted - charter.dropped,
    }


# ------------------------------------------------------------------ for the routes


def _project(folio: Folio, key: str) -> Project:
    project = folio.store.project(key)
    if project is None or project.gone:
        raise Refused("charter_no_project")
    return project


async def read(folio: Folio, key: str) -> dict[str, Any]:
    project = _project(folio, key)
    return page(await asyncio.to_thread(load, folio.store.path, project.key))


async def draft_now(folio: Folio, key: str) -> dict[str, Any]:
    """A draft the person asked for on the page. Like everything Folio does, not before
    the first visit was confirmed, and never in a folder that is not a repository."""
    project = _project(folio, key)
    if not folio.confirmed():
        raise Refused("charter_first_visit")
    if project.blocked:
        raise Refused("charter_no_revision")
    charter = await draft(folio.store.path, project, folio.deps.config())
    folio.changed()
    return page(charter)


async def change(
    folio: Folio, key: str, action: Callable[..., Charter], *args: Any
) -> dict[str, Any]:
    """Run :func:`edit`, :func:`confirm` or :func:`discard` for the person and tell the window."""
    project = _project(folio, key)
    charter = await asyncio.to_thread(action, folio.store.path, project.key, *args)
    folio.changed()
    return page(charter)
