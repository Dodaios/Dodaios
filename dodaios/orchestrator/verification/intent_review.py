"""Review evidence is limited to complete lines visible in the reviewer's patch."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from .senior_contracts import IntentFinding, ProjectDecision

_HUNK = re.compile(r"^@@ -([0-9]{1,10})(?:,([0-9]{1,10}))? \+([0-9]{1,10})(?:,([0-9]{1,10}))? @@")
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")


def context(
    intent: str,
    decisions: Sequence[ProjectDecision],
    done_when: str,
    checks: Mapping[str, Any] | None,
) -> str:
    """Supply the original intent independently of any shortened worker order."""
    rules = [
        {"id": d.id, "rule": d.rule, "reason": d.reason, "paths": d.paths}
        for d in decisions
        if d.status == "active"
    ]
    return (
        f"USER INTENT:\n{intent[:4000] or '(not recorded)'}\n\n"
        f"ACTIVE PROJECT DECISIONS:\n{json.dumps(rules, ensure_ascii=False)[:4000]}\n\n"
        f"DONE WHEN:\n{done_when[:3000] or '(not recorded)'}\n\n"
        f"CHECK RESULTS:\n{json.dumps(checks or {}, ensure_ascii=False)[:3000]}"
    )


def visible_diff(diff: str, limit: int) -> str:
    if len(diff) <= limit:
        return diff
    return diff[:limit].rpartition("\n")[0] + "\n[diff cut here]"


def _path(raw: str, side: str) -> str:
    # Git quotes non-ASCII names using the octal bytes of their UTF-8 encoding.
    raw = raw.removesuffix("\t")
    if raw.startswith('"') and raw.endswith('"'):
        try:
            raw = re.sub(
                rb"\\([0-3][0-7]{2})", lambda m: bytes([int(m[1], 8)]), raw[1:-1].encode()
            ).decode()
        except UnicodeError:
            return ""  # An undecodable path cannot be cited exactly.
    if not raw.startswith(side + "/"):
        return ""
    name = raw[2:]
    if not name.isprintable() or "\\" in name or ":" in name or "\ufffd" in name:
        return ""
    return "" if any(p in {"", ".", ".."} for p in name.split("/")) else name


@dataclass
class Citations:
    """Index only materialized rows, never the entire range claimed by a hunk header."""

    lines: dict[str, set[int]] = field(default_factory=dict)
    incomplete: bool = False

    def contains(self, path: Any, number: Any) -> bool:
        return (
            isinstance(path, str)
            and isinstance(number, (str, int))
            and bool(_NUMBER.fullmatch(str(number)))
            and int(number) in self.lines.get(path, ())
        )

    def checked(self, references: Any) -> list[str]:
        if not isinstance(references, list):
            return []
        return [
            ref
            for ref in references
            if isinstance(ref, str) and ":" in ref and self.contains(*ref.rsplit(":", 1))
        ]

    def findings(self, entries: Any, limit: int) -> list[dict[str, Any]]:
        kept = []
        for entry in entries if isinstance(entries, list) else ():
            if not isinstance(entry, dict):
                continue
            path, number = entry.get("file", ""), entry.get("line", 0)
            problem, fix = entry.get("problem"), entry.get("fix")
            if (
                not self.contains(path, number)
                or not isinstance(problem, str)
                or not problem.strip()
            ):
                continue
            finding = IntentFinding(
                path,
                int(number),
                " ".join(problem.split())[:400],
                " ".join(fix.split())[:400] if isinstance(fix, str) else "",
            )
            kept.append(asdict(finding))
            if len(kept) == limit:
                break
        return kept


@dataclass
class _Hunk:
    old: int
    left: int
    new: int
    right: int

    def consume(self, marker: str, deleted: bool) -> int:
        number = self.old if deleted else self.new
        if marker != "+":
            self.old += 1
            self.left -= 1
        if marker != "-":
            self.new += 1
            self.right -= 1
        if min(self.left, self.right) < 0:
            return 0
        return number if deleted or marker != "-" else 0


def citations(diff: str) -> Citations:
    """Use post-image coordinates, except for deleted files which have only old lines."""
    index = Citations()
    old = path = ""
    deleted = False
    hunk = None
    for row in diff.split("\n"):
        if row.startswith("diff --git "):
            index.incomplete |= hunk is not None
            old = path = ""
            hunk = None
        elif header := _HUNK.match(row):
            index.incomplete |= hunk is not None or not path
            hunk = _Hunk(*(int(n or 1) for n in header.groups()))
        elif hunk is not None:
            if row.startswith("\\"):
                continue
            if not row.startswith((" ", "+", "-")):
                index.incomplete = True
                hunk = None
                continue
            number = hunk.consume(row[0], deleted)
            if path and number:
                index.lines.setdefault(path, set()).add(number)
            if hunk.left == hunk.right == 0:
                hunk = None
        elif row.startswith("--- "):
            old, path = _path(row[4:], "a"), ""
        elif row.startswith("+++ "):
            deleted = row == "+++ /dev/null"
            path = old if deleted else _path(row[4:], "b")
    index.incomplete |= hunk is not None
    return index
