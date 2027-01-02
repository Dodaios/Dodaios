"""Coding threads whose own records grow the way a busy agent's do.

``BusyThread`` stands in for one IDE thread of the chat store: a list of
stored events that only grows, read back the way ``AgentChatStore.list_events``
reads them (every row decoded from JSON again), with ``last_seq`` as its stamp.
Each call it adds is one shell command of the mix the status reader really
meets: ``cd`` chains, quoted shell wrappers of every OS, ``git -C``, test runs
and ``gh`` calls, each with some output.

Nothing here starts a process or reaches a network.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from dodaios.agentic_ide.session_branches import PaneBranchRecord

_POWERSHELL = '"C:\\windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command '


_MESSAGE = (
    "Keep the reader quick while agents work\n\n"
    + "A record is read again as it grows, and the old lines are not taken apart again. " * 6
)


def _commands(folder: str, number: int) -> list[str]:
    """Shell commands of the length and quoting agents really record."""
    return [
        f"cd {folder} && git status --short && git diff --stat",
        f"git add -A && git commit -q -m \"$(cat <<'EOF'\nStep {number}: {_MESSAGE}\nEOF\n)\"",
        f"{_POWERSHELL}'git log --oneline -5; python -m pytest tests/unit/x_{number}.py -q; "
        f"Get-ChildItem -Recurse -Filter \"*.py\" | Select-String -Pattern \"step_{number}\"'",
        f"python -m pytest tests/unit/agentic_ide -q -k 'part_{number} and not slow' "
        f"--maxfail=3 -p no:cacheprovider 2>&1 | tail -40 && git diff --name-only HEAD~1",
        f"git fetch origin main && git rebase origin/main && "
        f"git push -u origin agent/topic-{number}",
        f'rg -n "def handler_{number}" dodaios | head -20 && git grep -n "step_{number}" -- "*.py"',
        f"gh pr view {number} --json state,mergeStateStatus,statusCheckRollup "
        f"--jq '.statusCheckRollup[] | select(.conclusion != \"SUCCESS\") | .name'",
        f"bash -lc 'for f in $(git ls-files \"*.md\"); do wc -l \"$f\"; done | sort -n | "
        f"tail -5 && git log -1 --format=%H && echo run {number}'",
    ]


class BusyThread:
    """One thread's growing record of tool calls."""

    def __init__(self, session_id: str, folder: Path, *, started_ms: int = 1_000_000) -> None:
        self.session_id = session_id
        self.folder = str(folder)
        self._rows: list[tuple[int, str, str]] = []
        self._lock = threading.Lock()
        self._clock_ms = started_ms
        self._calls = 0

    def grow(self, calls: int) -> None:
        """Add ``calls`` finished shell calls to the record."""
        rows = []
        for _ in range(calls):
            number = self._calls
            self._calls += 1
            mix = _commands(self.folder, number)
            command = mix[number % len(mix)]
            call_id = f"{self.session_id}-{number}"
            call = {"call_id": call_id, "name": "Bash", "input": {"command": command}}
            output = f"ok {number}\n" + "line of tool output\n" * 25
            result = {"call_id": call_id, "output": output, "is_error": False}
            self._clock_ms += 1500
            rows.append((self._clock_ms, "tool_call", json.dumps(call)))
            rows.append((self._clock_ms + 900, "tool_result", json.dumps(result)))
        with self._lock:
            self._rows.extend(rows)

    def last_seq(self) -> int:
        with self._lock:
            return len(self._rows)

    def list_events(self, after_seq: int = 0) -> list[dict[str, Any]]:
        """Every stored event after ``after_seq``, decoded again as the store does."""
        with self._lock:
            rows = self._rows[after_seq:]
        return [
            {"seq": after_seq + index + 1, "ts_ms": ts_ms, "kind": kind, "payload": json.loads(raw)}
            for index, (ts_ms, kind, raw) in enumerate(rows)
        ]

    def record(self) -> PaneBranchRecord:
        """What ``thread_branch_record`` builds for this thread."""
        return PaneBranchRecord(
            pane="thread",
            history_id=self.session_id,
            folder=self.folder,
            agent="",
            started_at=0,
            events=self.list_events,
            events_stamp=self.last_seq,
            saved_prs=lambda: [],
            on_prs=lambda items: None,
        )


def busy_threads(root: Path, count: int, *, calls: int) -> list[BusyThread]:
    """``count`` threads with ``calls`` calls each, all working in ``root``."""
    threads = [BusyThread(f"busy-{index:02d}", root) for index in range(count)]
    for thread in threads:
        thread.grow(calls)
    return threads
