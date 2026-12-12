"""Control-plane MCP tool definitions, validation, and dispatcher for Agentic IDE.

Inspired by pingdotgg/t3code (MIT License, Copyright (c) 2026 T3 Tools Inc.;
see ``third_party/t3code/LICENSE``).

Exposes three clean, self-contained control-plane tools:

- ``dodaios_project_read(folder)``: returns parsed ``dodaios.json`` / ``t3.json``
  project script configuration plus a git branch/status summary.
- ``dodaios_project_run_action(folder, action_id)``: executes one configured
  project script action via :func:`dodaios.agentic_ide.project_scripts.run_project_action`.
- ``dodaios_visual_verify(html)``: validates a self-contained HTML/SVG visual
  reply for balanced structure, external script / remote CDN leaks, size budget,
  and theme CSS variable usage.
"""

from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.thread_visuals import VISUAL_TOKENS
from dodaios.agentic_ide import git_ops, project_scripts

log = logging.getLogger(__name__)

#: Hard ceiling for inline visual markup (256 KiB).
MAX_VISUAL_BYTES: Final[int] = 256 * 1024
#: Soft warning threshold for inline visual markup (64 KiB).
WARN_VISUAL_BYTES: Final[int] = 64 * 1024

_VOID_HTML_TAGS: Final[frozenset[str]] = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_OPTIONAL_CLOSE_TAGS: Final[frozenset[str]] = frozenset(
    {"p", "li", "dt", "dd", "tr", "td", "th", "thead", "tbody", "tfoot", "option", "colgroup"}
)
_EXTERNAL_SCRIPT_RE: Final[re.Pattern[str]] = re.compile(
    r"""<script\b[^>]*\bsrc\s*=\s*(?:["']\s*)?(?:https?:)?//""",
    re.IGNORECASE,
)
_REMOTE_ASSET_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?:<(?:link|img|iframe|object|embed|audio|video|source)\b[^>]*\b(?:href|src|data)\s*=\s*(?:["']\s*)?(?:https?:)?//|@import\s+(?:url\(\s*)?["']?(?:https?:)?//|url\(\s*["']?(?:https?:)?//)""",
    re.IGNORECASE,
)
_INLINE_SCRIPT_RE: Final[re.Pattern[str]] = re.compile(
    r"<script\b(?![^>]*\bsrc\s*=)[^>]*>",
    re.IGNORECASE,
)
_SVG_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)
_TOKEN_NAMES: Final[str] = "|".join(VISUAL_TOKENS)
_USES_THEME_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    rf"var\(\s*--(?:{_TOKEN_NAMES})\b",
    re.IGNORECASE,
)
_DEFINES_THEME_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    rf"--(?:{_TOKEN_NAMES})\s*:",
    re.IGNORECASE,
)
_OWN_PALETTE_RE: Final[re.Pattern[str]] = re.compile(
    r"data-theme|prefers-color-scheme|light-dark\(",
    re.IGNORECASE,
)

CONTROL_PLANE_TOOL_SCHEMAS: Final[tuple[dict[str, Any], ...]] = (
    {
        "name": "dodaios_project_read",
        "description": (
            "Read repository automation scripts (dodaios.json / t3.json) and a "
            "concise git branch and working-tree status summary for a project folder."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "folder": {
                    "type": "string",
                    "description": "Absolute or relative path to the project repository root.",
                },
            },
            "required": ["folder"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
        },
    },
    {
        "name": "dodaios_project_run_action",
        "description": (
            "Execute one named project script action defined in dodaios.json or t3.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "folder": {
                    "type": "string",
                    "description": "Path to the project repository root.",
                },
                "action_id": {
                    "type": "string",
                    "description": "Configured action id from dodaios.json / t3.json.",
                },
            },
            "required": ["folder", "action_id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
        },
    },
    {
        "name": "dodaios_visual_verify",
        "description": (
            "Validate a self-contained HTML or SVG visual reply for balanced tag "
            "structure, external script / CDN leaks, size budget, and theme CSS token usage."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "html": {
                    "type": "string",
                    "description": "Self-contained HTML or SVG markup to verify.",
                },
            },
            "required": ["html"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
        },
    },
)


def list_control_plane_tools() -> list[dict[str, Any]]:
    """Return MCP-compatible tool definitions for the control-plane surface."""
    return [dict(schema) for schema in CONTROL_PLANE_TOOL_SCHEMAS]


class _StructureChecker(HTMLParser):
    """Lightweight HTML/SVG tag balance checker."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.mismatches: list[str] = []
        self.tag_count: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        self.tag_count += 1
        lowered = tag.lower()
        if lowered in _VOID_HTML_TAGS:
            return
        self.stack.append(lowered)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del tag, attrs
        self.tag_count += 1

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _VOID_HTML_TAGS:
            return
        if not self.stack:
            self.mismatches.append(f"Unexpected closing tag </{lowered}>.")
            return
        if self.stack[-1] == lowered:
            self.stack.pop()
            return
        if lowered in self.stack:
            while self.stack and self.stack[-1] != lowered:
                unclosed = self.stack.pop()
                if unclosed not in _OPTIONAL_CLOSE_TAGS:
                    self.mismatches.append(f"Unclosed <{unclosed}> before </{lowered}>.")
            if self.stack and self.stack[-1] == lowered:
                self.stack.pop()
            return
        self.mismatches.append(f"Unexpected closing tag </{lowered}>.")


def _check_structure(html: str) -> tuple[list[str], int]:
    """Return structural issues and total parsed tag count."""
    checker = _StructureChecker()
    checker.feed(html)
    checker.close()
    issues = list(checker.mismatches)
    for remaining in reversed(checker.stack):
        if remaining not in _OPTIONAL_CLOSE_TAGS:
            issues.append(f"Unclosed tag <{remaining}>.")
    return issues[:10], checker.tag_count


def _is_theme_aware(html: str) -> bool:
    if _OWN_PALETTE_RE.search(html):
        return True
    return bool(_USES_THEME_TOKEN_RE.search(html) and not _DEFINES_THEME_TOKEN_RE.search(html))


def verify_visual_html(html: str) -> dict[str, Any]:
    """Validate a self-contained HTML/SVG visual reply.

    Returns ``{"ok": bool, "warnings": [...], "issues": [...], "stats": {...}}``.
    ``ok`` is ``True`` when ``issues`` is empty.
    """
    markup = html if isinstance(html, str) else ""
    stripped = markup.strip()
    byte_len = len(markup.encode("utf-8"))
    theme_aware = _is_theme_aware(markup)
    has_external_script = bool(_EXTERNAL_SCRIPT_RE.search(markup))
    has_inline_script = bool(_INLINE_SCRIPT_RE.search(markup))
    svg_match = _SVG_OPEN_RE.search(markup)
    is_svg = stripped.lower().startswith("<svg")

    issues: list[str] = []
    warnings: list[str] = []

    if not stripped:
        issues.append("Visual markup is empty.")
        return {
            "ok": False,
            "warnings": warnings,
            "issues": issues,
            "stats": {
                "bytes": byte_len,
                "theme_aware": False,
                "has_scripts": False,
                "is_svg": False,
            },
        }

    if byte_len > MAX_VISUAL_BYTES:
        issues.append(
            f"Visual exceeds size budget ({byte_len} bytes > {MAX_VISUAL_BYTES} bytes)."
        )
    elif byte_len > WARN_VISUAL_BYTES:
        warnings.append(
            f"Visual is large ({byte_len} bytes); consider simplifying for fast rendering."
        )

    if has_external_script:
        issues.append(
            "External <script src> reference detected; sandboxed visuals block remote scripts."
        )
    if _REMOTE_ASSET_RE.search(markup):
        warnings.append(
            "Remote CDN or external resource URL detected; sandboxed visuals block network fetches."
        )
    if has_inline_script:
        warnings.append(
            "Inline <script> detected; scripts stay inert until the viewer explicitly enables them."
        )

    structure_issues, tag_count = _check_structure(markup)
    if tag_count == 0:
        issues.append("No HTML or SVG elements found in visual markup.")
    else:
        issues.extend(structure_issues)

    if (
        is_svg
        and svg_match is not None
        and not re.search(r"\bviewBox\s*=", svg_match.group(0), re.I)
    ):
        warnings.append("SVG root is missing a viewBox attribute and may not scale cleanly.")

    if not theme_aware:
        warnings.append(
            "No theme CSS variables (e.g. var(--fg), var(--surface)) detected; "
            "visual will render on a fixed light background."
        )

    return {
        "ok": len(issues) == 0,
        "warnings": warnings,
        "issues": issues,
        "stats": {
            "bytes": byte_len,
            "theme_aware": theme_aware,
            "has_scripts": has_external_script or has_inline_script,
            "is_svg": is_svg,
        },
    }


def _git_summary(folder: Path) -> dict[str, Any]:
    """Return a concise, failure-safe git branch and status summary."""
    try:
        info = git_ops.inspect(str(folder))
    except (git_ops.GitError, OSError) as exc:
        log.warning("control_plane_mcp: git inspect failed for %s: %s", folder, exc)
        return {"available": False, "is_repo": False, "error": "Git status unavailable."}
    if not info.git_available:
        return {"available": False, "is_repo": False}
    if not info.is_repo:
        return {"available": True, "is_repo": False}
    dirty = info.staged + info.unstaged + info.untracked + info.conflicted > 0
    return {
        "available": True,
        "is_repo": True,
        "branch": info.branch,
        "detached": info.detached,
        "default_branch": info.default_branch,
        "upstream": info.upstream,
        "ahead": info.ahead,
        "behind": info.behind,
        "staged": info.staged,
        "unstaged": info.unstaged,
        "untracked": info.untracked,
        "conflicted": info.conflicted,
        "dirty": dirty,
        "is_worktree": info.is_worktree,
    }


def project_read(folder: str) -> dict[str, Any]:
    """Read ``dodaios.json`` / ``t3.json`` scripts config plus git status summary."""
    raw = str(folder or "").strip()
    if not raw:
        raise ValueError("'folder' argument is required.")
    root = Path(raw).expanduser()
    if not root.is_dir():
        return {
            "ok": False,
            "folder": str(root),
            "error": f"Folder does not exist: {root}",
        }
    cfg = project_scripts.load_project_scripts(root)
    return {
        "ok": cfg.error is None,
        "folder": str(root.resolve()),
        "project_scripts": cfg.to_dict(),
        "git": _git_summary(root),
        **({"error": cfg.error} if cfg.error else {}),
    }


def project_run_action(folder: str, action_id: str) -> dict[str, Any]:
    """Execute one configured project action from ``dodaios.json`` / ``t3.json``."""
    raw_folder = str(folder or "").strip()
    raw_action = str(action_id or "").strip()
    if not raw_folder:
        raise ValueError("'folder' argument is required.")
    if not raw_action:
        raise ValueError("'action_id' argument is required.")
    root = Path(raw_folder).expanduser()
    if not root.is_dir():
        return {
            "ok": False,
            "folder": str(root),
            "action_id": raw_action,
            "error": f"Folder does not exist: {root}",
        }
    try:
        res = project_scripts.run_project_action(root, raw_action)
    except KeyError as exc:
        # The caller receives the unknown action as a structured failure.
        return {
            "ok": False,
            "folder": str(root.resolve()),
            "action_id": raw_action,
            "error": str(exc.args[0]) if exc.args else str(exc),
        }
    return {
        "ok": res.ok,
        "folder": str(root.resolve()),
        "action_id": raw_action,
        "result": res.to_dict(),
    }


def call_control_plane_tool(tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch one control-plane MCP tool call by name."""
    name = str(tool or "").strip()
    args = arguments if isinstance(arguments, dict) else {}
    if name == "dodaios_project_read":
        return project_read(str(args.get("folder") or ""))
    if name == "dodaios_project_run_action":
        return project_run_action(
            str(args.get("folder") or ""),
            str(args.get("action_id") or ""),
        )
    if name == "dodaios_visual_verify":
        if "html" not in args or not isinstance(args.get("html"), str):
            raise ValueError("'html' string argument is required.")
        return verify_visual_html(args["html"])
    raise KeyError(f"Unknown control-plane tool: {name!r}")


__all__ = [
    "CONTROL_PLANE_TOOL_SCHEMAS",
    "MAX_VISUAL_BYTES",
    "WARN_VISUAL_BYTES",
    "call_control_plane_tool",
    "list_control_plane_tools",
    "project_read",
    "project_run_action",
    "verify_visual_html",
]
