"""Client side of one Agent Client Protocol (ACP) prompt turn.

ACP is JSON-RPC 2.0 over the agent process' stdio, one JSON object per line
(https://agentclientprotocol.com). Hermes (``hermes acp``) and OpenClaw
(``openclaw acp``) both speak it, and it is the interface their projects
version and document for embedding hosts — which is why Jarvis drives them
through it instead of their CLI flags or internal APIs: an upstream update
keeps working as long as the protocol does.

One :class:`AcpTurn` drives one process from handshake to the prompt's
response (a warm process, ``warm.Lease``, starts at the session or the prompt):

1. ``initialize`` (protocol version + client capabilities),
2. ``session/load`` of the stored conversation, or ``session/new``,
3. ``session/prompt`` with the turn's text,

and translates every ``session/update`` notification into agent-chat events
(``assistant_text``, ``reasoning``, ``tool_call``, ``tool_result``,
``usage_delta``). The agent's own ``session/request_permission`` requests are
answered from the chat's approval card. History replayed during
``session/load`` is swallowed: the chat already shows it.

The class is transport-free: the CLI runner pumps lines into
:meth:`AcpTurn.on_message` and supplies an :class:`AcpIO` for writing frames,
emitting events and asking the person. That keeps process ownership (job
objects, cancellation, remote placement, rollover) in one place.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from dodaios.agent_chat.events import (
    make_event,
    plan_steps,
    plan_update_events,
    prompt_suggestion_event,
)
from dodaios.agent_chat.subagent_events import (
    extract_spawn_entries,
    is_spawn_tool,
    make_subagent_finished,
    make_subagent_started,
    parse_launch_receipts,
    parse_swarm_action,
)
from dodaios.agent_chat.terminal_activity import TerminalActivity, terminal_fields
from dodaios.agent_chat.turn_errors import gateway_unavailable_reason
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    has_meaningful_usage,
    is_plausible_context,
    normalize_usage,
)
from dodaios.core.mcp_names import CLI_TOOL_PREFIX, TOOLS_SERVER_NAMES, cli_tool_name

log = logging.getLogger(__name__)

#: ACP protocol major version this client speaks.
PROTOCOL_VERSION: Final[int] = 1

_INITIALIZE_ID: Final[int] = 1
_SESSION_ID: Final[int] = 2
_PROMPT_ID: Final[int] = 3
#: Requests between the session and the prompt (model, mode) count up from here.
_FIRST_SETUP_ID: Final[int] = 100

#: Error text the CLI runner's resume-lost detection recognises
#: (``runner_cli._RESUME_LOST_MARKERS``) so a vanished conversation is
#: retried fresh with the transcript in front.
RESUME_LOST_ERROR: Final[str] = "ACP session not found"

#: JSON-RPC "method not found".
_METHOD_NOT_FOUND: Final[int] = -32601
#: ACP "authentication required".
_AUTH_REQUIRED: Final[int] = -32000

#: ``stopReason`` values that end a turn before its answer was complete.
_STOPPED_EARLY: Final[dict[str, str]] = {
    "max_tokens": "The answer stopped at the model's output limit.",
    "max_turn_requests": "The agent reached its step limit for one turn.",
    "cancelled": "The turn was cancelled before it finished.",
}

#: ``mcp_<server>_<tool>`` (Hermes), ``<server>__<tool>`` and
#: ``<server>.<tool>`` spellings of a tool on this app's own MCP server, per
#: name that server is registered under. Normalised to the
#: ``mcp__<server>__<tool>`` form the society checkpoints and quests read.
_OWN_TOOL_PREFIXES: Final[tuple[tuple[str, str], ...]] = tuple(
    (prefix, server)
    for server in TOOLS_SERVER_NAMES
    for prefix in (f"mcp_{server}_", f"{server}__", f"{server}.")
)
_IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][\w.:-]{0,120}$")

#: What a ``cancelled`` stop reason means when this client never sent
#: ``session/cancel``: the runtime ended the run on its own (OpenClaw does so
#: for a run that failed before its reply).
_ENDED_BY_RUNTIME: Final[str] = "The runtime ended the run before it finished."

#: Replies a runtime keeps out of the chat on purpose (OpenClaw's silent tokens).
_SILENT_REPLY: Final[re.Pattern[str]] = re.compile(r"^\W*(NO_REPLY|HEARTBEAT_OK)\W*$")

#: Reasoning effort levels from lightest to deepest, for snapping onto narrower ladders.
_EFFORT_ORDER: Final[tuple[str, ...]] = ("low", "medium", "high", "xhigh", "max")


class AcpIO(Protocol):
    """What a turn needs from its host."""

    async def write(self, frame: dict[str, Any]) -> None: ...

    async def emit(self, event: dict[str, Any]) -> None: ...

    async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        """Answer ``allow`` / ``allow_always`` / ``deny`` / ``cancel``."""
        ...


def _mcp_servers_from_meta(raw_servers: Any) -> list[McpServer]:
    servers: list[McpServer] = []
    for raw in raw_servers or ():
        if not isinstance(raw, Mapping):
            continue
        servers.append(
            McpServer(
                name=str(raw.get("name") or ""),
                url=str(raw.get("url") or ""),
                headers={str(k): str(v) for k, v in (raw.get("headers") or {}).items()},
                command=str(raw.get("command") or ""),
                args=[str(a) for a in (raw.get("args") or ())],
                env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
            )
        )
    return servers


def _opt_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    return str(value) if value else None


def _opt_dict(data: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    value = data.get(key)
    return dict(value) if isinstance(value, Mapping) else None


def _acp_turn_from_hosted_meta(
    cls: type[AcpTurn], turn_id: str, data: Mapping[str, Any]
) -> AcpTurn:
    raw_window = data.get("context_window")
    return cls(
        turn_id=turn_id,
        cwd=str(data.get("cwd") or ""),
        prompt_text=str(data.get("prompt_text") or ""),
        resume=_opt_str(data, "resume"),
        mcp_servers=_mcp_servers_from_meta(data.get("mcp_servers")),
        auto_allow=bool(data.get("auto_allow")),
        auto_deny=bool(data.get("auto_deny")),
        always_ask=bool(data.get("always_ask")),
        client_name=str(data.get("client_name") or "dodaios"),
        client_version=str(data.get("client_version") or ""),
        report_session=_opt_str(data, "report_session"),
        session_meta=_opt_dict(data, "session_meta"),
        prompt_meta=_opt_dict(data, "prompt_meta"),
        mode=str(data.get("mode") or ""),
        model=str(data.get("model") or ""),
        effort=str(data.get("effort") or ""),
        supported_mcp_only=bool(data.get("supported_mcp_only")),
        idle_limit=bool(data.get("idle_limit", True)),
        sign_in_hint=str(data.get("sign_in_hint") or ""),
        runner=str(data.get("runner") or ""),
        context_window=int(raw_window) if isinstance(raw_window, int) else None,
        context_model=str(data.get("context_model") or ""),
    )


@dataclass(slots=True)
class McpServer:
    """One MCP server handed to the agent with ``session/new``/``session/load``."""

    name: str
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)

    def to_acp(self) -> dict[str, Any]:
        if self.command:
            return {
                "name": self.name,
                "command": self.command,
                "args": list(self.args),
                "env": [{"name": k, "value": v} for k, v in self.env.items()],
            }
        return {
            "type": "http",
            "name": self.name,
            "url": self.url,
            "headers": [{"name": k, "value": v} for k, v in self.headers.items()],
        }


def normalize_tool_name(name: str) -> str:
    """Give a tool on this app's MCP server the ``mcp__<server>__<tool>`` name it is read by.

    The server part stays the one the runtime used: a session mounted under an
    earlier name keeps reporting it, and every reader accepts both.
    """
    if name.startswith(CLI_TOOL_PREFIX):
        return name
    for prefix, server in _OWN_TOOL_PREFIXES:
        if name.startswith(prefix):
            return cli_tool_name(name[len(prefix) :], server)
    return name


_ACP_REASONING_TYPES: Final[frozenset[str]] = frozenset(
    {"think", "thinking", "thought", "reasoning", "redacted_thinking"}
)


def _reasoning_block_text(block: dict[str, Any]) -> str:
    if str(block.get("type") or "").strip().lower() == "redacted_thinking":
        return ""
    return str(
        block.get("thinking")
        or block.get("thought")
        or block.get("reasoning")
        or block.get("text")
        or ""
    )


def _content_text(content: Any, *, include_reasoning: bool = False) -> str:
    """Text of an ACP content block, a list of them, or a tool-call content list."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_content_text(item, include_reasoning=include_reasoning) for item in content)
    if not isinstance(content, dict):
        return ""
    btype = str(content.get("type") or "").strip().lower()
    if btype in _ACP_REASONING_TYPES:
        return _reasoning_block_text(content) if include_reasoning else ""
    if btype == "text":
        return str(content.get("text") or "")
    if btype == "content":
        return _content_text(content.get("content"), include_reasoning=include_reasoning)
    if btype == "diff":
        return f"edited {content.get('path') or 'a file'}"
    return str(content.get("text") or "") if "text" in content else ""


def _first_text_suggestion(suggestions: Any) -> str:
    """The likeliest suggested prompt that is only text: all a composer can offer greyed."""
    for row in suggestions if isinstance(suggestions, list) else []:
        blocks = row.get("prompt") if isinstance(row, dict) else None
        if isinstance(blocks, list) and all(
            isinstance(block, dict) and block.get("type") == "text" for block in blocks
        ):
            text = _content_text(blocks).strip()
            if text:
                return text
    return ""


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


def _reasoning_text_only(content: Any) -> str:
    """Extract only reasoning-typed blocks carried inside an ACP message chunk."""
    if isinstance(content, list):
        return "".join(_reasoning_text_only(item) for item in content)
    if not isinstance(content, dict):
        return ""
    btype = str(content.get("type") or "").strip().lower()
    if btype in _ACP_REASONING_TYPES:
        return _reasoning_block_text(content)
    if btype == "content":
        return _reasoning_text_only(content.get("content"))
    return ""


@dataclass(slots=True)
class AcpTurn:
    """State of one ACP turn; mirrors the CLI runner's per-shape state fields."""

    turn_id: str
    cwd: str
    prompt_text: str
    resume: str | None = None
    mcp_servers: list[McpServer] = field(default_factory=list)
    #: Answer the agent's permission requests with "allow" without asking
    #: (the chat's Bypass stance). Jarvis' own gates on MCP tools still apply.
    auto_allow: bool = False
    #: Refuse every permission request without asking (Plan mode: read only).
    auto_deny: bool = False
    #: "Always ask": an "allow always" answer allows this one call only.
    always_ask: bool = False
    #: Native tools the person allowed for the rest of the chat ("allow
    #: always" on a native tool's card, :meth:`native_permission`). Shared
    #: with the chat, which owns the set.
    native_always: set[str] = field(default_factory=set)
    #: The answers the model gateway gave this turn, ``(text, tool calls)``
    #: oldest first (``gateway.turn_replies``). OpenClaw's bridge streams a
    #: turn's later messages as offsets into the previous one, cutting their
    #: start off; the shown text is repaired from these.
    reply_texts: Callable[[], list[tuple[str, int]]] | None = None
    client_name: str = "dodaios"
    client_version: str = ""
    #: What the chat stores as its vendor session instead of the ACP session
    #: id (OpenClaw addresses the conversation by a fixed session key).
    report_session: str | None = None
    #: A warm process (``warm.Lease``) answered ``initialize`` already: its
    #: result, so the turn starts at the session instead of the handshake.
    initialized: dict[str, Any] | None = None
    #: The ACP session already open in that process with this turn's
    #: parameters: the turn goes straight to ``session/prompt``.
    open_session: str = ""
    #: ``_meta`` of ``session/new`` / ``session/load`` (OpenClaw: which
    #: Gateway session, and whether to reset it) and of ``session/prompt``
    #: (OpenClaw: this prompt's thinking level).
    session_meta: dict[str, Any] | None = None
    prompt_meta: dict[str, Any] | None = None
    #: Replies the runtime posts as the assistant's message when the turn
    #: failed before any model call (OpenClaw: an unsupported thinking level,
    #: an interruption). The first group of a match is the reason; such a
    #: reply ends the turn as an error instead of showing as the answer.
    failure_replies: tuple[re.Pattern[str], ...] = ()
    #: The session mode this turn must run in. It is set, and confirmed by the
    #: agent, before the prompt is sent; otherwise nothing is sent.
    mode: str = ""
    #: The model picked for this turn, checked against the session's own model
    #: option where it has one. A family name ("opus") matches its members.
    model: str = ""
    #: Reasoning effort picked for this turn (``thought_level`` configOption).
    effort: str = ""
    #: Leave out HTTP tool servers the agent did not say it can use.
    supported_mcp_only: bool = False
    #: False: a silent agent is never stopped once its session is open.
    idle_limit: bool = True
    #: Shown instead of the agent's own "authentication required".
    sign_in_hint: str = ""
    #: Optional callback receiving ``available_commands_update`` command dicts.
    on_commands: Callable[[list[dict[str, Any]]], None] | None = None
    #: Optional callback receiving native titles from ``session_info_update``.
    on_title: Callable[[str], None] | None = None
    #: Coding-agent runner name (``agy-cli``, ``devin-cli``, ``hermes-cli``, ``openclaw-cli``).
    runner: str = ""
    #: Known context window size from the runtime route, if any.
    context_window: int | None = None
    #: Model id reported in ``context_usage`` when not switching via ACP ``_plan_model``.
    context_model: str = ""
    #: Optional gateway usage snapshot ``() -> (usage, ctx_used, ctx_window, model)``.
    usage_snapshot: Callable[[], tuple[dict[str, int], int, int | None, str]] | None = None
    #: Inline ``(mime, base64)`` image blocks attached when ``promptCapabilities.image`` is true.
    image_blocks: list[tuple[str, str]] = field(default_factory=list)

    # --- fields the CLI runner reads after the turn ---
    vendor_session: str | None = None
    #: Latest native session title announced by ``session_info_update``.
    cli_title: str = ""
    status: str = "done"
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None
    emitted_text: bool = False
    result_text: str = ""
    saw_result: bool = False
    stop_reason: str = ""
    emitted_tool_ids: set[str] = field(default_factory=set)
    #: The runtime answered ``session/prompt`` with a result: its process and
    #: the Gateway behind it work, whatever the turn's own outcome.
    prompt_answered: bool = False
    #: Shared live usage/context tracker synced with ``UsageWatch`` and stream chunks.
    usage_tracker: LiveUsageTracker | None = field(default=None, init=False)

    # --- what the agent announced in ``initialize`` ---
    agent_name: str = ""
    agent_version: str = ""
    can_load: bool = False
    can_http_mcp: bool = False
    can_image: bool = False

    #: Requests to be confirmed before the prompt: ``(request, what failed)``.
    _setup: list[tuple[dict[str, Any], str]] = field(default_factory=list, init=False)
    _prompt_sent: bool = field(default=False, init=False)
    _acp_session: str = field(default="", init=False)
    _replaying: bool = field(default=False, init=False)
    _text_id: str = field(default="", init=False)
    _text_parts: list[str] = field(default_factory=list, init=False)
    _thought_parts: list[str] = field(default_factory=list, init=False)
    _thought_started: float | None = field(default=None, init=False)
    _terminals: TerminalActivity = field(default_factory=TerminalActivity, init=False)
    _tool_names: dict[str, str] = field(default_factory=dict, init=False)
    _tool_started: dict[str, float] = field(default_factory=dict, init=False)
    _finished_tools: set[str] = field(default_factory=set, init=False)
    _spawn_tools: set[str] = field(default_factory=set, init=False)
    _swarm_title: str = field(default="", init=False)
    _swarm_workers: dict[str, str] = field(default_factory=dict, init=False)
    _spawn_batches: dict[str, list[tuple[str, dict[str, Any]]]] = field(
        default_factory=dict, init=False
    )
    _child_threads: dict[str, str] = field(default_factory=dict, init=False)
    _child_tool_owners: dict[str, str] = field(default_factory=dict, init=False)
    _announced_children: set[str] = field(default_factory=set, init=False)
    _failure_reply: str = field(default="", init=False)
    _cancel_sent: bool = field(default=False, init=False)
    #: Text was shown after the last tool call (``_flush_text``).
    _text_since_tool: bool = field(default=False, init=False)
    #: The agent's to-do list as it was last told, and how often it was told.
    _plan: list[dict[str, str]] = field(default_factory=list, init=False)
    _plan_calls: int = field(default=0, init=False)
    #: The tag of the CLI process this turn reads (``runner_cli.run_tag``):
    #: a turn run twice must not reuse its first run's to-do list ids.
    run: str = field(default="", init=False)

    # ------------------------------------------------------------------ frames

    def place_remote(self, cwd: str) -> None:
        """Bind session/new and session/load to the actual host before initialize."""
        if self.initialized is not None or self.open_session:
            raise ValueError("A warm runtime cannot be moved to another computer.")
        self.cwd = cwd
        # The local process's stdio commands and loopback URLs are not
        # transferable. Remote tools have their own authenticated bridge.
        self.mcp_servers = []

    def opening_frame(self) -> str:
        """The first request, written as soon as the process is there.

        ``initialize`` for a fresh process. On a warm one (``initialized``)
        the session request, or ``session/prompt`` straight away when the
        session is already open.
        """
        if self.initialized is None:
            return frame_line(
                initialize_request(_INITIALIZE_ID, self.client_version, self.client_name)
            )
        self._take_initialize(self.initialized)
        if self.open_session:
            self._acp_session = self.open_session
            self.vendor_session = self.report_session or self._acp_session
            return frame_line(self._prompt_request())
        request = self._session_request()
        return frame_line(request) if request is not None else ""

    def to_hosted_meta(self) -> dict[str, Any]:
        """Serializable turn config so a restarted app can rebuild this state."""
        return {
            "cwd": self.cwd,
            "prompt_text": self.prompt_text,
            "resume": self.resume,
            "mcp_servers": [
                {
                    "name": server.name,
                    "url": server.url,
                    "headers": dict(server.headers),
                    "command": server.command,
                    "args": list(server.args),
                    "env": dict(server.env),
                }
                for server in self.mcp_servers
            ],
            "auto_allow": self.auto_allow,
            "auto_deny": self.auto_deny,
            "always_ask": self.always_ask,
            "client_name": self.client_name,
            "client_version": self.client_version,
            "report_session": self.report_session,
            "session_meta": dict(self.session_meta) if self.session_meta else None,
            "prompt_meta": dict(self.prompt_meta) if self.prompt_meta else None,
            "mode": self.mode,
            "model": self.model,
            "effort": self.effort,
            "supported_mcp_only": self.supported_mcp_only,
            "idle_limit": self.idle_limit,
            "sign_in_hint": self.sign_in_hint,
            "runner": self.runner,
            "context_window": self.context_window,
            "context_model": self.context_model,
        }

    @classmethod
    def from_hosted_meta(cls, turn_id: str, data: Mapping[str, Any]) -> AcpTurn:
        """Rebuild an ``AcpTurn`` from :meth:`to_hosted_meta` after a restart."""
        return _acp_turn_from_hosted_meta(cls, turn_id, data)

    @property
    def acp_session(self) -> str:
        """The ACP session the turn ran in ("" before it opened)."""
        return self._acp_session

    @staticmethod
    def is_prompt_response(obj: dict[str, Any]) -> bool:
        """Only the reply to session/prompt ends the turn, even after session/cancel."""
        return (
            obj.get("id") == _PROMPT_ID
            and "method" not in obj
            and ("result" in obj or "error" in obj)
        )

    def cancel_frame(self) -> dict[str, Any] | None:
        """The ``session/cancel`` notification for the running prompt (``None`` when
        no prompt is in flight). The agent answers the prompt with
        ``stopReason: cancelled`` once its turn has wound down."""
        if not self._acp_session or self.saw_result:
            return None
        self._cancel_sent = True
        return {
            "jsonrpc": "2.0",
            "method": "session/cancel",
            "params": {"sessionId": self._acp_session},
        }

    @property
    def handshaken(self) -> bool:
        """Whether the session is open (``session/new`` / ``session/load`` answered)."""
        return bool(self._acp_session)

    def tool_running(self) -> bool:
        """Whether a tool call started and has not reported its end yet."""
        return any(call not in self._finished_tools for call in self._tool_started)

    def _session_params(self) -> dict[str, Any]:
        servers = self.mcp_servers
        if self.supported_mcp_only and not self.can_http_mcp:
            servers = [server for server in servers if server.command]
        return session_params(self.cwd, servers, self.session_meta)

    def _take_initialize(self, res: dict[str, Any]) -> None:
        info = res["agentInfo"] if isinstance(res.get("agentInfo"), dict) else {}
        self.agent_name = str(info.get("name") or "")
        self.agent_version = str(info.get("version") or "")
        raw_caps = res.get("agentCapabilities")
        caps: dict[str, Any] = raw_caps if isinstance(raw_caps, dict) else {}
        self.can_load = bool(caps.get("loadSession"))
        mcp = caps.get("mcpCapabilities")
        self.can_http_mcp = isinstance(mcp, dict) and bool(mcp.get("http"))
        prompt_caps = caps.get("promptCapabilities")
        self.can_image = isinstance(prompt_caps, dict) and bool(prompt_caps.get("image"))

    def _session_request(self) -> dict[str, Any] | None:
        """``session/load`` or ``session/new``; ``None`` when the turn failed instead."""
        if self.resume and self.can_load:
            self._replaying = True
            params = self._session_params() | {"sessionId": self.resume}
            return _request(_SESSION_ID, "session/load", params)
        if self.resume:
            # The agent cannot reopen conversations: let the runner start
            # fresh with the transcript in front instead.
            self._fail(f"{RESUME_LOST_ERROR}: this agent cannot load sessions")
            return None
        return _request(_SESSION_ID, "session/new", self._session_params())

    def _prompt_request(self) -> dict[str, Any]:
        prompt_blocks: list[dict[str, Any]] = []
        if self.can_image and self.image_blocks:
            prompt_blocks.extend(
                {"type": "image", "mimeType": mime, "data": data}
                for mime, data in self.image_blocks
            )
        prompt_blocks.append({"type": "text", "text": self.prompt_text})
        params: dict[str, Any] = {
            "sessionId": self._acp_session,
            "prompt": prompt_blocks,
        }
        if self.prompt_meta:
            params["_meta"] = dict(self.prompt_meta)
        return _request(_PROMPT_ID, "session/prompt", params)

    def _signed_out(self, error: dict[str, Any] | None) -> bool:
        return bool(self.sign_in_hint) and (error or {}).get("code") == _AUTH_REQUIRED

    async def _next_step(self, io: AcpIO) -> None:
        """The next request to be confirmed, or the prompt once all are."""
        self._prompt_sent = not self._setup
        await io.write(self._setup[0][0] if self._setup else self._prompt_request())

    def _plan_setup(self, session: dict[str, Any]) -> str:
        """Queue what must be set before the prompt; returns why the turn cannot run.

        The model comes first: changing it may reset the effort or mode.
        """
        problem = self._plan_model(session) if self.model else ""
        if problem:
            return problem
        if self.effort:
            self._plan_effort(session)
        if not self.mode:
            return ""
        reported = session.get("modes")
        modes: dict[str, Any] = reported if isinstance(reported, dict) else {}
        offered = {
            str(mode.get("id") or "")
            for mode in modes.get("availableModes") or []
            if isinstance(mode, dict)
        }
        failed = f"The agent could not switch to the permission mode '{self.mode}'."
        if self.mode not in offered:
            return f"{failed} Your message was not sent."
        if self._setup or modes.get("currentModeId") != self.mode:
            self._add_setup("session/set_mode", {"modeId": self.mode}, failed)
        return ""

    def _plan_effort(self, session: dict[str, Any]) -> None:
        """Queue a reasoning-effort switch when the session exposes ``thought_level``."""
        options = session.get("configOptions")
        option = next(
            (
                item
                for item in (options if isinstance(options, list) else [])
                if isinstance(item, dict)
                and (item.get("category") == "thought_level" or item.get("id") == "thought_level")
            ),
            None,
        )
        if option is None:
            return
        names = _option_names(option.get("options"))
        if not names:
            return
        by_lower = {value.lower(): value for value in names}
        wanted = self.effort.strip().lower()
        chosen = by_lower.get(wanted)
        if chosen is None and wanted in _EFFORT_ORDER:
            idx = _EFFORT_ORDER.index(wanted)
            lower = [by_lower[lvl] for lvl in _EFFORT_ORDER[: idx + 1] if lvl in by_lower]
            chosen = lower[-1] if lower else None
        if chosen is None:
            return
        current = str(option.get("currentValue") or "")
        if self._setup or chosen != current:
            self._add_setup(
                "session/set_config_option",
                {"configId": str(option.get("id") or "thought_level"), "value": chosen},
                f"The agent could not switch to reasoning effort '{self.effort}'.",
            )

    def _plan_model(self, session: dict[str, Any]) -> str:
        """Queue a model switch when the session runs on another one."""
        options = session.get("configOptions")
        option = next(
            (
                item
                for item in (options if isinstance(options, list) else [])
                if isinstance(item, dict) and item.get("category") == "model"
            ),
            None,
        )
        if option is None:
            return ""
        names = _option_names(option.get("options"))
        current = str(option.get("currentValue") or "")
        wanted = self.model.lower()
        exact = next((value for value in names if value.lower() == wanted), None)
        if exact is not None:
            if exact != current:
                self._add_setup(
                    "session/set_config_option",
                    {"configId": str(option.get("id") or ""), "value": exact},
                    f"The agent could not switch to the model '{self.model}'.",
                )
            return ""
        if current not in names or wanted in f"{current} {names[current]}".lower():
            # Nothing to compare with, or already a member of the picked family.
            return ""
        if self.resume:
            # A family name is resolved only when a conversation starts: the
            # runner opens a new one with the transcript in front.
            return f"{RESUME_LOST_ERROR}: it runs on another model"
        return (
            f"The model '{self.model}' is not offered by this account. "
            "Pick another one. Your message was not sent."
        )

    def _add_setup(self, method: str, params: dict[str, Any], problem: str) -> None:
        rid = _FIRST_SETUP_ID + len(self._setup)
        request = _request(rid, method, {"sessionId": self._acp_session, **params})
        self._setup.append((request, problem))

    # ---------------------------------------------------------------- dispatch

    async def on_message(self, obj: dict[str, Any], io: AcpIO) -> None:
        """Handle one JSON object read from the agent's stdout."""
        method = obj.get("method")
        if isinstance(method, str):
            if "id" in obj and obj.get("id") is not None:
                await self._on_agent_request(obj, method, io)
            elif method == "session/update":
                raw_params = obj.get("params")
                params: dict[str, Any] = (
                    raw_params if isinstance(raw_params, dict) else {}
                )
                if not self._replaying:
                    await self._on_update(params, io)
                else:
                    sent = params.get("update")
                    if (
                        isinstance(sent, dict)
                        and sent.get("sessionUpdate") == "session_info_update"
                    ):
                        self._on_session_info(sent)
            return
        if "id" in obj:
            await self._on_response(obj, io)

    async def _on_response(self, obj: dict[str, Any], io: AcpIO) -> None:
        rid = obj.get("id")
        # A repeated handshake reply must not start another session or send
        # the same work order again, including while replaying hosted input.
        if self.saw_result or (rid == _INITIALIZE_ID and self.initialized is not None):
            return
        error = obj.get("error") if isinstance(obj.get("error"), dict) else None
        result = obj.get("result")
        if rid == _INITIALIZE_ID:
            if error is not None:
                self._fail(f"ACP initialize failed: {_error_text(error)}")
                return
            self.initialized = result if isinstance(result, dict) else {}
            self._take_initialize(self.initialized)
            request = self._session_request()
            if request is not None:
                await io.write(request)
            return
        if rid == _SESSION_ID and not self._acp_session:
            await self._on_session(error, result, io)
        elif self._setup and rid == self._setup[0][0]["id"]:
            await self._on_setup(error, io)
        elif rid == _PROMPT_ID:
            await self._on_prompt_answer(error, result, io)

    async def _on_session(self, error: dict[str, Any] | None, result: Any, io: AcpIO) -> None:
        """The session is open, or could not be opened."""
        self._replaying = False
        # Hermes answers an unknown id with an empty result ({}), the
        # spec with null or an error; a real load always describes the
        # session (models, modes, _meta).
        if error is not None or (self.resume and not result):
            if self._signed_out(error):
                self._fail(self.sign_in_hint)
            elif self.resume:
                detail = _error_text(error) if error else "unknown id"
                self._fail(f"{RESUME_LOST_ERROR}: {detail}")
            else:
                self._fail(f"ACP session/new failed: {_error_text(error or {})}")
            return
        res = result if isinstance(result, dict) else {}
        self._acp_session = str(res.get("sessionId") or self.resume or "")
        if not self._acp_session:
            self._fail("ACP session/new returned no session id")
            return
        self.vendor_session = self.report_session or self._acp_session
        self._capture_session_model(res)
        problem = self._plan_setup(res)
        if problem:
            self._fail(problem)
            return
        await self._next_step(io)

    async def _on_setup(self, error: dict[str, Any] | None, io: AcpIO) -> None:
        """The agent answered a request that must be confirmed before the prompt."""
        _, problem = self._setup.pop(0)
        if error is not None:
            self._setup.clear()
            self._fail(f"{problem} Your message was not sent. ({_error_text(error)})")
            return
        await self._next_step(io)

    async def _on_prompt_answer(
        self, error: dict[str, Any] | None, result: Any, io: AcpIO
    ) -> None:
        """The prompt is over."""
        await self._flush_thought(io)
        await self._flush_text(io)
        self.saw_result = True
        if error is not None:
            hint = self.sign_in_hint if self._signed_out(error) else ""
            self._fail(hint or _error_text(error))
            return
        res = result if isinstance(result, dict) else {}
        self.prompt_answered = True
        self.stop_reason = str(res.get("stopReason") or "")
        usage_ev = self._take_usage(res.get("usage"), from_prompt_result=True)
        if usage_ev is not None:
            await io.emit(usage_ev)
        await self._sync_gateway_usage(io)
        tracker = self._tracker()
        if not tracker.prefer_watcher_context:
            ctx_ev = tracker.finish_context_event()
            if ctx_ev is not None:
                await io.emit(ctx_ev)
        if self._failure_reply:
            self._fail(self._failure_reply.strip())
            return
        await self._show_lost_final(io)
        early = _STOPPED_EARLY.get(self.stop_reason, "")
        if self.stop_reason == "cancelled" and not self._cancel_sent:
            early = _ENDED_BY_RUNTIME
        if self.stop_reason == "refusal" and not self.emitted_text:
            self._fail("The model refused this request.")
        elif early and not self.emitted_text:
            self._fail(early)
        elif early:
            self._fail(f"{early} ({self.stop_reason})")
            # Retain the partial answer while reporting that the turn is incomplete.
            await io.emit(
                make_event(
                    "notice",
                    {
                        "kind": "stop_reason",
                        "turn_id": self.turn_id,
                        "stop_reason": self.stop_reason,
                        "text": early,
                    },
                )
            )

    async def cancel(self, io: AcpIO) -> None:
        """Abort the upstream session before its stdio bridge is terminated."""
        if self._acp_session and not self.saw_result:
            self._cancel_sent = True
            await io.write({
                "jsonrpc": "2.0", "method": "session/cancel",
                "params": {"sessionId": self._acp_session},
            })

    async def _on_agent_request(self, obj: dict[str, Any], method: str, io: AcpIO) -> None:
        rid = obj.get("id")
        params = obj["params"] if isinstance(obj.get("params"), dict) else {}
        if method == "session/request_permission":
            outcome = await self._permission(params, io)
            await io.write({"jsonrpc": "2.0", "id": rid, "result": {"outcome": outcome}})
            return
        # fs/*, terminal/* and anything newer: not offered in initialize.
        await io.write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": _METHOD_NOT_FOUND, "message": f"{method} is not supported"},
            }
        )

    async def _permission(self, params: dict[str, Any], io: AcpIO) -> dict[str, Any]:
        options = [o for o in params.get("options") or [] if isinstance(o, dict)]
        by_kind: dict[str, str] = {}
        for option in options:
            kind = str(option.get("kind") or "")
            if kind and kind not in by_kind:
                by_kind[kind] = str(option.get("optionId") or "")
        call = params["toolCall"] if isinstance(params.get("toolCall"), dict) else {}
        call_id = str(call.get("toolCallId") or uuid.uuid4().hex)
        if call_id not in self.emitted_tool_ids and not (self.auto_allow or self.auto_deny):
            # The approval card sits on a tool row; give it one.
            await self._flush_text(io)
            await self._tool_start(call | {"toolCallId": call_id}, io)
        name = self._tool_names.get(call_id) or _tool_name(call)
        args = call["rawInput"] if isinstance(call.get("rawInput"), dict) else {}
        summary = str(call.get("title") or name)[:200]
        if self.auto_deny:
            decision = "deny"
        elif self.auto_allow:
            decision = "allow"
        else:
            await self._flush_text(io)
            decision = await io.ask(call_id, name, args, summary)
            if decision == "allow_always" and self.always_ask:
                decision = "allow"
        wanted: tuple[str, ...]
        if decision == "allow_always":
            wanted = ("allow_always", "allow_once")
        elif decision == "allow":
            wanted = ("allow_once", "allow_always")
        elif decision == "deny":
            wanted = ("reject_once", "reject_always")
        else:
            return {"outcome": "cancelled"}
        for kind in wanted:
            if by_kind.get(kind):
                return {"outcome": "selected", "optionId": by_kind[kind]}
        return {"outcome": "cancelled"}

    async def native_permission(
        self,
        io: AcpIO,
        call_id: str,
        name: str,
        args: dict[str, Any],
        title: str = "",
        *,
        read_only: bool = False,
    ) -> str:
        """Decide one native tool call the runtime cannot ask about itself.

        OpenClaw relays only exec approvals over ACP; its file tools (write,
        edit, apply_patch) are asked about here instead, by Dodaios' gate
        plugin in the Gateway (``openclaw_gate``). The chat's stance decides
        as for ``session/request_permission``: Bypass allows, Plan refuses,
        anything else shows the approval card on the tool's row. A reading
        tool (``read_only``) runs freely, also in Plan, and asks in "Always
        ask" only. Returns ``allow`` / ``allow_always`` / ``deny`` / ``cancel``.
        """
        if read_only and (self.auto_allow or not self.always_ask):
            return "allow"
        if self.auto_deny:
            return "deny"
        if self.auto_allow:
            return "allow"
        if name in self.native_always and not self.always_ask:
            return "allow"
        call_id = call_id or uuid.uuid4().hex
        await self._flush_text(io)
        if call_id not in self.emitted_tool_ids:
            # The approval card sits on a tool row; give it one.
            await self._tool_start(
                {"toolCallId": call_id, "title": title or name, "rawInput": args,
                 "_meta": {"toolName": name}},
                io,
            )
        summary = str(title or name)[:200]
        decision = await io.ask(call_id, self._tool_names.get(call_id) or name, args, summary)
        if decision == "allow_always":
            if self.always_ask:
                return "allow"
            self.native_always.add(name)
        return decision

    # ----------------------------------------------------------------- updates

    async def _on_message_chunk(self, raw_content: Any, io: AcpIO) -> None:
        thought = _reasoning_text_only(raw_content)
        if thought:
            await self._flush_text(io)
            await self._emit_thought_delta(thought, io)
        text = _content_text(raw_content)
        if not text:
            return
        await self._flush_thought(io)
        if self._failure_reply:
            # The rest of a failure notice that arrived in several chunks.
            self._failure_reply += text
            return
        reason = _failure_reason(text, self.failure_replies)
        if reason:
            # The runtime's own failure notice, not the model's answer.
            self._failure_reply = reason
            return
        if not self._text_id:
            self._text_id = f"acp-{self.turn_id}-{uuid.uuid4().hex[:8]}"
        self._text_parts.append(text)
        await io.emit(
            make_event(
                "text_delta",
                {"turn_id": self.turn_id, "message_id": self._text_id, "text": text},
            )
        )
        await self._emit_stream_usage(len(text), io)

    async def _on_update(self, params: dict[str, Any], io: AcpIO) -> None:
        sent = params.get("update")
        update: dict[str, Any] = sent if isinstance(sent, dict) else {}
        kind = str(update.get("sessionUpdate") or "")
        from dodaios.agent_runtimes.acp_subagents import extract_acp_subagent_owner

        owner, ctx_info = extract_acp_subagent_owner(
            update, self._child_threads, self._child_tool_owners
        )
        if owner:
            await self._on_child_update(owner, ctx_info, kind, update, io)
            return
        if kind == "agent_message_chunk":
            await self._on_message_chunk(update.get("content"), io)
        elif kind == "agent_thought_chunk":
            text = _content_text(update.get("content"), include_reasoning=True)
            if text:
                await self._flush_text(io)
                await self._emit_thought_delta(text, io)
        elif kind in ("tool_call", "tool_call_update"):
            await self._on_tool_update(kind, update, io)
        else:
            await self._on_meta_update(kind, update, io)

    async def _ensure_child_announced(
        self, owner: str, ctx_info: dict[str, Any] | None, io: AcpIO
    ) -> None:
        if owner in self._announced_children:
            return
        self._announced_children.add(owner)
        info = ctx_info or {}
        tid = str(info.get("thread_id") or "")
        if tid:
            self._child_threads[tid] = owner
        await io.emit(
            make_subagent_started(
                self.turn_id,
                owner,
                background=True,
                thread_id=tid,
                description=str(info.get("description") or ""),
                agent_type=str(info.get("agent_type") or ""),
                model=str(info.get("model") or ""),
                group=str(info.get("group") or ""),
                parent_agent_id=str(info.get("parent_agent_id") or ""),
            )
        )

    async def _on_child_tool(
        self, owner: str, kind: str, update: dict[str, Any], io: AcpIO
    ) -> None:
        call_id = str(update.get("toolCallId") or uuid.uuid4().hex)
        self._child_tool_owners[call_id] = owner
        if kind == "tool_call" or call_id not in self.emitted_tool_ids:
            self.emitted_tool_ids.add(call_id)
            name = normalize_tool_name(_tool_name(update))
            raw_input = update.get("rawInput")
            raw_args = update.get("args")
            args = (
                raw_input
                if isinstance(raw_input, dict)
                else (raw_args if isinstance(raw_args, dict) else {})
            )
            self._tool_names[call_id] = name
            self._tool_started[call_id] = time.perf_counter()
            await io.emit(
                make_event(
                    "tool_call",
                    {
                        "turn_id": self.turn_id,
                        "agent_id": owner,
                        "call_id": call_id,
                        "name": name,
                        "input": args,
                        "summary": str(update.get("title") or name)[:200],
                    },
                )
            )
        status = str(update.get("status") or "")
        if status in {"completed", "failed", "cancelled", "canceled"} and (
            call_id not in self._finished_tools
        ):
            self._finished_tools.add(call_id)
            output = self._tool_output_text(update)[:20_000]
            is_error = status != "completed"
            started = self._tool_started.get(call_id)
            duration_ms = int((time.perf_counter() - started) * 1000) if started else None
            await io.emit(
                make_event(
                    "tool_result",
                    {
                        "turn_id": self.turn_id,
                        "agent_id": owner,
                        "call_id": call_id,
                        "output": output or ("failed" if is_error else "done"),
                        "is_error": is_error,
                        "duration_ms": duration_ms,
                    },
                )
            )

    async def _on_child_update(
        self,
        owner: str,
        ctx_info: dict[str, Any] | None,
        kind: str,
        update: dict[str, Any],
        io: AcpIO,
    ) -> None:
        from dodaios.agent_runtimes.acp_subagents import acp_terminal_status

        await self._ensure_child_announced(owner, ctx_info, io)
        if kind in ("tool_call", "tool_call_update"):
            await self._on_child_tool(owner, kind, update, io)
        elif kind == "agent_message_chunk":
            text = _content_text(update.get("content"))
            if text.strip():
                await io.emit(
                    make_event(
                        "assistant_text",
                        {
                            "turn_id": self.turn_id,
                            "agent_id": owner,
                            "message_id": f"child-{owner}-{uuid.uuid4().hex[:8]}",
                            "text": text,
                        },
                    )
                )
        elif kind == "agent_thought_chunk":
            text = _content_text(update.get("content"), include_reasoning=True)
            if text.strip():
                await io.emit(
                    make_event(
                        "reasoning",
                        {
                            "turn_id": self.turn_id,
                            "agent_id": owner,
                            "message_id": f"child-think-{owner}-{uuid.uuid4().hex[:8]}",
                            "text": text,
                            "duration_ms": None,
                        },
                    )
                )
        terminal = acp_terminal_status(str((ctx_info or {}).get("status") or ""))
        if terminal:
            await io.emit(
                make_subagent_finished(
                    self.turn_id,
                    owner,
                    status=terminal,
                    summary=str((ctx_info or {}).get("summary") or ""),
                )
            )

    async def _on_tool_update(self, kind: str, update: dict[str, Any], io: AcpIO) -> None:
        if kind == "tool_call":
            await self._flush_thought(io)
            await self._flush_text(io)
            await self._tool_start(update, io)
        else:
            call_id = str(update.get("toolCallId") or "")
            if call_id and call_id not in self.emitted_tool_ids:
                await self._flush_text(io)
                await self._tool_start(update, io)
        await self._tool_finish_if_done(update, io)

    async def _on_meta_update(self, kind: str, update: dict[str, Any], io: AcpIO) -> None:
        if kind == "current_mode_update":
            await self._on_mode(update, io)
        elif kind == "usage_update":
            ev = self._take_usage(update)
            if ev is not None:
                await io.emit(ev)
        elif kind == "config_option_update":
            self._capture_session_model(update)
        elif kind == "plan":
            await self._on_todo_list(update, io)
        elif kind == "available_commands_update":
            self._on_available_commands(update)
        elif kind == "session_info_update":
            self._on_session_info(update)
        elif kind == "prompt_suggestions_update":
            suggestion = prompt_suggestion_event(
                _first_text_suggestion(update.get("suggestions")), self.turn_id
            )
            if suggestion is not None:
                await io.emit(suggestion)
        # user_message_chunk: nothing the timeline shows.

    def _on_session_info(self, update: dict[str, Any]) -> None:
        from dodaios.core.native_title import clean_native_title

        title = clean_native_title(update.get("title"))
        if not title or title == self.cli_title:
            return
        self.cli_title = title
        if self.on_title is not None:
            try:
                self.on_title(title)
            except Exception:  # broad-except: caller callback must never abort an ACP turn
                log.debug("acp: on_title callback failed", exc_info=True)

    def _on_available_commands(self, update: dict[str, Any]) -> None:
        if self.on_commands is None:
            return
        raw = update.get("availableCommands")
        if not isinstance(raw, list):
            return
        commands: list[dict[str, Any]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip().lstrip("/")
            if not name:
                continue
            inp = entry.get("input")
            hint = str(inp.get("hint") or "").strip() if isinstance(inp, dict) else ""
            commands.append(
                {
                    "name": name,
                    "description": str(entry.get("description") or "").strip(),
                    "argumentHint": hint,
                }
            )
        if commands:
            try:
                self.on_commands(commands)
            except Exception:  # broad-except: caller callback must never abort an ACP turn
                log.debug("acp: on_commands callback failed", exc_info=True)

    async def _on_mode(self, update: dict[str, Any], io: AcpIO) -> None:
        now_in = str(update.get("currentModeId") or "")
        if self.auto_deny and self.mode and self._prompt_sent and now_in != self.mode:
            # Plan promises that nothing changes; an agent that leaves the
            # mode by itself is stopped before it goes on.
            await self.cancel(io)
            self._fail(
                f"The agent left the permission mode '{self.mode}' on its own, "
                "so Dodaios stopped it."
            )

    async def _on_todo_list(self, update: dict[str, Any], io: AcpIO) -> None:
        # The agent's to-do list, whole on every update: told as a list
        # call when it changed, so the thread shows it as a checklist.
        steps = plan_steps(update.get("entries"))
        if not steps or steps == self._plan:
            return
        self._plan = steps
        self._plan_calls += 1
        await self._flush_thought(io)
        await self._flush_text(io)
        for event in plan_update_events(
            self.turn_id,
            f"plan-{self.turn_id}-{self.run + '-' if self.run else ''}{self._plan_calls}",
            steps,
        ):
            await io.emit(event)

    async def _handle_swarm_control(
        self, name: str, args: dict[str, Any], io: AcpIO
    ) -> bool:
        action, lowered = parse_swarm_action(name, args)
        if action == "title":
            chosen = str(lowered.get("title") or "").strip()
            if chosen:
                self._swarm_title = chosen
            return True
        if action == "kill":
            target = str(lowered.get("name") or "").strip()
            killed = list(self._swarm_workers) if target == "all" else ([target] if target else [])
            for worker in killed:
                agent_id = self._swarm_workers.pop(worker, "")
                if agent_id:
                    await io.emit(make_subagent_finished(self.turn_id, agent_id, status="stopped"))
            return True
        return False

    async def _start_spawn_tool(
        self, call_id: str, name: str, args: dict[str, Any], title: str, io: AcpIO
    ) -> None:
        if await self._handle_swarm_control(name, args, io):
            return
        entries = extract_spawn_entries(name, args, swarm_title=self._swarm_title)
        if not entries:
            return
        self._spawn_tools.add(call_id)
        batch: list[tuple[str, dict[str, Any]]] = []
        fallback_desc = "" if title.lower() == name.lower() else title
        for pos, entry in enumerate(entries):
            roster = str(entry.get("roster_name") or "")
            agent_id = (
                call_id if pos == 0 and len(entries) == 1 else f"{call_id}:{roster or pos + 1}"
            )
            batch.append((agent_id, entry))
            self._announced_children.add(agent_id)
            if roster:
                self._swarm_workers[roster] = agent_id
            await io.emit(
                make_subagent_started(
                    self.turn_id,
                    agent_id,
                    background=entry["background"],
                    description=str(entry.get("description") or "") or fallback_desc,
                    agent_type=str(entry.get("agent_type") or ""),
                    prompt=str(entry.get("prompt") or ""),
                    model=str(entry.get("model") or ""),
                    group=str(entry.get("group") or ""),
                    isolation=str(entry.get("isolation") or ""),
                )
            )
        self._spawn_batches[call_id] = batch

    async def _tool_start(self, update: dict[str, Any], io: AcpIO) -> None:
        call_id = str(update.get("toolCallId") or uuid.uuid4().hex)
        if call_id in self.emitted_tool_ids:
            return
        name = normalize_tool_name(_tool_name(update))
        raw_input = update.get("rawInput")
        raw_args = update.get("args")
        args = (
            raw_input
            if isinstance(raw_input, dict)
            else (raw_args if isinstance(raw_args, dict) else {})
        )
        if not args and (path := _location_path(update)):
            # Hermes sends no input for its own file tools, only where they act.
            args = {"path": path}
        self.emitted_tool_ids.add(call_id)
        self._text_since_tool = False
        self._tool_names[call_id] = name
        self._tool_started[call_id] = time.perf_counter()
        await io.emit(
            make_event(
                "tool_call",
                {
                    "turn_id": self.turn_id,
                    "call_id": call_id,
                    "name": name,
                    "input": args,
                    "summary": str(update.get("title") or name)[:200],
                },
            )
        )
        if is_spawn_tool(name):
            await self._start_spawn_tool(
                call_id, name, args, str(update.get("title") or "").strip(), io
            )

    @staticmethod
    def _tool_output_text(update: dict[str, Any]) -> str:
        """Prefer complete structured diffs, then the text or raw tool response."""
        diffs = _acp_diff_blocks(update.get("content"))
        if diffs:
            encoded = json.dumps({"diffs": diffs}, ensure_ascii=False)
            while len(encoded) > 20_000 and len(diffs) > 1:
                diffs = diffs[:-1]
                encoded = json.dumps({"diffs": diffs}, ensure_ascii=False)
            output = encoded if len(encoded) <= 20_000 else _content_text(update.get("content"))
        else:
            output = _content_text(update.get("content"))
        raw = update.get("rawOutput")
        if not output and raw is not None:
            output = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        return output

    async def _terminal_preview(
        self, name: str, call_id: str, update: dict[str, Any], io: AcpIO
    ) -> None:
        if name.lower() in {"terminal", "exec", "execute", "bash", "shell", "run_command"}:
            raw = update.get("rawOutput")
            text = _content_text(update.get("content")) or (raw if isinstance(raw, str) else "")
            meta = {"status": update.get("status"), **(raw if isinstance(raw, dict) else {})}
            for event in self._terminals.preview(self.turn_id, call_id, text, metadata=meta):
                await io.emit(event)

    async def _finish_spawn_tool(
        self, call_id: str, output: str, is_error: bool, duration_ms: int | None, io: AcpIO
    ) -> None:
        batch = self._spawn_batches.get(call_id) or [(call_id, {})]
        is_receipt, child_ids = parse_launch_receipts(output)
        is_swarm = any(entry.get("agent_type") == "swarm" for _, entry in batch)
        if is_receipt or (is_swarm and not is_error):
            for pos, (agent_id, entry) in enumerate(batch):
                cid = child_ids[pos] if pos < len(child_ids) else ""
                if cid:
                    self._child_threads[cid] = agent_id
                if is_receipt or cid:
                    await io.emit(
                        make_subagent_started(
                            self.turn_id,
                            agent_id,
                            background=True,
                            thread_id=cid,
                            description=str(entry.get("description") or ""),
                            agent_type=str(entry.get("agent_type") or ""),
                            prompt=str(entry.get("prompt") or ""),
                            model=str(entry.get("model") or ""),
                            group=str(entry.get("group") or ""),
                        )
                    )
            return
        for agent_id, _ in batch:
            await io.emit(
                make_subagent_finished(
                    self.turn_id,
                    agent_id,
                    is_error=is_error,
                    summary=output,
                    duration_ms=duration_ms,
                )
            )

    async def _tool_finish_if_done(self, update: dict[str, Any], io: AcpIO) -> None:
        call_id = str(update.get("toolCallId") or "")
        status = str(update.get("status") or "")
        from dodaios.agent_chat.image_activity import acp_images, preview_event

        if call_id in self._finished_tools:
            return
        name = self._tool_names.get(call_id, "")
        images = acp_images(update, name)
        if status not in {"completed", "failed", "cancelled", "canceled"}:
            await self._terminal_preview(name, call_id, update, io)
            if images and (frame := preview_event(self.turn_id, call_id, images[-1])):
                await io.emit(frame)
            return
        self._terminals.clear(call_id)
        self._finished_tools.add(call_id)
        output = self._tool_output_text(update)
        is_error = status != "completed"
        truncated = len(output) > 20_000
        output = output[:20_000]
        if images and not is_error:
            # Keep structured images intact until the shared archiver consumes them.
            output = json.dumps({"text": output, "content": images}, ensure_ascii=False)
        started = self._tool_started.get(call_id)
        duration_ms = int((time.perf_counter() - started) * 1000) if started else None
        await io.emit(
            make_event(
                "tool_result",
                {
                    "turn_id": self.turn_id,
                    "call_id": call_id,
                    "output": output or ("failed" if is_error else "done"),
                    "is_error": is_error,
                    **terminal_fields(update.get("rawOutput")),
                    **terminal_fields({"status": status}),
                    **({"truncated": True} if truncated else {}),
                    "duration_ms": duration_ms,
                },
            )
        )
        if not is_error:
            for event in self._terminals.process_result(
                self.turn_id,
                call_id,
                name.lower(),
                update.get("rawOutput") or output,
                str(update.get("title") or name),
            ):
                await io.emit(event)
        if call_id in self._spawn_tools:
            await self._finish_spawn_tool(call_id, output, is_error, duration_ms, io)

    async def _flush_text(self, io: AcpIO) -> None:
        text = "".join(self._text_parts)
        message_id = self._text_id
        self._text_parts.clear()
        self._text_id = ""
        if not text.strip():
            return
        text = self._repaired(text)
        self.emitted_text = True
        self._text_since_tool = True
        self.result_text = text
        await io.emit(
            make_event(
                "assistant_text",
                {"turn_id": self.turn_id, "message_id": message_id, "text": text},
            )
        )

    def _replies(self) -> list[tuple[str, int]]:
        if self.reply_texts is None:
            return []
        try:
            return list(self.reply_texts())
        except Exception:  # noqa: BLE001 — a repair never decides more than the shown text
            log.debug("acp: model replies unreadable", exc_info=True)
            return []

    def _repaired(self, streamed: str) -> str:
        """``streamed`` with a start the runtime's stream cut off put back.

        OpenClaw's bridge sends each message of a turn as the part beyond the
        length of the text it sent before, so a later message (after a tool
        call, or its own "isolated finalization" pass) arrives without its
        first characters. The model gateway saw the whole answer: a streamed
        text that is the end of a longer answer of this turn is that answer.
        """
        shown = streamed.strip()
        for text, _calls in reversed(self._replies()):
            whole = text.strip()
            if whole == shown:
                return streamed
            if len(whole) > len(shown) and whole.endswith(shown):
                return whole
        return streamed

    async def _show_lost_final(self, io: AcpIO) -> None:
        """The turn's final answer when the runtime's stream dropped it whole.

        A final message no longer than the text streamed before it arrives as
        nothing at all (the same offset fault as :meth:`_repaired`). When the
        turn's last answer came after the last tool call and nothing was shown
        since, it is shown here.
        """
        if self._text_since_tool or not self.emitted_tool_ids:
            return
        final = ""
        for text, calls in reversed(self._replies()):
            if calls:
                return  # the last model call asked for a tool: no answer followed
            if text.strip():
                final = text.strip()
                break
        if not final or _SILENT_REPLY.match(final):
            return
        message_id = f"acp-{self.turn_id}-{uuid.uuid4().hex[:8]}"
        self.emitted_text = True
        self._text_since_tool = True
        self.result_text = final
        await io.emit(
            make_event(
                "assistant_text",
                {"turn_id": self.turn_id, "message_id": message_id, "text": final},
            )
        )

    async def _emit_thought_delta(self, text: str, io: AcpIO) -> None:
        if self._thought_started is None:
            self._thought_started = time.perf_counter()
            await io.emit(
                make_event(
                    "reasoning_started",
                    {"turn_id": self.turn_id, "message_id": f"think-{self.turn_id}"},
                )
            )
        self._thought_parts.append(text)
        await io.emit(make_event("reasoning_delta", {"turn_id": self.turn_id, "text": text}))
        await self._emit_stream_usage(len(text), io)

    async def _flush_thought(self, io: AcpIO) -> None:
        if self._thought_started is None:
            return
        text = "".join(self._thought_parts)
        duration = int((time.perf_counter() - self._thought_started) * 1000)
        self._thought_parts.clear()
        self._thought_started = None
        await io.emit(
            make_event(
                "reasoning",
                {
                    "turn_id": self.turn_id,
                    "message_id": f"think-{self.turn_id}",
                    "text": text,
                    "duration_ms": duration,
                },
            )
        )

    def _tracker(self) -> LiveUsageTracker:
        reported_model = self.context_model or self.model
        if self.usage_tracker is None:
            self.usage_tracker = LiveUsageTracker(
                turn_id=self.turn_id,
                runner=self.runner,
                context_window=self.context_window,
                context_model=reported_model,
            )
        else:
            self.usage_tracker.turn_id = self.turn_id
            if self.runner and not self.usage_tracker.runner:
                self.usage_tracker.runner = self.runner
            if reported_model and not self.usage_tracker.context_model:
                self.usage_tracker.context_model = reported_model
            if self.context_window and not self.usage_tracker.context_window:
                self.usage_tracker.context_window = self.context_window
        return self.usage_tracker

    def _capture_session_model(self, payload: dict[str, Any]) -> None:
        options = payload.get("configOptions")
        if not isinstance(options, list):
            return
        for item in options:
            if isinstance(item, dict) and item.get("category") == "model":
                val = str(item.get("currentValue") or "").strip()
                if val:
                    self._tracker().context_model = val
                    if not self.context_model:
                        self.context_model = val
                return

    async def _emit_stream_usage(self, chars: int, io: AcpIO) -> None:
        ev = self._tracker().note_stream_chars(chars)
        if ev is not None:
            await io.emit(ev)
        await self._sync_gateway_usage(io)

    async def _sync_gateway_usage(self, io: AcpIO) -> None:
        if self.usage_snapshot is None:
            return
        try:
            gw_usage, ctx_used, ctx_win, gw_model = self.usage_snapshot()
        except Exception:  # broad-except: telemetry snapshot never fails a turn
            log.debug("acp: gateway usage snapshot unreadable", exc_info=True)
            return
        if not gw_usage and ctx_used <= 0:
            return
        tracker = self._tracker()
        if has_meaningful_usage(gw_usage):
            for k, v in gw_usage.items():
                if v > self.usage.get(k, 0):
                    self.usage[k] = v
        ev = tracker.note_cumulative_usage(
            gw_usage,
            model=gw_model or self.context_model or self.model,
            context_used=ctx_used or None,
            context_window=ctx_win or self.context_window,
        )
        if ev is not None:
            await io.emit(ev)

    def _record_acp_cost(self, raw: dict[str, Any], source: dict[str, Any]) -> None:
        cost = raw.get("cost") if isinstance(raw.get("cost"), dict) else source.get("cost")
        if not isinstance(cost, dict):
            return
        amount = cost.get("amount")
        if isinstance(amount, int | float) and str(cost.get("currency") or "USD") == "USD":
            self.cost_usd = float(amount)

    def _acp_context_numbers(
        self,
        raw: dict[str, Any],
        source: dict[str, Any],
        *,
        from_prompt_result: bool,
    ) -> tuple[int, int | None]:
        """Extract single-step context numbers from ACP ``usage_update``.

        ``session/prompt`` response ``usage`` is turn-cumulative across every
        tool-calling step in the turn, so it must NEVER be treated as current
        context-window occupancy. Only explicit ``used`` / ``size`` fields from
        ACP ``usage_update`` (when plausible against ``size``) describe the
        context window.
        """
        if from_prompt_result:
            return 0, None
        used_raw = raw.get("used") if "used" in raw else source.get("used")
        size_raw = raw.get("size") if "size" in raw else source.get("size")
        ctx_win = (
            int(size_raw)
            if isinstance(size_raw, int | float) and not isinstance(size_raw, bool) and size_raw > 0
            else self.context_window
        )
        ctx_used = (
            int(used_raw)
            if isinstance(used_raw, int | float) and not isinstance(used_raw, bool) and used_raw > 0
            else 0
        )
        if not is_plausible_context(ctx_used, ctx_win):
            ctx_used = 0
        return ctx_used, ctx_win

    def _take_usage(
        self, raw: Any, *, from_prompt_result: bool = False
    ) -> dict[str, Any] | None:
        """Read ACP usage (``usage_update`` or the prompt response's ``usage``)."""
        if not isinstance(raw, dict):
            return None
        nested = raw.get("usage")
        source = nested if isinstance(nested, dict) else raw
        norm = normalize_usage(source, input_includes_cache=False)
        for theirs, ours in (
            ("inputTokens", "input_tokens"),
            ("outputTokens", "output_tokens"),
            # ACP reports cachedReadTokens separately from uncached inputTokens.
            ("cachedReadTokens", "cache_read_input_tokens"),
            ("cachedWriteTokens", "cache_write_input_tokens"),
            ("thoughtTokens", "reasoning_output_tokens"),
        ):
            value = source.get(theirs)
            if isinstance(value, int | float) and not isinstance(value, bool):
                self.usage[ours] = int(value)
        aliases = {
            "cache_creation_input_tokens": "cache_write_input_tokens",
            "thinking_tokens": "reasoning_output_tokens",
        }
        for key, val in norm.items():
            alias = aliases.get(key)
            if key not in self.usage and (alias is None or alias not in self.usage) and val > 0:
                self.usage[key] = val
        self._record_acp_cost(raw, source)
        ctx_used, ctx_win = self._acp_context_numbers(
            raw, source, from_prompt_result=from_prompt_result
        )
        tracker = self._tracker()
        active_model = self.context_model or self.model
        if norm:
            return tracker.note_cumulative_usage(
                norm,
                model=active_model,
                context_used=ctx_used or None,
                context_window=ctx_win,
            )
        if ctx_used > 0:
            return tracker.note_context(ctx_used, ctx_win, active_model)
        return None

    def _fail(self, message: str) -> None:
        self.status = "error"
        self.error = message
        self.saw_result = True


def _tool_name(update: dict[str, Any]) -> str:
    """Best tool name an ACP tool call carries.

    ACP has no tool-name field; agents put it in ``_meta`` or use it as the
    ``title`` for tools they do not render specially (Hermes does both for
    MCP tools). A descriptive title falls back to the tool ``kind``.
    """
    meta = update["_meta"] if isinstance(update.get("_meta"), dict) else {}
    for key in ("toolName", "tool_name", "name"):
        value = meta.get(key)
        if isinstance(value, str) and value:
            return value
    direct = update.get("name")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    title = str(update.get("title") or "").strip()
    if title and _IDENTIFIER.match(title):
        return title
    if title:
        head = title.split("(", 1)[0].split(":", 1)[0].strip()
        if head and _IDENTIFIER.match(head):
            return head
    return str(update.get("kind") or "tool")


def _location_path(update: dict[str, Any]) -> str:
    """The first file a tool call says it acts on (ACP ``locations``), or ""."""
    locations = update.get("locations")
    if not isinstance(locations, list):
        return ""
    for location in locations:
        path = location.get("path") if isinstance(location, dict) else None
        if isinstance(path, str) and path:
            return path
    return ""


def _failure_reason(text: str, patterns: tuple[re.Pattern[str], ...]) -> str:
    """The reason in ``text`` when it is one of the runtime's failure replies ("" otherwise)."""
    stripped = text.strip()
    for pattern in patterns:
        match = pattern.match(stripped)
        if match:
            return (match.group(1) if match.groups() else stripped).strip()
    return ""


def _error_text(error: dict[str, Any]) -> str:
    message = str(error.get("message") or "error")
    data = error.get("data")
    if isinstance(data, dict):
        # Hermes' ACP SDK nests this local configuration failure under
        # details. Translate only the known numeric contract; never expose
        # arbitrary upstream details (which may contain provider bodies).
        detail = str(data.get("details") or "")
        bounds = re.search(
            r"context window of ([\d,]+) tokens, which is below the minimum "
            r"([\d,]+) required by Hermes Agent\.", detail,
        )
        if bounds:
            actual, minimum = bounds.groups()
            return (
                f"Hermes requires at least {minimum} context tokens; this model has {actual}. "
                "Increase the model context in Settings or choose a model with a larger window."
            )
        # A Gateway UNAVAILABLE reply behind the SDK's generic wrapper: the
        # known conditions as a reason, never the reply itself.
        if known := gateway_unavailable_reason(detail):
            return known
    if isinstance(data, str) and data:
        return gateway_unavailable_reason(data) or f"{message}: {data}"
    if isinstance(data, dict) and data.get("message"):
        return f"{message}: {data['message']}"
    return message


def _option_names(options: Any) -> dict[str, str]:
    """``value -> name`` of a select option; ACP may put its values in groups."""
    names: dict[str, str] = {}
    for item in options if isinstance(options, list) else []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("options"), list):
            names.update(_option_names(item["options"]))
        elif isinstance(item.get("value"), str):
            names[item["value"]] = str(item.get("name") or "")
    return names


def _request(rid: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}


def initialize_request(
    rid: int | str, client_version: str = "", client_name: str = "dodaios"
) -> dict[str, Any]:
    """The ``initialize`` request (protocol version + client capabilities)."""
    return {
        "jsonrpc": "2.0",
        "id": rid,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            # No fs / terminal capability: the agent uses its own tools in its
            # own working folder; Dodaios is not an editor.
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
                # An agent may only send its predicted next message when told so.
                "session": {"promptSuggestions": {}},
                # Opt in to structured sub-agent stream updates on ACP runtimes (e.g. Devin).
                "_meta": {"cognition.ai/subagentSupport": True},
            },
            "clientInfo": {"name": client_name, "version": client_version or "0"},
        },
    }


def session_params(
    cwd: str, mcp_servers: list[McpServer], meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    """``session/new`` / ``session/load`` parameters."""
    params: dict[str, Any] = {"cwd": cwd, "mcpServers": [s.to_acp() for s in mcp_servers]}
    if meta:
        params["_meta"] = dict(meta)
    return params


def frame_line(frame: dict[str, Any]) -> str:
    """One frame as the newline-terminated JSON line ACP expects on stdin."""
    return json.dumps(frame, ensure_ascii=False) + "\n"
