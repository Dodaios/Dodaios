"""Application-owned git tool for coding workspaces, independent of any voice provider."""

from __future__ import annotations

import logging
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult, WorkspaceOrchestrationGateway

log = logging.getLogger(__name__)

# Operations that only look; everything else changes the repository.
_READS = frozenset({"state", "worktrees", "pull_requests"})
# These leave the computer: they ask, like the app actions for the same
# (``app_actions.route_classes``).
_SENDS = frozenset({"push", "pull_request"})
_OPS = (
    "state",
    "worktrees",
    "pull_requests",
    "worktree_create",
    "worktree_archive",
    "worktree_restore",
    "commit",
    "push",
    "pull_request",
)


class WorkspaceGitTool:
    name = "workspace-git"
    # The user's own repository actions: carried out when asked and logged. What is
    # sent to the remote asks first (``risk_tier_for_args``).
    risk_tier = "monitor"
    is_action_tool = True
    description = (
        "Git for a coding workspace. state: branch, ahead/behind, changed files. worktrees: "
        "checkouts and archived ones. pull_requests: open pull requests of its branches with "
        "checks, review and merge-queue state. worktree_create: a worktree on branch (new "
        "from base, or existing); only when the user asks. worktree_archive: put a worktree "
        "away (by branch or folder) with its uncommitted work saved; it refuses while "
        "ignored files exist and names them: pass drop_ignored only after the user agreed to "
        "lose them. worktree_restore: bring one back. commit: stage all non-ignored files "
        "and commit with message. push: the checked-out branch, or branch. pull_request: "
        "push if needed and open one (title, draft). Name the workspace as in "
        "workspace-orchestrate, else the visible one is used. A refusal carries git's own "
        "reason and changed nothing: pass it on. Answer in a sentence, no file lists unless asked."
    )
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "op": {"type": "string", "enum": list(_OPS)},
            **{
                key: {"type": "string"}
                for key in ("project", "workspace", "project_id", "workspace_id")
            },
            "branch": {
                "type": "string",
                "description": (
                    "worktree_create: the branch (omit for a suggested name); push and "
                    "pull_request: another branch than the checked-out one."
                ),
            },
            "base": {
                "type": "string",
                "description": "worktree_create: what a new branch starts from (default HEAD).",
            },
            "worktree": {
                "type": "string",
                "description": (
                    "worktree_archive: branch or folder of the worktree; worktree_restore: "
                    "name or branch of the archived one."
                ),
            },
            "drop_ignored": {
                "type": "boolean",
                "description": (
                    "worktree_archive: delete the worktree's ignored files with it. Only "
                    "after the user agreed."
                ),
            },
            "message": {"type": "string", "description": "commit: the commit message."},
            "title": {"type": "string", "description": "pull_request: its title."},
            "draft": {"type": "boolean", "description": "pull_request: open it as a draft."},
        },
        "required": ["op"],
    }

    def __init__(
        self,
        gateway: WorkspaceOrchestrationGateway,
        *,
        envelope: Any = None,
    ) -> None:
        self.gateway = gateway
        self._envelope = envelope

    def risk_tier_for_args(self, args: dict) -> str:
        op = args.get("op")
        return "safe" if op in _READS else "ask" if op in _SENDS else "monitor"

    def read_only_for_args(self, args: dict) -> bool:
        return args.get("op") in _READS

    def describe_args(self, args: dict) -> dict:
        detail = args.get("message") or args.get("title") or args.get("worktree") or ""
        return {
            "level": "read" if args.get("op") in _READS else "modify",
            "project": str(args.get("project_id") or args.get("project") or ""),
            "workspace": str(args.get("workspace_id") or args.get("workspace") or ""),
            "agent": str(args.get("branch") or ""),
            "task": f"{args.get('op') or ''} {detail}".strip()[:240],
        }

    async def execute(self, args: dict, ctx: ExecutionContext) -> ToolResult:
        cfg_dict = ctx.config if isinstance(ctx.config, dict) else {}
        worker_id = cfg_dict.get("worker_id")
        session_id = cfg_dict.get("session_id")
        if self._envelope is not None or worker_id or session_id:
            from dodaios.agent_chat.authorization import (
                DelegatedAuthorizationError,
                resolve_active_envelope,
            )

            active = resolve_active_envelope(
                worker_id=str(worker_id) if worker_id else None,
                session_id=str(session_id) if session_id else None,
                envelope=self._envelope,
            )
            if active is not None:
                try:
                    active.authorize_tool(self.name)
                    active.authorize_git_op(str(args.get("op") or ""))
                except DelegatedAuthorizationError as exc:
                    log.warning("workspace-git denied (%s): %s", exc.code, exc.detail)
                    return ToolResult(
                        success=False,
                        output=None,
                        error=f"Authorization denied ({exc.code}): {exc.detail}",
                    )
        try:
            result = await self.gateway.run({**args, "action": "git"}, trace_id=str(ctx.trace_id))
        except ValueError as exc:
            # Invalid arguments go back to the model as the tool error.
            return ToolResult(success=False, output=None, error=str(exc))
        return ToolResult(
            success=result.get("success") is not False and result.get("status") == "ok",
            output=result,
        )
