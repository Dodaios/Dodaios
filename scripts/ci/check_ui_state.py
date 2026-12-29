"""UI-state ratchet: nothing a person can set in the window alone, unnoticed by agents.

A coding agent changes the app through its REST routes. What lives only in the window
(a value in localStorage, a key in the coding view, an entry of the command palette, a
side-panel tab) is out of its reach, and nobody notices until someone asks for it. So
each of these is either reachable, listed in ``ui-state.json`` with how::

    "route: PUT /api/settings/appearance"   an app action does it
    "command: sidebar"                      a field of /api/ui/open or /api/ui/layout
    "tool: workspace-orchestrate"           an agent tool does it
    "local: a size set by dragging"         why an agent has no use for it

or counted here as ``path::kind:name``. The baseline holds the ones without a way yet.
A side-panel tab that /api/ui/layout can open needs no entry. That a listed route is
offered is checked by ``tests/integration/test_app_action_catalog.py``; this gate is
covered by ``tests/unit/ci/test_ui_state_gate.py``.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _ratchet as r  # noqa: E402

FRONTEND = "dodaios/ui/web/frontend/src"
MAPPING = "ui-state.json"

# A key by the house prefix wherever it is written, any other name where it is stored.
# A key built from parts counts by its fixed start.
_PREFIXED = re.compile(r"[\"'`]((?:jarvis|dodaios)\.[A-Za-z][\w.:-]*)")
_CONST = re.compile(r"\bconst\s+(\w+)(?:\s*:\s*string)?\s*=\s*[\"'`]([^\"'`$\n]+)")
_STORED = re.compile(
    r"(?:\blocalStorage\??\.setItem|\bstoredValue(?:<[^>]*>)?)\(\s*"
    r"(?:(?:`\$\{)?(\w+)\b(?!\()|[\"'`]([^\"'`$\n]+))"
    r"|\bstorageKey(?:=\{|:\s*|=)\s*(?:(\w+)\b|[\"'`]([^\"'`$\n]+))"
)
_COMMENT_START = ("//", "/*", "*")

#: Lists of named actions: the file, the declaration they stand in, one name.
_LISTS: dict[str, tuple[str, str, str]] = {
    "ide-key": (
        "components/agentic/ideHotkeys.ts",
        r"export type IdeHotkeyAction =(.*?);\n\n",
        r"kind: \"([\w-]+)\"",
    ),
    "palette": (
        "components/command/GlobalCommandPalette.tsx",
        r"(.*)",
        r"id: \"action:([\w-]+)\"",
    ),
    "side-panel-tab": (
        "store/ideSidePanel.ts",
        r"SIDE_PANEL_TAB_IDS[^=]*= \[(.*?)\]",
        r"\"([\w-]+)\"",
    ),
}


def storage_keys(source: str) -> set[str]:
    """The localStorage keys a module names; a name that is only a parameter is not one."""
    code = "\n".join(
        line for line in source.splitlines() if not line.lstrip().startswith(_COMMENT_START)
    )
    names = dict(_CONST.findall(code))
    keys = set(_PREFIXED.findall(code))
    for const, literal, prop, prop_literal in _STORED.findall(code):
        if key := literal or prop_literal or names.get(const or prop):
            keys.add(key)
    return keys


def listed(kind: str) -> tuple[Path, list[str]]:
    """The names in one of ``_LISTS``; an empty list would make the gate pass for nothing."""
    file, block, name = _LISTS[kind]
    path = r.REPO / FRONTEND / file
    found = re.search(block, r.read_text(path), re.DOTALL) if path.exists() else None
    names = re.findall(name, found[1]) if found else []
    if not names:
        raise RuntimeError(f"{file}: no {kind} names found. Update _LISTS in this script.")
    return path, names


def ui_commands() -> dict[str, set[str]]:
    """The fields of the two UI-command routes with their values, from the generated contract."""
    source = r.read_text(r.REPO / FRONTEND / "schema/generated.ts")
    fields: dict[str, set[str]] = {}
    for name in ("UiOpenContract", "UiLayoutContract"):
        body = re.search(rf"export interface {name} \{{(.*?)\n\}}", source, re.DOTALL)
        for field, kind in re.findall(r"^  (\w+)\?: (.*);$", body[1] if body else "", re.MULTILINE):
            fields[field] = set(re.findall(r"\"([\w-]+)\"", kind))
    return fields


def mapping(commands: dict[str, set[str]]) -> dict[str, dict[str, str]]:
    """``ui-state.json``; an entry that names no way at all, or an unknown one, is an error."""
    kinds = json.loads((r.CI_DIR / MAPPING).read_text(encoding="utf-8"))
    kinds.pop("_comment", None)
    for kind, entries in kinds.items():
        for name, how in entries.items():
            way, _, what = how.partition(": ")
            if way not in ("route", "command", "tool", "local") or not what.strip():
                raise RuntimeError(
                    f"{MAPPING}: {kind} {name}: write how it is reached, not {how!r}."
                )
            if way == "command" and what not in commands:
                raise RuntimeError(f"{MAPPING}: {kind} {name}: there is no UI command {what!r}.")
    return kinds


def found() -> Iterator[tuple[Path, str, str]]:
    for path in r.walk_files(FRONTEND, (".ts", ".tsx")):
        if not r.is_test_path(path) and not path.name.endswith(".d.ts"):
            for key in storage_keys(r.read_text(path)):
                yield path, "storage", key
    for kind in _LISTS:
        path, names = listed(kind)
        for name in names:
            yield path, kind, name


def scan() -> dict[str, int]:
    commands = ui_commands()
    known = mapping(commands)
    tabs = commands.get("side_panel", set())
    return {
        f"{r.rel(path)}::{kind}:{name}": 1
        for path, kind, name in found()
        if name not in known.get(kind, {}) and not (kind == "side-panel-tab" and name in tabs)
    }


def main(argv: list[str] | None = None) -> int:
    return r.run(
        "ui-state",
        scan,
        "ui-state-baseline.json",
        "window-only states",
        "What a person can set in the window, an agent can reach too.",
        f"give it a REST route or a field in dodaios/ui/web/ui_command_routes.py and "
        f"src/lib/uiCommands.ts, then name it in scripts/ci/{MAPPING}; or say there in one "
        "line why an agent has no use for it.",
        argv,
    )


if __name__ == "__main__":
    sys.exit(main())
