"""The person's architectural decisions by repository. All storage calls are blocking.

Only an explicit choice by the person belongs here. Neither a suggested brief
nor a worker's report is a source. The event id links back to the original words.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path, PurePosixPath

from dodaios.briefs.terms import STOP_WORDS
from dodaios.orchestrator.verification.senior_contracts import DecisionConflict, ProjectDecision
from dodaios.rsi import repo_identity

log = logging.getLogger(__name__)
_MAX_ACTIVE = 128
_MAX_MATCHES = 4
_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, rule TEXT NOT NULL, reason TEXT NOT NULL,
    paths TEXT NOT NULL, source_ev TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
    UNIQUE(repo, source_ev)
);
CREATE INDEX IF NOT EXISTS by_project ON decisions(repo, status);
"""


def _path() -> Path:
    from dodaios.core import config

    return config.DATA_DIR.absolute() / "project_decisions.db"


def _line(value: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Expected non-empty text of at most {limit} characters")
    if not value.isprintable():
        raise ValueError("A decision must fit on one line")
    return value.strip()


def _paths(paths: Sequence[str]) -> tuple[str, ...]:
    if not isinstance(paths, (tuple, list)) or len(paths) > 8:
        raise ValueError("Expected up to eight repository paths")
    result = []
    for value in paths:
        path = PurePosixPath(_line(value, 160).replace("\\", "/"))
        invalid = path.is_absolute() or ".." in path.parts or re.search(r"[:*?]", str(path))
        if not path.parts or invalid:
            raise ValueError("Expected repository-relative files or directories")
        result.append(str(path))
    return tuple(dict.fromkeys(result))


def from_dict(data: object) -> ProjectDecision | None:
    """Read a decision frozen in a ticket. Incomplete rows cannot become rules."""
    if not isinstance(data, dict):
        return None
    status = data.get("status", "active")
    if status not in ("active", "superseded"):
        return None
    try:
        return ProjectDecision(
            id=_line(data["id"], 80), rule=_line(data["rule"], 240),
            reason=_line(data["reason"], 240), paths=_paths(data.get("paths", ())),
            source_ev=_line(data["source_ev"], 200), status=status,
        )
    except (ValueError, KeyError):
        log.warning("Discarded malformed project decision")
        return None


def _read(row: sqlite3.Row) -> ProjectDecision:
    result = from_dict(dict(row) | {"paths": json.loads(row["paths"])})
    if result is None:
        raise ValueError("Invalid project decision")
    return result


def record(
    folder: str | Path, *, rule: str, reason: str, source_ev: str,
    paths: Sequence[str] = (), supersedes: str = "",
) -> ProjectDecision:
    """Record a confirmed choice, atomically retiring a previous one in this repo."""
    if not folder or not Path(folder).expanduser().is_dir():
        raise ValueError("Expected an existing project folder")
    source_ev = _line(source_ev, 200)
    if not re.fullmatch(r"ev:[\w.:-]+:[1-9]\d*", source_ev):
        raise ValueError("Expected the person's event id with its session")
    choice = ProjectDecision(
        "decision:" + uuid.uuid4().hex, _line(rule, 240), _line(reason, 240),
        _paths(paths), source_ev,
    )
    repo = repo_identity.repo_id(folder)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.executescript(_SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        if supersedes:
            retired = db.execute(
                "UPDATE decisions SET status='superseded' "
                "WHERE id=? AND repo=? AND status='active'", (supersedes, repo),
            )
            if not retired.rowcount:
                raise ValueError("Expected an active decision from this repository")
        count = db.execute(
            "SELECT count(*) FROM decisions WHERE repo=? AND status='active'", (repo,),
        ).fetchone()[0]
        if count >= _MAX_ACTIVE:
            raise ValueError("Supersede an active decision before adding another")
        db.execute(
            "INSERT INTO decisions(id, repo, rule, reason, paths, source_ev) VALUES(?,?,?,?,?,?)",
            (choice.id, repo, choice.rule, choice.reason, json.dumps(choice.paths), source_ev),
        )
    return choice


def entries(folder: str | Path, *, active_only: bool = True) -> tuple[ProjectDecision, ...]:
    """Newest first. Before the first decision there is no extra git or SQLite work."""
    path = _path()
    if not folder or not path.is_file():
        return ()
    repo = repo_identity.repo_id(folder)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM decisions WHERE repo=? AND status='active' ORDER BY rowid DESC"
            if active_only else "SELECT * FROM decisions WHERE repo=? ORDER BY rowid DESC",
            (repo,),
        )
        return tuple(_read(row) for row in rows)


def for_brief(items: Sequence[ProjectDecision]) -> str:
    """Keep each rule beside the paths that constrain it, including in multi-task plans."""
    lines = []
    for decision in items:
        if decision.status != "active":
            continue
        scope = f" ({', '.join(decision.paths)})" if decision.paths else ""
        lines.append(f"- [{decision.id}]{scope} {decision.rule} ({decision.reason})")
    return "Active decisions for this repository\n" + "\n".join(lines) if lines else ""


def by_id(decision_id: str) -> ProjectDecision | None:
    """A stable reference includes superseded decisions so old reports stay legible."""
    path = _path()
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM decisions WHERE id=?", (decision_id,)).fetchone()
        return _read(row) if row else None


# Match only imperative clauses with a shared object. A topic hit alone never
# means "conflict", nor does a report of what the existing code does.
_ACTIONS = {
    "use": "use", "adopt": "use", "add": "add", "introduce": "add",
    "keep": "keep", "preserve": "keep", "retain": "keep",
    "remove": "remove", "delete": "remove", "drop": "remove", "replace": "remove",
    "modify": "edit", "edit": "edit", "change": "edit", "update": "edit",
    "enable": "enable", "disable": "disable", "allow": "allow", "forbid": "forbid",
    "store": "store", "save": "store", "write": "write", "send": "send", "log": "log",
}
_OPPOSITE = {
    "keep": {"remove"}, "use": {"remove"}, "add": {"remove"},
    "remove": {"keep", "add"}, "enable": {"disable"}, "disable": {"enable"},
    "allow": {"forbid"}, "forbid": {"allow"}, "no": {"use", "add", "enable", "allow"},
}
_IGNORE = STOP_WORDS | _ACTIONS.keys() | {
    "never", "always", "only", "using", "instead", "project", "file", "files", "code", "avoid",
}
_ACTION = re.compile(
    r"^(?:please |always |must )?(?:(never |do not |don't |not )?([\w-]+)) "
    r"(?:(?:the|a|an) )?(.+)$"
)
_SCOPE = re.compile(r'`([^`\n]+)`|"([^"\n]+)"|([\w./-]+)')
_CLAUSE = re.compile(r"(?:[.!]\s+|[;\n]+)")


# Input vocabulary only. Preserve the target verbatim, so crossing languages
# can match a shared library or filename but never guesses a translation.
_VERBS = {
    "use": ("verwende", "nutze", "benutze",  # i18n-allow: input vocabulary
            "usa", "usar", "utiliza", "uses", "use", "utilize", "utilizar", "使用", "采用"),
    "keep": ("behalte", "mantén", "conserva", "mantenha", "保留"),  # i18n-allow: input vocabulary
    "replace": ("ersetze", "reemplaza", "sustituye", "substitua", "替换"),  # i18n-allow: input
    "remove": ("entferne", "lösche", "elimina", "remova", "删除", "移除"),  # i18n-allow: input
    "enable": ("aktiviere", "activa", "ative", "启用"),  # i18n-allow: input vocabulary
    "disable": ("deaktiviere", "desactiva", "desative", "禁用"),  # i18n-allow: input vocabulary
}
_INPUT_VERBS = {word: action for action, words in _VERBS.items() for word in words}
_CJK = re.compile(r"^(不要|禁止|不得|切勿)?(使用|采用|保留|替换|删除|移除|启用|禁用)\s*(.+)$")
_INPUT = re.compile(
    r"^(?:bitte )?(?:(nie|niemals|no|nunca|não) )?(\w+) "  # i18n-allow: input vocabulary
    r"(?:(kein|keine|keinen|nie|niemals) )?(.+)$"  # i18n-allow: input vocabulary
)


def _translated(text: str) -> str:
    if match := _CJK.fullmatch(text):
        negative, verb, target = match.groups()
    elif match := _INPUT.fullmatch(text):
        before, verb, after, target = match.groups()
        if verb not in _INPUT_VERBS or (verb == "uses" and not before):
            return text
        negative = before or after
    else:
        return text
    return ("never " if negative else "") + _INPUT_VERBS[verb] + " " + target


def _command(text: str) -> tuple[str, str, bool] | None:
    text = " ".join(text.strip(" -*.").casefold().split())
    match = _ACTION.match(_translated(text.replace("\\", "/").rstrip("。")))
    if not match or "?" in text or "？" in text:
        return None
    negative, verb, target = match.groups()
    target = target.replace("`", "")
    if verb == "no" and not negative:
        return verb, target, False
    if verb not in _ACTIONS:
        return None
    return _ACTIONS[verb], target, bool(negative)


def _opposes(rule: str, orders: list[tuple[str, tuple[str, str, bool]]]) -> str:
    wanted = _command(rule)
    if not wanted:
        return ""
    action, target, negative = wanted
    for clause, (verb, obj, negated) in orders:
        if obj != target:
            suffix = obj.removeprefix(target)
            if suffix == obj or not suffix.startswith((
                " in ", " for ", " with ", " to ", " as ", " en ", " em ", " por ",
                " für ", " durch ", " para ", " 替换", " 来", " 用于",  # i18n-allow: input
            )):
                continue
        if (action == verb and negative != negated) or (
            not negative and not negated and verb in _OPPOSITE.get(action, set())
        ):
            return clause.strip()[:240]
    return ""


def _topics(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]{3,}", text.casefold())) - _IGNORE


def _scope(text: str) -> tuple[set[str], bool]:
    """Collect directory prefixes as well as file names, on path boundaries."""
    names = set()
    explicit = False
    for token in _SCOPE.finditer(text.replace("\\", "/")):
        name = token.group(token.lastindex or 0).removeprefix("./").rstrip(".")
        if len(name) > 512:
            continue
        if "/" in name or re.search(r"\.\w{1,6}$", name):
            explicit = True
        names.add(name.rstrip("/"))
        while "/" in name:
            name = name.rsplit("/", 1)[0]
            names.add(name)
    return names, explicit


def lookup(
    folder: str | Path, request: str, *, context: str = "",
) -> tuple[tuple[ProjectDecision, ...], tuple[DecisionConflict, ...]]:
    """Relevant decisions, with direct conflicts first. Context can name a file,
    but a quoted example in background material is not a new order.
    """
    try:
        active = entries(folder)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        log.warning("Brief kit could not read project decisions", exc_info=True)
        return (), ()
    if not active:
        return (), ()
    from dodaios.orchestrator.verification.scope_guard import assignment_text

    text = assignment_text(request[:8000])
    orders = [(part, cmd) for part in _CLAUSE.split(text) if (cmd := _command(part))]
    prefix = str(folder).replace("\\", "/").rstrip("/") + "/"
    marked = (text + "\n" + assignment_text(context[:4000])).replace("\\", "/")
    names, explicit = _scope(marked.replace(prefix, "") if prefix != "/" else marked)
    topics = _topics(text)
    matches = []
    for decision in active:
        scoped = bool(names.intersection(decision.paths))
        if decision.paths and explicit and not scoped:
            continue
        shared = len(topics.intersection(_topics(decision.rule)))
        evidence = _opposes(decision.rule, orders)
        if scoped or shared or evidence:
            matches.append(((bool(evidence), scoped, shared), decision, evidence))
    matches.sort(key=lambda hit: hit[0], reverse=True)
    top = matches[:_MAX_MATCHES]
    return (
        tuple(d for _, d, _ in top),
        tuple(DecisionConflict(d, e) for _, d, e in top if e),
    )
