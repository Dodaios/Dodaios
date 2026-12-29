"""``find-app-action`` / ``run-app-action`` — any action of the Jarvis app.

The Command Registry gives the brain ~50 curated, hand-described commands.
Everything else the app can do (765 REST operations) used to be reachable
only by clicking. These two router tools open the whole surface without
declaring hundreds of schemas every turn: the brain searches the catalog
(``dodaios.app_actions.catalog``) and runs one operation in-process, exactly
like the UI would. Each call's risk tier comes from the person's policy on
the Jarvis-actions page (allow / ask / block, else the action's default), so
ToolExecutor still decides and confirms (AP-3). Secrets, sign-ins and the
policy itself are never in the catalog.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any
from urllib.parse import quote

from dodaios.core.protocols import ToolResult

log = logging.getLogger(__name__)

_MAX_RESULTS = 6
_MAX_RESPONSE_CHARS = 12_000


def _catalog() -> dict[str, Any]:
    from dodaios.app_actions.catalog import live_catalog

    return live_catalog()


def _pointers() -> dict[str, Any]:
    from dodaios.app_actions.catalog import live_pointers

    return live_pointers()


def _area_words(text: str) -> set[str]:
    return {w for w in re.split(r"[\W_]+", text.casefold()) if w and w not in {"and", "the"}}


def _in_area(entries: list[Any], area: str) -> list[Any]:
    """Entries whose area slug shares a word with the ``area`` hint.

    The area is a hint, never a gate: models pass the human label ("IDE panes
    and workspaces") instead of the slug ("agentic-ide"), and an exact match
    then hid every action (live 2026-10-01). No overlap means no filter.
    """
    wanted = _area_words(area)
    if not wanted:
        return entries
    matched = [e for e in entries if wanted & _area_words(e.area)]
    return matched or entries


class FindAppActionTool:
    """Search every action of the Jarvis app by keywords."""

    read_only = True

    name: str = "find-app-action"
    risk_tier: str = "safe"
    description: str = (
        "Search ALL actions of the Dodaios desktop app (settings, IDE panes and workspaces, "
        "skills, local models, computers, marketplace, MCP servers, dictation, chats, "
        "automations ...) when no other tool does what the user asked. Pass English keywords; "
        "returns action ids, what each does, its parameters and whether it runs freely, asks "
        "first or is blocked. Then call run-app-action. A result under use_instead names the "
        "tool that does the job: use it. Starting a new coding agent is never an app action "
        "(delegate target coding_agent, or workspace-orchestrate create)."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "English keywords, e.g. 'pane rename'."},
            "area": {"type": "string", "description": "Optional area filter, e.g. 'skills'."},
        },
        "required": ["query"],
    }

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        return await asyncio.to_thread(self._find, args)

    def _find(self, args: dict[str, Any]) -> ToolResult:
        from dodaios.app_actions.policy import effective_tier, load_policy
        from dodaios.core.protocols import SupervisorToolDescriptor
        from dodaios.live.discovery import discover

        catalog = _catalog()
        if not catalog:
            return ToolResult(
                success=False, output=None, error="The app's actions are not available here."
            )
        pointers = _pointers()
        entries = _in_area(
            [*catalog.values(), *pointers.values()], str(args.get("area") or "")
        )
        policy = load_policy()
        query = str(args.get("query") or "")
        exact = query.strip().casefold()
        descriptors = [
            SupervisorToolDescriptor(
                # Ranking counts a word in the name three times. The id repeats the
                # path, the title says what a person would ask for: both count.
                # A search for the exact id still answers with that action alone.
                name=e.id if e.id.casefold() == exact else f"{e.id} {e.title}",
                description=f"{e.title}. {e.description} {e.area} {e.path}",
                input_schema=getattr(e, "parameters", {}),
                risk_tier=(  # type: ignore[arg-type]
                    "safe" if e.id in pointers else effective_tier(e, policy)
                ),
            )
            for e in entries
        ]
        found = discover(descriptors, query)
        actions = []
        # What the search hit that is not an app action: the tool that does it.
        use_instead: dict[str, list[str]] = {}
        for item in found["tools"][:_MAX_RESULTS]:
            action_id = item["name"].split(" ", 1)[0]
            pointer = pointers.get(action_id)
            if pointer is not None:
                use_instead.setdefault(pointer.instead, []).append(pointer.title)
                continue
            entry = catalog[action_id]
            tier = effective_tier(entry, policy)
            actions.append(
                {
                    "action_id": entry.id,
                    "title": entry.title,
                    "does": entry.description,
                    "area": entry.area,
                    "runs": {"safe": "freely", "monitor": "freely", "ask": "asks first"}.get(
                        tier, "blocked by the user"
                    ),
                    "parameters": entry.parameters,
                    **({"instead": entry.instead} if entry.instead else {}),
                }
            )
        return ToolResult(
            success=True,
            output={
                **(
                    {"use_instead": [
                        {"not_an_app_action": titles, "use": use}
                        for use, titles in use_instead.items()
                    ]}
                    if use_instead else {}
                ),
                "actions": actions,
                "total_matches": found["total"],
            },
        )


def _extract_action_body(
    entry: Any, params: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    """Extract request body only when ``entry.has_body`` is True."""
    if not entry.has_body:
        return None, params
    body = params.pop("body", None)
    if body is None and params:
        return params, {}  # a model that flattened the body still gets it through
    return body, params


#: Stands for the id of the chat the call comes from. The model is not told its own
#: id: a conversation copied into a new chat would go on naming the old one.
THIS_CHAT = "this_chat"


def _name_this_chat(value: Any, chat: str) -> Any:
    """``value`` with every :data:`THIS_CHAT` in it replaced by ``chat``."""
    if isinstance(value, dict):
        return {k: _name_this_chat(v, chat) for k, v in value.items()}
    if isinstance(value, list):
        return [_name_this_chat(v, chat) for v in value]
    if value != THIS_CHAT:
        return value
    if not chat:
        raise ValueError(f"{THIS_CHAT} needs a chat, and this call does not come from one.")
    return chat


def _call_params(entry: Any, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The action's path with its parameters filled in, and the ones left over."""
    from dodaios.society.inherit import caller_session_id

    params = _name_this_chat(dict((args or {}).get("params") or {}), caller_session_id() or "")
    path = entry.path
    for name in entry.path_params:
        if name not in params:
            raise ValueError(f"Missing path parameter {name!r}.")
        path = path.replace("{" + name + "}", quote(str(params.pop(name)), safe=""))
    return path, params


class RunAppActionTool:
    """Run one app action by id, under the person's per-action policy."""

    name: str = "run-app-action"
    risk_tier: str = "monitor"
    is_action_tool: bool = True
    policy_reads_catalog = True
    description: str = (
        "Run one Dodaios app action found with find-app-action. Pass its action_id and "
        "params: path and query parameters by name, the request body under 'body'. "
        "Report the result the tool returns, never your assumption; a blocked action "
        "stays blocked — tell the user it is switched off for Dodaios. Write this_chat "
        "as the value where the id of the chat you are in is needed."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action_id": {"type": "string", "description": "Id from find-app-action."},
            "params": {"type": "object", "description": "Parameters as listed by the search."},
        },
        "required": ["action_id"],
    }

    def __init__(self, runtime: Any = None) -> None:
        if runtime is None:
            from dodaios.plugins.tool.app_command import _Runtime

            runtime = _Runtime()
        self._runtime = runtime

    @staticmethod
    def _reads(args: dict[str, Any]) -> bool:
        """Does this action only read? The catalog's own rule (``default_tier``).

        A GET that is not marked dangerous reads. The person's per-action mode
        still decides whether it runs (``risk_tier_for_args``); this only says
        what it is, so a voice read is never treated as a change, nor answered
        from an earlier call's result. Deliberately no ``read_only_for_args``:
        a read-only chat keeps refusing app actions as before.
        """
        from dodaios.app_actions.catalog import default_tier

        entry = _catalog().get(str((args or {}).get("action_id") or ""))
        return entry is not None and default_tier(entry) == "safe"

    def describe_args(self, args: dict[str, Any]) -> dict[str, str]:
        entry = _catalog().get(str((args or {}).get("action_id") or ""))
        return {
            "level": "read" if self._reads(args) else "modify",
            # Named in a confirmation question when the action asks first.
            "commands": entry.title
            if entry is not None
            else str((args or {}).get("action_id") or ""),
        }

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        from dodaios.app_actions import history
        from dodaios.app_actions.policy import effective_tier

        entry = _catalog().get(str((args or {}).get("action_id") or ""))
        if entry is None:
            return "safe"  # execute refuses an unknown id without side effects
        tier = effective_tier(entry)
        if tier == "block":
            history.record(entry.id, "blocked", "Blocked by the action policy", via=self.name)
        return tier

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        from dodaios.app_actions import history
        from dodaios.app_actions.policy import effective_tier

        action_id = str((args or {}).get("action_id") or "")
        entry = (await asyncio.to_thread(_catalog)).get(action_id)
        if entry is None:
            return ToolResult(
                success=False,
                output=None,
                error=f"Unknown action {action_id!r}. Search with find-app-action first.",
            )
        if effective_tier(entry) == "block":
            # The executor already refuses a blocked tier; this keeps a direct
            # call honest too.
            history.record(entry.id, "blocked", "Blocked by the action policy", via=self.name)
            return ToolResult(
                success=False, output=None, error="The user blocked this action for Dodaios."
            )
        try:
            path, params = _call_params(entry, args)
        except ValueError as exc:  # the text is the model's answer; nothing ran
            return ToolResult(success=False, output=None, error=str(exc))
        query = {k: params.pop(k) for k in list(params) if k in entry.query_params}
        body, params = _extract_action_body(entry, params)
        # A misspelled name used to be dropped and the action ran on defaults.
        body_fields = (entry.parameters.get("properties", {}).get("body") or {}).get("properties")
        unknown = sorted(params) + (
            [f"body.{k}" for k in body if k not in body_fields]
            if isinstance(body, dict) and body_fields
            else []
        )
        if unknown:
            valid = [*entry.path_params, *entry.query_params]
            body_names = [f"body.{k}" for k in body_fields or ()]
            valid += body_names or (["body"] if entry.has_body else [])
            return ToolResult(
                success=False,
                output={"action_id": entry.id, "executed": False},
                error=(
                    f"Unknown parameter(s) {', '.join(unknown)} for {entry.title}; nothing ran. "
                    f"Valid: {', '.join(valid) or 'none'}."
                ),
            )
        status, data = await self._request(entry.method, path, query, body)
        if status is None:
            history.record(entry.id, "failed", str(data), via=self.name)
            return ToolResult(success=False, output=None, error=str(data))
        if status >= 400:
            detail = data.get("detail", data) if isinstance(data, dict) else data
            history.record(entry.id, "failed", f"HTTP {status}: {detail}", via=self.name)
            log.info("app action %s refused: HTTP %s %s", entry.id, status, str(detail)[:500])
            return ToolResult(
                success=False,
                output={"action_id": entry.id, "status": status},
                error=f"{entry.title} failed: HTTP {status}: {detail}",
            )
        history.record(entry.id, "ran", entry.title, via=self.name)
        return ToolResult(success=True, output={"action_id": entry.id, "response": _trim(data)})

    async def _request(
        self, method: str, path: str, query: dict[str, Any], body: Any
    ) -> tuple[int | None, Any]:
        import httpx

        from dodaios.agent_chat.dodaios_harness import HEADER_NAME
        from dodaios.society.inherit import caller_session_id
        from dodaios.tasks.context import CLIENT_TIMEZONE_HEADER, turn_timezone

        transport = self._runtime.resolve_transport()
        if transport is None:
            return None, "The app server is not available in this runtime."
        headers: dict[str, str] = {}
        key = self._runtime.control_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        zone = turn_timezone()
        if zone:
            headers[CLIENT_TIMEZONE_HEADER] = zone
        session_id = caller_session_id()
        if session_id:
            headers[HEADER_NAME] = session_id
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1", headers=headers, timeout=60.0
            ) as client:
                resp = await client.request(
                    method,
                    path,
                    params=query or None,
                    json=body if method != "GET" and body is not None else None,
                )
        except httpx.HTTPError as exc:
            # The transport error is returned to the model as the tool result.
            return None, f"transport error: {exc}"
        kind = resp.headers.get("content-type", "")
        if resp.content and not kind.startswith(("application/json", "text/")):
            # An image or download read as text is noise; say what came back.
            return resp.status_code, {"content_type": kind, "bytes": len(resp.content)}
        try:
            data = resp.json() if resp.content else None
        except ValueError:
            # A non-JSON body is still a valid answer; hand back the raw text.
            data = resp.text
        return resp.status_code, data


def _trim(data: Any) -> Any:
    from dodaios.plugins.tool.app_command import _without_snapshots

    data = _without_snapshots(data)
    if _size(data) <= _MAX_RESPONSE_CHARS:
        return data
    # Shorten structurally so the model still gets valid JSON: long lists keep
    # their first items plus a count, long strings their start. Cutting the
    # serialized text mid-item handed over broken data.
    for keep in (20, 8, 3, 1):
        shortened = _shorten(data, keep)
        if _size(shortened) <= _MAX_RESPONSE_CHARS:
            return {"truncated": True, "data": shortened}
    return {
        "truncated": True,
        "note": "The response is too large; narrow the request with its parameters.",
    }


def _size(data: Any) -> int:
    return len(json.dumps(data, ensure_ascii=False, default=str))


def _shorten(data: Any, keep: int, depth: int = 0) -> Any:
    if depth > 6:
        return "..."
    if isinstance(data, list):
        items = [_shorten(item, keep, depth + 1) for item in data[:keep]]
        return items + ([f"... {len(data) - keep} more"] if len(data) > keep else [])
    if isinstance(data, dict):
        return {k: _shorten(v, keep, depth + 1) for k, v in data.items()}
    if isinstance(data, str) and len(data) > 200 * keep:
        return data[: 200 * keep] + "..."
    return data
