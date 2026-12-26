"""The lexicon of fields of work, held to requests the way people say them.

Each file in ``tests/fixtures/field_terms`` is a list of cases: what a person
said (in any supported language), the field it belongs to (``null`` for a
request that belongs to none, which must stay without a reading) and the terms
of that field it must be given for the phrases it used. A case may also name
``not_terms``: terms a reading must not give, for a phrase that sounds like
one but means something else.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dodaios.briefs import field_terms

_CASES_DIR = Path(__file__).parents[1] / "fixtures" / "field_terms"


def _cases() -> list[Any]:
    found: list[Any] = []
    for path in sorted(_CASES_DIR.glob("*.yaml")):
        rows = yaml.safe_load(path.read_text("utf-8")) or []
        for row in rows:
            found.append(pytest.param(row, id=f"{path.stem}:{row['id']}"))
    return found


def test_the_lexicon_is_sound() -> None:
    assert field_terms.lint() == []


@pytest.mark.parametrize("case", _cases())
def test_case(case: dict[str, Any]) -> None:
    reading = field_terms.read(case["said"])
    fields = [hit.key for hit in reading.fields]
    terms = [hit.term for hit in reading.terms]
    expected = case.get("field")
    if expected is None:
        assert fields == [], f"no field expected, read {fields} with terms {terms}"
        return
    assert fields and fields[0] == expected, f"expected {expected} first, read {fields}"
    for term in case.get("terms") or []:
        assert term in terms, f"expected term {term!r}, read {terms}"
    for term in case.get("not_terms") or []:
        assert term not in terms, f"term {term!r} must not be read, read {terms}"
