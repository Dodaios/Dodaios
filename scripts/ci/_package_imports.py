"""Static scan of the imports that cross a top-level ``dodaios`` package boundary.

Shared by ``check_package_interfaces.py`` (the gate) and its ``--survey`` report.
Everything is ``ast``: the app is never imported. Rules of the scan:

* a unit is a top-level directory package or loose module under ``dodaios/``;
* ``if TYPE_CHECKING`` bodies and test files are left out;
* module-level imports (top level, class bodies, ``try``/``if`` blocks) and
  function-level imports are kept apart;
* a file that cannot be read, decoded or parsed raises ``RuntimeError``: the gate
  must fail loudly, never skip a file;
* a private segment is one that starts with an underscore and is not a dunder.
"""

from __future__ import annotations

import ast
import functools
import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _ratchet as r  # noqa: E402
import check_layers as layers  # noqa: E402

ROOT = "dodaios"


@dataclass(frozen=True)
class Import:
    """One imported thing, resolved to an absolute dotted module (and a name)."""

    path: str  # repo-relative file
    src: str  # importing module, dotted
    module: str  # imported module, dotted
    name: str  # imported name ("" for ``import a.b`` or a submodule import)
    func: bool  # inside a function
    line: int

    @property
    def src_unit(self) -> str:
        return unit_of(self.src)

    @property
    def dst_unit(self) -> str:
        return unit_of(self.module)


def is_private(segment: str) -> bool:
    return segment.startswith("_") and not (segment.startswith("__") and segment.endswith("__"))


def unit_of(dotted: str) -> str:
    """The top-level unit of ``dodaios.x.y`` (``x``); ``(root)`` for ``dodaios`` itself."""
    parts = dotted.split(".")
    return parts[1] if len(parts) > 1 else "(root)"


def source_files(root: Path) -> list[Path]:
    """Every non-test ``.py`` file under ``root/dodaios``, sorted."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root / ROOT):
        dirnames[:] = [d for d in dirnames if d not in r._SKIP_DIRS]
        found.extend(Path(dirpath, f) for f in filenames if f.endswith(".py"))
    return sorted(p for p in found if not r.is_test_path(p.relative_to(root)))


def known_modules(root: Path) -> set[str]:
    """Dotted names of every module and package (test files excluded)."""
    out = {ROOT}
    for path in source_files(root):
        name, _ = layers._module_name(path, root)
        out.add(name)
    return out


def parse_strict(path: Path, root: Path) -> ast.Module:
    """Parse a file, tolerating a BOM; raise ``RuntimeError`` on anything else."""
    shown = path.relative_to(root).as_posix()
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"{shown} cannot be read as UTF-8 ({exc}).") from exc
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        raise RuntimeError(f"{shown} cannot be parsed ({exc}).") from exc


def _absolute(node: ast.ImportFrom, module: str, is_pkg: bool) -> str:
    if not node.level:
        return node.module or ""
    base = module.split(".")
    if not is_pkg:
        base = base[:-1]
    if node.level > 1:
        base = base[: len(base) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def imports_of(path: Path, root: Path, modules: set[str]) -> list[Import]:
    """Every ``dodaios`` import in one file, resolved against ``modules``."""
    module, is_pkg = layers._module_name(path, root)
    shown = path.relative_to(root).as_posix()
    out: list[Import] = []
    for node, func in layers._walk(parse_strict(path, root).body, False):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == ROOT or alias.name.startswith(ROOT + "."):
                    out.append(Import(shown, module, alias.name, "", func, node.lineno))
            continue
        assert isinstance(node, ast.ImportFrom)
        mod = _absolute(node, module, is_pkg)
        if not (mod == ROOT or mod.startswith(ROOT + ".")):
            continue
        for alias in node.names:
            if alias.name == "*":
                out.append(Import(shown, module, mod, "", func, node.lineno))
            elif f"{mod}.{alias.name}" in modules:
                out.append(Import(shown, module, f"{mod}.{alias.name}", "", func, node.lineno))
            else:
                out.append(Import(shown, module, mod, alias.name, func, node.lineno))
    return out


def _file_imports(root: Path, modules: set[str], path: Path) -> list[Import]:
    return imports_of(path, root, modules)


def scan_imports(root: Path = r.REPO) -> list[Import]:
    """Every ``dodaios`` import (same-unit ones too), in file order."""
    modules = known_modules(root)
    func = functools.partial(_file_imports, root, modules)
    found: list[Import] = []
    for part in r.pmap(func, source_files(root)):
        found.extend(part)
    return found


def crossing(imports: list[Import]) -> list[Import]:
    return [i for i in imports if i.src_unit != i.dst_unit]


def private_kind(imp: Import) -> str:
    """``module`` / ``name`` when a cross-package import is private, else ``""``."""
    segments = imp.module.split(".")[1:]
    if any(is_private(s) for s in segments):
        return "module"
    if imp.name and is_private(imp.name):
        return "name"
    return ""


def private_counts(imports: list[Import]) -> dict[str, int]:
    """Gate keys ``path::kind::level::target`` mapped to how often it occurs.

    The key has no line number, so moving code inside a file does not change it.
    """
    out: dict[str, int] = {}
    for imp in crossing(imports):
        kind = private_kind(imp)
        if not kind:
            continue
        target = imp.module if kind == "module" else f"{imp.module}:{imp.name}"
        key = f"{imp.path}::private-{kind}::{'function' if imp.func else 'module'}::{target}"
        out[key] = out.get(key, 0) + 1
    return out
