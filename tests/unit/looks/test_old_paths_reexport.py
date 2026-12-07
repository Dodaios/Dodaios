"""The old look modules in ``dodaios.ui.looks`` hand out the very objects that moved.

Nothing is copied or wrapped: each public name of an old module is the same object as
the one in ``dodaios.looks``, and the old module defines nothing itself.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import types
from pathlib import Path

import pytest

PAIRS = [
    ("dodaios.ui.looks.manifest", "dodaios.looks.manifest"),
    ("dodaios.ui.looks.loader", "dodaios.looks.loader"),
    ("dodaios.ui.looks.install", "dodaios.looks.install"),
]


def _public(module: types.ModuleType) -> list[str]:
    return [name for name in vars(module) if not name.startswith("_") and name != "annotations"]


def _defined_public(module: types.ModuleType) -> list[str]:
    """Public names the new module binds at top level itself, not the ones it imports."""
    tree = ast.parse(inspect.getsource(module))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names += [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.append(node.target.id)
    return [name for name in names if not name.startswith("_")]


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_every_public_name_is_the_same_object(old: str, new: str) -> None:
    old_module, new_module = importlib.import_module(old), importlib.import_module(new)
    assert _public(old_module)
    for name in _public(old_module):
        assert getattr(old_module, name) is getattr(new_module, name), name
    assert sorted(old_module.__all__) == sorted(_public(old_module))


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_the_old_module_defines_nothing(old: str, new: str) -> None:
    old_module = importlib.import_module(old)
    for name, value in vars(old_module).items():
        if inspect.isfunction(value) or inspect.isclass(value):
            assert value.__module__ == new, name


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_every_public_name_of_the_new_module_is_still_reachable_at_the_old_path(
    old: str, new: str
) -> None:
    old_module, new_module = importlib.import_module(old), importlib.import_module(new)
    wanted = _defined_public(new_module)
    assert wanted
    assert [name for name in wanted if not hasattr(old_module, name)] == []


def test_the_built_in_looks_ship_beside_the_moved_loader(tmp_path: Path) -> None:
    from dodaios.looks import loader

    assert (loader.builtin_root() / "pulse-ring" / loader.MANIFEST_NAME).is_file()
    assert [m.id for m in loader.list_looks(data_dir=tmp_path) if m.builtin] == ["pulse-ring"]
