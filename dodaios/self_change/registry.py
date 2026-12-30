"""The self-change registry: one versioned record for every change the agent makes to itself.

Flow of a proposal (``propose``)::

    record exact before/after + diff
      -> gate (offline regression for the surface)
           fail         -> blocked, never applied, one written notice
           core surface -> blocked, never applied: nobody is asked to allow it
           unavailable  -> proposed, not applied: nothing here can check it
           pass         -> applied, state ``trial``
           pass, on a measured surface -> proposed as a candidate: not applied,
                           waits for its measurement, nobody is asked
    trial -> live   (``promote``, the owner keeps it)
    any applied state -> reverted (``rollback``: the exact previous text comes back)

A candidate of a measured surface (a parameter) moves by measurement alone
(docs/self-improvement.md). The kernel's gate compares the assistant with and
without the change on benchmark tasks and hands its evidence to::

    admit    candidate -> trial    the evidence says it is better
    decline  candidate -> blocked  the evidence says it is not
    settle   trial -> live         a second measurement on other tasks confirms it,
             trial or live -> reverted   or takes it back

Every one of these stores the evidence it acted on. ``stack`` lists what is in
effect and was not made by the owner, oldest first: the things the assistant
learned, each with the numbers that let it in.

No change waits for a person, and nothing can approve one. Only the owner's routes
call ``promote``, ``rollback`` (as the owner), ``lock`` and ``unlock``;
only the kernel calls ``admit``, ``decline`` and ``settle``. The agent's tools
get ``propose`` through the surfaces that already exist (skill authoring,
self-build); none of them can grade, measure, or touch the audit.
Every step also lands in the owner's audit log.

**Locks.** The person can lock a parameter or a coding policy (``surfaces.LOCKABLE``).
What is locked stays exactly as it is for everything but the person: ``propose`` by
anyone else is refused (blocked, "the person locked this"), ``admit`` refuses a candidate,
``settle`` and every rollback that is not the owner's change nothing, and locking
declines the candidates that wait. The checks sit here, under the registry's own lock, so
a learner that ignores locks still cannot get through. The owner's own ``rollback`` works
as ever and leaves the lock in place. While the record of locks cannot be read, every
lockable target counts as locked (fail safe), and so it does while the person has
stopped self-improvement (:meth:`SelfChangeRegistry.set_stop`).
docs/self-improvement.md, "Locks".
"""

from __future__ import annotations

import contextlib
import difflib
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from dodaios.core.redact import redact_json

from .gate import FAIL, UNAVAILABLE, Draft, Gate, GateReport
from .store import DB_NAME, Change, ChangeStore
from .surfaces import ACTIVE_STATES, LOCKABLE, State, Surface, core_reasons, lock_key

log = logging.getLogger(__name__)

OWNER: Final = "owner"
#: Who moves a change on a measurement.
GATE: Final = "gate"
#: What a candidate of a measured surface waits for (``Change.waits``).
MEASUREMENT: Final = "measurement"
#: What a change waits for that nothing here can check or apply. It is never applied.
UNCHECKED: Final = "check"
#: ``ref`` prefix of changes mirrored from the self-build ledger.
MIRROR_PREFIX: Final = "build:"

#: Why a proposal on a locked target is blocked and a candidate is declined.
LOCKED_REASON: Final = "the person locked this"
#: Why nothing lockable changes while the record of locks cannot be read.
UNREADABLE_REASON: Final = "the record of the person's locks cannot be read"
#: Why nothing lockable changes while the person has stopped self-improvement.
STOPPED_REASON: Final = "the person stopped self-improvement"

Notify = Callable[[dict[str, Any]], None]
ExternalReverter = Callable[[Change], None]
Changed = Callable[[Change], None]


class SelfChangeError(RuntimeError):
    """A request the registry refuses (wrong state, unknown change, no handler)."""


class StaleEvidence(SelfChangeError):
    """The evidence was measured against a state the assistant is no longer in."""


class TargetLocked(SelfChangeError):
    """The target is locked (or its lock cannot be read): nothing but the person changes it."""


class NotLockable(SelfChangeError):
    """A lock was asked for something that is not a parameter or a coding policy."""


class UnknownTarget(SelfChangeError):
    """A lock was asked for a target this app knows nothing about."""


@dataclass(frozen=True, slots=True)
class LockSnapshot:
    """The locks as they were read once: ask it many times without reading again."""

    #: ``(surface, key) -> when it was set``; keys are today's names.
    held: dict[tuple[Surface, str], int]
    #: False when the record could not be read: every lockable target then counts as locked.
    readable: bool
    key_of: Callable[[Surface, str], str]
    #: The person stopped self-improvement: every lockable target counts as locked too.
    stopped: bool = False

    def covers(self, surface: Surface, target: str) -> bool:
        """True when nothing but the person may change ``target`` (also while unreadable)."""
        if surface not in LOCKABLE:
            return False
        if self.stopped or not self.readable:
            return True
        key = self.key_of(surface, target)
        if (surface, key) in self.held:
            return True
        if surface is Surface.CODING_POLICY:
            # A cell of a newer CLI version runs under the policy of the cell it follows
            # until it has its own (``dodaios.rsi.bind.active_policy``): a lock on an earlier
            # cell of the same chain holds it too.
            from dodaios.rsi.drift import predecessor

            return bool(predecessor(key, [k for (s, k) in self.held if s is surface]))
        return False

    def set_by_person(self, surface: Surface, target: str) -> bool:
        """True when the person locked it (what the page shows; never the fail-safe)."""
        return surface in LOCKABLE and (surface, self.key_of(surface, target)) in self.held

    def reason(self, surface: Surface, target: str) -> str:
        """Why ``target`` may not change, or "" when it may."""
        if not self.covers(surface, target):
            return ""
        if not self.readable:
            return UNREADABLE_REASON
        return STOPPED_REASON if self.stopped else LOCKED_REASON


class Handler(Protocol):
    """Reads and writes the live text of one surface. ``None`` means "does not exist".

    A handler may also offer ``resting() -> dict[str, str]``: the targets whose stored text
    has no effect, with why; after a take-back the registry takes back what rests then.
    """

    def read(self, target: str) -> str | None: ...

    def write(self, target: str, text: str | None) -> None: ...


@dataclass(slots=True)
class FileHandler:
    """A handler for surfaces that are one file each. ``resolve`` maps a target to its path."""

    resolve: Callable[[str], Path]

    def read(self, target: str) -> str | None:
        path = self.resolve(target)
        try:
            return path.read_bytes().decode("utf-8")
        except FileNotFoundError:  # a missing file is the "does not exist yet" state
            return None

    def write(self, target: str, text: str | None) -> None:
        path = self.resolve(target)
        if text is None:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.self_change.tmp")
        tmp.write_bytes(text.encode("utf-8"))  # byte-exact: a rollback restores the same bytes
        tmp.replace(path)


def make_diff(target: str, before: str | None, after: str | None) -> str:
    lines = difflib.unified_diff(
        (before or "").splitlines(keepends=True),
        (after or "").splitlines(keepends=True),
        fromfile=f"{target} (before)" if before is not None else "/dev/null",
        tofile=f"{target} (after)" if after is not None else "/dev/null",
    )
    text = "".join(lines)
    return text[:40_000]


def _origin(author: str) -> str:
    return "owner" if author == OWNER else "agent"


class SelfChangeRegistry:
    def __init__(
        self,
        data_dir: Path | str,
        *,
        gate: Gate | None = None,
        notify: Notify | None = None,
        audit: Callable[[], Any] | None = None,
        changed: Changed | None = None,
    ) -> None:
        self.store = ChangeStore(Path(data_dir) / DB_NAME)
        self._changed = changed
        self.gate = gate or Gate(self.store)
        self._handlers: dict[Surface, Handler] = {}
        #: A handler a proposal brought for one target; a later rollback reuses it.
        self._overrides: dict[tuple[Surface, str], Handler] = {}
        self._external: ExternalReverter | None = None
        #: ``ref`` prefix -> what takes back a change another store applied.
        self._reverters: dict[str, ExternalReverter] = {}
        self._notify = notify
        #: Has the person stopped self-improvement? (``dodaios.rsi.night.Night.paused``)
        self._stopped: Callable[[], bool] = lambda: False
        self._audit = audit
        self._lock = threading.RLock()

    # ------------------------------------------------------------ wiring

    def register_handler(self, surface: Surface, handler: Handler) -> None:
        self._handlers[surface] = handler

    def register_external_reverter(self, reverter: ExternalReverter) -> None:
        """Reverts changes another ledger owns (self-build artefacts), by their ``ref``."""
        self._external = reverter

    def register_reverter(self, prefix: str, reverter: ExternalReverter) -> None:
        """Reverts mirrored changes whose ``ref`` starts with ``prefix`` (a note in the memory)."""
        self._reverters[prefix] = reverter

    def _reverter_for(self, change: Change) -> ExternalReverter | None:
        for prefix, reverter in self._reverters.items():
            if change.ref.startswith(prefix):
                return reverter
        return None

    def set_stop(self, stopped: Callable[[], bool]) -> None:
        """The person's stop, asked here because every learner passes the registry."""
        self._stopped = stopped

    def set_notifier(self, notify: Notify | None) -> None:
        self._notify = notify

    def set_changed(self, changed: Changed | None) -> None:
        """Called with a change after it was recorded or moved (the app's live event)."""
        self._changed = changed

    def _tell(self, change: Change) -> Change:
        if self._changed is not None:
            try:
                self._changed(change)
            except Exception:  # noqa: BLE001 — a listener must never undo a recorded move
                log.info("self_change: the change listener failed", exc_info=True)
        return change

    def close(self) -> None:
        self.store.close()

    # ----------------------------------------------------------- helpers

    def _say(self, change: Change, text: str) -> None:
        if self.gate.measured(change.surface):
            # What is decided by measurement is the loop's own business: it never
            # writes into the conversation. The list shows it, with its evidence.
            return
        payload = {
            "kind": "self_change",
            "status": "done",
            "text": text,
            "change_id": change.id,
            "surface": change.surface.value,
            "state": change.state.value,
        }
        if self._notify is None:
            return
        try:
            self._notify(payload)
        except Exception:  # noqa: BLE001 — a notice must never undo a recorded decision
            log.info("self_change: notice not posted", exc_info=True)

    def _write_audit(self, entry: dict[str, Any]) -> None:
        """One line in the owner's audit log; the audit never costs the action."""
        try:
            audit = self._audit() if self._audit else None
            if audit is None:
                from dodaios.trust.audit import audit_log

                audit = audit_log()
            audit.record(entry)
        except Exception:  # noqa: BLE001 — the audit never costs the action
            log.info("self_change: audit not written", exc_info=True)

    def _log(self, change: Change, action: str, outcome: str, actor: str, note: str = "") -> None:
        self._write_audit(
            {
                "tool": "self_change",
                "action": action,
                "origin": _origin(change.author if action == "propose" else actor),
                "origin_detail": (change.author if action == "propose" else actor)[:200],
                "approval": "owner_click" if actor == OWNER else "none",
                "approval_by": actor if actor == OWNER else "",
                "outcome": outcome,
                "error": note if outcome in ("failed", "blocked") else "",
                "args_preview": f"{change.surface.value}:{change.target} v{change.version} "
                f"({change.id}) {note}"[:500],
            }
        )

    def _handler(self, surface: Surface, target: str = "") -> Handler:
        handler = self._overrides.get((surface, target)) or self._handlers.get(surface)
        if handler is None:
            raise SelfChangeError(f"nothing can apply or restore a {surface.value} change here")
        return handler

    @staticmethod
    def _label(change: Change) -> str:
        return f"{change.surface.value} {change.target!r}"

    # ----------------------------------------------------------- propose

    def propose(self, draft: Draft, *, handler: Handler | None = None) -> Change:
        """Record, gate and (when it may be) apply one change. Never raises on a refusal.

        ``handler`` replaces the surface's registered handler for this one write (a skill
        folder that is not the default one).
        """
        with self._lock:
            handler = handler or self._handlers.get(draft.surface)
            before = draft.before
            if before is None and handler is not None:
                before = handler.read(draft.target)
            if before == draft.after:
                raise SelfChangeError("the change does not change anything")
            if draft.author != OWNER:
                why = self.lock_reason(draft.surface, draft.target)
                if why:
                    # A refused proposal leaves nothing behind: not even the handler it brought.
                    return self._refuse_locked(draft, before, why)
            if handler is not None:
                self._overrides[(draft.surface, draft.target)] = handler
            reasons = core_reasons(draft.surface, draft.target, draft.after, draft.paths)
            report = self.gate.run(draft)
            core = bool(reasons)
            waits = ""
            if report.status == FAIL:
                state, note = State.BLOCKED, report.summary()
            elif core:
                state, note = State.BLOCKED, "; ".join(reasons)
            elif report.status == UNAVAILABLE or handler is None:
                state, waits = State.PROPOSED, UNCHECKED
                note = report.summary() or "no handler can apply it here"
            elif self.gate.measured(draft.surface):
                state, waits = State.PROPOSED, MEASUREMENT
                note = "a candidate: waits for its measurement"
            else:
                state, note = State.TRIAL, "passed the gate; on trial"
            change = self.store.add(
                surface=draft.surface,
                target=draft.target,
                before=before,
                after=draft.after,
                diff=make_diff(draft.target, before, draft.after),
                author=draft.author,
                turn=draft.turn,
                reason=draft.reason,
                state=State.PROPOSED if state is State.TRIAL else state,
                core=core,
                core_reasons=reasons,
                gate=report.public(),
                ref=draft.ref,
                waits=waits,
            )
            self.gate.record(change.id, report)
            if state is State.TRIAL:
                change = self._apply(
                    change, actor=draft.author, to=State.TRIAL, note=note, handler=handler
                )
            elif state is State.BLOCKED:
                change = self.store.move(change.id, State.BLOCKED, actor="gate", note=note)
            self._announce_proposal(change, report, note)
            return self._tell(change)

    def _refuse_locked(self, draft: Draft, before: str | None, why: str) -> Change:
        """Record a proposal on a locked target as blocked. Nothing is checked or applied."""
        change = self.store.add(
            surface=draft.surface,
            target=draft.target,
            before=before,
            after=draft.after,
            diff=make_diff(draft.target, before, draft.after),
            author=draft.author,
            turn=draft.turn,
            reason=draft.reason,
            state=State.BLOCKED,
            core=False,
            core_reasons=[],
            gate={},
            ref=draft.ref,
        )
        change = self.store.move(change.id, State.BLOCKED, actor="lock", note=why)
        # No notice into the conversation: a refused proposal is the loop's own business.
        self._log(change, "propose", "blocked", change.author, why)
        return self._tell(change)

    def _announce_proposal(self, change: Change, report: GateReport, note: str) -> None:
        label = self._label(change)
        if change.state is State.PROPOSED:
            # Not applied, and the person is neither asked nor told: a candidate waits
            # for its measurement, anything else cannot be checked here. Both are listed.
            outcome = "candidate" if change.waits == MEASUREMENT else "blocked"
            self._log(change, "propose", outcome, change.author, note)
        elif change.state is State.BLOCKED:
            failed = report.status == FAIL
            why = "it failed the regression check" if failed else "I may not change that"
            self._say(change, f"I did not change my {label}: {why} ({note}). Nothing is different.")
            self._log(change, "propose", "blocked", change.author, note)
        else:
            self._log(change, "propose", "executed", change.author, note)

    def _apply(
        self,
        change: Change,
        *,
        actor: str,
        to: State,
        note: str,
        handler: Handler | None = None,
    ) -> Change:
        handler = handler or self._handler(change.surface, change.target)
        try:
            self._pin_locked(change)
            handler.write(change.target, change.after)
        except Exception as exc:  # noqa: BLE001 — a failed write leaves the old version in place
            log.warning("self_change: apply failed for %s", change.id, exc_info=True)
            with contextlib.suppress(Exception):
                handler.write(change.target, change.before)
            moved = self.store.move(
                change.id, State.BLOCKED, actor="registry", note=f"apply failed: {exc}"
            )
            self._say(moved, f"I did not change my {self._label(moved)}: it could not be written.")
            return moved
        return self.store.move(change.id, to, actor=actor, note=note)

    def _pin_locked(self, change: Change) -> None:
        """A locked coding cell without a policy of its own runs under an earlier cell's.

        Before a policy changes, each locked cell gets the one it runs under as its own.
        """
        pin = getattr(self._handlers.get(change.surface), "pin", None)
        if callable(pin):
            for surface, key in self.lock_snapshot().held:
                if surface is change.surface and key != self._key(surface, change.target):
                    pin(key)

    # --------------------------------------------------- owner decisions

    def _get(self, change_id: str) -> Change:
        change = self.store.get(change_id)
        if change is None:
            raise SelfChangeError(f"unknown change {change_id}")
        return change

    def promote(self, change_id: str, actor: str = OWNER) -> Change:
        """Keep a change that is on trial.

        ``actor`` is the person (the default) or whoever the route says called it: the keep
        route is also in the app-action catalog, and the assistant's call is not the person's
        click. A locked target stays as it is, so nobody but the person keeps a trial on it.
        """
        with self._lock:
            change = self._get(change_id)
            why = self.lock_reason(change.surface, change.target) if actor != OWNER else ""
            if why:
                raise TargetLocked(why)
            if actor != OWNER:
                raise SelfChangeError("only the owner may promote a trial change")
            if change.state is not State.TRIAL:
                raise SelfChangeError(f"a {change.state.value} change is not on trial")
            moved = self.store.move(change.id, State.LIVE, actor=OWNER, note="kept by the owner")
            self._log(moved, "promote", "executed", OWNER)
            return self._tell(moved)

    # ------------------------------------------- decided by measurement

    def _record(self, change: Change, step: str, evidence: Any) -> None:
        body = redact_json(evidence.public(), labels=False, sort_keys=True)
        self.store.record_evidence(change.id, step, evidence.verdict.value, body)

    def _candidate(self, change_id: str) -> Change:
        change = self._get(change_id)
        if change.state is not State.PROPOSED or change.waits != MEASUREMENT:
            raise SelfChangeError(f"{change_id} is not a candidate that waits for a measurement")
        return change

    def admit(self, change_id: str, evidence: Any, *, live: str) -> Change:
        """The kernel's gate lets a candidate in: applied, on trial.

        ``live`` is the fingerprint id of the assistant right now. The evidence
        names the state it was measured against; when the two differ (another
        change went in meanwhile) nothing is applied and the candidate has to be
        measured again, so two changes that were each better alone are never
        combined unmeasured.
        """
        with self._lock:
            # Checked here, under the registry's lock, after the measurement: a lock the
            # person set while it ran still wins. Before the candidate check, so a candidate
            # that locking just declined is refused as locked, not as "not a candidate".
            held = self._get(change_id)
            why = self.lock_reason(held.surface, held.target)
            if why:
                raise TargetLocked(why)
            change = self._candidate(change_id)
            if not evidence.accepted:
                raise SelfChangeError("only accepting evidence lets a change in")
            if evidence.baseline != live:
                raise StaleEvidence("the assistant changed since this was measured")
            handler = self._handler(change.surface, change.target)
            if handler.read(change.target) != change.before:
                note = "the target changed since the proposal"
                moved = self.store.move(change.id, State.BLOCKED, actor=GATE, note=note)
                self._log(moved, "admit", "blocked", GATE, note)
                return self._tell(moved)
            self._record(change, "admit", evidence)
            note = evidence.reason or "measured better; on trial"
            applied = self._apply(change, actor=GATE, to=State.TRIAL, note=note)
            done = applied.state is State.TRIAL
            self._log(applied, "admit", "executed" if done else "failed", GATE, applied.note)
            return self._tell(applied)

    def decline(self, change_id: str, evidence: Any) -> Change:
        """The measurement says the candidate is not better: it is never applied."""
        with self._lock:
            held = self._get(change_id)
            why = self.lock_reason(held.surface, held.target)
            if why:
                raise TargetLocked(why)  # locking declined it already, or the lock is unreadable
            change = self._candidate(change_id)
            if evidence.accepted:
                raise SelfChangeError("accepting evidence does not decline a change")
            self._record(change, "decline", evidence)
            note = evidence.reason or "measured, and not better"
            moved = self.store.move(change.id, State.BLOCKED, actor=GATE, note=note)
            self._log(moved, "decline", "blocked", GATE, note)
            return self._tell(moved)

    def settle(self, change_id: str, evidence: Any) -> Change:
        """A second measurement, on other tasks, about a change that is in effect.

        Accepting evidence confirms a change on trial (it becomes ``live``; a
        live one stays). Rejecting evidence takes the change back, with every
        newer change on the same target, to the exact text from before.
        """
        with self._lock:
            change = self._get(change_id)
            if change.state not in ACTIVE_STATES:
                raise SelfChangeError(f"a {change.state.value} change is not in effect")
            if change.author == OWNER:
                raise SelfChangeError("a change the owner made is not decided by measurement")
            if self.lock_reason(change.surface, change.target):
                # Neither taken back nor confirmed, and no evidence is kept: a change on
                # trial stays on trial and in effect, a live one stays live. Only the
                # person's own undo moves it.
                return change
            self._record(change, "settle", evidence)
            if not evidence.accepted:
                note = evidence.reason or "did not hold on new tasks"
                done = self.rollback(change.id, actor=GATE)
                self.store.set_note(change.id, note)
                self._log(done[-1], "settle", "reverted", GATE, note)
                return self._get(change.id)
            if change.state is State.LIVE:
                return change
            note = evidence.reason or "held on new tasks"
            moved = self.store.move(change.id, State.LIVE, actor=GATE, note=note)
            self._log(moved, "settle", "executed", GATE, note)
            return self._tell(moved)

    def candidates(self) -> list[Change]:
        """Changes that wait for a measurement, oldest first."""
        waiting = self.store.list(states=(State.PROPOSED,), limit=1000)
        return sorted((c for c in waiting if c.waits == MEASUREMENT), key=lambda c: c.seq)

    def learned(self) -> list[Change]:
        """Everything in effect that the owner did not make, in the order it went in."""
        active = [
            c for c in self.store.list(states=tuple(ACTIVE_STATES), limit=5000) if c.author != OWNER
        ]
        return sorted(active, key=lambda c: self.store.first_application(c.id)[1])

    def learned_ids(self) -> tuple[str, ...]:
        """Ids of the learned changes in effect (what a fingerprint lists)."""
        return tuple(c.id for c in self.learned())

    def stack(self) -> list[dict[str, Any]]:
        """The learned changes in effect, oldest first, each with its measurements."""
        out: list[dict[str, Any]] = []
        for change in self.learned():
            row = change.public()
            row["since_ms"] = self.store.applied_ms(change.id)
            row["evidence"] = self.store.evidence(change.id)
            out.append(row)
        return out

    # ---------------------------------------------------------- rollback

    def _newer_active(self, change: Change) -> list[Change]:
        return [
            c
            for c in self.store.list(states=tuple(ACTIVE_STATES), limit=500)
            if c.surface is change.surface and c.target == change.target and c.seq > change.seq
        ]

    def _revert_one(self, change: Change, actor: str) -> Change:
        if actor != OWNER:
            why = self.lock_reason(change.surface, change.target)
            if why:
                raise TargetLocked(why)
        mirrored = self._reverter_for(change)
        if mirrored is not None:
            mirrored(change)
        elif change.ref.startswith(MIRROR_PREFIX):
            if self._external is None:
                raise SelfChangeError("nothing can revert this self-built change here")
            self._external(change)
        else:
            handler = self._handler(change.surface, change.target)
            self._pin_locked(change)
            handler.write(change.target, change.before)
        moved = self.store.move(change.id, State.REVERTED, actor=actor, note="rolled back")
        self._log(moved, "rollback", "executed", actor)
        return self._tell(moved)

    def rollback(self, change_id: str, actor: str = OWNER) -> list[Change]:
        """Restore the exact text from before this change (newer changes on the target go first)."""
        with self._lock:
            change = self._get(change_id)
            if change.state not in ACTIVE_STATES:
                raise SelfChangeError(f"a {change.state.value} change is not in effect")
            newer = sorted(self._newer_active(change), key=lambda c: -c.seq)
            done = [self._revert_one(c, actor) for c in newer]
            done.append(self._revert_one(change, actor))
            self._say(done[-1], f"I put my {self._label(change)} back to how it was before.")
            self._revert_resting(change.surface)
            return done

    def _revert_resting(self, surface: Surface) -> list[Change]:
        """After a take-back: a learned change still in effect whose value its handler now
        says has no effect (``resting()``, as a value of Folio's rules that could only stand
        beside the one taken back) is taken back too, the newest first, with the handler's
        reason, so nothing is called in effect that has none. A locked one stays. A handler
        without ``resting`` has nothing that rests."""
        handler = self._handlers.get(surface)
        resting = getattr(handler, "resting", None)
        done: list[Change] = []
        while handler is not None and resting is not None:
            why = resting()
            active = self.store.list(states=tuple(ACTIVE_STATES), limit=500)
            found = next(
                (
                    c
                    for c in sorted(active, key=lambda c: -c.seq)
                    if c.surface is surface
                    and why.get(c.target)
                    and handler.read(c.target) == c.after
                    and not self.lock_reason(surface, c.target)
                ),
                None,
            )
            if found is None:
                return done
            note = f"no effect once another value was taken back: {why[found.target]}"[:500]
            moved = self._revert_one(found, GATE)
            self.store.set_note(moved.id, note)
            done.append(moved)
        return done

    def rollback_since(self, since_ms: int, actor: str = OWNER) -> list[Change]:
        """Revert every change still in effect that was recorded at or after ``since_ms``."""
        with self._lock:
            active = [
                c
                for c in self.store.list(since_ms=since_ms, states=tuple(ACTIVE_STATES), limit=1000)
            ]
            done: list[Change] = []
            locks = self.lock_snapshot()
            for change in sorted(active, key=lambda c: -c.seq):
                if actor != OWNER and locks.covers(change.surface, change.target):
                    continue  # a locked target is taken back by the person alone
                if self.store.get(change.id).state in ACTIVE_STATES:  # type: ignore[union-attr]
                    done.append(self._revert_one(change, actor))
            if done:
                self._say(done[0], f"I reverted {len(done)} of my own changes since you asked.")
            for surface in {c.surface for c in done}:
                self._revert_resting(surface)
            return done

    # ------------------------------------------------------------- locks

    def _key(self, surface: Surface, target: str) -> str:
        """The key a lock on ``target`` is kept under: its cell, or today's parameter name."""
        key = lock_key(surface, target)
        follow = getattr(self._handlers.get(surface), "lock_key", None)
        if callable(follow):
            try:
                return str(follow(key))
            except Exception:  # noqa: BLE001  # broad-except: a handler's own lookup; the name is its own key
                log.info("self_change: no lock key for %r", key, exc_info=True)
        return key

    def lock_snapshot(self) -> LockSnapshot:
        """Read the locks once. Keys go to today's names, so a renamed parameter keeps its lock."""
        with self._lock:
            rows, readable = self.store.locks()
        held: dict[tuple[Surface, str], int] = {}
        for raw, key, set_ms in rows:
            try:
                surface = Surface(raw)
            except ValueError:
                continue  # a surface only a newer app knows: this app never changes it
            if surface not in LOCKABLE:
                continue
            slot = (surface, self._key(surface, key))
            held[slot] = min(held.get(slot, set_ms), set_ms)
        return LockSnapshot(held, readable, self._key, self._stop_set())

    def _stop_set(self) -> bool:
        try:
            return self._stopped()
        except Exception:  # noqa: BLE001  # broad-except: an unreadable stop holds, like an unreadable lock
            log.warning("self_change: the person's stop could not be read; it holds", exc_info=True)
            return True

    def lock_reason(self, surface: Surface, target: str) -> str:
        """Why nothing but the person may change ``target`` right now; "" when it may be."""
        if surface not in LOCKABLE:
            return ""
        return self.lock_snapshot().reason(surface, target)

    def is_locked(self, surface: Surface, target: str) -> bool:
        """True when no learner may change ``target`` (also while the record is unreadable)."""
        return bool(self.lock_reason(surface, target))

    def locks(self) -> list[dict[str, Any]]:
        """Every lock the person set, oldest first, as ``surface``, ``target`` (key), ``set_ms``."""
        snapshot = self.lock_snapshot()
        found = sorted(snapshot.held.items(), key=lambda item: (item[1], item[0][1]))
        return [
            {"surface": surface.value, "target": key, "set_ms": set_ms}
            for (surface, key), set_ms in found
        ]

    def knows_target(self, surface: Surface, target: str) -> bool:
        """True when this app has something under ``target`` today (a lock can rest without it)."""
        known = getattr(self._handlers.get(surface), "knows", None)
        try:
            return bool(callable(known) and known(lock_key(surface, target)))
        except Exception:  # noqa: BLE001  # broad-except: a handler that cannot say does not know it
            log.info("self_change: could not tell whether %r exists", target, exc_info=True)
            return False

    def _exists(self, surface: Surface, key: str) -> bool:
        if self.knows_target(surface, key):
            return True
        return any(
            c.surface is surface and self._key(surface, c.target) == key
            for c in self.store.list(limit=5000)
        )

    def _log_lock(self, action: str, surface: Surface, key: str, note: str = "") -> None:
        self._write_audit(
            {
                "tool": "self_change",
                "action": action,
                "origin": "owner",
                "origin_detail": OWNER,
                "approval": "owner_click",
                "approval_by": OWNER,
                "outcome": "executed",
                "error": "",
                "args_preview": f"{surface.value}:{key} {note}"[:500],
            }
        )

    def _tell_lock(self, surface: Surface, key: str) -> None:
        """Tell an open page that the locks changed: the existing "changed" event, no notice."""
        now = int(time.time() * 1000)
        self._tell(
            Change(
                id="lock",
                surface=surface,
                target=key,
                version=0,
                before=None,
                after=None,
                diff="",
                author=OWNER,
                turn="",
                reason="",
                state=State.LIVE,
                core=False,
                core_reasons=[],
                gate={},
                note="",
                ref="lock",
                created_ms=now,
                updated_ms=now,
            )
        )

    def _readable_locks(self) -> list[tuple[str, str, int]]:
        """The lock rows, for the person's lock or unlock; refused while they cannot be read.

        Nothing is written to a record that cannot be read, and nothing is ever started
        afresh: that would end the person's older locks without a word. The fail-safe holds
        meanwhile (every lockable target counts as locked), and the person's undo still works.
        """
        rows, state = self.store.locks_state()
        if state == "busy":
            raise SelfChangeError("the lock record is busy at the moment: try again")
        if state != "ok":
            raise SelfChangeError(
                "the record of your locks cannot be read, so nothing can be locked or "
                "unlocked until it can; nothing the assistant could change is changed meanwhile"
            )
        return rows

    def lock(self, surface: Surface | str, target: str, actor: str = OWNER) -> bool:
        """The person locks ``target``. ``True`` when it was not locked before (idempotent).

        Candidates that wait for ``target`` are declined (with the fixed reason; no model
        call was spent on them). Raises :class:`NotLockable` for anything but a parameter
        or a coding policy, :class:`UnknownTarget` for a name nothing here knows.
        """
        if actor != OWNER:
            raise SelfChangeError("only the person can lock")
        with self._lock:
            kind = self._surface_of(surface)
            if not target or not target.strip():
                raise UnknownTarget("there is nothing to lock without a name")
            key = self._key(kind, target)
            if not self._exists(kind, key):
                raise UnknownTarget(f"nothing called {target!r} can be locked here")
            self._readable_locks()
            snapshot = self.lock_snapshot()
            added = False
            if not snapshot.set_by_person(kind, key):
                try:
                    added = self.store.add_lock(kind.value, key)
                except sqlite3.Error as exc:
                    raise SelfChangeError("the lock could not be written") from exc
            declined = self._decline_waiting(kind, key)
            if added:
                self._log_lock("lock", kind, key)
            if added or declined:
                self._tell_lock(kind, key)
            return added

    def unlock(self, surface: Surface | str, target: str, actor: str = OWNER) -> bool:
        """The person lifts a lock. ``True`` when there was one (idempotent).

        A target that no longer exists can be unlocked too. While the record cannot be read
        nothing is unlocked (:meth:`_readable_locks`).
        """
        if actor != OWNER:
            raise SelfChangeError("only the person can unlock")
        with self._lock:
            kind = self._surface_of(surface)
            key = self._key(kind, target)
            rows = self._readable_locks()
            # A lock kept under an earlier name of the same parameter goes too.
            names = [
                stored
                for raw, stored, _ in rows
                if raw == kind.value and self._key(kind, stored) == key
            ]
            try:
                removed = self.store.remove_locks(kind.value, names) if names else 0
            except sqlite3.Error as exc:
                raise SelfChangeError("the lock could not be lifted") from exc
            if removed:
                self._log_lock("unlock", kind, key)
                self._tell_lock(kind, key)
            return bool(removed)

    @staticmethod
    def _surface_of(surface: Surface | str) -> Surface:
        try:
            kind = Surface(surface)
        except ValueError as exc:
            raise UnknownTarget(f"nothing of kind {surface!r} can be locked") from exc
        if kind not in LOCKABLE:
            raise NotLockable(
                f"a {kind.value} cannot be locked: only a setting the assistant tunes "
                "and how it steers coding agents can be"
            )
        return kind

    def _decline_waiting(self, surface: Surface, key: str) -> list[Change]:
        """Decline every candidate that waits for a measurement on the locked target."""
        done: list[Change] = []
        for change in self.candidates():
            if change.surface is surface and self._key(surface, change.target) == key:
                moved = self.store.move(change.id, State.BLOCKED, actor=OWNER, note=LOCKED_REASON)
                self._log(moved, "decline", "blocked", OWNER, LOCKED_REASON)
                done.append(self._tell(moved))
        return done

    # ---------------------------------------------- self-build mirror

    def note_external(
        self,
        *,
        surface: Surface,
        ref: str,
        title: str,
        state: State,
        author: str,
        gate: dict[str, Any] | None = None,
        core: bool = False,
    ) -> Change:
        """Mirror a change another ledger applied and checked itself (a self-built artefact).

        The registry never applies these; it records them with their proof, keeps the state
        in step and reverts them through the owner of the artefact.
        """
        with self._lock:
            if not ref:
                raise SelfChangeError("a mirrored change needs a ref")
            existing = self.store.by_ref(ref)
            if author != OWNER:
                why = self.lock_reason(
                    surface, existing.target if existing is not None else ref
                ) or (
                    self.lock_reason(existing.surface, existing.target)
                    if existing is not None
                    else ""
                )
                if why:
                    raise TargetLocked(why)
            if existing is None:
                added = self.store.add(
                    surface=surface,
                    target=ref,
                    before=None,
                    after=None,
                    diff="",
                    author=author,
                    turn="",
                    reason=title,
                    state=state,
                    core=core,
                    core_reasons=[],
                    gate=gate or {},
                    ref=ref,
                )
                outcome = "executed" if state in ACTIVE_STATES else state.value
                self._log(added, "propose", outcome, author, title)
                return added
            if existing.state is not state:
                if gate:
                    self.store.set_gate(existing.id, gate)
                return self.move_external(existing.id, state, actor=author, note=title[:200])
            return existing

    def move_external(self, change_id: str, state: State, *, actor: str, note: str) -> Change:
        """A mirrored change moved in the ledger that owns it: kept in step, and audited."""
        with self._lock:
            moved = self.store.move(change_id, state, actor=actor, note=note)
            action = {State.LIVE: "promote", State.REVERTED: "rollback"}.get(state, "settle")
            self._log(moved, action, "executed", actor, note)
            return moved

    # ------------------------------------------------------------- reads

    def list(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return [c.public() for c in self.store.list(limit=limit)]

    def detail(self, change_id: str) -> dict[str, Any]:
        change = self._get(change_id)
        out = change.public(with_text=True)
        out["history"] = self.store.history(change_id)
        out["evaluations"] = self.store.evaluations(change_id=change_id)
        out["evidence"] = self.store.evidence(change_id)
        return out

    def summary(self) -> dict[str, Any]:
        """The numbers theory criterion 14 asks for."""
        rows = self.store.list(limit=5000)
        count = lambda *states: sum(1 for r in rows if r.state in states)  # noqa: E731
        candidates = sum(1 for r in rows if r.state is State.PROPOSED and r.waits == MEASUREMENT)
        return {
            "total": len(rows),
            # Never applied: nothing can check them, or (from an earlier version,
            # which asked the owner) nobody was asked any more.
            "not_applied": count(State.PROPOSED) - candidates,
            "candidates": candidates,
            "on_trial": count(State.TRIAL),
            "live": count(State.LIVE),
            "reverted": count(State.REVERTED),
            "blocked": count(State.BLOCKED),
            "now_ms": int(time.time() * 1000),
        }
