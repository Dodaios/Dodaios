"""Where the route code of the web surface lives, for every gate that scans it.

A route area is either one module, ``dodaios/ui/web/<area>_routes.py``, or a package,
``dodaios/ui/web/<area>_routes/`` with one router module per sub-area (the facade in
``__init__.py`` holds the router the server mounts). A gate that globbed ``*_routes.py``
stopped seeing an area the day it became a package, so every gate asks this module instead.

Selection must never silently match nothing: :func:`route_sources` raises when the web
directory has no route code at all, and :func:`missing_paths` names every explicitly listed
path that no longer exists as a file or as a package that replaced it.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

_AREA_SUFFIX = "_routes"
_SKIP_PARTS = {"__pycache__", "node_modules", "frontend"}


def _python_files(directory: Path) -> list[Path]:
    return sorted(
        p
        for p in directory.rglob("*.py")
        if p.is_file() and not (set(p.relative_to(directory).parts) & _SKIP_PARTS)
    )


def route_units(web: Path) -> dict[str, list[Path]]:
    """Area stem -> every Python file of that area (a module is a unit of one file)."""
    units: dict[str, list[Path]] = {}
    for path in sorted(web.glob(f"*{_AREA_SUFFIX}.py")):
        units[path.stem] = [path]
    for folder in sorted(web.glob(f"*{_AREA_SUFFIX}")):
        if folder.is_dir():
            files = _python_files(folder)
            if files:
                units[folder.name] = files
    if not units:
        raise RuntimeError(f"no route modules or packages found under {web}")
    return units


def route_sources(web: Path) -> list[Path]:
    """Every Python file that holds route code, in a stable order."""
    return sorted({p for files in route_units(web).values() for p in files})


def is_route_source(rel_path: str) -> bool:
    """Is this repo-relative path route code of the web surface?"""
    parts = rel_path.replace("\\", "/").split("/")
    if parts[:3] != ["dodaios", "ui", "web"] or not rel_path.endswith(".py") or len(parts) < 4:
        return False
    if len(parts) == 4:
        return parts[3].endswith(f"{_AREA_SUFFIX}.py")
    return parts[3].endswith(_AREA_SUFFIX)


def router_defs(files: Iterable[Path]) -> bool:
    return any(
        re.search(r"^\s*\w+\s*=\s*APIRouter\(", f.read_text(encoding="utf-8"), re.M) for f in files
    )


# -------------------------------------------------------------------- router prefixes


def _literal(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _prefix_kw(call: ast.Call) -> str | None:
    for kw in call.keywords:
        if kw.arg == "prefix":
            return _literal(kw.value)
    return None


def _includes(path: Path) -> list[tuple[ast.expr, str]]:
    """``(router expression, prefix)`` of every ``include_router(x, prefix="...")`` call."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    found: list[tuple[ast.expr, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "include_router"
            and node.args
        ):
            prefix = _prefix_kw(node)
            if prefix:
                found.append((node.args[0], prefix))
    return found


def _bindings(path: Path) -> dict[str, str]:
    """Local name -> area stem, for names imported from a ``*_routes`` module or package."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")
            for alias in node.names:
                local = alias.asname or alias.name
                stems = [p for p in module if p.endswith(_AREA_SUFFIX)]
                if stems:
                    names[local] = stems[0]
                elif alias.name.endswith(_AREA_SUFFIX):
                    names[local] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                stems = [p for p in alias.name.split(".") if p.endswith(_AREA_SUFFIX)]
                if stems:
                    names[alias.asname or alias.name.split(".")[0]] = stems[0]
    return names


def _area_of(expr: ast.expr, names: dict[str, str]) -> str | None:
    if isinstance(expr, ast.Name):
        return names.get(expr.id)
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        return names.get(expr.value.id)
    return None


def router_prefixes(web: Path) -> dict[str, list[str]]:
    """Area stem -> every URL prefix a router of that area can carry.

    Collected across the whole area, not per file: a package keeps its prefix in ``__init__``
    (or a shared module), and a server may add one with ``include_router(prefix=...)``.
    """
    units = route_units(web)
    own = re.compile(r"APIRouter\([^)]*prefix\s*=\s*[\"']([^\"']+)[\"']")
    result: dict[str, list[str]] = {}
    for stem, files in units.items():
        found: list[str] = []
        for path in files:
            found += own.findall(path.read_text(encoding="utf-8"))
            for _router, prefix in _includes(path):
                found.append(prefix)
        result[stem] = found
    elsewhere = [
        p for p in _python_files(web) if p.parent == web or p.parent.name == "server_parts"
    ]
    for path in elsewhere:
        names = _bindings(path)
        for router, prefix in _includes(path):
            stem = _area_of(router, names)
            if stem in result:
                result[stem].append(prefix)
    return {stem: sorted(set(prefixes)) for stem, prefixes in result.items()}


# -------------------------------------------------------------------- explicit lists


def split_siblings(entry: str) -> tuple[str, ...]:
    """Directory prefixes a listed ``x.py`` may have become: ``x/`` and ``x_parts/``."""
    if not entry.endswith(".py"):
        return ()
    stem = entry[:-3]
    return (stem + "/", stem + "_parts/")


def covers(entry: str, path: str) -> bool:
    """Does a listed file entry cover ``path``, directly or as a package that replaced it?"""
    return path == entry or path.startswith(split_siblings(entry))


def missing_paths(repo: Path, files: Iterable[str], prefixes: Iterable[str] = ()) -> list[str]:
    """Listed paths that exist neither as a file nor as the package that replaced the file."""
    gone: list[str] = []
    for entry in sorted(files):
        if (repo / entry).is_file():
            continue
        if any((repo / sib).is_dir() for sib in split_siblings(entry)):
            continue
        gone.append(entry)
    for prefix in sorted(prefixes):
        if (repo / prefix).exists() or any(repo.glob(prefix + "*")):
            continue
        gone.append(prefix)
    return gone
