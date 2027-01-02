"""Selectable inverse edits. All coordinates refer to immutable checkpoint content."""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

MAX_BYTES = 192 * 1024
MAX_LINES = 4000


class ChangeError(ValueError):
    """Stable reason for the localized recovery action in the thread."""


@dataclass(frozen=True)
class Change:
    path: str
    before: str | None
    after: str | None
    mode: int = 0o644
    blocked: bool = False


@dataclass(frozen=True)
class Edit:
    key: str
    old: int
    new: int
    removed: str
    added: str
    context: str


def lines(text: str | None) -> list[str]:
    return (text or "").splitlines(keepends=True)


def validate(text: str) -> str:
    if "\0" in text or len(text.encode()) > MAX_BYTES or len(lines(text)) > MAX_LINES:
        raise ChangeError("unsupported")
    return text


def edits(change: Change, index: int) -> list[Edit]:
    if change.blocked:
        return []
    old, new = lines(change.before), lines(change.after)
    # Missing and empty files differ even when there are no lines to select.
    if change.after is None or (change.before is None and not new):
        return [Edit(f"{index}.0", 0, 0, "".join(old), "".join(new), "")]
    result: list[Edit] = []
    for tag, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        # A replacement is paired. Never guess a line pairing in a many-to-one rewrite.
        count = 1 if tag == "replace" and b - a != d - c else max(b - a, d - c)
        for offset in range(count):
            i, j = min(a + offset, b), min(c + offset, d)
            left = "".join(old[i : b if count == 1 else min(b, i + 1)])
            right = "".join(new[j : d if count == 1 else min(d, j + 1)])
            context = new[c - 1] if c and not offset else ""
            result.append(Edit(f"{index}.{len(result)}", i, j, left, right, context))
    return result


def describe(changes: list[Change]) -> list[dict[str, Any]]:
    return [
        {
            "path": change.path,
            "created": change.before is None,
            "deleted": change.after is None,
            "blocked": change.blocked,
            "edits": [asdict(item) for item in edits(change, index)],
        }
        for index, change in enumerate(changes)
    ]


def _normalized(text: str | None) -> list[str]:
    return lines((text or "").replace("\r\n", "\n"))


def _unique(haystack: list[str], needle: list[str]) -> int | None:
    if not needle:
        return None
    found = None
    for i, line in enumerate(haystack):
        if line == needle[0] and haystack[i : i + len(needle)] == needle:
            if found is not None:
                return None
            found = i
    return found


def _locate(
    base: list[str],
    now: list[str],
    start: int,
    end: int,
    alignment: Sequence[tuple[str, int, int, int, int]],
) -> tuple[int, int, bool] | None:
    """Return a proven range and whether it conflicts. Never pick the nearest duplicate."""
    if not alignment:
        return start, end, False
    target = base[start:end]
    if target:
        for tag, a, b, c, d in alignment:
            if not a <= start < end <= b:
                continue
            if (
                tag == "equal"
                and _unique(base, target) == start
                and _unique(now, target) is not None
            ):
                # An isolated copy somewhere else could be unrelated later work.
                if a == start and b == end and a != c and len(base) != len(target):
                    return None
                return c + start - a, c + end - a, False
            # A replacement of equal length suggests a conflict range only.
            if tag == "replace" and b - a == d - c:
                return c + start - a, c + end - a, True
            break

    return _anchored(base, now, start, end)


def _anchored(
    base: list[str], now: list[str], start: int, end: int
) -> tuple[int, int, bool] | None:
    """A missing line, repeated text or a gap needs unique anchors on both sides."""
    left, right = 0, len(now)
    if start:
        before = base[max(0, start - 2) : start]
        pos = _unique(now, before)
        if pos is None or _unique(base, before) is None:
            return None
        left = pos + len(before)
    if end < len(base):
        after = base[end : end + 2]
        pos = _unique(now, after)
        if pos is None or _unique(base, after) is None:
            return None
        right = pos
    if left > right:
        return None
    return left, right, now[left:right] != base[start:end]


def _with_eol(value: str, example: str) -> str:
    if "\r\n" in example and "\n" not in example.replace("\r\n", ""):
        return value.replace("\r\n", "\n").replace("\n", "\r\n")
    return value


@dataclass(frozen=True)
class Span:
    key: str
    start: int
    end: int
    replacement: str | None
    conflict: bool
    manual: bool = False


def _spans(change: Change, selected: list[Edit], current: str | None) -> list[Span]:
    base, now = _normalized(change.after), _normalized(current)
    if change.after is None or (change.before is None and len(selected) >= len(base)):
        conflict = (change.after is None) != (current is None) or base != now
        return [Span(selected[0].key, 0, len(now), change.before, conflict)]
    if current is None:
        return [Span(selected[0].key, 0, 0, None, True, True)]
    alignment: Sequence[tuple[str, int, int, int, int]] = (
        []
        if base == now
        else difflib.SequenceMatcher(None, base, now, autojunk=False).get_opcodes()
    )
    spans: list[Span] = []
    for edit in selected:
        location = _locate(base, now, edit.new, edit.new + len(lines(edit.added)), alignment)
        if location is None or (spans and spans[-1].end > location[0]):
            # Unknown boundaries: never offer an automatic whole-file replacement.
            return [Span(selected[0].key, 0, len(now), current, True, True)]
        start, end, conflict = location
        spans.append(Span(edit.key, start, end, _with_eol(edit.removed, current), conflict))
    return spans


def inverse(
    change: Change,
    selected: list[Edit],
    current: str | None,
    decisions: dict[str, str],
    conflicts: list[dict[str, Any]],
) -> str | None:
    result = lines(current)
    exists = current is not None
    # Positions stay valid in reverse order, including multiple restorations at one gap.
    for span in reversed(_spans(change, selected, current)):
        replacement = span.replacement
        if span.conflict:
            choice = decisions.get(span.key)
            if choice == "keep":
                continue
            if choice is None:
                conflicts.append(
                    {
                        "key": span.key,
                        "path": change.path,
                        "start": span.start,
                        "current": "".join(result[span.start : span.end]) if exists else None,
                        "restore": replacement,
                        "manual": span.manual,
                    }
                )
                continue
            if choice.startswith("edit:"):
                replacement = _with_eol(validate(choice[5:]), current or "")
            elif choice != "restore" or span.manual:
                raise ChangeError("invalid")
        result[span.start : span.end] = lines(replacement)
        exists = replacement is not None
    return validate("".join(result)) if exists else None


def patch(change: Change) -> str:
    """Display the worktree delta, distinguishing an empty file and a missing final LF."""
    diff = difflib.unified_diff(
        lines(change.before), lines(change.after), change.path, change.path, n=3
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in diff
    )
