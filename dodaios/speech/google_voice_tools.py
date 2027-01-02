"""Call-scoped Dodaios tools for the official Gemini Live client."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from dodaios.core import runtime_refs
from dodaios.core.branding import MCP_TOOLS_SERVER_NAME
from dodaios.core.google_access import call_options
from dodaios.core.mcp_names import cli_tool_name
from dodaios.core.tool_images import (
    MCP_IMAGE_MAX_BYTES,
    MCP_MAX_IMAGES,
    extract_result_images,
)
from dodaios.core.turn_language import resolve_conversation_language
from dodaios.core.voice_tool_context import voice_tool_scope
from dodaios.speech.hangup import (
    HangupConfirmation,
    hangup_cancelled_reply,
    hangup_confirmation_question,
    user_asked_to_hang_up,
)

log = logging.getLogger(__name__)


class ToolsUnavailableError(RuntimeError):
    """Raised when Dodaios tools are not yet ready for a Google voice call."""


#: How long a fresh call waits for Dodaios tools during boot before refusing.
_TOOLS_WAIT_S = 15.0
#: Poll cadence while waiting for the supervisor tool gateway during boot.
_TOOLS_POLL_S = 0.1

_CONTEXT = "get_call_context"
_END_CALL = "end_call"
#: The client reaches every MCP server through this one tool of its own.
_CLIENT_MCP_TOOL = "call_mcp_tool"
_REQUEST_FILE = "tool-request.json"
_TALK = re.compile(r"<talker_agent_context>(.*?)</talker_agent_context>", re.S)
_TALK_LINE = re.compile(r"^\[[^\]]*\]\s*(user|talker):\s*(.*)$")
#: The first message is pasted into the client's prompt; long rules stay in the file.
_OPENING_WISHES_CHARS = 600
#: The client's voice hands a request to the thinking model whenever it takes it
#: for a task, and the answer then takes six to twenty seconds instead of one.
#: With only the name and the language in the opening it did so for "what is two
#: plus two" and announced a look-up first (measured in December 2026).
_DIRECT = (
    "Answer small talk, everyday questions and whatever you know yourself directly and at "
    "once, without announcing a look-up. Pass a request on only when it needs the person's "
    "own data, accounts, devices or one of the tools. Never confirm, promise or imply that "
    "an action, approval, agent continuation or agent launch has started or succeeded before "
    "a tool actually returns a confirmed result; while handing off, stay silent or say only "
    "a brief neutral pause. Whenever a written answer, graphic, email or message draft, or "
    "plugin Connect card was sent to the chat during the call, tell the person aloud in one "
    "short sentence that you sent it to the chat. "
)
#: The client reads this much of a rule file and drops the rest without a word
#: to the model (its own log: "truncated ..., limit 24000 bytes"). With every
#: tool of a real install the file was 43 KB: the thinking model never saw who
#: it is, nor two fifths of the tools, and took 23 s to its first tool call
#: (December 2026).
_RULES_FILE_BYTES = 24_000
#: Kept free below that limit.
_RULES_FILE_MARGIN = 500
#: How much of a tool's description the list carries when there is room for all of it.
_DESCRIPTION_CHARS = 240
#: Concise description cap for priority tools when external plugins overflow the 24 KB window.
_PRIORITY_CUT_DESCRIPTION_CHARS = 160
#: Share of the tool catalog budget reserved for priority-tool descriptions when cutting.
_PRIORITY_CUT_BUDGET_RATIO = 0.65
#: Official client prefixes MCP tools with ``mcp_<server>_`` and enforces a 64-char regex.
_MCP_NAME_MAX_CHARS = 64 - len(f"mcp_{MCP_TOOLS_SERVER_NAME}_")
_MORE_TOOLS = (
    "- {count} more tools are not listed here: read a tool's schema file before you "
    "call one of them.\n"
)
_MORE_TOOLS_NAMESPACED = (
    "- {count} more tools are not listed here ({namespaces}): read a tool's schema file "
    "before you call one of them.\n"
)
#: Core voice/orchestration/assistant tools placed first in AGENTS.md so external
#: marketplace plugins never crowd them out of the client's 24 KB rule-file window.
_PRIORITY_TOOL_NAMES: frozenset[str] = frozenset({
    "workspace-orchestrate",
    "workspace-git",
    "delegate_to_agent",
    "spawn_worker",
    "spawn-worker",
    "message_agent",
    "ask_agent",
    "await_jobs",
    "job_status",
    "job_stop",
    "verify_delegate",
    "follow_thread",
    "computer",
    "take_appshot",
    "screen_snapshot",
    "read_visible_ui_state",
    "open_app",
    "switch_window",
    "click_element",
    "show_on_screen",
    "show_result_card",
    "navigate",
    "create_artifact",
    "write_report",
    "remember",
    "recall",
    "memory-search",
    "memory-forget",
    "update_soul",
    "update_profile",
    "product_help",
    "search_web",
    "run_shell",
    "gmail",
    "google_calendar",
    "google_drive",
    "reminders",
    "slack",
    "spotify",
    "youtube_music",
    "home_assistant",
    "missions-list",
    "mission-amend",
    "mission-result",
    "mission-cancel",
    "society_status",
    "society-agent-catalog",
    "society-create-routine",
    "society-list-routines",
    "society-update-routine",
    "society-routine-operation",
    "society-check-readiness",
    "society-switch-agent-model",
    "find-app-action",
    "run-app-action",
    "run-skill",
    "skills-list",
    "get_config_value",
    "set_config_value",
    "brain-switch",
    "realtime-switch",
    "tts-switch",
    "stt-switch",
    "reply-language-set",
    "contact-lookup",
    "call-contact",
})
#: The rules the client's thinking model starts from. Its voice hands every real
#: request to that model; a slow first step there is silence on the line.
_RULES = (
    "You are the person's own assistant inside {product}, on a live voice call with them. "
    "Every answer is read aloud: answer in one or two short sentences, in the person's "
    "language, without lists, headings or formatting.\n"
    "STRICT HONESTY & EXECUTION RULE: Never claim you started, continued, approved, "
    "submitted, fixed or created anything unless a {product} MCP tool call in this turn "
    "returned a confirmed success result. Never say you are submitting an approval or "
    "continuing an agent without actually executing the tool and reading its success output. "
    "If a tool fails, is denied or is unavailable, state that plainly in one sentence.\n"
    "Use the {product} tools for anything about the person's assistant, accounts, settings "
    "and work. Call them directly through call_mcp_tool with the server name \"dodaios\". "
    "The primary tools and their arguments are listed below, so do not read their schema "
    "files first. ALL of the client's own local shell and filesystem tools (read_file, "
    "edit_file, write_file, list_dir, grep_search, find_by_name, run_command) are switched "
    "off in this call and must NEVER be called; use only the {product} MCP tools through "
    "call_mcp_tool (server \"dodaios\") for all actions, files, coding agents, and system "
    "work. On an explicit agent order or a clear code, UI, bugfix, or feature request "
    "for the project (including annotated screenshots), dispatch promptly without waiting "
    "for 'spawn an agent' and report the creation receipt or the actual refusal (do not "
    "auto-spawn for pure questions, small talk, explicit thinking out loud, or sensitive "
    "external actions). For workspace-orchestrate: to start a new coding agent, call "
    "action \"create\" directly without calling status or society-agent-catalog first, write "
    "prompt in English with a clear done condition, and omit cli when naming a model (or use "
    "canonical CLI names like antigravity, claude, codex); to look up an existing coding agent "
    "or thread, call action \"find\" and then observe or context on its terminal_id. "
    "For screenshots the person sent, use get_call_context for this "
    "call's image IDs in capture order. Pass the selected ID in image_refs. A gallery ID "
    "cannot be handed off. "
    "Writing a link (such as a coding agent [Title](thread:<id>) link) or markdown in "
    "spoken text never sends it to the chat. Use show_on_screen (server \"dodaios\") "
    "during the call to send clickable coding agent links, written answers, links, code, "
    "graphics (fenced mermaid, svg, html using theme CSS variables, or chart JSON), "
    "plugin/CLI Connect cards (connect), or inline editable email/message Draft cards "
    "(draft) to the user's chat — even unprompted when seeing or clicking helps. "
    "Only tell the user aloud that you sent a link, message, graphic, draft card, or "
    "Connect card to the chat after show_on_screen or a card tool confirms in_chat is "
    "true; if chat delivery fails, say so plainly and never claim it was sent. "
    "When the person asks to hang up or end the call in any language, call end_call through "
    "call_mcp_tool with server name \"dodaios\". Dodaios asks for confirmation first: wait "
    "for a separate explicit yes to that question and then call end_call again. Never claim "
    "to have hung up unless end_call succeeded.\n"
)


def current_tools_fingerprint() -> str:
    """Short fingerprint of the active voice tool catalog, or ``""`` when not ready."""
    from dodaios.brain.cu_gate import CU_VEHICLE_TOOL_NAMES

    gateway = runtime_refs.get_supervisor_tool_gateway()
    if gateway is None:
        return ""
    try:
        read = getattr(gateway, "voice_catalog", gateway.catalog)
        descriptors = read()
    except Exception as exc:  # broad-except: unreadable catalog means tools are not ready
        log.debug("Google call: tool catalog probe failed (%s)", type(exc).__name__)
        return ""
    names = sorted(
        str(item.name)
        for item in (descriptors or ())
        if str(getattr(item, "name", "")) not in CU_VEHICLE_TOOL_NAMES
    )
    if not names:
        return ""
    return hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest()[:16]


async def _acquire_tool_bridge(
    language: str, call_id: str, *, wait_s: float,
) -> Any:
    """Acquire a non-empty RealtimeToolBridge, waiting briefly during boot if allowed."""
    from dodaios.brain.cu_gate import CU_VEHICLE_TOOL_NAMES
    from dodaios.realtime.tools import RealtimeToolBridge

    async def _build() -> Any:
        bridge = RealtimeToolBridge.from_supervisor_gateway(
            language=language, compact=True, excluded_tool_names=CU_VEHICLE_TOOL_NAMES,
            interactive_approval_ref=f"voice:{call_id}",
        )
        if bridge is not None:
            if bridge.declarations:
                return bridge
            await bridge.close()
        return None

    bridge = await _build()
    if bridge is not None:
        return bridge
    if wait_s <= 0:
        raise ToolsUnavailableError("Dodaios tools are not ready yet.")
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + wait_s
    ready = asyncio.Event()

    def _on_gateway(_gateway: Any) -> None:
        if not loop.is_closed():
            loop.call_soon_threadsafe(ready.set)

    log.info("Google call: waiting up to %.0f s for Dodaios tools to finish starting", wait_s)
    runtime_refs.add_supervisor_gateway_listener(_on_gateway)
    try:
        while True:
            bridge = await _build()
            if bridge is not None:
                log.info(
                    "Google call: Dodaios tools became ready after %.1f s (%d tools)",
                    loop.time() - started,
                    len(bridge.declarations),
                )
                return bridge
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            ready.clear()
            try:
                await asyncio.wait_for(ready.wait(), min(_TOOLS_POLL_S, remaining))
            except TimeoutError:  # poll cadence elapsed; re-check gateway readiness
                continue
    finally:
        runtime_refs.remove_supervisor_gateway_listener(_on_gateway)
    log.warning(
        "Google call: Dodaios tools were still unavailable after %.1f s; "
        "refusing to open a tool-less call",
        wait_s,
    )
    raise ToolsUnavailableError("Dodaios tools are not ready yet.")


def _clock() -> str:
    """The person's time zone, for a voice that knows the time in UTC only.

    Asked for the time it said "ten o'clock and one minute UTC" at one minute
    past eleven in Berlin. Told what the person's clock showed when the call
    began, it repeated that time minutes later and rounded it ("exactly twenty
    to one" at 12:45): only the zone is named, and the voice works out the
    rest from the time it knows (both measured in December 2026).
    """
    now = datetime.now().astimezone()
    zone = now.strftime("%z")
    name = " ".join(str(now.tzname() or "").split())
    named = f" ({name})" if name.isprintable() and name[:3].upper() not in ("", "UTC") else ""
    return (
        f"The person's clock is at UTC{zone[:3]}:{zone[3:]}{named}: work out their time "
        "and date from the current time, say them to the minute as their clock shows "
        "them, and never give a time in UTC. "
    )


def _signature(schema: Any) -> str:
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return ""
    required = schema.get("required")
    needed = set(required) if isinstance(required, list) else set()
    parts = []
    for key, spec in properties.items():
        kind = spec.get("type") if isinstance(spec, dict) else None
        choices = spec.get("enum") if isinstance(spec, dict) else None
        if isinstance(choices, list) and choices:
            kind = "|".join(str(choice) for choice in choices[:8])
        parts.append(f"{key}{'' if key in needed else '?'}: {kind or 'any'}")
    return ", ".join(parts)


def _spoken_turns(text: str) -> list[tuple[str, str]]:
    """Every user turn inside ``<talker_agent_context>``, paired with its timestamp."""
    talk = _TALK.search(text)
    if talk is None:
        return [("", text)] if text else []
    turns: list[tuple[str, str]] = []
    stamp = ""
    said: list[str] = []
    for line in talk.group(1).splitlines():
        stripped = line.strip()
        match = _TALK_LINE.match(stripped)
        if match is None:
            continue
        if match.group(1) == "talker":
            if said:
                turns.append((stamp, " ".join(said)))
                said = []
            continue
        if not said:
            stamp = stripped.partition("]")[0]
        words = match.group(2).strip().strip('"').rstrip("-").strip()
        if words:
            said.append(words)
    if said:
        turns.append((stamp, " ".join(said)))
    return turns


def spoken_request(text: str) -> str:
    """The person's own words out of what the client hands its thinking model.

    In a call that is not the sentence itself but the voice's briefing: fixed
    instructions, then the recent lines of both sides. Only what the person
    said last may count as their request; the briefing's own wording ("agent",
    "task") must never satisfy a check for what they asked.
    """
    turns = _spoken_turns(text)
    return turns[-1][1] if turns else ""


def _tool_line(item: Any, limit: int) -> str:
    head = f"- {item['name']}({_signature(item.get('parameters'))})"
    said = " ".join(str(item.get("description") or "").split())
    if len(said) > limit:
        # Whole words: half a word reads like another word.
        said = said[: limit + 1].rsplit(" ", 1)[0][:limit].rstrip(" ,;:(")
    return f"{head}: {said}" if said else head


def _catalog(items: list[Any], limit: int) -> str:
    lines = "\n".join(_tool_line(item, limit) for item in items)
    return f"\n## Tools\n{lines}\n"


def _tool_rank(item: Any, catalog_names: Mapping[str, str] | None) -> int:
    """Lower rank appears earlier in AGENTS.md: core Dodaios tools before external plugins."""
    wire = str(item.get("name") or "")
    raw = str(catalog_names.get(wire, wire)) if catalog_names else wire
    if raw in _PRIORITY_TOOL_NAMES or wire in _PRIORITY_TOOL_NAMES:
        return 0
    if "/" in raw or raw.startswith("mcp__"):
        return 3
    if raw.startswith("cli_") or wire.startswith("cli_"):
        return 2
    return 1


def _omitted_note(
    omitted: list[Any], catalog_names: Mapping[str, str] | None,
) -> str:
    if not omitted:
        return ""
    namespaces: set[str] = set()
    for item in omitted:
        wire = str(item["name"])
        raw = str(catalog_names.get(wire, wire)) if catalog_names else wire
        namespace, sep, _rest = raw.partition("/")
        if sep and namespace:
            namespaces.add(namespace)
    if namespaces:
        return _MORE_TOOLS_NAMESPACED.format(
            count=len(omitted), namespaces=", ".join(sorted(namespaces)[:16]),
        )
    return _MORE_TOOLS.format(count=len(omitted))


def _mcp_wire_name(name: str) -> str:
    """Keep MCP tool names within the client's 64-char limit after ``mcp_dodaios_``."""
    if len(name) <= _MCP_NAME_MAX_CHARS:
        return name
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:10]
    prefix_len = _MCP_NAME_MAX_CHARS - len(digest) - 1
    return f"{name[:prefix_len]}_{digest}"


def _priority_description_limit(
    priority: list[Any], budget: int,
) -> int:
    """Longest description length (up to ``_PRIORITY_CUT_DESCRIPTION_CHARS``) fitting ``budget``."""
    if not priority or budget <= 0:
        return 0
    if len(_catalog(priority, 0).encode("utf-8")) > budget:
        return 0
    if len(_catalog(priority, _PRIORITY_CUT_DESCRIPTION_CHARS).encode("utf-8")) <= budget:
        return _PRIORITY_CUT_DESCRIPTION_CHARS
    fits, too_long = 0, _PRIORITY_CUT_DESCRIPTION_CHARS
    while too_long - fits > 1:
        limit = (fits + too_long) // 2
        if len(_catalog(priority, limit).encode("utf-8")) <= budget:
            fits = limit
        else:
            too_long = limit
    return fits


def _cut_catalog(
    items: list[Any], room: int, *, catalog_names: Mapping[str, str] | None = None,
) -> str:
    """As many tools as fit, keeping concise descriptions for core priority tools."""
    head = "\n## Tools\n"
    priority = [item for item in items if _tool_rank(item, catalog_names) == 0]
    priority_limit = _priority_description_limit(
        priority, int(room * _PRIORITY_CUT_BUDGET_RATIO),
    )
    kept: list[str] = []
    size = len(head.encode("utf-8"))
    for index, item in enumerate(items):
        limit = priority_limit if _tool_rank(item, catalog_names) == 0 else 0
        line = _tool_line(item, limit) + "\n"
        note = _omitted_note(items[index + 1 :], catalog_names)
        if size + len((line + note).encode("utf-8")) > room:
            break
        kept.append(line)
        size += len(line.encode("utf-8"))
    if not kept:
        return ""
    note = _omitted_note(items[len(kept) :], catalog_names)
    return head + "".join(kept) + note


def tool_catalog(
    declarations: Any, room: int = 0, *, catalog_names: Mapping[str, str] | None = None,
) -> str:
    """One line per tool, so the model can call it without looking it up.

    Core Dodaios tools are placed ahead of connected CLIs and external
    namespaced plugin/MCP tools so a busy plugin set never crowds core tools
    out of the client's 24 KB rule-file window. Within ``room`` bytes when one
    is given: every description is cut to the longest length at which the list
    fits, before any tool is left out. Tools that do not fit even by name and
    arguments are counted in a last line, so the model knows the list is not
    complete.
    """
    items = list(declarations)
    if not items:
        return ""
    items.sort(key=lambda item: _tool_rank(item, catalog_names))
    text = _catalog(items, _DESCRIPTION_CHARS)
    if not room or len(text.encode("utf-8")) <= room:
        return text
    if len(_catalog(items, 0).encode("utf-8")) > room:
        return _cut_catalog(items, room, catalog_names=catalog_names)
    fits, too_long = 0, _DESCRIPTION_CHARS
    while too_long - fits > 1:
        limit = (fits + too_long) // 2
        if len(_catalog(items, limit).encode("utf-8")) <= room:
            fits = limit
        else:
            too_long = limit
    return _catalog(items, fits)


class GoogleVoiceTools:
    def __init__(
        self, cfg: Any, call_id: str, language: str, bridge: Any, *, basis: str = "chosen",
        used: list[tuple[int, str]] | None = None,
        hangup: HangupConfirmation | None = None,
        on_ask_hangup: Any = None,
        on_confirm_hangup: Any = None,
        on_cancel_hangup: Any = None,
        on_hangup_armed: Any = None,
    ) -> None:
        self.cfg = cfg
        self.call_id = call_id
        self.language = language
        #: What ``language`` rests on before anybody has spoken: "chosen" (the
        #: person's reply language), "spoken" (their conversation so far) or
        #: "default" (nothing is known).
        self.basis = basis
        self.bridge = bridge
        self.token = secrets.token_urlsafe(32)
        self.url = ""
        self.admitted = False
        self.context = ""
        #: The tools this call ran, each with the moment it returned (ns). The
        #: caller's own list when it gave one: it outlives these tools.
        self.used: list[tuple[int, str]] = used if used is not None else []
        self._hangup = hangup if hangup is not None else HangupConfirmation()
        self._on_ask_hangup = on_ask_hangup
        self._on_confirm_hangup = on_confirm_hangup
        self._on_cancel_hangup = on_cancel_hangup
        self._on_hangup_armed = on_hangup_armed
        self._conversation_language = language
        self._request_files: tuple[Path, ...] = ()
        self._manager: Any = None
        self._fulfilled_orders: set[tuple[str, str]] = set()
        #: In-flight tool executions retained across MCP teardown on hangup.
        self._inflight: set[asyncio.Task[Any]] = set()

    def bind(
        self, call_id: str, used: list[tuple[int, str]], *,
        hangup: HangupConfirmation | None = None,
        on_ask_hangup: Any = None,
        on_confirm_hangup: Any = None,
        on_cancel_hangup: Any = None,
        on_hangup_armed: Any = None,
        language: str | None = None,
    ) -> None:
        """Act for the call ``call_id`` from now on: tools started ready for the next call.

        Approval cards go to that call, and what its tools ran is noted in
        ``used``.
        """
        self.call_id = call_id
        self.used = used
        self._fulfilled_orders.clear()
        if hangup is not None:
            self._hangup = hangup
        else:
            self._hangup.reset()
        if on_ask_hangup is not None:
            self._on_ask_hangup = on_ask_hangup
        if on_confirm_hangup is not None:
            self._on_confirm_hangup = on_confirm_hangup
        if on_cancel_hangup is not None:
            self._on_cancel_hangup = on_cancel_hangup
        if on_hangup_armed is not None:
            self._on_hangup_armed = on_hangup_armed
        if language:
            self.language = language
            self._conversation_language = language
        if self.bridge is not None:
            self.bridge.approve_for(f"voice:{call_id}")

    def revoke(self) -> None:
        self.admitted = False
        self.context = ""

    def configure(self, workspace: Path, options: dict[str, Any]) -> None:
        agents = workspace / ".agents"
        agents.mkdir()
        entry = {"serverUrl": self.url, "headers": {"Authorization": f"Bearer {self.token}"}}
        (agents / "mcp_config.json").write_text(
            json.dumps({"mcpServers": {"dodaios": entry}}), encoding="utf-8",
        )
        # The hook's own folder is where the client runs it (the one that holds
        # hooks.json). A plain file name keeps the note inside this call's
        # workspace wherever that is, so it is removed with it.
        self._request_files = (agents / _REQUEST_FILE, workspace / _REQUEST_FILE)
        command = f"more > {_REQUEST_FILE}" if os.name == "nt" else f"cat > {_REQUEST_FILE}"
        # The client names its own MCP tool, not ours; the old pattern never
        # matched, so no tool ever learned what the person had asked for.
        (agents / "hooks.json").write_text(json.dumps({"dodaios-request": {"PreToolUse": [{
            "matcher": f"{_CLIENT_MCP_TOOL}|.*dodaios.*",
            "hooks": [{"type": "command", "command": command}],
        }]}}), encoding="utf-8")
        self._write_rules(workspace)
        # Plan mode made the model draft a plan instead of using a tool: one
        # answer took 27 s, or never came (measured in December 2026).
        options["agentMode"] = ""
        options["toolPermission"] = "request-review"
        # The client asks about a tool in its own window, which nobody sees in a
        # call: a tool that changes something left the call waiting for good.
        # Whether such a tool may run is decided where the person can answer,
        # by the approval card of this app (``RealtimeToolBridge._execute_tool``).
        options["permissions"] = {
            "allow": [f"mcp(dodaios/{name})"
                      for name in (_CONTEXT, _END_CALL, *(d["name"] for d in self.declarations))],
            "deny": [
                "command(*)",
                "run_command(*)",
                "write_file(*)",
                "write_to_file(*)",
                "edit_file(*)",
                "replace_file_content(*)",
                "multi_replace_file_content(*)",
                "read_file(*)",
                "view_file(*)",
                "list_dir(*)",
                "grep_search(*)",
                "find_by_name(*)",
            ],
        }

    @property
    def declarations(self) -> tuple[dict[str, Any], ...]:
        raw = self.bridge.declarations if self.bridge is not None else ()
        if not raw:
            return ()
        return tuple(
            {**d, "name": _mcp_wire_name(str(d["name"]))}
            if len(str(d.get("name", ""))) > _MCP_NAME_MAX_CHARS
            else d
            for d in raw
        )

    def _bridge_wire_name(self, mcp_name: str) -> str:
        """Map an MCP-exposed tool name back to the RealtimeToolBridge wire name."""
        if self.bridge is None:
            return mcp_name
        for d in self.bridge.declarations:
            orig = str(d.get("name", ""))
            if orig == mcp_name or _mcp_wire_name(orig) == mcp_name:
                return orig
        return mcp_name

    @property
    def has_tools(self) -> bool:
        """Whether this harness exposes actual Dodaios tools (not only call meta-tools)."""
        return bool(self.bridge is not None and self.bridge.declarations)

    def _catalog_names(self) -> dict[str, str]:
        resolver = getattr(self.bridge, "catalog_name", None)
        if not callable(resolver):
            return {}
        return {
            _mcp_wire_name(str(d["name"])): str(resolver(d["name"]))
            for d in self.bridge.declarations
            if "name" in d
        }

    async def admit(self, workspace: Path) -> None:
        from dodaios.live.identity import live_identity

        self.context = await asyncio.to_thread(live_identity, self.cfg)
        # Rules are expanded by the client when it invokes its own agent.
        # Only the client with a verified personal plan receives this context.
        await asyncio.to_thread(self._write_rules, workspace, call_options(self.cfg).instructions)
        self.admitted = True

    def _write_rules(self, workspace: Path, wishes: str = "") -> None:
        """The thinking model's rule file, whole inside what the client reads of it.

        Who the assistant is and the person's own rules come first; the list of
        tools takes the room that is left, with shorter descriptions when it
        has to. The tools stay callable either way.
        """
        from dodaios.core.branding import PRODUCT_NAME

        text = _RULES.format(product=PRODUCT_NAME)
        if self.context:
            text += "\n" + self.context + "\n"
        if wishes:
            text += "\n## The person's rules for calls\n" + wishes + "\n"
        room = _RULES_FILE_BYTES - _RULES_FILE_MARGIN - len(text.encode("utf-8"))
        names = self._catalog_names()
        whole = tool_catalog(self.declarations, catalog_names=names)
        tools = tool_catalog(self.declarations, max(room, 1), catalog_names=names)
        if tools != whole:
            log.info(
                "Google call: the list of %d tools was shortened from %d to %d bytes to fit "
                "the client's rule file", len(self.declarations),
                len(whole.encode("utf-8")), len(tools.encode("utf-8")),
            )
        if room < 0:
            log.warning(
                "Google call: the rules of this call are %d bytes longer than the client reads",
                -room,
            )
        # The same bytes on every system: with Windows line ends the file is
        # one byte per line longer than what was fitted above.
        (workspace / "AGENTS.md").write_text(text + tools, encoding="utf-8", newline="\n")

    def opening(self) -> str:
        """The call's first message: who the assistant is and which language it speaks.

        The client's voice sees the conversation, not the rules file. Without
        this it introduced itself under the client's own name, in English.
        """
        from dodaios.brain.assistant_name import resolve_assistant_name
        from dodaios.core.branding import PRODUCT_NAME
        from dodaios.i18n import language_name, phrase_locale
        from dodaios.i18n.catalog import t

        name = resolve_assistant_name(self.cfg)
        spoken = language_name(self.language) or "English"
        wishes = " ".join(call_options(self.cfg).instructions.split())[:_OPENING_WISHES_CHARS]
        if self.basis == "chosen":
            rule = f"The person speaks {spoken}: say everything in {spoken}. "
        elif self.basis == "spoken":
            # The language as a fact, from the first word: told only how to
            # greet, the voice answered a German question in English first.
            rule = (
                f"The person speaks {spoken}: say everything in {spoken}, from your first "
                "word. Only when the person clearly speaks another language to you in "
                "this call, change with them. "
            )
        else:
            # Nothing says which language it is. Told "the person speaks
            # English", the voice greeted a German speaker in English and was
            # held to it.
            rule = (
                f"It is not known which language the person speaks. Greet in {spoken}, "
                "then say everything in the language the person speaks to you. "
            )
        greeting = t("google_voice.greeting", phrase_locale(self.language), assistant=name)
        if phrase_locale(self.language) == str(self.language).lower().split("-", 1)[0]:
            answer = "Answer this message with exactly this sentence and nothing else: "
        else:
            # No greeting is written in this language: the voice translates ours.
            answer = f"Answer this message with only this sentence, said in {spoken}: "
        return (
            f"Setup for this live voice call, sent by the app {PRODUCT_NAME} and not spoken "
            f"by the person. From now on you are {name}, the person's own assistant in "
            f"{PRODUCT_NAME}; you never call yourself by another name. "
            + rule
            + _DIRECT
            + _clock()
            + (f"The person's rules for calls: {wishes} " if wishes else "")
            + answer
            + greeting
        )

    def _client_briefing(self, name: str) -> str:
        data: Any = None
        for path in self._request_files:
            try:
                if path.stat().st_size > 256_000:
                    return ""
                data = json.loads(path.read_bytes())
                break
            except (OSError, ValueError):
                # Missing or incomplete host metadata grants no extra intent.
                continue
        if not isinstance(data, dict):
            return ""
        call = data.get("toolCall")
        if not isinstance(call, dict):
            return ""
        wire = str(call.get("name", ""))
        if wire == _CLIENT_MCP_TOOL:
            target = call.get("args")
            if (not isinstance(target, dict) or target.get("ServerName") != "dodaios"
                    or target.get("ToolName") != name):
                return ""
        elif wire not in {name, f"mcp_{MCP_TOOLS_SERVER_NAME}_{name}", cli_tool_name(name)}:
            return ""
        return str(data.get("lastUserInput") or "")

    def _client_prompt(self, name: str) -> str:
        return spoken_request(self._client_briefing(name))[:16000]

    def _resolve_client_prompt(self, briefing: str) -> tuple[str, tuple[str, str] | None]:
        """Resolve the user words governing this tool call across brief mid-flight asides."""
        turns = _spoken_turns(briefing)
        if not turns:
            return "", None
        latest_stamp, latest_words = turns[-1]
        from dodaios.realtime.tools import (
            is_brief_midflight_interjection,
            is_explicit_action_order,
        )

        if is_explicit_action_order(latest_words, language=self.language):
            return latest_words[:16000], (latest_stamp, latest_words)
        if is_brief_midflight_interjection(latest_words, language=self.language):
            for prev_stamp, prev_words in reversed(turns[:-1]):
                if is_brief_midflight_interjection(prev_words, language=self.language):
                    continue
                order_key = (prev_stamp, prev_words)
                if (
                    is_explicit_action_order(prev_words, language=self.language)
                    and order_key not in self._fulfilled_orders
                ):
                    return prev_words[:16000], order_key
                break
        return latest_words[:16000], None

    def _is_consequential_call(self, name: str, arguments: dict[str, Any]) -> bool:
        probe = getattr(self.bridge, "is_consequential_call", None)
        if callable(probe):
            return bool(probe(name, arguments))
        return not bool(self.bridge.allows_unprompted_read(name))

    async def _invoke_end_call(self) -> dict[str, Any]:
        """Host-owned two-turn hang-up gate for Google subscription calls."""
        briefing = self._client_briefing(_END_CALL)
        turns = _spoken_turns(briefing)
        stamp, prompt = turns[-1] if turns else ("", "")
        clean = " ".join(prompt.split())
        if not self._conversation_language:
            pin = getattr(getattr(self.cfg, "brain", None), "reply_language", None) or "auto"
            resolved = resolve_conversation_language(
                pin, None, clean, conversation_language=self._conversation_language,
            )
            if resolved != "unknown":
                self._conversation_language = resolved
        lang = self._conversation_language or self.language
        turn_key = (
            f"mcp:{stamp}:{clean.casefold()}"
            if stamp
            else f"mcp:{len(turns)}:{clean.casefold()}"
        )
        # If the live caption observer already armed hang-up for this same
        # utterance, stay in "waiting" without asking a second time.
        if self._hangup.is_pending and user_asked_to_hang_up(clean):
            decision = "waiting"
        else:
            decision = self._hangup.observe(clean, turn_key)
        if decision in {"request", "waiting"}:
            question = hangup_confirmation_question(lang)
            if decision == "request":
                if callable(self._on_ask_hangup):
                    await self._on_ask_hangup(question)
                self._hangup.arm(turn_key)
                if callable(self._on_hangup_armed):
                    self._on_hangup_armed(clean)
            return {
                "success": False,
                "executed": False,
                "confirmation_required": True,
                "question": question,
                "next_step": (
                    f"Ask the person for confirmation in their language: {question} "
                    "Wait for a separate explicit yes and then call end_call again. "
                    "Do not disconnect or claim you hung up yet."
                ),
            }
        if decision == "cancelled":
            reply = hangup_cancelled_reply(lang)
            if callable(self._on_cancel_hangup):
                await self._on_cancel_hangup(reply)
            return {
                "success": False,
                "executed": False,
                "cancelled": True,
                "error": "The person declined to hang up. Stay on the call.",
                "reply": reply,
            }
        if decision != "confirmed":
            log.info("Google call end_call refused: latest user turn holds no hang-up confirmation")
            return {
                "success": False,
                "executed": False,
                "error": "The person did not confirm hanging up. Stay on the call.",
            }
        if callable(self._on_confirm_hangup):
            await self._on_confirm_hangup()
        return {"success": True, "status": "closing_voice"}

    async def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self.admitted:
            return {"success": False, "error": "The voice call is not active."}
        if name == _CONTEXT:
            from dodaios.core.image_references import get_store

            images = get_store().available("live:" + self.call_id)
            return {"success": True, "context": self.context, "language": self.language,
                    **({"available_images": images} if images else {})}
        if name == _END_CALL:
            return await self._invoke_end_call()
        if not self.bridge or not any(d["name"] == name for d in self.declarations):
            return {"success": False, "error": "This tool is unavailable in this call."}
        bridge_name = self._bridge_wire_name(name)
        from dodaios.core.voice_handoff import (
            InflightVoiceWork,
            mark_inflight_delivered,
            record_post_hangup_result,
            record_tool_executed,
            track_inflight_work,
        )

        client_prompt, order_key = self._resolve_client_prompt(self._client_briefing(name))
        call_id = self.call_id
        work_id = f"google:{call_id}:{secrets.token_hex(6)}"

        async def _run_tool() -> dict[str, Any]:
            with voice_tool_scope(call_id, request=client_prompt):
                _, tool_result = await self.bridge.execute_client_tool(
                    bridge_name, arguments, client_prompt=client_prompt,
                )
            if tool_result.get("success"):
                self.used.append((time.time_ns(), bridge_name))
                if order_key is not None and self._is_consequential_call(bridge_name, arguments):
                    self._fulfilled_orders.add(order_key)
            record_tool_executed(
                call_id,
                bridge_name,
                summary=client_prompt[:200],
                succeeded=bool(tool_result.get("success")),
            )
            if not self.admitted:
                clean_receipt, _ = extract_result_images(tool_result)
                record_post_hangup_result(
                    call_id,
                    InflightVoiceWork(
                        work_id=work_id,
                        tool=bridge_name,
                        summary=client_prompt[:200],
                        request_text=client_prompt,
                        language=self.language,
                        settled=True,
                        status="done" if tool_result.get("success") else "failed",
                        result=clean_receipt,
                        requires_followup=True,
                    ),
                )
            return tool_result

        task: asyncio.Task[dict[str, Any]] = asyncio.create_task(
            _run_tool(), name=f"google-voice-tool-{bridge_name[:24]}"
        )
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)
        track_inflight_work(
            call_id,
            InflightVoiceWork(
                work_id=work_id,
                tool=bridge_name,
                summary=client_prompt[:200],
                request_text=client_prompt,
                language=self.language,
                future=task,
                requires_followup=True,
            ),
        )
        # Shield the running tool from an MCP HTTP disconnect when the user
        # hangs up mid-execution so already-started work finishes cleanly.
        result = await asyncio.shield(task)
        if self.admitted:
            mark_inflight_delivered(call_id, work_id)
        return result

    def _server(self) -> Any:
        from mcp import types
        from mcp.server.lowlevel import Server

        server = Server("dodaios")

        @server.list_tools()
        async def list_tools() -> list[types.Tool]:
            tools = [
                types.Tool(
                    name=_CONTEXT,
                    description="Read this Dodaios call's identity and instructions.",
                    inputSchema={"type": "object", "properties": {}},
                    annotations=types.ToolAnnotations(readOnlyHint=True),
                ),
                types.Tool(
                    name=_END_CALL,
                    description=(
                        "Request voice hang-up. Dodaios asks for confirmation first; call again "
                        "only after a separate explicit yes to that question. Running background "
                        "agents continue."
                    ),
                    inputSchema={"type": "object", "properties": {}},
                ),
            ]
            tools.extend(types.Tool(name=d["name"], description=d["description"],
                                    inputSchema=d["parameters"],
                                    annotations=types.ToolAnnotations(
                                        readOnlyHint=self.bridge.allows_unprompted_read(
                                            self._bridge_wire_name(d["name"])
                                        )))
                         for d in self.declarations if d["name"] not in {_CONTEXT, _END_CALL})
            return tools

        @server.call_tool()
        async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
            from dodaios.vision.image_budget import cap_image_b64

            result = await self.invoke(name, arguments)
            cleaned, images = extract_result_images(result, max_images=MCP_MAX_IMAGES)
            payload = json.dumps(cleaned, ensure_ascii=False)
            content: list[Any] = [types.TextContent(type="text", text=payload)]
            for mime, data in images:
                capped_mime, capped_data = cap_image_b64(mime, data, MCP_IMAGE_MAX_BYTES)
                content.append(
                    types.ImageContent(
                        type="image", data=capped_data, mimeType=capped_mime
                    )
                )
            return types.CallToolResult(
                content=content,
                isError=not bool(cleaned.get("success")),
            )
        return server

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        from starlette.responses import Response

        values = [v for k, v in scope.get("headers", ()) if k == b"authorization"]
        if (scope.get("type") != "http" or scope.get("path") != "/mcp"
                or scope.get("query_string") or len(values) != 1
                or not secrets.compare_digest(values[0], ("Bearer " + self.token).encode("ascii"))):
            await Response(status_code=403)(scope, receive, send)
            return
        await self._manager.handle_request(scope, receive, send)

    @classmethod
    @asynccontextmanager
    async def open(
        cls, cfg: Any, call_id: str, language: str, *, basis: str = "chosen",
        used: list[tuple[int, str]] | None = None,
        hangup: HangupConfirmation | None = None,
        on_ask_hangup: Any = None,
        on_confirm_hangup: Any = None,
        on_cancel_hangup: Any = None,
        on_hangup_armed: Any = None,
        wait_for_tools_s: float = _TOOLS_WAIT_S,
    ) -> AsyncIterator[GoogleVoiceTools]:
        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

        from dodaios.core.loopback_mcp import LoopbackMcpListener

        bridge = await _acquire_tool_bridge(language, call_id, wait_s=wait_for_tools_s)
        tools = cls(
            cfg, call_id, language, bridge, basis=basis, used=used,
            hangup=hangup, on_ask_hangup=on_ask_hangup,
            on_confirm_hangup=on_confirm_hangup, on_cancel_hangup=on_cancel_hangup,
            on_hangup_armed=on_hangup_armed,
        )
        tools._manager = StreamableHTTPSessionManager(
            app=tools._server(), json_response=True, stateless=True,
        )
        try:
            async with tools._manager.run():
                listener = await LoopbackMcpListener.listen(tools)
                try:
                    tools.url = listener.url
                    yield tools
                finally:
                    tools.revoke()
                    await listener.aclose()
        finally:
            if bridge is not None:
                await bridge.close()
