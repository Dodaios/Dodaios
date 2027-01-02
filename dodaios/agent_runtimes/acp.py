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

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol

from dodaios.agent_chat.events import (
    make_event,
    plan_steps,
    plan_update_events,
    prompt_suggestion_event,
)
from dodaios.agent_chat.model_fallback import LimitSignal, limit_from_acp_error
from dodaios.agent_chat.subagent_events import (
    is_spawn_tool,
    make_subagent_finished,
    make_subagent_started,
    parse_launch_receipt,
)
from dodaios.agent_chat.terminal_activity import TerminalActivity, terminal_fields
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    is_plausible_context,
    normalize_usage,
)
from dodaios.agent_runtimes._acp_meta import acp_turn_from_hosted_meta
from dodaios.agent_runtimes.acp_diff import (  # noqa: F401  # noqa: F401  # noqa: F401
    _ACP_DIFF_MAX_ITEMS,
    _ACP_DIFF_MAX_SOURCE_CHARS,
    _ACP_DIFF_PATCH_CAP,
    _ACP_DIFF_TEXT_CAP,
    _acp_diff_blocks,
    _compact_acp_diff,
)
from dodaios.core.mcp_names import CLI_TOOL_PREFIX, TOOLS_SERVER_NAMES, cli_tool_name
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

#: ACP protocol major version this client speaks.
PROTOCOL_VERSION: Final[int] = 1

_INITIALIZE_ID: Final[int] = 1
_SESSION_ID: Final[int] = 2
_PROMPT_ID: Final[int] = 3
#: The id the ``session/new`` / ``session/load`` answer comes back with.
SESSION_REQUEST_ID: Final[int] = _SESSION_ID
#: Requests between the session and the prompt (model, mode) count up from here.
_FIRST_SETUP_ID: Final[int] = 100
#: Ids from here on are subclass session settings sent around the prompt.
_SETTING_ID: Final[int] = 1000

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


class AcpIO(Protocol):
    """What a turn needs from its host."""

    async def write(self, frame: dict[str, Any]) -> None: ...

    async def emit(self, event: dict[str, Any]) -> None: ...

    async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        """Answer ``allow``, ``allow_always``, ``allow_once``, ``deny``,
        ``deny_once``, or ``cancel``."""
        ...


_permission_option_kinds: ContextVar[frozenset[str] | None] = ContextVar(
    "_permission_option_kinds", default=None
)


def current_permission_option_kinds() -> frozenset[str] | None:
    """Option kinds offered by the active ACP ``session/request_permission`` call."""
    return _permission_option_kinds.get()


def _wanted_permission_kinds(decision: str) -> tuple[str, ...]:
    """Map a host approval decision to ordered ACP option kinds.

    Desktop ``allow`` / ``deny`` preserve their fallback to permanent options
    when a runtime omits once-only options. Mobile ``allow_once`` /
    ``deny_once`` never fall back to permanent grants.
    """
    return {
        "allow_always": ("allow_always", "allow_once"),
        "allow": ("allow_once", "allow_always"),
        "allow_once": ("allow_once",),
        "deny": ("reject_once", "reject_always"),
        "deny_once": ("reject_once",),
    }.get(decision, ())


async def _ask_with_option_kinds(
    io: AcpIO,
    call_id: str,
    name: str,
    args: dict[str, Any],
    summary: str,
    option_kinds: frozenset[str],
) -> str:
    token = _permission_option_kinds.set(option_kinds)
    try:
        return await io.ask(call_id, name, args, summary)
    finally:
        _permission_option_kinds.reset(token)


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


def _content_text(content: Any, *, include_reasoning: bool = False) -> str:
    """Text of an ACP content block, a list of them, or a tool-call content list."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_content_text(item, include_reasoning=include_reasoning) for item in content)
    if isinstance(content, dict):
        ctype = content.get("type")
        if ctype in ("thinking", "reasoning"):
            if not include_reasoning:
                return ""
            return str(content.get("text") or content.get("thinking") or "")
        if ctype == "text":
            return str(content.get("text") or "")
        if ctype == "content":
            return _content_text(content.get("content"), include_reasoning=include_reasoning)
        if ctype == "diff":
            return f"edited {content.get('path') or 'a file'}"
        if "text" in content:
            return str(content.get("text") or "")
    return ""


def _is_reasoning_content(content: Any) -> bool:
    """True when an ACP content block represents model reasoning/thinking."""
    if isinstance(content, dict):
        return content.get("type") in ("thinking", "reasoning")
    if isinstance(content, list) and content:
        return all(_is_reasoning_content(item) for item in content)
    return False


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
    effort: str = ""
    runner: str = ""
    usage_snapshot: Callable[[], tuple[dict[str, int], int, int | None, str]] | None = None
    usage_tracker: LiveUsageTracker | None = None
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

    # --- fields the CLI runner reads after the turn ---
    vendor_session: str | None = None
    #: Latest native session title announced by ``session_info_update``.
    cli_title: str = ""
    status: str = "done"
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None
    context_used: int = 0
    context_window: int | None = None
    context_model: str = ""
    #: What ACP error responses said about a usage / rate limit (``model_fallback``).
    limit: LimitSignal = field(default_factory=LimitSignal)
    emitted_text: bool = False
    result_text: str = ""
    saw_result: bool = False
    stop_reason: str = ""
    emitted_tool_ids: set[str] = field(default_factory=set)
    #: The runtime answered ``session/prompt`` with a result: its process and
    #: the Gateway behind it work, whatever the turn's own outcome.
    prompt_answered: bool = False

    # --- what the agent announced in ``initialize`` ---
    agent_name: str = ""
    agent_version: str = ""
    can_load: bool = False
    can_http_mcp: bool = False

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
    _tool_inputs: dict[str, dict[str, Any]] = field(default_factory=dict, init=False)
    _tool_titles: dict[str, str] = field(default_factory=dict, init=False)
    _tool_started: dict[str, float] = field(default_factory=dict, init=False)
    _finished_tools: set[str] = field(default_factory=set, init=False)
    _spawn_tools: set[str] = field(default_factory=set, init=False)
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
    _pending_settings: list[tuple[str, dict[str, Any]]] = field(default_factory=list, init=False)
    _settings_sent: int = field(default=0, init=False)
    _prompted: bool = field(default=False, init=False)

    # ------------------------------------------------------------------ frames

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
        return acp_turn_from_hosted_meta(cls, McpServer, turn_id, data)

    @staticmethod
    def is_prompt_response(obj: dict[str, Any]) -> bool:
        """Only the reply to session/prompt ends the turn, even after session/cancel."""
        return (
            obj.get("id") == _PROMPT_ID
            and "method" not in obj
            and ("result" in obj or "error" in obj)
        )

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
            self._prompt_sent = True
            self._prompted = True
            return frame_line(self._prompt_request())
        request = self._session_request()
        return frame_line(request) if request is not None else ""

    @property
    def acp_session(self) -> str:
        """The ACP session the turn ran in ("" before it opened)."""
        return self._acp_session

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
        caps = (
            res.get("agentCapabilities") if isinstance(res.get("agentCapabilities"), dict) else {}
        )
        self.can_load = bool(caps.get("loadSession"))
        mcp = caps.get("mcpCapabilities")
        self.can_http_mcp = isinstance(mcp, dict) and bool(mcp.get("http"))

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
        params: dict[str, Any] = {
            "sessionId": self._acp_session,
            "prompt": [{"type": "text", "text": self.prompt_text}],
        }
        if self.prompt_meta:
            params["_meta"] = dict(self.prompt_meta)
        return _request(_PROMPT_ID, "session/prompt", params)

    def _signed_out(self, error: dict[str, Any] | None) -> bool:
        return bool(self.sign_in_hint) and (error or {}).get("code") == _AUTH_REQUIRED

    async def _next_step(self, io: AcpIO) -> None:
        """The next request to be confirmed, or the prompt once all are."""
        if self.saw_result:
            return
        if self._setup:
            await io.write(self._setup[0][0])
            return
        self._prompt_sent = True
        self._prompted = True
        await io.write(self._prompt_request())

    def _plan_setup(self, session: dict[str, Any]) -> str:
        """Queue what must be set before the prompt; returns why the turn cannot run.

        The model comes first: changing it may reset the mode.
        """
        problem = self._plan_model(session) if self.model else ""
        if problem or not self.mode:
            return problem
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
                params = obj.get("params") if isinstance(obj.get("params"), dict) else {}
                handle = self.on_replayed if self._replaying else self._on_update
                await handle(params, io)
            return
        if "id" in obj:
            rid = obj.get("id")
            setting = isinstance(rid, int) and rid >= _SETTING_ID
            await (self._on_setting_response if setting else self._on_response)(obj, io)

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
            if error is not None:
                limit_from_acp_error(self.limit, error)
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
        self._take_session_model(res)
        self._pending_settings = list(await self.session_setup(res, io))
        if self.saw_result:
            return
        if self._pending_settings:
            await self._send_next(io)
            return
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
            limit_from_acp_error(self.limit, error)
            hint = self.sign_in_hint if self._signed_out(error) else ""
            self._fail(hint or _error_text(error))
            return
        res = result if isinstance(result, dict) else {}
        self.prompt_answered = True
        self.stop_reason = str(res.get("stopReason") or "")
        await self._emit_prompt_usage(res, io)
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

    async def _emit_prompt_usage(self, res: dict[str, Any], io: AcpIO) -> None:
        usage_ev = self._take_usage(res.get("usage"), from_prompt_result=True)
        if usage_ev is not None:
            await io.emit(usage_ev)
        if self.usage_snapshot is not None:
            try:
                gw_usage, ctx_used, ctx_win, gw_model = self.usage_snapshot()
            except Exception:  # broad-except: telemetry must not abort a turn
                log.debug("acp: gateway usage snapshot failed", exc_info=True)
            else:
                self.usage.update(gw_usage)
                ev = self._tracker().note_cumulative_usage(
                    gw_usage, model=gw_model or self.model,
                    context_used=ctx_used or None, context_window=ctx_win,
                )
                if ev is not None:
                    await io.emit(ev)
        tracker = self._tracker()
        if not tracker.prefer_watcher_context:
            ctx_ev = tracker.finish_context_event()
            if ctx_ev is not None:
                await io.emit(ctx_ev)

    # ------------------------------------------------------- session settings

    async def session_setup(
        self, result: dict[str, Any], io: AcpIO
    ) -> list[tuple[str, dict[str, Any]]]:
        """Settings to apply, in order, between opening the session and the prompt."""
        return []

    async def on_replayed(self, params: dict[str, Any], io: AcpIO) -> None:
        """One update of the history ``session/load`` replays; not shown by default."""

    async def sync(self, io: AcpIO) -> None:
        """Called on every watch tick while the turn runs."""

    async def awaiting_person(self, call_id: str, io: AcpIO) -> None:
        """Called before a permission request waits on the person."""

    async def send_setting(self, io: AcpIO, method: str, params: dict[str, Any]) -> None:
        self._settings_sent += 1
        params = params | {"sessionId": self._acp_session}
        await io.write(_request(_SETTING_ID + self._settings_sent, method, params))

    async def _send_next(self, io: AcpIO) -> None:
        """The next pending setting, or the prompt once all are accepted."""
        if self.saw_result:
            return
        if self._pending_settings:
            await self.send_setting(io, *self._pending_settings.pop(0))
            return
        self._prompt_sent = True
        self._prompted = True
        await io.write(self._prompt_request())

    async def _on_setting_response(self, obj: dict[str, Any], io: AcpIO) -> None:
        """A refused setting ends the turn: it must not run under another one."""
        error = obj.get("error")
        if isinstance(error, dict):
            if self._prompted:
                await self.cancel(io)
            self._fail(f"The agent refused a session setting: {_error_text(error)}")
            return
        if not self._prompted:
            await self._send_next(io)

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
        raw_call = params.get("toolCall")
        call: dict[str, Any] = raw_call if isinstance(raw_call, dict) else {}
        meta = _meta_fields(params, call)
        call_id = str(call.get("toolCallId") or uuid.uuid4().hex)
        name, args, title = _permission_call(call, meta)
        if call_id not in self.emitted_tool_ids and not (self.auto_allow or self.auto_deny):
            # The approval card sits on a tool row; give it one. The row keeps
            # the call's own fields (locations, kind) and shows what the card
            # asks with: the enriched name, arguments and title.
            await self._flush_text(io)
            shown = dict(call)
            shown["toolCallId"] = call_id
            shown["title"] = title or name
            shown["rawInput"] = args
            shown_meta = dict(shown.get("_meta") or {})
            shown_meta.setdefault("toolName", name)
            shown["_meta"] = shown_meta
            await self._tool_start(shown, io)
        name = self._tool_names.get(call_id) or name
        if not args:
            args = self._tool_inputs.get(call_id) or {}
        if not title:
            title = self._tool_titles.get(call_id) or ""
        summary = (title or name)[:200]
        if self.auto_deny:
            decision = "deny"
        elif self.auto_allow:
            decision = "allow"
        else:
            await self._flush_text(io)
            await self.awaiting_person(call_id, io)
            decision = await _ask_with_option_kinds(
                io, call_id, name, args, summary, frozenset(by_kind)
            )
            if decision == "allow_always" and self.always_ask:
                decision = "allow"
        wanted = _wanted_permission_kinds(decision)
        if not wanted:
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

    async def _emit_thought(self, text: str, io: AcpIO) -> None:
        if not text:
            return
        await self._flush_text(io)
        if self._thought_started is None:
            self._thought_started = time.perf_counter()
            await io.emit(
                make_event(
                    "reasoning_started",
                    {"turn_id": self.turn_id, "message_id": f"think-{self.turn_id}"},
                )
            )
        self._thought_parts.append(text)
        await io.emit(
            make_event("reasoning_delta", {"turn_id": self.turn_id, "text": text})
        )

    async def _on_update(self, params: dict[str, Any], io: AcpIO) -> None:
        sent = params.get("update")
        update: dict[str, Any] = sent if isinstance(sent, dict) else {}
        kind = str(update.get("sessionUpdate") or "")
        if kind == "agent_message_chunk":
            content = update.get("content")
            if _is_reasoning_content(content):
                await self._emit_thought(_content_text(content, include_reasoning=True), io)
                return
            await self._flush_thought(io)
            text = _content_text(content)
            if self._failure_reply:
                # The rest of a failure notice that arrived in several chunks.
                self._failure_reply += text
                return
            reason = _failure_reason(text, self.failure_replies)
            if reason:
                # The runtime's own failure notice, not the model's answer.
                self._failure_reply = reason
                return
            if text:
                if not self._text_id:
                    self._text_id = f"acp-{self.turn_id}-{uuid.uuid4().hex[:8]}"
                self._text_parts.append(text)
                await io.emit(
                    make_event(
                        "text_delta",
                        {"turn_id": self.turn_id, "message_id": self._text_id, "text": text},
                    )
                )
            return
        if kind == "agent_thought_chunk":
            await self._emit_thought(
                _content_text(update.get("content"), include_reasoning=True), io
            )
            return
        if kind in ("tool_call", "tool_call_update"):
            await self._on_tool_update(kind, update, io)
            return
        await self._on_meta_update(kind, update, io)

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
        elif kind == "plan":
            await self._on_todo_list(update, io)
        elif kind == "available_commands_update":
            self._on_available_commands(update)
        elif kind in ("prompt_suggestions_update", "prompt_suggestion"):
            # The second name carries one suggestion instead of a list.
            single = update.get("suggestion") or update.get("text")
            suggestion = prompt_suggestion_event(
                _first_text_suggestion(update.get("suggestions")) or single, self.turn_id
            )
            if suggestion is not None:
                await io.emit(suggestion)
        elif kind == "session_info_update":
            self._on_session_info(update)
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

    async def _tool_start(self, update: dict[str, Any], io: AcpIO) -> None:
        call_id = str(update.get("toolCallId") or uuid.uuid4().hex)
        if call_id in self.emitted_tool_ids:
            return
        name = normalize_tool_name(_tool_name(update))
        raw = _json_arg(update.get("rawInput"))
        if not isinstance(raw, dict):
            raw = update.get("args")
        args = dict(raw) if isinstance(raw, dict) else {}
        if not args and (path := _location_path(update)):
            # Hermes sends no input for its own file tools, only where they act.
            args = {"path": path}
        self.emitted_tool_ids.add(call_id)
        self._text_since_tool = False
        self._tool_names[call_id] = name
        if args:
            self._tool_inputs[call_id] = args
        title = str(update.get("title") or "").strip()
        if title:
            self._tool_titles[call_id] = title[:200]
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
            self._spawn_tools.add(call_id)
            title = str(update.get("title") or "").strip()
            await io.emit(
                make_subagent_started(
                    self.turn_id,
                    call_id,
                    args,
                    description="" if title.lower() == name.lower() else title,
                )
            )

    async def _terminal_preview(
        self, name: str, call_id: str, update: dict[str, Any], io: AcpIO
    ) -> None:
        if name.lower() in {"terminal", "exec", "execute", "bash", "shell", "run_command"}:
            raw = update.get("rawOutput")
            text = _content_text(update.get("content")) or (raw if isinstance(raw, str) else "")
            meta = {"status": update.get("status"), **(raw if isinstance(raw, dict) else {})}
            for event in self._terminals.preview(self.turn_id, call_id, text, metadata=meta):
                await io.emit(event)

    @staticmethod
    def _format_tool_output(
        update: dict[str, Any], images: list[dict[str, Any]], is_error: bool
    ) -> tuple[str, bool]:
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
        truncated = len(output) > 20_000
        output = output[:20_000]
        if images and not is_error:
            output = json.dumps({"text": output, "content": images}, ensure_ascii=False)
        return output, truncated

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
        is_error = status != "completed"
        output, truncated = self._format_tool_output(update, images, is_error)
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
            await self._emit_spawn_tool_outcome(call_id, output, is_error, duration_ms, io)

    async def _emit_spawn_tool_outcome(
        self,
        call_id: str,
        output: str,
        is_error: bool,
        duration_ms: int | None,
        io: AcpIO,
    ) -> None:
        is_receipt, child_id = parse_launch_receipt(output)
        if is_receipt:
            await io.emit(
                make_subagent_started(
                    self.turn_id, call_id, background=True, thread_id=child_id
                )
            )
            return
        await io.emit(
            make_subagent_finished(
                self.turn_id,
                call_id,
                is_error=is_error,
                summary=output,
                duration_ms=duration_ms,
            )
        )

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

    def _take_session_model(self, res: dict[str, Any]) -> None:
        """Record the active model named in ``session/new`` or ``session/load``."""
        options = res.get("configOptions")
        if isinstance(options, list):
            for item in options:
                if isinstance(item, dict) and item.get("category") == "model":
                    current = str(item.get("currentValue") or "").strip()
                    if current:
                        self.context_model = current
                        return
        if not self.context_model and self.model:
            self.context_model = self.model

    def _tracker(self) -> LiveUsageTracker:
        if self.usage_tracker is None:
            self.usage_tracker = LiveUsageTracker(
                self.turn_id, runner=self.runner,
                context_window=self.context_window,
                context_model=self.context_model or self.model,
            )
        return self.usage_tracker

    def _take_usage(
        self, raw: Any, *, from_prompt_result: bool = False
    ) -> dict[str, Any] | None:
        """Read ACP usage (``usage_update`` or the prompt response's ``usage``)."""
        if not isinstance(raw, dict):
            return None
        source = raw.get("usage") if isinstance(raw.get("usage"), dict) else raw
        norm = normalize_usage(source)
        self._record_usage_fields(source, norm)
        model = str(raw.get("model") or self.context_model or self.model or "").strip()
        self._record_context_meta(raw, model, from_prompt_result=from_prompt_result)
        tracker = self._tracker()
        model = self.context_model or self.model
        if norm:
            return tracker.note_cumulative_usage(
                norm, model=model, context_used=self.context_used or None,
                context_window=self.context_window,
            )
        if self.context_used:
            return tracker.note_context(self.context_used, self.context_window, model)
        return None

    def _record_usage_fields(self, source: dict[str, Any], norm: dict[str, int]) -> None:
        for theirs, ours in (
            ("inputTokens", "input_tokens"),
            ("outputTokens", "output_tokens"),
            ("cachedReadTokens", "cache_read_input_tokens"),
            ("cachedWriteTokens", "cache_write_input_tokens"),
            ("thoughtTokens", "reasoning_output_tokens"),
        ):
            value = source.get(theirs)
            if isinstance(value, int | float):
                self.usage[ours] = int(value)
        aliases = {
            "cache_creation_input_tokens": "cache_write_input_tokens",
            "thinking_tokens": "reasoning_output_tokens",
        }
        for key, value in norm.items():
            if key not in self.usage and aliases.get(key) not in self.usage:
                self.usage[key] = value

    def _record_context_meta(
        self, raw: dict[str, Any], model: str, *, from_prompt_result: bool
    ) -> None:
        if model:
            self.context_model = model
        if not from_prompt_result:
            for size_key in ("size", "contextWindow", "context_window", "maxContextTokens"):
                size = raw.get(size_key)
                if isinstance(size, int | float) and size > 0:
                    self.context_window = int(size)
                    if model:
                        from dodaios.agent_chat.context_window import learn_window

                        learn_window(model, int(size))
                    break
        used = raw.get("used") if not from_prompt_result else None
        if isinstance(used, int | float) and is_plausible_context(
            int(used), self.context_window
        ):
            self.context_used = int(used)
        cost = raw.get("cost")
        if isinstance(cost, dict):
            amount = cost.get("amount")
            if isinstance(amount, int | float) and str(cost.get("currency") or "USD") == "USD":
                self.cost_usd = float(amount)

    def _fail(self, message: str) -> None:
        self.status = "error"
        self.error = message
        self.saw_result = True


#: ``_meta`` prefix Devin's ACP agent namespaces its own fields under.
_COGNITION_META: Final[str] = "cognition.ai/"


def _meta_fields(params: dict[str, Any], call: dict[str, Any]) -> dict[str, Any]:
    """The ``cognition.ai/*`` fields a permission request carries.

    Devin's ``session/request_permission`` can arrive with a bare ``toolCall``
    (an id and nothing else): the tool's name, arguments and reason then
    travel in ``_meta`` blocks on the params or the call. Both spellings —
    flat keys and nested ``_meta`` — are read, first writer wins.
    """
    found: dict[str, Any] = {}
    for source in (params, call):
        if not isinstance(source, dict):
            continue
        for block in (source, source.get("_meta")):
            if not isinstance(block, dict):
                continue
            for key, value in block.items():
                if isinstance(key, str) and key.startswith(_COGNITION_META):
                    found.setdefault(key, value)
    return found


def _json_arg(raw: Any) -> Any:
    """``raw`` parsed when it is a JSON string; unchanged otherwise."""
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if not text.startswith(("{", "[")):
        return raw
    try:
        return json.loads(text)
    except ValueError:
        return raw


def _meta_str(meta: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _permission_call(
    call: dict[str, Any], meta: dict[str, Any]
) -> tuple[str, dict[str, Any], str]:
    """``(name, args, title)`` the approval asks with.

    The ACP ``toolCall`` is the standard source; the ``cognition.ai/*`` meta
    fills what it leaves out — Devin can send the id alone and put the tool's
    name, arguments, command and reason beside it instead.
    """
    raw = _json_arg(call.get("rawInput"))
    args = dict(raw) if isinstance(raw, dict) else {}
    extra = _json_arg(meta.get("cognition.ai/toolArgs"))
    if isinstance(extra, dict):
        args = {**extra, **args}
    command = _meta_str(
        meta,
        "cognition.ai/userShellCommand",
        "cognition.ai/command",
        "cognition.ai/editableCommand",
    )
    if command and not args.get("command"):
        args["command"] = command
    reason = _meta_str(meta, "cognition.ai/permissionReason")
    if reason and not any(
        isinstance(args.get(key), str) and args[key].strip()
        for key in ("description", "reason", "justification", "explanation")
    ):
        args["reason"] = reason
    name = _meta_str(meta, "cognition.ai/toolName") or _tool_name(call)
    title = str(call.get("title") or "").strip() or _meta_str(
        meta, "cognition.ai/toolTitle", "cognition.ai/title"
    )
    return name, args, title


def _tool_name(update: dict[str, Any]) -> str:
    """Best tool name an ACP tool call carries.

    ACP has no tool-name field; agents put it in ``_meta`` or use it as the
    ``title`` for tools they do not render specially (Hermes does both for
    MCP tools). A descriptive title falls back to the tool ``kind``.
    """
    meta = update.get("_meta") if isinstance(update.get("_meta"), dict) else {}
    for key in ("toolName", "tool_name", "name", "cognition.ai/toolName"):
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
    if isinstance(data, str) and data:
        return f"{message}: {data}"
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


# ------------------------------------------------------- warm ACP process pool

#: Default maximum number of warm ACP processes held concurrently.
DEFAULT_WARM_ACP_MAX: Final[int] = 8
#: Default idle eviction TTL (seconds) for warm ACP processes.
DEFAULT_WARM_ACP_IDLE_TTL_S: Final[float] = 300.0
#: Default timeout for the ACP ``initialize`` handshake on a fresh process.
_WARM_HANDSHAKE_TIMEOUT_S: Final[float] = 30.0
#: Grace period after closing stdin before killing a retiring warm process.
_WARM_EXIT_GRACE_S: Final[float] = 2.0
#: Maximum single JSON-RPC line length on warm ACP stdout pipes.
_WARM_READLINE_LIMIT: Final[int] = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class WarmAcpKey:
    """Identity of a warm ACP process slot; any change triggers a fresh respawn."""

    runtime: str
    cwd: str
    account_id: str = ""
    signature: str = ""

    @classmethod
    def make(
        cls,
        runtime: str,
        cwd: Path | str,
        *,
        account_id: str = "",
        signature_parts: tuple[Any, ...] = (),
    ) -> WarmAcpKey:
        norm_cwd = str(Path(cwd).expanduser().resolve())
        digest = ""
        if signature_parts:
            blob = json.dumps(signature_parts, sort_keys=True, default=str, ensure_ascii=False)
            digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]
        return cls(
            runtime=(runtime or "").strip().lower(),
            cwd=norm_cwd,
            account_id=(account_id or "").strip(),
            signature=digest,
        )


@dataclass(slots=True)
class WarmAcpEntry:
    """One live warm ACP subprocess held in :class:`_WarmAcpPool`."""

    key: WarmAcpKey
    proc: Any
    initialized: dict[str, Any] = field(default_factory=dict)
    acp_session: str = ""
    created_at: float = 0.0
    last_used: float = 0.0
    in_use: bool = False
    reuses: int = 0


WarmSpawnFn = Callable[[list[str], str, dict[str, str]], Awaitable[Any]]


async def _default_warm_spawn(argv: list[str], cwd: str, env: dict[str, str]) -> Any:
    return await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        limit=_WARM_READLINE_LIMIT,
    )


async def _terminate_proc(proc: Any, *, exit_grace_s: float = _WARM_EXIT_GRACE_S) -> None:
    """Close stdin cleanly, wait briefly, then kill if still running."""
    stdin = getattr(proc, "stdin", None)
    if getattr(proc, "returncode", None) is None and stdin is not None:
        with contextlib.suppress(OSError, RuntimeError):
            if not stdin.is_closing():
                stdin.close()
        with contextlib.suppress(TimeoutError, OSError, RuntimeError):
            await asyncio.wait_for(proc.wait(), timeout=exit_grace_s)
    if getattr(proc, "returncode", None) is None:
        with contextlib.suppress(ProcessLookupError, OSError, RuntimeError):
            proc.kill()
        with contextlib.suppress(TimeoutError, ProcessLookupError, OSError, RuntimeError):
            await asyncio.wait_for(proc.wait(), timeout=exit_grace_s)


async def _handshake_proc(
    proc: Any,
    *,
    client_version: str = "",
    client_name: str = "dodaios",
    timeout_s: float = _WARM_HANDSHAKE_TIMEOUT_S,
) -> dict[str, Any]:
    """Run one ACP ``initialize`` round-trip over UTF-8 stdio."""
    stdin = getattr(proc, "stdin", None)
    stdout = getattr(proc, "stdout", None)
    if stdin is None or stdout is None:
        raise RuntimeError("Warm ACP process is missing stdio pipes.")
    rid = "dodaios-warm-acp-init"
    frame = frame_line(initialize_request(rid, client_version, client_name))
    stdin.write(frame.encode("utf-8"))
    drain = getattr(stdin, "drain", None)
    if callable(drain):
        await drain()
    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Warm ACP initialize handshake timed out.")
        raw = await asyncio.wait_for(stdout.readline(), timeout=remaining)
        if not raw:
            raise RuntimeError("Warm ACP process exited before answering initialize.")
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError as exc:
            log.debug("warm acp: ignoring non-JSON stdout line during handshake (%s)", exc)
            continue
        if not isinstance(obj, dict) or str(obj.get("id")) != rid:
            continue
        if isinstance(obj.get("error"), dict):
            msg = str(obj["error"].get("message") or "ACP initialize failed")
            raise RuntimeError(msg)
        result = obj.get("result")
        return result if isinstance(result, dict) else {}


class _WarmAcpPool:
    """Bounded warm ACP process pool with idle TTL eviction and health checks.

    Keeps initialized ACP processes (e.g. ``opencode acp`` or other ACP
    runtimes) alive between consecutive turns for the same ``(runtime, cwd,
    account_id, signature)``. Automatically evicts expired or dead processes
    and respawns whenever a process exits or its working folder/account changes.
    """

    def __init__(
        self,
        *,
        max_entries: int = DEFAULT_WARM_ACP_MAX,
        idle_ttl_s: float = DEFAULT_WARM_ACP_IDLE_TTL_S,
        handshake_timeout_s: float = _WARM_HANDSHAKE_TIMEOUT_S,
        exit_grace_s: float = _WARM_EXIT_GRACE_S,
        clock: Callable[[], float] = time.monotonic,
        spawn_fn: WarmSpawnFn | None = None,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        if idle_ttl_s <= 0:
            raise ValueError("idle_ttl_s must be > 0")
        self._max_entries = max_entries
        self._idle_ttl_s = idle_ttl_s
        self._handshake_timeout_s = handshake_timeout_s
        self._exit_grace_s = exit_grace_s
        self._clock = clock
        self._spawn_fn: WarmSpawnFn = spawn_fn or _default_warm_spawn
        self._entries: dict[WarmAcpKey, WarmAcpEntry] = {}
        self._lock = asyncio.Lock()

    def is_healthy(self, entry: WarmAcpEntry) -> bool:
        """Return True when ``entry`` is alive, has open stdin, and is within TTL."""
        if getattr(entry.proc, "returncode", None) is not None:
            return False
        stdin = getattr(entry.proc, "stdin", None)
        if stdin is None:
            return False
        is_closing = getattr(stdin, "is_closing", None)
        if callable(is_closing) and is_closing():
            return False
        if not entry.in_use and (self._clock() - entry.last_used) > self._idle_ttl_s:
            return False
        return True

    def stats(self) -> dict[str, int]:
        """Snapshot of current pool occupancy for diagnostics and tests."""
        in_use = sum(1 for e in self._entries.values() if e.in_use)
        return {
            "total": len(self._entries),
            "in_use": in_use,
            "idle": len(self._entries) - in_use,
            "max_entries": self._max_entries,
        }

    async def evict_idle(self) -> int:
        """Retire all idle entries whose process exited or exceeded ``idle_ttl_s``."""
        to_retire: list[WarmAcpEntry] = []
        async with self._lock:
            for key, entry in list(self._entries.items()):
                if entry.in_use:
                    continue
                if not self.is_healthy(entry):
                    self._entries.pop(key, None)
                    to_retire.append(entry)
        for entry in to_retire:
            await _terminate_proc(entry.proc, exit_grace_s=self._exit_grace_s)
        return len(to_retire)

    async def acquire(
        self,
        key: WarmAcpKey,
        *,
        argv: list[str],
        env: dict[str, str],
        client_version: str = "",
        client_name: str = "dodaios",
    ) -> WarmAcpEntry:
        """Return a healthy warm entry for ``key``, spawning one when needed."""
        retired: list[WarmAcpEntry] = []
        async with self._lock:
            now = self._clock()
            for existing_key, existing in list(self._entries.items()):
                if not existing.in_use and not self.is_healthy(existing):
                    self._entries.pop(existing_key, None)
                    retired.append(existing)

            cached = self._entries.get(key)
            if cached is not None and not cached.in_use:
                if self.is_healthy(cached):
                    cached.in_use = True
                    cached.last_used = now
                    cached.reuses += 1
                    reuse_entry: WarmAcpEntry | None = cached
                else:
                    self._entries.pop(key, None)
                    retired.append(cached)
                    reuse_entry = None
            else:
                reuse_entry = None

            if reuse_entry is None:
                while len(self._entries) >= self._max_entries:
                    idle = [e for e in self._entries.values() if not e.in_use]
                    if not idle:
                        break
                    oldest = min(idle, key=lambda e: e.last_used)
                    self._entries.pop(oldest.key, None)
                    retired.append(oldest)

        for entry in retired:
            await _terminate_proc(entry.proc, exit_grace_s=self._exit_grace_s)

        if reuse_entry is not None:
            return reuse_entry

        proc = await self._spawn_fn(argv, key.cwd, dict(env))
        try:
            initialized = await _handshake_proc(
                proc,
                client_version=client_version,
                client_name=client_name,
                timeout_s=self._handshake_timeout_s,
            )
        except BaseException:
            await _terminate_proc(proc, exit_grace_s=self._exit_grace_s)
            raise

        now = self._clock()
        entry = WarmAcpEntry(
            key=key,
            proc=proc,
            initialized=initialized,
            created_at=now,
            last_used=now,
            in_use=True,
            reuses=0,
        )
        async with self._lock:
            if key not in self._entries and len(self._entries) < self._max_entries:
                self._entries[key] = entry
        return entry

    async def release(
        self,
        entry: WarmAcpEntry,
        *,
        session_id: str = "",
        healthy: bool = True,
    ) -> None:
        """Return ``entry`` to the idle pool, or terminate it if unhealthy."""
        retire = False
        async with self._lock:
            entry.in_use = False
            entry.last_used = self._clock()
            if session_id:
                entry.acp_session = session_id
            if not healthy or not self.is_healthy(entry):
                if self._entries.get(entry.key) is entry:
                    self._entries.pop(entry.key, None)
                retire = True
            elif self._entries.get(entry.key) is not entry:
                if len(self._entries) < self._max_entries:
                    self._entries[entry.key] = entry
                else:
                    retire = True
        if retire:
            await _terminate_proc(entry.proc, exit_grace_s=self._exit_grace_s)

    async def invalidate(self, key: WarmAcpKey) -> bool:
        """Retire a single warm entry by key."""
        async with self._lock:
            entry = self._entries.pop(key, None)
        if entry is None:
            return False
        await _terminate_proc(entry.proc, exit_grace_s=self._exit_grace_s)
        return True

    async def shutdown(self) -> None:
        """Cleanly terminate every process in the pool."""
        async with self._lock:
            entries = list(self._entries.values())
            self._entries.clear()
        for entry in entries:
            await _terminate_proc(entry.proc, exit_grace_s=self._exit_grace_s)


WarmAcpPool = _WarmAcpPool

_WARM_ACP_POOL: _WarmAcpPool | None = None


def warm_acp_pool() -> _WarmAcpPool:
    """Return the process-wide warm ACP pool (created lazily on first call)."""
    global _WARM_ACP_POOL
    if _WARM_ACP_POOL is None:
        _WARM_ACP_POOL = _WarmAcpPool()
    return _WARM_ACP_POOL


async def shutdown_warm_acp_pool() -> None:
    """Shut down the process-wide warm ACP pool if it was created."""
    global _WARM_ACP_POOL
    pool = _WARM_ACP_POOL
    _WARM_ACP_POOL = None
    if pool is not None:
        await pool.shutdown()
