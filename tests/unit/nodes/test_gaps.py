"""What is still empty in a node an agent is building (``dodaios/nodes/gaps.py``).

Read on clean specs of the real types: the check has to agree with what each
type's ``normalize`` keeps of a skeleton.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.nodes.gaps import BUILT_BY, MAX_NAMED, gaps, named, outline_progress, unfinished
from dodaios.nodes.kinds import kind_of


def _clean(type_name: str, spec: dict[str, Any]) -> dict[str, Any]:
    return kind_of(type_name).normalize(spec)


def test_a_deck_names_the_slides_that_hold_nothing_of_their_own() -> None:
    deck = _clean(
        "slides",
        {
            "slides": [
                {"layout": "title", "title": "Take any chat with you"},
                {"layout": "bullets", "title": "The problem"},
                {"layout": "stats", "title": "Traction"},
                {"layout": "section", "title": "Part two"},
                {"layout": "blank"},
            ]
        },
    )

    # The opening and a divider are complete with their title; a content
    # layout with a title only, and a blank slide, are not.
    assert gaps("slides", deck) == ("slide 2 ('The problem')", "slide 3 ('Traction')", "slide 5")


def test_the_deck_a_call_left_behind_is_unfinished() -> None:
    # 3 Dec 2026: a title slide and a blank one stood in the library as done.
    deck = _clean(
        "slides",
        {
            "theme": "dark",
            "slides": [
                {
                    "layout": "title",
                    "kicker": "Draft release note",
                    "title": "Take any chat with you",
                    "background": {"gradient": {"from": "#123b40", "to": "#101827"}},
                },
                {"layout": "blank"},
            ],
        },
    )

    assert gaps("slides", deck) == ("slide 2",)


def test_a_filled_deck_has_no_gaps() -> None:
    deck = _clean(
        "slides",
        {
            "slides": [
                {"layout": "title", "title": "Plans"},
                {"layout": "bullets", "title": "Why", "bullets": ["It is cheaper"]},
                {"layout": "quote", "quote": "It just works.", "by": "A customer"},
                {
                    "layout": "blank",
                    "elements": [{"type": "text", "text": "Free", "x": 10, "y": 10}],
                },
            ]
        },
    )

    assert gaps("slides", deck) == ()


def test_a_document_names_the_headings_with_nothing_under_them() -> None:
    document = _clean(
        "docs",
        {
            "markdown": (
                "## Result\n\n## Options\n\n### Alpha\n\nCheapest.\n\n### Beta\n\n"
                "## Example\n\n```\n## not a heading\n```\n\n## Sources\n"
            )
        },
    )

    # "Options" is filled by its part "Alpha"; a heading inside a code block is text.
    assert gaps("docs", document) == (
        "the section 'Result'",
        "the section 'Beta'",
        "the section 'Sources'",
    )


def test_an_empty_document_and_a_written_one() -> None:
    assert gaps("docs", _clean("docs", {"markdown": ""})) == ("the document has no text",)
    assert gaps("docs", _clean("docs", {"markdown": "One paragraph, no heading."})) == ()


def test_a_sheet_with_columns_and_no_rows_is_a_skeleton() -> None:
    skeleton = _clean("sheets", {"columns": [{"label": "Name"}, {"label": "Price"}], "rows": []})
    filled = _clean("sheets", {"columns": ["Name", "Price"], "rows": [["Alpha", 19]]})

    assert gaps("sheets", skeleton) == ("the sheet 'Sheet 1' (no rows)",)
    assert gaps("sheets", filled) == ()


def test_an_analysis_names_the_sections_without_a_figure() -> None:
    analysis = _clean(
        "data",
        {
            "summary": "Revenue in November.",
            "sections": [
                {"title": "Revenue"},
                {"title": "Costs", "metrics": [{"label": "Total", "value": "3 €"}]},
            ],
        },
    )

    assert gaps("data", analysis) == ("the section 'Revenue'",)
    assert gaps("data", _clean("data", {"summary": "", "sections": []})) == (
        "the analysis has no figures",
    )


@pytest.mark.parametrize("type_name", ["whiteboard", "motion", "no-such-type"])
def test_a_type_built_with_another_tool_is_not_read(type_name: str) -> None:
    assert gaps(type_name, {"anything": []}) == ()


def test_only_what_an_assistant_wrote_counts_as_unfinished() -> None:
    blank = kind_of("slides").starter("New deck", "en")
    theirs = SimpleNamespace(type="slides", spec=blank, extra={})
    built = SimpleNamespace(type="slides", spec=blank, extra={BUILT_BY: {"name": "Nova"}})

    # A person's own new deck is empty and theirs to fill.
    assert unfinished(theirs) == ()
    assert unfinished(built) == ("slide 1",)


def test_a_long_list_is_named_in_part_and_counted() -> None:
    found = tuple(f"slide {n}" for n in range(1, MAX_NAMED + 4))

    assert named(found) == "slide 1, slide 2, slide 3, slide 4, slide 5, slide 6 and 3 more"
    assert named(found[:2]) == "slide 1, slide 2"


def test_outline_progress_reports_done_total_and_next_label() -> None:
    assert outline_progress(
        "slides",
        {
            "slides": [
                {"layout": "title", "title": "Intro"},
                {"layout": "bullets", "title": "Problem"},
                {"layout": "stats", "title": "Metrics"},
            ]
        },
    ) == (1, 3, 2, "Problem")
    assert outline_progress(
        "docs",
        {"markdown": "## Summary\n\nDone.\n\n## Details\n\n## Next\n"},
    ) == (1, 3, 2, "Details")
    assert outline_progress(
        "sheets",
        {"sheets": [{"name": "Costs", "rows": [["Rent", 900]]}, {"name": "Income", "rows": []}]},
    ) == (1, 2, 1, "Income")
    assert outline_progress(
        "data",
        {"sections": [{"title": "KPIs", "metrics": [{"value": "10"}]}, {"title": "Trend"}]},
    ) == (1, 2, 1, "Trend")
    assert outline_progress("whiteboard", {"elements": []}) == (0, 0, 0, "")
