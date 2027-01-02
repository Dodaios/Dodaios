"""``workspace_status`` — deterministic git/workspace readout for voice.

The local-action gate routes "git status", "repo status", "which workspaces
are open" and their de/es/pt phrasings here with zero LLM in the loop
(roadmap Lote 13.3a). The tool answers from the Agentic-IDE registry's active
workspace folder — the folder the person is actually looking at — never from
a guessed directory, and its output is already in the turn's language because
the DIRECT fast path speaks tool output verbatim. It lives in ``brain`` (not
``plugins.tool``) because the workspace registry is an IDE-layer service the
plugin layer may not import.

Risk tier: ``safe`` — read-only ``git status``/registry reads, no mutation.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from dodaios.core.git_safe import passive_git
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.core.turn_language import resolve_turn_language
from dodaios.i18n import catalog as i18n_catalog
from dodaios.i18n.locales import phrase_locale

log = logging.getLogger(__name__)

_PHRASES = i18n_catalog.nested_table("voice.action.phrases")

_GIT_TIMEOUT_S = 5.0
_MAX_NAMES = 4


def _phrase(key: str, lang: str, **fields: object) -> str:
    template = _PHRASES.get(key, {}).get(lang) or _PHRASES.get(key, {}).get("en", key)
    try:
        return template.format(**fields)
    except (KeyError, IndexError):  # our own templates; a missing field shows the template
        return template


def _active_folder() -> Path | None:
    """The folder of the workspace the person has open, if any."""
    try:
        from dodaios.agentic_ide.session import get_registry  # noqa: PLC0415

        session = get_registry().session
        folder = str(getattr(session, "folder", "") or "") if session is not None else ""
        return Path(folder) if folder else None
    except Exception:  # broad-except: no IDE registry in this process means no folder
        log.debug("workspace_status: no active workspace folder", exc_info=True)
        return None


async def _git_status(folder: Path) -> tuple[str, dict[str, int]] | str:
    """``(branch, counts)`` for a repo, or an error key when it is not one."""
    try:
        argv, env = passive_git(folder, ["status", "--porcelain=v1", "-b"])
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        out, _err = await asyncio.wait_for(proc.communicate(), timeout=_GIT_TIMEOUT_S)
    except (OSError, TimeoutError) as exc:
        log.info("workspace_status: git failed in %s", folder, exc_info=True)
        return f"git:{type(exc).__name__}"
    if proc.returncode != 0:
        return "not_repo"
    text = out.decode("utf-8", errors="replace")
    branch = ""
    staged = modified = untracked = 0
    for line in text.splitlines():
        if line.startswith("## "):
            branch = line[3:].split("...")[0].strip()
        elif line.startswith("??"):
            untracked += 1
        elif line[0] != " " and line[0] != "?":
            staged += 1
        else:
            modified += 1
    return branch or "HEAD", {"staged": staged, "modified": modified, "untracked": untracked}


class WorkspaceStatusTool:
    """Answers "git status" / "which workspaces are open" without an LLM."""

    name: str = "workspace_status"
    risk_tier: str = "safe"
    description: str = (
        "Reports the git status of the open workspace folder, or lists the "
        "open Agentic-IDE workspaces. Read-only; no arguments needed beyond "
        "section=git|workspaces."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "section": {
                "type": "string",
                "enum": ["git", "workspaces"],
                "description": (
                    "git = repository status of the active workspace; "
                    "workspaces = list open workspaces."
                ),
            },
        },
        "required": [],
    }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        utterance = str(getattr(ctx, "user_utterance", "") or "")
        lang = phrase_locale(resolve_turn_language("unknown", utterance, default="en"))
        section = str((args or {}).get("section") or "git")
        if section == "workspaces":
            return await self._workspaces(lang)
        return await self._git(lang)

    async def _workspaces(self, lang: str) -> ToolResult:
        try:
            from dodaios.agentic_ide.session import get_registry  # noqa: PLC0415

            cards = get_registry().workspaces()
        except Exception:  # broad-except: registry unavailable — answer honestly below
            log.debug("workspace_status: registry unavailable", exc_info=True)
            cards = []
        if not cards:
            return ToolResult(success=True, output=_phrase("ws_list_none", lang))
        names = [str(c.get("name") or c.get("folder") or "?") for c in cards]
        shown = ", ".join(names[:_MAX_NAMES])
        if len(names) > _MAX_NAMES:
            shown += f" +{len(names) - _MAX_NAMES}"
        return ToolResult(
            success=True,
            output=_phrase("ws_list_some", lang, count=len(names), names=shown),
        )

    async def _git(self, lang: str) -> ToolResult:
        folder = _active_folder()
        if folder is None:
            return ToolResult(success=True, output=_phrase("ws_git_none", lang))
        result = await _git_status(folder)
        if isinstance(result, str):
            key = "ws_git_not_repo" if result == "not_repo" else "ws_git_failed"
            return ToolResult(success=True, output=_phrase(key, lang, folder=str(folder)))
        branch, counts = result
        if not any(counts.values()):
            return ToolResult(
                success=True, output=_phrase("ws_git_clean", lang, branch=branch)
            )
        return ToolResult(
            success=True,
            output=_phrase(
                "ws_git_dirty",
                lang,
                branch=branch,
                modified=counts["modified"],
                staged=counts["staged"],
                untracked=counts["untracked"],
            ),
        )
