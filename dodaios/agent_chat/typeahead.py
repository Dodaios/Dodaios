"""What the composer offers when a person types ``/``, ``@`` or ``$``.

In a coding thread the IDE owns the dollar menu. Slash lists both commands
and skills of the current runner. A runner whose skill references need a
different prefix gets that spelling at dispatch. Other chat surfaces retain
the runner's native triggers.

A Claude Code seat reads its user-level definitions from the account's
config dir (``CLAUDE_CONFIG_DIR``, the same seat the turn is spawned on —
never the maintainer's ``~/.claude``); a Codex seat from ``CODEX_HOME``.
Claude Code's "/" list is asked from the CLI (``cli_commands``): its
built-ins, skills and plugin commands, exactly the ones it accepts in a
thread. The disk list stands in only while the CLI cannot answer.
Project-level definitions come from the chat's folder, and both the
``.claude`` tree and its tool-neutral twin ``.agents`` are read because a
checkout may carry only one of them.

The Jarvis surface's ``/`` is its own skill registry; the brain runner turns
a leading ``/slug`` into a noted trigger (``runner_brain._note_skill_trigger``),
so the pick here is honoured the same way a spoken trigger phrase is.

Cross-platform: ``os.scandir`` + ``pathlib`` only, paths reported POSIX-style
relative to the folder, nothing OS-specific. The file walk is bounded (depth,
entry count, wall time) and cached for a few seconds per folder, so a
keystroke never re-reads a large checkout.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Final

from dodaios.agent_chat.typeahead_matching import Suggestion as Suggestion
from dodaios.agent_chat.typeahead_matching import filter_definitions as _filter_definitions

log = logging.getLogger(__name__)

SLASH: Final[str] = "/"
MENTION: Final[str] = "@"
SKILL_REF: Final[str] = "$"

#: runner id -> the trigger characters that seat honours (see module doc).
TRIGGERS_BY_RUNNER: Final[dict[str, tuple[str, ...]]] = {
    "claude-cli": (SLASH, MENTION),
    # Claude Code under Z.ai's endpoint: the same commands and agents.
    "glm-cli": (SLASH, MENTION),
    "codex-cli": (SLASH, MENTION, SKILL_REF),
    "agy-cli": (SLASH, MENTION),
    "grok-cli": (SLASH, MENTION),
    "opencode-cli": (SLASH, MENTION),
    "kimi-cli": (SLASH, MENTION),
    "cursor-cli": (SLASH, MENTION),
    "devin-cli": (SLASH, MENTION),
    "devin-cloud-cli": (SLASH, MENTION),
    "dsh-cli": (SLASH,),
    "custom-cli": (),
    "api": (MENTION,),
    "brain": (SLASH,),
}

#: The runners that read Claude Code's ``.claude/agents`` — Claude Code, and
#: the launch profile that IS Claude Code (GLM Coding Plan).
_CLAUDE_SHAPED: Final[frozenset[str]] = frozenset({"claude-cli", "glm-cli"})

#: Group ids the composer turns into headings (i18n keys ``agent_chat.typeahead_group_*``).
GROUP_PROJECT: Final[str] = "project"
GROUP_ACCOUNT: Final[str] = "account"
GROUP_PLUGINS: Final[str] = "plugins"
GROUP_JARVIS: Final[str] = "jarvis"
GROUP_AGENTS: Final[str] = "agents"
#: The user's own agents (the society roster) — not a CLI's subagents.
GROUP_TEAMMATES: Final[str] = "teammates"
GROUP_FILES: Final[str] = "files"
#: Commands the CLI itself reported (built-ins included), not read from disk.
GROUP_CLI: Final[str] = "cli"

#: Hidden directories that still hold things worth offering under ``@``.
_VISIBLE_DOT_DIRS: Final[frozenset[str]] = frozenset({".claude", ".agents", ".codex", ".github"})
_MAX_WALK_ENTRIES: Final[int] = 25000
_MAX_WALK_DEPTH: Final[int] = 12
_MAX_WALK_SECONDS: Final[float] = 2.5
_WALK_TTL_S: Final[float] = 20.0
_GIT_TIMEOUT_S: Final[float] = 5.0
#: Inside a visible dot dir, the sub-trees that are caches or other checkouts,
#: never something to mention (``.claude/worktrees`` holds whole repos).
_SKIP_UNDER_DOT_DIRS: Final[frozenset[str]] = frozenset(
    {"worktrees", "cache", "projects", "plugins", "shell-snapshots", "sessions"}
)
_MAX_CACHED_FOLDERS: Final[int] = 8
_MAX_DEFINITIONS: Final[int] = 400
_DESCRIPTION_CHARS: Final[int] = 160
_FRONTMATTER_BYTES: Final[int] = 8192


#: surface -> the trigger characters that surface honours, whatever runner it
#: sits on. A society agent runs on the brain runner (``/`` only by default),
#: but its chat completes teammates and capabilities with ``@`` as well.
TRIGGERS_BY_SURFACE: Final[dict[str, tuple[str, ...]]] = {
    "society": (SLASH, MENTION),
    # The front page's Jarvis chat: ``@`` names the user's agents here, and
    # the composer adds the connected plugins and tools from the same catalog
    # its Add menu reads (``/api/agent-chat/tools``), whatever seat answers.
    "jarvis": (MENTION,),
}

#: The society's lead is Jarvis itself — the front page never offers it.
_LEAD_AGENT_ID: Final[str] = "jarvis"


def triggers_for(runner: str, surface: str = "") -> tuple[str, ...]:
    """The trigger characters a seat honours; unknown runners get none.

    A surface may honour more than its runner does (see
    ``TRIGGERS_BY_SURFACE``). Coding threads handle dollar actions locally.
    """
    own = TRIGGERS_BY_RUNNER.get(runner, ())
    if surface == "agent":
        return tuple(trigger for trigger in own if trigger != SKILL_REF)
    extra = TRIGGERS_BY_SURFACE.get(surface, ())
    if not extra:
        return own
    return tuple(dict.fromkeys((*own, *extra)))


def suggest(
    *,
    runner: str,
    cwd: str | Path | None,
    trigger: str,
    query: str = "",
    limit: int = 40,
    surface: str = "",
    agent_id: str = "",
    include_ignored: bool = False,
) -> dict[str, Any]:
    """The list for one trigger on one seat, filtered by ``query``.

    Returns ``{"trigger", "items", "truncated"}``; a trigger the seat does not
    honour yields an empty list rather than an error, so a stale picker on a
    changed seat degrades to "nothing here".
    """
    if trigger not in triggers_for(runner, surface):
        return {"trigger": trigger, "items": [], "truncated": False}
    folder = Path(cwd).expanduser() if cwd else None
    q = (query or "").strip()
    society = surface == "society"
    rows: list[Suggestion]
    if trigger == SLASH:
        if runner == "brain":
            rows = jarvis_skills()
        elif runner in _CLAUDE_SHAPED:
            rows = cli_commands(runner, folder)
            if surface == "agent":
                # Print mode has no ``/btw``; Dodaios answers it (``aside``).
                # ``/clear`` and ``/handover`` are thread-owned across all CLIs.
                from dodaios.agent_chat import aside, thread_clear, thread_commands

                rows = [
                    thread_clear.suggestion() if r.value == thread_clear.COMMAND else r
                    for r in rows
                ]
                handover_row = thread_commands.handover_suggestion()
                rows = [
                    aside.suggestion(),
                    handover_row,
                    *[r for r in rows if r.value not in {aside.COMMAND, handover_row.value}],
                ]
                if runner == "claude-cli" and not any(
                    r.value in ("ultracode", "effort ultracode") for r in rows
                ):
                    rows.append(Suggestion(
                        value="effort ultracode", label="ultracode", kind="command",
                        group=GROUP_CLI, aliases=("ultracode",),
                    ))
        else:
            rows = _provider_slash(runner, folder, surface=surface)
        if society:
            # The agent's OWN learned skills come first: they are the ones it
            # can run with society_run_skill.
            rows = learned_skills(agent_id) + rows
        rows = _filter_definitions(rows, q)
    elif trigger == SKILL_REF:
        rows = _filter_definitions(codex_skills(folder), q)
    elif society:
        # Teammates and connected capabilities — never the folder's files: an
        # agent works in its own workspace and reaches tools by name.
        rows = _filter_definitions(teammates(agent_id) + connected_capabilities(), q)
    elif surface == "jarvis":
        # The Jarvis chat's folder is a scratch workspace, not a project, so
        # its files are never what "@" means there. The agents are; the
        # composer merges the plugin catalog in beside them.
        rows = _filter_definitions(teammates(_LEAD_AGENT_ID), q)
    else:
        if runner in _CLAUDE_SHAPED:
            rows = claude_agents(folder)
        elif runner == "grok-cli":
            rows = grok_agents(folder)
        else:
            rows = []
        rows = _filter_definitions(rows, q) if q else rows
        rows = rows + file_suggestions(folder, q, limit=limit, include_ignored=include_ignored)
    truncated = len(rows) > limit
    return {
        "trigger": trigger,
        "items": [r.to_dict() for r in rows[:limit]],
        "truncated": truncated,
    }


# ----------------------------------------------------------------- society


def _society_runtime() -> Any:
    """The society runtime, or ``None`` on a stripped install (lazy, AP-26)."""
    from dodaios.society.runtime import current_runtime

    return current_runtime()


def teammates(agent_id: str) -> list[Suggestion]:
    """The other active agents — who this one can address with ``@``."""
    try:
        rt = _society_runtime()
        if rt is None:
            return []
        rows = rt.roster.snapshot()
    except Exception:  # noqa: BLE001 — a composer must never 500 on a missing society
        log.warning("typeahead: the roster could not be listed", exc_info=True)
        return []
    from dodaios.society.display_name import display_name

    out: list[Suggestion] = []
    for agent in rows:
        if agent.agent_id == agent_id or str(agent.state) != "active":
            continue
        name = display_name(agent)
        out.append(
            Suggestion(
                # "X Marketing" would end the @token at its space.
                value=re.sub(r"\s+", "-", name.strip()),
                label=name,
                hint=agent.title,
                kind="agent",
                group=GROUP_TEAMMATES,
            )
        )
    return out


def connected_capabilities() -> list[Suggestion]:
    """Every connected plugin, CLI, MCP tool and skill, by capability id."""
    try:
        rt = _society_runtime()
        if rt is None:
            return []
        catalog = rt.catalog()
    except Exception:  # noqa: BLE001 — same: an empty list, never an error
        log.warning("typeahead: the capability catalog is unavailable", exc_info=True)
        return []
    return [
        Suggestion(
            value=row.id,
            label=row.label,
            hint=row.one_liner,
            kind="capability",
            group=GROUP_PLUGINS,
        )
        for row in catalog
        if row.connected
    ]


def learned_skills(agent_id: str) -> list[Suggestion]:
    """The agent's own learned skills (``society_run_skill`` runs one)."""
    if not agent_id:
        return []
    try:
        rt = _society_runtime()
        if rt is None:
            return []
        rows = rt.skills_for(agent_id).summaries()
    except Exception:  # noqa: BLE001 — a broken registry costs the rows, not the composer
        log.warning("typeahead: learned skills unavailable for %s", agent_id, exc_info=True)
        return []
    return [
        Suggestion(
            value=str(row.get("slug", "")),
            label=str(row.get("name") or row.get("slug", "")),
            hint=str(row.get("description", "")),
            kind="skill",
            group=GROUP_AGENTS,
        )
        for row in rows
        if row.get("slug")
    ]


# ------------------------------------------------------------- definitions


def _frontmatter(path: Path) -> dict[str, str]:
    """``name`` and ``description`` from a Markdown file's YAML frontmatter.

    A deliberately small reader — the two scalar keys, quoted or bare, plus
    the folded/literal block forms (``>`` / ``|``) collapsed to one line — so
    no YAML dependency sits on this path and a malformed file costs nothing
    but its description.
    """
    try:
        with path.open("rb") as fh:
            head = fh.read(_FRONTMATTER_BYTES).decode("utf-8", errors="replace")
    except OSError:  # unreadable file: the row keeps its name and loses its description
        return {}
    if not head.startswith("---"):
        return {}
    end = head.find("\n---", 3)
    block = head[3:end] if end != -1 else head[3:]
    out: dict[str, str] = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(name|description)\s*:\s*(.*)$", lines[i])
        i += 1
        if not m:
            continue
        key, raw = m.group(1), m.group(2).strip()
        if raw in (">", "|", ">-", "|-"):
            parts: list[str] = []
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                if lines[i].strip():
                    parts.append(lines[i].strip())
                i += 1
            raw = " ".join(parts)
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
            raw = raw[1:-1]
        out[key] = raw.strip()
    return out


def _short(text: str) -> str:
    text = " ".join((text or "").split())
    if len(text) <= _DESCRIPTION_CHARS:
        return text
    return text[: _DESCRIPTION_CHARS - 1].rstrip() + "…"


def _hidden(name: str) -> bool:
    return name.startswith(".") or name.startswith("_")


def _skill_dirs(base: Path, *, depth: int = 2) -> list[tuple[str, Path]]:
    """``(name, SKILL.md)`` for every skill folder under ``base``, up to ``depth`` levels.

    A skill is a folder holding a ``SKILL.md``; both Claude Code and Codex
    also accept them one level deeper (a category folder), which is what the
    second level covers.
    """
    found: list[tuple[str, Path]] = []
    if not base.is_dir():
        return found
    queue: deque[tuple[Path, int]] = deque([(base, 0)])
    while queue and len(found) < _MAX_DEFINITIONS:
        current, level = queue.popleft()
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:  # a folder that cannot be listed contributes no skills
            continue
        for entry in entries:
            if _hidden(entry.name):
                continue
            try:
                # follow_symlinks on purpose: account dirs symlink their skills.
                if not entry.is_dir(follow_symlinks=True):
                    continue
            except OSError:  # an entry that vanished mid-scan is not a skill
                continue
            skill_md = Path(entry.path) / "SKILL.md"
            if skill_md.is_file():
                found.append((entry.name, skill_md))
            elif level + 1 < depth:
                queue.append((Path(entry.path), level + 1))
    return found


def _command_files(base: Path) -> list[tuple[str, Path]]:
    """``(name, file)`` for every ``*.md`` under ``base`` — nested ones keep their stem."""
    found: list[tuple[str, Path]] = []
    if not base.is_dir():
        return found
    queue: deque[tuple[Path, int]] = deque([(base, 0)])
    while queue and len(found) < _MAX_DEFINITIONS:
        current, level = queue.popleft()
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:  # a folder that cannot be listed contributes no commands
            continue
        for entry in entries:
            if _hidden(entry.name):
                continue
            try:
                if entry.is_dir(follow_symlinks=True):
                    if level < 2:
                        queue.append((Path(entry.path), level + 1))
                    continue
                if not entry.is_file(follow_symlinks=True):
                    continue
            except OSError:  # an entry that vanished mid-scan is not a command
                continue
            if entry.name.lower().endswith(".md") and entry.name.upper() != "README.MD":
                found.append((entry.name[:-3], Path(entry.path)))
    return found


def _definition_rows(
    pairs: list[tuple[str, Path]],
    *,
    kind: str,
    group: str,
    prefix: str = "",
    seen: set[str],
) -> list[Suggestion]:
    rows: list[Suggestion] = []
    for name, path in pairs:
        value = f"{prefix}{name}"
        if value in seen:
            continue
        seen.add(value)
        meta = _frontmatter(path)
        rows.append(
            Suggestion(
                value=value,
                label=value,
                hint=_short(meta.get("description", "")),
                kind=kind,
                group=group,
            )
        )
    return rows


def _project_roots(folder: Path | None) -> list[Path]:
    """The ``.claude`` tree and its ``.agents`` twin inside the chat's folder."""
    if folder is None:
        return []
    return [folder / ".claude", folder / ".agents"]


def claude_config_dir() -> Path:
    """The Claude Code seat's config dir — the account the chat spawns on."""
    try:
        from dodaios.agent_chat.runner_cli import _account_env

        raw = _account_env("claude").get("CLAUDE_CONFIG_DIR", "").strip()
    except Exception:  # noqa: BLE001 — no account layer: the CLI's own default
        log.debug("typeahead: claude account env unavailable", exc_info=True)
        raw = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".claude"


def codex_home() -> Path:
    """The Codex seat's home — ``CODEX_HOME`` of the account, else ``~/.codex``."""
    try:
        from dodaios.agent_chat.runner_cli import _account_env

        raw = _account_env("codex").get("CODEX_HOME", "").strip()
    except Exception:  # noqa: BLE001 — no account layer: the CLI's own default
        log.debug("typeahead: codex account env unavailable", exc_info=True)
        raw = os.environ.get("CODEX_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".codex"


def _installed_plugins(config_dir: Path) -> list[tuple[str, Path]]:
    """``(plugin, install_path)`` for every plugin Claude Code has installed AND enabled.

    ``plugins/installed_plugins.json`` (v2) maps ``name@marketplace`` to its
    install records; the user-scoped record wins, else the first whose path
    still exists. ``settings.json``'s ``enabledPlugins`` may switch one off.
    """
    manifest = config_dir / "plugins" / "installed_plugins.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no manifest, or a broken one: no plugins — not an error
        return []
    enabled: dict[str, Any] = {}
    try:
        settings = json.loads((config_dir / "settings.json").read_text(encoding="utf-8"))
        if isinstance(settings, dict) and isinstance(settings.get("enabledPlugins"), dict):
            enabled = settings["enabledPlugins"]
    except (OSError, ValueError):  # no settings file: every installed plugin counts as enabled
        pass
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return []
    out: list[tuple[str, Path]] = []
    for key, records in sorted(plugins.items()):
        if enabled.get(key) is False:
            continue
        name = str(key).split("@", 1)[0]
        if not name:
            continue
        candidates = records if isinstance(records, list) else [records]
        chosen: Path | None = None
        for rec in sorted(
            (r for r in candidates if isinstance(r, dict)),
            key=lambda r: 0 if r.get("scope") == "user" else 1,
        ):
            path = Path(str(rec.get("installPath") or "")).expanduser()
            if rec.get("installPath") and path.is_dir():
                chosen = path
                break
        if chosen is not None:
            out.append((name, chosen))
    return out


# ------------------------------------------------- commands the CLI reports
#
# Claude Code lists every slash command it accepts (built-ins such as ``/goal``
# and ``/compact``, skills, plugin commands): in the answer to the control
# handshake, in the ``system/init`` event of each turn, and again whenever the
# set changes mid-session. That list IS the thread's "/" list, the same one the
# CLI shows in a terminal. A turn hands its list here as it runs; a thread that
# has not run one yet asks the CLI directly (``_ask_cli``, about a second, no
# model call). Nothing is invented: when the CLI cannot answer, the list is what
# the disk shows.


@dataclass(frozen=True, slots=True)
class _CliCommand:
    name: str
    description: str = ""
    argument_hint: str = ""
    aliases: tuple[str, ...] = ()


#: (runner, folder) -> the CLI's commands by name, in the order it reported them.
_CLI_REPORTED: dict[tuple[str, str], dict[str, _CliCommand]] = {}
#: (runner, folder) -> when the CLI last answered (or failed to), monotonic.
_CLI_ASKED: dict[tuple[str, str], float] = {}
_CLI_ASK_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_CLI_ASK_GUARD: Final[threading.Lock] = threading.Lock()
#: A reported list stands this long before the CLI is asked again.
_CLI_LIST_TTL_S: Final[float] = 300.0
#: A CLI that did not answer is left alone this long, so a keystroke never waits twice.
_CLI_RETRY_S: Final[float] = 30.0
_COMMAND_NAME: Final[re.Pattern[str]] = re.compile(r"[\w][\w:.\-]*")
#: Commands the CLI lists for its own plumbing; its terminal does not show them either.
_INTERNAL_PREFIX: Final[str] = "__"
#: Prompts an MCP server offers. The probe starts no server, so only a turn reports them.
_MCP_PREFIX: Final[str] = "mcp__"


def _folder_key(folder: str | Path | None) -> str:
    return os.path.normcase(str(folder)) if folder else ""


def _parse_cli_commands(commands: Any) -> tuple[dict[str, _CliCommand], bool]:
    """The reported entries by name, and whether the report carried details."""
    found: dict[str, _CliCommand] = {}
    detailed = False
    for entry in commands if isinstance(commands, (list, tuple)) else []:
        if isinstance(entry, str):
            name, row = entry, None
        elif isinstance(entry, dict):
            name, row = str(entry.get("name") or ""), entry
        else:
            continue
        name = name.strip().lstrip(SLASH)
        if not name or not _COMMAND_NAME.fullmatch(name):
            continue
        if row is None:
            found[name] = _CliCommand(name)
            continue
        detailed = True
        raw_aliases = row.get("aliases")
        aliases = tuple(
            alias.strip().lstrip(SLASH)
            for alias in (raw_aliases if isinstance(raw_aliases, (list, tuple)) else [])
            if isinstance(alias, str) and _COMMAND_NAME.fullmatch(alias.strip().lstrip(SLASH))
        )
        found[name] = _CliCommand(
            name,
            str(row.get("description") or "").strip(),
            str(row.get("argumentHint") or "").strip(),
            aliases,
        )
    return found, detailed


def remember_cli_commands(
    runner: str, folder: str | Path | None, commands: Any, *, from_probe: bool = False
) -> None:
    """Keep the list a CLI reported: names, or ``{name, description, ...}`` dicts.

    Every report is the CLI's whole list, so it replaces the one before it. Two
    things survive a replacement: the details of a command a names-only report
    (``system/init``) repeats, and, after a probe, the MCP prompts a turn
    reported, because the probe starts no MCP server and cannot see them.
    """
    found, detailed = _parse_cli_commands(commands)
    if not found:
        return
    key = (runner, _folder_key(folder))
    before = _CLI_REPORTED.get(key, {})
    if not detailed:
        found = {name: before.get(name, row) for name, row in found.items()}
    if from_probe:
        for name, row in before.items():
            if name.startswith(_MCP_PREFIX):
                found.setdefault(name, row)
    _CLI_REPORTED[key] = found
    if detailed:
        _CLI_ASKED[key] = time.monotonic()


def forget_cli_commands() -> None:
    """Drop every reported list, so the next "/" asks the CLI again (tests, a new login)."""
    _CLI_REPORTED.clear()
    _CLI_ASKED.clear()
    _GROK_INSPECT.clear()
    _GROK_INSPECT_ASKED.clear()


def _folder_commands(folder: Path) -> list[dict[str, str]]:
    """The skills and commands Claude Code finds from ``folder`` up to its repository."""
    places = [folder]
    if repository := next((p for p in (folder, *folder.parents) if (p / ".git").exists()), None):
        places += [p for p in folder.parents if p.is_relative_to(repository)]
    files: list[tuple[str, Path]] = []
    for place in places:
        files += _skill_dirs(place / ".claude" / "skills", depth=1)
        base = place / ".claude" / "commands"
        # ``commands/git/sync.md`` is ``/git:sync``.
        files += [
            (":".join(path.relative_to(base).with_suffix("").parts), path)
            for _name, path in _command_files(base)
        ]
    rows = _definition_rows(files, kind="command", group=GROUP_PROJECT, seen=set())
    return [{"name": row.value, "description": row.hint} for row in rows]


def _ask_cli(runner: str, folder: Path | None) -> None:
    """Ask the CLI for its command list in ``folder`` and keep the answer."""
    from dodaios.agent_chat.runner_cli import read_claude_commands

    reported = read_claude_commands(runner, folder)
    if reported:
        own = _folder_commands(folder) if folder is not None else []
        remember_cli_commands(runner, folder, [*own, *reported], from_probe=True)


def _reported_commands(runner: str, folder: Path | None) -> dict[str, _CliCommand] | None:
    """The CLI's current list for this seat and folder, asking it when the list is old."""
    key = (runner, _folder_key(folder))

    def fresh() -> bool:
        asked = _CLI_ASKED.get(key)
        if asked is None:
            return False
        limit = _CLI_LIST_TTL_S if key in _CLI_REPORTED else _CLI_RETRY_S
        return time.monotonic() - asked < limit

    if not fresh():
        with _CLI_ASK_GUARD:
            lock = _CLI_ASK_LOCKS.setdefault(key, threading.Lock())
        # Two lists opened at once (two panes of one folder) ask the CLI once.
        with lock:
            if not fresh():
                try:
                    _ask_cli(runner, folder)
                except Exception:  # noqa: BLE001 — the list falls back to the disk, never a 500
                    log.debug("typeahead: %s did not report its commands", runner, exc_info=True)
                # Answered or not, the CLI was asked just now.
                _CLI_ASKED[key] = time.monotonic()
    return _CLI_REPORTED.get(key) or None


def cli_commands(runner: str, folder: Path | None) -> list[Suggestion]:
    """A Claude Code seat's "/" list: the commands the CLI itself reports, by name.

    The CLI's terminal lists them alphabetically, and so does this. While the
    CLI cannot answer (not installed, too old for the probe) the list is what
    the disk shows: the folder's and the account's skills and commands.
    """
    reported = _reported_commands(runner, folder)
    if reported is None:
        return claude_slash(folder)
    rows = [
        Suggestion(
            value=row.name,
            label=row.name,
            hint=_short(row.description),
            kind="command",
            group=GROUP_CLI,
            argument_hint=_short(row.argument_hint),
            aliases=row.aliases,
        )
        for row in reported.values()
        if not row.name.startswith(_INTERNAL_PREFIX)
    ]
    rows.sort(key=lambda r: r.value.lower())
    return rows


def claude_slash(folder: Path | None) -> list[Suggestion]:
    """Claude Code's ``/`` list for this folder and this seat.

    Project skills and commands first (they shadow the account's), then the
    account's own, then every enabled plugin's as ``plugin:name`` — the
    spelling Claude Code itself lists them under.
    """
    seen: set[str] = set()
    rows: list[Suggestion] = []
    for root in _project_roots(folder):
        rows += _definition_rows(
            _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
        )
        rows += _definition_rows(
            _command_files(root / "commands"), kind="command", group=GROUP_PROJECT, seen=seen
        )
    account = claude_config_dir()
    rows += _definition_rows(
        _skill_dirs(account / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
    )
    rows += _definition_rows(
        _command_files(account / "commands"), kind="command", group=GROUP_ACCOUNT, seen=seen
    )
    for plugin, install in _installed_plugins(account):
        rows += _definition_rows(
            _skill_dirs(install / "skills"),
            kind="skill",
            group=GROUP_PLUGINS,
            prefix=f"{plugin}:",
            seen=seen,
        )
        rows += _definition_rows(
            _command_files(install / "commands"),
            kind="command",
            group=GROUP_PLUGINS,
            prefix=f"{plugin}:",
            seen=seen,
        )
    return rows


def claude_agents(folder: Path | None) -> list[Suggestion]:
    """Claude Code's subagents — project, account, plugins — for ``@name``."""
    seen: set[str] = set()
    rows: list[Suggestion] = []
    for root in _project_roots(folder):
        rows += _definition_rows(
            [(n, p) for n, p in _command_files(root / "agents") if n != "INDEX"],
            kind="agent",
            group=GROUP_AGENTS,
            seen=seen,
        )
    account = claude_config_dir()
    rows += _definition_rows(
        [(n, p) for n, p in _command_files(account / "agents") if n != "INDEX"],
        kind="agent",
        group=GROUP_AGENTS,
        seen=seen,
    )
    for plugin, install in _installed_plugins(account):
        rows += _definition_rows(
            _command_files(install / "agents"),
            kind="agent",
            group=GROUP_AGENTS,
            prefix=f"{plugin}:",
            seen=seen,
        )
    return rows


def codex_skills(folder: Path | None) -> list[Suggestion]:
    """Codex's ``$`` list.

    The folder's ``.agents/skills`` (and its ``.claude`` twin) first, then the
    account's ``CODEX_HOME/skills``.
    """
    seen: set[str] = set()
    rows: list[Suggestion] = []
    if folder is not None:
        for root in (folder / ".agents", folder / ".claude"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
    rows += _definition_rows(
        _skill_dirs(codex_home() / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
    )
    return rows


# ---------------------------------------------- per-provider slash discovery

#: folder key -> (skills, agents) returned by ``grok inspect --json``.
_GROK_INSPECT: dict[str, tuple[list[Suggestion], list[Suggestion]]] = {}
_GROK_INSPECT_ASKED: dict[str, float] = {}
_GROK_INSPECT_LOCKS: dict[str, threading.Lock] = {}
_GROK_INSPECT_GUARD: Final[threading.Lock] = threading.Lock()


def _merge_unique(groups: list[list[Suggestion]]) -> list[Suggestion]:
    """Flatten suggestion lists while keeping the first occurrence of each command name."""
    seen: set[str] = set()
    out: list[Suggestion] = []
    for batch in groups:
        for row in batch:
            key = row.value.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
    return out


def _grok_home() -> Path:
    try:
        from dodaios.agent_chat.runner_cli import _account_env

        raw = _account_env("grok-build").get("GROK_HOME", "").strip()
    except (OSError, RuntimeError, ValueError):
        log.debug("typeahead: grok account env unavailable", exc_info=True)
        raw = os.environ.get("GROK_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".grok"


def _dsh_home() -> Path:
    raw = os.environ.get("DSH_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".dsh"


def _grok_inspect_cached(folder: Path | None) -> tuple[list[Suggestion], list[Suggestion]] | None:
    """Cached ``grok inspect --json`` result for ``folder``, or ``None`` on failure."""
    key = _folder_key(folder)

    def fresh() -> bool:
        asked = _GROK_INSPECT_ASKED.get(key)
        if asked is None:
            return False
        limit = _CLI_LIST_TTL_S if key in _GROK_INSPECT else _CLI_RETRY_S
        return time.monotonic() - asked < limit

    if not fresh():
        with _GROK_INSPECT_GUARD:
            lock = _GROK_INSPECT_LOCKS.setdefault(key, threading.Lock())
        with lock:
            if not fresh():
                try:
                    from dodaios.agent_chat.runner_cli import read_grok_inspect

                    result = read_grok_inspect(folder)
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                    log.debug("typeahead: grok inspect probe failed", exc_info=True)
                    result = None
                if result is not None:
                    raw_skills, raw_agents = result
                    skills = [
                        Suggestion(
                            value=row["name"],
                            label=row["name"],
                            hint=_short(row.get("description", "")),
                            kind="skill",
                            group=GROUP_CLI,
                        )
                        for row in raw_skills
                    ]
                    agents = [
                        Suggestion(
                            value=row["name"],
                            label=row["name"],
                            hint=_short(row.get("description", "")),
                            kind="agent",
                            group=GROUP_AGENTS,
                        )
                        for row in raw_agents
                    ]
                    _GROK_INSPECT[key] = (skills, agents)
                _GROK_INSPECT_ASKED[key] = time.monotonic()
    return _GROK_INSPECT.get(key)


def grok_agents(folder: Path | None) -> list[Suggestion]:
    """Grok Build's subagents for ``@name`` from ``grok inspect --json``."""
    inspected = _grok_inspect_cached(folder)
    return list(inspected[1]) if inspected is not None else []


def grok_slash(folder: Path | None) -> list[Suggestion]:
    """Grok Build's ``/`` list: user-invocable skills from ``grok inspect --json`` or disk."""
    inspected = _grok_inspect_cached(folder)
    if inspected is not None:
        return list(inspected[0])
    seen: set[str] = set()
    rows: list[Suggestion] = []
    if folder is not None:
        for root in (folder / ".grok", folder / ".agents", folder / ".claude", folder / ".cursor"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
    home = Path.home()
    for root in (_grok_home(), home / ".agents", home / ".claude", home / ".cursor"):
        rows += _definition_rows(
            _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
    return rows


def agy_slash(folder: Path | None) -> list[Suggestion]:
    """Antigravity's ``/`` list: native print-mode agentic commands and disk skills."""
    builtins: list[Suggestion] = [
        Suggestion(
            value="compact",
            label="compact",
            hint="Summarize conversation to free context window",
            kind="command",
            group=GROUP_CLI,
            argument_hint="[message]",
        ),
        Suggestion(
            value="goal",
            label="goal",
            hint="Run autonomously until the goal is verified complete",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<objective>",
        ),
        Suggestion(
            value="plan",
            label="plan",
            hint="Explore the codebase and draft a reviewable implementation plan",
            kind="command",
            group=GROUP_CLI,
            argument_hint="[task]",
        ),
        Suggestion(
            value="boost",
            label="boost",
            hint="Run multi-agent deep reasoning loops on a complex task",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<task>",
        ),
        Suggestion(
            value="browser",
            label="browser",
            hint="Delegate web browsing and UI verification to the browser subagent",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<task>",
        ),
        Suggestion(
            value="grill-me",
            label="grill-me",
            hint="Align on a plan through an interactive Q&A interview",
            kind="command",
            group=GROUP_CLI,
            argument_hint="[task]",
        ),
        Suggestion(
            value="learn",
            label="learn",
            hint="Capture session corrections as persistent rules or skills",
            kind="command",
            group=GROUP_CLI,
            argument_hint="[instruction]",
        ),
        Suggestion(
            value="swarm",
            label="swarm",
            hint="Run a swarm of named workers on a shared message board",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<task>",
        ),
        Suggestion(
            value="teamwork",
            label="teamwork",
            hint="Launch a collaborative multi-agent team",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<task>",
        ),
        Suggestion(
            value="schedule",
            label="schedule",
            hint="Set a one-shot timer or recurring schedule",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<when> <task>",
        ),
    ]
    seen: set[str] = {r.value for r in builtins}
    rows: list[Suggestion] = []
    if folder is not None:
        for root in (folder / ".agents", folder / ".agent"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
    gemini_dir = Path.home() / ".gemini"
    for base in (
        gemini_dir / "config" / "skills",
        gemini_dir / "antigravity-cli" / "skills",
        gemini_dir / "skills",
        gemini_dir / "antigravity-cli" / "builtin" / "skills",
    ):
        rows += _definition_rows(
            _skill_dirs(base), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
    plugins_dir = gemini_dir / "config" / "plugins"
    if plugins_dir.is_dir():
        try:
            plugin_entries = sorted(os.scandir(plugins_dir), key=lambda e: e.name.lower())
        except OSError as exc:
            log.debug("typeahead: could not scan %s: %s", plugins_dir, exc)
            plugin_entries = []
        for entry in plugin_entries:
            if _hidden(entry.name):
                continue
            try:
                if not entry.is_dir(follow_symlinks=True):
                    continue
            except OSError as exc:
                log.debug("typeahead: skipping unreadable plugin entry %s: %s", entry.name, exc)
                continue
            rows += _definition_rows(
                _skill_dirs(Path(entry.path) / "skills"),
                kind="skill",
                group=GROUP_PLUGINS,
                seen=seen,
            )
    return builtins + rows


def codex_slash(folder: Path | None) -> list[Suggestion]:
    """Codex's ``/`` list: Codex-executed commands and legacy ``$CODEX_HOME/prompts``."""
    del folder
    builtins: list[Suggestion] = [
        Suggestion(
            value="compact",
            label="compact",
            hint="Compact conversation context via Codex app-server",
            kind="command",
            group=GROUP_CLI,
            localize_hint=True,
        ),
        Suggestion(
            value="review",
            label="review",
            hint="Review uncommitted changes, a branch, or custom instructions",
            kind="command",
            group=GROUP_CLI,
            localize_hint=True,
            argument_hint="[--base <branch>|--commit <sha>|instructions]",
        ),
        Suggestion(
            value="init",
            label="init",
            hint="Create or update AGENTS.md with repository instructions",
            kind="command",
            group=GROUP_CLI,
            localize_hint=True,
        ),
    ]
    seen: set[str] = {r.value for r in builtins}
    prompts = _definition_rows(
        _command_files(codex_home() / "prompts"),
        kind="command",
        group=GROUP_ACCOUNT,
        prefix="prompts:",
        seen=seen,
    )
    return builtins + prompts


def _opencode_json_commands(folder: Path | None) -> list[Suggestion]:
    """Read custom ``commands`` objects from ``opencode.json`` files."""
    candidates: list[Path] = []
    if folder is not None:
        candidates.extend([folder / "opencode.json", folder / ".opencode" / "opencode.json"])
    candidates.append(Path.home() / ".config" / "opencode" / "opencode.json")
    seen: set[str] = set()
    rows: list[Suggestion] = []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.debug("typeahead: could not read %s: %s", path, exc)
            continue
        cmds = data.get("commands") if isinstance(data, dict) else None
        if not isinstance(cmds, dict):
            continue
        is_project = folder is not None and path.is_relative_to(folder)
        group = GROUP_PROJECT if is_project else GROUP_ACCOUNT
        for name, spec in sorted(cmds.items()):
            clean = str(name or "").strip().lstrip(SLASH)
            if not clean or clean in seen:
                continue
            seen.add(clean)
            desc = str(spec.get("description") or "") if isinstance(spec, dict) else ""
            rows.append(
                Suggestion(
                    value=clean,
                    label=clean,
                    hint=_short(desc),
                    kind="command",
                    group=group,
                )
            )
    return rows


def opencode_command_names(folder: Path | None) -> set[str]:
    """Names of OpenCode commands executable via ``opencode run --command <name>``."""
    names: set[str] = {"init", "review"}
    seen: set[str] = set()
    if folder is not None:
        for sub in ("command", "commands"):
            for name, _ in _command_files(folder / ".opencode" / sub):
                names.add(name)
                seen.add(name)
    user_root = Path.home() / ".config" / "opencode"
    for sub in ("command", "commands"):
        for name, _ in _command_files(user_root / sub):
            names.add(name)
            seen.add(name)
    for row in _opencode_json_commands(folder):
        names.add(row.value)
    return names


def opencode_slash(folder: Path | None) -> list[Suggestion]:
    """OpenCode's ``/`` list: ``--command`` built-ins, custom commands, and skills."""
    builtins: list[Suggestion] = [
        Suggestion(
            value="init",
            label="init",
            hint="Analyze repository and create or update AGENTS.md",
            kind="command",
            group=GROUP_CLI,
        ),
        Suggestion(
            value="review",
            label="review",
            hint="Review uncommitted changes, a commit, branch, or pull request",
            kind="command",
            group=GROUP_CLI,
            argument_hint="[commit|branch|pr]",
        ),
    ]
    seen: set[str] = {r.value for r in builtins}
    rows: list[Suggestion] = []
    if folder is not None:
        for sub in ("command", "commands"):
            rows += _definition_rows(
                _command_files(folder / ".opencode" / sub),
                kind="command",
                group=GROUP_PROJECT,
                seen=seen,
            )
        for root in (folder / ".opencode", folder / ".agents"):
            for sub in ("skill", "skills"):
                rows += _definition_rows(
                    _skill_dirs(root / sub), kind="skill", group=GROUP_PROJECT, seen=seen
                )
    user_root = Path.home() / ".config" / "opencode"
    for sub in ("command", "commands"):
        rows += _definition_rows(
            _command_files(user_root / sub), kind="command", group=GROUP_ACCOUNT, seen=seen
        )
    for sub in ("skill", "skills"):
        rows += _definition_rows(
            _skill_dirs(user_root / sub), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
    for row in _opencode_json_commands(folder):
        if row.value not in seen:
            seen.add(row.value)
            rows.append(row)
    return builtins + rows


def kimi_slash(folder: Path | None) -> list[Suggestion]:
    """Kimi Code's ``/`` list: native headless ``/goal`` and disk skills."""
    builtins: list[Suggestion] = [
        Suggestion(
            value="goal",
            label="goal",
            hint="Start an autonomous goal run until verified complete",
            kind="command",
            group=GROUP_CLI,
            argument_hint="<objective>",
        ),
    ]
    seen: set[str] = {r.value for r in builtins}
    rows: list[Suggestion] = []
    if folder is not None:
        for root in (folder / ".kimi-code", folder / ".agents"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
    home = Path.home()
    for root in (home / ".kimi-code", home / ".agents"):
        rows += _definition_rows(
            _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
    return builtins + rows


def cursor_slash(folder: Path | None) -> list[Suggestion]:
    """Cursor CLI's ``/`` list: custom commands and skills on disk."""
    seen: set[str] = set()
    rows: list[Suggestion] = []
    if folder is not None:
        rows += _definition_rows(
            _command_files(folder / ".cursor" / "commands"),
            kind="command",
            group=GROUP_PROJECT,
            seen=seen,
        )
        for root in (folder / ".cursor", folder / ".agents"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
    home = Path.home()
    rows += _definition_rows(
        _command_files(home / ".cursor" / "commands"),
        kind="command",
        group=GROUP_ACCOUNT,
        seen=seen,
    )
    for root in (home / ".cursor", home / ".agents"):
        rows += _definition_rows(
            _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
    return rows


def devin_slash(folder: Path | None) -> list[Suggestion]:
    """Devin's ``/`` list: ACP-reported commands when available, plus project/user skills."""
    rows: list[Suggestion] = []
    seen: set[str] = set()
    key = ("devin-cli", _folder_key(folder))
    reported = _CLI_REPORTED.get(key)
    if reported:
        for row in reported.values():
            if row.name.startswith(_INTERNAL_PREFIX) or row.name in seen:
                continue
            seen.add(row.name)
            rows.append(
                Suggestion(
                    value=row.name,
                    label=row.name,
                    hint=_short(row.description),
                    kind="command",
                    group=GROUP_CLI,
                    argument_hint=_short(row.argument_hint),
                    aliases=row.aliases,
                )
            )
    if folder is not None:
        rows += _definition_rows(
            _skill_dirs(folder / ".agents" / "skills"),
            kind="skill",
            group=GROUP_PROJECT,
            seen=seen,
        )
    rows += _definition_rows(
        _skill_dirs(Path.home() / ".agents" / "skills"),
        kind="skill",
        group=GROUP_ACCOUNT,
        seen=seen,
    )
    return rows


def dsh_slash(folder: Path | None) -> list[Suggestion]:
    """DeepSeek Harness's ``/`` list: skills natively resolved by ``dsh-tool-skill``."""
    seen: set[str] = set()
    rows: list[Suggestion] = []
    if folder is not None:
        for root in (folder / ".dsh", folder / ".agents"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
    for root in (_dsh_home(), Path.home() / ".agents"):
        rows += _definition_rows(
            _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
    return rows


def _provider_slash(runner: str, folder: Path | None, *, surface: str) -> list[Suggestion]:
    """Combine thread-owned slash commands with provider-specific commands/skills."""
    provider_rows: list[Suggestion]
    if runner == "agy-cli":
        provider_rows = agy_slash(folder)
    elif runner == "codex-cli":
        provider_rows = codex_slash(folder)
    elif runner == "grok-cli":
        provider_rows = grok_slash(folder)
    elif runner == "opencode-cli":
        provider_rows = opencode_slash(folder)
    elif runner == "kimi-cli":
        provider_rows = kimi_slash(folder)
    elif runner == "cursor-cli":
        provider_rows = cursor_slash(folder)
    elif runner in ("devin-cli", "devin-cloud-cli"):
        provider_rows = devin_slash(folder)
    elif runner == "dsh-cli":
        provider_rows = dsh_slash(folder)
    else:
        provider_rows = claude_slash(folder)
    if surface == "agent":
        from dodaios.agent_chat import thread_commands

        commands = _merge_unique([thread_commands.suggestions_for(runner), provider_rows])
        if SKILL_REF in triggers_for(runner):
            reserved = {name.casefold() for row in commands for name in (row.value, *row.aliases)}
            for skill in codex_skills(folder):
                # Keep colliding skills available without shadowing commands such as /review.
                if skill.value.casefold() in reserved or skill.value.startswith("skill:"):
                    skill = replace(skill, value="skill:" + skill.value)
                commands.append(skill)
        return commands
    return provider_rows


def skill_prompt(runner: str, cwd: str, text: str) -> str | None:
    """Translate a known IDE slash skill to the runner's native invocation."""
    if SKILL_REF not in triggers_for(runner) or not text.lstrip().startswith("/"):
        return None
    folder = Path(cwd).expanduser() if cwd else None
    token = text.lstrip().split(maxsplit=1)[0]
    for entry in _provider_slash(runner, folder, surface="agent"):
        if entry.kind == "skill" and token.casefold() == "/" + entry.value.casefold():
            return SKILL_REF + entry.value.removeprefix("skill:") + text.lstrip()[len(token):]
    return None


def jarvis_skills() -> list[Suggestion]:
    """The Jarvis surface's ``/`` list: every active skill of the registry, by slug."""
    try:
        from dodaios.skills.skill_context import try_get_skill_context

        ctx = try_get_skill_context()
    except Exception:  # noqa: BLE001 — the skill layer is optional at boot
        log.debug("typeahead: skill context unavailable", exc_info=True)
        return []
    if ctx is None:
        return []
    rows: list[Suggestion] = []
    seen: set[str] = set()
    active: list[Any] = list(ctx.registry.list_active())
    for skill in sorted(active, key=lambda s: str(s.name).lower()):
        try:
            slug = str(skill.path.parent.name) or str(skill.name)
        except Exception:  # noqa: BLE001 — a pathless skill keeps its name
            slug = str(skill.name)
        if not slug or slug in seen:
            continue
        seen.add(slug)
        fm = skill.frontmatter
        description = str(getattr(fm, "description", "") or "") if fm is not None else ""
        rows.append(
            Suggestion(
                value=slug,
                label=str(skill.name) or slug,
                hint=_short(description),
                kind="skill",
                group=GROUP_JARVIS,
            )
        )
    return rows


# ------------------------------------------------------------------- files


@dataclass(frozen=True, slots=True)
class _FileEntry:
    path: str  # POSIX, relative to the folder; folders end in "/"
    name: str
    is_dir: bool
    depth: int


#: folder -> (walked_at, entries, truncated); the ignored-inclusive list has its own.
_walk_cache: dict[str, tuple[float, list[_FileEntry], bool]] = {}
_ignored_cache: dict[str, tuple[float, list[_FileEntry], bool]] = {}


def _skip_dir(name: str) -> bool:
    from dodaios.agentic_ide.folders import SKIP_DIRS

    if name in SKIP_DIRS:
        return True
    return name.startswith(".") and name not in _VISIBLE_DOT_DIRS


def _git_entries(folder: Path) -> tuple[list[_FileEntry], bool] | None:
    """What git would show: tracked files plus untracked ones ``.gitignore`` lets through.

    The list a coding CLI's own ``@`` shows is exactly this — no build
    output, no virtualenv, no ``node_modules`` — and git answers it in a
    fraction of the time a walk needs (9 500 paths in 0.1 s on the
    maintainer's checkout). ``None`` when the folder is no checkout or git
    cannot answer; the walk then stands in.
    """
    try:
        if not (folder / ".git").exists():
            return None
    except OSError:  # an unreadable folder is no checkout; the walk decides
        return None
    if not shutil.which("git"):
        return None
    from dodaios.core.git_safe import passive_git
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    try:
        argv, env = passive_git(
            folder, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
        )
        proc = subprocess.run(
            argv,
            env=env,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        log.debug("typeahead: git ls-files failed in %s", folder, exc_info=True)
        return None
    if proc.returncode != 0:
        return None
    paths = [p for p in proc.stdout.decode("utf-8", errors="replace").split("\0") if p]
    truncated = len(paths) > _MAX_WALK_ENTRIES
    files: list[_FileEntry] = []
    folders: dict[str, _FileEntry] = {}
    for rel in paths[:_MAX_WALK_ENTRIES]:
        rel = rel.replace("\\", "/")
        if rel.endswith("/"):
            # An untracked nested checkout shows as its directory alone.
            rel = rel[:-1]
            entry = _FileEntry(rel + "/", rel.rsplit("/", 1)[-1], True, rel.count("/"))
            folders.setdefault(entry.path, entry)
            continue
        parts = rel.split("/")
        files.append(_FileEntry(rel, parts[-1], False, len(parts) - 1))
        for i in range(1, len(parts)):
            key = "/".join(parts[:i]) + "/"
            if key not in folders:
                folders[key] = _FileEntry(key, parts[i - 1], True, i - 1)
    entries = list(folders.values()) + files
    entries.sort(key=lambda e: (e.depth, not e.is_dir, e.path.lower()))
    return entries, truncated


def _walk(folder: Path) -> tuple[list[_FileEntry], bool]:
    """Breadth-first, bounded listing of ``folder``: near things first (the no-git fallback)."""
    from dodaios.agentic_ide.folders import consent_guarded_dirs

    guarded = consent_guarded_dirs(folder)
    entries: list[_FileEntry] = []
    truncated = False
    started = time.monotonic()
    queue: deque[tuple[Path, str, int]] = deque([(folder, "", 0)])
    while queue:
        current, rel, depth = queue.popleft()
        if time.monotonic() - started > _MAX_WALK_SECONDS:
            truncated = True
            break
        try:
            with os.scandir(current) as it:
                listed = sorted(it, key=lambda e: (not _safe_is_dir(e), e.name.lower()))
        except OSError:  # a folder that cannot be listed is skipped; the rest still lists
            continue
        for entry in listed:
            if len(entries) >= _MAX_WALK_ENTRIES:
                truncated = True
                queue.clear()
                break
            is_dir = _safe_is_dir(entry)
            if is_dir and (_skip_dir(entry.name) or str(Path(entry.path)) in guarded):
                continue
            if is_dir and rel.startswith(".") and entry.name in _SKIP_UNDER_DOT_DIRS:
                continue
            if not is_dir and entry.name.startswith("."):
                continue
            child_rel = f"{rel}{entry.name}"
            if is_dir:
                entries.append(_FileEntry(child_rel + "/", entry.name, True, depth))
                if depth + 1 < _MAX_WALK_DEPTH:
                    queue.append((Path(entry.path), child_rel + "/", depth + 1))
            else:
                entries.append(_FileEntry(child_rel, entry.name, False, depth))
    return entries, truncated


def _safe_is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:  # an entry that vanished mid-scan is treated as a file and drops out
        return False


def _merge_entries(primary: list[_FileEntry], secondary: list[_FileEntry]) -> list[_FileEntry]:
    """Git's view plus the walk's ignored files, one row per path."""
    seen: set[str] = set()
    merged: list[_FileEntry] = []
    for entry in (*primary, *secondary):
        if entry.path in seen:
            continue
        seen.add(entry.path)
        merged.append(entry)
    merged.sort(key=lambda e: (e.depth, not e.is_dir, e.path.lower()))
    return merged


def _other_instance_data_dirs(folder: Path) -> frozenset[str]:
    """Runtime data dirs of the OTHER app instances, when ``folder`` is this checkout.

    ``data/`` and ``data-dev/`` are both ignored runtime state, so an ignored-
    inclusive lookup would call ``agent_chat.db`` ambiguous between the default
    app's database and the dev app's. Only the instance's own data dir is a
    file this app can mean; the sibling's is another process's state.
    """
    if not (folder / "dodaios" / "core" / "instance.py").is_file():
        return frozenset()
    from dodaios.core import instance as _instance

    name = os.environ.get(_instance.INSTANCE_ENV_VAR, "").strip().lower()
    name = name or _instance.DEFAULT_INSTANCE_NAME
    if name not in _instance.KNOWN_INSTANCE_NAMES:
        return frozenset()
    current = _instance.InstanceIdentity(name).data_dir_name
    others: set[str] = set()
    for known in _instance.KNOWN_INSTANCE_NAMES:
        identity = _instance.InstanceIdentity(known)
        if identity.data_dir_name != current:
            others.add(identity.data_dir_name)
    return frozenset(others)


def _under_dirs(path: str, dirs: frozenset[str]) -> bool:
    return any(path == f"{name}/" or path.startswith(f"{name}/") for name in dirs)


def _entries_including_ignored(folder: Path) -> tuple[list[_FileEntry], bool]:
    listed = _git_entries(folder)
    walked, walk_truncated = _walk(folder)
    if listed is None:
        entries, truncated = walked, walk_truncated
    else:
        git_entries, git_truncated = listed
        entries = _merge_entries(git_entries, walked)
        truncated = git_truncated or walk_truncated
    other_data = _other_instance_data_dirs(folder)
    if other_data:
        entries = [entry for entry in entries if not _under_dirs(entry.path, other_data)]
    return entries[:_MAX_WALK_ENTRIES], truncated


def _entries_for(folder: Path, *, include_ignored: bool = False) -> tuple[list[_FileEntry], bool]:
    cache = _ignored_cache if include_ignored else _walk_cache
    key = str(folder)
    now = time.monotonic()
    cached = cache.get(key)
    if cached and now - cached[0] < _WALK_TTL_S:
        return cached[1], cached[2]
    if include_ignored:
        entries, truncated = _entries_including_ignored(folder)
    else:
        listed = _git_entries(folder)
        entries, truncated = listed if listed is not None else _walk(folder)
    if len(cache) >= _MAX_CACHED_FOLDERS:
        oldest = min(cache, key=lambda k: cache[k][0])
        cache.pop(oldest, None)
    cache[key] = (now, entries, truncated)
    return entries, truncated


def forget_folder(folder: str | Path | None = None) -> None:
    """Drop the cached walk (all folders when none is named) — tests and file changes."""
    if folder is None:
        _walk_cache.clear()
        _ignored_cache.clear()
    else:
        key = str(Path(folder).expanduser())
        _walk_cache.pop(key, None)
        _ignored_cache.pop(key, None)


def _subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(ch in it for ch in needle)


def file_suggestions(
    folder: Path | None, query: str, *, limit: int = 40, include_ignored: bool = False
) -> list[Suggestion]:
    """Files and folders under ``folder`` matching ``query``, nearest and best first.

    Empty query: the top of the tree in walk order. Otherwise ranked — a name
    that starts with the query, a name that contains it, a path that
    contains it, a path where its letters appear in order — and within a
    rank the shallower path wins, so ``src/app.py`` beats ``vendor/x/app.py``.
    The letters-in-order match is on the name alone and from three letters
    up: on a whole path almost any word matches, which is noise, not help.
    """
    if folder is None:
        return []
    try:
        if not folder.is_dir():
            return []
    except OSError:  # an unreadable folder has no files to offer
        return []
    entries, _ = _entries_for(folder, include_ignored=include_ignored)
    q = query.strip().lower().replace("\\", "/")
    picked: list[_FileEntry]
    if not q:
        picked = entries[:limit]
    else:
        ranked: list[tuple[int, int, str, _FileEntry]] = []
        for e in entries:
            name = e.name.lower()
            path = e.path.lower()
            if name.startswith(q):
                score = 0
            elif q in name:
                score = 1
            elif q in path:
                score = 2
            elif len(q) >= 3 and _subsequence(q, name):
                score = 3
            else:
                continue
            ranked.append((score, e.depth, path, e))
        ranked.sort(key=lambda t: (t[0], t[1], t[2]))
        picked = [e for _, _, _, e in ranked[:limit]]
    return [
        Suggestion(
            value=e.path,
            label=e.name + ("/" if e.is_dir else ""),
            hint=str(PurePosixPath(e.path).parent) if e.depth > 0 else "",
            kind="folder" if e.is_dir else "file",
            group=GROUP_FILES,
        )
        for e in picked
    ]


__all__ = [
    "GROUP_ACCOUNT",
    "GROUP_AGENTS",
    "GROUP_TEAMMATES",
    "GROUP_FILES",
    "GROUP_JARVIS",
    "GROUP_PLUGINS",
    "GROUP_PROJECT",
    "MENTION",
    "SKILL_REF",
    "SLASH",
    "TRIGGERS_BY_RUNNER",
    "Suggestion",
    "claude_agents",
    "claude_config_dir",
    "claude_slash",
    "cli_commands",
    "forget_cli_commands",
    "remember_cli_commands",
    "codex_home",
    "codex_skills",
    "file_suggestions",
    "forget_folder",
    "jarvis_skills",
    "suggest",
    "triggers_for",
]
