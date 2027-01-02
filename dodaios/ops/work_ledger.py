"""WorkLedger — one read-only view over the person's running work.

Missions, workflows and attention items live in different stores with
different shapes. The ledger does not know them: each source is an injected
callable returning plain dicts, so the same snapshot feeds the Command
Center route, a daily briefing and tests without touching any store.

A source row is a dict with any of::

    {"id": ..., "title": ..., "state": ..., "kind": ..., "detail": ...,
     "updated_ms": ...}

Missing keys get honest defaults. ``daily_briefing`` is deterministic: the
same entries always render the same text, ordered by state severity then
newest update — no wall clock, no randomness.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final

log = logging.getLogger(__name__)

#: States that mean "a person has to look at this", most urgent first.
ATTENTION_STATES: Final[tuple[str, ...]] = (
    "needs_input",
    "waiting_approval",
    "waiting_capacity",
    "blocked",
    "failed",
    "error",
)

#: Fallback order for states the attention list does not name: running work
#: before queued work before finished work.
_STATE_ORDER: Final[tuple[str, ...]] = (
    "running",
    "queued",
    "pending",
    "scheduled",
    "paused",
    "completed",
    "done",
    "succeeded",
    "approved",
    "cancelled",
    "canceled",
    "timed_out",
    "timeout",
)


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """One unit of work, normalized across sources."""

    kind: str
    ref_id: str
    title: str
    state: str
    detail: str = ""
    updated_ms: int = 0

    @property
    def needs_attention(self) -> bool:
        return self.state in ATTENTION_STATES


Source = Callable[[], Iterable[dict[str, Any]]]


def _entry(raw: dict[str, Any], *, default_kind: str) -> LedgerEntry | None:
    ref_id = str(raw.get("id") or raw.get("ref_id") or "").strip()
    if not ref_id:
        return None
    return LedgerEntry(
        kind=str(raw.get("kind") or default_kind),
        ref_id=ref_id,
        title=" ".join(str(raw.get("title") or raw.get("prompt") or ref_id).split())[:200],
        state=str(raw.get("state") or "unknown").strip().lower(),
        detail=" ".join(str(raw.get("detail") or "").split())[:300],
        updated_ms=int(raw.get("updated_ms") or raw.get("updated_at_ms") or 0),
    )


def _sort_key(entry: LedgerEntry) -> tuple[int, int, str]:
    try:
        rank = ATTENTION_STATES.index(entry.state)
    except ValueError:  # not an attention state: try the fallback order
        try:
            rank = len(ATTENTION_STATES) + _STATE_ORDER.index(entry.state)
        except ValueError:  # unknown state sorts last
            rank = len(ATTENTION_STATES) + len(_STATE_ORDER)
    # Newest first inside a rank; the negated ms keeps the sort ascending.
    return (rank, -entry.updated_ms, entry.ref_id)


@dataclass(slots=True)
class WorkLedger:
    """Aggregates work items from named read-only sources."""

    _sources: dict[str, Source] = field(default_factory=dict)

    @classmethod
    def from_sources(cls, **sources: Source) -> WorkLedger:
        """``WorkLedger.from_sources(missions=fn, workflows=fn, ...)``."""
        return cls(dict(sources))

    def entries(self) -> list[LedgerEntry]:
        """Every entry of every source, attention-first then newest."""
        found: list[LedgerEntry] = []
        for kind, source in self._sources.items():
            try:
                rows = source() or ()
            except Exception as exc:  # noqa: BLE001 # broad-except: one broken store must not blank the ledger
                log.debug("WorkLedger ignored failing source %s: %s", kind, exc)
                continue
            for raw in rows:
                if isinstance(raw, dict):
                    entry = _entry(raw, default_kind=kind)
                    if entry is not None:
                        found.append(entry)
        return sorted(found, key=_sort_key)

    def counts(self) -> dict[str, int]:
        """Entries per state, for badges and the briefing header."""
        totals: dict[str, int] = {}
        for entry in self.entries():
            totals[entry.state] = totals.get(entry.state, 0) + 1
        return dict(sorted(totals.items()))

    def needs_attention(self) -> list[LedgerEntry]:
        return [e for e in self.entries() if e.needs_attention]

    def daily_briefing(self) -> str:
        """A deterministic plain-text morning brief of the ledger.

        Sections: what needs a person, what is running, what is queued.
        Empty sections are named, never silently dropped — an empty ledger
        still says so.
        """
        entries = self.entries()
        lines = ["Daily briefing"]
        totals: dict[str, int] = {}
        for entry in entries:
            totals[entry.state] = totals.get(entry.state, 0) + 1
        totals = dict(sorted(totals.items()))
        if totals:
            summary = ", ".join(f"{n} {state}" for state, n in totals.items())
            lines.append(f"{len(entries)} open item(s): {summary}.")
        else:
            lines.append("Nothing on the ledger.")
        sections = (
            ("Needs you", [e for e in entries if e.needs_attention]),
            ("Running", [e for e in entries if e.state in ("running", "in_progress")]),
            ("Queued", [e for e in entries if e.state in ("queued", "pending", "scheduled")]),
        )
        for title, group in sections:
            lines.append("")
            lines.append(f"{title} ({len(group)})")
            for entry in group:
                line = f"- [{entry.kind}] {entry.title} ({entry.state})"
                if entry.detail:
                    line += f" — {entry.detail}"
                lines.append(line)
        return "\n".join(lines) + "\n"
