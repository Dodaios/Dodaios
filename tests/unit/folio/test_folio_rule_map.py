"""The rule map of Folio's docs: each rule ends with a marker (``<!-- rule: <id> -->``),
and a table headed ``| Rule | Test | Mutant |`` names for each the test that shows it and
the mutants of the mutation check that break it. The tables are in ``docs/folio.md``,
``docs/folio-verification.md`` and ``docs/folio-rules/<area>.md``, which holds rules of
that area only. Every marker has a row, every row a marker; each test exists, a case it
names included; each mutant is one of the check's, and it is judged by that test. A rule
no behaviour can show says so in the form ``none (why)``, with ``none`` for its mutants,
and in no other form; a test of code outside ``dodaios/folio/``, where the check cannot
plant, names ``none (why)`` for its mutants. This reads files and imports the check only,
so it runs with the light tools of the check's own CI job."""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]
#: The docs whose markers and tables make the map; a marker's row may be in any of them.
DOCS = ("docs/folio.md", "docs/folio-verification.md")
#: Tables of one area each: ``docs/folio-rules/<area>.md``, read with :data:`DOCS`.
TABLES = "docs/folio-rules"
HEADER = "| Rule | Test | Mutant |"
MARKER = re.compile(r"<!-- rule: ([a-z]+\.[a-z0-9-]+) -->")
RULE = re.compile(r"[a-z]+\.[a-z0-9]+(?:-[a-z0-9]+)*")
TEST = re.compile(r"(tests/[\w/]+\.py)::(\w+)(?:\[([^\]]+)\])?")
NONE = re.compile(r"none \((.+)\)")


@dataclass(frozen=True)
class Row:
    rule: str
    test: str
    mutants: str
    where: str


def _cell(text: str) -> str:
    return text.strip().strip("`")


def rows(text: str, doc: str) -> list[Row]:
    """The rows of every table in ``text`` headed exactly :data:`HEADER`."""
    found: list[Row] = []
    lines = text.splitlines()
    for at, line in enumerate(lines):
        if line.strip() != HEADER:
            continue
        for number, row in enumerate(lines[at + 2 :], start=at + 3):
            if not row.startswith("|"):
                break
            cells = row.strip().strip("|").split(" | ")
            if len(cells) != 3:
                cells = [*cells, "", ""][:3]
            rule, test, mutants = (_cell(cell) for cell in cells)
            found.append(Row(rule, test, mutants, f"{doc}:{number}"))
    return found


def _literal(node: ast.expr, names: dict[str, ast.expr]) -> ast.expr:
    """``node``, or the module-level literal a bare name or ``list(name)`` stands for."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "list":
        node = node.args[0]
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    return node


def _id(value: ast.expr, argname: str, index: int) -> str:
    if isinstance(value, ast.Constant) and isinstance(value.value, (str, int, float, bool)):
        return str(value.value)
    if isinstance(value, ast.Constant) and value.value is None:
        return "None"
    return f"{argname}{index}"


def _cases(decorator: ast.Call, names: dict[str, ast.expr]) -> list[str] | None:
    """The ids pytest gives the cases of one ``parametrize``; ``None``: not to be told."""
    given = {keyword.arg: keyword.value for keyword in decorator.keywords}
    if "ids" in given:
        ids = _literal(given["ids"], names)
        if isinstance(ids, (ast.List, ast.Tuple)) and all(
            isinstance(one, ast.Constant) and isinstance(one.value, str) for one in ids.elts
        ):
            return [str(one.value) for one in ids.elts if isinstance(one, ast.Constant)]
        return None
    argnames, values = decorator.args[0], _literal(decorator.args[1], names)
    if isinstance(argnames, ast.Constant) and isinstance(argnames.value, str):
        args = [name.strip() for name in argnames.value.split(",") if name.strip()]
    elif isinstance(argnames, (ast.Tuple, ast.List)) and all(
        isinstance(one, ast.Constant) and isinstance(one.value, str) for one in argnames.elts
    ):
        args = [str(one.value) for one in argnames.elts if isinstance(one, ast.Constant)]
    else:
        return None
    if isinstance(values, ast.Dict):
        return [_id(key, args[0], n) for n, key in enumerate(values.keys) if key is not None]
    if not isinstance(values, (ast.List, ast.Tuple)):
        return None
    cases: list[str] = []
    for n, value in enumerate(values.elts):
        parts = value.elts if len(args) > 1 and isinstance(value, ast.Tuple) else [value]
        cases.append("-".join(_id(part, arg, n) for part, arg in zip(parts, args, strict=False)))
    return cases


def defined_tests(source: str) -> dict[str, list[str]]:
    """The tests defined at the top of ``source``, each with its case ids (``[]``: not
    parametrized, ``["?"]``: cases that cannot be told)."""
    tree = ast.parse(source)
    names = {
        target.id: node.value
        for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    }
    found: dict[str, list[str]] = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        cases: list[str] | None = [""]
        for decorator in reversed(node.decorator_list):
            if cases is None or not (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr == "parametrize"
            ):
                continue
            these = _cases(decorator, names)
            cases = (
                None if these is None else [f"{a}-{b}" if a else b for a in cases for b in these]
            )
        found[node.name] = ["?"] if cases is None else [] if cases == [""] else cases
    return found


def judged_by(test: str, mutant: check.Mutant) -> bool:
    """Is ``test`` (with its case, if it names one) among what ``mutant`` is judged by?"""
    return any(test == own or test.startswith((f"{own}[", f"{own}::")) for own in mutant.tests)


def problems(docs: dict[str, str], mutants: Sequence[check.Mutant], root: Path) -> list[str]:
    """What is wrong with the map ``docs`` (path to text) make; empty: nothing."""
    found: list[str] = []
    marked = Counter(rule for text in docs.values() for rule in MARKER.findall(text))
    table = [row for doc, text in docs.items() for row in rows(text, doc)]
    by_name = {mutant.name: mutant for mutant in mutants}
    sources: dict[str, dict[str, list[str]] | None] = {}
    found += [f"{rule}: marked {n} times" for rule, n in marked.items() if n > 1]
    found += [
        f"{rule}: has a marker but no row" for rule in marked if rule not in {r.rule for r in table}
    ]
    for row in table:
        where = f"{row.where} ({row.rule})"
        doc = row.where.rpartition(":")[0]
        if not RULE.fullmatch(row.rule):
            found.append(f"{where}: not a rule id")
        elif row.rule not in marked:
            found.append(f"{where}: has a row but no marker")
        elif doc.startswith(f"{TABLES}/") and Path(doc).stem != row.rule.partition(".")[0]:
            found.append(f"{where}: belongs in {TABLES}/{row.rule.partition('.')[0]}.md")
        if NONE.fullmatch(row.test):
            if row.mutants != "none":
                found.append(f"{where}: a rule no test shows has no mutant either: `none`")
            continue
        named = TEST.fullmatch(row.test)
        if named is None:
            found.append(f"{where}: {row.test!r} is neither a test nor `none (why)`")
            continue
        path, name, case = named.groups()
        if path not in sources:
            file = root / path
            sources[path] = (
                defined_tests(file.read_text(encoding="utf-8")) if file.is_file() else None
            )
        defined = sources[path]
        cases = defined.get(name) if defined is not None else None
        if cases is None:
            found.append(f"{where}: no test {path}::{name}")
        elif case is not None and case not in cases:
            found.append(f"{where}: {path}::{name} has no case [{case}] (cases: {cases})")
        if NONE.fullmatch(row.mutants):
            continue  # the test shows it; its code is where the check cannot plant
        names = [_cell(one) for one in row.mutants.split(",") if _cell(one)]
        if not names:
            found.append(f"{where}: names no mutant")
        for one in names:
            if one not in by_name:
                found.append(f"{where}: no mutant {one!r} in the check")
            elif not judged_by(row.test, by_name[one]):
                found.append(f"{where}: mutant {one!r} is not judged by {row.test}")
    return found


def _docs() -> dict[str, str]:
    tables = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / TABLES).glob("*.md"))
    return {doc: (ROOT / doc).read_text(encoding="utf-8") for doc in (*DOCS, *tables)}


MUTANTS = (*check.MUTANTS, *check.CHECK_MUTANTS)


def test_every_rule_of_the_docs_has_a_test_and_the_mutants_it_kills() -> None:
    docs = _docs()
    assert any(rows(text, doc) for doc, text in docs.items()), "the docs hold a rule map"
    tables = [doc for doc in docs if doc.startswith(f"{TABLES}/")]
    assert tables and all(rows(docs[doc], doc) for doc in tables), f"each of {TABLES} maps"
    assert problems(docs, MUTANTS, ROOT) == []


def _first(pattern: str, text: str) -> str:
    found = re.search(pattern, text, re.MULTILINE)
    assert found is not None, pattern
    return found.group(0)


def _broken(how: str, text: str) -> str:
    """``docs/folio.md`` with one fault of the kind ``how`` names."""
    row = _first(r"^\| `[a-z]+\.[^`]+` \| `tests/[^`]+` \| `[^`]+`.*\|$", text)
    if how == "row-dropped":
        return text.replace(row + "\n", "", 1)
    if how == "marker-dropped":
        return text.replace(_first(r"<!-- rule: \S+ -->", text), "", 1)
    if how == "mutant-mistyped":
        mutant = _first(r"`[a-z0-9-]+` \|$", row)
        return text.replace(row, row.replace(mutant, mutant.replace("` |", "x` |")), 1)
    if how == "test-mistyped":
        test = _first(r"\| `tests/[^`]+` \|", row)
        return text.replace(row, row.replace(test, test.replace("` |", "x` |")), 1)
    if how == "case-mistyped":
        cased = _first(r"^\| `[^`]+` \| `[^`]+\[[^\]]+\]` \|.*$", text)
        return text.replace(cased, cased.replace("]` |", "x]` |", 1), 1)
    if how == "mutant-judged-elsewhere":
        mutant = _first(r"`[a-z0-9-]+` \|$", row)
        return text.replace(row, row.replace(mutant, "`ruff-failure-reads-as-no-names` |"), 1)
    assert how == "none-without-why"
    test = _first(r"\| `tests/[^`]+` \|", row)
    return text.replace(row, row.replace(test, "| none |"), 1)


@pytest.mark.parametrize(
    ("how", "said"),
    [
        ("row-dropped", "has a marker but no row"),
        ("marker-dropped", "has a row but no marker"),
        ("mutant-mistyped", "in the check"),
        ("test-mistyped", "no test"),
        ("case-mistyped", "has no case"),
        ("mutant-judged-elsewhere", "is not judged by"),
        ("none-without-why", "neither a test nor `none (why)`"),
    ],
)
def test_the_map_check_finds_each_fault_planted_in_the_docs(how: str, said: str) -> None:
    """The check bites: the docs with one row dropped, one marker dropped, a mutant or a
    test mistyped, a case that is not there, a mutant another test judges, or a ``none``
    without its reason, each make it say so."""
    docs = _docs()
    docs["docs/folio.md"] = _broken(how, docs["docs/folio.md"])
    found = problems(docs, MUTANTS, ROOT)
    assert found and said in found[0], found


def test_a_rule_no_behaviour_shows_is_allowed_only_as_none_with_its_reason() -> None:
    marked = "A rule. <!-- rule: map.example -->\n\n" + HEADER + "\n| --- | --- | --- |\n"
    allowed = {"d.md": marked + "| `map.example` | none (only the person can see it) | none |\n"}
    assert problems(allowed, MUTANTS, ROOT) == []
    with_mutant = {"d.md": marked + "| `map.example` | none (why) | `stretch-read-to-the-end` |\n"}
    assert problems(with_mutant, MUTANTS, ROOT) == [
        "d.md:5 (map.example): a rule no test shows has no mutant either: `none`"
    ]


def test_a_test_of_code_the_check_cannot_plant_names_none_with_its_reason() -> None:
    marked = "A rule. <!-- rule: map.example -->\n\n" + HEADER + "\n| --- | --- | --- |\n"
    here = "tests/unit/folio/test_folio_rule_map.py"
    test = f"`{here}::test_the_cases_of_a_test_are_told_as_pytest_names_them`"
    allowed = {"d.md": marked + f"| `map.example` | {test} | none (outside dodaios/folio/) |\n"}
    assert problems(allowed, MUTANTS, ROOT) == []
    bare = {"d.md": marked + f"| `map.example` | {test} | none |\n"}
    assert problems(bare, MUTANTS, ROOT) == ["d.md:5 (map.example): no mutant 'none' in the check"]


def test_a_table_of_one_area_holds_that_areas_rules_only() -> None:
    marked = "A rule. <!-- rule: map.example -->\n\n" + HEADER + "\n| --- | --- | --- |\n"
    row = "| `map.example` | none (only the person can see it) | none |\n"
    assert problems({f"{TABLES}/map.md": marked + row}, MUTANTS, ROOT) == []
    assert problems({f"{TABLES}/charter.md": marked + row}, MUTANTS, ROOT) == [
        f"{TABLES}/charter.md:5 (map.example): belongs in {TABLES}/map.md"
    ]


def test_the_cases_of_a_test_are_told_as_pytest_names_them() -> None:
    source = (
        'KINDS = {"a": 1, "b": 2}\n'
        '@pytest.mark.parametrize("x", ["one", 2])\ndef test_plain(x): ...\n'
        '@pytest.mark.parametrize(("x", "y"), [("a", 1)])\ndef test_pairs(x, y): ...\n'
        '@pytest.mark.parametrize("x", [1], ids=["named"])\ndef test_named(x): ...\n'
        '@pytest.mark.parametrize("k", list(KINDS))\ndef test_keys(k): ...\n'
        '@pytest.mark.parametrize("m", MUTANTS, ids=lambda m: m.name)\ndef test_told(m): ...\n'
        "async def test_bare(): ...\n"
    )
    found = defined_tests(source)
    assert found == {
        "test_plain": ["one", "2"],
        "test_pairs": ["a-1"],
        "test_named": ["named"],
        "test_keys": ["a", "b"],
        "test_told": ["?"],
        "test_bare": [],
    }
