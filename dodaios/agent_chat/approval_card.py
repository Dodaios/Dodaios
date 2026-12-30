"""What an approval card shows besides its three answers (display only).

Every approval source ends in ``AgentChatService._ask``: the ToolExecutor
bridge (brain runner and the MCP gateway), the API loop's folder tools, Claude
Code's stdin control protocol and ACP ``session/request_permission`` from
Devin. This module turns the call that asks ``(name, args,
summary)`` into the fields the card reads. Nothing here decides anything: the
decision set (allow / allow_always / deny / cancel / expired) and every policy
stay where they are.

Fields added to the ``approval_required`` payload. All are optional; an older
event has none of them and the card falls back to the tool name and summary.

``source``   ``{kind, app?, verb?}``. ``kind`` is one of :data:`SOURCE_KINDS`;
             ``app`` names the connector or MCP server a ``connector`` call goes
             to, ``verb`` the one-word action it performs there (``send``).
``where``    the folder, site or machine the action runs at: the chat's own
             folder as its name ("workspace"), a path inside it relative.
``where_full`` that folder in full, for the card's details only.
``why``      the agent's own reason, when its runner passes one (Claude's Bash
             ``description``, a Codex ``reason``).
``caution``  ``""`` or one of :data:`CAUTIONS`: an action that cannot be undone,
             one that changes security settings, or one that sends data out of
             the chat.
``detail``   the exact command or request for the card's disclosure: whole, with
             keys, held values and credential fields masked (``redact_request``).
``rule``     what "Always allow" saves (:func:`rule_offer`), or ``None`` when
             the card offers no "Always allow" at all (a plan). ``rule.narrow``
             lists the narrower chat rules this call allows (:func:`narrow_options`):
             only this folder, only this exact command.
``brief``    the summary as the card's one-line outcome shows it: paths inside
             the chat's folder relative to it, the home folder as ``~``
             (:func:`display_paths`). The full path stays in ``detail``.
``hard_limit`` one of ``dodaios.trust.hard_limits.HARD_LIMITS`` when the call
             touches an action no rule may lift; the card offers no "Always".
``preview``  the exact action as structured fields (:mod:`.approval_preview`):
             the mail as it will be sent, the invite, the file and its diff,
             the command and its folder; ``editable`` fields may be changed
             inline before approving.
``checks``   the outbound check's findings (``dodaios.trust.outbound``), each
             ``{code, severity, detail}``, read out as cautions.

``because``  why Dodaios itself asks, where no hard limit says it: ``{code, name?}`` of
             :data:`REASONS`, which the card words in the person's language.

``where`` and ``why`` are shortened the same way.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlparse

from dodaios.core.mcp_names import OPEN_AGENTS_TOOL, own_cli_tool, split_cli_tool_name
from dodaios.core.redact import cap_text, redact_request

log = logging.getLogger(__name__)

SOURCE_KINDS: Final[tuple[str, ...]] = (
    "terminal",
    "files",
    "browser",
    "computer",
    "plan",
    "agent",
    "connector",
    "tool",
)
CAUTIONS: Final[tuple[str, ...]] = ("irreversible", "security", "data_leaves")

#: The findings of ``safety.action_policy`` that no hard limit names and no "Always allow"
#: covers, and an order to a terminal in Bypass (``name``), which one does.
REASONS: Final[tuple[str, ...]] = (
    "safety_records",
    "app_control",
    "disk_access",
    "terminal_in_bypass",
)

#: How a card answers "Always allow" in this chat when no agent rule applies.
#: ``tool``: this tool stops asking in this chat. ``all``: the chat stops asking
#: (its stance becomes auto). ``runtime``: the runtime that asked remembers it.
CHAT_EFFECTS: Final[tuple[str, ...]] = ("tool", "all", "runtime")

_MASK: Final[str] = "••••••"
_DETAIL_CHARS: Final[int] = 4000
_LINE_CHARS: Final[int] = 240

_PLAN_TOOLS: Final[frozenset[str]] = frozenset({"ExitPlanMode", "exit_plan_mode"})
_TERMINAL_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "bash",
        "runcommand",
        "run_command",
        "shell",
        "local_shell",
        "exec",
        "exec_command",
        "execute",
        "terminal",
        "powershell",
        "society_shell",
        "society_sandbox",
    }
)
_FILE_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "write",
        "edit",
        "multiedit",
        "notebookedit",
        "apply_patch",
        "write_file",
        "edit_file",
        "create_file",
        "str_replace",
        "str_replace_editor",
        "delete_file",
        "read",
        "read_file",
    }
)
_COMPUTER_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "click",
        "click-element",
        "type-text",
        "hotkey",
        "scroll",
        "drag",
        "move-mouse",
        "switch-window",
        "open-app",
        "computer",
        "computer_use",
    }
)
_AGENT_TOOLS: Final[frozenset[str]] = frozenset({"task", "agent", "spawn_agent"})

_SECRET_KEY: Final[re.Pattern[str]] = re.compile(
    r"(?i)(pass(word|wd|phrase)?|secret|token|api[_-]?key|apikey"
    r"|(?<![a-z])auth(orization)?(?![a-z])|cookie|credential|private[_-]?key"
    r"|session[_-]?key|(?<![a-z])otp(?![a-z])|pin[_-]?code)"
)

_IRREVERSIBLE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(\brm\s+-|\brm\b\s+\S|\brmdir\b|\bdel\s+/|\bremove-item\b|\brd\s+/s\b"
    r"|\bdrop\s+(table|database|schema)\b|\btruncate\b|\bpush\b[^\n]*\s(-f|--force)\b"
    r"|\breset\s+--hard\b|\bclean\s+-[a-z]*f|\bshred\b|\bmkfs\b|\bformat\s+[a-z]:"
    r"|^(delete|remove|destroy|purge|wipe|trash|uninstall|pay|purchase|buy|transfer)\b)"
)
_SECURITY: Final[re.Pattern[str]] = re.compile(
    r"(?i)(\bchmod\b|\bchown\b|\bicacls\b|\bsudo\b|\brunas\b|set-executionpolicy"
    r"|\breg\s+(add|delete)\b|\bnetsh\b|\bfirewall\b|ssh-keygen|authorized_keys"
    r"|^(grant|revoke|rotate|set_permission|share_access|make_public)\b)"
)
_DATA_LEAVES: Final[re.Pattern[str]] = re.compile(
    r"(?i)(\bgit\s+push\b|\bgh\s+(pr|issue|release)\s+create\b|\bcurl\b[^\n]*\s(-d|--data|-X\s*POST|-F)\b"
    r"|\bscp\b|\bnpm\s+publish\b|\btwine\s+upload\b"
    r"|^(send|post|publish|share|upload|tweet|reply|forward|email|message|comment|invite"
    r"|create_draft_and_send|send_message|send_email)\b)"
)


def describe_call(
    name: str,
    args: dict[str, Any] | None,
    summary: str = "",
    *,
    cwd: str = "",
    rule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The card's display fields for one call. Never raises."""
    try:
        return _describe(name or "", args if isinstance(args, dict) else {}, summary, cwd, rule)
    except Exception:  # noqa: BLE001 — a card without its extras still asks correctly
        log.warning("approval card: could not describe %s", name, exc_info=True)
        return {}


def _describe(
    name: str, args: dict[str, Any], summary: str, cwd: str, rule: dict[str, Any] | None
) -> dict[str, Any]:
    source = source_of(name, args)
    kind = source["kind"]
    command = _command_text(args)
    verb = action_verb(args)
    if kind == "connector" and verb:
        source = {**source, "verb": verb}
    if rule is not None and kind != "plan":
        narrow = narrow_options(kind, args, cwd)
        if narrow:
            rule = {**rule, "narrow": narrow}
    fields: dict[str, Any] = {
        "source": source,
        "where": display_paths(_where(kind, args, cwd), cwd),
        # The card's details name the whole folder; the line above stays short.
        "where_full": _where(kind, args, cwd),
        "why": display_paths(_why(args), cwd),
        "caution": caution_of(kind, command, verb),
        "detail": "" if kind == "plan" else request_detail(args, command),
        "rule": None if kind == "plan" else rule,
        "brief": display_paths(redact_request(summary or ""), cwd)[:_LINE_CHARS],
    }
    if kind == "files" and _creates_files(args, cwd):
        # "Create this file?", not "Change this file?", for a file not there yet.
        fields["creates"] = True
    from .approval_preview import build_preview

    preview = build_preview(name, args, cwd)
    if preview is not None:
        fields["preview"] = preview
    # The trust layer's verdict, for the card to say: a hard limit means no
    # "Always allow" is offered; outbound findings are read out as cautions.
    from dodaios.trust.hooks import before_execute

    trust = before_execute(name, args)
    if trust.hard_limit:
        fields["hard_limit"] = trust.hard_limit
    elif because := _because(own_cli_tool(name) or name, args, cwd):
        fields["because"] = because
    if trust.findings:
        fields["checks"] = [f.to_dict() for f in trust.findings]
    return fields


def _because(tool: str, args: dict[str, Any], cwd: str) -> dict[str, str] | None:
    """The one of :data:`REASONS` this call asks for."""
    from dodaios.agentic_ide.pane_launch import asked_about
    from dodaios.safety.action_policy import tool_call_risk

    try:
        finding = tool_call_risk(tool, args, cwd)
        if finding is not None and finding.category in REASONS:
            return {"code": finding.category}
        names = asked_about(tool, args)
    except (OSError, ValueError) as exc:  # a name no file can have: the card still shows it
        log.debug("approval card: no reason found for %s: %s", tool, type(exc).__name__)
        return None
    return {"code": "terminal_in_bypass", "name": ", ".join(names)} if names else None


def opened_agents(name: str, args: Any, otherwise: str = "") -> str:
    """Who a call would open and for what ("Gemini: Tests for the parser"), else ``otherwise``.

    The person approves an agent and its task, not the name of a tool. Keys are masked before
    the task is cut: half a key has no format left to know it by.
    """
    agents = args.get("agents") if isinstance(args, dict) else None
    if not name.endswith(OPEN_AGENTS_TOOL) or not isinstance(agents, list):
        return otherwise
    rows = []
    for entry in agents:
        if not isinstance(entry, dict):
            continue
        said = {k: " ".join(str(v or "").split()) for k, v in redact_request(entry).items()}
        task = (said.get("title") or said.get("prompt") or "")[:120]
        who = " ".join(filter(None, (said.get("agent"), said.get("model"), said.get("effort"))))
        where = f" ({said['folder']})" if said.get("folder") else ""
        rows.append((f"{who}: {task}" if who else task) + where)
    return "; ".join(rows) or otherwise


def _creates_files(args: dict[str, Any], cwd: str) -> bool:
    """Whether every file the call names is missing, so the call creates it."""
    paths = _call_paths(args)
    if not paths:
        return False
    try:
        return not any(os.path.lexists(resolved_path(path, cwd)) for path in paths)
    except (OSError, ValueError) as exc:
        # Neither the paths nor the error's text, which repeats them: both come from the call.
        log.debug("approval card: could not check whether the files exist: %s", type(exc).__name__)
        return False


# ------------------------------------------------------------ paths as shown

_SEP: Final[str] = r"[\\/]"
_PATH_END: Final[str] = r"(?=[\\/]|$|[\s\"'`)\],;:])"


def _path_pattern(folder: str) -> re.Pattern[str] | None:
    """``folder`` as a regex that accepts either slash (and any case on Windows)."""
    text = folder.strip()
    parts = [p for p in re.split(r"[\\/]+", text) if p]
    if not parts:
        return None
    body = (_SEP + "+").join(re.escape(p) for p in parts)
    lead = _SEP if text[:1] in ("\\", "/") else ""
    flags = re.IGNORECASE if os.name == "nt" or re.match(r"^[A-Za-z]:", text) else 0
    return re.compile(lead + body + _PATH_END, flags)


def _same_folder(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def display_paths(text: str, cwd: str = "", home: str | None = None) -> str:
    """``text`` with paths shortened for the card's visible lines.

    A path inside the chat's folder reads relative to it (``src/app.py``), the
    home folder reads as ``~``. Display only: the stored input, the request
    detail and every policy keep the full path.
    """
    if not text:
        return text
    out = text
    folder = (cwd or "").strip().rstrip("\\/")
    home_dir = (home if home is not None else str(Path.home())).strip().rstrip("\\/")
    if len(folder) > 3 and not (home_dir and _same_folder(folder, home_dir)):
        inside = _path_pattern(folder)
        if inside is not None:
            # "<cwd>/src/x" -> "src/x"; the folder alone reads as its own name
            # ("workspace"), never as the long path the agent happens to live at.
            out = re.sub(inside.pattern + _SEP + r"+(?=\S)", "", out, flags=inside.flags)
            name = re.split(r"[\\/]", folder)[-1]
            if name:
                out = inside.sub(lambda _m: name, out)
    if len(home_dir) > 3:
        at_home = _path_pattern(home_dir)
        if at_home is not None:
            out = at_home.sub("~", out)
    return out


#: The argument names a file tool passes its path in.
_PATH_KEYS: Final[tuple[str, ...]] = (
    "file_path",
    "path",
    "filePath",
    "notebook_path",
    "target_file",
    "destination",
    "dest",
    "dst",
    "to_path",
    "new_path",
    "output_path",
    "destination_path",
    "dest_path",
    "source",
    "src",
    "from_path",
    "old_path",
    "source_path",
)
_NARROW_COMMAND_CHARS: Final[int] = 400


def _call_paths(args: dict[str, Any]) -> list[str]:
    # A runtime's permission request nests the tool's own arguments
    # ({"tool": "write_file", "arguments": {"path": ...}}).
    nested = args.get("arguments")
    pool = [args, nested] if isinstance(nested, dict) else [args]
    return [
        v.strip()
        for part in pool
        for k in _PATH_KEYS
        if isinstance(v := part.get(k), str) and v.strip()
    ]


def resolved_path(path: str, cwd: str = "") -> str:
    """Where a file tool ends up for ``path``: ``~`` and links first, then ``..``.

    The order is the tool's own (``tools.resolve_path``). Folding ``link/..``
    before the link is followed names another folder. A path of another
    operating system is only tidied.
    """
    raw = os.path.join(cwd, os.path.expanduser(path))  # Windows: ``/x`` is on the drive of ``cwd``
    try:
        return os.path.realpath(raw) if os.path.isabs(raw) else os.path.normpath(raw)
    except ValueError:  # a name no file can have (a NUL byte): the card still shows it
        return os.path.normpath(raw)


def _holds_home(folder: str, home: str | None = None) -> bool:
    """Whether ``folder`` is the home folder or one above it: far too wide to
    read as "only this folder"."""
    home_dir = home if home is not None else str(Path.home())
    if not home_dir:
        return False
    root = os.path.normcase(os.path.normpath(folder))
    try:
        return os.path.commonpath([root, os.path.normcase(resolved_path(home_dir))]) == root
    except ValueError:  # another drive
        return False


def narrow_options(
    kind: str, args: dict[str, Any], cwd: str = "", home: str | None = None
) -> list[dict[str, str]]:
    """The narrower chat rules a card may save for this call.

    ``folder``: this tool, for files inside the folder of the path it touches
    (never the home folder itself or one above it).
    ``command``: this exact command, nothing else. ``value`` is what a later
    call is matched against; ``label`` is how the card shows it. A folder is
    kept as the place it is now: a link put in its way later is another folder.
    """
    out: list[dict[str, str]] = []
    if kind == "files":
        paths = _call_paths(args)
        if paths:
            folder = os.path.dirname(resolved_path(paths[0], cwd))
            if folder and folder != os.path.dirname(folder) and not _holds_home(folder, home):
                shown = display_paths(folder, resolved_path(cwd) if cwd else "", home)
                out.append({"kind": "folder", "value": folder, "label": shown[:_LINE_CHARS]})
    elif kind == "terminal":
        command = exact_command(args, cwd)
        # A masked command (the stored event of an answered card) matches no later call.
        if command and len(command) <= _NARROW_COMMAND_CHARS and "<redacted:" not in command:
            label = display_paths(redact_request(command), cwd)[:_LINE_CHARS]
            out.append({"kind": "command", "value": command, "label": label})
    return out


#: Arguments that make a shell call run somewhere else than the chat's folder.
_FOLDER_KEYS: Final[tuple[str, ...]] = ("cwd", "workdir", "working_dir", "working_directory")
#: Arguments that change nothing about what a shell call does. Any other one
#: (an environment, no sandbox, another host) makes it more than its command.
_PLAIN_SHELL_KEYS: Final[frozenset[str]] = frozenset(
    {"command", "cmd", "expect", "timeout", "timeout_s", "timeout_ms"}
    | {"description", "reason", "justification", "explanation"}  # said on the card (``_why``)
    | {"background", "run_in_background", "yieldMs", "pty", *_FOLDER_KEYS}
)
#: Switches that say nothing while they are off. Any other one that is off may
#: be a protection the call goes without ("sandbox": false).
_PLAIN_WHEN_OFF: Final[frozenset[str]] = frozenset(
    {"dangerouslyDisableSandbox", "elevated", "with_escalated_permissions"}
    | {"is_background", "notify_on_complete", "tty", "login"}
)


def folder_of(args: dict[str, Any], cwd: str) -> Any:
    """The folder a shell call runs in."""
    return next((args[key] for key in _FOLDER_KEYS if args.get(key)), cwd)


def more_than_the_command(args: dict[str, Any]) -> dict[str, Any]:
    """What a shell call sets besides its command, folder and time limit."""
    return {
        key: value
        for key, value in args.items()
        if (value or (value is False and key not in _PLAIN_WHEN_OFF))
        and key not in _PLAIN_SHELL_KEYS
        and (key, value) != ("action", "run")  # how ``society_sandbox`` is told to run it
    }


def exact_command(args: dict[str, Any], cwd: str = "") -> str:
    """The command a narrow rule stands for, or "" when the call is more than that.

    One that runs in another folder than ``cwd`` says so (``cd /work/web && npm test``).
    """
    if more_than_the_command(args):
        return ""
    folders = [args[key] for key in _FOLDER_KEYS if args.get(key)]
    if len(folders) > 1 or not all(isinstance(folder, str) for folder in folders):
        return ""
    raw = args.get("command") if "command" in args else args.get("cmd")
    text = shlex.join(str(part) for part in raw) if isinstance(raw, list) else _command_text(args)
    command = _one_blank_between_words(text.strip())
    folder = resolved_path(folders[0], cwd) if folders else ""
    if not command or not folder or (cwd and _same_folder(folder, resolved_path(cwd))):
        return command
    return f"cd {shlex.quote(folder)} && {command}"


def _one_blank_between_words(command: str) -> str:
    """Runs of blanks between words read as one; inside quotes they are the argument.

    Where it is not plain what is quoted, the text counts as it is.
    """
    parts = re.split(r"('[^']*'|\"[^\"]*\")", command)
    if re.search(r"[\\\n\r`{]", command) or re.search("['\"]", "".join(parts[::2])):
        return command
    parts[::2] = [re.sub(r"[ \t]+", " ", part) for part in parts[::2]]
    return "".join(parts)


def narrow_tool(name: str) -> str:
    """The tool name a narrow chat rule is saved under and matched against."""
    return own_cli_tool(name) or name


def narrow_matches(rule: dict[str, str], name: str, args: dict[str, Any], cwd: str = "") -> bool:
    """Whether a saved narrow chat rule covers this call (same tool, same reach)."""
    if str(rule.get("tool") or "").lower() != narrow_tool(name).lower():
        return False
    value = str(rule.get("value") or "")
    if not value:
        return False
    if rule.get("kind") == "command":
        return exact_command(args, cwd) == value
    if rule.get("kind") == "folder":
        paths = _call_paths(args)
        if not paths:
            return False
        # The rule names the folder as it was when it was saved: not resolved
        # again, or it would follow a link that replaced the folder since.
        root = os.path.normcase(os.path.normpath(value))
        for path in paths:
            full = os.path.normcase(resolved_path(path, cwd))
            try:
                if os.path.commonpath([root, full]) != root:
                    return False
            except ValueError:  # another drive
                return False
        return True
    return False


def source_of(name: str, args: dict[str, Any]) -> dict[str, str]:
    """``{kind, app?}``: what is asking, as the card's source chip shows it."""
    own = own_cli_tool(name)
    other = None if own is not None else split_cli_tool_name(name)
    bare = own or (other[1] if other else name)
    low = bare.lower()
    if bare in _PLAN_TOOLS:
        return {"kind": "plan"}
    if low in _TERMINAL_TOOLS or (low.endswith("shell") and "command" in args):
        return {"kind": "terminal"}
    if low in _FILE_TOOLS:
        return {"kind": "files"}
    if "browser" in low or low in {"webfetch", "web_fetch", "navigate", "fetch"}:
        return {"kind": "browser"}
    if low in _COMPUTER_TOOLS:
        return {"kind": "computer"}
    if low in _AGENT_TOOLS:
        return {"kind": "agent"}
    if other is not None:
        # Another MCP server's tool: that server is the connector asking.
        return {"kind": "connector", "app": app_label(other[0])}
    if own is not None or _looks_like_connector(bare):
        return {"kind": "connector", "app": app_label(bare)}
    if isinstance(args.get("command"), (str, list)) and not args.get("action"):
        return {"kind": "terminal"}
    if isinstance(args.get("file_path"), str):
        return {"kind": "files"}
    return {"kind": "tool", "app": bare[:60]}


def _looks_like_connector(bare: str) -> bool:
    """A plugin/API tool name (``gmail``, ``google_calendar``, ``api_notion``)."""
    return bool(re.fullmatch(r"[a-z][a-z0-9_]*(-[a-z0-9]+)*", bare)) and bare.lower() not in {
        "read",
        "grep",
        "glob",
        "ls",
        "list",
        "search",
    }


_APP_WORDS: Final[dict[str, str]] = {"github": "GitHub", "gitlab": "GitLab", "api": ""}


def app_label(raw: str) -> str:
    """``google_calendar`` -> ``Google Calendar``; a label stays as it is."""
    text = (raw or "").strip()
    if not text:
        return ""
    if any(ch.isupper() for ch in text) or " " in text:
        return text[:60]
    words = [w for w in re.split(r"[_\-.]+", text) if w]
    shown = [_APP_WORDS.get(w, w[:1].upper() + w[1:]) for w in words]
    return " ".join(w for w in shown if w)[:60] or text[:60]


def action_verb(args: dict[str, Any]) -> str:
    """The one-word action a mixed tool performs (``gmail``: ``send``), else ``""``.

    Stricter than the gate's own verb reading on purpose: only a single word is
    a verb a person can read in a rule. A shell command is never one.
    """
    for key in ("action", "operation", "method", "mode"):
        raw = args.get(key)
        if isinstance(raw, str):
            word = raw.strip().lower()
            if re.fullmatch(r"[a-z][a-z0-9_.-]{0,39}", word):
                return word
    return ""


def _command_text(args: dict[str, Any]) -> str:
    raw = args.get("command") if "command" in args else args.get("cmd")
    if isinstance(raw, list):
        return " ".join(str(part) for part in raw)
    return raw if isinstance(raw, str) else ""


def caution_of(kind: str, command: str, verb: str) -> str:
    """The caution caption a card wears, from what the call does."""
    for text in (command, verb):
        if not text:
            continue
        if _IRREVERSIBLE.search(text):
            return "irreversible"
        if _SECURITY.search(text):
            return "security"
        if _DATA_LEAVES.search(text):
            return "data_leaves"
    return ""


def _where(kind: str, args: dict[str, Any], cwd: str) -> str:
    if kind in ("terminal", "files"):
        folder = folder_of(args, cwd)
        return str(folder)[:_LINE_CHARS] if isinstance(folder, str) else ""
    if kind == "browser":
        url = args.get("url") or args.get("href")
        if isinstance(url, str) and url.strip():
            host = urlparse(url.strip()).hostname
            return (host or "")[:_LINE_CHARS]
    return ""


def _why(args: dict[str, Any]) -> str:
    for key in ("description", "reason", "justification", "explanation"):
        raw = args.get(key)
        if isinstance(raw, str) and raw.strip():
            line = " ".join(raw.split())
            return redact_request(line)[:_LINE_CHARS]
    return ""


def mask_secrets(value: Any, _depth: int = 0) -> Any:
    """``value`` with every secret-named field masked, recursively."""
    if _depth > 8:
        return redact_request(value)
    if isinstance(value, dict):
        return {
            str(k): (
                _MASK
                if _SECRET_KEY.search(str(k)) and isinstance(v, str) and v.strip()
                else mask_secrets(v, _depth + 1)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [mask_secrets(v, _depth + 1) for v in value]
    return redact_request(value)


def request_detail(args: dict[str, Any], command: str = "") -> str:
    """The exact command or request, secrets masked, for the card's disclosure.

    One too long for the card ends with a note of how much is missing.
    """
    if command:
        return cap_text(redact_request(command), _DETAIL_CHARS)
    if not args:
        return ""
    masked = mask_secrets(args)
    try:
        text = json.dumps(
            masked, ensure_ascii=False, indent=2, default=lambda item: redact_request(str(item))
        )
    except (TypeError, ValueError):  # unserialisable args still show, as their plain repr
        text = redact_request(str(masked))
    return cap_text(text, _DETAIL_CHARS)


def rule_offer(
    surface: str, name: str, args: dict[str, Any], agent_rule: dict[str, Any] | None
) -> dict[str, Any]:
    """What "Always allow" saves on this card.

    ``scopes`` lists where a rule can live: ``agent`` (the society agent's own
    approval rules, persistent) and ``chat`` (this conversation). ``chat``
    names what a chat-wide "always" does on this surface (:data:`CHAT_EFFECTS`).
    A society agent's own tool carries ``app``, ``verb``, ``pattern`` and
    ``broad`` (the pattern for every action of that app).
    """
    if surface == "society" and agent_rule:
        return {"scopes": ["agent", "chat"], "chat": "tool", **agent_rule}
    bare = own_cli_tool(name) or name
    if surface == "jarvis":
        return {"scopes": ["chat"], "chat": "tool", "app": app_label(bare)}
    if surface == "society":
        # A runtime's own tool: its "always" is the runtime's to remember.
        return {"scopes": [], "chat": "runtime"}
    return {"scopes": ["chat"], "chat": "all"}


__all__ = [
    "CAUTIONS",
    "CHAT_EFFECTS",
    "REASONS",
    "SOURCE_KINDS",
    "action_verb",
    "app_label",
    "caution_of",
    "describe_call",
    "display_paths",
    "exact_command",
    "mask_secrets",
    "narrow_matches",
    "narrow_options",
    "narrow_tool",
    "opened_agents",
    "request_detail",
    "resolved_path",
    "rule_offer",
    "source_of",
]
