"""Folio's choice and goal rules as one policy: values a learner may move, limits it may not.

The thresholds Folio's rules used to hold as constants (the numbers and the order
of the choice, the windows of the record, the rests, the band of a goal's
target) are declared here, each as a :class:`Setting` with the value the app
ships with and its limits. :func:`current` is the one place the rest of Folio
reads them from (:mod:`.choice`, :mod:`.record`, :mod:`.goals`). With nothing
learned it answers :data:`FIXED`, the defaults, and Folio behaves exactly as it
did before (docs/folio.md, "Folio changes its own rules only by measurement").

A changed value is a self-change of the surface ``folio_policy``
(``dodaios/self_change``): versioned, measured, undone and locked like every
other. Its flow, all of it in this file:

1. **A learner proposes one changed value per learning round** (:func:`learn`),
   never more often than :data:`ROUND_MS`, and only while nothing else of this
   surface waits or is on trial (a value the person locked is theirs and does not
   count). It picks the neighbour of the policy in effect that did best on the
   *practice* half of the decisions drawn by lot, and leaves out for
   :data:`SKIP_MS` every value that was turned down or taken back, counted from
   when that happened.
2. **The gate** (:func:`judge`) replays the candidate on the decision log
   (:mod:`.decisions`), on the other half of the decisions drawn by lot, the half
   no learner looked at. Only there was the run picked without any rule, so the
   runs a rule agrees with are a fair sample of what it would start. Per
   decision the candidate scores the run's clean merge when it would have picked
   it, the fixed rule the same, and the difference goes into the sequential test
   of ``dodaios/rsi/sequential.py``. It passes only when the range of the mean
   difference lies above zero, the candidate picks work the fixed rule counts as
   mastered no more often than the fixed rule does (the guardrail), and it is not
   behind the policy in effect on the same decisions. Otherwise it stays a
   candidate and is never applied; one that is clearly worse, games the guardrail
   or waited :data:`WAIT_MS` is declined.
3. **On trial** (:func:`hold`): a passed candidate is applied through the
   registry and judged again on the decisions drawn by lot after it went in,
   twice: against the fixed rule, and against the rules in effect without it, so
   the value is judged by what it adds and an earlier learned value cannot carry
   it. It is kept once the range against the fixed rule lies above zero, or after
   :data:`TRIAL_DECISIONS` such decisions when its runs merged as built more
   often than the fixed rule's; never while it is behind the rules without it.
   It is taken back as soon as it is clearly worse than either or the guardrail
   falls, and after :data:`TRIAL_DECISIONS` decisions that did not show it
   better. A value the person locked is neither kept nor taken back.
4. **After an app update** (:func:`recheck`) every learned value in effect is
   judged again on the gate's half of the whole log, the newest first, each with
   and without itself: taken back when the rules do worse with it.

**The yardstick never moves.** What a run counts as (``record.outcome``, a merge
as built), which decisions were drawn by lot (the lot of :mod:`.choice`, which
reads only what ships), the split, the test and the guardrail's idea of
"mastered" (always :data:`FIXED`'s) are fixed here and in the files the kernel
reads its evidence through. A policy is data: a value per setting, checked
against the limits below by the gate's own check before anything is recorded
(``dodaios/self_change/gate.py``). No setting names what a run is measured
with, and a setting the log cannot measure is refused: nothing could tell
whether a change of it helped. The limits keep every value the log measures
within what it stores of each kind of work (:data:`.decisions.WINDOW`, its newest
10 runs), so a replay never reads further back than the log holds. This file and
the limits in it are kernel paths (``dodaios/self_change/surfaces.py``): no
self-change may edit them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations, permutations
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from dodaios.self_change import SelfChangeRegistry
    from dodaios.self_change.store import Change

    from .choice import Candidate
    from .decisions import Decision
    from .store import FolioStore, Goal

log = logging.getLogger(__name__)

#: The self-change surface (``dodaios.self_change.Surface.FOLIO_POLICY``).
SURFACE: Final[str] = "folio_policy"
#: Who proposes a changed value: the learner of :func:`learn`.
LEARNER: Final[str] = "folio-learner"
#: The file the values learned so far live in, in the data folder.
FILE_NAME: Final[str] = "folio_policy.json"

#: A learning round runs at most this often: about once a day, like the assistant's own
#: round (``dodaios/rsi/night.py``). Slow on purpose: a round proposes one value.
ROUND_MS: Final[int] = 20 * 3_600_000
#: Decisions drawn by lot, with a known end, a half must hold before the gate says anything
#: but "too few", and before the learner proposes: with fewer, one run moves a count by a
#: twentieth or more.
MIN_DECISIONS: Final[int] = 20
#: A candidate the log cannot decide in this long is declined, so the learner can try
#: another; a month is about 25 decisions drawn by lot at Folio's pace.
WAIT_MS: Final[int] = 30 * 86_400_000
#: Decisions drawn by lot after a value went in that settle its trial when the range has
#: not settled it before: kept when it is ahead of the fixed rule and not behind the rules
#: without it, else taken back.
TRIAL_DECISIONS: Final[int] = 30
#: A value the gate declined, or that was taken back (by its trial, by a recheck or by the
#: person), is not proposed again for this long after that happened, and one that waits is
#: not proposed twice: the night learner's skip (``dodaios/rsi/night.py``, ``_SKIP_MS``).
SKIP_MS: Final[int] = 30 * 86_400_000

_DAY_MS: Final[int] = 86_400_000


class PolicyError(ValueError):
    """A value or a policy outside what the limits allow."""


# ------------------------------------------------------------------ the settings


@dataclass(frozen=True, slots=True)
class Setting:
    """One value of the policy: what it ships with and the limits a learner never moves.

    A number has ``low`` and ``high`` (both allowed) and moves by ``step``; an order is
    any arrangement of its default's items, nothing added and nothing left out.
    """

    name: str
    default: int | float | tuple[str, ...]
    low: float = 0
    high: float = 0
    #: ``runs``, ``proposals``, ``days``, ``orders``, ``weight`` or ``order``.
    unit: str = ""
    #: One sentence: what a higher value (or the order) does.
    doc: str = ""
    #: The decision log can show what a change of it does to a choice. A setting it cannot
    #: show is never proposed and a proposal of it is refused: nothing could measure it.
    replayed: bool = False
    #: How far one move of the learner goes: one for a whole number.
    step: float = 1

    @property
    def is_order(self) -> bool:
        return isinstance(self.default, tuple)

    def coerce(self, value: Any) -> int | float | tuple[str, ...]:
        """``value`` as this setting holds it, or :class:`PolicyError`."""
        if isinstance(self.default, tuple):
            if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
                raise PolicyError(f"{self.name} is an order of names, not {value!r}")
            found = tuple(value)
            if sorted(found) != sorted(self.default):
                raise PolicyError(f"{self.name} orders {list(self.default)}, not {list(found)}")
            return found
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise PolicyError(f"{self.name} is a number, not {value!r}")
        if isinstance(self.default, int) and not isinstance(value, int):
            raise PolicyError(f"{self.name} is a whole number, not {value!r}")
        if not math.isfinite(value) or not self.low <= value <= self.high:
            raise PolicyError(f"{self.name} must be {self.low} to {self.high}, not {value}")
        steps = (value - self.low) / self.step
        if abs(steps - round(steps)) > 1e-9:
            raise PolicyError(f"{self.name} moves in steps of {self.step}, not to {value}")
        return int(value) if isinstance(self.default, int) else float(value)

    def neighbours(self, value: Any) -> list[int | float | tuple[str, ...]]:
        """The values one step from ``value`` within the limits: the learner's moves."""
        if isinstance(value, tuple):
            swaps: list[int | float | tuple[str, ...]] = []
            for i in range(len(value) - 1):
                moved = list(value)
                moved[i], moved[i + 1] = moved[i + 1], moved[i]
                swaps.append(tuple(moved))
            return swaps
        moves = (value - self.step, value + self.step)
        return [self.coerce(v) for v in moves if self.low <= v <= self.high]

    def choices(self) -> int:
        """How many values the limits allow."""
        if isinstance(self.default, tuple):
            return len(list(permutations(self.default)))
        return round((self.high - self.low) / self.step) + 1


#: Every setting, with the value Folio's rules had as a constant and the limits. The
#: windows the decision log replays stay within the newest 10 runs it keeps of a kind of
#: work: "mastered" and "losing ground" read twice the mastered span, the progress twice its
#: span.
SETTINGS: Final[tuple[Setting, ...]] = (
    # ---- the choice of the next run (choice.py)
    Setting(
        "choice.standings",
        ("new", "losing", "due", "learning", "mastered", "flat"),
        unit="order",
        doc="Which standing of a kind of work starts first: new, losing ground, due again, "
        "still being learned, mastered, flat.",
        replayed=True,
    ),
    Setting(
        "choice.sources",
        ("issue", "scout", "signal", "idea"),
        unit="order",
        doc="Among equal kinds of work, whose proposal starts first.",
        replayed=True,
    ),
    Setting(
        "choice.try_first",
        2,
        2,
        5,
        "runs",
        "How often every kind of work is tried before any is preferred to another.",
        replayed=True,
    ),
    Setting(
        "choice.flat_after",
        10,
        6,
        20,
        "runs",
        "From how many runs on a kind of work must show a change to stay one to learn from.",
        replayed=True,
    ),
    Setting(
        "choice.flat_gain",
        2,
        1,
        4,
        "runs",
        "The change in clean merges it must show, up or down.",
        replayed=True,
    ),
    Setting(
        "choice.look_again_days",
        12,
        4,
        30,
        "days",
        "After how many days without a run mastered work is looked at again.",
        replayed=True,
    ),
    Setting(
        "choice.wait_weight",
        0.5,
        0.25,
        2.0,
        "weight",
        "How much weight work still being learned gains for every such wait.",
        replayed=True,
        step=0.25,
    ),
    Setting(
        "choice.doubt",
        1.0,
        0.5,
        2.0,
        "weight",
        "How much weight few runs give work still being learned.",
        replayed=True,
        step=0.25,
    ),
    # ---- the record (record.py)
    Setting(
        "cell.mastered_span",
        5,
        3,
        5,
        "runs",
        "Over how many of its last settled runs a kind of work is called mastered.",
        replayed=True,
    ),
    Setting(
        "cell.mastered_clean",
        4,
        2,
        5,
        "runs",
        "How many of those must have merged as built.",
        replayed=True,
    ),
    Setting(
        "cell.progress_span",
        4,
        2,
        5,
        "runs",
        "How many newest runs learning progress compares with as many before.",
        replayed=True,
    ),
    Setting(
        "cell.rest_after",
        6,
        3,
        10,
        "runs",
        "How many runs in a row without a clean merge rest a kind of work.",
    ),
    Setting(
        "rest.after",
        3,
        2,
        6,
        "proposals",
        "How many unwanted proposals in a row rest a source.",
    ),
    Setting("rest.days", 14, 3, 30, "days", "How long a source or a kind of work rests."),
    # ---- the goals Folio sets itself (goals.py)
    Setting(
        "goal.source_look",
        4,
        3,
        10,
        "proposals",
        "How many of a source's last decided proposals open a goal.",
    ),
    Setting(
        "goal.source_open_at",
        2,
        1,
        10,
        "proposals",
        "How many of those unwanted open a goal to propose better work.",
    ),
    Setting(
        "goal.source_target",
        1,
        0,
        9,
        "proposals",
        "How many unwanted proposals the goal allows at most.",
    ),
    Setting(
        "goal.source_span",
        4,
        3,
        10,
        "proposals",
        "Over how many next proposals that goal is counted.",
    ),
    Setting(
        "goal.nudges_look",
        5,
        3,
        10,
        "runs",
        "Over how many last runs the follow-up orders are counted.",
    ),
    Setting(
        "goal.nudges_open_above",
        2,
        1,
        8,
        "orders",
        "The median of follow-up orders above which a goal opens.",
    ),
    Setting(
        "goal.nudges_target",
        1,
        0,
        7,
        "orders",
        "The median of follow-up orders the goal asks for at most.",
    ),
    Setting(
        "goal.nudges_span",
        5,
        3,
        10,
        "runs",
        "Over how many next runs that goal is counted.",
    ),
)
INDEX: Final[dict[str, Setting]] = {setting.name: setting for setting in SETTINGS}


def _limits(values: Mapping[str, Any]) -> list[str]:
    """What breaks the limits between values (each value is within its own already).

    A kind of work is mastered only when more than half of its window merged as built; a
    flat kind of work must be able to show the change it is asked for within the span its
    progress compares; and a goal always asks for better than what opened it: otherwise a
    policy could make a goal "met" by moving its band instead of by doing better.
    """
    broken: list[str] = []
    span, clean = values["cell.mastered_span"], values["cell.mastered_clean"]
    if not span < 2 * clean <= 2 * span:
        broken.append(f"mastered needs more than half of {span} runs and at most all: {clean}")
    if values["choice.flat_gain"] > values["cell.progress_span"]:
        broken.append(
            f"a change of {values['choice.flat_gain']} cannot show among "
            f"{values['cell.progress_span']} runs"
        )
    look, opened = values["goal.source_look"], values["goal.source_open_at"]
    if opened > look:
        broken.append(f"a source goal opens at {opened} of {look} looked at")
    target, window = values["goal.source_target"], values["goal.source_span"]
    if not target * look < opened * window:
        broken.append(
            f"a source goal must ask for fewer than opened it: {target} of {window} "
            f"against {opened} of {look}"
        )
    if not values["goal.nudges_target"] < values["goal.nudges_open_above"]:
        broken.append("a follow-up goal must ask for a lower median than opened it")
    return broken


# ------------------------------------------------------------------ the policy


@dataclass(frozen=True, slots=True)
class Policy:
    """A value for every setting, within the limits. Build one with :meth:`of`."""

    values: tuple[tuple[str, Any], ...]
    _index: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @classmethod
    def of(cls, values: Mapping[str, Any] | None = None) -> Policy:
        """The defaults with ``values`` in their place; :class:`PolicyError` outside the limits."""
        merged: dict[str, Any] = {s.name: s.default for s in SETTINGS}
        for name, value in (values or {}).items():
            setting = INDEX.get(name)
            if setting is None:
                raise PolicyError(f"no setting is called {name!r}")
            merged[name] = setting.coerce(value)
        broken = _limits(merged)
        if broken:
            raise PolicyError("; ".join(broken))
        return cls(tuple(sorted(merged.items())), merged)

    def __getitem__(self, name: str) -> Any:
        return self._index[name]

    def get(self, name: str) -> Any:
        return self._index[name]

    def changed(self) -> dict[str, Any]:
        """The settings whose value is not the default."""
        return {name: value for name, value in self.values if value != INDEX[name].default}

    def with_value(self, name: str, value: Any) -> Policy:
        return Policy.of({**self.changed(), name: value})

    def fingerprint(self, app: str = "") -> str:
        """Names the policy (and the app version) a measurement was made against."""
        text = json.dumps([[k, list(v) if isinstance(v, tuple) else v] for k, v in self.values])
        return hashlib.sha256(f"{app}\n{text}".encode()).hexdigest()[:16]

    # ---- what the rules read besides the plain values

    def source_rank(self, source: str) -> int:
        """Where ``source`` stands in ``choice.sources``; a source it does not name last."""
        order = tuple(self["choice.sources"])
        return order.index(source) if source in order else 9

    @property
    def rest_ms(self) -> int:
        return int(self["rest.days"]) * _DAY_MS

    @property
    def look_again_ms(self) -> int:
        return int(self["choice.look_again_days"]) * _DAY_MS


#: The fixed rule: Folio's rules as the app ships them. The yardstick compares with it.
FIXED: Final[Policy] = Policy.of()


def default(name: str) -> Any:
    """The value ``name`` ships with."""
    return INDEX[name].default


def text_for(name: str, value: Any) -> str:
    """The canonical text the registry stores for ``value`` of ``name``."""
    setting = INDEX.get(name)
    if setting is None:
        raise PolicyError(f"no setting is called {name!r}")
    held = setting.coerce(value)
    data = {"base": _plain(setting.default), "value": _plain(held)}
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def value_of(text: str | None) -> Any:
    """The value a stored text holds (an order as a tuple), or :class:`PolicyError`."""
    try:
        data = json.loads(text or "")
        value = data["value"]
    except (ValueError, KeyError, TypeError) as exc:
        raise PolicyError("a policy value is JSON with a 'value'") from exc
    return tuple(value) if isinstance(value, list) else value


def check(name: str, text: str | None) -> Policy | None:
    """The gate's check of one proposed value: ``None`` for a removal, else the policy in
    effect with it in place. :class:`PolicyError` for anything the limits refuse, for an
    unknown name, and for a setting the decision log cannot measure.

    The limits between values are checked against the policy in effect, the one the value
    would join, the same as the learner (:func:`propose`) and the round (:func:`_decide`):
    a value one step from the policy in effect is never refused here only because the
    shipped defaults could not stand beside it.
    """
    setting = INDEX.get(name)
    if setting is None:
        raise PolicyError(f"no setting is called {name!r}: a policy cannot name anything else")
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise PolicyError("a policy value is JSON") from exc
    if not isinstance(data, dict) or set(data) != {"base", "value"}:
        raise PolicyError("a policy value holds its 'value' and its 'base', and nothing else")
    if not setting.replayed:
        raise PolicyError(
            f"nothing can measure a change of {name}: the decision log cannot show what it does"
        )
    return current().with_value(name, value_of(text))


# ------------------------------------------------------------------ the store


@dataclass(frozen=True, slots=True)
class Entry:
    """One learned value and what it means in this version of the app."""

    name: str
    value: Any
    #: ``live`` (in effect) or ``dormant`` (no effect, with ``why``).
    status: str
    why: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": _plain(self.value),
            "status": self.status,
            "why": self.why,
        }


class PolicyStore:
    """Where the registry writes learned values; the self-change handler of ``folio_policy``.

    One small JSON file of ``{name: text}``, written whole through a temporary file. Only
    the registry writes it; :func:`current` reads it, again when it changed on disk.
    """

    #: How often :meth:`policy` looks whether another process rewrote the file.
    LOOK_EVERY_S: Final[float] = 1.0

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._stamp: tuple[int, int] | None = None
        self._looked = 0.0
        self._texts: dict[str, str] = {}
        self._entries: list[Entry] = []
        self._policy = FIXED
        self._load()

    def _disk(self) -> tuple[int, int] | None:
        try:
            found = self.path.stat()
        except FileNotFoundError:  # nothing learned yet: the defaults apply
            return None
        return (found.st_mtime_ns, found.st_size)

    def _load(self) -> None:
        stamp = self._disk()
        texts: dict[str, str] = {}
        if stamp is not None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # A damaged file costs the learned values, never the start: the defaults apply.
                log.warning("folio policy: %s cannot be read; the defaults apply", self.path)
                raw = {}
            if isinstance(raw, dict):
                texts = {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}
        entries, policy = _effect(texts)
        with self._lock:
            self._texts, self._entries, self._policy, self._stamp = texts, entries, policy, stamp

    def policy(self) -> Policy:
        """The policy in effect; read again when the file changed on disk."""
        now = time.monotonic()
        if now - self._looked >= self.LOOK_EVERY_S:
            self._looked = now
            if self._disk() != self._stamp:
                self._load()
        return self._policy

    def entries(self) -> list[Entry]:
        with self._lock:
            return list(self._entries)

    # ---- the handler protocol of the registry

    def knows(self, target: str) -> bool:
        return target in INDEX

    def lock_key(self, target: str) -> str:
        return target

    def read(self, target: str) -> str | None:
        with self._lock:
            return self._texts.get(target)

    def write(self, target: str, text: str | None) -> None:
        """Store ``text`` for ``target`` or remove it. Only its shape is checked: whether it
        has an effect is decided on reading, so a rollback always restores the exact text."""
        if text is not None:
            value_of(text)
        with self._lock:
            texts = dict(self._texts)
            if text is None:
                texts.pop(target, None)
            else:
                texts[target] = text
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.tmp")
            tmp.write_text(json.dumps(texts, sort_keys=True, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        self._load()


def _effect(texts: Mapping[str, str]) -> tuple[list[Entry], Policy]:
    """What the stored texts mean today: an entry each, and the policy they make.

    An entry whose name this version does not know, whose value is outside today's limits
    or that cannot stand beside the others rests (``dormant``) and has no effect. Values
    are first taken together, since two of them may only stand beside each other (a
    longer window with more clean runs); only when the whole set breaks a limit between
    values are they taken one by one, as many kept as fit beside each other.
    """
    entries: dict[str, Entry] = {}
    found: dict[str, Any] = {}
    for name in sorted(texts):
        try:
            value = value_of(texts[name])
        except PolicyError as exc:  # rests; the page shows why
            entries[name] = Entry(name, None, "dormant", str(exc))
            continue
        setting = INDEX.get(name)
        if setting is None:
            entries[name] = Entry(name, value, "dormant", "this version has no such setting")
            continue
        try:
            found[name] = setting.coerce(value)
        except PolicyError as exc:  # outside today's limits: rests, the page says why
            entries[name] = Entry(name, value, "dormant", str(exc))
    try:
        Policy.of(found)
        held = dict(found)
    except PolicyError:  # the set breaks a limit between values: keep the most that fit
        held = _fitting(found, entries)
    for name, value in held.items():
        entries[name] = Entry(name, value, "live")
    return [entries[name] for name in sorted(entries)], Policy.of(held)


def _fitting(values: Mapping[str, Any], entries: dict[str, Entry]) -> dict[str, Any]:
    """The most values that stand beside each other: as few as possible are left out, the
    first by name among equals. Each one left out rests (an entry in ``entries`` with why).
    """
    names = sorted(values)
    for left_out in range(1, len(names) + 1):
        for dropped in combinations(names, left_out):
            held = {name: values[name] for name in names if name not in dropped}
            try:
                Policy.of(held)
            except PolicyError:  # these still break a limit: try leaving out others
                continue
            for name in dropped:
                try:
                    Policy.of({**held, name: values[name]})
                except PolicyError as exc:  # cannot stand beside the others: rests, says why
                    entries[name] = Entry(name, values[name], "dormant", str(exc))
            return held
    return {}


_store: PolicyStore | None = None
_stores: dict[str, PolicyStore] = {}
_stores_lock = threading.Lock()


def install(data_dir: Path | str | None) -> PolicyStore | None:
    """Make the store of ``data_dir`` the one :func:`current` reads (``None``: the defaults).

    The same folder gives the same store, so the registry's handler and Folio read one.
    """
    global _store
    if data_dir is None:
        _store = None
        return None
    path = str(Path(data_dir) / FILE_NAME)
    with _stores_lock:
        found = _stores.get(path)
        if found is None:
            found = _stores[path] = PolicyStore(path)
    _store = found
    return found


def installed() -> PolicyStore | None:
    return _store


def release(store: PolicyStore) -> None:
    """Forget a store (a test). The app never releases its own."""
    global _store
    with _stores_lock:
        for path, found in list(_stores.items()):
            if found is store:
                del _stores[path]
    if _store is store:
        _store = None


def current() -> Policy:
    """The policy in effect: what was learned and kept, else the fixed rule. Cheap."""
    store = _store
    return store.policy() if store is not None else FIXED


# ------------------------------------------------------------------ the yardstick


def split_of(run: str) -> str:
    """Which half of the decisions drawn by lot a run's decision belongs to: ``practice``
    (the learner's) or ``gate`` (the gate's). Fixed by the run's id, never by how it ended."""
    return "gate" if hashlib.sha256(run.encode()).digest()[0] & 1 else "practice"


def _half(decisions: Iterable[Decision], half: str) -> list[Decision]:
    return [d for d in decisions if split_of(d.run) == half]


@dataclass(frozen=True, slots=True)
class _Seen:
    """One decision drawn by lot as a rule is given it, rebuilt once for every rule."""

    decision: Decision
    candidates: tuple[Candidate, ...]
    goals: tuple[Goal, ...]
    #: The proposals whose kind of work the fixed rule counts as mastered.
    mastered: frozenset[str]


def _seen(decisions: Iterable[Decision]) -> list[_Seen]:
    """The decisions drawn by lot, oldest first, each rebuilt as the rule was given it."""
    out: list[_Seen] = []
    for decision in sorted(decisions, key=lambda d: d.n):
        if not decision.lot:
            continue
        candidates = tuple(decision.candidates())
        mastered = frozenset(
            c.proposal.id for c in candidates if c.cell is not None and c.cell.mastered_by(FIXED)
        )
        out.append(_Seen(decision, candidates, tuple(decision.open_goals()), mastered))
    return out


def _picks(rules: Policy, seen: Sequence[_Seen]) -> list[str | None]:
    """The proposal ``rules`` would have started at each decision, choosing without a lot:
    the lot drawn there is what is measured, so a rule that could draw it again would
    agree with every draw (:func:`.decisions.replay`)."""
    from .choice import choose

    out: list[str | None] = []
    for one in seen:
        chosen = choose(
            list(one.candidates),
            goals=one.goals,
            now=one.decision.at_ms,
            seed=None,
            rules=rules,
        )
        out.append(chosen.proposal.id if chosen is not None else None)
    return out


def pick(rules: Policy, decision: Decision) -> str | None:
    """The proposal ``rules`` would have started at ``decision``, choosing without a lot."""
    seen = _seen([replace(decision, lot=True)])
    return _picks(rules, seen)[0]


@dataclass(slots=True)
class Tally:
    """A rule against a reference rule on the same decisions drawn by lot, in counts."""

    #: Decisions drawn by lot whose run has a known end.
    decisions: int = 0
    rule_agree: int = 0
    rule_clean: int = 0
    reference_agree: int = 0
    reference_clean: int = 0
    #: Decisions drawn by lot (also those whose run has not ended) and how often each rule
    #: would have started work the fixed rule counts as mastered: the guardrail.
    looked: int = 0
    rule_mastered: int = 0
    reference_mastered: int = 0
    differences: list[float] = field(default_factory=list)
    #: The run of each difference, in the same order: it fixes the order the test reads them.
    runs: list[str] = field(default_factory=list)

    @property
    def guard_fell(self) -> bool:
        return self.rule_mastered > self.reference_mastered

    @property
    def behind(self) -> bool:
        """The rule's runs ended clean less often than the reference's."""
        return self.rule_clean < self.reference_clean

    def public(self) -> dict[str, Any]:
        return {
            "decisions": self.decisions,
            "learned": {"agree": self.rule_agree, "clean": self.rule_clean},
            "fixed": {"agree": self.reference_agree, "clean": self.reference_clean},
            "mastered": {
                "learned": self.rule_mastered,
                "fixed": self.reference_mastered,
                "of": self.looked,
            },
            "need": MIN_DECISIONS,
            "too_few": self.decisions < MIN_DECISIONS,
        }


def _tally(
    seen: Sequence[_Seen], mine: Sequence[str | None], theirs: Sequence[str | None]
) -> Tally:
    """Count ``mine`` (a rule's picks) against ``theirs`` (the reference's) on ``seen``.

    Per decision with a known end: a rule scores 1 when it would have started the run that
    was started and that run merged as built, and the difference of the two scores goes
    into the test.
    """
    from . import record

    tally = Tally()
    for one, rule, reference in zip(seen, mine, theirs, strict=True):
        decision = one.decision
        tally.looked += 1
        tally.rule_mastered += int(rule in one.mastered)
        tally.reference_mastered += int(reference in one.mastered)
        if decision.outcome not in record.OUTCOMES:
            continue
        clean = int(decision.outcome == "clean")
        agree, agreed = int(rule == decision.proposal), int(reference == decision.proposal)
        tally.decisions += 1
        tally.rule_agree += agree
        tally.reference_agree += agreed
        tally.rule_clean += agree * clean
        tally.reference_clean += agreed * clean
        tally.differences.append(float(agree * clean - agreed * clean))
        tally.runs.append(decision.run)
    return tally


def compare(rule: Policy, reference: Policy, decisions: Iterable[Decision]) -> Tally:
    """Replay both rules on the decisions drawn by lot, oldest first (:func:`_tally`). Only
    the start drawn by lot was picked without any rule, so only there is the run a rule
    agrees with a fair sample of what that rule starts."""
    seen = _seen(decisions)
    return _tally(seen, _picks(rule, seen), _picks(reference, seen))


def _ordered(tally: Tally) -> list[float]:
    """The differences in the order the test reads them: shuffled by a hash of the run ids.

    ``dodaios/rsi/sequential.py`` asks for an order that does not depend on how the runs
    ended. Time order would let a rule that was better once and is worse now keep a range
    from its good days; the hash gives the same log the same range every time.
    """
    order = sorted(
        range(len(tally.differences)), key=lambda i: hashlib.sha256(tally.runs[i].encode()).digest()
    )
    return [tally.differences[i] for i in order]


def _range(differences: Sequence[float]) -> tuple[float, float, float]:
    """The mean of ``differences`` and its range by the kernel's sequential test. A range
    that came apart (the lower bound above the upper) says the decisions disagree: nothing
    is certain."""
    from dodaios.rsi.sequential import interval_of

    found = interval_of(differences)
    if found.low > found.high:
        return found.mean, -1.0, 1.0
    return found.mean, found.low, found.high


def _interval(tally: Tally) -> tuple[float, float, float]:
    """The mean difference of ``tally`` and its range (:func:`_ordered`, :func:`_range`)."""
    return _range(_ordered(tally))


@dataclass(frozen=True, slots=True)
class Evidence:
    """What the gate found about one value: the record the registry acts on and keeps.

    The shape of ``dodaios.rsi.gate.evidence.Evidence`` (``verdict``, ``accepted``,
    ``baseline``, ``reason``, ``public``), with the counts behind it.
    """

    #: ``accept``, ``reject``, ``undecided`` (``dodaios.rsi.gate.evidence.Verdict``).
    verdict: Any
    reason: str
    #: Names the policy in effect and the app version the measurement was made against.
    baseline: str
    #: ``gate`` (a candidate), ``trial`` (on trial), ``recheck`` (after an app update).
    split: str
    tally: Tally
    low: float = -1.0
    high: float = 1.0
    mean: float = 0.0
    app: str = ""
    #: The newest decision the measurement saw: a trial counts only what came after it.
    log_n: int = 0
    #: When the round that acted on it ran (its own clock): how long a value turned down or
    #: taken back is left out of the learner's proposals is counted from here.
    at_ms: int = 0

    @property
    def accepted(self) -> bool:
        return str(self.verdict) == "accept"

    def public(self) -> dict[str, Any]:
        return {
            "verdict": str(self.verdict),
            "reason": self.reason,
            "baseline": self.baseline,
            "split": self.split,
            "app": self.app,
            "log_n": self.log_n,
            "at_ms": self.at_ms,
            "target": {
                "domain": "folio",
                "diff": round(self.mean, 4),
                "low": round(self.low, 4),
                "high": round(self.high, 4),
                "n": self.tally.decisions,
                "cost_diff": 0.0,
            },
            "others": [],
            "counts": self.tally.public(),
        }


def _verdict(name: str) -> Any:
    from dodaios.rsi.gate.evidence import Verdict

    return Verdict(name)


def _found(
    verdict: str,
    reason: str,
    *,
    baseline: Policy,
    split: str,
    tally: Tally,
    ranged: tuple[float, float, float],
    app: str,
    decisions: Sequence[Decision],
) -> Evidence:
    mean, low, high = ranged
    newest = max((d.n for d in decisions), default=0)
    return Evidence(
        _verdict(verdict),
        reason,
        baseline.fingerprint(app),
        split,
        tally,
        low,
        high,
        mean,
        app,
        newest,
    )


def judge(
    candidate: Policy,
    decisions: Sequence[Decision],
    *,
    in_effect: Policy = FIXED,
    app: str = "",
) -> Evidence:
    """The gate: the candidate against the fixed rule on the gate's half of the decisions
    drawn by lot.

    ``accept`` only when at least :data:`MIN_DECISIONS` of them ended, the range of the mean
    difference lies above zero, the guardrail holds and the candidate is not behind the
    policy in effect on the same decisions; ``reject`` when it is clearly worse or the
    guardrail fell; else ``undecided``.
    """
    pool = _half(decisions, "gate")
    seen = _seen(pool)
    fixed = _picks(FIXED, seen)
    picked = _picks(candidate, seen)
    tally = _tally(seen, picked, fixed)
    ranged = _interval(tally)
    _mean, low, high = ranged

    def found(verdict: str, reason: str) -> Evidence:
        return _found(
            verdict,
            reason,
            baseline=in_effect,
            split="gate",
            tally=tally,
            ranged=ranged,
            app=app,
            decisions=decisions,
        )

    if tally.guard_fell:
        return found(
            "reject",
            f"it would start work the fixed rule counts as mastered {tally.rule_mastered} "
            f"times of {tally.looked}, the fixed rule {tally.reference_mastered}",
        )
    if high < 0.0:
        return found("reject", "its runs ended clean less often than the fixed rule's")
    if tally.decisions < MIN_DECISIONS:
        return found(
            "undecided", f"too few runs drawn by lot: {tally.decisions} of {MIN_DECISIONS}"
        )
    if low <= 0.0:
        return found("undecided", "not certain yet: the range includes zero")
    if in_effect != FIXED and _tally(seen, picked, _picks(in_effect, seen)).behind:
        return found("undecided", "behind the policy in effect on the same decisions")
    return found(
        "accept",
        f"its runs ended clean {tally.rule_clean} times of {tally.rule_agree}, the fixed "
        f"rule's {tally.reference_clean} of {tally.reference_agree}",
    )


def hold(
    candidate: Policy,
    since: Sequence[Decision],
    *,
    without: Policy = FIXED,
    app: str = "",
) -> Evidence:
    """A value on trial, on the decisions drawn by lot since it went in (no learner saw
    them, so all count): ``accept`` keeps it, ``reject`` takes it back, ``undecided`` waits.

    ``candidate`` is the policy in effect, ``without`` the same with the value on trial
    taken out (the fixed rule when it is the only learned value). The value is judged
    twice, against the fixed rule (the yardstick) and against the rules without it, so it
    is judged by what it adds: a value an earlier learned value carries ahead of the fixed
    rule is still taken back when the rules do worse with it than without it.
    """
    seen = _seen(since)
    picked = _picks(candidate, seen)
    tally = _tally(seen, picked, _picks(FIXED, seen))
    alone = _tally(seen, picked, _picks(without, seen)) if without != FIXED else tally
    ranged = _interval(tally)
    _mean, low, high = ranged

    def found(verdict: str, reason: str) -> Evidence:
        return _found(
            verdict,
            reason,
            baseline=candidate,
            split="trial",
            tally=tally,
            ranged=ranged,
            app=app,
            decisions=since,
        )

    if tally.guard_fell:
        return found("reject", "on new decisions it would start mastered work more often")
    if high < 0.0:
        return found("reject", "on new decisions its runs ended clean less often")
    if alone is not tally and _interval(alone)[2] < 0.0:
        return found(
            "reject",
            f"on new decisions the rules without it did better: clean {alone.reference_clean} "
            f"times, with it {alone.rule_clean}",
        )
    if low > 0.0 and not alone.behind:
        return found("accept", "held on new decisions: the range lies above zero")
    if tally.decisions < TRIAL_DECISIONS:
        return found("undecided", f"on trial: {tally.decisions} of {TRIAL_DECISIONS} new decisions")
    if alone.behind:
        return found(
            "reject",
            f"did not hold on {tally.decisions} new decisions: the rules without it ended "
            f"clean {alone.reference_clean} times, with it {alone.rule_clean}",
        )
    if tally.rule_clean > tally.reference_clean:
        return found(
            "accept",
            f"held on {tally.decisions} new decisions: clean {tally.rule_clean} times, "
            f"the fixed rule's {tally.reference_clean}",
        )
    return found(
        "reject",
        f"did not hold on {tally.decisions} new decisions: clean {tally.rule_clean} times, "
        f"the fixed rule's {tally.reference_clean}",
    )


def recheck(
    candidate: Policy,
    decisions: Sequence[Decision],
    *,
    without: Policy = FIXED,
    app: str = "",
) -> Evidence:
    """One learned value in effect, judged again after an app update on the gate's half of
    the whole log: ``reject`` takes it back, ``accept`` keeps it. A recheck only ever takes
    back.

    ``candidate`` is the policy in effect, ``without`` the same with the value taken out.
    The value is taken back when the rules with it start work the fixed rule counts as
    mastered more often than without it and more often than the fixed rule (the
    guardrail), when they end clean clearly less often than without it, or when the rules
    in effect are now clearly behind the fixed rule and the value does not help them.
    Judged value by value, the newest first (:func:`_check_in_effect`), so a good older
    value is never taken back for a newer one that hurts.
    """
    seen = _seen(_half(decisions, "gate"))
    picked = _picks(candidate, seen)
    tally = _tally(seen, picked, _picks(FIXED, seen))
    alone = _tally(seen, picked, _picks(without, seen)) if without != FIXED else tally
    ranged = _interval(tally)

    def found(verdict: str, reason: str) -> Evidence:
        return _found(
            verdict,
            reason,
            baseline=candidate,
            split="recheck",
            tally=tally,
            ranged=ranged,
            app=app,
            decisions=decisions,
        )

    if tally.guard_fell and alone.guard_fell:
        return found(
            "reject",
            f"with it the rules would start work the fixed rule counts as mastered "
            f"{alone.rule_mastered} times of {alone.looked}, without it {alone.reference_mastered}",
        )
    if _interval(alone)[2] < 0.0:
        return found(
            "reject",
            f"the rules ended clean less often with it: {alone.rule_clean} times, without it "
            f"{alone.reference_clean}",
        )
    if ranged[2] < 0.0 and not alone.rule_clean > alone.reference_clean:
        return found(
            "reject",
            "the rules in effect ended clean less often than the fixed rule's, and it does "
            "not help them",
        )
    return found(
        "accept",
        f"still holds on {tally.decisions} decisions drawn by lot: clean {tally.rule_clean} "
        f"times, the fixed rule's {tally.reference_clean}",
    )


def refused(reason: str, *, in_effect: Policy, app: str, split: str = "gate") -> Evidence:
    """Evidence that turns a value down without a measurement (it cannot be built)."""
    return Evidence(_verdict("reject"), reason, in_effect.fingerprint(app), split, Tally(), app=app)


# ------------------------------------------------------------------ the round


def _surface() -> Any:
    from dodaios.self_change import Surface

    return Surface(SURFACE)


def _ours(registry: SelfChangeRegistry, states: tuple[Any, ...]) -> list[Change]:
    """This surface's changes in ``states``, the oldest first."""
    surface = _surface()
    return sorted(
        (c for c in registry.store.list(states=states, limit=2000) if c.surface is surface),
        key=lambda c: c.seq,
    )


def _placed(in_effect: Policy, target: str, text: str | None) -> Policy | None:
    """``in_effect`` with ``target`` set to what ``text`` holds (``None``: the default);
    ``None`` when that does not fit the limits."""
    try:
        if text is None:
            changed = in_effect.changed()
            changed.pop(target, None)
            return Policy.of(changed)
        return in_effect.with_value(target, value_of(text))
    except PolicyError:  # the caller says why ("does not fit the policy")
        return None


def _resting(change: Change) -> str:
    """Why the value of ``change`` has no effect in this version, ``""`` when it has one."""
    store = installed()
    for entry in store.entries() if store is not None else ():
        if entry.name == change.target and entry.status == "dormant":
            return entry.why
    return ""


def _since(change_id: str, registry: SelfChangeRegistry) -> int:
    """The newest decision the measurement that let ``change_id`` in had seen."""
    for row in reversed(registry.store.evidence(change_id)):
        found = row.get("evidence") or {}
        if row.get("step") == "admit" and isinstance(found, dict):
            return int(found.get("log_n") or 0)
    return 0


def _report(change: Change, step: str, evidence: Evidence, outcome: str) -> dict[str, Any]:
    return {
        "id": change.id,
        "target": change.target,
        "step": step,
        "outcome": outcome,
        "reason": evidence.reason,
        "counts": evidence.tally.public(),
    }


def _settle(
    registry: SelfChangeRegistry, change: Change, evidence: Evidence, step: str
) -> dict[str, Any] | None:
    """Keep or take back ``change`` on ``evidence``; ``None`` while it is undecided."""
    from dodaios.self_change import SelfChangeError

    if str(evidence.verdict) == "undecided":
        return None
    try:
        moved = registry.settle(change.id, evidence)
    except SelfChangeError as exc:  # moved meanwhile: the next round looks again
        log.info("folio policy: %s not settled (%s)", change.id, exc)
        return None
    return _report(moved, step, evidence, moved.state.value)


def _check_in_effect(
    registry: SelfChangeRegistry, log_: list[Decision], app: str, updated: bool, now: int
) -> list[dict[str, Any]]:
    """Every learned value in effect, the newest first: taking one back also takes back what
    was built on it, so the later ones are looked at before the one they rest on.

    After an app update each value is judged again on the gate's half of the whole log,
    with and without itself (:func:`recheck`), and taken back when the rules are worse
    with it. A value on trial is then judged on the decisions since it went in
    (:func:`hold`), against the fixed rule and against the rules without it. A value the
    person locked is theirs: neither judged nor moved. A value on trial that has no effect
    in this version rests, and is taken back: nothing could measure it.
    """
    from dodaios.self_change import OWNER, State

    done: list[dict[str, Any]] = []
    locks = registry.lock_snapshot()
    for listed in reversed(_ours(registry, (State.TRIAL, State.LIVE))):
        change = registry.store.get(listed.id) or listed
        if change.author == OWNER or change.state not in (State.TRIAL, State.LIVE):
            continue  # the person's own, or taken back with a newer one this round
        if locks.covers(change.surface, change.target):
            continue  # locked: only the person moves it (registry.settle would not either)
        done.extend(_check_one(registry, change, log_, app=app, now=now, again=updated))
    return done


def _check_one(
    registry: SelfChangeRegistry,
    change: Change,
    log_: list[Decision],
    *,
    app: str,
    now: int,
    again: bool,
) -> list[dict[str, Any]]:
    """One learned value in effect (:func:`_check_in_effect`), what moved of it. ``again``:
    judge it again on the whole log first (after an app update)."""
    from dodaios.self_change import State

    in_effect = current()
    rests = _resting(change)
    if rests and change.state is State.TRIAL:
        found = refused(f"it has no effect in this version: {rests}", in_effect=in_effect, app=app)
        moved = _settle(registry, change, replace(found, split="trial", at_ms=now), "trial")
        return [moved] if moved is not None else []
    if rests:
        return []  # kept, and resting: it has no effect to judge
    without = _placed(in_effect, change.target, change.before) or FIXED
    done: list[dict[str, Any]] = []
    if again:
        found = replace(recheck(in_effect, log_, without=without, app=app), at_ms=now)
        # A recheck only takes back: a trial is kept on new decisions alone.
        if str(found.verdict) == "reject" or change.state is State.LIVE:
            moved = _settle(registry, change, found, "recheck")
            if moved is not None:
                done.append(moved)
        if str(found.verdict) == "reject":
            return done
    if change.state is State.TRIAL:
        since = [d for d in log_ if d.n > _since(change.id, registry)]
        found = replace(hold(in_effect, since, without=without, app=app), at_ms=now)
        moved = _settle(registry, change, found, "trial")
        if moved is not None:
            done.append(moved)
    return done


def _decide(
    registry: SelfChangeRegistry, log_: list[Decision], app: str, now: int
) -> list[dict[str, Any]]:
    """Measure every candidate that waits: let it in, decline it, or leave it waiting."""
    from dodaios.self_change import SelfChangeError, State

    done: list[dict[str, Any]] = []
    for change in registry.candidates():
        if change.surface is not _surface():
            continue
        in_effect = current()
        candidate = _placed(in_effect, change.target, change.after)
        if candidate is None:
            evidence = refused("it does not fit the policy in effect", in_effect=in_effect, app=app)
        else:
            evidence = judge(candidate, log_, in_effect=in_effect, app=app)
        if str(evidence.verdict) == "undecided" and now - change.created_ms >= WAIT_MS:
            evidence = refused(
                f"not shown better in {WAIT_MS // _DAY_MS} days ({evidence.reason})",
                in_effect=in_effect,
                app=app,
            )
        evidence = replace(evidence, at_ms=now)
        try:
            if evidence.accepted:
                moved = registry.admit(change.id, evidence, live=in_effect.fingerprint(app))
            elif str(evidence.verdict) == "reject":
                moved = registry.decline(change.id, evidence)
            else:
                # Not better yet: it stays a candidate and is never applied.
                done.append(_report(change, "gate", evidence, State.PROPOSED.value))
                continue
        except SelfChangeError as exc:  # locked meanwhile, or the policy moved: next round
            log.info("folio policy: %s not decided (%s)", change.id, exc)
            continue
        done.append(_report(moved, "gate", evidence, moved.state.value))
    return done


def _moved_ms(registry: SelfChangeRegistry, change: Change) -> int:
    """When ``change`` was turned down or taken back: the moment the registry moved it, or
    the round's own clock where a round measured it later (:attr:`Evidence.at_ms`), so a
    round that runs on another clock than the registry's (a test) counts from its own."""
    moved = change.updated_ms
    for row in registry.store.evidence(change.id):
        found = row.get("evidence")
        if isinstance(found, dict):
            moved = max(moved, int(found.get("at_ms") or 0))
    return moved


def _recently_declined(registry: SelfChangeRegistry, now: int) -> set[tuple[str, str]]:
    """The values the learner leaves out: one that waits, and one turned down by the gate or
    taken back by its trial, a recheck or the person, less than :data:`SKIP_MS` before
    ``now``. Counted from when that happened, not from when the value was proposed: a
    candidate declined after waiting :data:`WAIT_MS` is left out for :data:`SKIP_MS` more.
    A proposal refused only because the person locked the setting or stopped
    self-improvement is not: the lock or the stop itself keeps the learner away."""
    from dodaios.self_change import LOCKED_REASON, State
    from dodaios.self_change.registry import STOPPED_REASON, UNREADABLE_REASON

    skip: set[tuple[str, str]] = set()
    surface = _surface()
    states = (State.BLOCKED, State.REVERTED, State.PROPOSED)
    for change in registry.store.list(states=states, by_move=True, limit=2000):
        if change.surface is not surface:
            continue
        if change.state is State.PROPOSED:
            skip.add((change.target, change.after or ""))
            continue
        if change.state is State.BLOCKED and change.note in (
            LOCKED_REASON,
            STOPPED_REASON,
            UNREADABLE_REASON,
        ):
            continue  # the person's lock or stop refused it: the gate never turned it down
        if _moved_ms(registry, change) >= now - SKIP_MS:
            skip.add((change.target, change.after or ""))
    return skip


def propose(
    registry: SelfChangeRegistry, log_: Sequence[Decision], *, now: int
) -> dict[str, Any] | None:
    """The learner: one changed value, the neighbour of the policy in effect whose runs
    ended clean most often more than the policy's on the practice half of the decisions
    drawn by lot. ``None`` when no neighbour did better there, or the half is too small."""
    from dodaios.self_change import Draft

    seen = _seen(_half(log_, "practice"))
    if sum(1 for one in seen if one.decision.known) < MIN_DECISIONS:
        return None
    in_effect = current()
    base = _picks(in_effect, seen)
    skip = _recently_declined(registry, now)
    locks = registry.lock_snapshot()
    best: tuple[int, int, str, Any] | None = None
    for order, setting in enumerate(SETTINGS):
        if not setting.replayed or locks.covers(_surface(), setting.name):
            continue
        for value in setting.neighbours(in_effect[setting.name]):
            try:
                moved = in_effect.with_value(setting.name, value)
            except PolicyError:
                continue  # outside the limits between values
            if (setting.name, text_for(setting.name, value)) in skip:
                continue
            tally = _tally(seen, _picks(moved, seen), base)
            gain = tally.rule_clean - tally.reference_clean
            if tally.guard_fell or gain <= 0:
                continue
            if best is None or (gain, -order) > (best[0], best[1]):
                best = (gain, -order, setting.name, value)
    if best is None:
        return None
    gain, _order, name, value = best
    change = registry.propose(
        Draft(
            surface=_surface(),
            target=name,
            after=text_for(name, value),
            author=LEARNER,
            reason=f"on the practice decisions its runs ended clean {gain} more times",
        )
    )
    return {"id": change.id, "target": name, "value": _plain(value), "state": change.state.value}


_META_ROUND: Final[str] = "policy_round"


def _last_round(store: FolioStore) -> dict[str, Any]:
    """What the last round wrote down; empty before the first or for a damaged mark."""
    try:
        last = json.loads(store.meta(_META_ROUND) or "{}")
    except ValueError:  # a damaged mark: the round runs and writes a good one
        return {}
    return last if isinstance(last, dict) else {}


def _measure(in_effect: Policy, log_: Sequence[Decision]) -> dict[str, Any]:
    """The rules in effect against the fixed rule on the gate's half, as the page shows them
    (no replay while they are the fixed rule)."""
    tally = compare(in_effect, FIXED, _half(log_, "gate")) if in_effect != FIXED else Tally()
    mean, low, high = _interval(tally) if tally.decisions else (0.0, -1.0, 1.0)
    return {
        **tally.public(),
        "low": round(low, 4),
        "high": round(high, 4),
        "certain": low > 0.0 or high < 0.0,
        "learned_differs": in_effect != FIXED,
    }


def learn(
    store: FolioStore,
    registry: SelfChangeRegistry | None,
    *,
    now: int,
    app: str,
    stopped: bool = False,
    force: bool = False,
    decisions: Sequence[Decision] | None = None,
) -> dict[str, Any] | None:
    """One learning round for the policy, at most every :data:`ROUND_MS`; ``None`` when none
    ran. ``stopped``: the person stopped self-improvement or Folio, and nothing is done.
    ``decisions``: the log to go by; the store's own decision log when none is given.

    In this order: what is in effect is checked (a value on trial on new decisions; after
    an app update everything, on the whole log); every candidate that waits is measured;
    then, when nothing of this surface waits or is on trial, the learner may propose one
    changed value. Last the rules in effect are measured against the fixed rule for the
    page, which reads that and never replays the log itself.
    """
    from dodaios.self_change import State

    from .decisions import DecisionLog

    if registry is None or stopped:
        return None
    last = _last_round(store)
    if not force and now - int(last.get("last_ms") or 0) < ROUND_MS:
        return None
    updated = bool(last.get("app")) and last.get("app") != app
    found = DecisionLog(store).decisions() if decisions is None else decisions
    log_ = sorted(found, key=lambda d: d.n)
    report: dict[str, Any] = {"at_ms": now, "app": app, "updated": updated}
    report["checked"] = _check_in_effect(registry, log_, app, updated, now)
    report["decided"] = _decide(registry, log_, app, now)
    # One value at a time; a value the person locked on trial is theirs, and would otherwise
    # stop the learner for as long as the lock stands (the registry never settles it).
    locks = registry.lock_snapshot()
    busy = [*registry.candidates(), *_ours(registry, (State.TRIAL,))]
    waiting = any(c.surface is _surface() and not locks.covers(c.surface, c.target) for c in busy)
    report["proposed"] = None if waiting else propose(registry, log_, now=now)
    in_effect = current()
    mark = {
        "last_ms": now,
        "app": app,
        "policy": in_effect.fingerprint(),
        "measure": _measure(in_effect, log_),
        "log": {"decisions": len(log_), "lot": sum(1 for d in log_ if d.lot)},
    }
    store.set_meta(_META_ROUND, json.dumps(mark))
    return report


# ------------------------------------------------------------------ what the page shows


def _plain(value: Any) -> Any:
    return list(value) if isinstance(value, tuple) else value


def _shown(text: str | None) -> Any:
    """A stored value as the page shows it; ``None`` for none or for a damaged text."""
    if text is None:
        return None
    try:
        return _plain(value_of(text))
    except PolicyError:  # shown as "unknown", never a failed page
        return None


def _settings_shown(in_effect: Policy) -> list[dict[str, Any]]:
    """Every setting as the page reads it: its value in effect, the shipped one, its limits."""
    changed = in_effect.changed()
    return [
        {
            "name": s.name,
            "value": _plain(in_effect[s.name]),
            "default": _plain(s.default),
            "unit": s.unit,
            "learned": s.name in changed,
            "replayed": s.replayed,
            "low": s.low if not s.is_order else None,
            "high": s.high if not s.is_order else None,
        }
        for s in SETTINGS
    ]


def _changes_shown(
    registry: SelfChangeRegistry | None, resting: Mapping[str, Entry]
) -> list[dict[str, Any]]:
    """Every change of this surface that waits, is on trial or is kept, the newest first, as
    the page reads it. A change in effect whose value has no effect in this version says
    why in ``rests``."""
    from dodaios.self_change import State

    changes: list[dict[str, Any]] = []
    if registry is None:
        return changes
    locks = registry.lock_snapshot()
    surface = _surface()
    for change in _ours(registry, (State.PROPOSED, State.TRIAL, State.LIVE)):
        applied = registry.store.applied_ms(change.id)
        in_effect = change.state in (State.TRIAL, State.LIVE)
        changes.append(
            {
                "id": change.id,
                "target": change.target,
                "state": change.state.value,
                "before": _shown(change.before),
                "after": _shown(change.after),
                "default": _plain(default(change.target)) if change.target in INDEX else None,
                "since_ms": applied or change.created_ms,
                "locked": locks.set_by_person(surface, change.target),
                "rests": resting[change.target].why
                if in_effect and change.target in resting
                else "",
            }
        )
    # The newest first; of two in the same millisecond, the later recorded.
    order = {c["id"]: n for n, c in enumerate(changes)}
    return sorted(changes, key=lambda c: (c["since_ms"], order[c["id"]]), reverse=True)


def overview(store: FolioStore, registry: SelfChangeRegistry | None) -> dict[str, Any]:
    """The Self-improvement page's part about Folio's rules (``folio_policy`` of
    ``GET /api/self-improvement``): the policy in effect against the fixed rule in counts
    as the last round measured it (``measure`` is ``None`` while the rules in effect were
    not measured yet), the size of the decision log then, every value that waits, is on
    trial or is kept (newest first), and the stored values that rest (no effect in this
    version, with why). Read-only, and cheap: it replays nothing."""
    in_effect = current()
    held = installed()
    resting = {
        e.name: e for e in (held.entries() if held is not None else ()) if e.status == "dormant"
    }
    last = _last_round(store)
    measured = last.get("policy") == in_effect.fingerprint()
    found = last.get("measure") if measured and isinstance(last.get("measure"), dict) else None
    stored = last.get("log")
    counted: dict[str, Any] = stored if isinstance(stored, dict) else {}
    return {
        "settings": _settings_shown(in_effect),
        "changes": _changes_shown(registry, resting),
        "learned_differs": in_effect != FIXED,
        "measure": found,
        "log": {
            "decisions": int(counted.get("decisions") or 0),
            "lot": int(counted.get("lot") or 0),
        },
        "resting": [resting[name].public() for name in sorted(resting)],
        "last_round_ms": int(last.get("last_ms") or 0),
        "round_ms": ROUND_MS,
    }
