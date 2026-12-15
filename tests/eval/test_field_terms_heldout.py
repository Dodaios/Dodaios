"""The field-of-work terms on requests the lexicon was never tuned on.

The cases in ``tests/fixtures/field_terms`` were written with the lexicon and
pass one by one. These were not (see the fixture's head), so they measure what
a person meets: how often a reading is right when one is given, how often
an ordinary coding request is read as a field, and how many requests of a
field are read at all. The floors sit just under what was measured when the
set was written (2026-12-15: 56 of 94 read right, 56 of 57 readings right; none of 75
ordinary requests read), so a change that costs reach or precision fails here.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from dodaios.briefs import field_terms

_SET = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "field_terms_heldout" / "requests.yaml").read_text(
        "utf-8"
    )
)


def _first(said: str) -> str | None:
    reading = field_terms.read(said)
    return reading.fields[0].key if reading.fields else None


def test_a_reading_given_is_almost_always_right_and_reaches_half_the_requests():
    given = right = 0
    for case in _SET["domain"]:
        first = _first(case["said"])
        if first is not None:
            given += 1
            right += first in case["fields"]
    total = len(_SET["domain"])
    assert right / given >= 0.95, f"{right} of {given} readings right"
    assert right / total >= 0.55, f"{right} of {total} requests read right"


def test_ordinary_coding_requests_belong_to_no_field():
    read = [said for said in _SET["everyday"] if _first(said) is not None]
    assert len(read) <= 1, f"read as a field: {read}"
