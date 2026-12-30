"""Feature bets: a new capability reaches a project as a bet with a stated end.

A bet is a one-page case, then a prototype, then a trial, then kept or removed
by measured use (docs/folio.md, "Feature bets")::

    case ──(the person: go)──> prototype ──(the person: go)──> trial ──(used)──> kept
     │                            │                              │
     └─(the person: no)─> dropped └─(the person: stop)─> shelved └─(unused at its end)─> removing
                                                                                            │
                                    kept <── restoring <──(the person: undo)── removed <────┘

* **The case** is one page: the problem, for whom, why now, the smallest proof,
  what would end it, what it costs to run (naming every service or server it
  needs), what it adds to the product's surface and what it replaces or which
  existing place it moves into; whether it adds a new top-level place; the
  name of the switch its trial hides behind; and the measure of its trial. A
  case without any of them, or longer than its page, is refused, never cut
  (:func:`check_case`). The charter decides what it may need, and neither its
  silence nor a prohibition is a yes (:func:`charter_refusal`), at the go at
  the case, at every edit after it and again at the go before the trial.
* **Nothing here starts by itself.** The person decides at the case, in every
  mode, and again before the trial. Each decision queues one piece of work as
  a sealed proposal (source ``bet``); Folio's ordinary runs build it. The
  proposal and the bet's row are written in one transaction.
* **The prototype** is one run on its own branch, never merged: its run is
  opened in mode 1 whatever the project's mode (:func:`run_project`), an
  approval of it is refused (:func:`refuse_merge`, and in the IDE's Pull
  request tab: :func:`prototype_pull`), and the way to see it is its pull
  request or local branch. One merged anyway is no prototype to try: the bet
  ends ``prototype_merged``. When the person moves on, its run ends as stopped
  (it counts for nothing) and its branch stays, and each pass looks at it until its
  end is seen (:func:`watched`); a prototype not
  taken further keeps its branch name and what it established in this table,
  and a later prototype is told about it (naming its branch only while git
  still finds it: a rejected, failed or closed run's branch is deleted).
* **The trial** merges behind the switch, off by default for everyone but the
  person. From the moment the person starts it, its measure cannot change: the
  store refuses it and so does ``folio.db`` (a trigger). Its clock starts when
  the trial's change landed (merged). Used by its measure within its days, it
  is kept; not used, its prepared removal (written with the case) is queued,
  and the bet ends as ``removed`` with the counts once the removal merged. The
  person can end a trial at any time (step ``end``): one not landed yet stops,
  one that landed has its removal queued now and ends ``ended``, on its day.
* **Undo.** The person can take a removal back: queued, it is withdrawn and
  the bet is kept; merged, a restore reverts its commits and the bet is kept
  again. A removal the person rejects in review keeps the bet too.
* **Guards against overload**: at most :data:`MAX_CASES` cases wait per
  project, and at most :data:`MAX_PAST_CASE` bet is past the case stage: in
  prototype, trial, removal or restore.
* **One writer at a time.** Every write of a bet names the version it read;
  a bet that changed in between is not overwritten (:class:`Moved`).
* **Shares.** The person splits Folio's self-started work per project into
  upkeep, improvement and bets (:data:`DEFAULT_SHARES`). The next run Folio
  starts by itself comes from the share that is furthest behind
  (:func:`within_shares`); a share of zero starts nothing. A discovery round
  is to ask :func:`may_discover` (never with a bets share of zero) and to note
  itself (:func:`note_discovery`); nothing calls them yet (docs/folio.md).

What a trial is measured with is fixed here (:data:`MEASURE_KINDS`,
:func:`count`): a measure names a kind and its numbers, nothing more, and it is
not a surface a learner can tune (``dodaios/self_change/surfaces.py``).

The table ``bets`` lives in ``folio.db`` and belongs to this module alone: it is
created here, on the store's connection (``FolioStore.database``), so nothing
in :mod:`dodaios.folio.store` knows it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import sqlite3
import weakref
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from loguru import logger

from dodaios.self_build.code import gitcmd

from . import charter
from . import investigate as inv
from .context import BuildError
from .store import FolioStore, Project, Proposal, Run, new_id, now_ms
from .words import lang_of

if TYPE_CHECKING:
    from .choice import Candidate

#: Proposals a bet queues carry this source; they always wait for the person's word.
SOURCE: Final[str] = "bet"
#: Every stage, in the order a bet passes them.
STAGES: Final[tuple[str, ...]] = (
    "case",
    "prototype",
    "trial",
    "removing",
    "restoring",
    "kept",
    "removed",
    "dropped",
    "shelved",
)
#: The stages after the case: while a bet is in one, no other passes its case.
PAST_CASE: Final[tuple[str, ...]] = ("prototype", "trial", "removing", "restoring")
#: The stages :func:`review` looks after.
OPEN: Final[tuple[str, ...]] = ("case", *PAST_CASE)
#: How a bet can end. ``removed`` is the only end the person can still take back.
ENDS: Final[tuple[str, ...]] = ("kept", "removed", "dropped", "shelved")
#: What the case must say, each in a few sentences.
CASE_FIELDS: Final[tuple[str, ...]] = (
    "problem",
    "audience",
    "why_now",
    "proof",
    "ends",
    "cost",
    "surface",
    "replaces",
)
#: Cases that may wait for the person at once, per project: more is a list nobody reads.
MAX_CASES: Final[int] = 3
#: Bets past the case stage at once, per project: one thing in flight keeps the product whole.
MAX_PAST_CASE: Final[int] = 1
#: One field of the case is a few sentences, so the case stays one page. A longer one is
#: refused (``bet_case_<field>_too_long``), never cut: the case is the person's words.
MAX_FIELD_CHARS: Final[int] = 600
MAX_TITLE_CHARS: Final[int] = 120
#: Services a case may name; a capability that needs more is more than one bet.
MAX_SERVICES: Final[int] = 8
MAX_SERVICE_CHARS: Final[int] = 80
#: What a ``references`` measure counts: a name of this many characters, on one line.
MIN_NAME_CHARS: Final[int] = 3
MAX_NAME_CHARS: Final[int] = 80
#: What a trial can be measured with. ``uses``: uses the person reported while the trial
#: ran; ``references``: lines that name the capability on the default branch, counted by
#: git, beyond those there when the trial landed.
MEASURE_KINDS: Final[tuple[str, ...]] = ("uses", "references")
#: A week: a capability used once a week gets its chance.
MIN_TRIAL_DAYS: Final[int] = 7
#: Two months: a trial that needs longer to show use is not a trial.
MAX_TRIAL_DAYS: Final[int] = 60
MAX_AT_LEAST: Final[int] = 1000
#: A removal that failed is queued again until it failed this often; then it waits.
REMOVAL_TRIES: Final[int] = 2
#: The level each piece of a bet's work is counted at (``capability.py``).
LEVELS: Final[dict[str, int]] = {"prototype": 3, "trial": 3, "removal": 2, "restore": 2}
#: The kind of work each piece is, in Folio's existing words.
KINDS: Final[dict[str, str]] = {
    "prototype": "prototype",
    "trial": "feature",
    "removal": "chore",
    "restore": "chore",
}
#: The three shares of Folio's self-started work, in the order a tie is broken.
SHARE_KINDS: Final[tuple[str, ...]] = ("upkeep", "improvement", "bets")
DEFAULT_SHARES: Final[dict[str, int]] = {"upkeep": 70, "improvement": 20, "bets": 10}
#: The self-started starts the shares are held over: a week of daily starts.
SHARE_WINDOW_MS: Final[int] = 7 * 86_400_000
#: Below this many starts in the window the API says the shares cannot be judged yet.
SHARE_TOO_FEW: Final[int] = 5
#: A trial measured by references asks git at most this often, whatever git answered (a
#: fetch that fails is not tried again on every pass); its last day is always read.
READ_EVERY_MS: Final[int] = 3_600_000
#: A GitHub project's default branch is fetched before git counts on it (a stale copy would
#: miss what was pushed, or count the trial's own lines); a fetch that hangs is given up on.
FETCH_TIMEOUT_S: Final[float] = 30.0
#: Use reports kept per bet; a trial that needs more is decided long before.
MAX_USES: Final[int] = MAX_AT_LEAST
#: What an established prototype keeps of its run's summary.
ESTABLISHED_CHARS: Final[int] = 900
#: Shelved prototypes a later prototype's prompt names, newest first.
EARLIER_PROTOTYPES: Final[int] = 3
DAY_MS: Final[int] = 86_400_000
#: A switch is a name a setting, a variable or a flag can carry.
_SWITCH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,62}")

#: The decisions the person takes on a bet (``POST /api/folio/bets/{id}/{step}``).
STEPS: Final[tuple[str, ...]] = ("prototype", "trial", "drop", "shelve", "end", "restore")

DRAFT: Final[str] = f"""Write the one-page case for one new capability of a software project,
from the candidate below, the project's charter and the capabilities it already has. Be concrete
and short: each field is one to three sentences of at most {MAX_FIELD_CHARS} characters. Return
{{title, problem, audience, why_now, proof, ends, cost, services, surface, replaces, new_place,
switch, measure}}. title: the capability in a few words. problem: what goes wrong today.
audience: for whom. why_now: why now and not later. proof: the smallest proof that it works.
ends: what would end the bet. cost: what it costs to run. services: an array naming every
service or server it needs, empty when it needs none. surface: what it adds to the product's
surface. replaces: what it replaces or which existing place of the product it moves into.
new_place: true only when it adds a new top-level place to the product. switch: one identifier
the trial hides it behind. measure: {{kind, name, at_least, days}}: kind is "uses" (uses the
owner reports) or "references" (lines naming `name` in the code, beyond those there when the
trial lands); at_least the count that shows it is used; days from {MIN_TRIAL_DAYS} to
{MAX_TRIAL_DAYS}. Leave a field empty when the material does not support it."""
DRAFT_MAX_TOKENS: Final[int] = 1_600

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS bets (
    id          TEXT PRIMARY KEY,
    project     TEXT NOT NULL,
    opportunity TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL,
    case_json   TEXT NOT NULL,
    measure     TEXT NOT NULL,
    new_place   INTEGER NOT NULL DEFAULT 0,
    stage       TEXT NOT NULL DEFAULT 'case',
    removal     TEXT NOT NULL,
    data        TEXT NOT NULL DEFAULT '{}',
    result      TEXT NOT NULL DEFAULT '{}',
    created_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL,
    trial_ms    INTEGER NOT NULL DEFAULT 0,
    ended_ms    INTEGER NOT NULL DEFAULT 0,
    version     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS bets_project ON bets(project, stage);
CREATE TRIGGER IF NOT EXISTS bets_keep_their_measure
BEFORE UPDATE OF measure, trial_ms ON bets WHEN OLD.trial_ms > 0
BEGIN SELECT RAISE(ABORT, 'a trial keeps the measure it started with'); END;
DROP TRIGGER IF EXISTS bets_keep_their_end;
CREATE TRIGGER bets_keep_their_end
BEFORE UPDATE ON bets WHEN (OLD.stage IN ('kept', 'dropped', 'shelved')
    OR (OLD.stage = 'removed' AND NEW.stage <> 'restoring'))
    AND NOT (OLD.stage = 'shelved' AND NEW.stage = 'shelved' AND CASE
        WHEN json_valid(OLD.result) AND json_valid(NEW.result)
        THEN json_extract(OLD.result, '$.code') = 'shelved'
            AND json_extract(NEW.result, '$.code') = 'prototype_merged'
        ELSE 0 END)
BEGIN SELECT RAISE(ABORT, 'a bet that ended stays as it ended'); END;
"""
#: Columns added to the table after a ``folio.db`` may have created it: ``CREATE TABLE IF NOT
#: EXISTS`` keeps an older table as it was, so :func:`_db` adds what it lacks. Its guard of an
#: ended bet is made anew on every first open: one exception, a shelved prototype found
#: merged after the step that stopped it (``_merged_at_close``), says so afterwards.
_ADDED: Final[tuple[tuple[str, str], ...]] = (("version", "INTEGER NOT NULL DEFAULT 0"),)
_COLS: Final[str] = (
    "id, project, opportunity, title, case_json, measure, new_place, stage, removal, data,"
    " result, created_ms, updated_ms, trial_ms, ended_ms, version"
)
_READY: weakref.WeakSet[FolioStore] = weakref.WeakSet()
#: Bets the pass leaves as they are, logged once each; kinds of failure the IDE was told of.
_LEFT: set[str] = set()
_UNREAD: set[str] = set()

Say = Callable[..., str]


class Refused(BuildError):
    """A bet call that cannot be done; the message is a code the page has words for."""


class Moved(Refused):
    """The bet changed between its read and this write: nothing was written (``bet_moved``)."""


@dataclass(slots=True)
class Bet:
    """What ``folio.db`` holds about one bet."""

    id: str
    project: str
    title: str
    #: The one page: :data:`CASE_FIELDS`, ``services``, ``switch`` and ``new_place``.
    case: dict[str, Any]
    #: ``{"kind", "at_least", "days", "name"}``: fixed from the moment the trial starts.
    measure: dict[str, Any]
    #: The case says it adds a new top-level place to the product: the bet is marked.
    new_place: bool = False
    stage: str = "case"
    #: The removal, prepared with the case: ``{"prompt"}``.
    removal: dict[str, Any] = field(default_factory=dict)
    #: What each stage left: ``prototype``, ``trial``, ``uses``, ``reading``, ``removal``,
    #: ``restore``, ``decisions`` (the person's, with their time).
    data: dict[str, Any] = field(default_factory=dict)
    #: How it ended: ``{"code", ...}`` with the counts; empty while open.
    result: dict[str, Any] = field(default_factory=dict)
    #: The opportunity it came from (``opportunities.py``), ``""`` when a person wrote it.
    opportunity: str = ""
    created_ms: int = 0
    updated_ms: int = 0
    #: When the person started the trial; from then on the measure is fixed.
    trial_ms: int = 0
    ended_ms: int = 0
    #: One more with every write; a write names the version it read (:func:`_write`).
    version: int = 0
    #: The cells of its row that cannot be read (damaged on disk): such a bet is left as it
    #: is, logged and shown so; the person can only drop it (:func:`drop`).
    unreadable: tuple[str, ...] = ()


# ------------------------------------------------------------------ the case


def _text(value: Any, limit: int, code: str) -> str:
    """``value`` with its whitespace made single, ``""`` when it is no text; refused with
    ``<code>_too_long`` beyond ``limit`` characters, so nothing the person wrote is cut."""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if len(text) > limit:
        raise Refused(f"{code}_too_long")
    return text


def _count_field(value: Any, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def check_measure(raw: Any) -> dict[str, Any]:
    """The measure of a trial, or :class:`Refused` (``bet_measure``)."""
    if not isinstance(raw, Mapping):
        raise Refused("bet_measure")
    kind = raw.get("kind")
    at_least = _count_field(raw.get("at_least"), 1, MAX_AT_LEAST)
    days = _count_field(raw.get("days"), MIN_TRIAL_DAYS, MAX_TRIAL_DAYS)
    if kind not in MEASURE_KINDS or at_least is None or days is None:
        raise Refused("bet_measure")
    measure: dict[str, Any] = {"kind": kind, "at_least": at_least, "days": days, "name": ""}
    if kind == "references":
        name = raw.get("name")
        if (
            not isinstance(name, str)
            or not MIN_NAME_CHARS <= len(name.strip()) <= MAX_NAME_CHARS
            or "\n" in name
        ):
            raise Refused("bet_measure")
        measure["name"] = name.strip()
    return measure


def check_case(title: Any, raw: Mapping[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """``(title, case, measure)`` of a case that says everything, else :class:`Refused`.

    The code names the first thing it lacks, in this order: ``bet_case_title``,
    ``bet_case_<field>`` for each field of :data:`CASE_FIELDS` in its order
    (``bet_case_replaces``: what it replaces or which place it moves into;
    ``bet_case_ends``: what would end it), ``bet_case_new_place`` (it must say yes or no),
    ``bet_case_services``, ``bet_case_switch`` or ``bet_measure``. A title, field or service
    longer than its limit is refused with ``_too_long`` after its name
    (``bet_case_problem_too_long``), never cut.
    """
    name = _text(title, MAX_TITLE_CHARS, "bet_case_title")
    if not name:
        raise Refused("bet_case_title")
    case: dict[str, Any] = {}
    for key in CASE_FIELDS:
        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")
        if not text:
            raise Refused(f"bet_case_{key}")
        case[key] = text
    new_place = raw.get("new_place")
    if not isinstance(new_place, bool):
        raise Refused("bet_case_new_place")
    case["new_place"] = new_place
    services = raw.get("services", [])
    if not isinstance(services, list) or len(services) > MAX_SERVICES:
        raise Refused("bet_case_services")
    named = [_text(s, MAX_SERVICE_CHARS, "bet_case_services") for s in services]
    if not all(named):
        raise Refused("bet_case_services")
    case["services"] = list(dict.fromkeys(named))
    switch = raw.get("switch")
    if not isinstance(switch, str) or not _SWITCH.fullmatch(switch.strip()):
        raise Refused("bet_case_switch")
    case["switch"] = switch.strip()
    return name, case, check_measure(raw.get("measure"))


#: The lists of a charter whose whole meaning is a no: they bar what they name. The other
#: lists can allow it.
_BARRING: Final[tuple[str, ...]] = ("limits", "not")


def charter_refusal(case: Mapping[str, Any], in_force: Mapping[str, list[str]] | None) -> str:
    """Why the charter stops a case that needs a service or server, ``""`` when it does not.

    The charter decides, and neither its silence nor a no is a yes; nothing guesses what a
    sentence means. Without a confirmed charter a case that names a service cannot pass its
    case stage (``bet_needs_charter``). A **bar** comes only from a hard limit or a "not"
    line that names the service (``bet_crosses_limit``), whatever else it says. A **yes**
    comes only from the other lists, when a line of them names it and none of those that
    name it holds a cue of a possible no (:func:`charter.may_negate`). A service no other
    line names is not allowed (``bet_service_not_allowed``); one that a line with such a cue
    names is not clearly allowed (``bet_service_unclear``), a plain line beside it or not:
    the person says it plainly, and only plainly ("The job queue runs on Redis."), to allow
    it.
    """
    services = [str(s) for s in case.get("services") or []]
    if not services:
        return ""
    if in_force is None:
        return "bet_needs_charter"
    barring = [line for name in _BARRING for line in in_force.get(name) or []]
    if any(charter.names(line, service) for service in services for line in barring):
        return "bet_crosses_limit"
    others = [line for name, held in in_force.items() if name not in _BARRING for line in held]
    for service in services:
        naming = [line for line in others if charter.names(line, service)]
        if not naming:
            return "bet_service_not_allowed"
        if any(charter.may_negate(line, service) for line in naming):
            return "bet_service_unclear"
    return ""


def _charter_check(
    case: Mapping[str, Any], in_force: Mapping[str, list[str]] | None, *, passed: bool
) -> None:
    """:class:`Refused` when the charter stops the case. A case that waits may wait for a
    charter, or for a line of it that allows its service plainly; only a limit that bars it
    refuses it. From the go at the case on (``passed``), everything :func:`charter_refusal`
    says."""
    refusal = charter_refusal(case, in_force)
    if refusal and (passed or refusal == "bet_crosses_limit"):
        raise Refused(refusal)


def removal_work(title: str, case: Mapping[str, Any]) -> dict[str, Any]:
    """The removal every bet carries from its case on, as the prompt of a coding run."""
    prompt = (
        f'Remove the capability "{title}". It was tried behind the switch `{case["switch"]}` '
        "and was not used enough to keep.\n\n"
        "Remove its code, its tests, its settings and the switch itself, so the product "
        "behaves as it did before the trial. Keep everything else as it is, and name in your "
        "summary what you removed.\n\n"
        f"What it added to the product: {case['surface']}\n"
        f"What it replaced or which place it moved into: {case['replaces']}\n"
        "Put that place back as it was before the trial."
    )
    return {"prompt": prompt}


# ------------------------------------------------------------------ the table


def _db(store: FolioStore) -> tuple[Any, Any]:
    conn, lock = store.database()
    if store not in _READY:
        with lock:
            conn.executescript(_SCHEMA)
            have = {str(row[1]) for row in conn.execute("PRAGMA table_info(bets)")}
            for name, declared in _ADDED:
                if name not in have:
                    conn.execute(f"ALTER TABLE bets ADD COLUMN {name} {declared}")
            conn.commit()
        _READY.add(store)
    return conn, lock


def _loads(raw: Any, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):  # a damaged cell reads as empty, never as a crash
        return default
    return value if isinstance(value, type(default)) else default


#: The JSON cells of a row, by column, and its whole numbers.
_JSON_CELLS: Final[tuple[tuple[int, str], ...]] = (
    (4, "case"),
    (5, "measure"),
    (8, "removal"),
    (9, "data"),
    (10, "result"),
)
_INT_CELLS: Final[tuple[tuple[int, str], ...]] = (
    (11, "created_ms"),
    (12, "updated_ms"),
    (13, "trial_ms"),
    (14, "ended_ms"),
    (15, "version"),
)


def _not_json(constant: str) -> Any:
    raise ValueError(f"{constant} is not JSON")


def _cell(raw: Any) -> dict[str, Any] | None:
    try:  # NaN and Infinity are no JSON: a page that held one could not be answered
        value = json.loads(raw or "{}", parse_constant=_not_json)
    except (TypeError, ValueError):  # damaged on disk: the caller marks the bet unreadable
        return None
    return value if isinstance(value, dict) else None


_Kinds = tuple[type, ...]
#: The keys of a bet's data, each as the one place that writes it writes it: the fields of
#: a record (``_queue``, ``_note_prototype``, ``_land_trial``, ``_queue_removal``, ...) and
#: their types, the items of a list, a whole number. A key of any other shape makes the bet
#: unreadable with that key named (``data.<key>``), so nothing reads it as something else.
_RECORDS: Final[dict[str, dict[str, _Kinds]]] = {
    "prototype": {
        "proposal": (str,),
        "ready": (bool,),
        "run": (str,),
        "branch": (str,),
        "host": (str,),
        "pr": (dict, type(None)),
        "established": (str,),
    },
    "trial": {
        "proposal": (str,),
        "run": (str,),
        "baseline": (int,),
        "landed_ms": (int,),
        "deadline_ms": (int,),
    },
    "reading": {"count": (int,), "at_ms": (int,)},
    "removal": {"proposal": (str,), "tries": (int,), "trial_run": (str,), "waits": (str,)},
    "measured": {
        "count": (int,),
        "at_least": (int,),
        "days": (int,),
        "kind": (str,),
        "code": (str,),
        "day": (int,),
    },
    "removed": {
        "count": (int,),
        "at_least": (int,),
        "days": (int,),
        "kind": (str,),
        "code": (str,),
        "day": (int,),
        "removal_run": (str,),
    },
    "restore": {"proposal": (str,), "ended": (str,)},
}
#: The fields a record always holds once written, beside the ones it may lack.
_HOLDS: Final[dict[str, tuple[str, ...]]] = {"measured": ("count", "at_least", "days")}
_LISTS: Final[dict[str, dict[str, _Kinds] | _Kinds]] = {
    "decisions": {"step": (str,), "at_ms": (int,)},
    "work": (str,),
    "uses": (int,),
}
_NUMBERS: Final[tuple[str, ...]] = ("asked_ms", "unreadable")


def _is(value: Any, kinds: _Kinds) -> bool:
    """``value`` is of one of ``kinds``; a JSON true or false is no number."""
    return isinstance(value, kinds) and (bool in kinds or not isinstance(value, bool))


def _fits(value: Any, fields: dict[str, _Kinds], holds: tuple[str, ...] = ()) -> bool:
    return (
        isinstance(value, dict)
        and all(name in value for name in holds)
        and all(_is(value[name], kinds) for name, kinds in fields.items() if name in value)
    )


def _damaged_data(data: dict[str, Any]) -> list[str]:
    """The keys of ``data`` that are not of the shape their writer writes (:data:`_RECORDS`)."""
    damaged = [
        key
        for key, fields in _RECORDS.items()
        if key in data and not _fits(data[key], fields, _HOLDS.get(key, ()))
    ]
    for key, item in _LISTS.items():
        held = data.get(key, [])
        if not isinstance(held, list) or not all(
            _fits(one, item, tuple(item)) if isinstance(item, dict) else _is(one, item)
            for one in held
        ):
            damaged.append(key)
    damaged += [key for key in _NUMBERS if key in data and not _is(data[key], (int,))]
    trial, measured = data.get("trial"), data.get("measured")
    if "trial" not in damaged and isinstance(trial, dict):
        if ("landed_ms" in trial) != ("deadline_ms" in trial):  # written together
            damaged.append("trial")
    if "measured" not in damaged and isinstance(measured, dict):
        if measured.get("code") == "ended" and "day" not in measured:  # ended on its day
            damaged.append("measured")
    return damaged


def _bet(row: Sequence[Any]) -> Bet:
    """A row as a bet. Never raises: a cell that cannot be read (not JSON, not a number, a
    case or measure that no longer passes its check, a key of its data of another shape than
    the one its writer writes) is named in :attr:`Bet.unreadable`, and such a key is left out
    of :attr:`Bet.data` (on disk it stays as it is)."""
    damaged: list[str] = []
    cells: dict[str, Any] = {}
    for index, name in _JSON_CELLS:
        value = _cell(row[index])
        if value is None:
            damaged.append(name)
        cells[name] = value or {}
    broken = _damaged_data(cells["data"])
    damaged += [f"data.{key}" for key in broken]
    cells["data"] = {key: value for key, value in cells["data"].items() if key not in broken}
    for index, name in _INT_CELLS:
        try:
            cells[name] = int(row[index])
        except (TypeError, ValueError):  # damaged on disk: named, and the bet is left alone
            damaged.append(name)
            cells[name] = 0
    if str(row[7]) not in STAGES:
        damaged.append("stage")
    try:
        check_case(str(row[3]), {**cells["case"], "measure": cells["measure"]})
    except Refused:  # no longer a case Folio can act on: named, and the bet is left alone
        damaged += [name for name in ("case", "measure") if name not in damaged]
    return Bet(
        id=str(row[0]),
        project=str(row[1]),
        opportunity=str(row[2]),
        title=str(row[3]),
        new_place=bool(row[6]),
        stage=str(row[7]),
        unreadable=tuple(damaged),
        **cells,
    )


def get(store: FolioStore, bet_id: str) -> Bet | None:
    conn, lock = _db(store)
    with lock:
        row = conn.execute(
            f"SELECT {_COLS} FROM bets WHERE id = ?",  # noqa: S608 - fixed column list
            (bet_id,),
        ).fetchone()
    return _bet(row) if row else None


def bets(store: FolioStore, project: str = "", *, stages: Iterable[str] = ()) -> list[Bet]:
    """The bets of a project (of every project with ``""``), the newest first."""
    wanted = list(stages)
    where: list[str] = []
    args: list[Any] = []
    if project:
        where.append("project = ?")
        args.append(project)
    if wanted:
        where.append(f"stage IN ({', '.join('?' for _ in wanted)})")
        args.extend(wanted)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    conn, lock = _db(store)
    with lock:
        rows = conn.execute(
            f"SELECT {_COLS} FROM bets{clause} ORDER BY created_ms DESC, rowid DESC",  # noqa: S608 - fixed columns, bound values
            args,
        ).fetchall()
    return [_bet(row) for row in rows]


def _insert(store: FolioStore, bet: Bet) -> None:
    conn, lock = _db(store)
    with lock:
        conn.execute(
            f"INSERT INTO bets ({_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 - fixed column list
            (
                bet.id,
                bet.project,
                bet.opportunity,
                bet.title,
                json.dumps(bet.case, ensure_ascii=False),
                json.dumps(bet.measure, ensure_ascii=False),
                int(bet.new_place),
                bet.stage,
                json.dumps(bet.removal, ensure_ascii=False),
                json.dumps(bet.data, ensure_ascii=False),
                json.dumps(bet.result, ensure_ascii=False),
                bet.created_ms,
                bet.updated_ms,
                bet.trial_ms,
                bet.ended_ms,
                bet.version,
            ),
        )
        conn.commit()


def _write(conn: Any, bet: Bet, stamp: int) -> None:
    """Write what a bet's passage changes, on ``conn`` and without committing: its stage,
    data, result and end, never its case, its measure or when its trial started. Only over
    the version it was read at; :class:`Moved` when another write came first."""
    moved = conn.execute(
        "UPDATE bets SET stage = ?, data = ?, result = ?, updated_ms = ?, ended_ms = ?,"
        " version = version + 1 WHERE id = ? AND version = ?",
        (
            bet.stage,
            json.dumps(bet.data, ensure_ascii=False),
            json.dumps(bet.result, ensure_ascii=False),
            stamp,
            bet.ended_ms,
            bet.id,
            bet.version,
        ),
    )
    if moved.rowcount != 1:
        raise Moved("bet_moved")
    bet.version += 1
    bet.updated_ms = stamp


def _save(
    store: FolioStore, bet: Bet, stamp: int, also: Callable[[Any], None] | None = None
) -> Bet:
    """:func:`_write` in a transaction of its own, with ``also`` (a write of the store that
    must not be stored without it, or raises to store neither)."""
    conn, lock = _db(store)
    with lock, conn:
        _write(conn, bet, stamp)
        if also is not None:
            also(conn)
    return bet


def _end(
    store: FolioStore,
    bet: Bet,
    stage: str,
    result: dict[str, Any],
    stamp: int,
    also: Callable[[Any], None] | None = None,
) -> Bet:
    if stage not in ENDS:
        raise ValueError(f"not an end of a bet: {stage!r}")
    bet.stage, bet.result, bet.ended_ms = stage, result, stamp
    return _save(store, bet, stamp, also)


def _stopping(store: FolioStore, run: Run, note: str) -> Callable[[Any], None]:
    """The stop of a prototype's run that waits in review, as part of the transaction that
    moves its bet: the run cannot leave review meanwhile (the store's lock is held since it
    was read), and if it did, neither is written (:class:`Moved`). From then on each pass
    looks at it until its end is seen (``watched``, ``bet_steps.watch``)."""

    def stop(_conn: Any) -> None:
        if not store.stop_run_in(run, ("review",), note=note, watched=True):
            raise Moved("bet_moved")

    return stop


def _decided(bet: Bet, step: str, stamp: int) -> None:
    bet.data.setdefault("decisions", []).append({"step": step, "at_ms": stamp})


# ------------------------------------------------------------------ writing a case


def open_case(
    store: FolioStore,
    project: str,
    title: Any,
    raw: Mapping[str, Any],
    *,
    opportunity: str = "",
    in_force: Mapping[str, list[str]] | None = None,
    stamp: int = 0,
) -> Bet:
    """Store a case that waits for the person. Refused when it lacks anything
    (:func:`check_case`), when :data:`MAX_CASES` cases wait already, when its opportunity
    has a bet, or when a confirmed charter's limit names a service it needs."""
    name, case, measure = check_case(title, raw)
    _charter_check(case, in_force, passed=False)
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        waiting = [b for b in bets(store, project, stages=("case",))]
        if len(waiting) >= MAX_CASES:
            raise Refused("bet_too_many_cases")
        if opportunity and any(b.opportunity == opportunity for b in bets(store, project)):
            raise Refused("bet_opportunity_taken")
        bet = Bet(
            id=new_id(),
            project=project,
            title=name,
            case=case,
            measure=measure,
            new_place=bool(case["new_place"]),
            removal=removal_work(name, case),
            opportunity=opportunity,
            created_ms=stamp,
            updated_ms=stamp,
        )
        _insert(store, bet)
    return bet


def edit_case(
    store: FolioStore,
    bet_id: str,
    title: Any,
    raw: Mapping[str, Any],
    *,
    in_force: Mapping[str, list[str]] | None = None,
    stamp: int = 0,
) -> Bet:
    """The person's own words for a case, its measure included. Only before the trial: once
    it started, the measure is fixed (``bet_measure_fixed``). The charter decides again: a
    case is refused what a limit bars (``bet_crosses_limit``), and once it passed its case
    stage, everything :func:`charter_refusal` refuses."""
    name, case, measure = check_case(title, raw)
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        if bet.trial_ms:
            raise Refused("bet_measure_fixed")
        if bet.stage not in ("case", "prototype"):
            raise Refused("bet_ended")
        _charter_check(case, in_force, passed=bet.stage != "case")
        with conn:
            moved = conn.execute(
                "UPDATE bets SET title = ?, case_json = ?, measure = ?, new_place = ?, removal = ?,"
                " updated_ms = ?, version = version + 1"
                " WHERE id = ? AND trial_ms = 0 AND version = ?",
                (
                    name,
                    json.dumps(case, ensure_ascii=False),
                    json.dumps(measure, ensure_ascii=False),
                    int(case["new_place"]),
                    json.dumps(removal_work(name, case), ensure_ascii=False),
                    stamp,
                    bet.id,
                    bet.version,
                ),
            )
            if moved.rowcount != 1:  # its trial started between the read and this write
                raise Refused("bet_measure_fixed")
        return _bet_or_refuse(store, bet_id)


def _bet_or_refuse(store: FolioStore, bet_id: str, *, unreadable: bool = False) -> Bet:
    """The bet, else ``bet_unknown``; one whose row cannot be read is ``bet_unreadable``
    (left as it is), but where the caller takes it as it is (``unreadable``)."""
    bet = get(store, bet_id)
    if bet is None:
        raise Refused("bet_unknown")
    if bet.unreadable and not unreadable:
        raise Refused("bet_unreadable")
    return bet


# ------------------------------------------------------------------ the work a bet queues


def _case_text(bet: Bet) -> list[str]:
    case = bet.case
    lines = [
        "## The case",
        f"Problem: {case.get('problem', '')}",
        f"For whom: {case.get('audience', '')}",
        f"Why now: {case.get('why_now', '')}",
        f"The smallest proof: {case.get('proof', '')}",
        f"What would end it: {case.get('ends', '')}",
        f"What it costs to run: {case.get('cost', '')}",
    ]
    services = case.get("services") or []
    if services:
        lines.append("Services or servers it needs: " + ", ".join(str(s) for s in services))
    lines += [
        f"What it adds to the product: {case.get('surface', '')}",
        f"What it replaces or which place it moves into: {case.get('replaces', '')}",
    ]
    if bet.new_place:
        lines.append("It adds a new top-level place to the product.")
    return lines


def _landed(run: Run) -> str:
    """Where a run's change is, for an order that builds on it or takes it back."""
    data = run.data
    where = f"branch {data.get('branch') or '?'}"
    number = (data.get("pr") or {}).get("number") if isinstance(data.get("pr"), dict) else None
    if number:
        where += f" (pull request #{number})"
    base, head = str(data.get("base_sha") or ""), str(data.get("head") or "")
    if base and head:
        where += f", the commits from {base[:12]} to {head[:12]}"
    return where


def _branch_there(folder: str, branch: str) -> bool:
    """Does git still find ``branch`` in the project, on this computer or as fetched?"""
    if not folder or not branch:
        return False
    return any(
        gitcmd.out(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], folder)
        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}")
    )


def _shelved_branch(bet: Bet) -> str:
    return str((bet.data.get("prototype") or {}).get("branch") or "")


def branches_there(store: FolioStore, project: str, folder: str) -> frozenset[str]:
    """Blocking, and asked before the store's lock is taken (git is slow, the lock is not
    for waiting on it): which branches of the project's shelved prototypes git still finds."""
    shelved = bets(store, project, stages=("shelved",))
    return frozenset(
        branch
        for branch in dict.fromkeys(_shelved_branch(other) for other in shelved)
        if _branch_there(folder, branch)
    )


def _earlier(store: FolioStore, bet: Bet, there: frozenset[str]) -> list[str]:
    """What shelved prototypes of the project established, newest first. A branch is named
    only while git finds it (``there``): a rejected, failed or closed run's branch was
    deleted. A prototype that was merged anyway says so: its change is on the default branch."""
    lines: list[str] = []
    for other in bets(store, bet.project, stages=("shelved",)):
        if other.id == bet.id:
            continue
        proto = other.data.get("prototype") or {}
        branch = _shelved_branch(other)
        what = str(proto.get("established") or other.result.get("established") or "")
        merged = other.result.get("code") == "prototype_merged"
        found = branch in there
        if not found and not what and not merged:
            continue
        if merged:
            where = " (it was merged: its change is on the default branch)"
        else:
            where = f" (its branch {branch} is still there)" if found else ""
        lines.append(f"- {other.title}{where}: {what or 'nothing written down'}")
        if len(lines) >= EARLIER_PROTOTYPES:
            break
    return lines


def prototype_prompt(store: FolioStore, bet: Bet, there: frozenset[str] = frozenset()) -> str:
    """The prototype's order; ``there``: the branches of earlier prototypes git still finds
    (:func:`branches_there`)."""
    parts = [
        f"Build a prototype of a new capability for this project: {bet.title}.",
        "",
        "This is a prototype: the smallest proof that the idea works, on this branch only. It "
        "is never merged. Make it possible to see it: from your summary a reviewer must be "
        "able to run it or look at it (a command, a page, a test that shows it).",
        "Keep to the smallest proof: do not build the whole capability, and touch nothing the "
        "proof does not need.",
        "",
        *_case_text(bet),
    ]
    earlier = _earlier(store, bet, there)
    if earlier:
        parts += ["", "## Earlier prototypes in this project (never merged)", *earlier]
    return "\n".join(parts)


def trial_prompt(bet: Bet, prototype: Run | None) -> str:
    switch = bet.case.get("switch", "")
    parts = [f"Build the trial of a new capability for this project: {bet.title}.", ""]
    if prototype is not None:
        parts += [
            f"Its prototype is on {_landed(prototype)}. Start from it: bring its change onto "
            "this branch, then make it ready for real use.",
            "",
        ]
    parts += [
        f"Put the whole capability behind one switch named `{switch}`. It is off by default "
        "for everyone but the owner of this repository: use the way this repository already "
        "switches things on and off (a setting, an environment variable or a flag). With the "
        "switch off, the product behaves exactly as before.",
        "Add nothing to the product's surface beyond what the case names, and put it where "
        "the case says it moves into.",
        "",
        *_case_text(bet),
    ]
    return "\n".join(parts)


def _queue(
    store: FolioStore,
    bet: Bet,
    step: str,
    *,
    title: str,
    why: str,
    prompt: str,
    stamp: int,
    change: Callable[[Proposal], None],
    writer: Callable[[Any, Bet, int], None] | None = None,
) -> Proposal:
    """One piece of a bet's work as a proposal the person's decision already sealed, and
    the bet's passage that goes with it (``change``, written by ``writer``, by default
    :func:`_write`), in one transaction: neither is stored without the other."""
    done = sum(1 for key in bet.data.get("work", []) if str(key).startswith(f"{step}:"))
    proposal = Proposal(
        id=new_id(),
        project=bet.project,
        source=SOURCE,
        kind=KINDS[step],
        title=" ".join(title.split())[:MAX_TITLE_CHARS],
        prompt=prompt,
        why=why,
        size="small" if step in ("removal", "restore") else "large",
        level=LEVELS[step],
        state="queued",
        sealed=True,
        dedupe=f"bet:{bet.id}:{step}:{done + 1}",
    )

    def write(conn: Any) -> None:
        bet.data.setdefault("work", []).append(f"{step}:{proposal.id}")
        change(proposal)
        (writer or _write)(conn, bet, stamp)

    if store.add_asked_proposal(proposal, write) is None:  # this piece was queued before
        raise Refused("bet_work_settled")
    return proposal


def _work_run(store: FolioStore, proposal_id: str) -> tuple[Proposal | None, Run | None]:
    proposal = store.proposal(proposal_id) if proposal_id else None
    run = store.run(proposal.run) if proposal is not None and proposal.run else None
    return proposal, run


# ------------------------------------------------------------------ the person's decisions


def _busy(store: FolioStore, bet: Bet) -> None:
    """:class:`Refused` while another bet of the project is past its case: in prototype,
    trial, removal or restore (``bet_one_at_a_time``)."""
    others = [b for b in bets(store, bet.project, stages=PAST_CASE) if b.id != bet.id]
    if len(others) >= MAX_PAST_CASE:
        raise Refused("bet_one_at_a_time")


def go_prototype(
    store: FolioStore,
    bet_id: str,
    *,
    say: Say,
    in_force: Mapping[str, list[str]] | None,
    folder: str = "",
    stamp: int = 0,
) -> Bet:
    """The person's go at the case: its prototype is queued. Refused while another bet of
    the project is past its case (``bet_one_at_a_time``), and when the charter stops it.
    ``folder``: the project's, where git says which earlier prototypes' branches are there
    (asked before the lock is taken)."""
    stamp = stamp or now_ms()
    there = branches_there(store, _bet_or_refuse(store, bet_id).project, folder)
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        if bet.stage != "case":
            raise Refused("bet_not_a_case")
        _busy(store, bet)
        _charter_check(bet.case, in_force, passed=True)

        def change(proposal: Proposal) -> None:
            bet.stage = "prototype"
            bet.data["prototype"] = {"proposal": proposal.id}
            _decided(bet, "prototype", stamp)

        _queue(
            store,
            bet,
            "prototype",
            title=say("bet.prototype_title", title=bet.title),
            why=say("bet.prototype_why"),
            prompt=prototype_prompt(store, bet, there),
            stamp=stamp,
            change=change,
        )
        return bet


def drop(store: FolioStore, bet_id: str, *, stamp: int = 0) -> Bet:
    """The person's no at the case. A bet whose row cannot be read can be dropped at any
    open stage, the way out of it: it ends ``dropped`` with code ``unreadable``, its damaged
    cells as they were, and nothing it queued is touched (that work, if any, is in the list
    as any other)."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id, unreadable=True)
        if bet.unreadable:
            if bet.stage not in OPEN:
                raise Refused("bet_ended")
            with conn:
                conn.execute(
                    "UPDATE bets SET stage = 'dropped', result = ?, ended_ms = ?,"
                    " updated_ms = ? WHERE id = ?",
                    (json.dumps({"code": "unreadable"}), stamp, stamp, bet.id),
                )
            return _bet_or_refuse(store, bet_id, unreadable=True)
        if bet.stage != "case":
            raise Refused("bet_not_a_case")
        _decided(bet, "drop", stamp)
        return _end(store, bet, "dropped", {"code": "dropped"}, stamp)


def _prototype_ready(store: FolioStore, bet: Bet) -> Run | None:
    """The prototype's run to see, waiting in review; :class:`Refused` when it was merged
    anyway (on GitHub, or by git outside Folio): a merged prototype is no prototype to try
    (``bet_prototype_merged``)."""
    proto = bet.data.get("prototype") or {}
    _proposal, run = _work_run(store, str(proto.get("proposal") or ""))
    if run is not None and run.state == "merged":
        raise Refused("bet_prototype_merged")
    return run if run is not None and run.state == "review" else None


def go_trial(
    store: FolioStore,
    bet_id: str,
    *,
    say: Say,
    in_force: Mapping[str, list[str]] | None = None,
    stamp: int = 0,
) -> tuple[Bet, Run]:
    """The person's go before the trial. From now on its measure is fixed. The charter
    decides once more, on the case as it stands now. The prototype's run ends as stopped in
    the transaction that moves the bet, so the two never part (a follow-up a pass sends it
    afterwards finds it stopped). Returns the bet and that run, whose pull request, thread
    and worktree the caller closes (``bet_steps.close_prototype``)."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        if bet.stage != "prototype":
            raise Refused("bet_not_a_prototype")
        _charter_check(bet.case, in_force, passed=True)
        prototype = _prototype_ready(store, bet)
        if prototype is None:
            raise Refused("bet_prototype_not_ready")
        stop = _stopping(store, prototype, _kept(say, prototype))

        def change(proposal: Proposal) -> None:
            _note_prototype(bet, prototype)
            bet.data["trial"] = {"proposal": proposal.id}
            _decided(bet, "trial", stamp)

        def start(conn: Any, held: Bet, at: int) -> None:
            moved = conn.execute(
                "UPDATE bets SET stage = 'trial', trial_ms = ?, data = ?, updated_ms = ?,"
                " version = version + 1 WHERE id = ? AND trial_ms = 0 AND version = ?",
                (at, json.dumps(held.data, ensure_ascii=False), at, held.id, held.version),
            )
            if moved.rowcount != 1:  # its trial started, or it moved, since it was read
                raise Moved("bet_moved")
            stop(conn)

        _queue(
            store,
            bet,
            "trial",
            title=say("bet.trial_title", title=bet.title),
            why=say("bet.trial_why", switch=bet.case.get("switch", "")),
            prompt=trial_prompt(bet, prototype),
            stamp=stamp,
            change=change,
            writer=start,
        )
        return _bet_or_refuse(store, bet_id), prototype


def shelve(store: FolioStore, bet_id: str, *, say: Say, stamp: int = 0) -> tuple[Bet, Run | None]:
    """The person stops a prototype. The bet keeps the prototype's branch name and what it
    established. A run that waits in review ends as stopped in the transaction that ends the
    bet, and is returned: the caller closes its pull request, thread and worktree
    (``bet_steps.close_prototype``). Refused while the prototype is being built
    (``bet_prototype_running``). A prototype that was merged anyway ends as
    ``prototype_merged``: its change is in the product, which the person takes back in the
    repository."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        if bet.stage != "prototype":
            raise Refused("bet_not_a_prototype")
        proto = bet.data.get("prototype") or {}
        proposal, run = _work_run(store, str(proto.get("proposal") or ""))
        if run is not None and run.state == "building":
            raise Refused("bet_prototype_running")
        if proposal is not None and proposal.state in ("proposed", "queued"):
            store.update_proposal(proposal.id, state="superseded", note=say("bet.shelved_note"))
        seen = run if run is not None and run.state in ("review", "merged") else None
        if seen is not None:
            _note_prototype(bet, seen)
        _decided(bet, "shelve", stamp)
        merged = seen is not None and seen.state == "merged"
        result = _shelved_with(bet, "prototype_merged" if merged else "shelved")
        waiting = seen if seen is not None and seen.state == "review" else None
        stop = _stopping(store, waiting, _kept(say, waiting)) if waiting is not None else None
        return _end(store, bet, "shelved", result, stamp, stop), waiting


def _kept(say: Say, run: Run) -> str:
    """The note of a prototype's run that ends as stopped: its branch stays."""
    return say("journal.prototype_kept", branch=str(run.data.get("branch") or ""))


def _shelved_with(bet: Bet, code: str) -> dict[str, Any]:
    """How a prototype not taken further ends: its branch and what it established."""
    proto = bet.data.get("prototype") or {}
    return {
        "code": code,
        "branch": str(proto.get("branch") or ""),
        "established": str(proto.get("established") or ""),
    }


def _running(proposal: Proposal | None, run: Run | None) -> bool:
    """Is a piece of work being built or waiting in review right now?"""
    if run is not None and run.state in ("building", "review"):
        return True
    return proposal is not None and proposal.state in ("running", "review")


def _merged(proposal: Proposal | None, run: Run | None) -> bool:
    return (proposal is not None and proposal.state == "merged") or (
        run is not None and run.state == "merged"
    )


def end_trial(store: FolioStore, bet_id: str, *, say: Say, stamp: int = 0) -> Bet:
    """The person ends a trial now. One that has not landed stops, as if it had never been
    built (``trial_stopped``); refused while its run is built or waits in review
    (``bet_trial_running``: the person stops or rejects that run there). One that landed
    (whether or not a pass has seen it yet) has its prepared removal queued now, with the
    use counted so far and the day of its trial it was ended on: it ends ``ended``, not
    ``unused``, since its days were not over."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        if bet.stage != "trial":
            raise Refused("bet_not_a_trial")
        trial = bet.data.setdefault("trial", {})
        proposal, run = _work_run(store, str(trial.get("proposal") or ""))
        if run is not None and _merged(proposal, run):
            trial.setdefault("run", run.id)
            if bet.measure.get("kind") == "uses" and trial.get("landed_ms"):
                bet.data["reading"] = {"count": count(bet, None, run) or 0, "at_ms": stamp}
            landed = int(trial.get("landed_ms") or 0) or max(run.updated_ms, bet.trial_ms)
            days = int(bet.measure.get("days") or 0)
            day = max(1, min(days, 1 + max(0, stamp - landed) // DAY_MS))
            _decided(bet, "end", stamp)
            ended = {**_measured(bet), "code": "ended", "day": day}
            _queue_removal(store, bet, run, stamp, say, ended)
            return bet
        if _running(proposal, run):
            raise Refused("bet_trial_running")
        if proposal is not None and proposal.state in ("proposed", "queued"):
            store.update_proposal(proposal.id, state="superseded", note=say("bet.ended_note"))
        _decided(bet, "end", stamp)
        return _end(store, bet, "shelved", {"code": "trial_stopped"}, stamp)


def _unused(bet: Bet) -> dict[str, Any]:
    """A trial whose days are over without its measure reached, with the counts."""
    return {**_measured(bet), "code": "unused"}


def _removed(bet: Bet, run: Run | None) -> dict[str, Any]:
    """How a bet ends once its removal merged, with the counts: ``unused`` when its days
    were over, ``ended`` when the person ended its trial before."""
    measured = dict(bet.data.get("measured") or _unused(bet))
    measured.setdefault("code", "unused")
    return {**measured, "removal_run": run.id if run else ""}


def restore(store: FolioStore, bet_id: str, *, say: Say, stamp: int = 0) -> Bet:
    """The person takes a removal back. Not started yet: it is withdrawn and the bet is kept.
    Merged (whether or not a pass has seen it yet): a restore that reverts its commits is
    queued, unless another bet of the project is past its case (``bet_one_at_a_time``).
    While the removal runs or waits in review, the person stops or rejects that run instead
    (``bet_removal_running``)."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        removal = bet.data.get("removal") or {}
        proposal, run = _work_run(store, str(removal.get("proposal") or ""))
        if bet.stage == "removing":
            if _merged(proposal, run):
                # Merged before a pass saw it: the bet is removed, so the removal is reverted.
                bet.result, bet.ended_ms = _removed(bet, run), stamp
            elif _running(proposal, run):
                raise Refused("bet_removal_running")
            else:
                if proposal is not None and proposal.state in ("proposed", "queued"):
                    note = say("bet.taken_back_note")
                    store.update_proposal(proposal.id, state="superseded", note=note)
                _decided(bet, "restore", stamp)
                measured = dict(bet.data.get("measured") or _unused(bet))
                return _end(store, bet, "kept", {**measured, "code": "removal_withdrawn"}, stamp)
        elif bet.stage == "removed":
            _busy(store, bet)
        else:
            raise Refused("bet_not_removed")
        where = _landed(run) if run is not None else "the removal of this capability"

        def change(proposal: Proposal) -> None:
            bet.data["restore"] = {"proposal": proposal.id}
            bet.data["removed"] = dict(bet.result)
            bet.stage = "restoring"
            _decided(bet, "restore", stamp)

        _queue(
            store,
            bet,
            "restore",
            title=say("bet.restore_title", title=bet.title),
            why=say("bet.restore_why"),
            prompt=(
                f'Undo the removal of the capability "{bet.title}". The removal landed as '
                f"{where}. Revert exactly that change (git revert), so the capability is back "
                f"as its trial left it: behind the switch `{bet.case.get('switch', '')}`, off "
                "by default for everyone but the owner of this repository. Change nothing else."
            ),
            stamp=stamp,
            change=change,
        )
        return bet


def note_use(store: FolioStore, bet_id: str, *, stamp: int = 0) -> Bet:
    """One use of a trial the person reports. Counted only for a measure of ``uses``,
    while the trial's change is landed and its days are not over."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = _bet_or_refuse(store, bet_id)
        trial = bet.data.get("trial") or {}
        landed, deadline = int(trial.get("landed_ms") or 0), int(trial.get("deadline_ms") or 0)
        if bet.stage != "trial" or bet.measure.get("kind") != "uses" or not landed:
            raise Refused("bet_no_trial_running")
        if stamp >= deadline:
            raise Refused("bet_no_trial_running")
        uses = [int(u) for u in bet.data.get("uses", []) if isinstance(u, int)]
        bet.data["uses"] = [*uses, stamp][-MAX_USES:]
        return _save(store, bet, stamp)


# ------------------------------------------------------------------ measuring


def _fresh_refs(project: Project, run: Run) -> list[str]:
    """The default branch the trial merged into, as git can count on it now. On GitHub its
    copy here is fetched first, else it would miss what was pushed since the last run (or,
    right after the merge, not hold the trial's own lines); ``[]`` when that fails."""
    base = str(run.data.get("base") or "")
    if not base:
        return []
    if run.data.get("host") != "github":
        return [f"refs/heads/{base}"]
    fetched = gitcmd.git(
        ["fetch", "--quiet", "origin", base], project.folder, timeout=FETCH_TIMEOUT_S
    )
    if not fetched.ok:
        logger.info("folio: {} not fetched, the trial is read later: {}", base, fetched.tail(200))
        return []
    return [f"refs/remotes/origin/{base}"]


def references(folder: str, refs: Sequence[str], name: str) -> int | None:
    """Lines that name ``name`` in the committed tree of the first ref that resolves, by
    git; ``None`` when git cannot say (nothing is concluded from that)."""
    rev = ""
    for ref in refs:
        rev = gitcmd.out(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], folder)
        if rev:
            break
    if not rev:
        return None
    hit = gitcmd.git(["grep", "-I", "-F", "-c", "-e", name, rev, "--"], folder)
    # git's own answer, "nothing matched", is exit 1 with nothing listed, also beside a
    # warning (Windows warns of a config file it cannot reach); an error is 128 or more.
    if hit.code == 1 and not hit.out.strip():
        return 0
    if not hit.ok:
        return None
    total = 0
    for line in hit.out.splitlines():
        count = line.rsplit(":", 1)[-1]
        if count.isdigit():
            total += int(count)
    return total


def count(bet: Bet, project: Project | None, trial_run: Run | None) -> int | None:
    """The trial's use by its measure so far; ``None`` when it cannot be read now.

    ``uses``: the uses reported between the landing and the end of its days.
    ``references``: the lines that name it now, less those there when it landed.
    """
    trial = bet.data.get("trial") or {}
    landed, deadline = int(trial.get("landed_ms") or 0), int(trial.get("deadline_ms") or 0)
    if not landed:
        return None
    if bet.measure.get("kind") == "uses":
        uses = [int(u) for u in bet.data.get("uses", []) if isinstance(u, int)]
        return sum(1 for u in uses if landed <= u < deadline)
    if project is None or trial_run is None:
        return None
    now = references(project.folder, _fresh_refs(project, trial_run), str(bet.measure["name"]))
    if now is None:
        return None
    return max(0, now - int(trial.get("baseline") or 0))


def _measured(bet: Bet) -> dict[str, Any]:
    reading = bet.data.get("reading") or {}
    return {
        "count": int(reading.get("count") or 0),
        "at_least": int(bet.measure.get("at_least") or 0),
        "days": int(bet.measure.get("days") or 0),
        "kind": str(bet.measure.get("kind") or ""),
    }


# ------------------------------------------------------------------ each pass


def _note_prototype(bet: Bet, run: Run) -> None:
    proto = bet.data.setdefault("prototype", {})
    proto.update(
        ready=True,
        run=run.id,
        branch=str(run.data.get("branch") or ""),
        host="github" if run.data.get("host") == "github" else "local",
        pr=run.data.get("pr") if isinstance(run.data.get("pr"), dict) else None,
        established=" ".join(str(run.data.get("summary") or run.note or "").split())[
            :ESTABLISHED_CHARS
        ],
    )


#: A piece of work the person threw away.
_THROWN_AWAY: Final[tuple[str, ...]] = ("discarded", "superseded")


def _thrown_away(proposal: Proposal | None, run: Run | None) -> bool:
    """The person threw the work away before it came to anything: before it ran, or after
    they stopped its run (a stopped run's work goes back to the list, where it can be
    discarded) while nothing of it is built or waits in review."""
    if proposal is None or proposal.state not in _THROWN_AWAY:
        return False
    return run is None or run.state not in ("building", "review", "merged")


def _advance_prototype(store: FolioStore, bet: Bet, stamp: int) -> bool:
    proto = bet.data.get("prototype") or {}
    proposal, run = _work_run(store, str(proto.get("proposal") or ""))
    if _thrown_away(proposal, run):
        _end(store, bet, "shelved", {"code": "prototype_discarded"}, stamp)
        return True
    if run is None:
        return False
    if run.state == "merged":
        # Merged anyway (on GitHub, or by git outside Folio): no prototype to try. Its
        # change is in the product, which the person takes back in the repository.
        _note_prototype(bet, run)
        _end(store, bet, "shelved", _shelved_with(bet, "prototype_merged"), stamp)
        return True
    if run.state == "review":
        if proto.get("ready") and proto.get("run") == run.id:
            return False
        _note_prototype(bet, run)
        _save(store, bet, stamp)
        return True
    if run.state in ("failed", "declined", "closed"):
        proto.update(
            run=run.id,
            branch=str(run.data.get("branch") or ""),
            established=" ".join((run.note or "").split())[:ESTABLISHED_CHARS],
        )
        bet.data["prototype"] = proto
        result = {
            "code": f"prototype_{run.state}",
            "branch": proto["branch"],
            "established": proto["established"],
        }
        _end(store, bet, "shelved", result, stamp)
        return True
    return False


def _advance_trial(store: FolioStore, bet: Bet, project: Project, stamp: int, say: Say) -> bool:
    trial = bet.data.get("trial") or {}
    proposal, run = _work_run(store, str(trial.get("proposal") or ""))
    if trial.get("landed_ms") and run is not None:
        return _measure_trial(store, bet, run, project, stamp, say)
    if _thrown_away(proposal, run):
        _end(store, bet, "shelved", {"code": "trial_not_built"}, stamp)
        return True
    if run is None:
        return False
    return _land_trial(store, bet, trial, run, project, stamp)


def _land_trial(
    store: FolioStore, bet: Bet, trial: dict[str, Any], run: Run, project: Project, stamp: int
) -> bool:
    """The trial's change merged: its days count from its landing, and a ``references``
    measure reads what was there already."""
    if run.state in ("failed", "declined", "closed"):
        _end(store, bet, "shelved", {"code": "trial_not_built", "run": run.id}, stamp)
        return True
    if run.state != "merged":
        return False
    trial["run"] = run.id
    if bet.measure.get("kind") == "references":
        if _asked_lately(bet, stamp):
            return False
        baseline = references(project.folder, _fresh_refs(project, run), str(bet.measure["name"]))
        bet.data["asked_ms"] = stamp
        if baseline is None:  # git cannot say now: the landing is read again in an hour
            _save(store, bet, stamp)
            return False
        trial["baseline"] = baseline
    # The run's last write is its merge; the go is the earliest a trial can land.
    landed = max(run.updated_ms, bet.trial_ms)
    trial["landed_ms"] = landed
    trial["deadline_ms"] = landed + int(bet.measure["days"]) * DAY_MS
    bet.data["trial"] = trial
    bet.data["reading"] = {"count": 0, "at_ms": stamp}
    _save(store, bet, stamp)
    return True


def _asked_lately(bet: Bet, stamp: int, deadline: int = 0) -> bool:
    """Was git asked about this trial less than :data:`READ_EVERY_MS` ago, so it is not
    asked now? Counted from the last time it was asked, whatever it answered: a fetch or a
    reading that fails waits its hour too. From the trial's end on, its last day is read
    once whenever git was asked before (``deadline``)."""
    last = int(bet.data.get("asked_ms") or 0)
    if not last or (deadline and stamp >= deadline > last):
        return False
    return stamp - last < READ_EVERY_MS


def _measure_trial(
    store: FolioStore, bet: Bet, run: Run, project: Project, stamp: int, say: Say
) -> bool:
    """Kept once its measure is reached; unused at the end of its days, its removal runs."""
    reading = bet.data.get("reading") or {}
    deadline = int(bet.data["trial"]["deadline_ms"])
    by_git = bet.measure.get("kind") == "references"
    if by_git and _asked_lately(bet, stamp, deadline):
        return False
    used = count(bet, project, run)
    if by_git:
        bet.data["asked_ms"] = stamp
    if used is not None:
        bet.data["reading"] = {"count": used, "at_ms": stamp}
        if used >= int(bet.measure["at_least"]):
            _end(store, bet, "kept", {**_measured(bet), "code": "used"}, stamp)
            return True
    if stamp < deadline:
        if (bet.data.get("reading") or {}).get("count") != reading.get("count"):
            _save(store, bet, stamp)
            return True
        if by_git:
            _save(store, bet, stamp)  # the time git was asked, so it is asked once an hour
        return False
    return _trial_over(store, bet, run, used, stamp, say)


def _trial_over(
    store: FolioStore, bet: Bet, run: Run, used: int | None, stamp: int, say: Say
) -> bool:
    """Its days are over and its measure was not reached."""
    if used is None:
        # Its use cannot be read: nothing is concluded from that, and the bet waits (the
        # person can end it). Git is asked again in an hour (``asked_ms``).
        first = not bet.data.get("unreadable")
        bet.data["unreadable"] = stamp
        _save(store, bet, stamp)
        return first
    bet.data.pop("unreadable", None)
    _queue_removal(store, bet, run, stamp, say)
    return True


def _queue_removal(
    store: FolioStore,
    bet: Bet,
    trial_run: Run | None,
    stamp: int,
    say: Say,
    measured: Mapping[str, Any] | None = None,
) -> None:
    """Queue the removal prepared with the case. ``measured``: how the trial ended, the
    counts and its code (``unused`` when its days were over, the default; ``ended`` with the
    ``day`` when the person ended it), kept for the bet's end."""
    measured = dict(measured or _unused(bet))
    if measured.get("code") == "ended":
        why = say(
            "bet.removal_why_ended",
            day=measured["day"],
            days=measured["days"],
            count=measured["count"],
            at_least=measured["at_least"],
        )
    else:
        why = say(
            "bet.removal_why",
            count=measured["count"],
            at_least=measured["at_least"],
            days=measured["days"],
        )
    facts = (
        f"\n\nThe trial landed as {_landed(trial_run)}: that is what to remove."
        if trial_run is not None
        else ""
    )
    tries = int((bet.data.get("removal") or {}).get("tries") or 0)

    def change(proposal: Proposal) -> None:
        bet.data["removal"] = {
            "proposal": proposal.id,
            "tries": tries,
            "trial_run": trial_run.id if trial_run is not None else "",
        }
        bet.data["measured"] = measured
        bet.stage = "removing"

    _queue(
        store,
        bet,
        "removal",
        title=say("bet.removal_title", title=bet.title),
        why=why,
        prompt=str(bet.removal.get("prompt") or "") + facts,
        stamp=stamp,
        change=change,
    )


def _advance_removal(store: FolioStore, bet: Bet, stamp: int, say: Say) -> bool:
    removal = bet.data.get("removal") or {}
    proposal, run = _work_run(store, str(removal.get("proposal") or ""))
    if proposal is None:
        return False
    if _merged(proposal, run):
        _end(store, bet, "removed", _removed(bet, run), stamp)
        return True
    measured = dict(bet.data.get("measured") or _unused(bet))
    if proposal.state in ("rejected", "closed", "discarded"):
        # The person turned the removal down in review: they keep the capability.
        _end(store, bet, "kept", {**measured, "code": "removal_refused"}, stamp)
        return True
    if proposal.state == "failed" and not removal.get("waits"):
        removal["tries"] = int(removal.get("tries") or 0) + 1
        if removal["tries"] < REMOVAL_TRIES:
            trial_id = str(removal.get("trial_run") or "")
            trial_run = store.run(trial_id) if trial_id else None
            _queue_removal(store, bet, trial_run, stamp, say, measured)
            return True
        removal["waits"] = "failed"
    elif proposal.state == "declined" and not removal.get("waits"):
        removal["waits"] = "declined"
    else:
        return False
    _save(store, bet, stamp)
    return True


def _advance_restore(store: FolioStore, bet: Bet, stamp: int) -> bool:
    restoring = bet.data.get("restore") or {}
    proposal, run = _work_run(store, str(restoring.get("proposal") or ""))
    if proposal is None:
        return False
    if _merged(proposal, run):
        removed = dict(bet.data.get("removed") or {})
        _end(store, bet, "kept", {**removed, "code": "restored"}, stamp)
        return True
    if proposal.state in ("failed", "declined", "rejected", "closed", "discarded", "superseded"):
        # The restore did not land: the removal stands, and the person can ask again.
        restoring["ended"] = proposal.state
        bet.data["restore"] = restoring
        bet.stage = "removed"
        bet.result = dict(bet.data.get("removed") or bet.result)
        bet.ended_ms = bet.ended_ms or stamp
        _save(store, bet, stamp)
        return True
    return False


def _advance(store: FolioStore, bet: Bet, project: Project, stamp: int, say: Say) -> bool:
    if bet.stage == "prototype":
        return _advance_prototype(store, bet, stamp)
    if bet.stage == "trial":
        return _advance_trial(store, bet, project, stamp, say)
    if bet.stage == "removing":
        return _advance_removal(store, bet, stamp, say)
    if bet.stage == "restoring":
        return _advance_restore(store, bet, stamp)
    return False


def review(store: FolioStore, project: Project, *, say: Say, stamp: int = 0) -> bool:
    """Blocking: bring one project's bets up to date with their runs. True when one moved.

    Reads the runs the bets queued and, for a trial measured by references, git. Starts
    nothing by itself: the only work it queues is a trial's prepared removal, which the
    person's go before the trial sealed. A bet the person changed while it was read is
    not overwritten: it is read again on the next pass. A bet that cannot be read or
    written is logged and waits; the other bets and the rest of Folio's pass go on.
    """
    stamp = stamp or now_ms()
    moved = False
    try:
        open_bets = bets(store, project.key, stages=PAST_CASE)
    except sqlite3.Error:  # a damaged table: logged, and the rest of the pass goes on
        logger.opt(exception=True).warning("folio: the bets of {} not read", project.key)
        return False
    for bet in open_bets:
        if bet.unreadable:  # left as it is: nothing is concluded from cells that cannot be read
            if bet.id not in _LEFT:
                _LEFT.add(bet.id)
                logger.warning("folio: bet {} cannot be read ({})", bet.id, bet.unreadable)
            continue
        try:
            moved = _advance(store, bet, project, stamp, say) or moved
        except Moved:
            logger.debug("folio: bet {} changed while it was read; read again next pass", bet.id)
        except Refused as exc:  # its work cannot be queued now: the person decides
            logger.info("folio: bet {} waits for the person ({})", bet.id, exc)
        except sqlite3.Error:
            # A guard of the table refused the write: that bet waits, the rest of Folio goes on.
            logger.opt(exception=True).warning("folio: bet {} not written", bet.id)
    return moved


# ------------------------------------------------------------------ Folio's runs


def run_project(proposal: Proposal, project: Project) -> Project:
    """The project as a run of ``proposal`` sees it: a prototype is reviewed and never
    merged, so its run is opened in mode 1 whatever the project's mode."""
    if _a_prototype(proposal) and project.mode != 1:
        return dataclasses.replace(project, mode=1)
    return project


def _a_prototype(proposal: Proposal | None) -> bool:
    return (
        proposal is not None and proposal.source == SOURCE and proposal.kind == KINDS["prototype"]
    )


def never_merges(store: FolioStore, run: Run) -> bool:
    """Blocking. Is ``run`` a bet's prototype, which is never merged?"""
    return _a_prototype(store.proposal(run.proposal))


def refuse_merge(store: FolioStore, run: Run) -> None:
    """Blocking. A prototype is never merged: an approval of its run is refused."""
    if never_merges(store, run):
        raise Refused("bet_prototype_never_merges")


def prototype_pull(store: FolioStore, repo: str, number: int, branch: str = "") -> bool:
    """Blocking, and it reads only: is ``repo#number`` (whose head is ``branch``, when it
    is known) the pull request of a bet's prototype? Such a pull request is never merged,
    wherever the merge is asked for (the IDE's Pull request tab asks here,
    ``code_review_routes``). Every run of every prototype counts, in any state: the pull
    request Folio opened (``pr``), the one its agent opened and Folio adopted (``adopt``),
    and any opened from the run's branch, also before Folio saw it."""
    wanted = repo.casefold()
    for run in store.runs_of(source=SOURCE, kind=KINDS["prototype"]):
        data = run.data
        if str(data.get("repo") or "").casefold() != wanted:
            continue
        pull = data.get("pr")
        shown = _whole(pull.get("number")) if isinstance(pull, dict) else 0
        if number in (shown, _whole(data.get("adopt"))) or (
            branch and data.get("branch") == branch
        ):
            return True
    return False


def own_branch(repo: str, pull: Mapping[str, Any]) -> str:
    """The head branch of a pull request as GitHub has it (``headRefName``), when it lives in
    ``repo`` itself; ``""`` for a fork's, whose branch of the same name is not a run's. The
    IDE asks it of the detail it shows and of the revision it merges alike."""
    head = str((pull.get("headRepository") or {}).get("nameWithOwner") or repo)
    return str(pull.get("headRefName") or "") if head.casefold() == repo.casefold() else ""


def _whole(value: Any) -> int:
    """A number a run's data holds, 0 for anything else (a damaged cell blinds no other run)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def never_merged(store: FolioStore, repo: str, number: int, branch: str = "") -> bool:
    """Blocking: :func:`prototype_pull` for the IDE, which must show and merge every pull
    request whatever Folio's file holds. When Folio cannot read its runs, the IDE goes on as
    if the pull request were none (logged once per kind of failure): a prototype merged that
    way is one merged anyway, and its bet ends ``prototype_merged`` (docs/folio.md)."""
    try:
        return prototype_pull(store, repo, number, branch)
    except Exception as exc:  # noqa: BLE001  # broad-except: Folio's damaged file must never break the IDE
        kind = type(exc).__name__
        if kind not in _UNREAD:
            _UNREAD.add(kind)
            logger.opt(exception=True).warning("folio: prototypes not read for the IDE")
        return False


def watched(store: FolioStore) -> list[Run]:
    """Blocking: the prototypes' runs a step stopped whose end is not seen yet (``watched``):
    each pass looks at every one of them once (``bet_steps.watch``), and at none once its end
    was seen."""
    stopped = store.runs_of(source=SOURCE, kind=KINDS["prototype"], states=("stopped",))
    return [run for run in stopped if run.data.get("watched") is True]


def _merged_at_close(store: FolioStore, run: Run, say: Say, stamp: int = 0) -> None:
    """Blocking. A prototype's run a step stopped was found merged before its end was seen
    closed (at its close, or by a later pass): its bet ends ``prototype_merged``. One that
    went to its trial on it has its trial's work withdrawn, while that has not started; one
    shelved says ``prototype_merged`` instead of ``shelved``, the one change ``folio.db``
    lets an ended bet make. A bet past that point (its trial started, or ended otherwise)
    stays as it is, and that is logged."""
    stamp = stamp or now_ms()
    conn, lock = _db(store)
    with lock:
        bet = next(
            (
                one
                for one in bets(store, run.project)
                if (one.data.get("prototype") or {}).get("proposal") == run.proposal
            ),
            None,
        )
        if bet is None or bet.unreadable:
            logger.warning("folio: prototype run {} merged; its bet cannot be read", run.id)
            return
        result = _shelved_with(bet, "prototype_merged")
        if bet.stage == "shelved" and bet.result.get("code") == "shelved":
            bet.result = result
            _save(store, bet, stamp)
            return
        if bet.stage == "trial":
            trial_work = str((bet.data.get("trial") or {}).get("proposal") or "")
            proposal, trial = _work_run(store, trial_work)
            if trial is None and proposal is not None and proposal.state == "queued":
                store.update_proposal(proposal.id, state="superseded", note=say("bet.shelved_note"))
                _end(store, bet, "shelved", result, stamp)
                return
        logger.warning(
            "folio: bet {}: its prototype merged after the step; it stays {} {}",
            bet.id,
            bet.stage,
            bet.result.get("code", ""),
        )


# ------------------------------------------------------------------ shares


def category(proposal: Proposal) -> str:
    """Which share a proposal's run comes out of: a bet's work, research's (improvement),
    or upkeep (the scouts, issues, everything else)."""
    return _category(proposal.source, proposal.dedupe)


def _category(source: str, dedupe: str) -> str:
    if source == SOURCE:
        return "bets"
    if dedupe.startswith("investigation:"):
        return "improvement"
    return "upkeep"


def _shares_key(project: str) -> str:
    return f"bets.shares.{project}"


def _discovered_key(project: str) -> str:
    return f"bets.discovered.{project}"


def check_shares(raw: Any) -> dict[str, int]:
    """Three whole shares from 0 to 100 that make 100, else :class:`Refused`."""
    if not isinstance(raw, Mapping):
        raise Refused("bet_shares")
    shares: dict[str, int] = {}
    for kind in SHARE_KINDS:
        value = _count_field(raw.get(kind), 0, 100)
        if value is None:
            raise Refused("bet_shares")
        shares[kind] = value
    if sum(shares.values()) != 100:
        raise Refused("bet_shares")
    return shares


def shares(store: FolioStore, project: str) -> dict[str, int]:
    """The person's split of a project's self-started work, :data:`DEFAULT_SHARES` until set."""
    raw = _loads(store.meta(_shares_key(project)), {})
    try:
        return check_shares(raw)
    except Refused:  # none set yet (the usual case), or a damaged one: the default split holds
        return dict(DEFAULT_SHARES)


def set_shares(store: FolioStore, project: str, raw: Any) -> dict[str, int]:
    checked = check_shares(raw)
    store.set_meta(_shares_key(project), json.dumps(checked))
    return checked


def _discoveries(store: FolioStore, project: str, stamp: int) -> list[int]:
    held = _loads(store.meta(_discovered_key(project)), [])
    return [int(t) for t in held if isinstance(t, int) and t >= stamp - SHARE_WINDOW_MS]


def starts(store: FolioStore, project: str, stamp: int) -> Counter[str]:
    """Blocking: self-started work per share over the window: the runs Folio started by
    itself (a proposal nobody sealed) and the discovery rounds it ran. Reads that window's
    runs only, whatever the history holds."""
    counted: Counter[str] = Counter({kind: 0 for kind in SHARE_KINDS})
    for source, dedupe in store.unsealed_since(stamp - SHARE_WINDOW_MS, project=project):
        counted[_category(source, dedupe)] += 1
    counted["bets"] += len(_discoveries(store, project, stamp))
    return counted


def _behind(split: Mapping[str, int], counted: Mapping[str, int], kind: str) -> int:
    """How far a share is behind, in hundredths of a start, if it took the next one."""
    total = sum(counted.values())
    return split[kind] * (total + 1) - 100 * counted[kind]


def within_shares(store: FolioStore, candidates: list[Candidate], stamp: int) -> list[Candidate]:
    """Of the proposals Folio may start by itself, those of the share furthest behind, per
    project. A share of zero starts nothing; a share with nothing to start yields its turn."""
    if not candidates:
        return candidates
    keep: set[int] = set()
    for project in dict.fromkeys(c.project.key for c in candidates):
        own = [c for c in candidates if c.project.key == project]
        split = shares(store, project)
        offered = {category(c.proposal) for c in own}
        open_shares = [k for k in SHARE_KINDS if k in offered and split[k] > 0]
        if not open_shares:
            continue
        if len(open_shares) == 1:  # nothing to weigh: the only share on offer takes the turn
            keep.update(id(c) for c in own if category(c.proposal) == open_shares[0])
            continue
        counted = starts(store, project, stamp)
        best = max(open_shares, key=lambda k: (_behind(split, counted, k), -SHARE_KINDS.index(k)))
        keep.update(id(c) for c in own if category(c.proposal) == best)
    return [c for c in candidates if id(c) in keep]


def may_discover(store: FolioStore, project: str, stamp: int = 0) -> bool:
    """May a discovery round for new capabilities (``opportunities.py``) run now? Never with
    a bets share of zero; otherwise while the bets share is not ahead of its part."""
    stamp = stamp or now_ms()
    split = shares(store, project)
    if split["bets"] <= 0:
        return False
    return _behind(split, starts(store, project, stamp), "bets") > 0


def note_discovery(store: FolioStore, project: str, stamp: int = 0) -> None:
    """A discovery round ran: it counts against the bets share."""
    stamp = stamp or now_ms()
    held = [*_discoveries(store, project, stamp), stamp]
    store.set_meta(_discovered_key(project), json.dumps(held))


def shares_json(store: FolioStore, project: str, stamp: int) -> dict[str, Any]:
    split = shares(store, project)
    counted = starts(store, project, stamp)
    total = sum(counted.values())
    return {
        "shares": split,
        "starts": {kind: counted[kind] for kind in SHARE_KINDS},
        "total": total,
        "days": SHARE_WINDOW_MS // DAY_MS,
        "too_few": total < SHARE_TOO_FEW,
        "needed": SHARE_TOO_FEW,
        "discovery": split["bets"] > 0,
    }


# ------------------------------------------------------------------ the page


def to_json(bet: Bet) -> dict[str, Any]:
    trial = bet.data.get("trial") or {}
    proto = bet.data.get("prototype") or {}
    reading = bet.data.get("reading") or {}
    removal = bet.data.get("removal") or {}
    return {
        "id": bet.id,
        "project": bet.project,
        "unreadable": list(bet.unreadable),
        "opportunity": bet.opportunity,
        "title": bet.title,
        "case": bet.case,
        "measure": bet.measure,
        "measure_fixed": bet.trial_ms > 0,
        "new_place": bet.new_place,
        "stage": bet.stage,
        "removal": {
            "prompt": str(bet.removal.get("prompt") or ""),
            "tries": int(removal.get("tries") or 0),
            "waits": str(removal.get("waits") or ""),
        },
        "prototype": {
            "branch": str(proto.get("branch") or ""),
            "run": str(proto.get("run") or ""),
            "ready": bool(proto.get("ready")),
            "pr": proto.get("pr") if isinstance(proto.get("pr"), dict) else None,
            "established": str(proto.get("established") or ""),
        },
        "trial": {
            "run": str(trial.get("run") or ""),
            "landed_ms": int(trial.get("landed_ms") or 0),
            "deadline_ms": int(trial.get("deadline_ms") or 0),
        },
        # "x of n": the use counted so far, of the use that keeps it.
        "reading": {
            "count": int(reading.get("count") or 0),
            "of": int(bet.measure.get("at_least") or 0),
            "at_ms": int(reading.get("at_ms") or 0),
            "unreadable": bool(bet.data.get("unreadable")),
        },
        "result": bet.result,
        "decisions": list(bet.data.get("decisions") or []),
        "created_ms": bet.created_ms,
        "updated_ms": bet.updated_ms,
        "trial_ms": bet.trial_ms,
        "ended_ms": bet.ended_ms,
    }


def page(store: FolioStore, project: str, stamp: int = 0) -> dict[str, Any]:
    stamp = stamp or now_ms()
    every = bets(store, project)
    return {
        "project": project,
        "bets": [to_json(bet) for bet in every],
        "cases": {"waiting": sum(1 for b in every if b.stage == "case"), "of": MAX_CASES},
        "past_case": {"open": sum(1 for b in every if b.stage in PAST_CASE), "of": MAX_PAST_CASE},
        "shares": shares_json(store, project, stamp),
    }


# ------------------------------------------------------------------ from an opportunity


async def draft(
    store: FolioStore,
    project: Project,
    opportunity: Mapping[str, Any],
    config: Any,
    *,
    in_force: Mapping[str, list[str]] | None = None,
    capabilities: Sequence[str] = (),
    occupied_seats: Callable[[], set[str]] | None = None,
) -> Bet:
    """Turn one opportunity into a case: one model call under the background policy (the
    path research uses), then the same checks as a case a person writes. A case the answer
    cannot fill is refused and nothing is stored."""
    key = str(opportunity.get("id") or "")
    if not key:
        raise Refused("bet_opportunity_unknown")
    raw = await inv.answer(
        config,
        DRAFT,
        {
            "project": project.name,
            "candidate": {
                name: opportunity.get(name)
                for name in ("text", "title", "source", "move")
                if opportunity.get(name)
            },
            "charter": in_force or {},
            "capabilities": list(capabilities)[:40],
        },
        lang_of(config),
        occupied_seats=occupied_seats,
        max_tokens=DRAFT_MAX_TOKENS,
    )
    return await asyncio.to_thread(
        open_case,
        store,
        project.key,
        raw.get("title"),
        raw,
        opportunity=key,
        in_force=in_force,
    )
