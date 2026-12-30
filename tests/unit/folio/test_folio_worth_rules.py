"""Every rule of "Was it worth it?" (#2363) has a guard: each sentence of its part of
docs/folio.md and of its user-guide page has an entry in ``worth_rules.RULES`` that names
the tests guarding it and the mutants of the Folio mutation check those tests kill, or
says why it has none. A sentence added to the docs without an entry fails here, and so
does an entry whose test or mutant is gone, or whose mutant names none of its tests.

Reads the docs, the map, the names in the test files and the mutant list; no product
source.
"""

from __future__ import annotations

import importlib
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from scripts.ci import folio_mutation_check as check

from .worth_rules import PARTS, RULES, Rule

ROOT = Path(__file__).resolve().parents[3]
_TABLE_RULE = re.compile(r"^\|\s*:?-")
_LIST_ITEM = re.compile(r"^(- |\d+\. )")
_SENTENCE_END = re.compile(r"(?<=[.?!])\s+(?=[A-Z\"`*(])")


def _part(path: str, first: str, stop: str) -> list[str]:
    """The lines of ``path`` from the one that starts with ``first`` to where it stops:
    the next heading of its level (``section``), the next blank line (``paragraph``), or
    the next list item or blank line (``item``)."""
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith(first))
    level = first.split(" ")[0] + " "
    found = [lines[start]]
    for line in lines[start + 1 :]:
        if stop == "section" and line.startswith(level):
            break
        if stop in ("paragraph", "item") and not line.strip():
            break
        if stop == "item" and line.startswith("- "):
            break
        found.append(line)
    return found


def _blocks(lines: list[str]) -> Iterator[tuple[str, bool]]:
    """Paragraphs and list items as one line each, and a table's rows each on their own
    (``True``), its head and rule left out. Headings are names, not rules."""
    current: list[str] = []
    for n, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith(("#", "|")):
            if current:
                yield " ".join(current), False
                current = []
            head = n + 1 < len(lines) and bool(_TABLE_RULE.match(lines[n + 1].strip()))
            if line.startswith("|") and not head and not _TABLE_RULE.match(line):
                yield " | ".join(cell.strip() for cell in line.strip("|").split("|")), True
            continue
        item = _LIST_ITEM.match(line)
        if item:
            if current:
                yield " ".join(current), False
                current = []
            line = line[item.end() :]
        current.append(line)
    if current:
        yield " ".join(current), False


def doc_sentences() -> list[str]:
    """Every sentence of the parts in :data:`worth_rules.PARTS`, and every table row, in
    the order the docs have them."""
    said: list[str] = []
    for path, first, stop in PARTS:
        for block, row in _blocks(_part(path, first, stop)):
            said.extend([block] if row else _SENTENCE_END.split(block))
    return said


def _python_test_exists(node: str) -> bool:
    path, _, name = node.partition("::")
    module = importlib.import_module(path.removesuffix(".py").replace("/", "."))
    return name.startswith("test_") and callable(getattr(module, name, None))


def _vitest_exists(node: str) -> bool:
    path, _, title = node.partition("::")
    text = (ROOT / path).read_text(encoding="utf-8")
    return bool(re.search(r"\bit(\.each\(\w+\))?\(\s*\"" + re.escape(title) + '"', text))


def test_every_sentence_of_the_docs_has_one_entry_and_every_entry_a_sentence() -> None:
    said = doc_sentences()
    mapped = [rule.says for rule in RULES]
    assert [s for s, n in Counter(mapped).items() if n > 1] == [], "one entry per sentence"
    assert [s for s in said if s not in mapped] == [], "a rule of the docs with no entry"
    assert [s for s in mapped if s not in said] == [], "an entry for no sentence of the docs"


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.says[:60])
def test_each_rule_names_tests_that_exist(rule: Rule) -> None:
    assert rule.tests or rule.why_no_mutant, "a rule with no test says why"
    for node in rule.tests:
        if ".tsx::" in node:
            assert _vitest_exists(node), node
        else:
            assert _python_test_exists(node), node


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.says[:60])
def test_each_rule_names_mutants_that_exist_and_that_its_tests_kill(rule: Rule) -> None:
    assert rule.mutants or rule.why_no_mutant, "a rule with no mutant says why"
    by_name = {mutant.name: mutant for mutant in check.MUTANTS}
    for name in rule.mutants:
        assert name in by_name, f"no mutant {name}"
        assert set(by_name[name].tests) & set(rule.tests), f"{name} names none of the tests"


def test_every_mutant_of_the_question_guards_a_rule_of_the_map() -> None:
    mapped = {name for rule in RULES for name in rule.mutants}
    worth = {mutant.name for mutant in check.MUTANTS if mutant.area == "worth"}
    assert sorted(worth - mapped) == []
