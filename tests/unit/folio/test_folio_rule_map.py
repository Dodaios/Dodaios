"""Every rule docs/folio.md marks is mapped to the test that guards it and the mutant that
proves the test bites.

A rule carries ``<!-- rule: <area>.<name> -->`` after the sentence that states it; the
table ``docs/folio-rules/<area>.md`` gives it one row: ``| rule | what it says | test |
mutant |``. A test is ``<path>::<function>``; a mutant is a name registered in
``scripts/ci/folio_mutation_check.py`` that one of the row's test files judges, or
``none: <reason>`` for code the check cannot plant (outside the Folio package). This reads
files and imports the mutation check only, so it runs with the light tools of the
check's own CI job.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]
MARKER = re.compile(r"<!-- rule: ([a-z]+)\.([a-z0-9]+(?:-[a-z0-9]+)*) -->")


def _markers() -> list[str]:
    text = (ROOT / "docs" / "folio.md").read_text(encoding="utf-8")
    return [f"{area}.{name}" for area, name in MARKER.findall(text)]


def _rows() -> dict[str, tuple[str, list[str], str]]:
    """``{rule: (its table's area, its tests, its mutant cell)}`` over every table."""
    rows: dict[str, tuple[str, list[str], str]] = {}
    tables = sorted((ROOT / "docs" / "folio-rules").glob("*.md"))
    assert tables, "no table in docs/folio-rules"
    for table in tables:
        for line in table.read_text(encoding="utf-8").splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
            if not line.startswith("| `") or len(cells) != 4:
                continue
            rule, _says, tests, mutant = (cell.strip("`") for cell in cells)
            assert rule not in rows, f"{rule}: two rows"
            named = [test.strip().strip("`") for test in tests.split("<br>") if test.strip()]
            rows[rule] = (table.stem, named, mutant)
    return rows


def test_every_marked_rule_has_one_row_in_its_areas_table_and_every_row_a_marker() -> None:
    markers, rows = _markers(), _rows()
    assert markers, "no rule is marked in docs/folio.md"
    assert len(markers) == len(set(markers)), "a rule is marked twice"
    assert sorted(set(markers) - set(rows)) == [], "marked rules without a row"
    assert sorted(set(rows) - set(markers)) == [], "rows without a marked rule"
    for rule, (area, _tests, _mutant) in rows.items():
        assert rule.partition(".")[0] == area, f"{rule} is in docs/folio-rules/{area}.md"


def test_every_test_a_row_names_exists() -> None:
    defined: dict[str, set[str]] = {}
    for rule, (_area, tests, _mutant) in _rows().items():
        assert tests, f"{rule}: no test"
        for test in tests:
            path, _, function = test.partition("::")
            if path not in defined:
                tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
                defined[path] = {
                    node.name
                    for node in tree.body
                    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                }
            assert function in defined[path], f"{rule}: {test} does not exist"


def test_every_mutant_a_row_names_is_registered_and_judged_by_the_rows_tests() -> None:
    registered = {mutant.name: mutant for mutant in check.MUTANTS}
    for rule, (_area, tests, cell) in _rows().items():
        if cell.startswith("none:"):
            assert cell.removeprefix("none:").strip(), f"{rule}: none without a reason"
            continue
        files = {test.partition("::")[0] for test in tests}
        names = [name.strip().strip("`") for name in cell.split("<br>") if name.strip()]
        assert names, f"{rule}: no mutant"
        for name in names:
            assert name in registered, f"{rule}: {name} is not a registered mutant"
            judges = {test.partition("::")[0] for test in registered[name].tests}
            assert judges & files, f"{rule}: {name} is judged by none of the row's tests"
