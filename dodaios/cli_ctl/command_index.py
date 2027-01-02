"""The `jarvisctl` command tree as plain data — what the brain's CLI tool shows.

Why this exists (voice session 2026-08-18 17:51): the brain wanted to create a
skill, knew `cli_jarvisctl` existed and nothing about its commands, and spent
three tool rounds — `jarvisctl --help`, `jarvisctl skills --help`,
`jarvisctl skills draft --help` — reading help text until the 45 s loop
deadline ended the turn. The CLI catalog gives the tool six example commands;
everything else the model had to discover at the user's expense, one slow
provider round per `--help`. That is not a skills problem: it is the same for
workflows, tasks, wiki, board, contacts, missions — every group the CLI
has and the model cannot see.

So the tool description carries the whole tree: one line per group, the
command names, and for the commands a spoken request most often lands on, the
argument shape in angle brackets. Roughly 1.6 k characters — the price of one
tool schema, paid once per prompt build, against several `--help` rounds paid
per turn.

Static on purpose. Importing ``dodaios.cli_ctl.__main__`` costs ~5 s on a cold
process (Typer plus every command module), which has no place on the brain
build path (AP-26). Drift is impossible to miss instead of impossible to make:
``tests/unit/cli_ctl/test_command_index_parity.py`` walks the live Typer app
and fails the moment a group or command name here disagrees with it.
"""

from __future__ import annotations

from dodaios.core.branding import CONTROL_CLI_COMMAND_NAME

#: ``group -> (command, ...)``. A command may carry an argument hint after a
#: space (``'create "<what it should do>" [--name --trigger --schedule]'``);
#: the parity test compares only the first token. Order: the groups a spoken
#: request most often needs first, then the rest alphabetically.
COMMAND_INDEX: dict[str, tuple[str, ...]] = {
    "skills": (
        "list",
        "show <name>",
        'create "<what it should do>" [--name --trigger --schedule --language]',
        'draft "<what it should do>"',
        "commit --draft <json>",
        "enable <name>",
        "disable <name>",
        "reload",
        "import <folder-or-url>",
        'catalog-search "<query>"',
        "catalog-install <name> --source-url --title",
    ),
    "brain": (
        "status",
        "list",
        "switch <provider>",
        "subagent-switch <provider>",
        "test <provider>",
        "deep-model",
    ),
    "config": (
        "get <key>",
        "list",
        "set <key> <value>",
        "confirm <id> --yes",
        "reject <id>",
        "language get",
        "language set <de|en|es>",
    ),
    "missions": (
        "list",
        "show <id>",
        "result <id>",
        "tool-approvals",
        "approve-tool",
        "deny-tool",
        "dispatch",
        "cancel <id>",
        "rerun <id>",
        "kill <id>",
    ),
    "tasks": ("list", "get <id>", "create", "cancel <id>", "delete <id>"),
    "workflows": ("list", "show <id>", "create", "run <id>", "delete <id>", "run-history"),
    "sessions": (
        "command",
        "control",
        "list",
        "latest-turn",
        "show <id>",
        "delete <id>",
        "resume <id>",
        'speak "<text>"',
    ),
    "outputs": (
        "list",
        "plan",
        "files <slug>",
        "graph",
        "openers",
        "open-with",
        "preferred-opener",
    ),
    "contacts": ("list", "show <name>", "add", "edit <name>", "delete <name>", "import", "export"),
    "board": ("summary", "heatmap", "records", "achievements", "bio", "bio-regenerate", "profile"),
    "docs": ("list", "tree", 'search "<query>"', "show <path>"),
    "costs": ("summary", "entries", "rates"),
    "system": ("restart", "audio-devices", "status"),
    # For a terminal agent; the assistant has the same two as tools of its own.
    "actions": ("find (you: the find-app-action tool)", "run"),
    "auth": ("login", "status", "logout"),
    "clis": (
        "list",
        "show <name>",
        "check <name>",
        "install <name>",
        "connect <name>",
        "disconnect <name>",
        "usage",
        "usage-stats",
    ),
    "commands": ("list", "show <id>"),
    "computer-use": ("start", "list", "show <id>", "cancel <id>", "cancel-all"),
    "friends": (
        "list",
        "show <name>",
        "add",
        "edit <name>",
        "delete <name>",
        "messages <name>",
        'message <name> "<text>"',
    ),
    "frontier": ("pending", "ack"),
    "ide": ("rename-terminal", "close-terminals", "archive-terminal", "move-terminal"),
    "local-models": (
        "assistant setup",
        "assistant diagnose",
        "assistant test",
        "assistant benchmarks",
        "assistant health",
        "assistant session",
        "roles list",
        "roles set <role> <model>",
        "models list",
        "models show <model>",
        "models unload <model> --yes",
        "models delete <model> --yes",
        "options get <model>",
        "options set <model> <key=value ...>",
        "options clear <model>",
        "options suggest <model>",
        'catalog search "<query>"',
        "catalog tags <model>",
        "catalog recommended",
        'hf search "<query>"',
        "hf files <user> <repo>",
        "hf pull <user> <repo> [--quant]",
        "hf enable [on|off]",
        "server status",
        "server stop --yes",
        "server test <url>",
        "server verify",
        "server autostart [on|off]",
        "server log [--lines]",
        "server env-guide [--os]",
    ),
    "marketplace": (
        "install <id>",
        "remove <id>",
        "browse",
        "list",
        "connect-pat",
        "connect-start",
        "connect-poll",
        "disconnect <id>",
    ),
    "mcps": (
        "list",
        "enable <name>",
        "disable <name>",
        "check <name>",
        "import-claude-desktop",
        "delete <name>",
    ),
    "permissions": ("status", "request", "open-settings", "reset"),
    "socials": ("list", "add", "edit", "delete"),
    "telephony": ("status", "config", "outbound"),
}

#: What the app keeps from the assistant (``app_actions.catalog.is_kept``), and what
#: asks the person first outside Bypass, which a command cannot (``route_classes``). Only the
#: assistant's tool shows this index, so it leaves these out.
KEPT_COMMANDS: dict[str, frozenset[str]] = {
    "brain": frozenset({"switch"}),
    "clis": frozenset({"connect", "disconnect"}),
    "computer-use": frozenset({"start", "cancel", "cancel-all"}),
    "config": frozenset({"get", "list", "set", "confirm", "reject"}),
    "contacts": frozenset({"delete"}),
    "friends": frozenset({"delete", "message"}),
    "ide": frozenset({"close-terminals"}),
    "marketplace": frozenset({"install", "connect-pat", "remove", "disconnect"}),
    "mcps": frozenset({"enable", "check", "import-claude-desktop", "delete"}),
    "missions": frozenset({"approve-tool", "deny-tool", "dispatch", "cancel", "rerun", "kill"}),
    "permissions": frozenset({"request", "open-settings"}),
    "sessions": frozenset({"command", "delete"}),
    "skills": frozenset({"enable", "catalog-install"}),
    "socials": frozenset({"delete"}),
    "system": frozenset({"restart"}),
    "tasks": frozenset({"create", "cancel", "delete"}),
    "telephony": frozenset({"config", "outbound"}),
    "workflows": frozenset({"create", "delete"}),
}

#: Of these, what the person does themselves: refused to the assistant in every mode.
PERSONS_COMMANDS: dict[str, frozenset[str]] = {
    "brain": frozenset({"switch"}),
    "clis": frozenset({"connect"}),
    "config": frozenset({"get", "list", "set", "confirm", "reject", "language"}),
    "marketplace": frozenset({"install", "connect-pat"}),
    "mcps": frozenset({"enable", "check", "import-claude-desktop"}),
    "missions": frozenset({"approve-tool", "deny-tool"}),
    "skills": frozenset({"enable"}),
    "telephony": frozenset({"config"}),
}

#: Top-level commands that are not in a group.
TOP_LEVEL_COMMANDS: tuple[str, ...] = ("version", "refresh")


def command_names(group: str) -> tuple[str, ...]:
    """The bare command names of ``group`` (hints stripped)."""
    return tuple(entry.split(" ", 1)[0] for entry in COMMAND_INDEX.get(group, ()))


def render_command_index() -> str:
    """The tree as the tool description shows it — one line per group."""
    lines = [
        f"Command index (`{CONTROL_CLI_COMMAND_NAME} <group> <command> [args]`; call the command"
        " directly; do not spend rounds on --help):",
    ]
    for group, commands in COMMAND_INDEX.items():
        kept = KEPT_COMMANDS.get(group, frozenset())
        lines.append(
            f"  {group}: " + ", ".join(c for c in commands if c.split(" ", 1)[0] not in kept)
        )
    lines.append("  top-level: " + ", ".join(TOP_LEVEL_COMMANDS))
    return "\n".join(lines)


__all__ = [
    "COMMAND_INDEX",
    "KEPT_COMMANDS",
    "PERSONS_COMMANDS",
    "TOP_LEVEL_COMMANDS",
    "command_names",
    "render_command_index",
]
