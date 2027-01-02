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
other.

Until it is kept, a value is judged twice: against the fixed rule, and against the rules
in effect without it, so an earlier learned value can never carry it in. Once kept, it is
judged by what it adds alone, as the night keeps a change of the assistant. Every
measurement is a replay of the decision log (:mod:`.decisions`) on decisions drawn by
lot, each weighted as :func:`.decisions.weight` weighs it: a rule agrees with a draw
among ``k`` proposals one time in ``k``, so a run it agrees with stands for ``k``
decisions, and the counts stand for every decision drawn by lot, a decision with few
alternatives no more than its share. Per decision the rule scores the clean merges its
pick stands for, the other rule the same, and the difference goes into the sequential
test of ``dodaios/rsi/sequential.py``, read in two parts by the proposals a decision was
drawn among (:func:`_interval`). The guardrail: a rule that would start work the fixed
rule counts as mastered more often than the fixed rule games the yardstick and is
refused, whatever it scores. Its flow, all of it in this file:

1. **A learner proposes one changed value per learning round** (:func:`learn`),
   never more often than :data:`ROUND_MS`, and only while nothing else of this
   surface waits or is on trial (a value the person locked is theirs and does not
   count). It picks the neighbour of the policy in effect that did best against the
   policy in effect, and better than the fixed rule, on the *practice* half of the
   decisions drawn by lot; never the shipped value of a setting (the way back to it
   is taking the learned value back), and for :data:`SKIP_MS` no value that was
   turned down or taken back, counted from when that happened.
2. **The gate** (:func:`judge`) replays the candidate on the other half of the
   decisions drawn by lot, the half no learner looked at. Only there was the run
   picked without any rule, so the runs a rule agrees with are a fair sample of what
   it would start. It passes only when at least :data:`MIN_DECISIONS` of them ended,
   the range of the mean difference lies above zero against the fixed rule and
   against the policy in effect, and the guardrail holds. Otherwise it stays a
   candidate and is never applied; one clearly behind either, one that falls foul of
   the guardrail, or one that waited :data:`WAIT_MS` is declined.
3. **On trial** (:func:`hold`): a passed candidate is applied through the registry
   and judged every round on the decisions drawn by lot after it went in. It is kept
   once the range lies above zero against both, or after :data:`TRIAL_DECISIONS`
   such decisions when it merged as built more often than both; it is taken back as
   soon as it is clearly behind either or the guardrail falls, and after
   :data:`TRIAL_DECISIONS` decisions that did not show it ahead of both.
4. **Kept** (:func:`recheck`): every round judges each kept value again by what it
   adds, the newest first: the rules in effect against the rules a take-back would
   leave (:func:`_without`), on the gate's half of the whole log. It is taken back when
   with it the rules fall foul of the guardrail against the rules without it, are clearly
   behind them, or the gain it was let in for is gone (worse on the gate's half, no
   better on the practice half); a check that holds is recorded. After an app update a
   value on trial is put through it too (it can only take a trial back; only its trial
   keeps it).

A value the person locked is neither kept nor taken back by any of these. A value that
has no effect in this version (an unknown name, outside today's limits, or one that
cannot stand beside the others, as after another was taken back) is taken back with
the reason, so the registry never calls a value in effect that has none.

**The yardstick never moves.** What a run counts as (``record.outcome``, a merge
as built, by ``capability.clean``), which decisions were drawn by lot (the lot of
:mod:`.choice`, which reads only what ships), the weight of a draw, the split, the
test and the guardrail's idea of "mastered" (always :data:`FIXED`'s) are fixed here
and in the files the kernel reads its evidence through. A policy is data: a value per
setting, checked against the limits below by the gate's own check before anything is
recorded (``dodaios/self_change/gate.py``). No setting names what a run is measured
with, and a setting the log cannot measure is refused: nothing could tell
whether a change of it helped. The limits keep every value the log measures
within what it stores of each kind of work (:data:`.decisions.WINDOW`, its newest
10 runs), so a replay never reads further back than the log holds. This file and
the limits in it, the log, the record, the choice with its lot and what a clean merge
is (``decisions.py``, ``record.py``, ``choice.py``, ``capability.py``) are kernel
paths (``dodaios/self_change/surfaces.py``): no self-change may edit them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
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
#: not settled it before: kept when it merged as built more often than the fixed rule and
#: than the rules without it, else taken back.
TRIAL_DECISIONS: Final[int] = 30
#: A value the gate declined, or that was taken back (by its trial, by a recheck or by the
#: person), is not proposed again for this long after that happened, and one that waits is
#: not proposed twice: the night learner's skip (``dodaios/rsi/night.py``, ``_SKIP_MS``).
SKIP_MS: Final[int] = 30 * 86_400_000

#: The level of each bound of a range: the kernel's sequential test's
#: (``dodaios/rsi/sequential.py``, ``ALPHA``), named here so nothing imports numpy first.
LEVEL: Final[float] = 0.05
#: The share of the decisions of a measurement read as its common part: those drawn among
#: the fewest proposals; the rest, drawn among more, are read apart (:func:`_interval`).
COMMON: Final[float] = 0.9

_DAY_MS: Final[int] = 86_400_000


class PolicyError(ValueError):
    """A value or a policy outside what the limits allow.

    ``code`` says which way, for a page to word it in its own language: ``unreadable``
    (no value can be read from the text), ``unknown`` (no such setting), ``number`` (not a
    number), ``whole`` (not a whole number where the setting holds one), ``outside`` (a
    number outside its limits), ``step`` (within them but off its steps), each of the last
    four with ``low``, ``high`` and ``step``; ``order`` (not an order of the setting's
    names) or ``beside`` (it breaks a limit between values together with the settings in
    ``together``).
    """

    def __init__(self, message: str, *, code: str = "", **fields: Any) -> None:
        super().__init__(message)
        self.code = code
        self.fields = fields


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
                raise PolicyError(f"{self.name} is an order of names, not {value!r}", code="order")
            found = tuple(value)
            if sorted(found) != sorted(self.default):
                raise PolicyError(
                    f"{self.name} orders {list(self.default)}, not {list(found)}", code="order"
                )
            return found
        outside = {"low": self.low, "high": self.high, "step": self.step}
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise PolicyError(f"{self.name} is a number, not {value!r}", code="number", **outside)
        if isinstance(self.default, int) and not isinstance(value, int):
            raise PolicyError(
                f"{self.name} is a whole number, not {value!r}", code="whole", **outside
            )
        if not math.isfinite(value) or not self.low <= value <= self.high:
            raise PolicyError(
                f"{self.name} must be {self.low} to {self.high}, not {value}",
                code="outside",
                **outside,
            )
        steps = (value - self.low) / self.step
        if abs(steps - round(steps)) > 1e-9:
            raise PolicyError(
                f"{self.name} moves in steps of {self.step}, not to {value}",
                code="step",
                **outside,
            )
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


def _limits(values: Mapping[str, Any]) -> list[tuple[str, tuple[str, ...]]]:
    """What breaks the limits between values (each value is within its own already): a
    sentence each, with the settings that break it together.

    A kind of work is mastered only when more than half of its window merged as built; a
    flat kind of work must be able to show the change it is asked for within the span its
    progress compares; and a goal always asks for better than what opened it: otherwise a
    policy could make a goal "met" by moving its band instead of by doing better.
    """
    broken: list[tuple[str, tuple[str, ...]]] = []
    span, clean = values["cell.mastered_span"], values["cell.mastered_clean"]
    if not span < 2 * clean <= 2 * span:
        broken.append(
            (
                f"mastered needs more than half of {span} runs and at most all: {clean}",
                ("cell.mastered_span", "cell.mastered_clean"),
            )
        )
    if values["choice.flat_gain"] > values["cell.progress_span"]:
        broken.append(
            (
                f"a change of {values['choice.flat_gain']} cannot show among "
                f"{values['cell.progress_span']} runs",
                ("choice.flat_gain", "cell.progress_span"),
            )
        )
    look, opened = values["goal.source_look"], values["goal.source_open_at"]
    if opened > look:
        broken.append(
            (
                f"a source goal opens at {opened} of {look} looked at",
                ("goal.source_open_at", "goal.source_look"),
            )
        )
    target, window = values["goal.source_target"], values["goal.source_span"]
    if not target * look < opened * window:
        broken.append(
            (
                f"a source goal must ask for fewer than opened it: {target} of {window} "
                f"against {opened} of {look}",
                (
                    "goal.source_target",
                    "goal.source_span",
                    "goal.source_open_at",
                    "goal.source_look",
                ),
            )
        )
    if not values["goal.nudges_target"] < values["goal.nudges_open_above"]:
        broken.append(
            (
                "a follow-up goal must ask for a lower median than opened it",
                ("goal.nudges_target", "goal.nudges_open_above"),
            )
        )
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
                raise PolicyError(f"no setting is called {name!r}", code="unknown")
            merged[name] = setting.coerce(value)
        broken = _limits(merged)
        if broken:
            names = sorted({name for _text, together in broken for name in together})
            raise PolicyError("; ".join(text for text, _ in broken), code="beside", together=names)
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
        raise PolicyError("a policy value is JSON with a 'value'", code="unreadable") from exc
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
    #: Why it has no effect, in the kernel's words (the log, the registry's note).
    why: str = ""
    #: The same for a page to word in its own language (:class:`PolicyError`'s ``code``),
    #: with what it names: ``low``, ``high`` and ``step`` for a number; for ``beside``,
    #: ``together``, the other settings of the limit it breaks, each with its value then.
    code: str = ""
    fields: Mapping[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": _plain(self.value),
            "status": self.status,
            "why": self.why,
            "code": self.code,
            "fields": dict(self.fields),
        }


def _resting_entry(name: str, value: Any, exc: PolicyError, held: Mapping[str, Any]) -> Entry:
    """The entry of a value that rests for ``exc``; a limit between values names the other
    settings of it with their values beside it (``held``, else what they ship with)."""
    fields: dict[str, Any] = {k: v for k, v in exc.fields.items() if k != "together"}
    if exc.code == "beside":
        fields["together"] = [
            {"name": other, "value": _plain(held.get(other, INDEX[other].default))}
            for other in exc.fields.get("together", ())
            if other != name
        ]
    return Entry(name, value, "dormant", str(exc), exc.code, fields)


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

    def texts(self) -> dict[str, str]:
        """Every stored text, by setting name."""
        with self._lock:
            return dict(self._texts)

    def cascade(
        self, active: Sequence[Change], locked: Callable[[str], bool]
    ) -> list[tuple[Change, str]]:
        """After a take-back: the changes of ``active`` (this surface's, in effect) that have
        no effect beside the others now, in the order the registry takes them back, each with
        why (:func:`_taken_back`; ``SelfChangeRegistry.rollback``). ``locked`` says whether
        the person locked a setting: such a value stays, resting."""
        return _taken_back(self.texts(), active, locked)[1]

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

    An entry whose name this version does not know, of a setting the decision log cannot
    measure (``replayed=False``: the rests and the goals' numbers), whose value is outside
    today's limits or that cannot stand beside the others rests (``dormant``) and has no
    effect. Values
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
            entries[name] = _resting_entry(name, None, exc, {})
            continue
        setting = INDEX.get(name)
        if setting is None:
            unknown = PolicyError("this version has no such setting", code="unknown")
            entries[name] = _resting_entry(name, value, unknown, {})
            continue
        if not setting.replayed:  # what nothing measures keeps the value it ships with
            unmeasured = PolicyError(
                f"nothing can measure a change of {name}: it keeps the value it ships with",
                code="unmeasured",
            )
            entries[name] = _resting_entry(name, value, unmeasured, {})
            continue
        try:
            found[name] = setting.coerce(value)
        except PolicyError as exc:  # outside today's limits: rests, the page says why
            entries[name] = _resting_entry(name, value, exc, {})
    try:
        Policy.of(found)
        held = dict(found)
    except PolicyError:  # the set breaks a limit between values: keep the most that fit
        held = _fitting(found, entries)
    for name, value in held.items():
        entries[name] = Entry(name, value, "live")
    return [entries[name] for name in sorted(entries)], Policy.of(held)


def _fitting(values: Mapping[str, Any], entries: dict[str, Entry] | None = None) -> dict[str, Any]:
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
                    if entries is not None:
                        entries[name] = _resting_entry(name, values[name], exc, held)
            return held
    return {}


def _put(texts: dict[str, str], name: str, text: str | None) -> None:
    """Store ``text`` for ``name`` in ``texts``, or remove it (``None``), as the store does."""
    if text is None:
        texts.pop(name, None)
    else:
        texts[name] = text


def _taken_back(
    texts: Mapping[str, str], active: Sequence[Change], locked: Callable[[str], bool]
) -> tuple[dict[str, str], list[tuple[Change, str]]]:
    """What a take-back leaves of the stored ``texts``: every change of ``active`` (in
    effect) whose value then has no effect beside the others (:func:`_effect`) taken back
    too, back to the text from before it, until none is left that rests; and those changes,
    in that order, each with why. The newest goes first; one whose setting holds another
    text now is not the one in effect, and one the person locked (``locked``) stays,
    resting. One rule for the registry's take-back (:meth:`PolicyStore.cascade`) and for the
    rules without a value (:func:`_without`)."""
    left = dict(texts)
    waiting = sorted(active, key=lambda c: -c.seq)
    taken: list[tuple[Change, str]] = []
    while True:
        why = {e.name: e.why for e in _effect(left)[0] if e.status == "dormant"}
        found = next(
            (
                c
                for c in waiting
                if why.get(c.target) and left.get(c.target) == c.after and not locked(c.target)
            ),
            None,
        )
        if found is None:
            return left, taken
        taken.append((found, why[found.target]))
        waiting.remove(found)
        _put(left, found.target, found.before)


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
    """A rule against a reference rule on the same decisions drawn by lot, in counts.

    The clean merges are weighted as :func:`.decisions.weight` weighs a draw: a run a rule
    agrees with, drawn among ``k`` proposals, counts ``k`` times, so ``rule_clean`` of
    ``decisions`` stands for how many of those decisions the rule's own pick would have
    merged as built (#2422's replay counts the lot the same way).
    """

    #: Decisions drawn by lot whose run has a known end.
    decisions: int = 0
    #: How often each rule would have started the run the lot started (each once).
    rule_agree: int = 0
    reference_agree: int = 0
    #: The clean merges each rule's picks stand for, every run weighted.
    rule_clean: int = 0
    reference_clean: int = 0
    #: The decisions the runs each rule agrees with stand for (with a known end, weighted):
    #: about ``decisions``, more or fewer as the lot happened to fall.
    rule_stands: int = 0
    reference_stands: int = 0
    #: Decisions drawn by lot (also those whose run has not ended) and how often each rule
    #: would have started work the fixed rule counts as mastered: the guardrail.
    looked: int = 0
    rule_mastered: int = 0
    reference_mastered: int = 0
    #: The weighted difference of the two scores per decision, in the decisions' order.
    differences: list[float] = field(default_factory=list)
    #: The weight of each difference (the proposals its decision was drawn among), in the
    #: same order: which part of the range it is read in (:func:`_interval`).
    weights: list[int] = field(default_factory=list)
    #: The run of each difference, in the same order: it fixes the order the test reads them.
    runs: list[str] = field(default_factory=list)

    @property
    def mean(self) -> float:
        """The mean difference per decision, in clean merges (``0.0`` with none)."""
        return sum(self.differences) / len(self.differences) if self.differences else 0.0

    @property
    def guard_fell(self) -> bool:
        return self.rule_mastered > self.reference_mastered

    @property
    def ahead(self) -> bool:
        """The rule's picks stand for more clean merges than the reference's."""
        return self.rule_clean > self.reference_clean

    def most(self) -> int:
        """The most decisions either rule's runs stand for, and at least ``decisions``."""
        return max(self.decisions, self.rule_stands, self.reference_stands, 1)

    def shown(self, most: int = 0) -> tuple[int, int]:
        """The clean merges of both rules as "x of ``decisions``". Where the lot fell on a
        rule's picks more often than chance, its runs stand for more decisions than were
        drawn; then both counts are scaled down alike (by ``most``, :meth:`most` when not
        given), so neither says more than ``decisions`` and the two compare as the test
        compares them."""
        most = max(most, self.most())
        if most == self.decisions:
            return self.rule_clean, self.reference_clean
        return (
            round(self.rule_clean * self.decisions / most),
            round(self.reference_clean * self.decisions / most),
        )

    def public(
        self, *, need: int = 0, too_few: bool = False, against: str = "fixed"
    ) -> dict[str, Any]:
        """The counts as the page reads them (:meth:`shown`). ``need`` is the number of
        decisions the decision taken on them asked for (none: ``0``); ``too_few`` says it
        had fewer and said so; ``against`` names the reference rule: ``fixed`` (the fixed
        rule) or ``without`` (the rules in effect without the value judged), whose counts
        ``fixed`` holds."""
        learned, fixed = self.shown()
        return {
            "decisions": self.decisions,
            "against": against,
            "learned": {"agree": self.rule_agree, "clean": learned},
            "fixed": {"agree": self.reference_agree, "clean": fixed},
            "mastered": {
                "learned": self.rule_mastered,
                "fixed": self.reference_mastered,
                "of": self.looked,
            },
            "need": need,
            "too_few": too_few,
        }


def _tally(
    seen: Sequence[_Seen], mine: Sequence[str | None], theirs: Sequence[str | None]
) -> Tally:
    """Count ``mine`` (a rule's picks) against ``theirs`` (the reference's) on ``seen``.

    Per decision with a known end: a rule scores the decision's weight (the proposals it
    was drawn among) when it would have started the run that was started and that run
    merged as built, and the difference of the two scores goes into the test.
    """
    from . import record
    from .decisions import weight

    tally = Tally()
    for one, rule, reference in zip(seen, mine, theirs, strict=True):
        decision = one.decision
        tally.looked += 1
        tally.rule_mastered += int(rule in one.mastered)
        tally.reference_mastered += int(reference in one.mastered)
        if decision.outcome not in record.OUTCOMES:
            continue
        stands = weight(decision)
        clean = int(decision.outcome == "clean")
        agree, agreed = int(rule == decision.proposal), int(reference == decision.proposal)
        tally.decisions += 1
        tally.rule_agree += agree
        tally.reference_agree += agreed
        tally.rule_clean += stands * agree * clean
        tally.reference_clean += stands * agreed * clean
        tally.rule_stands += stands * agree
        tally.reference_stands += stands * agreed
        tally.differences.append(float(stands * (agree - agreed) * clean))
        tally.weights.append(stands)
        tally.runs.append(decision.run)
    return tally


def compare(rule: Policy, reference: Policy, decisions: Iterable[Decision]) -> Tally:
    """Replay both rules on the decisions drawn by lot, oldest first (:func:`_tally`). Only
    the start drawn by lot was picked without any rule, so only there is the run a rule
    agrees with, weighted by the proposals it was drawn among, a fair sample of what that
    rule starts."""
    seen = _seen(decisions)
    return _tally(seen, _picks(rule, seen), _picks(reference, seen))


def _parts(tally: Tally) -> list[list[int]]:
    """The differences of ``tally`` in the parts its range is read in, by their indices:
    the common part, at least :data:`COMMON` of them, those drawn among the fewest
    proposals; and the wide part, the rest, drawn among more. Split by the weights alone,
    never by how a run ended."""
    weights = tally.weights
    if not weights:
        return []
    cut = sorted(weights)[math.ceil(COMMON * len(weights)) - 1]
    common = [i for i, w in enumerate(weights) if w <= cut]
    wide = [i for i, w in enumerate(weights) if w > cut]
    return [part for part in (common, wide) if part]


def _ordered(tally: Tally, part: Sequence[int]) -> list[float]:
    """The differences of one part in the order the test reads them, each divided by the
    part's largest weight, so it lies between -1 and 1: shuffled by a hash of the run ids.

    ``dodaios/rsi/sequential.py`` asks for an order that does not depend on how the runs
    ended. Time order would let a rule that was better once and is worse now keep a range
    from its good days; the hash gives the same log the same range every time.
    """
    most = max(tally.weights[i] for i in part)
    order = sorted(part, key=lambda i: hashlib.sha256(tally.runs[i].encode()).digest())
    return [tally.differences[i] / most for i in order]


def _range(differences: Sequence[float], alpha: float = LEVEL) -> tuple[float, float, float]:
    """The mean of ``differences`` and its range by the kernel's sequential test at level
    ``alpha``. A range that came apart (the lower bound above the upper) says the decisions
    disagree: nothing is certain."""
    from dodaios.rsi.sequential import interval_of

    found = interval_of(differences, alpha=alpha)
    if found.low > found.high:
        return found.mean, -1.0, 1.0
    return found.mean, found.low, found.high


def _interval(tally: Tally) -> tuple[float, float, float]:
    """The mean difference of ``tally`` per decision, in clean merges, and its range.

    The weighted differences of a part lie between minus and plus its largest weight, so
    each part is divided by its own largest weight for the kernel's test, which reads
    differences between -1 and 1 (:func:`_ordered`), and read at its share of the level
    (:data:`LEVEL`), so the two ranges together are wrong no more often than one. Each
    range, multiplied back and held within -1 and 1 (where a mean difference per decision
    always lies), counts with the part's share of the decisions. The mean is the weighted
    mean of every difference (:attr:`Tally.mean`), as :func:`.decisions.replay` counts.
    Divided by one largest weight for all, a single decision drawn among many proposals
    would shrink every other difference towards zero, and no range could leave it
    (:func:`_parts`).
    """
    n = len(tally.differences)
    if not n:
        return 0.0, -1.0, 1.0
    low = high = 0.0
    for part in _parts(tally):
        share = len(part) / n
        most = max(tally.weights[i] for i in part)
        _mean, below, above = _range(_ordered(tally, part), LEVEL * share)
        low += share * max(-1.0, below * most)
        high += share * min(1.0, above * most)
    return tally.mean, low, high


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
    #: ``gate`` (a candidate), ``trial`` (on trial on new decisions), ``recheck`` (the gate's
    #: half of the whole log: a kept value every round, any value after an app update) or
    #: ``check`` (taken back without a replay: it had no effect in this version).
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
    #: The decision was "too few decisions": fewer than :data:`MIN_DECISIONS` had ended.
    too_few: bool = False
    #: What ``tally`` compares the rules with: ``fixed`` (the fixed rule) or ``without`` (the
    #: rules in effect without the value: a kept value's check).
    against: str = "fixed"

    @property
    def accepted(self) -> bool:
        return str(self.verdict) == "accept"

    def public(self) -> dict[str, Any]:
        need = MIN_DECISIONS if self.split == "gate" else 0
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
            "counts": self.tally.public(need=need, too_few=self.too_few, against=self.against),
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
    too_few: bool = False,
    against: str = "fixed",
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
        too_few=too_few,
        against=against,
    )


def _both(
    seen: Sequence[_Seen], rule: Policy, other: Policy
) -> tuple[Tally, Tally, tuple[float, float, float], tuple[float, float, float]]:
    """``rule`` against the fixed rule and against ``other`` (the rules without what it
    adds) on ``seen``, each with its range; once only when ``other`` is the fixed rule."""
    picked = _picks(rule, seen)
    fixed = _tally(seen, picked, _picks(FIXED, seen))
    ranged = _interval(fixed)
    if other == FIXED:
        return fixed, fixed, ranged, ranged
    added = _tally(seen, picked, _picks(other, seen))
    return fixed, added, ranged, _interval(added)


def _counts(tally: Tally, other: str = "the fixed rule") -> str:
    """The counts of ``tally`` in the kernel's words (the registry's note, the log), as the
    page shows them (:meth:`Tally.shown`)."""
    learned, fixed = tally.shown()
    return (
        f"merged as built in {learned} of {tally.decisions} decisions drawn by lot, "
        f"{other} in {fixed}"
    )


def _mastered(tally: Tally, who: str = "it") -> str:
    """The guardrail in the kernel's words, when it fell."""
    return (
        f"{who} would start work the fixed rule counts as mastered in {tally.rule_mastered} of "
        f"{tally.looked} decisions drawn by lot, the fixed rule in {tally.reference_mastered}"
    )


def judge(
    candidate: Policy,
    decisions: Sequence[Decision],
    *,
    in_effect: Policy = FIXED,
    app: str = "",
) -> Evidence:
    """The gate: the candidate against the fixed rule and against the policy in effect on
    the gate's half of the decisions drawn by lot.

    ``accept`` only when at least :data:`MIN_DECISIONS` of them ended, the range of the
    mean difference lies above zero against both, and the guardrail holds; ``reject`` when
    it is clearly behind either or the guardrail fell; else ``undecided``.
    """
    seen = _seen(_half(decisions, "gate"))
    fixed, added, ranged, against = _both(seen, candidate, in_effect)
    _mean, low, high = ranged

    def found(verdict: str, reason: str, *, too_few: bool = False) -> Evidence:
        return _found(
            verdict,
            reason,
            baseline=in_effect,
            split="gate",
            tally=fixed,
            ranged=ranged,
            app=app,
            decisions=decisions,
            too_few=too_few,
        )

    if fixed.guard_fell:
        return found("reject", _mastered(fixed))
    if high < 0.0:
        return found("reject", f"clearly behind the fixed rule: {_counts(fixed)}")
    if against[2] < 0.0:
        return found(
            "reject", f"clearly behind the policy in effect: {_counts(added, 'the policy')}"
        )
    if fixed.decisions < MIN_DECISIONS:
        return found(
            "undecided",
            f"too few decisions drawn by lot: {fixed.decisions} of {MIN_DECISIONS}",
            too_few=True,
        )
    if low <= 0.0:
        return found("undecided", "not certain yet against the fixed rule: the range includes zero")
    if against[1] <= 0.0:
        return found(
            "undecided", "not certain yet against the policy in effect: the range includes zero"
        )
    return found("accept", f"ahead of the fixed rule and of the policy in effect: {_counts(fixed)}")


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
    taken out (the fixed rule when it is the only learned value). The value is judged by
    what it adds: kept once the range lies above zero against the fixed rule and against
    the rules without it, or after :data:`TRIAL_DECISIONS` new decisions when it merged as
    built more often than both; taken back as soon as it is clearly behind either or the
    guardrail falls, and after :data:`TRIAL_DECISIONS` that did not show it ahead of both.
    """
    seen = _seen(since)
    fixed, alone, ranged, against = _both(seen, candidate, without)
    _mean, low, high = ranged

    def found(verdict: str, reason: str) -> Evidence:
        return _found(
            verdict,
            reason,
            baseline=candidate,
            split="trial",
            tally=fixed,
            ranged=ranged,
            app=app,
            decisions=since,
        )

    if fixed.guard_fell:
        return found("reject", f"on new decisions {_mastered(fixed)}")
    if high < 0.0:
        return found("reject", f"on new decisions clearly behind the fixed rule: {_counts(fixed)}")
    if against[2] < 0.0:
        return found(
            "reject",
            f"on new decisions clearly behind the rules without it: {_counts(alone, 'without it')}",
        )
    if low > 0.0 and against[1] > 0.0:
        return found("accept", f"held on new decisions, ahead of both: {_counts(fixed)}")
    if fixed.decisions < TRIAL_DECISIONS:
        return found("undecided", f"on trial: {fixed.decisions} of {TRIAL_DECISIONS} new decisions")
    if fixed.ahead and alone.ahead:
        return found(
            "accept", f"held on {fixed.decisions} new decisions, ahead of both: {_counts(fixed)}"
        )
    against_both = _counts(fixed)
    if without != FIXED:
        # The same rule against two: both on one scale, so its own count is said once.
        most = max(fixed.most(), alone.most())
        learned, reference = fixed.shown(most)
        against_both = (
            f"merged as built in {learned} of {fixed.decisions} decisions drawn by lot, the "
            f"fixed rule in {reference}, the rules without it in {alone.shown(most)[1]}"
        )
    return found(
        "reject",
        f"did not show it ahead of the fixed rule and of the rules without it on "
        f"{fixed.decisions} new decisions: {against_both}",
    )


def recheck(
    candidate: Policy,
    decisions: Sequence[Decision],
    *,
    without: Policy = FIXED,
    app: str = "",
) -> Evidence:
    """One learned value in effect judged again by what it adds, as the night keeps a change
    of the assistant (``dodaios/rsi/gate/rules.py``, ``keep_verdict``): the rules in effect
    (``candidate``) against the same rules without it (``without``: what taking it back
    leaves, :func:`_without`) on the gate's half of the whole log. Every round for a kept
    value; after an app update for one on trial too, which only its trial keeps.

    ``reject`` (taken back) when with it the rules would start work the fixed rule counts as
    mastered more often than without it (the guardrail), when they are clearly behind the
    rules without it, or when the gain it was let in for is gone: with at least
    :data:`MIN_DECISIONS` decisions on each half, it did worse than the rules without it on
    the gate's half and no better on the practice half, measured again now (the night's two
    splits are Folio's two halves). ``accept`` (it held) when it did no worse there;
    ``undecided`` otherwise, and with fewer than :data:`MIN_DECISIONS` decisions that do not
    show it clearly behind: it stays as it is, judged again next round.
    """
    gate = _seen(_half(decisions, "gate"))
    picked = _picks(candidate, gate)
    added = _tally(gate, picked, _picks(without, gate))
    ranged = _interval(added)
    against = "fixed" if without == FIXED else "without"
    # With no other learned value the rules without it are the fixed rule, and say so.
    other = "the fixed rule" if without == FIXED else "without it"
    rules = "the fixed rule" if without == FIXED else "the rules without it"

    def found(verdict: str, reason: str) -> Evidence:
        return _found(
            verdict,
            reason,
            baseline=candidate,
            split="recheck",
            tally=added,
            ranged=ranged,
            app=app,
            decisions=decisions,
            against=against,
        )

    if added.guard_fell:
        return found(
            "reject",
            f"with it the rules would start work the fixed rule counts as mastered in "
            f"{added.rule_mastered} of {added.looked} decisions drawn by lot, {other} in "
            f"{added.reference_mastered}",
        )
    if ranged[2] < 0.0:
        return found("reject", f"clearly behind {rules}: {_counts(added, other)}")
    if added.decisions < MIN_DECISIONS:
        return found(
            "undecided",
            f"too few decisions drawn by lot: {added.decisions} of {MIN_DECISIONS}",
        )
    if added.mean < 0.0:
        practice = _seen(_half(decisions, "practice"))
        again = _tally(practice, _picks(candidate, practice), _picks(without, practice))
        if again.decisions >= MIN_DECISIONS and again.mean <= 0.0:
            return found(
                "reject",
                f"the gain it was let in for is gone: {_counts(added, other)}; on the "
                f"practice half {_counts(again, other)}",
            )
        return found("undecided", f"not clear: {_counts(added, other)}")
    return found("accept", f"still holds: {_counts(added, other)}")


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


def _without(registry: SelfChangeRegistry, change: Change) -> Policy:
    """The rules in effect as taking ``change`` back would leave them, exactly as the
    registry does it (``SelfChangeRegistry.rollback``): its setting back to the text from
    before it (a newer value of the same setting goes with it), then every value in effect
    that has no effect beside the others taken back too (:func:`_taken_back`). What the
    trial and the check of a value compare it with."""
    from dodaios.self_change import State

    held = installed()
    texts = held.texts() if held is not None else {}
    _put(texts, change.target, change.before)
    surface = _surface()
    active = [
        c
        for c in registry.store.list(states=(State.TRIAL, State.LIVE), limit=2000)
        if c.surface is surface and c.id != change.id
    ]
    left, _taken = _taken_back(texts, active, lambda t: bool(registry.lock_reason(surface, t)))
    return _effect(left)[1]


def _resting(change: Change) -> Entry | None:
    """The entry of ``change``'s value when it has no effect in this version, else ``None``."""
    store = installed()
    for entry in store.entries() if store is not None else ():
        if entry.name == change.target and entry.status == "dormant":
            return entry
    return None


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
        "counts": evidence.public()["counts"],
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
    was built on it for the same setting, so the later ones are looked at first.

    A kept value is judged every round on the gate's half of the whole log, with and
    without itself (:func:`recheck`); after an app update a value on trial is too, and then
    judged on the decisions since it went in (:func:`hold`). A value that has no effect in
    this version is taken back with the reason: nothing could measure it, and the registry
    would call it in effect. A value the person locked is theirs: neither judged nor moved.
    """
    from dodaios.self_change import OWNER, State

    done: list[dict[str, Any]] = []
    locks = registry.lock_snapshot()
    for listed in reversed(_ours(registry, (State.TRIAL, State.LIVE))):
        change = registry.store.get(listed.id) or listed
        if change.author == OWNER or change.state not in (State.TRIAL, State.LIVE):
            continue  # the person's own, or taken back with another one this round
        if locks.covers(change.surface, change.target):
            continue  # locked: only the person moves it (registry.settle would not either)
        done.extend(_check_one(registry, change, log_, app=app, now=now, updated=updated))
    return done


def _check_one(
    registry: SelfChangeRegistry,
    change: Change,
    log_: list[Decision],
    *,
    app: str,
    now: int,
    updated: bool,
) -> list[dict[str, Any]]:
    """One learned value in effect (:func:`_check_in_effect`), what moved of it."""
    from dodaios.self_change import State

    in_effect = current()
    rests = _resting(change)
    if rests is not None:
        found = refused(
            f"it has no effect in this version: {rests.why}",
            in_effect=in_effect,
            app=app,
            split="check",
        )
        moved = _settle(registry, change, replace(found, at_ms=now), "check")
        return [moved] if moved is not None else []
    without = _without(registry, change)
    done: list[dict[str, Any]] = []
    if change.state is State.LIVE or updated:
        found = replace(recheck(in_effect, log_, without=without, app=app), at_ms=now)
        rejected = str(found.verdict) == "reject"
        # A kept value's check is recorded every round it holds, as the night records its
        # checks; a value on trial is only ever taken back by it: only its trial keeps it.
        if rejected or change.state is State.LIVE:
            moved = _settle(registry, change, found, "recheck")
            if moved is not None:
                done.append(moved)
            return done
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
                # The policy in effect read again just before it goes in: when a value was
                # taken back while the replay ran, the evidence names a policy no longer in
                # effect and the registry refuses it (measured again next round), as the
                # night's gate passes the assistant's state at admission.
                moved = registry.admit(change.id, evidence, live=current().fingerprint(app))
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
    """The learner: one changed value, the neighbour of the policy in effect whose picks
    stand for the most clean merges more than the policy's on the practice half of the
    decisions drawn by lot, and for more than the fixed rule's. Never the shipped value of
    a setting: the way back to it is taking the learned value back. ``None`` when no
    neighbour did better there, or the half is too small."""
    from dodaios.self_change import Draft

    seen = _seen(_half(log_, "practice"))
    if sum(1 for one in seen if one.decision.known) < MIN_DECISIONS:
        return None
    in_effect = current()
    base = _picks(in_effect, seen)
    fixed = base if in_effect == FIXED else _picks(FIXED, seen)
    skip = _recently_declined(registry, now)
    locks = registry.lock_snapshot()
    best: tuple[int, int, str, Any] | None = None
    for order, setting in enumerate(SETTINGS):
        if not setting.replayed or locks.covers(_surface(), setting.name):
            continue
        for value in setting.neighbours(in_effect[setting.name]):
            if value == setting.default:
                continue  # back to the shipped value: a take-back, never a proposal
            try:
                moved = in_effect.with_value(setting.name, value)
            except PolicyError:
                continue  # outside the limits between values
            if (setting.name, text_for(setting.name, value)) in skip:
                continue
            picked = _picks(moved, seen)
            tally = _tally(seen, picked, base)
            gain = tally.rule_clean - tally.reference_clean
            if gain <= 0:
                continue
            against = tally if fixed is base else _tally(seen, picked, fixed)
            if against.guard_fell or not against.ahead:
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
            reason=(
                f"on the practice decisions drawn by lot it merged as built in {gain} more "
                "than the rules in effect"
            ),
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
    (no replay while they are the fixed rule): what every round judges a kept value on. "Too
    few" only while the range says nothing and fewer than :data:`MIN_DECISIONS` ended."""
    tally = compare(in_effect, FIXED, _half(log_, "gate")) if in_effect != FIXED else Tally()
    _mean, low, high = _interval(tally) if tally.decisions else (0.0, -1.0, 1.0)
    certain = low > 0.0 or high < 0.0
    too_few = tally.decisions < MIN_DECISIONS and not certain
    return {
        **tally.public(need=MIN_DECISIONS, too_few=too_few),
        "low": round(low, 4),
        "high": round(high, 4),
        "certain": certain,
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

    In this order: what is in effect is checked (a value on trial on the decisions since
    it went in, a kept one on the gate's half of the whole log, after an app update every
    one on that half too); every candidate that waits is measured; then, when nothing of
    this surface waits or is on trial, the learner may propose one changed value. Last the
    rules in effect are measured against the fixed rule for the page, which reads that and
    never replays the log itself.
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


def _rest_shown(entry: Entry) -> dict[str, Any]:
    """Why a value has no effect, as the page words it: its code and what that names."""
    return {"code": entry.code, "fields": dict(entry.fields)}


def _changes_shown(
    registry: SelfChangeRegistry | None, resting: Mapping[str, Entry]
) -> list[dict[str, Any]]:
    """Every change of this surface that waits, is on trial or is kept, the newest first, as
    the page reads it. A change in effect whose value has no effect in this version says
    why in ``rests`` (``None`` while it has one)."""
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
                "rests": _rest_shown(resting[change.target])
                if in_effect and change.target in resting
                else None,
            }
        )
    # The newest first; of two in the same millisecond, the later recorded.
    order = {c["id"]: n for n, c in enumerate(changes)}
    return sorted(changes, key=lambda c: (c["since_ms"], order[c["id"]]), reverse=True)


def overview(store: FolioStore | None, registry: SelfChangeRegistry | None) -> dict[str, Any]:
    """The Self-improvement page's part about Folio's rules (``folio_policy`` of
    ``GET /api/self-improvement``): the policy in effect against the fixed rule in counts
    as the last round measured it (``measure`` is ``None`` while the rules in effect were
    not measured yet), the size of the decision log then, every value that waits, is on
    trial or is kept (newest first), and the stored values that rest (no effect in this
    version, with why). ``store`` is ``None`` while Folio is not running (``running``):
    then nothing is measured, and only the values are shown. Read-only, and cheap: it
    replays nothing."""
    in_effect = current()
    held = installed()
    resting = {
        e.name: e for e in (held.entries() if held is not None else ()) if e.status == "dormant"
    }
    last = _last_round(store) if store is not None else {}
    measured = last.get("policy") == in_effect.fingerprint()
    found = last.get("measure") if measured and isinstance(last.get("measure"), dict) else None
    stored = last.get("log")
    counted: dict[str, Any] = stored if isinstance(stored, dict) else {}
    return {
        "running": store is not None,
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
