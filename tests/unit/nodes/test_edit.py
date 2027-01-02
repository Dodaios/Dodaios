"""What a person typed into a field of a node's page: numbers, and text with line breaks."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.nodes.edit import apply_field, read_number
from dodaios.nodes.store import NodeStore
from dodaios.nodes.types import NodeError


@pytest.mark.parametrize(
    ("typed", "meant"),
    [
        ("40,62", 40.62),
        ("40.62", 40.62),
        ("1.234,5", 1234.5),
        ("1,234.5", 1234.5),
        ("1.200", 1200),
        ("1,200", 1200),
        ("1.200.000", 1200000),
        ("0,500", 0.5),
        ("1 200", 1200),
        ("1 200,50", 1200.5),
        ("-3,5", -3.5),
        ("+7", 7),
        ("12 €", 12),
        ("€ 12,90", 12.9),
        ("19 %", 19),
        ("1'000", 1000),
        ("  ", None),
        ("", None),
    ],
)
def test_a_number_is_read_the_way_people_write_it(typed: str, meant: float | None) -> None:
    assert read_number(typed) == meant


@pytest.mark.parametrize("typed", ["twelve", "1.2.3,4,5", "1,2,3.4.5", "--3", "12a", "1.234,5,6"])
def test_what_is_not_a_number_is_refused(typed: str) -> None:
    with pytest.raises(NodeError, match="is not a number"):
        read_number(typed)


# --- a field with line breaks ---------------------------------------------------

_DOCUMENT = "## Result\n\nAlpha costs **19 €**.\n\n| Plan | Price |\n|---|--:|\n| Alpha | 19 € |\n"


@pytest.fixture
def store(tmp_path: Path) -> NodeStore:
    return NodeStore(root=tmp_path)


def test_a_document_handed_back_as_one_line_is_not_saved(store: NodeStore) -> None:
    # The page returned a document without its line breaks when the reader
    # only clicked into it and out again (seen in the desktop app's engine on
    # 14 Nov 2026: 82 line breaks became none, and the page drew as one box).
    node = store.create(type="docs", title="Plans", spec={"summary": "", "markdown": _DOCUMENT})
    flattened = " ".join(_DOCUMENT.split())

    after = apply_field(store, node, "/markdown", flattened)

    assert after.version == node.version
    assert store.get(node.id).spec["markdown"].strip() == _DOCUMENT.strip()


def test_a_real_change_to_a_document_is_saved_with_its_line_breaks(store: NodeStore) -> None:
    node = store.create(type="docs", title="Plans", spec={"summary": "", "markdown": _DOCUMENT})
    changed = _DOCUMENT.replace("19 €**", "21 €**")

    after = apply_field(store, node, "/markdown", changed)

    assert after.version == node.version + 1
    assert after.spec["markdown"].strip() == changed.strip()
    assert after.spec["markdown"].count("\n") >= 6


def test_a_one_line_value_has_no_line_breaks_to_lose(store: NodeStore) -> None:
    # The guard is only about lost line breaks: a title-like value with none
    # is saved when its words change, as before.
    spec = {"summary": "Old summary", "markdown": _DOCUMENT}
    node = store.create(type="docs", title="Plans", spec=spec)

    after = apply_field(store, node, "/summary", "New summary")

    assert after.spec["summary"] == "New summary"
