"""What a run that did not merge still reached or showed.

A failed attempt at one goal is often a successful demonstration of another: a
declined run established that the feature exists already, a closed one left a
check that passed. When a run ends ``failed``, ``closed``, ``rejected`` or
``declined``, the lesson "what went wrong" gets a second entry beside it, "what
this run established", written here.

Only facts Folio holds go into it, and no model is asked:

* the coding agent's closing explanation of a declined run;
* the files that explanation names and that exist in the project (looked up
  on disk before the worktree goes);
* the commands that passed when Folio ran them against the run's change;
* the number Folio measured itself before an experiment's run.

When none of these is there, nothing is written. A lesson of this kind is found
by the same word search as a warning (``store.recall``) and is shown to a later
coding agent under a heading of its own (``builder.compose_prompt``). The entry
of a declined run also carries the proposal's title as its *finding*: a later
proposal for the same finding is not stored again (``store.settled``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .store import FolioStore, Proposal, Run

KIND: Final[str] = "established"
#: How the end of a run reads in an entry.
ENDS: Final[dict[str, str]] = {
    "failed": "a failed run",
    "closed": "a run closed without a merge",
    "rejected": "a run the person rejected",
    "declined": "a run the coding agent declined",
}
#: An entry names at most this many files and commands: enough to find the place again,
#: short enough that the explanation still fits into one entry.
MAX_FILES: Final[int] = 6
MAX_CHECKS: Final[int] = 4
#: The explanation is kept whole in the run's note; an entry quotes this much of it.
EXPLANATION_CHARS: Final[int] = 500
#: Words of an explanation looked up on disk at most: a long text must not become a scan.
_MAX_CANDIDATES: Final[int] = 40

_PATHISH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/\\]*")
_PASSED: Final[re.Pattern[str]] = re.compile(r"^`(?P<command>.+)` passed in \d+ s$")


@dataclass(frozen=True, slots=True)
class Entry:
    text: str
    #: The proposal title this entry settles; empty when it settles nothing.
    finding: str = ""


def named_files(text: str, root: str | Path) -> list[str]:
    """The files ``text`` names that exist under ``root`` (blocking: looks on disk)."""
    folder = Path(root)
    if not text or not str(root) or not folder.is_dir():
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _PATHISH.finditer(text):
        word = match.group(0).rstrip(".").replace("\\", "/")
        if word in seen or ("/" not in word and "." not in word):
            continue
        seen.add(word)
        if len(seen) > _MAX_CANDIDATES:
            break
        path = Path(word)
        if path.is_absolute() or ".." in path.parts:
            continue
        if (folder / path).is_file():
            found.append(word)
            if len(found) >= MAX_FILES:
                break
    return found


def passed_checks(store: FolioStore, run: Run) -> list[str]:
    """The commands that passed when Folio ran them against this run's change."""
    commands = [check.command for check in store.checks(run.project) if check.origin == run.id]
    for line in str(run.data.get("tests") or "").splitlines():
        found = _PASSED.match(line.strip())
        if found and found.group("command") not in commands:
            commands.append(found.group("command"))
    return commands[:MAX_CHECKS]


def measured(store: FolioStore, proposal: Proposal) -> str:
    """What Folio counted itself before the run of a researched experiment, or ``""``."""
    kind, _, rest = proposal.dedupe.partition(":")
    if kind != "investigation":
        return ""
    wanted = rest.partition(":")[0]
    item = next((i for i in store.investigations(proposal.project) if i.id == wanted), None)
    if item is None:
        return ""
    count = item.data.get("baseline")
    decision = item.data.get("decision")
    metric = decision.get("metric") if isinstance(decision, dict) else None
    if isinstance(count, bool) or not isinstance(count, int) or not isinstance(metric, dict):
        return ""
    path, literal = str(metric.get("path") or ""), str(metric.get("literal") or "")
    if not path or not literal:
        return ""
    return f'{count} lines of {path} held "{literal}" before the run'


def entry(
    store: FolioStore,
    run: Run,
    proposal: Proposal,
    *,
    end: str,
    explanation: str = "",
    files: list[str] | None = None,
) -> Entry | None:
    """The entry for a run that ended as ``end``; ``None`` when nothing checkable is there."""
    facts: list[str] = []
    explanation = " ".join(explanation.split())
    settles = end == "declined" and bool(explanation)
    if settles:
        shown = explanation[:EXPLANATION_CHARS]
        facts.append(f"the coding agent changed nothing and said why: {shown}")
        if files:
            facts.append("these files it named exist: " + ", ".join(files[:MAX_FILES]))
    commands = passed_checks(store, run)
    if commands:
        listed = ", ".join(f"`{command}`" for command in commands)
        facts.append(f"these checks passed on its change before it ended: {listed}")
    number = measured(store, proposal)
    if number:
        facts.append(number)
    if not facts:
        return None
    text = f"{proposal.title}: {ENDS[end]} established: " + "; ".join(facts)
    return Entry(text, proposal.title if settles else "")


def record(
    store: FolioStore,
    run: Run,
    proposal: Proposal,
    *,
    end: str,
    explanation: str = "",
    files: list[str] | None = None,
) -> bool:
    """Write the run's entry beside its warning; False when it established nothing."""
    found = entry(store, run, proposal, end=end, explanation=explanation, files=files)
    if found is None:
        return False
    store.add_lesson(run.project, found.text, run=run.id, kind=KIND, finding=found.finding)
    return True
