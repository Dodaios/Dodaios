"""Every rule line of ``docs/folio.md`` names what guards it.

A rule line, a sentence that says what Folio does and that a test could break, ends with an
invisible marker ``<!-- rule: <id> -->``. A table whose header is exactly
``| Rule | Test | Mutant |`` gives each marker one row: the test that checks the rule
(``tests/...py::test_name``, with ``[case]`` for one case of a parametrized test) and the
mutants of ``scripts/ci/folio_mutation_check.py`` that test kills, comma-separated. A rule no
test can check through behaviour reads ``none (why)`` as its test and ``none`` as its mutants;
nothing else may be left out. The checker reads every such table in the file.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / "docs" / "folio.md"
MARKER = re.compile(r"<!-- rule: ([a-z0-9.-]+) -->")
HEADER = "| Rule | Test | Mutant |"
#: A test cell for a rule no test can check: ``none (why)``.
NONE = re.compile(r"none \(.+\)")


@dataclass(frozen=True)
class Row:
    rule: str
    test: str
    mutants: tuple[str, ...]


def markers(text: str) -> list[str]:
    return MARKER.findall(text)


def rows(text: str) -> list[Row]:
    """The rows of every table whose header is :data:`HEADER`."""
    found: list[Row] = []
    lines = text.split("\n")
    for at, line in enumerate(lines):
        if line.strip() != HEADER:
            continue
        for row in lines[at + 2 :]:
            if not row.startswith("|"):
                break
            cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
            rule, test, mutants = (cells + ["", "", ""])[:3]
            names = tuple(name.strip() for name in mutants.split(",") if name.strip())
            found.append(Row(rule.strip("`"), test.strip("`"), names))
    return found


@cache
def _defined(path: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _case_id(value: object) -> str:
    """How pytest names one parametrized value of a literal (a string as it is)."""
    if isinstance(value, tuple):
        return "-".join(_case_id(part) for part in value)
    return value if isinstance(value, str) else str(value)


def _cases(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str] | None:
    """The ids of a test's parametrized cases, read off its literal decorators; ``None``
    when one of them is not a literal."""
    found: set[str] = set()
    for decorator in node.decorator_list:
        if not (
            isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", "") == "parametrize"
        ):
            continue
        ids = next((kw.value for kw in decorator.keywords if kw.arg == "ids"), None)
        try:
            values = ast.literal_eval(ids if ids is not None else decorator.args[1])
        except ValueError:
            return None
        found |= {_case_id(value) for value in values}
    return found


def _test_problem(test: str) -> str | None:
    path, _, rest = test.partition("::")
    name, _, case = rest.partition("[")
    if not path.startswith("tests/") or not path.endswith(".py") or not name:
        return f"{test}: not tests/...py::test_name"
    if not (ROOT / path).is_file():
        return f"{test}: no such file"
    node = _defined(path).get(name)
    if node is None:
        return f"{test}: no such test in {path}"
    if case:
        cases = _cases(node)
        if cases is None or case.rstrip("]") not in cases:
            return f"{test}: no case {case.rstrip(']')!r} in its parametrize"
    return None


def problems(text: str) -> list[str]:
    """What is wrong with the rule map of ``text``; empty when every rule is guarded."""
    found: list[str] = []
    marked, listed = markers(text), [row.rule for row in rows(text)]
    found += [
        f"{rule}: marked twice" for rule in sorted({r for r in marked if marked.count(r) > 1})
    ]
    found += [f"{rule}: two rows" for rule in sorted({r for r in listed if listed.count(r) > 1})]
    found += [f"{rule}: marked, no row" for rule in sorted(set(marked) - set(listed))]
    found += [f"{rule}: a row, no marker" for rule in sorted(set(listed) - set(marked))]
    by_name = {mutant.name: mutant for mutant in check.MUTANTS}
    for row in rows(text):
        if NONE.fullmatch(row.test):
            if row.mutants != ("none",):
                found.append(f"{row.rule}: no test, so no mutant either: {row.mutants}")
            continue
        problem = _test_problem(row.test)
        if problem:
            found.append(f"{row.rule}: {problem}")
        if not row.mutants:
            found.append(f"{row.rule}: no mutant")
        for name in row.mutants:
            mutant = by_name.get(name)
            if mutant is None:
                found.append(f"{row.rule}: no mutant {name!r} in MUTANTS")
            elif row.test.split("[")[0] not in {t.split("[")[0] for t in mutant.tests}:
                found.append(f"{row.rule}: {name} is not judged by {row.test}")
    return found


def test_every_rule_line_of_folio_md_names_the_test_and_the_mutants_that_guard_it() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert rows(text) and markers(text)
    assert problems(text) == []


_FAULTS = {
    "a marker without a row": (
        "<!-- rule: lessons.looks -->",
        "<!-- rule: lessons.unlisted -->",
        "lessons.unlisted: marked, no row",
    ),
    "a row without a marker": (
        "<!-- rule: lessons.looks -->",
        "",
        "lessons.looks: a row, no marker",
    ),
    "a test that does not exist": (
        "::test_a_lesson_owed_several_looks_takes_them_in_order_in_one_pass` |",
        "::test_a_lesson_owed_several_looks_in_a_pass` |",
        "no such test in tests/unit/folio/test_lesson_worth.py",
    ),
    "a case its parametrize has not": (
        "test_a_run_is_offered_at_most_four_lessons_of_each_kind[warning]",
        "test_a_run_is_offered_at_most_four_lessons_of_each_kind[advice]",
        "no case 'advice' in its parametrize",
    ),
    "a mutant MUTANTS has not": (
        "| owed-looks-one-a-pass |",
        "| owed-looks-two-a-pass |",
        "no mutant 'owed-looks-two-a-pass' in MUTANTS",
    ),
    "a mutant its test does not judge": (
        "| owed-looks-one-a-pass |",
        "| looks-not-doubling |",
        "looks-not-doubling is not judged by",
    ),
    "a rule marked twice": (
        "<!-- rule: lessons.looks -->",
        "<!-- rule: lessons.looks --> <!-- rule: lessons.looks -->",
        "lessons.looks: marked twice",
    ),
    "two rows of one rule": (
        "| lessons.looks |",
        "| lessons.looks | none (twice) | none |\n| lessons.looks |",
        "lessons.looks: two rows",
    ),
    "a rule left out without a reason": (
        "| none (the page's filter is TypeScript",
        "| none | none |\n| lessons.cut | none (the page's filter is TypeScript",
        "lessons.page-active-only: none: not tests/...py::test_name",
    ),
    "a rule without a mutant": (
        "| owed-looks-one-a-pass |",
        "|  |",
        "lessons.owed-looks: no mutant",
    ),
    "a mutant beside no test": (
        "Python only) | none |",
        "Python only) | archived-still-offered |",
        "lessons.page-active-only: no test, so no mutant either",
    ),
}


@pytest.mark.parametrize("fault", sorted(_FAULTS))
def test_the_checker_bites_on(fault: str) -> None:
    """Each fault planted in a copy of the map is found, by its own message: the checker's
    own mutants (the mutation check plants only into the Folio package)."""
    text = DOC.read_text(encoding="utf-8")
    old, new, said = _FAULTS[fault]
    assert text.count(old) == 1, old
    assert [problem for problem in problems(text.replace(old, new)) if said in problem]
