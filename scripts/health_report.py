#!/usr/bin/env python3
"""Print (markdown) and optionally write (JSON) a handful of repo health numbers.

Only files tracked by git are looked at (``git ls-files``).  Run it from
anywhere inside the repository::

    python scripts/health_report.py
    python scripts/health_report.py --json scripts/ci/health-baseline.json

The numbers are meant to be compared over time, not to gate anything.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

CODE_EXTS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".rs", ".go", ".sh", ".ps1",
    ".css", ".html", ".swift", ".kt", ".java", ".c", ".cc", ".cpp", ".h",
}  # fmt: skip
BIG_FILE_LINES = 3000
BIG_FUNC_LINES = 200
BIG_BLOB_BYTES = 1024 * 1024
UPPER_LAYERS = ("ui", "speech", "brain", "live", "harness")
IMPORT_GRAPH_METHOD = (
    "nodes = top-level dodaios packages and single-file modules; an edge = an import between "
    "two nodes, read with ast; `if TYPE_CHECKING` bodies never run and are left out of every "
    "headline number; module level = top level, class bodies, try/if blocks (the set "
    "scripts/ci/check_layers.py gates); all imports = module level plus function bodies"
)
ENV_RE = re.compile(r"\b(JARVIS|DODAIOS)_[A-Z0-9_]+\b")
TYPE_IGNORE_RE = re.compile(r"#\s*type:\s*ignore")
SOURCE_READ_RE = re.compile(r"read_text\(|getsource\(")
warnings.filterwarnings("ignore", category=SyntaxWarning)  # tracked files hold odd escapes
FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], check=True, capture_output=True
    ).stdout.decode("utf-8", "replace")
    return [p for p in out.split("\0") if p]


def read_text(path: Path) -> str | None:
    """Return the file text without a UTF-8 BOM, or None if unreadable."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    text = data.decode("utf-8", "replace")
    return text[1:] if text.startswith("﻿") else text


class ScanError(RuntimeError):
    """Tracked Python files the scan could not read or parse; the report would be wrong."""

    def __init__(self, problems: list[tuple[str, str]]) -> None:
        self.problems = problems
        super().__init__("; ".join(f"{path}: {why}" for path, why in problems))


def parse_error(text: str) -> str | None:
    """None when ``text`` parses, else the reason."""
    try:
        ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return repr(exc)
    return None


def parse(text: str) -> ast.AST | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def count_lines(text: str) -> int:
    return len(text.splitlines())


def top(items: list[tuple[str, int]], n: int = 10) -> list[dict]:
    ranked = sorted(items, key=lambda t: (-t[1], t[0]))[:n]
    return [{"name": k, "lines": v} for k, v in ranked]


def long_functions(trees: dict[str, ast.AST], limit: int = BIG_FUNC_LINES) -> list[tuple[str, int]]:
    found = []
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, FUNC_NODES):
                length = (node.end_lineno or node.lineno) - node.lineno + 1
                if length > limit:
                    found.append((f"{path}:{node.lineno} {node.name}", length))
    return found


def _package_of(module: str, packages: set[str]) -> str | None:
    parts = module.split(".")
    if parts[0] != "dodaios" or len(parts) < 2:
        return None
    return parts[1] if parts[1] in packages else None


def _module_parts(path: str) -> list[str]:
    parts = path[:-3].split("/")
    return parts[:-1] if parts[-1] == "__init__" else parts


def _is_type_checking(test: ast.expr) -> bool:
    """True for ``TYPE_CHECKING`` / ``typing.TYPE_CHECKING`` (same test as check_layers)."""
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _import_targets(child: ast.AST, base: list[str]) -> list[str]:
    targets: list[str] = []
    if isinstance(child, ast.Import):
        targets = [a.name for a in child.names]
    elif isinstance(child, ast.ImportFrom):
        if child.level:
            up = base[: len(base) - (child.level - 1)]
            name = ".".join(up + ([child.module] if child.module else []))
        else:
            name = child.module or ""
        targets = [name]
        if name == "dodaios":
            targets = [f"dodaios.{a.name}" for a in child.names]
    return targets


def _visit_imports(node, module_level, type_checking, src, base, packages, edges) -> None:
    """Collect edges into ``edges`` = {"runtime", "module", "type_checking"}.

    ``module_level`` is True while the statement runs at import time: top level,
    class bodies, ``try``/``if`` blocks. Function and lambda bodies are deferred.
    The body of ``if TYPE_CHECKING:`` never runs; its imports go to ``type_checking``.
    """
    for child in ast.iter_child_nodes(node):
        for target in _import_targets(child, base):
            dst = _package_of(target, packages)
            if dst and dst != src:
                if type_checking:
                    edges["type_checking"].add((src, dst))
                else:
                    edges["runtime"].add((src, dst))
                    if module_level:
                        edges["module"].add((src, dst))
        if isinstance(child, ast.If) and _is_type_checking(child.test):
            for stmt in child.body:
                _visit_stmt(stmt, module_level, True, src, base, packages, edges)
            for stmt in child.orelse:
                _visit_stmt(stmt, module_level, type_checking, src, base, packages, edges)
            continue
        deferred = isinstance(child, (*FUNC_NODES, ast.Lambda))
        _visit_imports(
            child, module_level and not deferred, type_checking, src, base, packages, edges
        )


def _visit_stmt(stmt, module_level, type_checking, src, base, packages, edges) -> None:
    """Visit one statement of an ``if`` branch: the statement itself, then its children."""
    holder = ast.Module(body=[stmt], type_ignores=[])
    _visit_imports(holder, module_level, type_checking, src, base, packages, edges)


def package_edges(trees: dict[str, ast.AST], packages: set[str]) -> dict[str, set]:
    """Import edges between top-level ``dodaios`` units, split by when they run.

    Returns ``{"runtime", "module", "type_checking"}``, each a set of (src, dst):
    ``runtime`` = every import that can execute (module and function level),
    ``module`` = the subset that runs while the module is imported,
    ``type_checking`` = imports under ``if TYPE_CHECKING`` only (never run).
    """
    edges: dict[str, set[tuple[str, str]]] = {
        "runtime": set(),
        "module": set(),
        "type_checking": set(),
    }
    for path, tree in trees.items():
        mod = _module_parts(path)
        if len(mod) < 2 or mod[1] not in packages:
            continue
        base = mod if path.endswith("/__init__.py") else mod[:-1]
        _visit_imports(tree, True, False, mod[1], base, packages, edges)
    return edges


def largest_scc(nodes: set[str], edges: set[tuple[str, str]]) -> list[str]:
    """Tarjan's algorithm (iterative); returns the largest component, sorted."""
    adj: dict[str, list[str]] = {n: [] for n in nodes}
    for a, b in edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, [])
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on: set[str] = set()
    stack: list[str] = []
    best: list[str] = []
    counter = 0
    for start in sorted(adj):
        if start in index:
            continue
        work = [(start, iter(sorted(adj[start])))]
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on.add(start)
        while work:
            node, it = work[-1]
            advanced = False
            for nxt in it:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(sorted(adj[nxt]))))
                    advanced = True
                    break
                if nxt in on:
                    low[node] = min(low[node], index[nxt])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > len(best):
                    best = comp
    return sorted(best)


def pattern_counts(texts: dict[str, str], trees: dict[str, ast.AST]) -> dict[str, int]:
    counts = {"except_exception": 0, "bare_except": 0, "type_ignore": 0, "global_statements": 0}
    for path, text in texts.items():
        counts["type_ignore"] += len(TYPE_IGNORE_RE.findall(text))
        tree = trees.get(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if node.type is None:
                    counts["bare_except"] += 1
                elif isinstance(node.type, ast.Name) and node.type.id == "Exception":
                    counts["except_exception"] += 1
            elif isinstance(node, ast.Global):
                counts["global_statements"] += 1
    return counts


def comment_share(texts: dict[str, str], trees: dict[str, ast.AST]) -> dict:
    total = comment = doc = 0
    for path, text in texts.items():
        lines = text.splitlines()
        total += len(lines)
        comment += sum(1 for ln in lines if ln.lstrip().startswith("#"))
        tree = trees.get(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, *FUNC_NODES)):
                body = node.body
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    doc += (body[0].end_lineno or body[0].lineno) - body[0].lineno + 1
    return {"lines": total, "comment_lines": comment, "docstring_lines": doc}


def share_percent(cs: dict) -> float:
    if not cs["lines"]:
        return 0.0
    return round(100.0 * (cs["comment_lines"] + cs["docstring_lines"]) / cs["lines"], 2)


def env_names(texts: dict[str, str]) -> dict[str, list[str]]:
    names: dict[str, set[str]] = {"JARVIS": set(), "DODAIOS": set()}
    for text in texts.values():
        for m in ENV_RE.finditer(text):
            names[m.group(1)].add(m.group(0))
    return {k: sorted(v) for k, v in names.items()}


def tests_reading_source(texts: dict[str, str], trees: dict[str, ast.AST]) -> dict[str, int]:
    """Count test functions that read dodaios source text (read_text / getsource)."""
    files = funcs = 0
    for path, text in texts.items():
        tree = trees.get(path)
        if tree is None or not (SOURCE_READ_RE.search(text) and "dodaios" in text):
            continue
        lines = text.splitlines()
        hit_file = False
        for node in ast.walk(tree):
            if isinstance(node, FUNC_NODES) and node.name.startswith("test"):
                seg = "\n".join(lines[node.lineno - 1 : node.end_lineno])
                if SOURCE_READ_RE.search(seg) and "dodaios" in seg:
                    funcs += 1
                    hit_file = True
        files += hit_file
    return {"files": files, "test_functions": funcs}


def analyze_file(args: tuple[str, str, frozenset[str]]) -> dict:
    """Read and analyse one tracked file; runs in a worker process."""
    root, rel, packages = args
    text = read_text(Path(root) / rel)
    if text is None:
        return {"path": rel, "missing": True}
    if rel.endswith(".py"):
        why = parse_error(text)
        if why is not None:
            return {"path": rel, "missing": False, "unparsed": why, "lines": count_lines(text)}
    res: dict = {"path": rel, "missing": False, "lines": count_lines(text)}
    if not rel.endswith(".py"):
        return res
    tree = parse(text)
    trees = {rel: tree} if tree is not None else {}
    texts = {rel: text}
    res["jarvis"] = len(re.findall("jarvis", text, re.IGNORECASE))
    res["env"] = env_names(texts)
    res["long_funcs"] = long_functions(trees)
    if rel.startswith("dodaios/"):
        res["patterns"] = pattern_counts(texts, trees)
        res["comments"] = comment_share(texts, trees)
        res["edges"] = {k: sorted(v) for k, v in package_edges(trees, set(packages)).items()}
    if rel.startswith("tests/"):
        res["tests_src"] = tests_reading_source(texts, trees)
    return res


def collect(root: Path, workers: int = 0) -> dict:
    tracked = tracked_files(root)
    packages = frozenset(
        p.split("/")[1]
        for p in tracked
        if p.startswith("dodaios/") and p.count("/") >= 2 and p.endswith("/__init__.py")
    )
    # Graph nodes = every top-level unit: the subpackages and the single-file modules
    # (dodaios/foo.py). scripts/ci/check_layers.py builds the same node set.
    nodes = packages | frozenset(
        p.split("/")[1][:-3]
        for p in tracked
        if p.startswith("dodaios/")
        and p.count("/") == 1
        and p.endswith(".py")
        and p != "dodaios/__init__.py"
    )
    wanted = [p for p in tracked if Path(p).suffix in CODE_EXTS]
    jobs = [(str(root), p, nodes) for p in wanted]
    if workers == 1:
        results = [analyze_file(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=workers or None) as pool:
            results = list(pool.map(analyze_file, jobs, chunksize=32))
    # A Python file the scan cannot read or parse would silently drop its functions and
    # imports from every number below (an earlier scan missed one of the largest
    # functions this way), so the run stops and names each one.
    problems = [
        (r["path"], "cannot be read")
        for r in results
        if r["missing"] and r["path"].endswith(".py")
    ]
    problems += [
        (r["path"], f"cannot be parsed ({r['unparsed']})") for r in results if r.get("unparsed")
    ]
    if problems:
        raise ScanError(sorted(problems))
    results = [r for r in results if not r["missing"]]

    big_files = [(r["path"], r["lines"]) for r in results if r["lines"] > BIG_FILE_LINES]
    big_funcs = [f for r in results for f in r.get("long_funcs", [])]
    dod = [r for r in results if r["path"].startswith("dodaios/") and r["path"].endswith(".py")]

    edges: dict[str, set[tuple[str, str]]] = {
        "runtime": set(),
        "module": set(),
        "type_checking": set(),
    }
    patterns = {"except_exception": 0, "bare_except": 0, "type_ignore": 0, "global_statements": 0}
    cs = {"lines": 0, "comment_lines": 0, "docstring_lines": 0}
    for r in dod:
        for kind, part in r["edges"].items():
            edges[kind].update(map(tuple, part))
        for k in patterns:
            patterns[k] += r["patterns"][k]
        for k in cs:
            cs[k] += r["comments"][k]
    cs["share_percent"] = share_percent(cs)

    env: dict[str, set[str]] = {"JARVIS": set(), "DODAIOS": set()}
    for r in results:
        for k, v in r.get("env", {}).items():
            env[k].update(v)

    blobs = []
    for p in tracked:
        try:
            size = (root / p).stat().st_size
        except OSError:
            continue
        if size > BIG_BLOB_BYTES:
            blobs.append((p, size))
    blobs.sort(key=lambda t: -t[1])

    core_bad = sorted({b for a, b in edges["module"] if a == "core" and b in UPPER_LAYERS})
    def cycle(found: list[str]) -> list[str]:
        """A lone node is no cycle (check_layers reports 0 as well)."""
        return found if len(found) > 1 else []

    scc_all = cycle(largest_scc(set(nodes), edges["runtime"]))
    scc_top = cycle(largest_scc(set(nodes), edges["module"]))
    # The old method: the same graph with the never-run TYPE_CHECKING imports added.
    tc = edges["type_checking"]
    scc_all_tc = cycle(largest_scc(set(nodes), edges["runtime"] | tc))
    scc_top_tc = cycle(largest_scc(set(nodes), edges["module"] | tc))
    tests_src = [r["tests_src"] for r in results if "tests_src" in r]

    return {
        "dodaios_python": {
            "lines": sum(r["lines"] for r in dod),
            "modules": len(dod),
            "packages": len(packages),
        },
        "code_files_over_3000_lines": {"count": len(big_files), "top10": top(big_files)},
        "functions_over_200_lines": {"count": len(big_funcs), "top10": top(big_funcs)},
        "import_graph": {
            "method": IMPORT_GRAPH_METHOD,
            "packages": len(packages),
            "nodes": len(nodes),
            "edges_all": len(edges["runtime"]),
            "edges_module_level": len(edges["module"]),
            "edges_type_checking_only": len(tc - edges["runtime"]),
            "largest_scc_module_level_incl_type_checking": len(scc_top_tc),
            "largest_scc_all_imports_incl_type_checking": len(scc_all_tc),
            "largest_scc_all_imports": len(scc_all),
            "largest_scc_all_imports_members": scc_all,
            "largest_scc_module_level": len(scc_top),
            "largest_scc_module_level_members": scc_top,
            "core_imports_upper_layers_at_module_level": bool(core_bad),
            "core_upper_layers_imported": core_bad,
        },
        "patterns_in_dodaios": patterns,
        "comment_share_dodaios": cs,
        "jarvis_name": {
            "occurrences_in_py": sum(r.get("jarvis", 0) for r in results),
            "distinct_JARVIS_env_vars": len(env["JARVIS"]),
            "distinct_DODAIOS_env_vars": len(env["DODAIOS"]),
        },
        "tracked_files_over_1mb": {
            "count": len(blobs),
            "top10": [{"name": k, "bytes": v} for k, v in blobs[:10]],
        },
        "scripts_files": sum(1 for p in tracked if p.startswith("scripts/")),
        "workflow_files": sum(1 for p in tracked if p.startswith(".github/workflows/")),
        "tests_reading_dodaios_source": {
            "files": sum(t["files"] for t in tests_src),
            "test_functions": sum(t["test_functions"] for t in tests_src),
        },
    }


def to_markdown(r: dict) -> str:
    d, g, p = r["dodaios_python"], r["import_graph"], r["patterns_in_dodaios"]
    c, j, t = r["comment_share_dodaios"], r["jarvis_name"], r["tests_reading_dodaios_source"]
    out = ["# Repo health", ""]
    out.append(
        f"- Python in dodaios/: {d['lines']} lines, {d['modules']} modules, "
        f"{d['packages']} subpackages"
    )
    for key, title in (
        ("code_files_over_3000_lines", "Code files over 3000 lines"),
        ("functions_over_200_lines", "Functions over 200 lines"),
    ):
        out.append(f"- {title}: {r[key]['count']}")
        for row in r[key]["top10"]:
            out.append(f"  - {row['lines']}  {row['name']}")
    out.append(
        f"- Import graph ({g['nodes']} top-level units): largest strongly connected component "
        f"{g['largest_scc_module_level']} (module level), "
        f"{g['largest_scc_all_imports']} (all runtime imports); counting `if TYPE_CHECKING` "
        f"imports too: {g['largest_scc_module_level_incl_type_checking']} / "
        f"{g['largest_scc_all_imports_incl_type_checking']}"
    )
    out.append(f"  - Method: {g['method']}")
    if g["core_imports_upper_layers_at_module_level"]:
        core = "YES: " + ", ".join(g["core_upper_layers_imported"])
    else:
        core = "no"
    out.append(f"- dodaios.core imports ui/speech/brain/live/harness at module level: {core}")
    out.append(
        f"- `except Exception`: {p['except_exception']}, bare `except:`: {p['bare_except']}, "
        f"`type: ignore`: {p['type_ignore']}, `global` statements: {p['global_statements']}"
    )
    out.append(f"- Comment + docstring share of lines: {c['share_percent']}%")
    out.append(
        f'- "jarvis" in .py files: {j["occurrences_in_py"]}; distinct env vars '
        f"JARVIS_*: {j['distinct_JARVIS_env_vars']}, DODAIOS_*: {j['distinct_DODAIOS_env_vars']}"
    )
    out.append(f"- Tracked files over 1 MB: {r['tracked_files_over_1mb']['count']}")
    out.append(f"- scripts/ files: {r['scripts_files']}, workflow files: {r['workflow_files']}")
    out.append(
        f"- Tests reading dodaios source text: {t['test_functions']} test functions "
        f"in {t['files']} files"
    )
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--json", metavar="PATH", help="also write the numbers as JSON")
    args = ap.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        report = collect(root)
    except ScanError as exc:
        count = len(exc.problems)
        print(f"health_report: {count} tracked Python file(s) not scanned:", file=sys.stderr)
        for path, why in exc.problems:
            print(f"  {path}: {why}", file=sys.stderr)
        return 1
    print(to_markdown(report))
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
