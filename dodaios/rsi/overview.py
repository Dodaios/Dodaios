"""What the app shows about the assistant improving itself: one read-only summary.

Everything here is read from what the kernel recorded (``bench.db``, the
self-change registry, the parameter store). Nothing is computed for display
only, and nothing is changed: the page shows the same numbers the gate acted
on. Two parts stand beside that and decide nothing: how daily use went
(:func:`daily_use`) and each learned note's track in the person's requests
(:mod:`dodaios.rsi.credit`). Both are what happened, not what caused it.

The shape is the contract of ``GET /api/self-improvement``. Sentences are not
built here. The page gets numbers and names and words them in the person's
language; the only English texts are the reasons the kernel stored with its
evidence (shown as they are, in the details).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import dodaios
from dodaios.rsi import lines as standing
from dodaios.rsi import params
from dodaios.rsi.bench import run
from dodaios.rsi.bench.model import Domain, Source, Split
from dodaios.rsi.budget import CEILING_CALLS, FIRST_MOVE_CALLS, FULL_PERCENT
from dodaios.rsi.night import (
    BUDGET_SHARE,
    EVERY_S,
    IDLE_AFTER_S,
    MAX_MODEL_CALLS,
    RAMP_MODEL_CALLS,
    Night,
    calls_tonight,
)
from dodaios.self_change import LOCKABLE, SelfChangeRegistry, Surface
from dodaios.self_change.registry import LockSnapshot
from dodaios.self_change.store import Change

__all__ = ["build", "daily_use", "last_round"]

log = logging.getLogger(__name__)

_NIGHTS = 14
_SERIES = 400
#: Weeks of daily use shown.
_WEEKS = 8
#: The weekly score reads the whole chat record: at most once in this long.
_DAILY_TTL_S = 600.0
_daily_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}


def daily_use(chat_db: Path | None, *, now: float | None = None) -> dict[str, Any] | None:
    """How the person's own requests went, week by week (``dodaios.evals.agent_score``).

    This is what happened, not a measurement of cause: the requests of one week
    are not the requests of the next. It stands beside the benchmark, which
    compares like with like, and never decides anything. ``None`` when there is
    no chat record, it cannot be read, or it holds no request in these weeks.
    """
    if chat_db is None or not Path(chat_db).is_file():
        return None
    stamp = time.time() if now is None else now
    key = str(chat_db)
    cached = _daily_cache.get(key)
    if cached is not None and stamp - cached[0] < _DAILY_TTL_S:
        return cached[1]
    found: dict[str, Any] | None = None
    try:
        from dodaios.evals.agent_score import build_report

        since = int((stamp - _WEEKS * 7 * 86400) * 1000)
        report = build_report(Path(chat_db), None, None, since_ms=since)
        weeks = [
            {
                "start_ms": int(window["start_ms"]),
                "turns": int(window["turns"]),
                "rated": bool(window.get("rated")),
                "score": window.get("upsilon") if window.get("rated") else None,
            }
            for window in report.get("windows") or []
        ]
        lifetime = report.get("lifetime") or {}
        turns = int(report.get("turns") or 0)
        # No request in these weeks (or a record that holds none): nothing to show.
        if turns:
            found = {
                "weeks": weeks[-_WEEKS:],
                "turns": turns,
                "score": lifetime.get("score"),
            }
    except Exception:  # noqa: BLE001 — the page shows the benchmark without this part
        log.info("self-improvement: the score of daily use could not be read", exc_info=True)
    _daily_cache[key] = (stamp, found)
    return found


def _value(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text).get("value")
    except (ValueError, AttributeError):  # shown as "unknown" rather than failing the page
        return None


def _measurement(row: dict[str, Any]) -> dict[str, Any]:
    """One stored piece of evidence, flattened for the page."""
    found = row["evidence"]
    target = found.get("target") or {}
    out = {
        "ts_ms": row["ts_ms"],
        "step": row["step"],
        "verdict": row["verdict"],
        "split": found.get("split") or "",
        "reason": found.get("reason") or "",
        "domain": target.get("domain") or "",
        "diff": target.get("diff"),
        "low": target.get("low"),
        "high": target.get("high"),
        "n": target.get("n") or 0,
        "cost_diff": target.get("cost_diff"),
    }
    if isinstance(found.get("counts"), dict):
        # A value of Folio's rules (dodaios/folio/policy.py): the replay of its decision
        # log in counts, "x of n", which the page shows instead of points.
        out["counts"] = found["counts"]
    if "metric" in target:
        # A coding policy's trial (dodaios/rsi/trainer.py): requests, not tasks,
        # the metric it claimed, the other arm, and each arm's plain means.
        out["metric"] = target.get("metric") or ""
        out["n_reference"] = target.get("n_reference") or 0
        out["arms"] = found.get("arms")
    return out


def _policy_value(text: str | None) -> dict[str, Any] | None:
    """A coding policy as the page reads it; ``None`` for a text that is not one."""
    from dodaios.rsi.policy import Policy, PolicyError

    try:
        policy = Policy.from_text(text)
    except PolicyError:  # shown without values rather than failing the page
        return None
    return {
        "hold": policy.hold,
        "p_max": policy.p_max,
        "evidence_wait_s": policy.evidence_wait_s,
        "lines": [line for line in policy.domain_block.splitlines() if line.strip()],
    }


def _policy_kinds(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What a policy change does, in the page's closed set of words."""
    kinds: list[str] = []
    if after["hold"] and not before["hold"]:
        kinds.append("hold")
    elif before["hold"] and not after["hold"]:
        kinds.append("release")
    elif after["hold"]:
        if after["p_max"] < before["p_max"]:
            kinds.append("fewer_fixes")
        if after["evidence_wait_s"] < before["evidence_wait_s"]:
            kinds.append("shorter_wait")
    if any(line not in before["lines"] for line in after["lines"]):
        kinds.append("brief_line")
    return kinds


def _policy(change: Change, evidence: list[dict[str, Any]]) -> dict[str, Any]:
    """The fields of a coding policy row: the cell, what changed, against what.

    A candidate is compared with the active policy it went on trial against,
    and an accepted policy with the one it was measured against (both kept in
    the trainer's evidence); a change without that evidence with the text it
    replaced.
    """
    cell, _, slot = change.target.rpartition("#")
    domain, model, harness = ([*cell.split("|", 2), "", ""])[:3]
    claim, reference = None, None
    for row in evidence:
        found = row.get("evidence") or {}
        claim = claim or found.get("claim")
        reference = reference or found.get("reference")
    before = _policy_value(reference if reference is not None else change.before)
    after = _policy_value(change.after)
    added = [
        line
        for line in (after or {}).get("lines", [])
        if line not in (before or {}).get("lines", [])
    ]
    return {
        "before": before,
        "after": after,
        "policy": {
            "cell": cell,
            "slot": slot,
            "domain": domain,
            "model": model,
            "harness": harness,
            "kinds": _policy_kinds(before, after) if before and after else [],
            "lines": added,
            "claim": claim,
        },
    }


def _note(change: Change) -> Any:
    """The memory behind a note the assistant wrote for itself, read right now; else ``None``.

    The registry holds no text of it, so a note the person forgot is gone here too.
    """
    from dodaios.rsi import adopt

    found = adopt.memory_id(change)
    if not found:
        return None
    try:
        from dodaios.memory.vault import runtime as vault_runtime

        vault = vault_runtime.active()
        return vault.get(found) if vault is not None else None
    except Exception:  # noqa: BLE001 — the list shows the entry without its words
        log.info("self-improvement: a note's text could not be read", exc_info=True)
        return None


def _note_text(change: Change) -> str:
    """The words of a note the assistant wrote for itself; "" once it is gone."""
    memory = _note(change)
    return memory.text if memory is not None else ""


def _noted_ms(memory: Any, fallback: int) -> int:
    """When a note came into effect: when it was written into the memory.

    The registry adopts a note the night after it was written; it rode in
    prompts from the moment it was in the memory.
    """
    try:
        written = int(datetime.fromisoformat(str(memory.recorded_at)).timestamp() * 1000)
    except (TypeError, ValueError):  # an unreadable time: the registry's own date
        return fallback
    return min(written, fallback) if fallback else written


def _tracks(night: Night, changes: list[Change], chat_db: Path | None) -> dict[str, Any]:
    """Each listed note's track in the person's own requests (:mod:`dodaios.rsi.credit`).

    Only for a note whose words the memory still holds: a forgotten note has none.
    """
    if chat_db is None:
        return {}
    from dodaios.rsi import credit, lead_turns

    notes: list[credit.Note] = []
    for change in changes:
        if change.surface is not Surface.LESSON:
            continue
        memory = _note(change)
        if memory is None or not str(memory.text or "").strip():
            continue
        since = night.registry.store.applied_ms(change.id) or change.created_ms
        notes.append(credit.Note(change.id, memory.text, _noted_ms(memory, since)))
    chat = Path(chat_db)
    return credit.track(notes, chat.parent / lead_turns.DB_NAME, chat)


def _change(
    night: Night,
    change: Change,
    track: dict[str, Any] | None = None,
    locks: LockSnapshot | None = None,
) -> dict[str, Any]:
    store = params.installed()
    index = store.index if store is not None else params.INDEX
    param = index.get(change.target) if change.surface is Surface.PARAMETER else None
    default, doc = (param.default, param.doc) if param is not None else (None, "")
    if change.surface is Surface.FOLIO_POLICY:
        default, doc = _folio_setting(change.target)
    stored = night.registry.store.evidence(change.id)
    evidence = [_measurement(row) for row in stored]
    admit = next((e for e in evidence if e["step"] == "admit"), None)
    checks = [e for e in evidence if e["step"] == "settle"]
    row = {
        "id": change.id,
        "surface": change.surface.value,
        "target": change.target,
        "state": change.state.value,
        "author": change.author,
        "reason": change.reason,
        "text": _note_text(change),
        "measured": bool(evidence),
        "since_ms": night.registry.store.applied_ms(change.id) or change.created_ms,
        "before": _value(change.before),
        "after": _value(change.after),
        "default": default,
        "doc": doc,
        "admitted": admit,
        "last_check": checks[-1] if checks else None,
        # A note's track in the person's requests: observed, never a measurement.
        "track": track,
        # The person's lock (docs/self-improvement.md, "Locks"): offered only where it is kept.
        "lockable": change.surface in LOCKABLE,
        "locked": locks is not None and locks.set_by_person(change.surface, change.target),
    }
    if change.surface is Surface.CODING_POLICY:
        row.update(_policy(change, stored))
    return row


def _folio_setting(name: str) -> tuple[Any, str]:
    """A value of Folio's rules: what it ships with and its sentence; ``(None, "")`` for a
    name this version does not know."""
    from dodaios.folio import policy

    setting = policy.INDEX.get(name)
    if setting is None:
        return None, ""
    default = setting.default
    return (list(default) if isinstance(default, tuple) else default), setting.doc


def _locks(registry: SelfChangeRegistry, snapshot: LockSnapshot) -> list[dict[str, Any]]:
    """Every lock the person set, also one whose change was undone or whose target is gone.

    The page words each from the facts here: a parameter by its name and the catalog's
    sentence, a coding policy by its cell. ``exists`` is False for a lock that rests
    (the parameter was removed by an update, or the cell has no policy now).
    """
    store = params.installed()
    index = store.index if store is not None else params.INDEX
    out: list[dict[str, Any]] = []
    for row in registry.locks():
        surface, key = Surface(row["surface"]), row["target"]
        entry: dict[str, Any] = {
            **row,
            "exists": registry.knows_target(surface, key),
            "title": key,
            "doc": "",
            "policy": None,
        }
        if surface is Surface.PARAMETER:
            param = index.get(key)
            entry["doc"] = param.doc if param is not None else ""
            entry["title"] = entry["doc"] or key
        elif surface is Surface.FOLIO_POLICY:
            entry["doc"] = _folio_setting(key)[1]
            entry["title"] = entry["doc"] or key
        else:
            domain, model, harness = ([*key.split("|", 2), "", ""])[:3]
            entry["policy"] = {"cell": key, "domain": domain, "model": model, "harness": harness}
        out.append(entry)
    return out


def _policies(changes: list[Change]) -> tuple[set[str], list[Change]]:
    """Which coding policy changes the page lists, and the candidates on trial among them.

    The trainer writes a cell's active policy and its candidate as two
    targets. Only the newest change in effect on a target is what runs; an
    older one was replaced and a removal (a trial that ended) is no policy.
    Returns the ids to leave out of the list of learned changes, and the
    candidates on trial (a canary on half the requests, not learned yet).
    """
    newest: dict[str, Change] = {}
    for change in changes:
        if change.surface is not Surface.CODING_POLICY:
            continue
        seen = newest.get(change.target)
        if seen is None or change.seq > seen.seq:
            newest[change.target] = change
    shown = {c.id for c in newest.values() if c.after is not None and c.target.endswith("#active")}
    trials = [c for c in newest.values() if c.after is not None and c.target.endswith("#candidate")]
    hidden = {c.id for c in changes if c.surface is Surface.CODING_POLICY and c.id not in shown}
    return hidden, sorted(trials, key=lambda c: c.seq)


def _held(night: Night, domain: Domain, have: int) -> dict[str, Any] | None:
    """What the tuner leaves alone in ``domain`` until there are more select tasks.

    The line learner does not wait for tasks, so its switches are not listed.
    """
    waits = {
        name: size
        for name, size in night.gate.unclear_until(domain).items()
        if name not in standing.LEARNABLE
    }
    if not waits:
        return None
    return {"params": sorted(waits), "have": have, "need": min(waits.values())}


def _domains(night: Night) -> list[dict[str, Any]]:
    counts = night.bench.counts()
    latest: dict[str, dict[str, Any]] = {}
    for point in night.bench.series(split=Split.SEALED.value, limit=_SERIES):
        latest[point["domain"]] = point
    out: list[dict[str, Any]] = []
    for domain in run.runnable():
        own = {split.value: len(night.gate.tasks(domain, split)) for split in Split}
        out.append(
            {
                "domain": domain.value,
                "tasks": own,
                "tasks_total": sum(own.values()),
                "all_tasks": counts.get(domain.value, {}),
                "measured": domain.value in latest,
                "point": latest.get(domain.value),
                "held": _held(night, domain, own[Split.SELECT.value]),
            }
        )
    return out


def last_round(nights: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What the newest learning round spent: its model calls, and the most of one
    usage window it used (``None`` when no window could be read in it)."""
    if not nights:
        return None
    newest = nights[0]
    if newest.get("paused"):
        return None
    made = newest.get("made") or {}
    spent = [made, *(newest.get("calls") or {}).values()]
    calls = sum(int(part.get("calls") or 0) for part in spent if isinstance(part, dict))
    read = [part for part in spent if isinstance(part, dict) and part.get("usage_read")]
    share = max((float(part.get("share") or 0.0) for part in read), default=None)
    return {"ts_ms": newest.get("ts_ms"), "calls": calls, "share": share}


def build(
    night: Night, *, now_ms: int | None = None, chat_db: Path | None = None
) -> dict[str, Any]:
    """The summary for one installation."""
    registry = night.registry
    last = night.last_ms()
    store = params.installed()
    resting = [e.public() for e in store.entries() if e.status != "live"] if store else []
    nights = night.bench.nights(_NIGHTS)
    learned = registry.learned()
    hidden, trials = _policies(learned)
    stack = [change for change in reversed(learned) if change.id not in hidden]
    tracks = _tracks(night, stack, chat_db)
    locks = registry.lock_snapshot()
    return {
        "status": {
            "app": dodaios.__version__,
            "paused": night.paused(),
            "readonly": night.bench.readonly,
            #: False while the record of the person's locks cannot be read: the assistant
            #: then changes nothing that could be locked (fail safe).
            "locks_readable": locks.readable,
            "last_night_ms": last,
            "next_night_ms": last + int(night.pause_s() * 1000) if last else 0,
            "decides_on": [s.value for s in night.sources],
            "own_tasks": any(s is not Source.SEED for s in night.sources),
            #: The newest round's model calls and the share of a usage window it used.
            "last_round": last_round(nights),
        },
        "limits": {
            "idle_after_s": IDLE_AFTER_S,
            "every_s": EVERY_S,
            "budget_share": BUDGET_SHARE,
            #: No call starts while a usage window is this full (percent).
            "full_percent": FULL_PERCENT,
            #: Calls of one kind a round makes at most, whatever the plan says.
            "ceiling_calls": CEILING_CALLS,
            #: The fixed caps while the plan's windows cannot be read: building tasks...
            "max_model_calls": MAX_MODEL_CALLS,
            #: ...while too few tasks exist to decide on...
            "ramp_model_calls": RAMP_MODEL_CALLS,
            #: ...what the next round may use then...
            "model_calls_tonight": calls_tonight(night.bench),
            #: ...and replaying the lead's turns.
            "first_move_calls": FIRST_MOVE_CALLS,
        },
        "domains": _domains(night),
        "series": night.bench.series(split=Split.SEALED.value, limit=_SERIES),
        "stack": [_change(night, change, tracks.get(change.id), locks) for change in stack],
        "candidates": [
            _change(night, change, None, locks) for change in [*registry.candidates(), *trials]
        ],
        "locks": _locks(registry, locks),
        "nights": nights,
        "resting": resting,
        "daily_use": daily_use(chat_db),
        "now_ms": now_ms if now_ms is not None else int(time.time() * 1000),
    }
