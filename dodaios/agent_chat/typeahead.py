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
_IGNORED_SEARCH_SECONDS: Final[float] = 2.0
_WALK_TTL_S: Final[float] = 60.0
_WALK_STALE_TTL_S: Final[float] = 600.0
_DEF_TTL_S: Final[float] = 60.0
_DEF_STALE_TTL_S: Final[float] = 600.0
_MAX_CACHED_DEFS: Final[int] = 64
_GIT_TIMEOUT_S: Final[float] = 5.0
#: Heavy dependency, VCS, cache and OS directories skipped even when resolving
#: a clicked chat file that lives inside a gitignored build/output directory.
_IGNORED_SEARCH_SKIP_DIRS: Final[frozenset[str]] = frozenset(
    {
        "node_modules",
        "__pycache__",
        ".git",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".idea",
        ".vscode-test",
        "$RECYCLE.BIN",
        "System Volume Information",
        "site-packages",
    }
)
#: Inside a visible dot dir, the sub-trees that are caches or other checkouts,
#: never something to mention (``.claude/worktrees`` holds whole repos).
_SKIP_UNDER_DOT_DIRS: Final[frozenset[str]] = frozenset(
    {"worktrees", "cache", "projects", "plugins", "shell-snapshots", "sessions"}
)
_MAX_CACHED_FOLDERS: Final[int] = 8
_MAX_DEFINITIONS: Final[int] = 400
_DESCRIPTION_CHARS: Final[int] = 160
_FRONTMATTER_BYTES: Final[int] = 8192


@dataclass(frozen=True, slots=True)
class Suggestion:
    """One row of the list.

    ``value`` is what lands in the text box after the trigger character —
    ``commit``, ``github:issue``, ``src/app.py`` — never the character itself.
    """

    value: str
    label: str
    hint: str = ""
    #: skill | command | agent | file | folder
    kind: str = ""
    group: str = ""
    #: What a command takes after its name, in the CLI's own words (``[on|off]``).
    argument_hint: str = ""
    #: Other names the CLI accepts for the same command.
    aliases: tuple[str, ...] = ()
    #: Only app-defined hints have translations. Never infer this from a reported name.
    localize_hint: bool = False

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        if not self.localize_hint:
            row.pop("localize_hint")
        row["aliases"] = list(self.aliases)
        return row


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


def _agent_commands(rows: list[Suggestion]) -> list[Suggestion]:
    # Print mode has no ``/btw``; Dodaios answers it (``aside``).
    # ``/clear`` and ``/handover`` are thread-owned across all CLIs.
    from dodaios.agent_chat import aside, thread_clear, thread_commands

    rows = [
        thread_clear.suggestion() if r.value == thread_clear.COMMAND else r
        for r in rows
    ]
    handover_row = thread_commands.handover_suggestion()
    return [
        aside.suggestion(),
        handover_row,
        *[r for r in rows if r.value not in {aside.COMMAND, handover_row.value}],
    ]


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
    nonblocking: bool = False,
) -> dict[str, Any]:
    """The list for one trigger on one seat, filtered by ``query``.

    Returns ``{"trigger", "items", "truncated"}``; a trigger the seat does not
    honour yields an empty list rather than an error, so a stale picker on a
    changed seat degrades to "nothing here".

    When ``nonblocking=True`` (the HTTP route), stale caches return immediately
    while refreshing in a background thread, and cold CLI probes run in the
    background while fast disk definitions answer right away.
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
            rows = (
                cli_commands(runner, folder, nonblocking=True)
                if nonblocking
                else cli_commands(runner, folder)
            )
            if surface == "agent":
                rows = _agent_commands(rows)
                if runner == "claude-cli" and not any(
                    r.value in ("ultracode", "effort ultracode") for r in rows
                ):
                    rows.append(Suggestion(
                        value="effort ultracode", label="ultracode", kind="command",
                        group=GROUP_CLI, aliases=("ultracode",),
                    ))
        else:
            rows = _provider_slash(runner, folder, surface=surface, nonblocking=nonblocking)
        if society:
            # The agent's OWN learned skills come first: they are the ones it
            # can run with society_run_skill.
            rows = learned_skills(agent_id) + rows
        rows = _filter_definitions(rows, q)
    elif trigger == SKILL_REF:
        rows = _filter_definitions(codex_skills(folder, nonblocking=nonblocking), q)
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
            rows = claude_agents(folder, nonblocking=nonblocking)
        elif runner == "grok-cli":
            rows = grok_agents(folder, nonblocking=nonblocking)
        else:
            rows = []
        rows = _filter_definitions(rows, q) if q else rows
        rows = rows + file_suggestions(
            folder, q, limit=limit, include_ignored=include_ignored, nonblocking=nonblocking
        )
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
_CLI_ASK_INFLIGHT: set[tuple[str, str]] = set()
_CLI_ASK_GUARD: Final[threading.Lock] = threading.Lock()
#: Bounded SWR cache for disk-scanned definitions (skills, commands, agents).
_DEF_CACHE: dict[str, tuple[float, list[Suggestion]]] = {}
_DEF_REFRESHING: set[str] = set()
_DEF_GUARD: Final[threading.Lock] = threading.Lock()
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
    with _DEF_GUARD:
        _DEF_CACHE.clear()
        _DEF_REFRESHING.clear()


def _cached_defs(
    cache_key: str,
    builder: Callable[[], list[Suggestion]],
    *,
    nonblocking: bool = False,
) -> list[Suggestion]:
    """Bounded stale-while-revalidate cache for disk-scanned definitions."""
    now = time.monotonic()
    with _DEF_GUARD:
        cached = _DEF_CACHE.get(cache_key)
    if cached is not None:
        age = now - cached[0]
        if age < _DEF_TTL_S:
            return list(cached[1])
        if nonblocking and age < _DEF_STALE_TTL_S:
            _schedule_def_refresh(cache_key, builder)
            return list(cached[1])
    rows = builder()
    _store_def_cache(cache_key, rows)
    return list(rows)


def _store_def_cache(cache_key: str, rows: list[Suggestion]) -> None:
    now = time.monotonic()
    with _DEF_GUARD:
        if cache_key not in _DEF_CACHE and len(_DEF_CACHE) >= _MAX_CACHED_DEFS:
            oldest = min(_DEF_CACHE, key=lambda k: _DEF_CACHE[k][0])
            _DEF_CACHE.pop(oldest, None)
        _DEF_CACHE[cache_key] = (now, list(rows))


def _schedule_def_refresh(cache_key: str, builder: Callable[[], list[Suggestion]]) -> None:
    with _DEF_GUARD:
        if cache_key in _DEF_REFRESHING:
            return
        _DEF_REFRESHING.add(cache_key)

    def _run() -> None:
        try:
            _store_def_cache(cache_key, builder())
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            log.debug("typeahead: background def refresh failed for %s", cache_key, exc_info=True)
        finally:
            with _DEF_GUARD:
                _DEF_REFRESHING.discard(cache_key)

    threading.Thread(target=_run, name="typeahead-def-refresh", daemon=True).start()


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


def _reported_commands(
    runner: str, folder: Path | None, *, nonblocking: bool = False
) -> dict[str, _CliCommand] | None:
    """The CLI's current list for this seat and folder, asking it when the list is old."""
    key = (runner, _folder_key(folder))

    def fresh() -> bool:
        asked = _CLI_ASKED.get(key)
        if asked is None:
            return False
        limit = _CLI_LIST_TTL_S if key in _CLI_REPORTED else _CLI_RETRY_S
        return time.monotonic() - asked < limit

    def _probe_locked() -> None:
        with _CLI_ASK_GUARD:
            lock = _CLI_ASK_LOCKS.setdefault(key, threading.Lock())
        with lock:
            if not fresh():
                try:
                    _ask_cli(runner, folder)
                except Exception:  # noqa: BLE001 — the list falls back to the disk, never a 500
                    log.debug("typeahead: %s did not report its commands", runner, exc_info=True)
                # Answered or not, the CLI was asked just now.
                _CLI_ASKED[key] = time.monotonic()

    if not fresh():
        if nonblocking:
            with _CLI_ASK_GUARD:
                if key not in _CLI_ASK_INFLIGHT:
                    _CLI_ASK_INFLIGHT.add(key)

                    def _bg() -> None:
                        try:
                            _probe_locked()
                        finally:
                            with _CLI_ASK_GUARD:
                                _CLI_ASK_INFLIGHT.discard(key)

                    threading.Thread(target=_bg, name="typeahead-cli-probe", daemon=True).start()
            return _CLI_REPORTED.get(key) or None
        # Two lists opened at once (two panes of one folder) ask the CLI once.
        _probe_locked()
    return _CLI_REPORTED.get(key) or None


def cli_commands(
    runner: str, folder: Path | None, *, nonblocking: bool = False
) -> list[Suggestion]:
    """A Claude Code seat's "/" list: the commands the CLI itself reports, by name.

    The CLI's terminal lists them alphabetically, and so does this. While the
    CLI cannot answer (not installed, too old for the probe) the list is what
    the disk shows: the folder's and the account's skills and commands.
    """
    reported = _reported_commands(runner, folder, nonblocking=nonblocking)
    if reported is None:
        return claude_slash(folder, nonblocking=nonblocking)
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


def claude_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Claude Code's ``/`` list for this folder and this seat.

    Project skills and commands first (they shadow the account's), then the
    account's own, then every enabled plugin's as ``plugin:name`` — the
    spelling Claude Code itself lists them under.
    """
    account = claude_config_dir()
    key = f"claude_slash|{_folder_key(folder)}|{_folder_key(account)}"

    def _build() -> list[Suggestion]:
        seen: set[str] = set()
        rows: list[Suggestion] = []
        for root in _project_roots(folder):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
            )
            rows += _definition_rows(
                _command_files(root / "commands"), kind="command", group=GROUP_PROJECT, seen=seen
            )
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

    return _cached_defs(key, _build, nonblocking=nonblocking)


def claude_agents(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Claude Code's subagents — project, account, plugins — for ``@name``."""
    account = claude_config_dir()
    key = f"claude_agents|{_folder_key(folder)}|{_folder_key(account)}"

    def _build() -> list[Suggestion]:
        seen: set[str] = set()
        rows: list[Suggestion] = []
        for root in _project_roots(folder):
            rows += _definition_rows(
                [(n, p) for n, p in _command_files(root / "agents") if n != "INDEX"],
                kind="agent",
                group=GROUP_AGENTS,
                seen=seen,
            )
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

    return _cached_defs(key, _build, nonblocking=nonblocking)


def codex_skills(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Codex's ``$`` list.

    The folder's ``.agents/skills`` (and its ``.claude`` twin) first, then the
    account's ``CODEX_HOME/skills``.
    """
    home = codex_home()
    key = f"codex_skills|{_folder_key(folder)}|{_folder_key(home)}"

    def _build() -> list[Suggestion]:
        seen: set[str] = set()
        rows: list[Suggestion] = []
        if folder is not None:
            for root in (folder / ".agents", folder / ".claude"):
                rows += _definition_rows(
                    _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
                )
        rows += _definition_rows(
            _skill_dirs(home / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
        )
        return rows

    return _cached_defs(key, _build, nonblocking=nonblocking)


# ---------------------------------------------- per-provider slash discovery

#: folder key -> (skills, agents) returned by ``grok inspect --json``.
_GROK_INSPECT: dict[str, tuple[list[Suggestion], list[Suggestion]]] = {}
_GROK_INSPECT_ASKED: dict[str, float] = {}
_GROK_INSPECT_LOCKS: dict[str, threading.Lock] = {}
_GROK_INSPECT_INFLIGHT: set[str] = set()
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


def _grok_inspect_cached(
    folder: Path | None, *, nonblocking: bool = False
) -> tuple[list[Suggestion], list[Suggestion]] | None:
    """Cached ``grok inspect --json`` result for ``folder``, or ``None`` on failure."""
    key = _folder_key(folder)

    def fresh() -> bool:
        asked = _GROK_INSPECT_ASKED.get(key)
        if asked is None:
            return False
        limit = _CLI_LIST_TTL_S if key in _GROK_INSPECT else _CLI_RETRY_S
        return time.monotonic() - asked < limit

    def _probe_locked() -> None:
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

    if not fresh():
        if nonblocking:
            with _GROK_INSPECT_GUARD:
                if key not in _GROK_INSPECT_INFLIGHT:
                    _GROK_INSPECT_INFLIGHT.add(key)

                    def _bg() -> None:
                        try:
                            _probe_locked()
                        finally:
                            with _GROK_INSPECT_GUARD:
                                _GROK_INSPECT_INFLIGHT.discard(key)

                    threading.Thread(target=_bg, name="typeahead-grok-probe", daemon=True).start()
            return _GROK_INSPECT.get(key)
        _probe_locked()
    return _GROK_INSPECT.get(key)


def grok_agents(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Grok Build's subagents for ``@name`` from ``grok inspect --json``."""
    inspected = _grok_inspect_cached(folder, nonblocking=nonblocking)
    return list(inspected[1]) if inspected is not None else []


def grok_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Grok Build's ``/`` list: user-invocable skills from ``grok inspect --json`` or disk."""
    inspected = _grok_inspect_cached(folder, nonblocking=nonblocking)
    if inspected is not None:
        return list(inspected[0])
    home = Path.home()
    grok_dir = _grok_home()
    key = f"grok_slash|{_folder_key(folder)}|{_folder_key(home)}|{_folder_key(grok_dir)}"

    def _build() -> list[Suggestion]:
        seen: set[str] = set()
        rows: list[Suggestion] = []
        if folder is not None:
            for root in (
                folder / ".grok",
                folder / ".agents",
                folder / ".claude",
                folder / ".cursor",
            ):
                rows += _definition_rows(
                    _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
                )
        for root in (grok_dir, home / ".agents", home / ".claude", home / ".cursor"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
            )
        return rows

    return _cached_defs(key, _build, nonblocking=nonblocking)


def agy_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Antigravity's ``/`` list: native print-mode agentic commands and disk skills."""
    home = Path.home()
    key = f"agy_slash|{_folder_key(folder)}|{_folder_key(home)}"

    def _build() -> list[Suggestion]:
        specs: tuple[tuple[str, str, str], ...] = (
            ("compact", "Summarize conversation to free context window", "[message]"),
            ("goal", "Run autonomously until the goal is verified complete", "<objective>"),
            ("plan", "Explore the codebase and draft a reviewable implementation plan", "[task]"),
            ("boost", "Run multi-agent deep reasoning loops on a complex task", "<task>"),
            (
                "browser",
                "Delegate web browsing and UI verification to the browser subagent",
                "<task>",
            ),
            ("grill-me", "Align on a plan through an interactive Q&A interview", "[task]"),
            ("learn", "Capture session corrections as persistent rules or skills", "[instruction]"),
            ("swarm", "Run a swarm of named workers on a shared message board", "<task>"),
            ("teamwork", "Launch a collaborative multi-agent team", "<task>"),
            ("schedule", "Set a one-shot timer or recurring schedule", "<when> <task>"),
        )
        builtins: list[Suggestion] = [
            Suggestion(
                value=name,
                label=name,
                hint=hint,
                kind="command",
                group=GROUP_CLI,
                argument_hint=arg,
            )
            for name, hint, arg in specs
        ]
        seen: set[str] = {r.value for r in builtins}
        rows: list[Suggestion] = []
        if folder is not None:
            for root in (folder / ".agents", folder / ".agent"):
                rows += _definition_rows(
                    _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
                )
        gemini_dir = home / ".gemini"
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
                    log.debug(
                        "typeahead: skipping unreadable plugin entry %s: %s", entry.name, exc
                    )
                    continue
                rows += _definition_rows(
                    _skill_dirs(Path(entry.path) / "skills"),
                    kind="skill",
                    group=GROUP_PLUGINS,
                    seen=seen,
                )
        return builtins + rows

    return _cached_defs(key, _build, nonblocking=nonblocking)


def codex_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Codex's ``/`` list: Codex-executed commands and legacy ``$CODEX_HOME/prompts``."""
    del folder
    home = codex_home()
    key = f"codex_slash|{_folder_key(home)}"

    def _build() -> list[Suggestion]:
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
            _command_files(home / "prompts"),
            kind="command",
            group=GROUP_ACCOUNT,
            prefix="prompts:",
            seen=seen,
        )
        return builtins + prompts

    return _cached_defs(key, _build, nonblocking=nonblocking)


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


def opencode_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """OpenCode's ``/`` list: ``--command`` built-ins, custom commands, and skills."""
    home = Path.home()
    key = f"opencode_slash|{_folder_key(folder)}|{_folder_key(home)}"

    def _build() -> list[Suggestion]:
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
        user_root = home / ".config" / "opencode"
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

    return _cached_defs(key, _build, nonblocking=nonblocking)


def kimi_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Kimi Code's ``/`` list: native headless ``/goal`` and disk skills."""
    home = Path.home()
    key = f"kimi_slash|{_folder_key(folder)}|{_folder_key(home)}"

    def _build() -> list[Suggestion]:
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
        for root in (home / ".kimi-code", home / ".agents"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
            )
        return builtins + rows

    return _cached_defs(key, _build, nonblocking=nonblocking)


def cursor_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """Cursor CLI's ``/`` list: custom commands and skills on disk."""
    home = Path.home()
    key = f"cursor_slash|{_folder_key(folder)}|{_folder_key(home)}"

    def _build() -> list[Suggestion]:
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

    return _cached_defs(key, _build, nonblocking=nonblocking)


def devin_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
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
    home = Path.home()
    disk_key = f"devin_disk_skills|{_folder_key(folder)}|{_folder_key(home)}"

    def _build_disk() -> list[Suggestion]:
        disk_seen: set[str] = set()
        disk_rows: list[Suggestion] = []
        if folder is not None:
            disk_rows += _definition_rows(
                _skill_dirs(folder / ".agents" / "skills"),
                kind="skill",
                group=GROUP_PROJECT,
                seen=disk_seen,
            )
        disk_rows += _definition_rows(
            _skill_dirs(home / ".agents" / "skills"),
            kind="skill",
            group=GROUP_ACCOUNT,
            seen=disk_seen,
        )
        return disk_rows

    for disk_row in _cached_defs(disk_key, _build_disk, nonblocking=nonblocking):
        if disk_row.value not in seen:
            seen.add(disk_row.value)
            rows.append(disk_row)
    return rows


def dsh_slash(folder: Path | None, *, nonblocking: bool = False) -> list[Suggestion]:
    """DeepSeek Harness's ``/`` list: skills natively resolved by ``dsh-tool-skill``."""
    home = Path.home()
    dsh_dir = _dsh_home()
    key = f"dsh_slash|{_folder_key(folder)}|{_folder_key(home)}|{_folder_key(dsh_dir)}"

    def _build() -> list[Suggestion]:
        seen: set[str] = set()
        rows: list[Suggestion] = []
        if folder is not None:
            for root in (folder / ".dsh", folder / ".agents"):
                rows += _definition_rows(
                    _skill_dirs(root / "skills"), kind="skill", group=GROUP_PROJECT, seen=seen
                )
        for root in (dsh_dir, home / ".agents"):
            rows += _definition_rows(
                _skill_dirs(root / "skills"), kind="skill", group=GROUP_ACCOUNT, seen=seen
            )
        return rows

    return _cached_defs(key, _build, nonblocking=nonblocking)


def _provider_slash(
    runner: str, folder: Path | None, *, surface: str, nonblocking: bool = False
) -> list[Suggestion]:
    """Combine thread-owned slash commands with provider-specific commands/skills."""
    provider_rows: list[Suggestion]
    if runner == "agy-cli":
        provider_rows = agy_slash(folder, nonblocking=nonblocking)
    elif runner == "codex-cli":
        provider_rows = codex_slash(folder, nonblocking=nonblocking)
    elif runner == "grok-cli":
        provider_rows = grok_slash(folder, nonblocking=nonblocking)
    elif runner == "opencode-cli":
        provider_rows = opencode_slash(folder, nonblocking=nonblocking)
    elif runner == "kimi-cli":
        provider_rows = kimi_slash(folder, nonblocking=nonblocking)
    elif runner == "cursor-cli":
        provider_rows = cursor_slash(folder, nonblocking=nonblocking)
    elif runner == "devin-cli":
        provider_rows = devin_slash(folder, nonblocking=nonblocking)
    elif runner == "dsh-cli":
        provider_rows = dsh_slash(folder, nonblocking=nonblocking)
    else:
        provider_rows = claude_slash(folder, nonblocking=nonblocking)
    if surface == "agent":
        from dodaios.agent_chat import thread_commands

        commands = _merge_unique([thread_commands.suggestions_for(runner), provider_rows])
        if SKILL_REF in triggers_for(runner):
            reserved = {name.casefold() for row in commands for name in (row.value, *row.aliases)}
            for skill in codex_skills(folder, nonblocking=nonblocking):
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


def _filter_definitions(rows: list[Suggestion], query: str) -> list[Suggestion]:
    """Prefix matches first, then substring — on the value, the label, an alias, or the hint.

    A single letter sits inside almost every description ("x" in "X-Marketing",
    "xAI", "codex", "dropbox"), so single-character queries stay strictly
    alphabetical: only a value or label starting with that letter may match.
    """
    if not query:
        return rows
    q = query.lower()
    single = len(q) <= 1
    ranked: list[tuple[int, str, str, int, Suggestion]] = []
    for idx, row in enumerate(rows):
        value = row.value.lower()
        label = row.label.lower()
        aliases = [alias.lower() for alias in row.aliases]
        if value.startswith(q) or label.startswith(q):
            score = 0
        elif any(alias.startswith(q) for alias in aliases):
            # ``/cost`` finds ``/usage``, as it does in the CLI.
            score = 1
        elif single:
            continue
        elif q in value or q in label:
            score = 2
        elif q in row.hint.lower():
            score = 3
        else:
            continue
        ranked.append((score, value, label, idx, row))
    ranked.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
    return [row for _, _, _, _, row in ranked]


# ------------------------------------------------------------------- files


@dataclass(frozen=True, slots=True)
class _FileEntry:
    path: str  # POSIX, relative to the folder; folders end in "/"
    name: str
    is_dir: bool
    depth: int
    name_lower: str = ""
    path_lower: str = ""
    parent_hint: str = ""


def _make_file_entry(path: str, name: str, is_dir: bool, depth: int) -> _FileEntry:
    parent_hint = str(PurePosixPath(path).parent) if depth > 0 else ""
    return _FileEntry(
        path=path,
        name=name,
        is_dir=is_dir,
        depth=depth,
        name_lower=name.lower(),
        path_lower=path.lower(),
        parent_hint=parent_hint,
    )


#: folder -> (walked_at, entries, truncated)
_walk_cache: dict[str, tuple[float, list[_FileEntry], bool]] = {}
_walk_locks: dict[str, threading.Lock] = {}
_walk_refreshing: set[str] = set()
_walk_guard: Final[threading.Lock] = threading.Lock()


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
            entry = _make_file_entry(rel + "/", rel.rsplit("/", 1)[-1], True, rel.count("/"))
            folders.setdefault(entry.path, entry)
            continue
        parts = rel.split("/")
        files.append(_make_file_entry(rel, parts[-1], False, len(parts) - 1))
        for i in range(1, len(parts)):
            key = "/".join(parts[:i]) + "/"
            if key not in folders:
                folders[key] = _make_file_entry(key, parts[i - 1], True, i - 1)
    entries = list(folders.values()) + files
    entries.sort(key=lambda e: (e.depth, not e.is_dir, e.path_lower))
    return entries, truncated


def _walk(folder: Path) -> tuple[list[_FileEntry], bool]:
    """Breadth-first, bounded listing of ``folder``: near things first (the no-git fallback)."""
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
            if is_dir and _skip_dir(entry.name):
                continue
            if is_dir and rel.startswith(".") and entry.name in _SKIP_UNDER_DOT_DIRS:
                continue
            if not is_dir and entry.name.startswith("."):
                continue
            child_rel = f"{rel}{entry.name}"
            if is_dir:
                entries.append(_make_file_entry(child_rel + "/", entry.name, True, depth))
                if depth + 1 < _MAX_WALK_DEPTH:
                    queue.append((Path(entry.path), child_rel + "/", depth + 1))
            else:
                entries.append(_make_file_entry(child_rel, entry.name, False, depth))
    return entries, truncated


def _safe_is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:  # an entry that vanished mid-scan is treated as a file and drops out
        return False


def _scan_and_store_folder(folder: Path, key: str) -> tuple[list[_FileEntry], bool]:
    with _walk_guard:
        lock = _walk_locks.setdefault(key, threading.Lock())
    with lock:
        now = time.monotonic()
        cached = _walk_cache.get(key)
        if cached and now - cached[0] < _WALK_TTL_S:
            return cached[1], cached[2]
        listed = _git_entries(folder)
        entries, truncated = listed if listed is not None else _walk(folder)
        done_at = time.monotonic()
        with _walk_guard:
            if key not in _walk_cache and len(_walk_cache) >= _MAX_CACHED_FOLDERS:
                oldest = min(_walk_cache, key=lambda k: _walk_cache[k][0])
                _walk_cache.pop(oldest, None)
            _walk_cache[key] = (done_at, entries, truncated)
        return entries, truncated


def _schedule_folder_refresh(folder: Path, key: str) -> None:
    with _walk_guard:
        if key in _walk_refreshing:
            return
        _walk_refreshing.add(key)

    def _run() -> None:
        try:
            _scan_and_store_folder(folder, key)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            log.debug("typeahead: background folder refresh failed for %s", folder, exc_info=True)
        finally:
            with _walk_guard:
                _walk_refreshing.discard(key)

    threading.Thread(target=_run, name="typeahead-walk-refresh", daemon=True).start()


def _entries_for(folder: Path, *, nonblocking: bool = False) -> tuple[list[_FileEntry], bool]:
    key = str(folder)
    now = time.monotonic()
    cached = _walk_cache.get(key)
    if cached:
        age = now - cached[0]
        if age < _WALK_TTL_S:
            return cached[1], cached[2]
        if nonblocking and age < _WALK_STALE_TTL_S:
            _schedule_folder_refresh(folder, key)
            return cached[1], cached[2]
    return _scan_and_store_folder(folder, key)


def forget_folder(folder: str | Path | None = None) -> None:
    """Drop the cached walk (all folders when none is named) — tests and file changes."""
    with _walk_guard:
        if folder is None:
            _walk_cache.clear()
            _walk_refreshing.clear()
        else:
            key = str(Path(folder).expanduser())
            _walk_cache.pop(key, None)
            _walk_refreshing.discard(key)
    with _DEF_GUARD:
        if folder is None:
            _DEF_CACHE.clear()
            _DEF_REFRESHING.clear()
        else:
            needle = _folder_key(Path(folder).expanduser())
            for cache_key in [k for k in _DEF_CACHE if needle and needle in k]:
                _DEF_CACHE.pop(cache_key, None)


def _subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _walk_ignored_matches(folder: Path, query_lower: str, *, limit: int) -> list[_FileEntry]:
    """Bounded breadth-first search for exact-name hits in gitignored/build dirs.

    Used only when resolving a clicked chat path that did not appear in the
    regular git/project index (for example a built asset under ``dist/``).
    Still skips VCS, dependency, cache and OS-guarded trees so it stays fast.
    """
    from dodaios.agentic_ide.folders import consent_guarded_dirs

    guarded = consent_guarded_dirs(folder)
    if str(folder) in guarded:
        return []
    hits: list[_FileEntry] = []
    started = time.monotonic()
    queue: deque[tuple[Path, str, int]] = deque([(folder, "", 0)])
    while queue and len(hits) < limit:
        if time.monotonic() - started > _IGNORED_SEARCH_SECONDS:
            break
        current, rel, depth = queue.popleft()
        try:
            with os.scandir(current) as it:
                listed = sorted(it, key=lambda e: (not _safe_is_dir(e), e.name.lower()))
        except OSError:  # unreadable directory is skipped; sibling branches still search
            continue
        for entry in listed:
            is_dir = _safe_is_dir(entry)
            name_lower = entry.name.lower()
            child_rel = f"{rel}{entry.name}"
            if is_dir:
                if entry.name in _IGNORED_SEARCH_SKIP_DIRS:
                    continue
                if entry.name.startswith(".") and entry.name not in _VISIBLE_DOT_DIRS:
                    continue
                if rel.startswith(".") and entry.name in _SKIP_UNDER_DOT_DIRS:
                    continue
                if entry.path in guarded:
                    continue
                if name_lower == query_lower:
                    hits.append(_make_file_entry(child_rel + "/", entry.name, True, depth))
                    if len(hits) >= limit:
                        break
                if depth + 1 < _MAX_WALK_DEPTH:
                    queue.append((Path(entry.path), child_rel + "/", depth + 1))
            elif name_lower == query_lower:
                hits.append(_make_file_entry(child_rel, entry.name, False, depth))
                if len(hits) >= limit:
                    break
    hits.sort(key=lambda e: (e.depth, not e.is_dir, e.path_lower or e.path.lower()))
    return hits[:limit]


def _subsequence_matches(
    entries: list[_FileEntry], q: str, seen_direct: set[int]
) -> list[_FileEntry]:
    q0 = q[0]
    q_len = len(q)
    out: list[_FileEntry] = []
    for e in entries:
        if id(e) in seen_direct:
            continue
        name = e.name_lower or e.name.lower()
        if len(name) >= q_len and q0 in name and _subsequence(q, name):
            out.append(e)
    return out


def _rank_file_entries(entries: list[_FileEntry], q: str, limit: int) -> list[_FileEntry]:
    """Rank cached project entries against a lowercased query."""
    if not q:
        return entries[:limit]
    b0: list[_FileEntry] = []
    b1: list[_FileEntry] = []
    b2: list[_FileEntry] = []
    for e in entries:
        name = e.name_lower or e.name.lower()
        path = e.path_lower or e.path.lower()
        if name.startswith(q):
            b0.append(e)
        elif q in name:
            b1.append(e)
        elif q in path:
            b2.append(e)
    buckets = [b0, b1, b2]
    if len(q) >= 3 and len(b0) + len(b1) + len(b2) < limit:
        seen_direct = {id(e) for b in buckets for e in b}
        buckets.append(_subsequence_matches(entries, q, seen_direct))
    picked: list[_FileEntry] = []
    for bucket in buckets:
        if not bucket:
            continue
        bucket.sort(key=lambda e: (e.depth, e.path_lower or e.path.lower()))
        picked.extend(bucket[: limit - len(picked)])
        if len(picked) >= limit:
            break
    return picked


def _merge_ignored_matches(
    folder: Path, q: str, picked: list[_FileEntry], limit: int
) -> list[_FileEntry]:
    """Add exact-name matches from gitignored/build directories when none were found."""
    if not q or any((e.name_lower or e.name.lower()) == q for e in picked):
        return picked
    extra = _walk_ignored_matches(folder, q, limit=limit)
    if not extra:
        return picked
    seen = {e.path for e in extra}
    return (extra + [e for e in picked if e.path not in seen])[:limit]


def file_suggestions(
    folder: Path | None,
    query: str,
    *,
    limit: int = 40,
    include_ignored: bool = False,
    nonblocking: bool = False,
) -> list[Suggestion]:
    """Files and folders under ``folder`` matching ``query``, nearest and best first.

    Empty query: the top of the tree in walk order. Otherwise ranked — a name
    that starts with the query, a name that contains it, a path that
    contains it, a path where its letters appear in order — and within a
    rank the shallower path wins, so ``src/app.py`` beats ``vendor/x/app.py``.
    The letters-in-order match is on the name alone and from three letters
    up: on a whole path almost any word matches, which is noise, not help.
    When ``include_ignored`` is True and the regular index has no exact name
    match for ``query``, falls back to a bounded search that enters build and
    gitignored output directories (still skipping ``node_modules``, ``.git``,
    virtualenvs and caches).
    """
    if folder is None:
        return []
    try:
        if not folder.is_dir():
            return []
    except OSError:  # an unreadable folder has no files to offer
        return []
    entries, _ = _entries_for(folder, nonblocking=nonblocking)
    q = query.strip().lower().replace("\\", "/")
    picked = _rank_file_entries(entries, q, limit)
    if include_ignored:
        picked = _merge_ignored_matches(folder, q, picked, limit)
    return [
        Suggestion(
            value=e.path,
            label=e.name + ("/" if e.is_dir else ""),
            hint=e.parent_hint or (str(PurePosixPath(e.path).parent) if e.depth > 0 else ""),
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
