"""The old ``dodaios.ui.web.schema`` hands out the very objects that moved.

Nothing is copied or wrapped: each public name of the old module is the same object
as the one in ``dodaios.channels.ws_schema``, and the old module defines nothing
itself. The lazy names of ``dodaios.ui.web`` resolve to the same objects too.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import types

OLD = "dodaios.ui.web.schema"
NEW = "dodaios.channels.ws_schema"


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


def test_every_public_name_is_the_same_object() -> None:
    old_module, new_module = importlib.import_module(OLD), importlib.import_module(NEW)
    assert _public(old_module)
    for name in _public(old_module):
        assert getattr(old_module, name) is getattr(new_module, name), name
    assert sorted(old_module.__all__) == sorted(_public(old_module))


def test_the_old_module_defines_nothing() -> None:
    old_module = importlib.import_module(OLD)
    for name, value in vars(old_module).items():
        if inspect.isfunction(value) or inspect.isclass(value):
            assert value.__module__ == NEW, name


def test_every_public_name_of_the_new_module_is_still_reachable_at_the_old_path() -> None:
    old_module, new_module = importlib.import_module(OLD), importlib.import_module(NEW)
    wanted = _defined_public(new_module)
    assert wanted
    assert [name for name in wanted if not hasattr(old_module, name)] == []


def test_the_lazy_names_of_the_web_package_are_the_moved_objects() -> None:
    web = importlib.import_module("dodaios.ui.web")
    new_module = importlib.import_module(NEW)
    lazy = ("WSCommand", "WSEventEnvelope", "WSMessageIn", "WSWelcome", "event_to_ws_envelope")
    for name in lazy:
        assert getattr(web, name) is getattr(new_module, name), name
