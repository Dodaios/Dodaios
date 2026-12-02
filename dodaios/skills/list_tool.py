"""``list-skills`` tool: read-only catalog of runnable Dodaios skills.

Exposes the installed, runnable skills from ``SkillContext`` over the shared
Dodaios MCP hub (``/api/control/mcp/``) so any connected coding-agent runner
can discover skills on demand and load one with ``run-skill``.
"""

from __future__ import annotations

import logging
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.skills.builtin import BUILTIN_SKILL_NAMES
from dodaios.skills.schema import SkillLifecycleState
from dodaios.skills.skill_context import try_get_skill_context

log = logging.getLogger(__name__)
_NON_RUNNABLE = frozenset({SkillLifecycleState.DRAFT, SkillLifecycleState.DISABLED})


class ListSkillsTool:
    """Brain- and MCP-callable tool: list installed runnable skills."""

    name: str = "list-skills"
    risk_tier: str = "safe"
    is_action_tool: bool = False
    description: str = (
        "List installed runnable Dodaios skills (name, description, category, tags). "
        "Use this to discover available skills before calling run-skill with skill_name."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": (
                    "Optional case-insensitive filter across name, description, and tags."
                ),
                "default": "",
            },
            "include_builtin": {
                "type": "boolean",
                "description": "Include Dodaios built-in skills in addition to user skills.",
                "default": True,
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of skills to return (1-200).",
                "default": 50,
            },
        },
        "required": [],
    }

    def __init__(self, *, bus: Any | None = None, manager: Any | None = None, **_: Any) -> None:
        self._bus = bus
        self._manager = manager

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        del ctx  # Read-only catalog lookup.
        skill_ctx = try_get_skill_context()
        if skill_ctx is None or getattr(skill_ctx, "registry", None) is None:
            return ToolResult(success=True, output={"skills": [], "total": 0})

        query = str(args.get("query") or "").strip().lower()
        include_builtin = bool(args.get("include_builtin", True))
        raw_arg = args.get("limit", 50)
        try:
            raw_limit = int(raw_arg)
        except (TypeError, ValueError) as exc:
            log.debug("list-skills: invalid limit %r (%s), defaulting to 50", raw_arg, exc)
            raw_limit = 50
        limit = max(1, min(raw_limit, 200))

        rows: list[dict[str, Any]] = []
        for skill in skill_ctx.registry.list_all():
            if skill.state in _NON_RUNNABLE or skill.frontmatter is None:
                continue
            is_builtin = skill.name in BUILTIN_SKILL_NAMES
            if is_builtin and not include_builtin:
                continue
            fm = skill.frontmatter
            tags = list(getattr(fm, "tags", ()) or ())
            category = str(getattr(fm, "category", "") or "")
            description = str(getattr(fm, "description", "") or "")
            if query:
                haystack = " ".join([skill.name, description, category, *tags]).lower()
                if query not in haystack:
                    continue
            resources = {
                kind: list(files)
                for kind, files in (getattr(skill, "resources", None) or {}).items()
                if files
            }
            rows.append(
                {
                    "name": skill.name,
                    "description": description,
                    "category": category,
                    "tags": tags,
                    "is_builtin": is_builtin,
                    "resources": resources,
                }
            )

        rows.sort(key=lambda r: (bool(r["is_builtin"]), str(r["name"]).lower()))
        total = len(rows)
        return ToolResult(
            success=True,
            output={
                "skills": rows[:limit],
                "total": total,
                "truncated": total > limit,
                "hint": "Call run-skill with skill_name to load a skill's full instructions.",
            },
        )


__all__ = ["ListSkillsTool"]
