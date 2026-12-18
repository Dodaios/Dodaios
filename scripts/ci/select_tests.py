#!/usr/bin/env python3
"""Pick the test files a change can plausibly affect (impact selection).

Used where running everything is expensive and a full run follows anyway:
the macOS tests of a merge-queue group (the whole suite on macOS is 27
runner-minutes on five shared slots and runs nightly) and
``scripts/agent_land.py``'s fast local check.

Selection is deliberately generous — FAIL OPEN:

* a changed test file selects itself;
* a changed ``dodaios/a/b.py`` selects tests that import it (including
  ``from dodaios.a import other, b``), name it as a string, or match ``test_b*.py``;
* any other changed file (frontend source, docs, assets) selects the tests
  that mention its path or its file stem;
* a change the agent-runtime lane covers adds that lane's whole suite
  (``agent_runtime_suite.SUITE``);
* conftest, packaging, lockfiles or the pipeline itself select EVERYTHING,
  and so does a selection larger than :data:`ALL_RATIO` of the suite.

``--one-runner`` sizes the selection for the one macOS runner of a merge
group. A change that reaches everything (or more than :data:`SHARD_FILES`
files) runs the macOS-focused set instead, the tests of the code that asks
for or acts on a macOS facility. Every selection is then filled up to
:data:`MAC_BUDGET_SECONDS` of test history with the tests most likely to
behave differently on macOS: the focused set, the tests of the other
directories the macOS lane watches, and every test that names macOS itself.

Writes the file list to ``--out`` and ``mode=all|selected|none``,
``count=N`` and ``shards=[...]`` (how many runners the selection needs) to
``$GITHUB_OUTPUT``.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import _split_origins, agent_runtime_suite, classify_changes  # noqa: E402
from scripts.ci.run_tests_parallel import discover, estimate, load_durations  # noqa: E402

ALL_RATIO = 0.35
#: A selection up to this many files still fits one runner in about the time
#: the other legs of a run take; a larger one gets two, everything gets three.
SHARD_FILES = 450
FULL_SHARDS = 3
#: What the macOS job of a merge group may spend on tests, as the sum of the
#: per-file history. The runner has three workers: 389 s of history ran in
#: 157 s and 384 s in 142 s (2026-10-13), so 660 s is about five minutes and
#: the job ends before the Windows shards the gate waits for (8 to 9 minutes).
MAC_BUDGET_SECONDS = 660.0
_MAC_WORDS = re.compile(r"darwin|macos", re.IGNORECASE)
_EVERYTHING_PREFIXES = (".github/workflows/", "scripts/ci/", "tests/fakes/", "tests/fixtures/")
_EVERYTHING_FILES = {
    "conftest.py",
    "tests/conftest.py",
    "tests/unit/conftest.py",
    "pyproject.toml",
    "requirements.txt",
    "uv.lock",
    "dodaios/__init__.py",
}
# The contract guards: cheap, and they pin the invariants a
# change anywhere in dodaios/ can break without importing them by name.
SMOKE = (
    "tests/unit/brain/test_routing.py",
    "tests/unit/brain/test_output_filter.py",
    "tests/unit/sessions/test_hangup_reason_parity.py",
    "tests/unit/core/test_turn_language.py",
)
_MIN_STEM = 5
_PRODUCT_FROM = re.compile(r"\bfrom\s+(dodaios(?:\s*\.\s*\w+)*)\s+import\b")


def _facade_paths(path: str) -> list[str]:
    """The files ``path`` was split out of, whose tests must run when ``path`` changes.

    Tests import the facade (``agent_chat_routes``, ``pipeline``) and are named after it, never
    after the part: a change to a part selects the tests of its origin too. The origins are the
    shared map in ``_split_origins``; a package whose ``__init__`` re-exports with ``F401`` is a
    facade as well.
    """
    found = _split_origins.origins_of(path)
    if path.startswith("dodaios/") and path.endswith(".py") and Path(path).name != "__init__.py":
        init = REPO_ROOT / Path(path).parent / "__init__.py"
        if init.is_file() and "F401" in init.read_text(encoding="utf-8", errors="ignore"):
            found.append((Path(path).parent / "__init__.py").as_posix())
    return list(dict.fromkeys(found))


def _name_stem(path: str) -> str | None:
    """The name a test file carries for this module (``test_<stem>*.py``), if any."""
    if not path.endswith(".py"):
        return None
    stem = Path(path).stem
    return Path(path).parent.name if stem == "__init__" else stem


def _product_module(path: str) -> str | None:
    if path.startswith("dodaios/") and path.endswith(".py"):
        return path[:-3].replace("/", ".").removesuffix(".__init__")
    return None


def _needles(path: str) -> list[str]:
    if dotted := _product_module(path):
        parent, _, leaf = dotted.rpartition(".")
        return [dotted, f"from {parent} import {leaf}" if parent else dotted]
    stem = Path(path).stem
    needles = [path]
    if "/i18n/locales/" in path and path.endswith(".json"):
        needles.append("dodaios.i18n")
        needles.append("i18n/locales")
    if len(stem) >= _MIN_STEM and stem not in {"index", "__init__", "README", "types"}:
        needles.append(stem)
    return needles


def _imports_module(text: str, modules: set[str]) -> bool:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        # Keep the text matches if this interpreter cannot parse the test.
        return False
    return any(
        f"{node.module}.{alias.name}" in modules
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0
        for alias in node.names
    )


def _mentions_import_parent(text: str, parents: set[str]) -> bool:
    source = text.replace("\\\r\n", "").replace("\\\n", "")
    return any("".join(parent.split()) in parents for parent in _PRODUCT_FROM.findall(source))


def select(changed: list[str], tests: list[str], texts: dict[str, str]) -> tuple[str, list[str]]:
    changed = [c.strip().replace("\\", "/") for c in changed if c.strip()]
    if not changed:
        return "all", list(tests)
    if any(c.startswith(_EVERYTHING_PREFIXES) or c in _EVERYTHING_FILES for c in changed):
        return "all", list(tests)
    if any(Path(c).name == "conftest.py" for c in changed):
        return "all", list(tests)
    chosen: set[str] = set()
    modules: set[str] = set()
    search_texts = {test: text.replace("\\", "/") for test, text in texts.items()}
    touches_product = False
    test_set = set(tests)
    for path in changed:
        if path in test_set:
            chosen.add(path)
            continue
        if path.startswith("dodaios/"):
            touches_product = True
        facades = _facade_paths(path)
        own = Path(path).stem
        for named in [path if own != "__init__" else None, *facades]:
            stem = _name_stem(named) if named else None
            if stem:
                pattern = re.compile(rf"(^|/)test_{re.escape(stem)}(_[^/]*)?\.py$")
                chosen.update(t for t in tests if pattern.search(t))
        needles: list[str] = []
        for related in (path, *facades):
            needles.extend(_needles(related))
            if module := _product_module(related):
                modules.add(module)
        for test, text in search_texts.items():
            if any(needle in text for needle in needles):
                chosen.add(test)
    leaves = {module.rsplit(".", 1)[-1] for module in modules}
    parents = {module.rpartition(".")[0] for module in modules}
    chosen.update(
        test
        for test, text in texts.items()
        if test not in chosen
        and "dodaios" in text
        and any(leaf in text for leaf in leaves)
        and _mentions_import_parent(text, parents)
        and _imports_module(text, modules)
    )
    if touches_product:
        chosen.update(t for t in SMOKE if t in test_set)
    if any(agent_runtime_suite.touches(path) for path in changed):
        # The runtimes are driven by the chat and the society; a change on
        # either side runs the whole chain, not only the importing tests.
        for entry in agent_runtime_suite.SUITE:
            chosen.update(t for t in tests if t == entry or t.startswith(entry.rstrip("/") + "/"))
    if len(chosen) > ALL_RATIO * max(1, len(tests)):
        return "all", list(tests)
    if not chosen:
        return "none", []
    return "selected", sorted(chosen)


def mac_focus(tests: list[str]) -> list[str]:
    """The tests of the macOS lane's own code, plus the contract guards.

    About 200 files and two to three minutes on one runner: what a merge
    group runs on macOS when its change reaches the whole suite.
    """
    prefixes = tuple(p for p in classify_changes._MACOS_PREFIXES if p.startswith("tests/"))
    return sorted({t for t in tests if t.startswith(prefixes)} | {t for t in SMOKE if t in tests})


def mac_lane_tests(tests: list[str]) -> list[str]:
    """The unit tests of every product directory the macOS lane watches."""
    prefixes = tuple(
        "tests/unit/" + (p[len("dodaios/") :] if p.startswith("dodaios/") else p)
        for p in classify_changes._MACOS_PREFIXES
        if p.endswith("/") and not p.startswith(("tests/", "packaging/"))
    )
    return sorted(t for t in tests if t.startswith(prefixes))


def mac_aware(tests: list[str], texts: dict[str, str]) -> list[str]:
    """The tests that name macOS: they branch on the platform or skip by it."""
    return sorted(t for t in tests if _MAC_WORDS.search(texts.get(t, "")))


def one_runner(
    mode: str,
    chosen: list[str],
    tests: list[str],
    texts: dict[str, str] | None = None,
    durations: dict[str, float] | None = None,
    budget: float = MAC_BUDGET_SECONDS,
) -> tuple[str, list[str]]:
    """Size a selection for one macOS runner; ``none`` stays ``none``.

    What the change reaches always runs (the focused set for a change that
    reaches everything). The rest of the budget goes to the tests a macOS-only
    failure is most likely to show in, cheapest first so the budget covers as
    many files as it can.
    """
    if mode == "none":
        return mode, chosen
    history = durations or {}
    focus = mac_focus(tests)
    kept = set(focus if mode == "all" or len(chosen) > SHARD_FILES else chosen)
    spent = sum(estimate(file, history) for file in kept)
    for tier in (focus, mac_lane_tests(tests), mac_aware(tests, texts or {})):
        for file in sorted(set(tier) - kept, key=lambda f: (estimate(f, history), f)):
            cost = estimate(file, history)
            if spent + cost > budget:
                break
            kept.add(file)
            spent += cost
    return "selected", sorted(kept)


def never_empty(tests: list[str]) -> tuple[str, list[str]]:
    """The smoke tests for a job that must run; everything if none exist."""
    smoke = sorted(t for t in SMOKE if t in tests)
    return ("selected", smoke) if smoke else ("all", list(tests))


def shards_for(mode: str, count: int) -> list[int]:
    """The runners a selection needs: none, one, two, or the full split."""
    if mode == "none":
        return []
    if mode == "all":
        return list(range(1, FULL_SHARDS + 1))
    return [1] if count <= SHARD_FILES else [1, 2]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changed-from", type=Path, help="File with changed paths (else stdin).")
    parser.add_argument("--out", type=Path, default=Path("selected-tests.txt"))
    parser.add_argument(
        "--one-runner",
        action="store_true",
        help="Size the selection for the one macOS runner of a merge group.",
    )
    parser.add_argument(
        "--durations",
        type=Path,
        help="Per-file duration history: what the selection costs (--one-runner).",
    )
    parser.add_argument(
        "--never-empty",
        action="store_true",
        help="Run the smoke tests when the change reaches no test (a job that must run).",
    )
    args = parser.parse_args(argv)

    if args.changed_from:
        changed = args.changed_from.read_text(encoding="utf-8").splitlines()
    else:
        changed = sys.stdin.read().splitlines()
    tests = discover(["tests"])
    texts = {
        t: (REPO_ROOT / t).read_text(encoding="utf-8", errors="replace")
        for t in tests
    }
    mode, chosen = select(changed, tests, texts)
    if mode == "none" and args.never_empty:
        mode, chosen = never_empty(tests)
    shard_list = shards_for(mode, len(chosen))
    if args.one_runner:
        reached = len(chosen) if mode == "selected" else 0
        history = load_durations(args.durations)
        mode, chosen = one_runner(mode, chosen, tests, texts, history)
        shard_list = [1] if chosen else []
        cost = sum(estimate(file, history) for file in chosen)
        print(f"reached={reached} one-runner files={len(chosen)} history={cost:.0f}s")
    args.out.write_text("\n".join(chosen) + ("\n" if chosen else ""), encoding="utf-8")
    print(f"mode={mode} count={len(chosen)} of {len(tests)}")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            shards = json.dumps(shard_list, separators=(",", ":"))
            handle.write(f"mode={mode}\ncount={len(chosen)}\nshards={shards}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
