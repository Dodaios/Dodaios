"""Build a Git patch from completed file edits in a saved cloud turn."""

from __future__ import annotations

import re
from typing import Any


def _relative_path(raw: str) -> tuple[str, str]:
    parts = raw.split("/")
    if len(parts) < 4 or parts[:2] != ["", "workspace"]:
        raise ValueError("Unknown workspace root")
    if any(p in {"", ".", "..", ".git"} for p in parts[2:]) or re.search(r'[\x00-\x1f"\\:]', raw):
        raise ValueError("Invalid cloud path")
    return parts[2], "/".join(parts[3:])


def _file_patch(path: str, kind: dict[str, Any], content: str) -> str:
    header = f"diff --git a/{path} b/{path}\n"
    operation = kind.get("type")
    if operation == "update" and not kind.get("move_path") and not kind.get("movePath"):
        lines = content.splitlines(keepends=True)
        if not content.startswith("@@ ") or any(
            not line.startswith(("@@ ", " ", "+", "-", "\\ No newline")) for line in lines
        ):
            raise ValueError("Invalid change hunk")
        return header + f"--- a/{path}\n+++ b/{path}\n" + content.removesuffix("\n") + "\n"
    if operation not in {"add", "delete"}:
        raise ValueError("Unsupported change")
    adding = operation == "add"
    sign = "+" if adding else "-"
    header += "new file mode 100644\n" if adding else "deleted file mode 100644\n"
    if not content:
        return header
    lines = content.removesuffix("\n").split("\n")
    if adding:
        header += f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n"
    else:
        header += f"--- a/{path}\n+++ /dev/null\n@@ -1,{len(lines)} +0,0 @@\n"
    body = "".join(sign + line + "\n" for line in lines)
    if not content.endswith("\n"):
        body += "\\ No newline at end of file\n"
    return header + body


def saved_turn_patch(turn: dict[str, Any]) -> str:
    """Never offer a partial patch or combine paths from unrelated repositories."""
    roots: set[str] = set()
    patches: list[str] = []
    try:
        for item in turn.get("items") or []:
            if item.get("type") != "fileChange" or item.get("status") != "completed":
                continue
            for change in item["changes"]:
                root, path = _relative_path(change["path"])
                roots.add(root)
                patches.append(_file_patch(path, change["kind"], change["diff"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        # A partial or unrecognized set of edits cannot be applied safely.
        return ""
    return "".join(patches) if len(roots) == 1 else ""
