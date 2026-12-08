"""The declared interfaces of the most-imported packages (W4.4).

Every exported name must resolve to the very object its source module holds, the
package import must load no more ``dodaios`` modules than it did before the lazy
exports, and a lazy export must not hide a submodule or freeze a patched value.
"""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

_REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO / "scripts" / "ci"))
import check_package_interfaces as gate  # noqa: E402

PACKAGES = gate.INTERFACE_PACKAGES


def _init_tree(package: str) -> ast.Module:
    path = _REPO / "dodaios" / package / "__init__.py"
    return ast.parse(path.read_text(encoding="utf-8-sig"))


def _literal(package: str, name: str):
    return gate._literal(_init_tree(package), name)


def _optional_extra_missing(exc: ImportError) -> bool:
    """True when the import failed on a third-party module, not on one of ours."""
    missing = getattr(exc, "name", None) or ""
    return not missing.startswith("dodaios")


@pytest.mark.parametrize("package", PACKAGES)
def test_every_exported_name_resolves(package: str) -> None:
    module = importlib.import_module(f"dodaios.{package}")
    skipped = []
    for name in _literal(package, "__all__"):
        try:
            if not hasattr(module, name):  # a submodule in __all__ is imported by `import *`
                importlib.import_module(f"dodaios.{package}.{name}")
        except ImportError as exc:
            if not _optional_extra_missing(exc):
                raise
            skipped.append(f"{name} (needs {exc.name})")
    if skipped:
        pytest.skip("optional extra not installed: " + ", ".join(skipped))


@pytest.mark.parametrize("package", PACKAGES)
def test_exported_name_is_the_object_of_its_source_module(package: str) -> None:
    table = dict(_literal(package, "_LAZY") or {})
    for name, (module, attr) in (_literal(package, "_EXPORTS") or {}).items():
        table[name] = module.lstrip(".") if module.startswith(".") else module
        assert attr == name
    pkg = importlib.import_module(f"dodaios.{package}")
    for name, rel in table.items():
        source = rel if rel.startswith("dodaios.") else f"dodaios.{package}.{rel}"
        try:
            expected = getattr(importlib.import_module(source), name)
        except ImportError as exc:
            if _optional_extra_missing(exc):
                continue
            raise
        assert getattr(pkg, name) is expected, f"dodaios.{package}.{name}"


def test_lazy_names_are_listed_by_dir() -> None:
    for package in PACKAGES:
        lazy = _literal(package, "_LAZY") or {}
        if lazy:
            assert set(lazy) <= set(dir(importlib.import_module(f"dodaios.{package}")))


# ---- no extra module is loaded by importing the package --------------------------

# Runs in a fresh interpreter. "real" imports the package; "stripped" executes its
# __init__ with everything this change added left out (``__all__``, ``_LAZY``, the
# TYPE_CHECKING blocks, ``__getattr__``/``__dir__`` and the helper import), which is
# what the file did before. Both print the dodaios modules the step loaded.
_PROBE = textwrap.dedent(
    """
    import ast, importlib, importlib.util, json, sys

    mode, package = sys.argv[1], sys.argv[2]
    import dodaios
    before = set(sys.modules)
    if mode == "real":
        importlib.import_module(package)
    else:
        pkg_dir = dodaios.__path__[0] + "/" + package.split(".")[1]
        path = pkg_dir + "/__init__.py"
        tree = ast.parse(open(path, encoding="utf-8-sig").read())
        drop = {"__all__", "_LAZY"}
        keep = []
        for node in tree.body:
            names = set()
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = {t.id for t in targets if isinstance(t, ast.Name)}
            if names & drop:
                continue
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
                continue
            if isinstance(node, ast.FunctionDef) and node.name in {"__getattr__", "__dir__"}:
                continue
            if isinstance(node, ast.ImportFrom) and node.module == "dodaios" and any(
                a.name in {"lazy_attr", "lazy_names"} for a in node.names
            ):
                continue
            keep.append(node)
        tree.body = keep
        spec = importlib.util.spec_from_file_location(
            package, path, submodule_search_locations=[pkg_dir]
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        exec(compile(tree, path, "exec"), module.__dict__)
    print(json.dumps(sorted(m for m in set(sys.modules) - before if m.startswith("dodaios"))))
    """
)


def loaded_modules(root: Path, mode: str, package: str) -> set[str]:
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _PROBE, mode, f"dodaios.{package}"],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root), "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=300,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return set(json.loads(proc.stdout.strip().splitlines()[-1]))


@pytest.mark.parametrize("package", PACKAGES)
def test_importing_the_package_loads_no_extra_module(package: str) -> None:
    real = loaded_modules(_REPO, "real", package)
    stripped = loaded_modules(_REPO, "stripped", package)
    assert real == stripped, sorted(real ^ stripped)


# ---- submodules and patching keep working ----------------------------------------


def _lazy_pair() -> tuple[str, str, str]:
    """A package with lazy exports, one of them, and the module that defines it."""
    for package in PACKAGES:
        for name, rel in (_literal(package, "_LAZY") or {}).items():
            return package, name, rel
    raise AssertionError("no package has lazy exports")


def test_submodule_imports_and_patching_still_work() -> None:
    from unittest import mock

    package, name, rel = _lazy_pair()
    dotted = f"dodaios.{package}"
    source = importlib.import_module(f"{dotted}.{rel}")  # import dodaios.x.y
    parent, _, leaf = f"{dotted}.{rel}".rpartition(".")
    assert getattr(importlib.import_module(parent), leaf) is source  # from parent import leaf
    assert name not in vars(importlib.import_module(dotted))  # never stored on the package
    package_module = importlib.import_module(dotted)
    original = getattr(source, name)
    sentinel = object()
    with mock.patch(f"{dotted}.{rel}.{name}", sentinel):
        assert getattr(package_module, name) is sentinel
    assert getattr(package_module, name) is original
    with mock.patch(f"{dotted}.{name}", sentinel):
        assert getattr(package_module, name) is sentinel
    assert getattr(package_module, name) is original
    with pytest.raises(AttributeError):
        package_module.no_such_name  # noqa: B018


def test_lazy_attr_does_not_cache_and_does_not_hide_submodules(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "lazy_demo_pkg"
    root.mkdir()
    (root / "__init__.py").write_text(
        textwrap.dedent(
            """
            from dodaios import lazy_attr, lazy_names

            _LAZY = {"Thing": "impl"}

            def __getattr__(name):
                return lazy_attr(__name__, _LAZY, name)

            def __dir__():
                return lazy_names(__name__, _LAZY)
            """
        ),
        encoding="utf-8",
    )
    (root / "impl.py").write_text("class Thing: ...\n", encoding="utf-8")
    (root / "other.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    pkg = importlib.import_module("lazy_demo_pkg")
    assert "impl" not in sys.modules.get("lazy_demo_pkg", pkg).__dict__
    first = pkg.Thing
    assert "Thing" not in vars(pkg)
    assert pkg.Thing is first
    impl = importlib.import_module("lazy_demo_pkg.impl")
    monkeypatch.setattr(impl, "Thing", "patched")
    assert pkg.Thing == "patched"
    assert importlib.import_module("lazy_demo_pkg.other").X == 1
    from lazy_demo_pkg import other  # noqa: PLC0415

    assert other.X == 1
    assert "Thing" in dir(pkg)
