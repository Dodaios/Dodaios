"""The static `jarvisctl` command index equals the live Typer app.

The brain's ``cli_jarvisctl`` tool shows ``dodaios.cli_ctl.command_index`` in
its description so the model calls commands directly instead of reading
``--help`` for several rounds. Static data can drift; this test walks the real
Typer app (the ~5 s import is fine in a test, not on the brain build path) and
fails on any group or command that disagrees in either direction.
"""
from __future__ import annotations

import ast
import inspect
import re
import textwrap

from dodaios.app_actions.catalog import is_excluded
from dodaios.app_actions.route_classes import RUNS_FREELY
from dodaios.cli_ctl.command_index import (
    COMMAND_INDEX,
    KEPT_COMMANDS,
    PERSONS_COMMANDS,
    TOP_LEVEL_COMMANDS,
    command_names,
    render_command_index,
)


def _live_tree() -> tuple[dict[str, set[str]], set[str]]:
    from dodaios.cli_ctl.__main__ import app

    groups: dict[str, set[str]] = {}
    top: set[str] = set()

    def _name(cmd) -> str:  # noqa: ANN001
        return cmd.name or cmd.callback.__name__.replace("_", "-")

    for cmd in app.registered_commands:
        top.add(_name(cmd))
    for group in app.registered_groups:
        names: set[str] = set()
        inst = group.typer_instance
        for cmd in inst.registered_commands:
            names.add(_name(cmd))
        # One level of nesting is enough for this CLI (config language get/set).
        for sub in inst.registered_groups:
            for cmd in sub.typer_instance.registered_commands:
                names.add(f"{sub.name} {_name(cmd)}")
        groups[group.name] = names
    return groups, top


def test_every_live_group_and_command_is_in_the_index() -> None:
    live, top = _live_tree()
    assert set(live) == set(COMMAND_INDEX), (
        f"groups differ — live-only: {set(live) - set(COMMAND_INDEX)}, "
        f"index-only: {set(COMMAND_INDEX) - set(live)}"
    )
    for group, names in live.items():
        indexed = set()
        for entry in COMMAND_INDEX[group]:
            # A nested command keeps its sub-group word ("language get").
            parts = entry.split(" ")
            if len(parts) > 1 and f"{parts[0]} {parts[1]}" in names:
                indexed.add(f"{parts[0]} {parts[1]}")
            else:
                indexed.add(parts[0])
        assert indexed == names, (
            f"{group}: live-only {names - indexed}, index-only {indexed - names}"
        )
    assert top == set(TOP_LEVEL_COMMANDS)


def test_render_is_compact_and_names_the_direct_call_rule() -> None:
    text = render_command_index()
    assert "skills:" in text and "disable <name>" in text
    assert "do not spend rounds on --help" in text
    assert len(text) < 3000, len(text)
    assert command_names("skills")[:2] == ("list", "show")


def _requests(callback) -> set[tuple[str, str]]:  # noqa: ANN001
    """``(method, path)`` pairs a command can ask for, read from its source: calling
    every command could change the machine the test runs on."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(callback)))
    texts = {
        "".join(str(p.value) if isinstance(p, ast.Constant) else "x" for p in node.values)
        if isinstance(node, ast.JoinedStr)
        else str(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.JoinedStr | ast.Constant)
    }
    methods = texts & {"GET", "POST", "PUT", "PATCH", "DELETE"}
    return {(m, path) for m in methods for path in texts if path.startswith("/api/")}


def _asks_first(method: str, path: str) -> bool:
    """A change without a template in the table asks the person, which a command cannot."""
    free = (re.sub(r"\{[^}]+\}", "x", entry) for entry in RUNS_FREELY)
    whole = not path.endswith("/")  # the fixed part of an f-string is no path
    return method != "GET" and whole and f"{method} {path}" not in free


def test_the_index_offers_no_command_the_app_refuses() -> None:
    from dodaios.cli_ctl.__main__ import app

    # The path of these two says nothing; their request carries a credential.
    refused = {("clis", "connect"), ("marketplace", "connect-pat")}
    persons = {*refused, ("config", "language")}  # a group of its own, all below /api/control
    seen = 0
    for group in app.registered_groups:
        for command in group.typer_instance.registered_commands:
            requests = _requests(command.callback) - {("GET", "/api/control/auth/probe")}
            seen += bool(requests)
            name = command.name or command.callback.__name__.replace("_", "-")
            if any(is_excluded(path, m) for m, path in requests):
                persons.add((group.name, name))
            if any(is_excluded(path, m) or _asks_first(m, path) for m, path in requests):
                refused.add((group.name, name))
    assert seen > 60
    assert refused == {(group, name) for group, names in KEPT_COMMANDS.items() for name in names}
    assert persons == {(g, name) for g, names in PERSONS_COMMANDS.items() for name in names}
    shown = {
        line.strip().split(": ", 1)[0]: {
            entry.split(" ", 1)[0] for entry in line.split(": ", 1)[1].split(", ")
        }
        for line in render_command_index().splitlines()[1:]
    }
    assert not [(group, name) for group, name in refused if name in shown[group]]
