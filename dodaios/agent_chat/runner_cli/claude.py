"""Claude Code (and GLM) planning: argv, control handshake, permission rules, plan builders."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import account_connectors, app_tools, dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.approval_card import exact_command
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import (
    PLAN_MODES,
    allows_more,
    ladder_key,
    mode_after_plan,
    normalize_permission,
)
from dodaios.agent_chat.runner_cli.base import (
    _CLAUDE_CODE_RUNNERS,
    _REMOTE_PLANNING,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _identity_message,
    _json_flag_value,
    _resolved_cwd,
    log,
)
from dodaios.core.mcp_names import own_cli_tool, split_cli_tool_name
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.safety.risk_tier import POWERSHELL_GROUPS, ZSH_GROUPS, one_plain_command


def claude_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["claude-cli"])
    if not binary:
        raise CliUnavailable("Claude Code (claude) is not installed or not on PATH.")
    from dodaios.claude_auth import claude_cli_argv_prefix

    return claude_cli_argv_prefix(binary)


def warm_claude_capabilities() -> None:
    """Run the Claude CLI's flag probes (blocking, cached) so planning only reads them."""
    from dodaios.claude_auth import (
        claude_cli_supports_allow_bypass,
        claude_cli_supports_thinking_display,
    )

    try:
        prefix = _rc.claude_argv_prefix()
    except CliUnavailable:
        return  # planning reports the missing CLI itself
    claude_cli_supports_thinking_display(prefix)
    claude_cli_supports_allow_bypass(prefix)


#: How long Claude Code waits for the look at a call, in seconds. A card that is open
#: holds the answer up, and a call that got none does not run.
_LOOK_FIRST_TIMEOUT_S: Final[int] = 7 * 24 * 3600
#: The tools it asks about: the ones a call of which can need the person each time (an edit
#: only of the app's own safety records), and the one that enters plan mode. An "accept
#: edits" that waits for the first question must arrive before it and not end the plan.
_LOOK_FIRST_TOOLS: Final[str] = (
    "Bash|PowerShell|Monitor|Read|Grep|Edit|Write|MultiEdit|NotebookEdit|EnterPlanMode|mcp__.*"
)


def claude_control_init(*, prompt_suggestions: bool = False, look_first: bool = False) -> str:
    """The handshake that turns Claude Code's control protocol on.

    Without it, ``--permission-prompt-tool stdio`` is a flag the CLI accepts
    and never uses: it has no client on the other end that it knows can answer,
    so every tool call runs straight through and "Ask before acting" behaves
    exactly like "Auto-accept edits" (maintainer report 2026-08-24). The CLI
    answers this with a ``control_response`` listing its commands; from then on
    a permission prompt arrives as ``control_request {subtype: can_use_tool}``
    and the chat's approval card answers it on stdin.

    ``hooks: null`` says this client registers none of its own — the CLI's
    configured hooks still run. Sent once more with ``look_first`` it registers
    one: the CLI then asks before such a call (:func:`claude_look`). An older CLI
    refuses the second handshake, or takes it and never asks.

    ``promptSuggestions`` asks the CLI for its predicted next message after a
    turn (a ``prompt_suggestion`` line, ``claude_stream.py``). It is a field
    of the handshake, not a flag: a CLI from before the feature ignores it.
    """
    request: dict[str, Any] = {"subtype": "initialize", "hooks": None}
    if look_first:
        look = {"matcher": _LOOK_FIRST_TOOLS, "hookCallbackIds": ["look"]}
        request["hooks"] = {"PreToolUse": [{**look, "timeout": _LOOK_FIRST_TIMEOUT_S}]}
    if prompt_suggestions:
        request["promptSuggestions"] = True
    return (
        json.dumps(
            {
                "type": "control_request",
                "request_id": "jarvis-look-first" if look_first else "jarvis-init",
                "request": request,
            },
            ensure_ascii=False,
        )
        + "\n"
    )


#: Request id prefix for Claude Code's native ``generate_session_title`` control call.
CLAUDE_TITLE_REQUEST_PREFIX: Final[str] = "jarvis-title-"

#: Leading harness XML blocks that must never be fed as a session's topic text.
_HARNESS_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:<jarvis_[a-z0-9_]+>.*?</jarvis_[a-z0-9_]+>\s*)+",
    re.IGNORECASE | re.DOTALL,
)

#: Max characters sent as ``description`` to ``generate_session_title``.
_CLAUDE_TITLE_DESC_MAX: Final[int] = 2000


def clean_claude_title_description(text: str) -> str:
    """Extract clean user intent for Claude Code's ``generate_session_title`` control request.

    Strips leading Dodaios harness XML blocks and ``/goal`` command prefix while
    skipping bare single-word slash commands (``/compact``, ``/clear``) that
    carry no topic to title.
    """
    cleaned = _HARNESS_BLOCK_RE.sub("", text or "").strip()
    if not cleaned:
        return ""
    if opens_with_command(cleaned):
        parts = cleaned.split(None, 1)
        if len(parts) < 2 or not parts[1].strip():
            return ""
        cleaned = parts[1].strip()
    collapsed = " ".join(cleaned.split())
    return collapsed[:_CLAUDE_TITLE_DESC_MAX]


def claude_title_request(request_id: str, description: str, *, persist: bool = True) -> str:
    """Build a ``generate_session_title`` control request for Claude Code's stdio protocol.

    In headless ``--print --input-format stream-json --output-format stream-json``
    mode, Claude Code skips its interactive TUI auto-titler unless the host asks
    over the control channel. With ``persist=True`` Claude Code calls its own
    native title generator on the user's account, writes an ``ai-title`` record
    to the transcript JSONL, and returns ``{"title": "..."}`` in the matching
    ``control_response``.
    """
    return (
        json.dumps(
            {
                "type": "control_request",
                "request_id": request_id,
                "request": {
                    "subtype": "generate_session_title",
                    "description": description,
                    "persist": persist,
                },
            },
            ensure_ascii=False,
        )
        + "\n"
    )


def claude_reported_title(obj: dict[str, Any], request_id: str = "") -> tuple[bool, str]:
    """Extract ``(matched, title)`` from a ``control_response`` to ``generate_session_title``.

    Returns ``(True, title)`` when ``obj`` answers our title request (with
    ``title == ""`` on error or ``null`` so the caller stops waiting cleanly),
    and ``(False, "")`` for any other control response (such as ``jarvis-init``).
    """
    if obj.get("type") != "control_response":
        return False, ""
    inner = obj.get("response")
    if not isinstance(inner, dict):
        return False, ""
    rid = str(inner.get("request_id") or "")
    if request_id:
        if rid != request_id:
            return False, ""
    elif not rid.startswith(CLAUDE_TITLE_REQUEST_PREFIX):
        return False, ""
    if inner.get("subtype") != "success":
        return True, ""
    body = inner.get("response")
    if not isinstance(body, dict):
        return True, ""
    from dodaios.core.native_title import clean_native_title

    return True, clean_native_title(body.get("title"))


#: How long Claude Code gets to answer the handshake of a command-list probe.
_CLAUDE_COMMANDS_TIMEOUT_S: Final[float] = 12.0


def claude_reported_commands(obj: dict[str, Any]) -> list[Any] | None:
    """The command list inside one line of Claude Code's stream, if it has one.

    Three lines carry it: the answer to the control handshake (every command
    with its description and argument hint), the ``system/init`` event of a
    turn (names only) and ``system/commands_changed`` (the full list again,
    sent when a skill or plugin appeared mid-session).
    """
    body: Any = obj
    if obj.get("type") == "control_response":
        inner = obj.get("response")
        body = inner.get("response") if isinstance(inner, dict) else None
    elif not (obj.get("type") == "system" and obj.get("subtype") in ("init", "commands_changed")):
        return None
    if not isinstance(body, dict):
        return None
    for key in ("commands", "slash_commands"):
        found = body.get(key)
        if isinstance(found, list) and found:
            return found
    return None


def read_claude_commands(runner: str, cwd: Path | str | None) -> list[Any] | None:
    """The slash commands Claude Code itself lists in ``cwd``, asked without a turn.

    The CLI answers the control handshake (``claude_control_init``) with every
    command it accepts — its built-ins (``/goal``, ``/compact``, ...), the
    skills and the plugin commands — each with a description and an argument
    hint. Stdin ends right after the handshake: no message is sent, no model is
    called, and the CLI exits. The probe keeps no session, starts no MCP server,
    runs no hook and does not read the folder's settings, which can name programs
    to run (a credential helper), because it stands for a "/" typed in a thread,
    not for work. So the folder's own commands are not in the list either
    (``typeahead._ask_cli`` adds them).

    Blocking (about a second) — call it off the event loop. ``None`` when the
    CLI is missing, the seat is not configured, or no list came back (an older
    CLI that does not know one of the flags).
    """
    import subprocess

    try:
        if runner == "glm-cli":
            env = _rc._registry_env("glm", dict(os.environ))
        else:
            env = _rc._account_env("claude")
        argv = [
            *_rc.claude_argv_prefix(),
            "--print",
            "--output-format",
            "stream-json",
            "--verbose",
            "--input-format",
            "stream-json",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--settings",
            json.dumps({"disableAllHooks": True}),
            "--setting-sources",
            "user",
        ]
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
            argv,
            input=claude_control_init().encode("utf-8"),
            capture_output=True,
            timeout=_CLAUDE_COMMANDS_TIMEOUT_S,
            env=env,
            cwd=str(_resolved_cwd(cwd)),
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (CliUnavailable, OSError, subprocess.SubprocessError) as exc:
        log.debug("agent chat: %s command list unavailable: %s", runner, type(exc).__name__)
        return None
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:  # a non-JSON line of the CLI is not the answer
            continue
        if isinstance(obj, dict) and obj.get("type") == "control_response":
            return claude_reported_commands(obj)
    return None


#: The session modes an "Always allow" on one card may switch Claude Code to.
_CARD_SESSION_MODES: Final[frozenset[str]] = frozenset({"acceptEdits"})


def claude_session_rules(tool_name: str, suggestions: Any) -> list[dict[str, Any]]:
    """What "Always allow" answers Claude Code: its own rule, for this session.

    A ``can_use_tool`` request carries ``permission_suggestions`` — the rule
    its own prompt would offer ("don't ask again for git log commands here").
    Those name a settings file as their destination; the chat keeps them to
    the running session, so a click never writes into the person's repo or
    user settings. Without a suggestion the tool itself is allowed.

    A suggestion that switches the whole session to a mode above "accept
    edits" is dropped: one click on one card must never put the thread in
    "Bypass permissions". Only the permission pill does that.
    """
    rules = [
        {**rule, "destination": "session"}
        for rule in (suggestions if isinstance(suggestions, list) else [])
        if isinstance(rule, dict)
        and rule.get("type")
        and (rule.get("type") != "setMode" or rule.get("mode") in _CARD_SESSION_MODES)
    ]
    return rules or [
        {
            "type": "addRules",
            "rules": [{"toolName": tool_name}],
            "behavior": "allow",
            "destination": "session",
        }
    ]


def claude_always_allow(
    tool_name: str,
    suggestions: Any,
    kept: list[dict[str, Any]],
    tool_input: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Keep what "Always allow" covers in ``kept``, for the turns after this one.

    Returns the rules as Claude Code offered them, for the running process. A shell line
    is kept as it stands too: a rule names less than some lines do.
    """
    rules = claude_session_rules(tool_name, suggestions)
    kept.extend(rules)
    line = exact_command(tool_input or {}) if tool_name in _CLAUDE_SHELL_TOOLS else ""
    if line:
        kept.append({"type": "addRules", "behavior": "allow", "rules": [_exact(tool_name, line)]})
    return rules


def claude_told(rules: list[dict[str, Any]], *, looks_first: bool) -> dict[str, Any]:
    """The part of these rules Claude Code hears of with the answer to a card.

    All of them once it was seen to ask before a call (:func:`claude_look`): it takes a
    longer line apart itself and asks for every part no rule covers. Until then it would
    no longer ask about ``rm -rf`` or a payment either, so it hears of no rule for a shell
    or a connector and not of "accept edits"; the runner answers the repeats
    (:func:`claude_rules_cover`).
    """
    handed = [
        rule
        for rule in rules
        if looks_first
        or rule.get("type") != "setMode"
        and not any(
            str(entry.get("toolName") or "").startswith("mcp__")
            or entry.get("toolName") in _CLAUDE_SHELL_TOOLS
            for entry in rule.get("rules") or ()
            if isinstance(entry, dict)
        )
    ]
    return {"updatedPermissions": handed} if handed else {}


def claude_tell(rules: list[dict[str, Any]]) -> str:
    """The control lines that give a running Claude Code these rules, for this process only."""

    def text(entry: dict[str, Any]) -> str:
        content = re.sub(r"([\\()])", r"\\\1", str(entry.get("ruleContent") or ""))
        return f"{entry.get('toolName')}({content})" if content else str(entry.get("toolName"))

    allowed = [r for r in rules if r.get("behavior") == "allow"]
    permissions = {
        "allow": [text(entry) for r in allowed for entry in r.get("rules") or ()],
        "additionalDirectories": [one for r in rules for one in r.get("directories") or ()],
    }
    requests = [{"subtype": "apply_flag_settings", "settings": {"permissions": permissions}}]
    requests += [
        {"subtype": "set_permission_mode", "mode": r["mode"]}
        for r in rules
        if r.get("type") == "setMode"
    ]
    return "".join(
        json.dumps({"type": "control_request", "request_id": f"jarvis-tell-{n}", "request": one})
        + "\n"
        for n, one in enumerate(requests)
    )


def claude_look(call: Any) -> dict[str, Any]:
    """The answer to Claude Code before one of its calls: a card, or its own rules decide.

    "ask" comes before every rule and mode the CLI was told of. Dodaios' own tools ask
    at their own gate, whatever the CLI does.
    """
    from dodaios.agent_chat.approval_bridge import rules_never_cover

    call = call if isinstance(call, dict) else {}
    name, args = str(call.get("tool_name") or ""), call.get("tool_input")
    args = args if isinstance(args, dict) else {}
    folder = str(call.get("cwd") or "")
    if own_cli_tool(name) is not None or not rules_never_cover(name, args, folder):
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": "The person decides this one each time.",
        }
    }


class ClaudeAlways:
    """The "Always allow" clicks on the cards of one running Claude Code.

    ``kept`` is what the session remembers across its turns, ``write`` sends a line to
    the process.
    """

    def __init__(
        self, kept: list[dict[str, Any]], write: Callable[[str], Awaitable[Any]]
    ) -> None:
        self.kept = kept
        self._write = write
        #: The CLI was seen to ask before a call, and what it hears of when it first does.
        self._looks_first = False
        self._untold: list[dict[str, Any]] = []

    async def add(
        self, tool_name: str, suggestions: Any, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Keep the rules of this card; the part that goes with its answer."""
        rules = claude_always_allow(tool_name, suggestions, self.kept, tool_input)
        if not self._looks_first:
            if not self._untold:
                await self._write(claude_control_init(look_first=True))
            self._untold.extend(rules)
        return claude_told(rules, looks_first=self._looks_first)

    async def look(self, call: Any) -> dict[str, Any]:
        """The answer to the CLI's question before a call; the first one brings the rules."""
        self._looks_first = True
        if self._untold:
            await self._write(claude_tell(self._untold))
            self._untold.clear()
        from dodaios.agent_chat.approval_bridge import off_the_loop

        asked = call.get("tool_input") if isinstance(call, dict) else None
        return await off_the_loop(asked, lambda: claude_look(call))

    async def covers(self, tool_name: str, tool_input: dict[str, Any], session: Any) -> bool:
        """Whether what is kept answers a call of ``session`` (:func:`claude_rules_cover`)."""
        from dodaios.agent_chat.approval_bridge import off_the_loop

        def covered() -> bool:
            return claude_rules_cover(
                self.kept,
                tool_name,
                tool_input,
                permission_mode=getattr(session, "permission_mode", ""),
                cwd=getattr(session, "cwd", None),
            )

        return await off_the_loop(tool_input, covered)


#: The gated tools that Claude Code's "accept edits" mode lets through.
_CLAUDE_EDIT_TOOLS: Final[frozenset[str]] = frozenset(
    {"Edit", "Write", "MultiEdit", "NotebookEdit"}
)

#: ``Monitor`` runs a line in the background and reports what it prints.
_CLAUDE_SHELL_TOOLS: Final[frozenset[str]] = frozenset({"Bash", "PowerShell", "Monitor"})
#: Where a program finds what to run, or its orders: "accept edits" does not reach there.
_GIVES_ORDERS: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|[\\/])\.(?:(?:git|claude|vscode|idea|husky)(?:[\\/]|$)"
    r"|(?:gitconfig|gitmodules|mcp\.json|claude\.json|\w*profile|\w*rc)$)"
)


def _exact(tool_name: str, line: str) -> dict[str, Any]:
    return {"toolName": tool_name, "ruleContent": line, "exact": True}


def _accepted_edit(tool_input: Any, roots: list[str | Path]) -> bool:
    """Whether "accept edits" covers this edit: an ordinary file inside one of ``roots``.

    Judged as it is written and where its links lead, both seen from the folder: the
    project itself may lie below ``.claude``. Without a folder any place will do.
    """
    args = tool_input if isinstance(tool_input, dict) else {}
    named = (args.get(key) for key in ("file_path", "path", "notebook_path"))
    raw = next(filter(None, named), None)
    if not isinstance(raw, str) or not raw.strip():
        return not roots
    raw = raw.strip()
    places = [Path(raw)]
    if roots:
        try:
            folders = [Path(root).expanduser().resolve() for root in roots]
            target = (folders[0] / Path(raw).expanduser()).resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("claude_rules_cover: could not resolve edit target %s: %s", raw, exc)
            return False
        places = [target.relative_to(one) for one in folders if target.is_relative_to(one)]
    written = next((raw.removeprefix(str(one)) for one in roots if raw.startswith(str(one))), raw)
    return bool(places) and not any(
        _GIVES_ORDERS.search(str(one)) for one in (written, places[0])
    )


def _rule_entry_matches(entry: Any, tool_name: str, command: str) -> bool:
    """Return True when one allow-rule entry matches ``tool_name`` / one ``command``."""
    from fnmatch import fnmatchcase

    if not isinstance(entry, dict) or entry.get("toolName") != tool_name or entry.get("exact"):
        return False
    content = str(entry.get("ruleContent") or "").strip()
    if not content:
        return True
    if tool_name not in _CLAUDE_SHELL_TOOLS or not command:
        return False
    pattern = content[:-2] + " *" if content.endswith(":*") else content
    return command == content or command == pattern.removesuffix(" *") or fnmatchcase(
        command, pattern
    )


_CLAUDE_PLAN_READ_TOOLS: Final[frozenset[str]] = frozenset(
    {"Read", "Glob", "Grep", "LS", "Ls", "NotebookRead", "WebSearch", "WebFetch", "ToolSearch"}
)
#: How the name of a connector's reading tool starts, after the name of its service.
#: "list", "search" and "read" are nouns too ("sort_list"): there it must be a known one.
_READS: Final[re.Pattern[str]] = re.compile(
    r"(?:list|search|read)(?:_|$)|\w+_search$|\w+s_list(?:_in_\w+)?$|(?:\w+_)?whoami$"
    r"|(?:\w+_)?(?:get|fetch|find|describe|retrieve|lookup|geocode|scrape|screenshot)(?:_|$)"
)
#: Well-known reading tools of other names.
_READ_NAMES: Final[frozenset[str]] = frozenset(
    "git_status git_log git_diff git_diff_staged git_diff_unstaged git_show directory_tree "
    "open_nodes pull_request_read query_docs resolve_library_id browser_snapshot "
    "browser_console_messages browser_network_requests kubectl_logs pods_log pods_top nodes_top "
    "conversations_history conversations_replies api_post_search api_query_data_source "
    "git_branch query_prometheus query_loki_logs "
    "maps_directions maps_distance_matrix maps_elevation maps_place_details "
    "firecrawl_extract firecrawl_map firecrawl_check_crawl_status tavily_extract".split()
)
#: Words of other tools: with one of them anywhere the name does more than read.
_ACTS: Final[frozenset[str]] = frozenset(
    "and or then plus write rewrite replace delete remove update upsert create add insert append "
    "set put push send reply forward move rename copy apply merge approve reject accept decline "
    "edit modify patch execute exec drop truncate purge clear clean destroy erase wipe trash "
    "reset restore rollback archive unarchive cancel close kill stop submit publish upload import "
    "save sync mark toggle assign unassign invite share grant revoke rotate subscribe unsubscribe "
    "enable disable install uninstall pay transfer refund buy".split()
)


def _reads_by_name(tool_name: str) -> bool:
    """Whether a tool only reads as far as its name says (``mcp__linear__list_issues``).

    A guess that leans to asking: an unknown name is no read. A server can still
    call a tool ``get_x`` and change something with it.
    """
    split = split_cli_tool_name(tool_name)
    if split is None:
        return tool_name in _CLAUDE_PLAN_READ_TOOLS
    server, name = (
        re.sub(r"(?<=[a-z0-9])(?=[A-Z])|\W", "_", part).lower() for part in split
    )
    if name in _READ_NAMES:
        return True
    words = name.replace("merge_request", "request").split("_")
    if _ACTS.intersection(words):
        return False
    service = {"api", "web", "issue", "actions", "projects", "conversations"}
    service |= {"gcal", "gmail", "gdrive", "drive", "calendar", "docs", "sheets", "slack"}
    service.update(server.split("_"))
    while len(words) > 1 and words[0] in service:
        words.pop(0)
    return _READS.match("_".join(words)) is not None


def _mode_blocks_auto_allow(permission_mode: str | None, tool_name: str) -> bool:
    """True when ``permission_mode`` forbids auto-allowing ``tool_name``."""
    mode_norm = (permission_mode or "").strip().lower()
    if mode_norm in {"always_ask", "always-ask"}:
        return True
    if mode_norm in {"plan", "read-only", "readonly"}:
        return not _reads_by_name(tool_name)
    return False


def claude_rules_cover(
    rules: Iterable[dict[str, Any]],
    tool_name: str,
    tool_input: Any,
    *,
    permission_mode: str | None = "",
    cwd: str | Path | None = None,
) -> bool:
    """Whether a rule from an earlier "Always allow" in this session covers a call.

    Every turn is a new CLI process that has not heard of the session rule an
    earlier card handed its predecessor, so the runner answers the repeat
    itself. Only what the rule clearly covers
    is answered: the whole tool, a shell command prefix, or the edit tools of
    an "accept edits" mode (contained inside ``cwd`` when provided). Anything
    else asks again (the safe side). Never auto-approves the CLI's own
    mutating/shell tools in ``plan`` or ``read-only`` modes, nor a connector tool
    unless its name says it reads (:func:`_reads_by_name`), nor anything in
    ``always_ask`` mode, and never answers a call that needs the person
    whatever was allowed before (:func:`approval_bridge.rules_never_cover`).
    """
    from dodaios.agent_chat.approval_bridge import rules_never_cover

    args = tool_input if isinstance(tool_input, dict) else {}
    if _mode_blocks_auto_allow(permission_mode, tool_name) or rules_never_cover(
        tool_name, args, str(cwd or "")
    ):
        return False

    given = [rule for rule in rules if isinstance(rule, dict)]
    # Only "accept edits" is a mode a card may grant (``_CARD_SESSION_MODES``).
    edits = any(r.get("type") == "setMode" and r.get("mode") == "acceptEdits" for r in given)
    added = [r.get("directories") or () for r in given if r.get("type") == "addDirectories"]
    roots = [cwd, *(one for some in added for one in some)] if cwd is not None else []
    if edits and tool_name in _CLAUDE_EDIT_TOOLS and _accepted_edit(tool_input, roots):
        return True
    entries = [
        entry
        for r in given
        if r.get("type") in ("addRules", "replaceRules") and r.get("behavior") == "allow"
        for entry in r.get("rules") or ()
    ]
    return _entries_cover(entries, tool_name, args)


def _entries_cover(entries: list[Any], tool_name: str, args: dict[str, Any]) -> bool:
    """Whether the entries of allow rules cover the tool as a whole, or this shell line."""

    def ruled(command: str) -> bool:
        return any(_rule_entry_matches(entry, tool_name, command) for entry in entries)

    if ruled(""):
        return True
    if tool_name not in _CLAUDE_SHELL_TOOLS:
        return False
    command = str(args.get("command") or "").strip()
    groups = POWERSHELL_GROUPS if tool_name == "PowerShell" else ZSH_GROUPS
    if one_plain_command(command, groups) and ruled(command):
        return True
    return _exact(tool_name, exact_command(args)) in entries


def bridge_stance(runner: str, session: Any) -> str:
    """The stance Dodaios' own tool gate takes for a vendor CLI session.

    The agent surface hands no stance to the runner (the vendor CLI keeps its
    own ladder), so the gate would ask for every consequential Dodaios tool,
    even when the person picked "Bypass permissions" or "Full access" there.
    The top rung of every ladder is the promise that nothing asks; the gate
    keeps it. Every lower rung asks as before, and so does a top rung the person did
    not pick (``service.in_bypass``).
    """
    if getattr(session, "permission_picked", ""):
        return "ask"
    mode = str(getattr(session, "permission_mode", "") or "")
    try:
        from dodaios.agent_chat.permissions import _stance

        return "bypass" if mode and _stance(runner, mode) >= 3 else "ask"
    except Exception:  # noqa: BLE001 - an unknown runner or mode asks, as before
        return "ask"


def claude_bypass_chosen(runner: str, session: Any) -> bool:
    """Whether the person picked "Bypass permissions" for this Claude Code session.

    "Bypass permissions" promises that nothing asks. Claude Code keeps that
    promise until the model calls ``EnterPlanMode`` on its own: from then on
    the process sends a permission prompt for every shell command, and each
    one became an approval card (live 2026-11-11). The session's stored mode
    is still the person's pick, so the runner answers those prompts itself.
    A plan it made on its own is approved the same way, by the chat (``_ask``).
    The model's own questions (``AskUserQuestion``) are not permission prompts
    and still reach the person.
    """
    stance = str(getattr(session, "permission_mode", "") or "")
    if not stance:
        return False
    try:
        return normalize_permission(runner, stance) == "bypassPermissions"
    except Exception:  # noqa: BLE001 - an unknown runner or mode asks, as before
        return False


async def claude_started_in(
    handle: Any, runner: str, session: Any, init: Mapping[str, Any]
) -> Any:
    """``session``, in the lower mode where Claude Code did not start in the one it was given.

    A policy can switch Bypass off and a login can be without Auto: the CLI starts in a lower
    mode then, and only its first line says so. A thread in the person's own mode
    (``own_mode``) keeps the mode it really runs in and shows a line about it.
    """
    mode = {"manual": "default"}.get(word := str(init.get("permissionMode") or ""), word)
    if not mode or mode in PLAN_MODES or not getattr(session, "own_mode", ""):
        return session
    asked = session.permission_mode
    if runner not in _CLAUDE_CODE_RUNNERS or not allows_more(runner, asked, runner, mode):
        return session
    from dodaios.agent_chat.service import access_lowered

    fields = {"permission_mode": mode, "permission_ladder": runner}
    store = getattr(handle.control_service, "store", None)
    if store is not None:
        await asyncio.to_thread(store.update_session, session.session_id, **fields)
    await handle.emit(make_event("session_updated", {"permission_mode": mode}))
    await handle.emit(access_lowered(runner, asked, mode))
    return _rc.replace(session, **fields)


#: Offers "Bypass permissions" to a Claude Code process without starting in it.
CLAUDE_ALLOW_BYPASS_FLAG: Final[str] = "--allow-dangerously-skip-permissions"


def _claude_refuses_bypass_here() -> bool:
    """Whether Claude Code would exit instead of offering bypass (root outside a sandbox)."""
    geteuid = getattr(os, "geteuid", None)
    return callable(geteuid) and geteuid() == 0 and os.environ.get("IS_SANDBOX") != "1"


def allow_bypass_after_plan(argv: list[str], runner: str, session: Any) -> None:
    """Let a Claude Code turn that starts in Plan go on in "Bypass permissions".

    An approved plan is answered with the mode the thread returns to. Claude
    Code takes "bypassPermissions" from that answer only when the process was
    started with bypass on offer; otherwise it drops to its ask-everything
    mode and every call of the building turn became an approval card (live
    2026-11-15). So a thread that plans and whose permission pill says
    "Bypass permissions" starts with the offer.

    Left out where the CLI would not start with it: an older CLI that does
    not know the flag, and root outside a sandbox. There the runner answers
    the prompts itself once the plan is approved (:func:`claude_bypass_chosen`).
    """
    if runner not in _CLAUDE_CODE_RUNNERS or CLAUDE_ALLOW_BYPASS_FLAG in argv:
        return
    try:
        started_in = argv[argv.index("--permission-mode") + 1]
    except (ValueError, IndexError):  # no mode on the command line: nothing to offer
        return
    if started_in != "plan":
        return
    from dodaios.agent_chat.surface_kits import kit_for
    from dodaios.claude_auth import claude_cli_allow_bypass_known

    surface = str(getattr(session, "surface", "") or "agent")
    if not kit_for(surface).turn_prompts:
        return  # only a coding thread's plan approval names a mode (``_leave_plan_mode``)
    build = mode_after_plan(
        ladder_key(surface, runner),
        str(getattr(session, "permission_mode", "") or ""),
        str(getattr(session, "build_mode", "") or ""),
    )
    if normalize_permission(runner, build) != "bypassPermissions":
        return
    if _rc._claude_refuses_bypass_here():
        return
    try:
        known = claude_cli_allow_bypass_known(_rc.claude_argv_prefix())
    except CliUnavailable:  # planning reports the missing CLI itself
        return
    if known:
        argv.append(CLAUDE_ALLOW_BYPASS_FLAG)


async def dodaios_read_free(session: Any, tool_name: str, tool_input: Any) -> bool:
    """Whether a Claude Code prompt for one of Dodaios' own tools needs no card.

    In "Ask" a read runs freely and only actions and writes ask. Claude Code
    asks about every MCP tool it has no allow rule for, so a listing such as
    ``society_routines`` would put a card in front of the person. A tool the
    Dodaios tool server marks read-only (``readOnlyHint``, for these
    arguments) is answered here; a write still goes to the card, and the
    Dodaios tool gate checks it again when it runs. "Always ask", Plan, and an
    agent's own require-approval rule keep asking.
    """
    from dodaios.core.branding import MCP_TOOLS_SERVER_NAME

    prefix = f"mcp__{MCP_TOOLS_SERVER_NAME}__"
    if not tool_name.startswith(prefix):
        return False
    stance = str(getattr(session, "permission_mode", "") or "")
    if stance in ("always_ask", "plan", "read-only"):
        return False
    wire = tool_name[len(prefix) :]
    args = tool_input if isinstance(tool_input, dict) else {}
    session_id = str(getattr(session, "session_id", "") or "")
    try:
        from dodaios.mcp.dodaios_tools_server import wire_read_only

        if not await wire_read_only(session_id, wire, args):
            return False
        if session_id.startswith("society:"):
            from dodaios.society.surface import requires_explicit_approval

            return not requires_explicit_approval(session_id, wire, args)
    except Exception:  # noqa: BLE001 — unsure means the card asks, as before
        log.debug("agent chat: read-only check failed for %s", tool_name, exc_info=True)
        return False
    return True


#: How Claude Code marks the option it recommends: a suffix on the label.
_CLAUDE_RECOMMENDED: Final[re.Pattern[str]] = re.compile(r"\s*\(recommended\)\s*$", re.I)


def claude_question_rows(rows: list[Any]) -> list[Any]:
    """Claude Code's ``AskUserQuestion`` rows as the question card reads them.

    The CLI's model writes its recommendation into the label ("Via Singapore
    (Recommended)"). The card has its own mark for that, on the first row: the
    suffix comes off and the option is named as the recommended one, so the
    card moves it to the front instead of showing the words twice. A question
    with no such suffix recommends nothing (``recommended: None``), so the
    card puts no mark on an option the model did not recommend.
    """
    out: list[Any] = []
    for row in rows:
        options = row.get("options") if isinstance(row, dict) else None
        if not isinstance(options, list):
            out.append(row)
            continue
        cleaned: list[Any] = []
        recommended: int | None = None
        for index, option in enumerate(options):
            label = option.get("label") if isinstance(option, dict) else option
            if isinstance(label, str) and _CLAUDE_RECOMMENDED.search(label):
                label = _CLAUDE_RECOMMENDED.sub("", label)
                option = {**option, "label": label} if isinstance(option, dict) else label
                if recommended is None:
                    recommended = index
            cleaned.append(option)
        out.append({**row, "options": cleaned, "recommended": recommended})
    return out


def claude_stream_input(prompt: str) -> str:
    """One NDJSON user message for ``--input-format stream-json``."""
    return (
        json.dumps(
            {"type": "user", "message": {"role": "user", "content": prompt}},
            ensure_ascii=False,
        )
        + "\n"
    )


#: The vendor tools Claude Code does not get on an identity turn (the lead's and a
#: society seat's). They reach the web or the machine, or start a sub-agent, without
#: passing the Dodaios gateway, where the risk tiers, the origin ledger, the outbound
#: check and the audit log live (AP-3):
#:
#: * ``WebSearch`` / ``WebFetch``: the Dodaios web tools stamp every result with its origin.
#: * ``Task`` / ``Agent``: the lead delegates through the Dodaios tools; a society seat
#:   is a worker and hires nobody.
_VENDOR_WEB_AND_AGENT_TOOLS: Final[tuple[str, ...]] = ("WebSearch", "WebFetch", "Task", "Agent")


#: The lead's shell goes through ``run_shell`` on the Dodaios gateway, which tiers
#: every command by its impact. The vendor's own shell would run the same command
#: with no tier, no approval card and no audit record (the live lead ran 34 of them).
#: The vendor's file tools stay: they act in the chat's working folder and the
#: chat's permission mode applies to them. A society seat keeps its vendor shell
#: because its briefing promises one in its own workspace and it also has
#: ``society_shell``. In Claude's Auto an agent with an ask-first rule about a command
#: line has only that one: the CLI decides there itself and does not read the rule.
_VENDOR_SHELL_TOOLS: Final[tuple[str, ...]] = (
    "Bash",
    "BashOutput",
    "KillShell",
    "KillBash",
    "PowerShell",
    "Monitor",
)


_COMMAND_START: Final[re.Pattern[str]] = re.compile(r"^\s*/[A-Za-z0-9][\w:.-]*(?:\s|$)")


def opens_with_command(prompt: str) -> bool:
    """Whether a message opens with a slash command (``/context``, ``/goal ship it``).

    A CLI runs a command only when it is the first thing of the message, so
    nothing may be put in front of such a message. A path (``/usr/bin``) is
    not a command: its first word has a second slash.
    """
    return bool(_COMMAND_START.match(prompt or ""))


def _keeps_vendor_shell(session_id: str, mode: str) -> bool:
    if not session_id.startswith("society:"):
        return False
    if mode != "auto":  # Bypass asks nothing, and in every other mode the CLI itself asks
        return True
    from dodaios.society.surface import shell_only_through_rules

    return not shell_only_through_rules(session_id)


def identity_turn_flags(
    runner: str, identity: dodaios_harness.Identity, *, mode: str = ""
) -> list[str]:
    """The flags that keep an identity turn (lead or society seat) inside the gateway.

    Claude Code (and GLM, which is Claude Code): ``--strict-mcp-config`` loads only
    the Dodaios server, so the person's own MCP servers and the cloud connectors of
    their Claude account (a mail connector, say) are not reachable around the trust
    layer; the vendor's web, sub-agent and (for the lead, and in the ``mode`` Auto for an
    agent whose ask-first rules cover shell lines) shell tools are removed.
    Grok Build: its web tools are disabled. Codex does the equivalent in ``plan_codex``.
    The other seats have no flag for it; ``docs/lead-seat-parity.md`` lists the gaps.
    """
    if runner == "claude-cli":
        removed = _VENDOR_WEB_AND_AGENT_TOOLS
        if not _keeps_vendor_shell(identity.session_id, mode):
            removed += _VENDOR_SHELL_TOOLS
        if ":routine:" in identity.session_id:
            # Nobody is there to answer: a question would hold the run without end.
            removed += ("AskUserQuestion",)
        return ["--strict-mcp-config", "--disallowedTools", ",".join(removed)]
    if runner == "grok-cli":
        return ["--disable-web-search"]
    return []


def plan_claude(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    env = dodaios_harness.apply_env(_rc._account_env("claude"))
    if identity is None:  # a coding thread
        env = account_connectors.apply(env)
    return _plan_claude_code(
        prompt=prompt,
        cwd=cwd,
        model=model,
        effort=effort,
        permission_mode=permission_mode,
        resume=resume,
        identity=identity,
        env=env,
        thinking_summaries=True,
        tool_summaries=True,
        # A coding thread's composer offers the agent's guess at the next
        # message. An assistant's chat is a conversation, not a list of steps.
        prompt_suggestions=identity is None,
    )


def plan_glm(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    """GLM Coding Plan: Claude Code's own plan, pointed at Z.ai by the registry.

    Z.ai ships no CLI; its documentation says to run Anthropic's binary
    against its endpoint, so everything — the control protocol that answers
    permission prompts from the chat, ``--resume``, the MCP tools — is
    inherited rather than re-implemented. Two things differ: the environment
    is ``glm_spawn_env``'s (and its ``None`` refuses the turn instead of
    letting Claude Code answer from, and bill, the wrong vendor), and no
    ``--effort`` is sent, because that flag belongs to Anthropic's endpoint
    (``_GLM_PICKS`` in ``dodaios.workspace.agents``).
    """
    return _plan_claude_code(
        prompt=prompt,
        cwd=cwd,
        model=model,
        effort="",
        permission_mode=permission_mode,
        resume=resume,
        identity=identity,
        env=dodaios_harness.apply_env(_rc._registry_env("glm", dict(os.environ))),
        ladder="glm-cli",
    )


#: Claude Code's switch for its mid-turn "say what you're doing" reminder.
SILENT_TURN_REMINDER_ENV: Final[str] = "CLAUDE_CODE_SILENT_TURN_REMINDER"


#: Claude Code's switch for the tools an agent keeps its own to-do list with.
TODO_TOOLS_ENV: Final[str] = "CLAUDE_CODE_ENABLE_TODO_TOOLS"


def _claude_settings_and_effort(
    effort: str, identity: dodaios_harness.Identity | None, mode: str
) -> tuple[dict[str, Any], str]:
    """Build session ``--settings`` dict and effective ``--effort`` for a Claude Code turn."""
    settings: dict[str, Any] = {}
    if effort == "ultracode":
        # Claude Code's Ultracode is no ``--effort`` value of its own: it is
        # the session-scoped ``ultracode`` setting (standing multi-agent
        # workflow orchestration) on top of ``xhigh`` — the level the CLI's
        # own ``/effort ultracode`` keeps. The CLI ignores the key on a model
        # or account that cannot run workflows.
        settings["ultracode"] = True
        effort = "xhigh"
    if identity is not None and mode == "default":
        # An assistant's Ask is binding: Claude Code reads ask rules before the
        # allow list of any settings file, which would answer for the person. A
        # coding thread has none, there the person's own rules apply as in a terminal.
        settings["permissions"] = {"ask": sorted(_CLAUDE_EDIT_TOOLS | _CLAUDE_SHELL_TOOLS)}
    if identity is not None and not _REMOTE_PLANNING.get():
        # An assistant's own file and shell tools never open the secret store:
        # a hook refuses the call before it runs, in every permission mode
        # (dodaios/credential_broker/vault_guard.py). Skipped during remote
        # planning because hook_settings() embeds local-host executable paths.
        from dodaios.credential_broker.vault_guard import hook_settings

        settings.update(hook_settings())
    return settings, effort


def _plan_claude_code(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None,
    env: dict[str, str],
    thinking_summaries: bool = False,
    tool_summaries: bool = False,
    prompt_suggestions: bool = False,
    ladder: str = "claude-cli",
) -> CliPlan:
    # GLM runs this binary with its own ladder (acceptEdits, no Auto). A thread's own word goes
    # to the CLI as it is, also one the menu does not offer.
    mode = normalize_permission(ladder, permission_mode, source=ladder)
    if tool_summaries:
        # Claude Code then writes a short title after each run of tool calls
        # ("Read a.txt", "Rewrote the parser and ran its tests"), the line a
        # thread shows for that run. Anthropic's endpoint only: GLM's is never
        # asked for the extra summary call.
        env = {**env, "CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES": "true"}
    if identity is None and TODO_TOOLS_ENV not in env:
        # A coding thread: the agent may keep a to-do list for a longer job,
        # and the thread shows it as a checklist. Claude Code gives its list
        # tools (TaskCreate, TaskUpdate, ...) to its newer models only when the
        # host asks for them; older models have them anyway. A person who set
        # the variable themselves keeps their choice.
        env = {**env, TODO_TOOLS_ENV: "true"}
    if identity is not None:
        # An assistant's chat (Jarvis or a society seat): every text is a chat
        # message. Claude Code's own "the user hasn't heard from you, say what
        # you're doing" reminder made the assistant send status messages
        # nobody asked for (seven in one evening, 2026-11-12). The chat shows
        # that it works; the reply style says when to write.
        env = {**env, SILENT_TURN_REMINDER_ENV: "0"}
    prefix = _rc.claude_argv_prefix()
    argv = [
        *prefix,
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        # The control protocol: the user message goes in as NDJSON and a
        # permission prompt comes back as a ``control_request`` line that the
        # chat answers on stdin — so "ask" really asks, here, in the chat.
        "--input-format",
        "stream-json",
        "--permission-prompt-tool",
        "stdio",
        "--permission-mode",
        mode,
    ]
    settings, effort = _claude_settings_and_effort(effort, identity, mode)
    if settings:
        argv += ["--settings", _json_flag_value(prefix, json.dumps(settings))]
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", effort]
    # Without this the stream carries empty thinking blocks and the chat shows
    # no reasoning. The probe ran off the event loop before planning
    # (``warm_claude_capabilities``); an older CLI without the flag skips it.
    # Anthropic's endpoint only — GLM's compatible one is not asked for a
    # thinking setting it never documented.
    from dodaios.claude_auth import claude_cli_thinking_display_known

    if thinking_summaries and claude_cli_thinking_display_known(prefix):
        argv += ["--thinking-display", "summarized"]
    # Mount the assistant's identity file only with its tools. When the server
    # is still starting, the conversation can travel separately over stdin.
    sid_for_mcp = identity.session_id if identity else None
    mcp_config = (
        dodaios_harness.mcp_config_json(sid_for_mcp, remote=True)
        if _REMOTE_PLANNING.get()
        else dodaios_harness.mcp_config_json(sid_for_mcp)
    )
    if mcp_config:
        argv += ["--mcp-config", _json_flag_value(prefix, mcp_config)]
        if identity is not None:
            argv += identity_turn_flags("claude-cli", identity, mode=mode)
        if identity is not None and identity.path is not None:
            argv += ["--append-system-prompt-file", str(identity.path)]
        elif identity is not None:
            argv += ["--append-system-prompt", dodaios_harness.SYSTEM_PREAMBLE]
        else:
            # No assistant identity: a coding thread, which keeps its sub-agents.
            argv += ["--append-system-prompt", dodaios_harness.coding_preamble()]
    from dodaios.agent_chat.thread_sessions import split_fork

    # The planner and replay use the same choice of transcript transport.
    prompt = _identity_message(ladder, prompt, identity, resume, tools=bool(mcp_config))
    from dodaios.agent_chat.thread_moves import teleport_session

    teleport = teleport_session(resume)
    resume_id, fork_source = split_fork(resume)
    sid: str | None
    if teleport:
        # A cloud session comes to this computer: Claude Code checks out its
        # branch here and goes on with its conversation. The id it continues
        # under is the one its first stream line names.
        argv += ["--teleport", teleport]
        sid = None
    elif fork_source:
        # A forked thread's first turn: Claude copies the source conversation
        # under the new id (the one combination that also takes --session-id).
        sid = str(uuid.uuid4())
        argv += ["--resume", fork_source, "--fork-session", "--session-id", sid]
    elif resume_id:
        argv += ["--resume", resume_id]
        sid = resume_id
    else:
        sid = str(uuid.uuid4())
        argv += ["--session-id", sid]
    return CliPlan(
        argv,
        env,
        claude_stream_input(prompt),
        "claude",
        sid,
        keep_stdin=True,
        control_init=claude_control_init(prompt_suggestions=prompt_suggestions),
    )
