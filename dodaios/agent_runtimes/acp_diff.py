"""Compaction of ACP ``diff`` content blocks into bounded structured edits."""

from __future__ import annotations

import difflib
from typing import Any, Final

_ACP_DIFF_TEXT_CAP: Final[int] = 6_000
_ACP_DIFF_PATCH_CAP: Final[int] = 16_000
_ACP_DIFF_MAX_SOURCE_CHARS: Final[int] = 500_000
_ACP_DIFF_MAX_ITEMS: Final[int] = 8


def _normalize_acp_diff_path(raw: Any) -> str:
    path = str(raw or "")
    # ACP servers on Windows sometimes emit ``/C:/path/to/file``.
    if len(path) >= 3 and path[0] == "/" and path[1].isalpha() and path[2] == ":":
        return path[1:]
    return path


def _compact_acp_diff(path: str, old_text: str, new_text: str) -> dict[str, Any] | None:
    """Keep small diffs verbatim and emit a unified patch for larger files.

    Slicing ``oldText`` / ``newText`` at a fixed offset drops edits past that
    offset and invents phantom deletions at the cut; emitting a real unified
    diff preserves every hunk and exact added/removed line counts.
    """
    if len(old_text) <= _ACP_DIFF_TEXT_CAP and len(new_text) <= _ACP_DIFF_TEXT_CAP:
        return {"path": path, "oldText": old_text, "newText": new_text}
    if len(old_text) + len(new_text) > _ACP_DIFF_MAX_SOURCE_CHARS:
        return None
    label = path or "file"
    patch_lines = list(
        difflib.unified_diff(
            old_text.splitlines(),
            new_text.splitlines(),
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
            n=3,
            lineterm="",
        )
    )
    if not patch_lines:
        return None
    added = sum(1 for line in patch_lines if line.startswith("+") and not line.startswith("+++ "))
    removed = sum(1 for line in patch_lines if line.startswith("-") and not line.startswith("--- "))
    kept: list[str] = []
    size = 0
    truncated = 0
    for index, line in enumerate(patch_lines):
        step = len(line) + (1 if kept else 0)
        if size + step > _ACP_DIFF_PATCH_CAP and kept:
            truncated = len(patch_lines) - index
            break
        kept.append(line)
        size += step
    entry: dict[str, Any] = {
        "path": path,
        "patch": "\n".join(kept),
        "added": added,
        "removed": removed,
    }
    if not old_text.strip():
        entry["created"] = True
    if truncated > 0:
        entry["truncated"] = truncated
    return entry


def _acp_diff_blocks(content: Any) -> list[dict[str, Any]]:
    """Extract structured ACP ``diff`` content blocks that carry text changes."""
    if isinstance(content, list):
        out: list[dict[str, Any]] = []
        for item in content:
            out.extend(_acp_diff_blocks(item))
            if len(out) >= _ACP_DIFF_MAX_ITEMS:
                return out[:_ACP_DIFF_MAX_ITEMS]
        return out
    if not isinstance(content, dict):
        return []
    btype = str(content.get("type") or "").strip().lower()
    if btype == "content":
        return _acp_diff_blocks(content.get("content"))
    if btype != "diff":
        return []
    old_text = content.get("oldText")
    new_text = content.get("newText")
    if not isinstance(old_text, str) and not isinstance(new_text, str):
        return []
    compact = _compact_acp_diff(
        _normalize_acp_diff_path(content.get("path")),
        old_text if isinstance(old_text, str) else "",
        new_text if isinstance(new_text, str) else "",
    )
    return [compact] if compact is not None else []
