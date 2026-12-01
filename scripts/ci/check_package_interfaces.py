"""Package-interface gate: no new reach into another package's private parts.

Two checks, both static (``ast``; the app is never imported):

1. Ratchet. An import in ``dodaios/`` that crosses a top-level package boundary and
   reaches a private module (``import dodaios.x._impl``, ``from dodaios.x import
   _impl``, ``from dodaios.x._impl import y``) or a private name (``from dodaios.x.y
   import _name``) is counted, at module level and inside functions apart. The
   baseline ``package-interfaces-baseline.json`` lists today's cases keyed
   ``file::private-module|private-name::module|function::target`` (no line number, so
   moving code does not change a key) and may only shrink. ``TYPE_CHECKING`` imports
   and tests are left out. With ``--base`` only the files the change touches are
   judged (see ``_ratchet.py``).
2. Declared interfaces. Every name in the ``__all__`` of the packages listed in
   ``INTERFACE_PACKAGES`` must resolve without starting the app: it is a submodule, a
   name bound in ``__init__``, or a lazy export (``_LAZY``, or the older ``_EXPORTS``)
   whose module exists inside the package and defines the name. A lazy export must
   also be in ``__all__``, have a ``TYPE_CHECKING`` import (so mypy sees its type),
   and must not shadow a submodule or an eager name. A name the scan cannot prove is
   a failure; resolve it in a unit test instead (tests/unit/ci/test_package_exports.py
   resolves every exported name). This check always covers the whole list.

``--survey [PKG]`` prints which packages use which (the ranking this gate is based
on). A file that cannot be read or parsed fails the gate loudly.

How to fix a private import: import the public name from the package
(``from dodaios.x import Name``, see its ``__all__``). If the name is not public yet,
add it to the package's ``__all__`` and ``_LAZY`` rather than reaching in.

Covered by ``tests/unit/ci/test_package_interfaces_gate.py`` and ``test_package_exports.py``.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _package_imports as p  # noqa: E402
import _ratchet as r  # noqa: E402

#: Packages whose ``__all__`` is checked: the most-imported ones after ``core``.
INTERFACE_PACKAGES = (
    "agent_chat",
    "agentic_ide",
    "brain",
    "i18n",
    "live",
    "marketplace",
    "mcp",
    "memory",
    "missions",
    "platform",
    "plugins",
    "safety",
    "society",
    "tasks",
    "ui",
)

_BASELINE = "package-interfaces-baseline.json"


# ---- declared interfaces ----------------------------------------------------


def _bindings(body: list[ast.stmt], type_only: bool = False) -> Iterator[tuple]:
    """Top-level bindings as ``(kind, name, node, type_only)``; skips function bodies."""
    for node in body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield "def", node.name, node, type_only
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                for leaf in ast.walk(target):
                    if isinstance(leaf, ast.Name):
                        yield "def", leaf.id, node, type_only
        elif isinstance(node, ast.AnnAssign | ast.AugAssign) and isinstance(node.target, ast.Name):
            yield "def", node.target.id, node, type_only
        elif isinstance(node, ast.ImportFrom):
            yield "from", None, node, type_only
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield "import", (alias.asname or alias.name.split(".")[0]), node, type_only
        elif isinstance(node, ast.If):
            tc = p.layers._is_type_checking(node.test)
            yield from _bindings(node.body, type_only or tc)
            yield from _bindings(node.orelse, type_only)
        elif isinstance(node, ast.Try | ast.With):
            yield from _bindings(node.body, type_only)
            for handler in getattr(node, "handlers", []):
                yield from _bindings(handler.body, type_only)
            for field in ("orelse", "finalbody"):
                yield from _bindings(getattr(node, field, []), type_only)


class _Index:
    """Parsed modules of one tree, read once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.modules = p.known_modules(root)
        self._trees: dict[str, ast.Module] = {}

    def is_package(self, module: str) -> bool:
        return (self.root / module.replace(".", "/") / "__init__.py").exists()

    def tree(self, module: str) -> ast.Module:
        if module not in self._trees:
            base = self.root / module.replace(".", "/")
            path = base / "__init__.py" if self.is_package(module) else base.with_suffix(".py")
            self._trees[module] = p.parse_strict(path, self.root)
        return self._trees[module]

    def define(self, module: str, name: str, scope: str, depth: int = 0) -> tuple[str, str]:
        """Follow ``name`` in ``module`` to where it is defined, staying inside ``scope``.

        Returns ``(status, where)``: ``ok`` (defined at run time in ``where``),
        ``submodule``, ``foreign`` (re-exported from outside ``scope``), ``typeonly``,
        ``dynamic`` (a star import or ``__getattr__`` could provide it) or ``missing``.
        """
        if depth > 8:
            return "dynamic", module
        defined = star = typeonly = dyn = False
        source: tuple[str, str] | None = None
        for kind, bound, node, type_only in _bindings(self.tree(module).body):
            if kind == "def" and bound == "__getattr__":
                dyn = True
            if kind == "def" and bound == name:
                if type_only:
                    typeonly = True
                else:
                    defined = True
            elif kind == "import" and bound == name and not type_only:
                source = ("", node.names[0].name)
            elif kind == "from":
                target = p._absolute(node, module, self.is_package(module))
                for alias in node.names:
                    if alias.name == "*":
                        star = True
                    elif (alias.asname or alias.name) == name:
                        if type_only:
                            typeonly = True
                        else:
                            source = (target, alias.name)
        if defined:
            return "ok", module
        if source is not None:
            target, original = source
            if not target or not (target == scope or target.startswith(scope + ".")):
                return "foreign", target or original
            if f"{target}.{original}" in self.modules:
                return "submodule", f"{target}.{original}"
            return self.define(target, original, scope, depth + 1)
        if typeonly:
            return "typeonly", module
        return ("dynamic" if star or dyn else "missing"), module


def _literal(tree: ast.Module, name: str) -> object | None:
    """The value of a module-level ``name = <literal>``, or None if absent or not literal."""
    for node in tree.body:
        value = None
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            value = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
        ):
            value = node.value
        if value is not None:
            try:
                return ast.literal_eval(value)
            except ValueError:
                return None
    return None


def check_package(index: _Index, package: str) -> list[str]:
    """Problems with the declared interface of ``dodaios.<package>`` (empty when fine)."""
    dotted = f"{p.ROOT}.{package}"
    where = f"dodaios/{package}/__init__.py"
    tree = index.tree(dotted)
    errors: list[str] = []
    declared = _literal(tree, "__all__")
    if not isinstance(declared, list | tuple) or not all(isinstance(n, str) for n in declared):
        return [f"{where}: `__all__` must be a literal list of strings."]
    exported = [str(n) for n in declared]
    if len(set(exported)) != len(exported):
        errors.append(f"{where}: `__all__` lists a name twice.")

    lazy = _literal(tree, "_LAZY") or {}
    if not isinstance(lazy, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in lazy.items()
    ):
        return [*errors, f"{where}: `_LAZY` must be a literal dict of strings."]
    older: dict[str, tuple[str, str]] = {}  # brain's ``_EXPORTS``: name -> (module, attribute)
    exports = _literal(tree, "_EXPORTS")
    if isinstance(exports, dict):
        for key, (mod, attr) in exports.items():
            older[key] = (f"{dotted}{mod}" if mod.startswith(".") else mod, attr)

    eager: dict[str, tuple] = {}
    type_imports: set[tuple[str, str]] = set()
    for kind, bound, node, type_only in _bindings(tree.body):
        if kind == "from":
            target = p._absolute(node, dotted, True)
            for alias in node.names:
                if type_only:
                    type_imports.add((target, alias.asname or alias.name))
                else:
                    eager[alias.asname or alias.name] = (kind, node)
        elif bound and not type_only:
            eager[bound] = (kind, node)

    children = {m.split(".")[2] for m in index.modules if m.startswith(dotted + ".")}
    for name, module in sorted(lazy.items()):
        target = f"{dotted}.{module}"
        if name not in exported:
            errors.append(f"{where}: lazy name {name!r} is not in `__all__`.")
        if name in children:
            errors.append(f"{where}: lazy name {name!r} hides the submodule of that name.")
        if name in eager:
            errors.append(f"{where}: lazy name {name!r} is also bound eagerly.")
        if module.startswith(".") or target not in index.modules:
            errors.append(f"{where}: lazy name {name!r} points at {module!r}, not a module here.")
            continue
        if (target, name) not in type_imports:
            errors.append(f"{where}: lazy name {name!r} has no TYPE_CHECKING import from {target}.")
        errors += _resolve(index, dotted, where, name, target, name)
    for name, (module, attr) in sorted(older.items()):
        if module not in index.modules:
            errors.append(f"{where}: `_EXPORTS` name {name!r} points at missing module {module}.")
        else:
            errors += _resolve(index, dotted, where, name, module, attr)

    for name in exported:
        if name in lazy or name in older or name in children:
            continue
        if name not in eager:
            errors.append(f"{where}: `__all__` name {name!r} is not provided by the package.")
            continue
        kind, node = eager[name]
        if kind != "from":
            continue
        status, found = index.define(dotted, name, p.ROOT)
        if status not in ("ok", "submodule"):
            errors.append(f"{where}: `__all__` name {name!r} does not resolve ({status}: {found}).")
    return errors


def _resolve(
    index: _Index, dotted: str, where: str, name: str, module: str, attr: str
) -> list[str]:
    status, found = index.define(module, attr, dotted)
    if status == "ok":
        return []
    hint = " Resolve it in a unit test." if status == "dynamic" else ""
    return [f"{where}: lazy name {name!r} cannot be proven in {module} ({status}: {found}).{hint}"]


def check_interfaces(
    root: Path = r.REPO, packages: tuple[str, ...] = INTERFACE_PACKAGES
) -> list[str]:
    index = _Index(root)
    errors: list[str] = []
    for package in packages:
        errors += check_package(index, package)
    return errors


# ---- survey ------------------------------------------------------------------


def survey(root: Path = r.REPO, detail: str = "", top: int = 25) -> str:
    """The package ranking (directories only), or the names/submodules one package serves."""
    imports = p.crossing(p.scan_imports(root))
    packages = {d.name for d in (root / p.ROOT).iterdir() if (d / "__init__.py").exists()}
    stats: dict[str, dict] = {}
    for imp in imports:
        unit = imp.dst_unit
        if unit not in packages:
            continue
        row = stats.setdefault(unit, {"mod": set(), "fn": set(), "names": {}, "subs": {}})
        row["fn" if imp.func else "mod"].add(imp.src_unit)
        parts = imp.module.split(".")
        sub = ".".join(parts[2:])
        if imp.name:
            row["names"].setdefault(imp.name, set()).add(imp.src_unit)
        if sub:
            row["subs"].setdefault(sub, set()).add(imp.src_unit)
    if detail:
        row = stats.get(detail, {"names": {}, "subs": {}})
        lines = [f"{detail}: submodules used by other packages ({len(row['subs'])})"]
        lines += [f"  {s}  <- {len(u)}" for s, u in sorted(row["subs"].items())]
        lines.append(f"names imported from it or its submodules ({len(row['names'])})")
        lines += [f"  {n}  <- {len(u)}" for n, u in sorted(row["names"].items())]
        return "\n".join(lines)
    ranked = sorted(
        stats.items(),
        key=lambda kv: (-len(kv[1]["mod"] | kv[1]["fn"]), -len(kv[1]["names"]), kv[0]),
    )
    lines = ["rank package importers module-level function-level names submodules"]
    for n, (unit, row) in enumerate(ranked[:top], 1):
        both = len(row["mod"] | row["fn"])
        lines.append(
            f"{n:>4} {unit:<16} {both:>9} {len(row['mod']):>12} {len(row['fn']):>14} "
            f"{len(row['names']):>5} {len(row['subs']):>10}"
        )
    return "\n".join(lines)


# ---- gate ---------------------------------------------------------------------


def scan() -> dict[str, int]:
    return p.private_counts(p.scan_imports())


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--survey" in args:
        rest = [a for a in args if a != "--survey"]
        print(survey(detail=rest[0] if rest else ""))
        return 0
    try:
        errors = check_interfaces()
        if errors:
            print("package-interfaces: a declared interface is broken:\n")
            print("\n".join(f"  {e}" for e in errors))
            print(
                "\nHow to fix: keep `__all__`, `_LAZY` and the TYPE_CHECKING imports of the "
                "package in step; every name must be defined in a module of that package."
            )
            return 1
        return r.run(
            "package-interfaces",
            scan,
            _BASELINE,
            "imports",
            "No new import of another package's private module or private name.",
            "import the public name from the package (`from dodaios.x import Name`, see its "
            "`__all__`). If it is not public yet, add it to that package's `__all__` and `_LAZY` "
            "instead of reaching into `_private` modules or `_names`.",
            args,
        )
    except RuntimeError as exc:
        print(f"package-interfaces: cannot scan the tree: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
